"""Semantic tag retrieval on top of the offline Danbooru dictionary.

字面检索（tagdict）能处理前缀与子串，但做不到「中文说法 → 英文 tag」，
也搜不到含空格的组合短语（实测 `long hair blue eyes` 零命中）。这里用本机
Ollama 的嵌入模型补一层语义召回，作为 tagdict 的可选增强层。

几条不能松的原则（见 openspec/specs/semantic-tag-retrieval/ 与 design.md）：

1. **语料必须同时含中文释义与英文名。** 只嵌英文名时中文查询会跨语言失配——
   实测「银发」会返回 age_regression 这种完全无关的条目。拼接后同一查询命中
   silver_hair。这不是偏好，是功能成立与否的分界。
2. **只索引有中文释义的条目**（约 1.06 万条）。没有中文桥的条目在语义层没有
   增量价值，扩到 14 万条只会让索引与耗时放大 13 倍。
3. **默认关闭、不可用即降级。** Ollama 没装/没起/模型没拉、请求超时——一律返回
   空结果让调用方走字面路径，绝不抛异常影响词库本身。
4. **不阻塞事件循环。** 所有网络调用都该由调用方用 asyncio.to_thread 包起来；
   本模块自身是同步的，没有事件循环依赖。
5. **索引持久化 + 指纹。** 建一次索引 GPU 约 110s、CPU 约 6 分钟，绝不能每次启动
   重建。以词库 CSV 的 (mtime, size) + 模型名 + 维度作指纹，不符才重建。
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request

# 嵌入请求的分批大小。实测一次塞太多会被 Ollama 以 400 拒绝；32 是稳的。
_EMBED_BATCH = 32
# 建索引时单批/单请求超时（秒）。CPU 建索引慢，给足余量。
_EMBED_TIMEOUT = 300
# 探测服务可达性的短超时：检查面板用它，不能等太久。
_PROBE_TIMEOUT = 2.0
# 索引文件名。放 runtime/ 下（整个目录 gitignore）。
INDEX_FILENAME = "tag_embeddings.npz"


# --------------------------------------------------------------------------- #
# Ollama HTTP 客户端
# --------------------------------------------------------------------------- #

def _post_json(url: str, payload: dict, timeout: float) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _get_json(url: str, timeout: float) -> dict:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def embed(texts: list[str], *, model: str, base_url: str,
          num_gpu: int = 0, timeout: float = _EMBED_TIMEOUT) -> list[list[float]]:
    """把一批文本嵌成向量，分批发送。

    返回的向量顺序与输入一致。任何网络/协议错误都向上抛——由调用方决定
    降级还是报错（检索路径降级，建索引路径记日志）。
    """
    if not texts:
        return []
    base = base_url.rstrip("/")
    url = base + "/api/embed"
    out: list[list[float]] = []
    options = {"num_gpu": int(num_gpu)} if num_gpu is not None else None
    for i in range(0, len(texts), _EMBED_BATCH):
        chunk = texts[i:i + _EMBED_BATCH]
        body: dict = {"model": model, "input": chunk}
        if options is not None:
            body["options"] = options
        data = _post_json(url, body, timeout)
        vecs = data.get("embeddings")
        if not isinstance(vecs, list) or len(vecs) != len(chunk):
            raise ValueError(
                f"嵌入响应条数不符：期望 {len(chunk)}，得到 "
                f"{len(vecs) if isinstance(vecs, list) else '非列表'}")
        out.extend(vecs)
    return out


def probe_service(base_url: str, timeout: float = _PROBE_TIMEOUT) -> dict:
    """只读探测：服务是否可达、有哪些模型。任何异常都返回 reachable=False。

    用 GET /api/tags —— 它不会让 Ollama 加载模型，满足环境检查的只读承诺。
    """
    base = (base_url or "").rstrip("/")
    result = {"reachable": False, "models": [], "error": ""}
    if not base:
        result["error"] = "未配置服务地址"
        return result
    try:
        data = _get_json(base + "/api/tags", timeout)
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as e:
        result["error"] = type(e).__name__
        return result
    models = []
    for m in data.get("models") or []:
        if isinstance(m, dict):
            name = m.get("name") or m.get("model") or ""
            if name:
                models.append(name)
    result["reachable"] = True
    result["models"] = models
    return result


# --------------------------------------------------------------------------- #
# 词库读取（一次，供建索引用）
# --------------------------------------------------------------------------- #

def _load_zh_pairs(data_dir: str) -> list[tuple[str, str]]:
    """读中文对照包，返回 [(英文名, 中文释义)]，只保留两者非空的条目。

    这里只读 Tags-zh-full-pack.csv ——语义索引只需要「有中文桥」的条目。
    不去 join 14 万条的 danbooru.csv：那为了拿热度，而语义检索排序靠余弦相似度，
    不需要热度。
    """
    import csv
    path = os.path.join(data_dir, "Tags-zh-full-pack.csv")
    pairs: list[tuple[str, str]] = []
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f):
                if len(row) < 2:
                    continue
                name = row[0].strip()
                zh = row[1].strip()
                if name and zh:
                    pairs.append((name, zh))
    except OSError:
        return []
    return pairs


def _corpus_text(name: str, zh: str) -> str:
    """单个条目的被嵌入文本：中文释义在前，英文名在后。

    `|` 是中文包里的同义分隔符，换成空格避免它被当成奇怪符号。
    """
    zh_clean = zh.replace("|", " ")
    return f"{zh_clean} {name}"


# --------------------------------------------------------------------------- #
# 索引
# --------------------------------------------------------------------------- #

def _index_path(runtime_dir: str) -> str:
    return os.path.join(runtime_dir, INDEX_FILENAME)


def _csv_fingerprint(data_dir: str) -> tuple[int, int]:
    """词库 CSV 的 (mtime 纳秒, size)。取纳秒避免同一秒内两次修改分不开。"""
    path = os.path.join(data_dir, "Tags-zh-full-pack.csv")
    try:
        st = os.stat(path)
    except OSError:
        return (0, 0)
    return (st.st_mtime_ns, st.st_size)


def build_index(*, data_dir: str, runtime_dir: str, model: str, base_url: str,
                num_gpu: int = 0) -> dict:
    """构建并落盘索引。返回 {"count", "dim", "path"}。

    失败时抛异常——建索引是显式动作，调用方（后台线程）负责记录。
    """
    import numpy as np

    pairs = _load_zh_pairs(data_dir)
    if not pairs:
        raise RuntimeError("词库中文对照缺失或为空，无法构建语义索引")

    names = [n for n, _ in pairs]
    zh = [z for _, z in pairs]
    corpus = [_corpus_text(n, z) for n, z in pairs]

    vectors = embed(corpus, model=model, base_url=base_url, num_gpu=num_gpu)
    arr = np.asarray(vectors, dtype=np.float32)
    # L2 归一化：之后余弦相似度退化为点积，查询更快也省一次逐行开方。
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    arr = arr / norms

    mtime_ns, size = _csv_fingerprint(data_dir)
    path = _index_path(runtime_dir)
    os.makedirs(runtime_dir, exist_ok=True)
    tmp = path + ".tmp.npz"
    np.savez_compressed(
        tmp,
        vectors=arr,
        names=np.asarray(names, dtype=object),
        zh=np.asarray(zh, dtype=object),
        model=np.asarray(model),
        dim=np.asarray(arr.shape[1], dtype=np.int64),
        csv_mtime=np.asarray(mtime_ns, dtype=np.int64),
        csv_size=np.asarray(size, dtype=np.int64),
    )
    os.replace(tmp, path)
    return {"count": len(names), "dim": int(arr.shape[1]), "path": path}


def index_status(*, data_dir: str, runtime_dir: str, model: str) -> dict:
    """只读判定索引状态：missing / stale / ready，附条目数。

    索引文件损坏一律视为 missing（规格要求「损坏不得让检索报错」）。
    """
    import numpy as np

    path = _index_path(runtime_dir)
    if not os.path.isfile(path):
        return {"state": "missing", "count": 0, "path": path}
    try:
        with np.load(path, allow_pickle=True) as z:
            count = int(len(z["names"]))
            idx_model = str(z["model"])
            idx_dim = int(z["dim"])
            idx_mtime = int(z["csv_mtime"])
            idx_size = int(z["csv_size"])
            # 顺带读出实际维度，防止文件被截断却仍能 load
            _ = int(z["vectors"].shape[1])
    except (OSError, KeyError, ValueError, EOFError, Exception):  # noqa: BLE001
        return {"state": "missing", "count": 0, "path": path}

    if idx_model != model:
        return {"state": "stale", "count": count, "path": path,
                "reason": "model_changed"}
    cur_mtime, cur_size = _csv_fingerprint(data_dir)
    if (idx_mtime, idx_size) != (cur_mtime, cur_size):
        return {"state": "stale", "count": count, "path": path,
                "reason": "dictionary_changed"}
    return {"state": "ready", "count": count, "dim": idx_dim, "path": path}


# --------------------------------------------------------------------------- #
# 进程内索引缓存 + 单飞构建
# --------------------------------------------------------------------------- #

class _IndexCache:
    """加载一次索引驻留内存。建索引用一把锁单飞。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._vectors = None      # np.ndarray (N, D) 已 L2 归一
        self._names: list[str] = []
        self._zh: list[str] = []
        self._loaded_key = None   # (path, mtime_ns, size) —— 变了就重载

    def _key(self, path: str) -> tuple:
        try:
            st = os.stat(path)
        except OSError:
            return (path, 0, 0)
        return (path, st.st_mtime_ns, st.st_size)

    def get(self, path: str):
        """返回 (vectors, names, zh) 或 None。文件变化（重建）后自动重载。"""
        key = self._key(path)
        with self._lock:
            if self._vectors is not None and self._loaded_key == key:
                return (self._vectors, self._names, self._zh)
            if self._loaded_key == key and self._vectors is None:
                # 上次加载失败过，同一文件不反复尝试
                return None
        return self._reload(path, key)

    def _reload(self, path: str, key: tuple):
        import numpy as np
        try:
            with np.load(path, allow_pickle=True) as z:
                vectors = np.asarray(z["vectors"], dtype=np.float32)
                names = [str(x) for x in z["names"]]
                zh = [str(x) for x in z["zh"]]
        except (OSError, KeyError, ValueError, EOFError, Exception):  # noqa: BLE001
            with self._lock:
                self._loaded_key = key
                self._vectors = None
            return None
        with self._lock:
            self._vectors = vectors
            self._names = names
            self._zh = zh
            self._loaded_key = key
        return (vectors, names, zh)

    def build_lock(self) -> threading.Lock:
        return self._lock


_CACHE = _IndexCache()
# 建索引的独立锁：与缓存读取分开，避免长时间持锁把读路径堵死。
_BUILD_LOCK = threading.Lock()
# 最近一次构建的错误，供日志/环境检查观察（不抛给检索路径）。
_LAST_BUILD_ERROR = ""


def last_build_error() -> str:
    return _LAST_BUILD_ERROR


def _ensure_built_locked(*, data_dir: str, runtime_dir: str, model: str,
                         base_url: str, num_gpu: int) -> bool:
    """在持有 _BUILD_LOCK 的前提下，若索引缺失/过期就重建一次。返回是否可用。"""
    global _LAST_BUILD_ERROR
    status = index_status(data_dir=data_dir, runtime_dir=runtime_dir, model=model)
    if status["state"] == "ready":
        return True
    try:
        build_index(data_dir=data_dir, runtime_dir=runtime_dir, model=model,
                    base_url=base_url, num_gpu=num_gpu)
        _LAST_BUILD_ERROR = ""
        return True
    except Exception as e:  # noqa: BLE001 —— 建索引失败只记录，降级由调用方处理
        _LAST_BUILD_ERROR = f"{type(e).__name__}: {e}"
        return False


def search(query: str, k: int, *, data_dir: str, runtime_dir: str, model: str,
           base_url: str, num_gpu: int = 0) -> list[dict]:
    """语义检索。返回 [{name, zh, score}]，按余弦降序。

    任何失败（服务不可用、索引建不出来、嵌入超时）都返回空列表——
    调用方据此走字面结果，MUST NOT 抛异常（规格：不可用时静默降级）。
    """
    q = (query or "").strip()
    if not q or k <= 0:
        return []

    path = _index_path(runtime_dir)
    cached = _CACHE.get(path)
    if cached is None:
        # 索引不在/损坏：尝试单飞构建一次。
        # 用非阻塞尝试获取构建锁：拿不到说明别的请求正在构建，
        # 本次直接降级（规格：构建期间可用，不等待）。
        if not _BUILD_LOCK.acquire(blocking=False):
            return []
        try:
            ok = _ensure_built_locked(
                data_dir=data_dir, runtime_dir=runtime_dir, model=model,
                base_url=base_url, num_gpu=num_gpu)
        finally:
            _BUILD_LOCK.release()
        if not ok:
            return []
        cached = _CACHE.get(path)
        if cached is None:
            return []

    vectors, names, zh = cached

    # 索引可能因词库变化而过期：这里比一次指纹，过期就重建。
    # 但重建需要构建锁；拿不到就先用旧索引兜底，下次再修。
    status = index_status(data_dir=data_dir, runtime_dir=runtime_dir, model=model)
    if status["state"] == "stale" and _BUILD_LOCK.acquire(blocking=False):
        try:
            if _ensure_built_locked(data_dir=data_dir, runtime_dir=runtime_dir,
                                    model=model, base_url=base_url,
                                    num_gpu=num_gpu):
                cached = _CACHE.get(path)
                if cached is not None:
                    vectors, names, zh = cached
        finally:
            _BUILD_LOCK.release()

    try:
        qv = embed([q], model=model, base_url=base_url, num_gpu=num_gpu,
                   timeout=_EMBED_TIMEOUT)
    except Exception:  # noqa: BLE001 —— 嵌入失败宁可返回空，不抛
        return []
    if not qv:
        return []

    import numpy as np
    qarr = np.asarray(qv[0], dtype=np.float32)
    qn = float(np.linalg.norm(qarr))
    if qn == 0:
        return []
    qarr = qarr / qn
    if qarr.shape[0] != vectors.shape[1]:
        # 维度不符（模型换了但索引未重建）：降级
        return []
    scores = vectors @ qarr
    top = np.argsort(-scores)[:max(1, min(int(k), len(names)))]
    return [
        {"name": names[i], "zh": zh[i], "score": float(scores[i])}
        for i in top
    ]


def count_available(*, data_dir: str, runtime_dir: str, model: str) -> int:
    """索引里可检索的条目数（只读，不建索引）。供环境检查显示规模。"""
    st = index_status(data_dir=data_dir, runtime_dir=runtime_dir, model=model)
    return int(st.get("count") or 0)