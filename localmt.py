"""Lifecycle manager for the local MT worker process.

`localmt_worker.py` is a separate process holding a multi-GB GGUF model. This module owns
its lifetime: lazy start on first request, reuse while warm, explicit unload, and rebuild
after a crash. It also measures the worker's actual memory/VRAM so the UI can show real
numbers rather than an estimate.

Why a subprocess at all: llama.cpp's model weights cannot be freed reliably from inside a
long-lived host process (ComfyUI). Terminating the process is the only guarantee that the
several GB of VRAM actually come back — the same reasoning behind `recaption.py`, except
that translation is per-sentence so the process is kept warm between requests.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

# 默认空闲卸载 120s（用户 2026-11-26 指定）。太短会频繁重吃 ~7s 加载，
# 太长会一直占着约 4.5GB 显存影响出图。可被 editor_config.json 覆盖。
DEFAULT_IDLE_TIMEOUT = 120.0

# 模型文件 4.8GB。实测（2026-11-26，RTX 5060 Laptop 8GB）：加载并推理后空闲显存
# 从 5.98GB 掉到 0.35GB —— 实际占用约 5.6GB；进程退出后回到 6.00GB，归还干净。
#
# 预检阈值取 5.8GB 而不是「模型大小 + 一点余量」：实测 5.6GB 占用之外还要留
# KV cache 与临时分配的空间，卡着 5.5GB 放行会在推理中途 OOM，报错更难看。
MIN_FREE_VRAM_GB = 5.8

WORKER_FILE = "localmt_worker.py"

# 单句翻译的响应超时。实测 1–2s/句，但首句含 KV cache 预热，给足余量。
REQUEST_TIMEOUT = 180.0
# 加载超时：实测 7s，但冷盘/杀软扫描下可能到 60s+。
LOAD_TIMEOUT = 300.0


class LocalMTError(Exception):
    """A failure with a message meant for the user."""


def _worker_script() -> str:
    # 用 __file__ 定位而非模块级 PLUGIN_DIR：测试会临时改写后者。
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), WORKER_FILE)


def _proc_memory_mb(pid: int) -> tuple[float, float | None]:
    """(rss_mb, vram_mb) for one pid.

    RSS comes from psutil and is always available. VRAM is best-effort and returns
    None when it cannot be determined — reporting 0.0 would be a lie that looks like
    "the model uses no VRAM", which is worse than admitting we do not know.

    Why this is not simply NVML: on Windows/WDDM `nvidia-smi` reports `[N/A]` for
    per-process memory, and `pynvml` is not installed in this venv. The Windows
    performance counter (PDH, "GPU Process Memory") is the only per-process source
    that actually works here — the same conclusion the lazy resource panel reached.
    """
    rss = 0.0
    try:
        import psutil

        rss = psutil.Process(pid).memory_info().rss / (1024 ** 2)
    except Exception:  # noqa: BLE001 - missing psutil or dead pid
        pass

    vram = _proc_vram_pdh(pid)
    if vram is None:
        vram = _proc_vram_nvml(pid)
    return rss, vram


def _proc_vram_pdh(pid: int) -> float | None:
    """Per-process dedicated VRAM via Windows PDH counters. None when unavailable.

    `PdhAddEnglishCounterW` is called with explicitly declared argtypes: without them
    ctypes assumes C int for pointer arguments and truncates the 64-bit handle, which
    fails silently and looks exactly like "no data".
    """
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        pdh = ctypes.WinDLL("pdh.dll")
    except Exception:  # noqa: BLE001
        return None

    PDH_FMT_LARGE = 0x00000400
    PDH_FMT_NOSCALE = 0x00001000
    PDH_MORE_DATA = 0x800007D2

    def _ok(rc: int) -> bool:
        """PDH status codes are unsigned 32-bit.

        `wintypes.LONG` is *signed*, so PDH_MORE_DATA (0x800007D2) comes back as
        -2147481646 and comparing it against the positive constant is always False.
        That silently looked like "no GPU counters on this machine".
        """
        return (rc & 0xFFFFFFFF) == 0

    def _is_more_data(rc: int) -> bool:
        return (rc & 0xFFFFFFFF) == PDH_MORE_DATA

    class _FmtVal(ctypes.Structure):
        _fields_ = [("CStatus", wintypes.DWORD), ("_pad", wintypes.DWORD),
                    ("largeValue", ctypes.c_longlong)]

    try:
        pdh.PdhExpandWildCardPathW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
        pdh.PdhExpandWildCardPathW.restype = wintypes.LONG
        pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t,
                                      ctypes.POINTER(wintypes.HANDLE)]
        pdh.PdhOpenQueryW.restype = wintypes.LONG
        pdh.PdhAddEnglishCounterW.argtypes = [
            wintypes.HANDLE, wintypes.LPCWSTR, ctypes.c_size_t,
            ctypes.POINTER(wintypes.HANDLE)]
        pdh.PdhAddEnglishCounterW.restype = wintypes.LONG
        pdh.PdhCollectQueryData.argtypes = [wintypes.HANDLE]
        pdh.PdhCollectQueryData.restype = wintypes.LONG
        pdh.PdhGetFormattedCounterValue.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(_FmtVal)]
        pdh.PdhGetFormattedCounterValue.restype = wintypes.LONG
        pdh.PdhCloseQuery.argtypes = [wintypes.HANDLE]
        pdh.PdhCloseQuery.restype = wintypes.LONG

        counter = "\\GPU Process Memory(pid_%d*)\\Dedicated Usage" % pid
        size = wintypes.DWORD(0)
        if not _is_more_data(pdh.PdhExpandWildCardPathW(None, counter, None,
                                                        ctypes.byref(size), 0)):
            return None
        buf = ctypes.create_unicode_buffer(max(size.value, 2))
        if not _ok(pdh.PdhExpandWildCardPathW(None, counter, buf,
                                              ctypes.byref(size), 0)):
            return None
        paths = [p for p in buf[:].split("\x00") if p]
        if not paths:
            return None

        query = wintypes.HANDLE()
        if not _ok(pdh.PdhOpenQueryW(None, 0, ctypes.byref(query))):
            return None
        total = 0.0
        try:
            handles = []
            for path in paths:
                hc = wintypes.HANDLE()
                if _ok(pdh.PdhAddEnglishCounterW(query, path, 0,
                                                 ctypes.byref(hc))):
                    handles.append(hc)
            if not handles:
                return None
            # 计数器需要两个采样点才有值；第一次只建基线
            pdh.PdhCollectQueryData(query)
            time.sleep(0.05)
            if not _ok(pdh.PdhCollectQueryData(query)):
                return None
            for hc in handles:
                val = _FmtVal()
                if _ok(pdh.PdhGetFormattedCounterValue(
                        hc, PDH_FMT_LARGE | PDH_FMT_NOSCALE, None,
                        ctypes.byref(val))):
                    total += float(val.largeValue)
        finally:
            pdh.PdhCloseQuery(query)
        return total / (1024 ** 2) if total > 0 else None
    except Exception:  # noqa: BLE001
        return None


def _proc_vram_nvml(pid: int) -> float | None:
    """NVML fallback. Returns None when the driver reports nothing usable."""
    try:
        import pynvml  # type: ignore

        pynvml.nvmlInit()
        try:
            for i in range(pynvml.nvmlDeviceGetCount()):
                handle = pynvml.nvmlDeviceGetHandleByIndex(i)
                for fn_name in ("nvmlDeviceGetComputeRunningProcesses_v3",
                                "nvmlDeviceGetComputeRunningProcesses_v2",
                                "nvmlDeviceGetComputeRunningProcesses"):
                    fn = getattr(pynvml, fn_name, None)
                    if fn is None:
                        continue
                    try:
                        procs = list(fn(handle) or [])
                    except Exception:  # noqa: BLE001
                        continue
                    for p in procs:
                        if int(getattr(p, "pid", -1)) == pid:
                            used = int(getattr(p, "usedGpuMemory", 0) or 0)
                            # WDDM 下这个字段常是 0 或极大哨兵值，两者都不可信
                            if 0 < used < (1 << 62):
                                return used / (1024 ** 2)
                    break
        finally:
            pynvml.nvmlShutdown()
    except Exception:  # noqa: BLE001
        pass
    return None


def probe_free_vram_gb() -> float | None:
    """Free VRAM in GB, or None when it cannot be determined."""
    try:
        import pynvml  # type: ignore

        pynvml.nvmlInit()
        try:
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            return pynvml.nvmlDeviceGetMemoryInfo(handle).free / (1024 ** 3)
        finally:
            pynvml.nvmlShutdown()
    except Exception:  # noqa: BLE001
        pass
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        )
        if out.returncode == 0 and out.stdout.strip():
            return float(out.stdout.strip().splitlines()[0]) / 1024.0
    except Exception:  # noqa: BLE001
        pass
    return None


def probe_used_vram_gb() -> float | None:
    """Total VRAM in use by everything, in GB. The fallback when per-process is opaque."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        )
        if out.returncode == 0 and out.stdout.strip():
            return float(out.stdout.strip().splitlines()[0]) / 1024.0
    except Exception:  # noqa: BLE001
        pass
    return None


class LocalMT:
    """Owns one worker process. All public methods are thread-safe."""

    def __init__(self, model_path: str, idle_timeout: float = DEFAULT_IDLE_TIMEOUT,
                 n_ctx: int = 4096, n_gpu_layers: int = -1,
                 min_free_vram_gb: float | None = None):
        self.model_path = model_path
        self.idle_timeout = float(idle_timeout or DEFAULT_IDLE_TIMEOUT)
        self.n_ctx = int(n_ctx)
        self.n_gpu_layers = int(n_gpu_layers)
        # None = 兼容旧默认 5.8 GB；0 = 跳过预检；正数 = 自定义阈值（小模型/手动覆盖）
        self.min_free_vram_gb = (float(min_free_vram_gb)
                                 if min_free_vram_gb is not None else MIN_FREE_VRAM_GB)
        self._proc: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._req_id = 0
        self._loaded_at = 0.0
        self._last_used = 0.0
        self._last_error = ""

    # -- 内部 ------------------------------------------------------------

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _kill(self) -> None:
        """Terminate and reap. Always called under the lock."""
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        finally:
            # 必须 wait，否则在 Windows 上留下僵尸句柄；也顺带回收管道
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except Exception:  # noqa: BLE001
                    pass

    def _start(self) -> None:
        """Spawn the worker and wait for its ready line. Called under the lock."""
        if not os.path.isfile(self.model_path):
            raise LocalMTError(f"模型文件不存在：{self.model_path}")

        min_free = self.min_free_vram_gb
        free = probe_free_vram_gb() if min_free > 0 else None
        if min_free > 0 and free is not None and free < min_free:
            raise LocalMTError(
                f"显存不足：当前空闲 {free:.1f} GB，当前模型预检要求约 {min_free:.1f} GB。"
                f"请先卸载出图模型、换更小的模型档，或在「模型准备」里调低预检阈值。")

        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                [sys.executable, "-I", _worker_script(),
                 "--model", self.model_path,
                 "--n-ctx", str(self.n_ctx),
                 "--n-gpu-layers", str(self.n_gpu_layers),
                 "--idle-timeout", str(self.idle_timeout),
                 "--min-free-vram-gb", str(min_free)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True, encoding="utf-8", bufsize=1,
                creationflags=creationflags,
            )
        except OSError as e:
            raise LocalMTError(f"无法启动翻译子进程：{e}") from e

        self._proc = proc
        try:
            ready = self._read_line(LOAD_TIMEOUT)
        except LocalMTError:
            self._kill()
            raise
        if not ready or not ready.get("ready"):
            err = (ready or {}).get("error") or "子进程未报告就绪"
            self._kill()
            code = (ready or {}).get("code")
            hint = "（显存不足）" if code == "oom" else ""
            raise LocalMTError(f"{err}{hint}")

        self._loaded_at = time.time()
        self._last_used = time.time()
        self._last_error = ""

    def _read_line(self, timeout: float) -> dict:
        """Read one protocol line, skipping anything unparseable.

        The worker redirects fd 1 to stderr at startup so stdout should carry only
        protocol lines — but a crash or a triple-forked C library can still inject
        noise, and dropping one bad line is far better than failing the request.
        """
        proc = self._proc
        if proc is None or proc.stdout is None:
            raise LocalMTError("子进程未运行")
        deadline = time.time() + timeout
        while time.time() < deadline:
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    raise LocalMTError(self._crash_message())
                continue
            line = line.strip()
            if not line:
                continue
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
        raise LocalMTError("翻译子进程响应超时")

    def _crash_message(self) -> str:
        detail = ""
        try:
            if self._proc is not None and self._proc.stderr is not None:
                tail = self._proc.stderr.read() or ""
                lines = [ln for ln in tail.strip().splitlines() if ln.strip()]
                detail = lines[-1][:300] if lines else ""
        except Exception:  # noqa: BLE001
            pass
        base = "翻译子进程已退出"
        return f"{base}：{detail}" if detail else base

    # -- 对外 ------------------------------------------------------------

    def translate(self, text: str, to_lang: str = "zh") -> str:
        """Translate one string. Starts the worker if needed; serialised by the lock."""
        with self._lock:
            if not self._alive():
                self._start()
            self._req_id += 1
            req_id = self._req_id
            proc = self._proc
            assert proc is not None and proc.stdin is not None
            try:
                proc.stdin.write(json.dumps(
                    {"id": req_id, "op": "translate", "text": text,
                     "to": to_lang}, ensure_ascii=False) + "\n")
                proc.stdin.flush()
            except (BrokenPipeError, OSError) as e:
                self._kill()
                raise LocalMTError(f"翻译子进程写入失败：{e}") from e

            self._last_used = time.time()
            try:
                resp = self._read_line(REQUEST_TIMEOUT)
            except LocalMTError:
                self._kill()
                raise
            if resp.get("id") != req_id:
                # 协议串位：宁可失败也不要返回别人的译文
                self._kill()
                raise LocalMTError(
                    f"翻译结果与请求不匹配（期望 {req_id}，收到 {resp.get('id')}）")
            if not resp.get("ok"):
                msg = resp.get("error") or "未知错误"
                self._last_error = msg
                raise LocalMTError(msg)
            return str(resp.get("translated") or "")

    def unload(self) -> None:
        """Stop the worker now and give the resources back."""
        with self._lock:
            self._kill()

    @property
    def loaded(self) -> bool:
        """Whether a model is resident right now. Cheap — no subprocess, no stats.

        `status()` would also answer this, but it shells out to nvidia-smi twice
        (~100 ms total). Callers that only need the boolean use this instead.
        """
        with self._lock:
            return self._alive()

    def ensure_loaded(self) -> None:
        """Warm the model up now instead of waiting for the first translate()."""
        with self._lock:
            if not self._alive():
                self._start()

    def quick_status(self) -> dict:
        """Non-blocking snapshot for the environment panel. Never starts the worker.

        Loading and translating hold the same lock. A busy snapshot says so instead of
        waiting behind a multi-minute request, and deliberately skips memory probes.
        """
        if not self._lock.acquire(blocking=False):
            return {"loaded": None, "busy": True, "unload_in_seconds": None}
        try:
            alive = self._alive()
            now = time.time()
            idle = (now - self._last_used) if alive and self._last_used else 0.0
            return {
                "loaded": alive,
                "busy": False,
                "unload_in_seconds": (round(max(0.0, self.idle_timeout - idle), 1)
                                      if alive else None),
            }
        finally:
            self._lock.release()

    def status(self) -> dict:
        """Describe the worker. Must not start it."""
        with self._lock:
            alive = self._alive()
            pid = self._proc.pid if alive and self._proc else 0
            rss: float | None = 0.0 if not pid else None
            vram: float | None = 0.0 if not pid else None
            if pid:
                rss, vram = _proc_memory_mb(pid)
            free_gb = probe_free_vram_gb()
            used_gb = probe_used_vram_gb()
            now = time.time()
            idle = (now - self._last_used) if alive and self._last_used else 0.0
            return {
                "loaded": alive,
                "model": self.model_path,
                "model_exists": os.path.isfile(self.model_path),
                "pid": pid,
                # ram_mb 是子进程 RSS。注意 llama.cpp 把权重放显存，RSS 只有几十 MB，
                # 所以这个数不代表模型规模。
                "ram_mb": round(rss, 1) if rss is not None else None,
                # vram_mb 为 None 表示这台机器读不到「单进程显存」：
                # Windows/WDDM 下 nvidia-smi 的 per-process 是 [N/A]，PDH 的
                # GPU Process Memory 也不一定覆盖 llama.cpp 的分配。
                # 这时界面改用整机已用显存来判断占用，不编造一个 0。
                "vram_mb": round(vram, 1) if vram is not None else None,
                "vram_measurable": vram is not None,
                "vram_used_gb": round(used_gb, 2) if used_gb is not None else None,
                "idle_seconds": round(idle, 1),
                "idle_timeout": self.idle_timeout,
                "min_free_vram_gb": self.min_free_vram_gb,
                "unload_in_seconds": (round(max(0.0, self.idle_timeout - idle), 1)
                                      if alive else None),
                "uptime_seconds": (round(now - self._loaded_at, 1)
                                   if alive and self._loaded_at else 0.0),
                "last_error": self._last_error,
                "free_vram_gb": (lambda v: round(v, 2) if v is not None else None)(
                    free_gb),
            }
