"""模型权重下载、进度快照与相似度独立环境引导（不 import aiohttp）。

安全边界：
- 只下载 `model_catalog.PRESETS` 白名单条目，URL 由条目 pin 死的 repo + revision 拼出。
- 目标根目录固定为 ComfyUI 的 models/LLM（测试中可替换模块级 MODELS_LLM_DIR），
  绝不接收请求传来的落盘路径。
- 下载先写 `.part` 并累计 SHA256，size + sha256 全等才 `os.replace` 原子落盘；
  取消与中断保留 `.part` 供断点续传。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time

import httpx

if __package__:
    from . import model_catalog as mc
else:  # 测试直接按文件路径加载
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import model_catalog as mc  # type: ignore

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))


def _default_models_llm_dir() -> str:
    # 与 routes 的 ComfyUI 根推导对齐：向上找到含 custom_nodes 的目录。
    cur = PLUGIN_DIR
    for _ in range(8):
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
        if os.path.isdir(os.path.join(cur, "custom_nodes")):
            return os.path.join(cur, "models", "LLM")
    return os.path.join(os.path.dirname(os.path.dirname(PLUGIN_DIR)), "models", "LLM")


MODELS_LLM_DIR = _default_models_llm_dir()
HASH_CACHE_FILENAME = "model_downloads.json"
MIN_FREE_DISK_MARGIN = 1 << 30  # 预留 1 GiB 磁盘余量
CANCEL_CHECK_BYTES = 1 << 20    # 每写约 1 MiB 检查一次取消
CHUNK_BYTES = 256 * 1024
HTTP_TIMEOUT = httpx.Timeout(connect=15.0, read=60.0, write=30.0, pool=15.0)


class SetupError(Exception):
    """可直接展示给用户的中文错误；status 映射为 HTTP 状态码。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def source_base_url(source: str) -> str:
    return mc.SOURCES.get(str(source or "").strip(), mc.SOURCES[mc.DEFAULT_SOURCE])


def file_url(base_url: str, preset: dict, rel_name: str) -> str:
    return f"{base_url.rstrip('/')}/{preset['repo']}/resolve/{preset['revision']}/{rel_name}"


def target_path_for(preset: dict, filename: str, models_root: str | None = None) -> str:
    root = os.path.abspath(models_root or MODELS_LLM_DIR)
    sub = str(preset.get("target_subdir") or "").strip()
    target_dir = os.path.join(root, sub) if sub else root
    target = os.path.realpath(os.path.join(target_dir, filename))
    root_real = os.path.realpath(root)
    if os.path.commonpath([root_real, target]) != root_real:
        raise SetupError("模型目标路径越界")
    return target


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(4 * 1024 * 1024)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _gguf_magic_ok(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"GGUF"
    except OSError:
        return False


def _http_client():
    return httpx.Client(follow_redirects=True, timeout=HTTP_TIMEOUT)


class DownloadManager:
    """管理全局一次一个的模型下载任务与哈希缓存。所有方法线程安全。"""

    def __init__(self, models_root: str | None = None, cache_path: str | None = None):
        self._models_root = models_root
        self._cache_path = cache_path
        self._lock = threading.RLock()
        self._cancel: threading.Event | None = None
        self._active_item: str | None = None
        self._state = "idle"
        self._current_file = ""
        self._done_files = 0
        self._total_files = 0
        self._downloaded_bytes = 0
        self._total_bytes = 0
        self._error = ""
        self._verified_mem: dict[str, tuple[int, int, str]] = {}
        # 相似度独立环境运行状态
        self._sim_lock = threading.RLock()
        self._sim_env: dict = {"running": False, "exit_code": None,
                              "log_tail": "", "started_at": 0.0, "finished_at": 0.0}

    # -- 路径与哈希缓存 --------------------------------------------------

    def _root(self) -> str:
        return os.path.abspath(self._models_root or MODELS_LLM_DIR)

    def _part_dir_for(self, preset: dict) -> str:
        if preset.get("target_subdir"):
            return os.path.join(self._root(), ".download_parts", preset["id"])
        return self._root()

    def _load_cache(self) -> dict:
        p = self._cache_path
        if not p or not os.path.isfile(p):
            return {}
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_cache(self, data: dict) -> None:
        p = self._cache_path
        if not p:
            return
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, p)
        except OSError:
            pass

    def _hash_verified(self, path: str, expected_sha: str) -> bool:
        try:
            st = os.stat(path)
        except OSError:
            return False
        key = os.path.normcase(os.path.abspath(path))
        cached = self._verified_mem.get(key)
        if cached and cached[0] == st.st_size and cached[1] == st.st_mtime_ns:
            return cached[2] == expected_sha
        disk = self._load_cache().get(key)
        if isinstance(disk, dict) and disk.get("size") == st.st_size \
                and disk.get("mtime_ns") == st.st_mtime_ns:
            ok = disk.get("sha256") == expected_sha
            self._verified_mem[key] = (st.st_size, st.st_mtime_ns,
                                       str(disk.get("sha256") or ""))
            return ok
        actual = _sha256_file(path)
        self._verified_mem[key] = (st.st_size, st.st_mtime_ns, actual)
        d = self._load_cache()
        d[key] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns,
                  "sha256": actual, "verified_at": time.time()}
        self._save_cache(d)
        return actual == expected_sha

    def _file_ready_fast(self, path: str, expected_size: int) -> bool:
        try:
            if os.path.getsize(path) != expected_size:
                return False
        except OSError:
            return False
        if path.lower().endswith(".gguf"):
            return _gguf_magic_ok(path)
        return True

    def preset_installed(self, preset: dict) -> bool:
        return all(self._file_ready_fast(target_path_for(preset, f["name"], self._root()),
                                        int(f["size"]))
                   for f in preset["files"])

    def preset_partially_present(self, preset: dict) -> bool:
        return any(os.path.exists(target_path_for(preset, f["name"], self._root()))
                   for f in preset["files"])

    # -- 状态快照 --------------------------------------------------------

    def task_snapshot(self) -> dict:
        with self._lock:
            pct = (round(self._downloaded_bytes * 100.0 / self._total_bytes, 1)
                   if self._total_bytes else 0.0)
            return {
                "state": self._state,
                "item": self._active_item,
                "current_file": self._current_file,
                "done_files": self._done_files,
                "total_files": self._total_files,
                "downloaded_bytes": self._downloaded_bytes,
                "total_bytes": self._total_bytes,
                "percent": pct,
                "error": self._error,
            }

    def status(self, cfg: dict, localmt_runtime: dict | None = None,
               current_localmt_path: str = "") -> dict:
        items = []
        for p in mc.all_presets():
            targets = [target_path_for(p, f["name"], self._root()) for f in p["files"]]
            items.append({
                "id": p["id"],
                "group": p["group"],
                "name": p["name"],
                "short_name": p["short_name"],
                "tagline": p["tagline"],
                "recommended": p["recommended"],
                "license": p["license"],
                "license_url": p["license_url"],
                "note": p["note"],
                "total_bytes": mc.total_bytes(p),
                "min_free_vram_gb": p["min_free_vram_gb"],
                "installed": self.preset_installed(p),
                "partial": (not self.preset_installed(p))
                           and self.preset_partially_present(p),
                "paths": targets,
            })
        return {
            "items": items,
            "task": self.task_snapshot(),
            "similarity_env": self.similarity_env_snapshot(),
            "config": {
                "download_source": str(cfg.get("download_source") or mc.DEFAULT_SOURCE),
                "localmt_model": current_localmt_path,
            },
            "runtime": {
                "llama_cpp_available": self.llama_cpp_available(),
                "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
                "localmt": localmt_runtime or {},
            },
        }

    @staticmethod
    def llama_cpp_available() -> bool:
        import importlib.util
        try:
            return importlib.util.find_spec("llama_cpp") is not None
        except (ImportError, ValueError):
            return False

    # -- 下载 ------------------------------------------------------------

    def start(self, item_id: str, overwrite: bool = False,
              source: str = mc.DEFAULT_SOURCE) -> bool:
        preset = mc.get_preset(item_id)
        if preset is None:
            raise SetupError(f"未知的模型条目：{item_id}")
        with self._lock:
            if self._state in ("downloading", "verifying"):
                if self._active_item == item_id:
                    raise SetupError("该模型已在下载中", status=409)
                raise SetupError("已有另一个模型正在下载，请等待完成或先取消", status=409)
            if not overwrite:
                for f in preset["files"]:
                    t = target_path_for(preset, f["name"], self._root())
                    if os.path.isfile(t) and not self._file_ready_fast(t, int(f["size"])):
                        raise SetupError(
                            f"目标已存在同名但大小不符的文件：{t}。"
                            "确认要重新下载覆盖请勾选「覆盖已有文件」。", status=409)
            self._cancel = threading.Event()
            self._active_item = preset["id"]
            self._state = "downloading"
            self._current_file = ""
            self._done_files = 0
            self._total_files = len(preset["files"])
            self._downloaded_bytes = 0
            self._total_bytes = mc.total_bytes(preset)
            self._error = ""
            cancel = self._cancel
        th = threading.Thread(
            target=self._run_download,
            args=(preset, overwrite, source_base_url(source), cancel),
            name=f"model-download-{preset['id']}", daemon=True,
        )
        th.start()
        return True

    def cancel(self, item_id: str) -> bool:
        with self._lock:
            if self._state not in ("downloading", "verifying") or self._active_item != item_id:
                return False
            if self._cancel is not None:
                self._cancel.set()
            return True

    def _set_progress(self, **kw) -> None:
        with self._lock:
            for k, v in kw.items():
                setattr(self, "_" + k, v)

    def _check_disk_space(self, preset: dict, overwrite: bool) -> None:
        need = 0
        for f in preset["files"]:
            t = target_path_for(preset, f["name"], self._root())
            part = os.path.join(self._part_dir_for(preset), f["name"] + ".part")
            have_part = os.path.getsize(part) if os.path.isfile(part) else 0
            if not overwrite and self._file_ready_fast(t, int(f["size"])):
                continue
            need += max(0, int(f["size"]) - have_part)
        os.makedirs(self._root(), exist_ok=True)
        free = shutil.disk_usage(self._root()).free
        if free < need + MIN_FREE_DISK_MARGIN:
            raise SetupError(
                f"磁盘空间不足：还需约 {(need + MIN_FREE_DISK_MARGIN) / (1024**3):.1f} GB "
                f"（含预留），当前盘符剩余 {free / (1024**3):.1f} GB")

    def _run_download(self, preset: dict, overwrite: bool, base_url: str,
                      cancel: threading.Event) -> None:
        try:
            self._check_disk_space(preset, overwrite)
            part_dir = self._part_dir_for(preset)
            os.makedirs(part_dir, exist_ok=True)
            downloaded_sum = 0
            done_files = 0
            for f in preset["files"]:
                name = f["name"]
                target = target_path_for(preset, name, self._root())
                part = os.path.join(part_dir, name + ".part")
                self._set_progress(current_file=name)

                if not overwrite and self._file_ready_fast(target, int(f["size"])):
                    # 已存在同尺寸文件：若未校验过则补一次哈希确认
                    if self._hash_verified(target, f["sha256"]):
                        downloaded_sum += int(f["size"])
                        done_files += 1
                        self._set_progress(downloaded_bytes=downloaded_sum,
                                           done_files=done_files)
                        continue
                    if not overwrite:
                        raise SetupError(f"已有文件与官方哈希不符（未覆盖）：{target}")

                base_bytes = self._download_one(base_url, preset, f, part, cancel,
                                               downloaded_sum)
                downloaded_sum += int(f["size"])
                if cancel.is_set():
                    raise SetupError("已取消下载", status=499)
                self._set_progress(state="verifying", downloaded_bytes=downloaded_sum)
                actual_size = os.path.getsize(part) if os.path.isfile(part) else -1
                if actual_size != int(f["size"]):
                    try:
                        os.remove(part)
                    except OSError:
                        pass
                    raise SetupError(
                        f"{name} 大小校验失败：期望 {f['size']} 字节，实际 {actual_size} 字节")
                if _sha256_file(part) != f["sha256"]:
                    try:
                        os.remove(part)
                    except OSError:
                        pass
                    raise SetupError(f"{name} SHA256 校验失败，已删除损坏的临时文件，请重新下载")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.replace(part, target)
                # 记录哈希缓存，避免后续重复哈希大文件
                st = os.stat(target)
                key = os.path.normcase(os.path.abspath(target))
                self._verified_mem[key] = (st.st_size, st.st_mtime_ns, f["sha256"])
                cache = self._load_cache()
                cache[key] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns,
                              "sha256": f["sha256"], "verified_at": time.time()}
                self._save_cache(cache)
                done_files += 1
                self._set_progress(done_files=done_files, state="downloading")

            # 相似度多文件全部就位（若已有目录则逐文件原子替换已校验文件）
            self._set_progress(state="done", current_file="",
                               downloaded_bytes=self._total_bytes)
        except SetupError as e:
            state = "cancelled" if cancel.is_set() or e.status == 499 else "error"
            self._set_progress(state=state, error=str(e))
        except Exception as e:  # noqa: BLE001
            self._set_progress(state="error",
                               error=f"下载失败：{type(e).__name__}: {e}")

    def _download_one(self, base_url: str, preset: dict, f: dict, part: str,
                      cancel: threading.Event, prior_bytes: int) -> int:
        expected = int(f["size"])
        url = file_url(base_url, preset, f["name"])
        offset = os.path.getsize(part) if os.path.isfile(part) else 0
        headers = {"Range": f"bytes={offset}-"} if offset > 0 else {}
        with _http_client() as client:
            with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code == 416 and offset == expected:
                    return offset
                if resp.status_code >= 400:
                    raise SetupError(f"下载 HTTP {resp.status_code}：{url}")
                append = False
                if offset > 0 and resp.status_code == 206:
                    append = True
                else:
                    offset = 0

                mode = "ab" if append else "wb"
                written_total = offset
                last_report = offset
                with open(part, mode) as out:
                    for chunk in resp.iter_bytes(CHUNK_BYTES):
                        if cancel.is_set():
                            raise SetupError("已取消下载", status=499)
                        out.write(chunk)
                        written_total += len(chunk)
                        if written_total - last_report >= CANCEL_CHECK_BYTES:
                            self._set_progress(downloaded_bytes=prior_bytes + written_total)
                            last_report = written_total
                self._set_progress(downloaded_bytes=prior_bytes + written_total)
        return expected

    # -- 源连通性探测（仅显式触发） --------------------------------------

    def probe_source(self, item_id: str, source: str) -> dict:
        preset = mc.get_preset(item_id)
        if preset is None:
            raise SetupError(f"未知的模型条目：{item_id}")
        base = source_base_url(source)
        url = f"{base}/{preset['repo']}/resolve/{preset['revision']}/{preset['files'][0]['name']}"
        t0 = time.time()
        try:
            with _http_client() as client:
                req = client.build_request("HEAD", url)
                resp = client.send(req, follow_redirects=True)
                if resp.status_code == 405 or resp.status_code == 403:
                    # 有些镜像不支持 HEAD，退化为 1 字节范围 GET
                    with client.stream("GET", url, headers={"Range": "bytes=0-0"}) as r2:
                        code = r2.status_code
                else:
                    code = resp.status_code
        except httpx.HTTPError as e:
            return {"reachable": False, "latency_ms": int((time.time() - t0) * 1000),
                    "error": f"{type(e).__name__}：无法连接该源"}
        ms = int((time.time() - t0) * 1000)
        ok = 200 <= code < 400
        return {"reachable": ok, "status_code": code, "latency_ms": ms,
                "source": source,
                "error": "" if ok else f"该源返回 HTTP {code}（可能缺少此第三方量化仓库）"}

    # -- 相似度独立环境一键脚本（固定参数） -------------------------------

    def similarity_env_snapshot(self) -> dict:
        with self._sim_lock:
            return dict(self._sim_env)

    def start_similarity_env(self) -> bool:
        with self._sim_lock:
            if self._sim_env.get("running"):
                raise SetupError("相似度独立环境正在配置中，请稍候", status=409)
            self._sim_env = {"running": True, "exit_code": None,
                             "log_tail": "", "started_at": time.time(),
                             "finished_at": 0.0}
        th = threading.Thread(target=self._run_similarity_env,
                              name="similarity-env-setup", daemon=True)
        th.start()
        return True

    def _run_similarity_env(self) -> None:
        script = os.path.join(PLUGIN_DIR, "scripts", "setup_similarity_env.ps1")
        shell = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        cmd = [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script]
        log_tail = ""
        code = -1
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                cwd=PLUGIN_DIR, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            assert proc.stdout is not None
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace")
                log_tail = (log_tail + line)[-4096:]
                with self._sim_lock:
                    self._sim_env["log_tail"] = log_tail
            code = proc.wait()
        except Exception as e:  # noqa: BLE001
            log_tail = (log_tail + f"\n启动失败: {type(e).__name__}: {e}")[-4096:]
        with self._sim_lock:
            self._sim_env.update({"running": False, "exit_code": code,
                                  "log_tail": log_tail, "finished_at": time.time()})
