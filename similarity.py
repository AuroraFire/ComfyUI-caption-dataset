"""图像相似度：嵌入索引缓存、向量检索与模型子进程生命周期。

模型是腾讯微信视觉团队的 WeMM-Embedding-Omni-0.9B（BF16、1024 维、Apache-2.0）。
它要求精确的 `transformers==5.11.0`，所以跑在项目自己的独立 venv
（`<ComfyUI>/.venv_similarity`）里，由 `similarity_worker.py` 子进程加载——绝不改
ComfyUI 共享环境的依赖版本，进程退出也能可靠归还显存。

索引存在 `runtime/image_embeddings/<root 哈希>.npz`，内嵌模型/维度/预处理版本
与每张图的 `(mtime_ns, size)` 指纹。构建只重算新增或变化的图；删除的图自动剔除。
数据集目录本身不落任何相似度文件。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time

import numpy as np

MODEL_ID = "tencent/WeMM-Embedding-Omni-0.9B"
EMBEDDING_DIM = 1024
# 模型处理器在加载时硬校验这个版本；setup 脚本与 envcheck 都以此为准。
REQUIRED_TRANSFORMERS = "5.11.0"
# 预处理/推理约定变了就改这个值：旧索引会被判过期并整份重建。
PREPROCESS_VERSION = "wemm-0.9b-image-v1"

DEFAULT_IDLE_TIMEOUT = 120.0
WORKER_FILE = "similarity_worker.py"
INDEX_SUBDIR = "image_embeddings"

# 模型加载：冷盘 + 杀软扫描下可能很久；单张嵌入给足余量（实测未知，宁宽勿严）。
LOAD_TIMEOUT = 600.0
REQUEST_TIMEOUT = 300.0


class SimilarityError(Exception):
    """A failure with a message meant for the user."""


# --------------------------------------------------------------------------- #
# 索引文件
# --------------------------------------------------------------------------- #

def index_path(runtime_dir: str, root: str) -> str:
    """按数据集 root 的规范路径哈希得出索引文件路径。"""
    key = os.path.normcase(os.path.abspath(root)).encode("utf-8")
    digest = hashlib.sha1(key).hexdigest()
    return os.path.join(runtime_dir, INDEX_SUBDIR, digest + ".npz")


def scan_images(root: str, exts) -> dict:
    """列出数据集里的图片及其 `(mtime_ns, size)` 指纹，顺序与 `_pair` 一致。"""
    exts_norm = {e.lower() if str(e).startswith(".") else "." + str(e).lower()
                 for e in exts}
    images: dict[str, dict] = {}
    try:
        with os.scandir(root) as it:
            for entry in it:
                try:
                    if not entry.is_file():
                        continue
                    st = entry.stat()
                except OSError:
                    continue
                stem, ext = os.path.splitext(entry.name)
                if ext.lower() not in exts_norm:
                    continue
                images[stem] = {
                    "image": entry.name,
                    "path": entry.path,
                    "mtime_ns": int(st.st_mtime_ns),
                    "size": int(st.st_size),
                }
    except OSError as e:
        raise SimilarityError(f"读取数据集目录失败：{e}") from e
    return {stem: images[stem]
            for stem in sorted(images, key=lambda s: (len(s), s))}


def load_index(path: str) -> dict | None:
    """读索引。缺失、损坏或形状不对一律当作 None（调用方会重建）。"""
    if not os.path.isfile(path):
        return None
    try:
        with np.load(path, allow_pickle=False) as z:
            stems = [str(s) for s in z["stems"].tolist()]
            vectors = np.asarray(z["vectors"], dtype=np.float32)
            mtimes = np.asarray(z["mtimes"], dtype=np.int64)
            sizes = np.asarray(z["sizes"], dtype=np.int64)
            model = str(z["model"].item())
            dim = int(z["dim"].item())
            preprocess = str(z["preprocess"].item())
    except Exception:  # noqa: BLE001 —— 损坏的索引视为缺失，不让检索报错
        return None

    n = len(stems)
    if (vectors.ndim != 2 or vectors.shape[0] != n or vectors.shape[1] != dim
            or len(mtimes) != n or len(sizes) != n or not np.isfinite(vectors).all()):
        return None
    if n:
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if (norms <= 0).any():
            return None
        # 读回时统一再归一化一次，余弦相似度不依赖写入时的小数误差。
        vectors = (vectors / norms).astype(np.float32)
    return {
        "stems": stems,
        "vectors": vectors,
        "mtimes": mtimes,
        "sizes": sizes,
        "model": model,
        "dim": dim,
        "preprocess": preprocess,
    }


def save_index(path: str, data: dict) -> None:
    """原子写：先写 .tmp 再 replace，中途失败不动旧文件。"""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        np.savez(
            f,
            stems=np.array(data["stems"], dtype=str),
            vectors=np.asarray(data["vectors"], dtype=np.float32),
            mtimes=np.asarray(data["mtimes"], dtype=np.int64),
            sizes=np.asarray(data["sizes"], dtype=np.int64),
            model=np.array(str(data["model"])),
            dim=np.array(int(data["dim"]), dtype=np.int64),
            preprocess=np.array(str(data["preprocess"])),
        )
    os.replace(tmp, path)


def index_status(index: dict | None, images: dict, *, model: str, dim: int,
                 preprocess: str) -> dict:
    """索引相对当前图片是 ready / stale / missing，以及差在哪几类。"""
    if index is None:
        return {"state": "missing", "count": 0, "reason": "",
                "missing": len(images), "changed": 0, "removed": 0}
    count = len(index["stems"])
    if index["model"] != model or index["dim"] != dim:
        return {"state": "stale", "count": count, "reason": "model_changed",
                "missing": 0, "changed": 0, "removed": 0}
    if index["preprocess"] != preprocess:
        return {"state": "stale", "count": count, "reason": "preprocess_changed",
                "missing": 0, "changed": 0, "removed": 0}
    lookup = {stem: i for i, stem in enumerate(index["stems"])}
    missing = 0
    changed = 0
    for stem, info in images.items():
        i = lookup.get(stem)
        if i is None:
            missing += 1
            continue
        if (int(index["mtimes"][i]) != info["mtime_ns"]
                or int(index["sizes"][i]) != info["size"]):
            changed += 1
    removed = sum(1 for stem in index["stems"] if stem not in images)
    if missing or changed or removed:
        return {"state": "stale", "count": count, "reason": "images_changed",
                "missing": missing, "changed": changed, "removed": removed}
    return {"state": "ready", "count": count, "reason": "",
            "missing": 0, "changed": 0, "removed": 0}


def plan_build(images: dict, old_index: dict | None, *, model: str, dim: int,
               preprocess: str, force: bool = False):
    """Return (reusable_rows, todo_stems).

    reusable_rows: {stem: row_index in old_index}，模型/维度/预处理一致且指纹没变。
    todo_stems: 需要重新嵌入的 stem，顺序沿用 images。
    """
    meta_ok = (old_index is not None
               and old_index["model"] == model
               and old_index["dim"] == dim
               and old_index["vectors"].shape[1] == dim
               and old_index["preprocess"] == preprocess)
    reusable: dict[str, int] = {}
    todo: list[str] = []
    if meta_ok and not force:
        lookup = {stem: i for i, stem in enumerate(old_index["stems"])}
        for stem, info in images.items():
            i = lookup.get(stem)
            if (i is not None
                    and int(old_index["mtimes"][i]) == info["mtime_ns"]
                    and int(old_index["sizes"][i]) == info["size"]):
                reusable[stem] = i
            else:
                todo.append(stem)
    else:
        todo = list(images.keys())
    return reusable, todo


def build_index(images: dict, old_index: dict | None, embed_one, *, model: str,
                dim: int, preprocess: str, force: bool = False,
                on_progress=None) -> dict:
    """按增量计划拼出新索引。

    embed_one(path) -> list[float]。todo 为空时不会调用它（仅剔除/改名不启动模型）。
    on_progress(done, total, stem) 只在真正嵌入时回调。
    """
    reusable, todo = plan_build(images, old_index, model=model, dim=dim,
                                preprocess=preprocess, force=force)
    total = len(todo)
    done = 0
    old_vectors = old_index["vectors"] if old_index is not None else None
    vec_list = []
    stems = []
    mtimes = []
    sizes = []
    for stem, info in images.items():
        stems.append(stem)
        mtimes.append(info["mtime_ns"])
        sizes.append(info["size"])
        row = reusable.get(stem)
        if row is not None and old_vectors is not None:
            vec_list.append(old_vectors[row])
            continue
        if embed_one is None:
            raise SimilarityError(f"缺少嵌入函数，无法处理：{stem}")
        raw = np.asarray(embed_one(info["path"]), dtype=np.float32).reshape(-1)
        if raw.size != dim:
            raise SimilarityError(f"模型返回了 {raw.size} 维向量，期望 {dim} 维")
        norm = float(np.linalg.norm(raw))
        if not np.isfinite(norm) or norm <= 0:
            raise SimilarityError("模型返回了无效向量（零向量或非有限值）")
        vec_list.append((raw / norm).astype(np.float32))
        done += 1
        if on_progress is not None:
            on_progress(done, total, stem)
    vectors = (np.stack(vec_list).astype(np.float32) if vec_list
               else np.zeros((0, dim), dtype=np.float32))
    return {
        "stems": stems,
        "vectors": vectors,
        "mtimes": np.asarray(mtimes, dtype=np.int64),
        "sizes": np.asarray(sizes, dtype=np.int64),
        "model": model,
        "dim": dim,
        "preprocess": preprocess,
    }


def scores_for(index: dict, ref_stem: str) -> dict[str, float]:
    """参照图与全库每张图的余弦相似度（四位小数；参照图自己固定 1.0）。"""
    stems = index["stems"]
    try:
        i = stems.index(ref_stem)
    except ValueError as e:
        raise SimilarityError(f"索引里没有这张图片：{ref_stem}") from e
    sims = np.clip(index["vectors"] @ index["vectors"][i], -1.0, 1.0)
    out: dict[str, float] = {}
    for stem, score in zip(stems, sims.tolist()):
        out[stem] = 1.0 if stem == ref_stem else round(float(score), 4)
    return out


def find_groups(index: dict, threshold: float) -> list[dict]:
    """按阈值做单链接聚类，只返回成员 ≥2 的组。

    组按规模降序（同规模按代表在索引里的位置）；组内按索引顺序（编号升序），
    首个成员即代表。每个成员的分数是组内与其他成员的最大余弦相似度。
    """
    stems = index["stems"]
    n = len(stems)
    if n < 2:
        return []
    vectors = index["vectors"]
    sim = vectors @ vectors.T
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(n):
        hits = np.flatnonzero(sim[i, i + 1:] >= threshold) + (i + 1)
        for j in hits.tolist():
            union(i, j)

    buckets: dict[int, list[int]] = {}
    for i in range(n):
        buckets.setdefault(find(i), []).append(i)

    pos = {stem: i for i, stem in enumerate(stems)}
    groups = []
    for idxs in buckets.values():
        if len(idxs) < 2:
            continue
        idxs = sorted(idxs)
        members = [stems[i] for i in idxs]
        sub = sim[np.ix_(idxs, idxs)].copy()
        np.fill_diagonal(sub, -np.inf)
        maxes = np.clip(sub.max(axis=1), -1.0, 1.0)
        groups.append({
            "representative": members[0],
            "stems": members,
            "scores": {members[k]: round(float(maxes[k]), 4)
                       for k in range(len(members))},
            "size": len(members),
        })
    groups.sort(key=lambda g: (-g["size"], pos[g["representative"]]))
    return groups


def model_dir_ready(model_dir: str) -> bool:
    """模型目录是否有 config.json 与至少一个非空 .safetensors 权重。"""
    if not model_dir or not os.path.isdir(model_dir):
        return False
    if not os.path.isfile(os.path.join(model_dir, "config.json")):
        return False
    try:
        names = os.listdir(model_dir)
    except OSError:
        return False
    for name in names:
        if not name.endswith(".safetensors"):
            continue
        try:
            if os.path.getsize(os.path.join(model_dir, name)) > 0:
                return True
        except OSError:
            continue
    return False


# --------------------------------------------------------------------------- #
# Worker 子进程管理
# --------------------------------------------------------------------------- #

class ImageSimilarity:
    """Owns one similarity worker process. All public methods are thread-safe."""

    def __init__(self, python_path: str, model_dir: str,
                 idle_timeout: float = DEFAULT_IDLE_TIMEOUT):
        self.python_path = python_path
        self.model_dir = model_dir
        self.idle_timeout = float(idle_timeout or DEFAULT_IDLE_TIMEOUT)
        self._proc: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._req_id = 0
        self._loaded_at = 0.0
        self._last_used = 0.0
        self._last_error = ""
        self._stderr_lines: list[str] = []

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

    def _worker_script(self) -> str:
        return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            WORKER_FILE)

    def _validate_paths(self) -> None:
        if not self.python_path or not os.path.isfile(self.python_path):
            raise SimilarityError(
                f"相似度运行环境不存在：{self.python_path or '(未配置)'}。"
                f"请先运行 scripts/setup_similarity_env.ps1 创建独立 venv。")
        if not model_dir_ready(self.model_dir):
            raise SimilarityError(
                f"相似度模型不存在或不完整：{self.model_dir}。"
                f"请下载 {MODEL_ID} 的 BF16 权重到该目录。")

    def _start(self) -> None:
        """Spawn the worker and wait for its ready line. Called under the lock."""
        self._validate_paths()
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                [self.python_path, "-I", self._worker_script(),
                 "--model", self.model_dir,
                 "--idle-timeout", str(self.idle_timeout)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True, encoding="utf-8", bufsize=1,
                creationflags=creationflags,
            )
        except OSError as e:
            raise SimilarityError(f"无法启动相似度子进程：{e}") from e

        self._proc = proc
        self._stderr_lines = []
        # 持续排空 stderr：transformers 加载横幅/警告不少，Windows 管道缓冲区
        # 写满会让子进程卡在写 stderr 上、永远发不出 ready 行（死锁）。
        def _drain_stderr() -> None:
            try:
                for line in proc.stderr:
                    self._stderr_lines.append(line.rstrip())
                    if len(self._stderr_lines) > 30:
                        del self._stderr_lines[:10]
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_drain_stderr, name="similarity-stderr",
                         daemon=True).start()
        try:
            ready = self._read_line(LOAD_TIMEOUT)
        except SimilarityError:
            self._kill()
            raise
        if not ready or not ready.get("ready"):
            err = (ready or {}).get("error") or "相似度子进程未报告就绪"
            self._kill()
            raise SimilarityError(err)

        self._loaded_at = time.time()
        self._last_used = time.time()
        self._last_error = ""

    def _read_line(self, timeout: float) -> dict:
        """Read one protocol line, skipping anything unparseable."""
        proc = self._proc
        if proc is None or proc.stdout is None:
            raise SimilarityError("相似度子进程未运行")
        deadline = time.time() + timeout
        while time.time() < deadline:
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    raise SimilarityError(self._crash_message())
                continue
            line = line.strip()
            if not line:
                continue
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
        raise SimilarityError("相似度子进程响应超时")

    def _crash_message(self) -> str:
        lines = [ln for ln in self._stderr_lines if ln.strip()]
        detail = lines[-1][:300] if lines else ""
        base = "相似度子进程已退出"
        return f"{base}：{detail}" if detail else base

    # -- 对外 ------------------------------------------------------------

    def embed_image(self, image_path: str) -> list[float]:
        """嵌入一张图片。按需启动 worker；串行化由锁保证。"""
        with self._lock:
            if not self._alive():
                self._start()
            self._req_id += 1
            req_id = self._req_id
            proc = self._proc
            assert proc is not None and proc.stdin is not None
            try:
                proc.stdin.write(json.dumps(
                    {"id": req_id, "op": "embed", "path": image_path},
                    ensure_ascii=False) + "\n")
                proc.stdin.flush()
            except (BrokenPipeError, OSError) as e:
                self._kill()
                raise SimilarityError(f"相似度子进程写入失败：{e}") from e

            self._last_used = time.time()
            try:
                resp = self._read_line(REQUEST_TIMEOUT)
            except SimilarityError:
                self._kill()
                raise
            if resp.get("id") != req_id:
                self._kill()
                raise SimilarityError(
                    f"相似度结果与请求不匹配（期望 {req_id}，收到 {resp.get('id')}）")
            if not resp.get("ok"):
                msg = resp.get("error") or "未知错误"
                self._last_error = msg
                raise SimilarityError(msg)
            vector = resp.get("vector")
            if not isinstance(vector, list) or not vector:
                self._last_error = "模型返回了空向量"
                raise SimilarityError(self._last_error)
            return vector

    def unload(self) -> None:
        """Stop the worker now and give the resources back."""
        with self._lock:
            self._kill()

    @property
    def loaded(self) -> bool:
        with self._lock:
            return self._alive()

    def quick_status(self) -> dict:
        """Non-blocking snapshot for envcheck/status. Never starts the worker."""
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
