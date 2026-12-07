"""语义检索模块测试：协议、索引构建、状态判定、检索。

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_semantic.py

原则：**不打外网**。用一个本地 http.server 假 Ollama 测协议本身；
索引构建用临时目录与假服务，不碰用户真实 runtime/。
"""

import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
sys.path.insert(0, PKG)

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        failures.append(name)


spec = importlib.util.spec_from_file_location(
    "semantic", os.path.join(PKG, "semantic.py"))
semantic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(semantic)


# --------------------------------------------------------------------------- #
# 假 Ollama
# --------------------------------------------------------------------------- #

class FakeOllama:
    """记录请求，按确定性规则生成向量。维度固定为 4，方便断言。"""

    def __init__(self, *, models=("qwen3-embedding:0.6b",), fail_embed=False,
                 dim=4):
        self.models = list(models)
        self.fail_embed = fail_embed
        self.dim = dim
        self.embed_calls = 0
        self.last_body = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # 静音
                pass

            def _send(self, obj, code=200):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/api/tags"):
                    self._send({"models": [{"name": n} for n in outer.models]})
                else:
                    self._send({"error": "not found"}, 404)

            def do_POST(self):
                if not self.path.startswith("/api/embed"):
                    self._send({"error": "not found"}, 404)
                    return
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n).decode())
                outer.last_body = body
                outer.embed_calls += 1
                if outer.fail_embed:
                    self._send({"error": "boom"}, 500)
                    return
                inputs = body.get("input") or []
                # 确定性伪向量：按文本字符和生成，保证同文本同向量
                vecs = []
                for t in inputs:
                    h = sum(ord(c) for c in t)
                    vecs.append([((h + i) % 7) / 7.0 for i in range(outer.dim)])
                self._send({"embeddings": vecs})

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


# --------------------------------------------------------------------------- #
# 1. 协议：embed / probe
# --------------------------------------------------------------------------- #

def test_protocol(tmp):
    print("\n1. Ollama 协议")
    srv = FakeOllama()
    try:
        vecs = semantic.embed(["a cat", "a dog"], model="qwen3-embedding:0.6b",
                              base_url=srv.base_url, num_gpu=0)
        check("embed 返回两条", len(vecs) == 2, str(len(vecs)))
        check("维度正确", len(vecs[0]) == 4, str(len(vecs[0])))
        check("请求体带 model", srv.last_body.get("model") == "qwen3-embedding:0.6b",
              str(srv.last_body))
        check("请求体带 num_gpu=0",
              (srv.last_body.get("options") or {}).get("num_gpu") == 0,
              str(srv.last_body.get("options")))

        # 大批量分批：40 条 → 2 批（32 + 8）
        before = srv.embed_calls
        many = [f"item {i}" for i in range(40)]
        out = semantic.embed(many, model="m", base_url=srv.base_url, num_gpu=0)
        check("40 条分批为 2 次请求", srv.embed_calls - before == 2,
              str(srv.embed_calls - before))
        check("40 条向量齐全", len(out) == 40, str(len(out)))

        # probe 可达 + 模型清单
        pr = semantic.probe_service(srv.base_url)
        check("probe 可达", pr["reachable"] is True, str(pr))
        check("probe 列出模型", r"qwen3-embedding:0.6b" in pr["models"], str(pr["models"]))
    finally:
        srv.stop()

    # 服务不在：probe 不抛，返回 reachable=False
    pr = semantic.probe_service("http://127.0.0.1:1", timeout=0.5)
    check("服务不可达时 reachable=False", pr["reachable"] is False, str(pr))

    # embed 服务 500 → 抛异常（由调用方降级）
    srv2 = FakeOllama(fail_embed=True)
    try:
        raised = False
        try:
            semantic.embed(["x"], model="m", base_url=srv2.base_url, num_gpu=0)
        except Exception:  # noqa: BLE001
            raised = True
        check("embed 失败向上抛", raised is True)
    finally:
        srv2.stop()


# --------------------------------------------------------------------------- #
# 2. 索引构建与状态
# --------------------------------------------------------------------------- #

def _write_zh_csv(data_dir, rows):
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, "Tags-zh-full-pack.csv")
    with open(path, "w", encoding="utf-8", newline="") as f:
        import csv
        w = csv.writer(f)
        for name, zh in rows:
            w.writerow([name, zh])
    return path


def test_index(tmp):
    print("\n2. 索引构建与状态判定")
    srv = FakeOllama()
    try:
        data_dir = os.path.join(tmp, "data")
        runtime_dir = os.path.join(tmp, "runtime")
        # 三条有中文、一条无中文（应被排除）
        _write_zh_csv(data_dir, [
            ("white_hair", "白发"),
            ("silver_hair", "银发"),
            ("blurry_background", "模糊的背景|虚化"),
            ("no_zh", ""),
        ])

        res = semantic.build_index(data_dir=data_dir, runtime_dir=runtime_dir,
                                   model="m", base_url=srv.base_url, num_gpu=0)
        check("索引条目 = 有中文的 3 条", res["count"] == 3, str(res))
        check("索引文件已落盘",
              os.path.isfile(os.path.join(runtime_dir, semantic.INDEX_FILENAME)))

        st = semantic.index_status(data_dir=data_dir, runtime_dir=runtime_dir,
                                   model="m")
        check("状态 ready", st["state"] == "ready", str(st))
        check("ready 条目数 3", st["count"] == 3, str(st))

        # 换模型 → stale
        st = semantic.index_status(data_dir=data_dir, runtime_dir=runtime_dir,
                                   model="another-model")
        check("换模型后 stale", st["state"] == "stale" and st.get("reason") == "model_changed",
              str(st))

        # 改词库 → stale
        import time as _t
        _t.sleep(0.01)
        _write_zh_csv(data_dir, [("white_hair", "白发"), ("silver_hair", "银发"),
                                 ("blurry_background", "模糊的背景"),
                                 ("new_tag", "新")])
        st = semantic.index_status(data_dir=data_dir, runtime_dir=runtime_dir,
                                   model="m")
        check("词库变化后 stale",
              st["state"] == "stale" and st.get("reason") == "dictionary_changed",
              str(st))

        # 损坏索引 → missing
        p = os.path.join(runtime_dir, semantic.INDEX_FILENAME)
        with open(p, "wb") as f:
            f.write(b"not an npz")
        st = semantic.index_status(data_dir=data_dir, runtime_dir=runtime_dir,
                                   model="m")
        check("损坏索引视为 missing", st["state"] == "missing", str(st))

        # 目录不存在 → missing（不创建）
        st = semantic.index_status(data_dir=data_dir,
                                   runtime_dir=os.path.join(tmp, "nonexist"),
                                   model="m")
        check("索引不在时 missing", st["state"] == "missing", str(st))
        check("状态判定不创建目录",
              not os.path.isdir(os.path.join(tmp, "nonexist")))
    finally:
        srv.stop()


# --------------------------------------------------------------------------- #
# 3. 检索（用可控向量验证排序）
# --------------------------------------------------------------------------- #

def test_search(tmp):
    print("\n3. 语义检索排序与降级")
    srv = FakeOllama()
    try:
        data_dir = os.path.join(tmp, "sdata")
        runtime_dir = os.path.join(tmp, "sruntime")
        _write_zh_csv(data_dir, [
            ("white_hair", "白发"),
            ("silver_hair", "银发"),
            ("blurry_background", "模糊的背景"),
        ])
        semantic.build_index(data_dir=data_dir, runtime_dir=runtime_dir,
                             model="m", base_url=srv.base_url, num_gpu=0)
        # 重置进程内缓存，确保从盘上加载
        semantic._CACHE._vectors = None
        semantic._CACHE._loaded_key = None

        res = semantic.search("银发", 3, data_dir=data_dir,
                              runtime_dir=runtime_dir, model="m",
                              base_url=srv.base_url, num_gpu=0)
        check("检索返回结果", len(res) > 0, str(res))
        check("结果含 name/zh/score 三字段",
              all(set(("name", "zh", "score")) <= set(r) for r in res), str(res[:1]))
        check("分数降序",
              all(res[i]["score"] >= res[i + 1]["score"] for i in range(len(res) - 1)),
              str([r["score"] for r in res]))

        # 空白查询不检索
        srv.embed_calls = 0
        res = semantic.search("   ", 3, data_dir=data_dir,
                              runtime_dir=runtime_dir, model="m",
                              base_url=srv.base_url, num_gpu=0)
        check("空查询返回空且不发 embed",
              res == [] and srv.embed_calls == 0, f"{res} calls={srv.embed_calls}")
    finally:
        srv.stop()

    # 服务不可达 → 返回空（降级），不抛
    try:
        res = semantic.search("银发", 3, data_dir=data_dir,
                              runtime_dir=runtime_dir, model="m",
                              base_url="http://127.0.0.1:1", num_gpu=0)
        check("服务不可达时检索返回空（不抛）", res == [], str(res))
    except Exception as e:  # noqa: BLE001
        check("服务不可达时检索返回空（不抛）", False, repr(e))


# --------------------------------------------------------------------------- #
# 4. 增量重建
# --------------------------------------------------------------------------- #

def test_incremental(tmp):
    print("\n4. 增量重建：只重嵌变化的条目")
    srv = FakeOllama()
    # 统计 embed 实际收到的文本总量
    orig_do_post = None
    seen = {"n": 0}
    real_embed = semantic.embed

    def counting_embed(texts, **kw):
        seen["n"] += len(texts)
        return real_embed(texts, **kw)

    semantic.embed = counting_embed
    try:
        data_dir = os.path.join(tmp, "incr_data")
        runtime_dir = os.path.join(tmp, "incr_rt")
        rows = [(f"tag_{i}", f"中文{i}") for i in range(100)]
        _write_zh_csv(data_dir, rows)

        seen["n"] = 0
        res = semantic.build_index(data_dir=data_dir, runtime_dir=runtime_dir,
                                   model="m", base_url=srv.base_url, num_gpu=0)
        check("首次全量嵌入 100 条", seen["n"] == 100, str(seen["n"]))
        check("首次 reused=0", res["reused"] == 0, str(res))

        # 导入 numpy 检查 hashes 列
        import numpy as np
        with np.load(os.path.join(runtime_dir, semantic.INDEX_FILENAME),
                     allow_pickle=True) as z:
            hs = [str(x) for x in z["hashes"]]
            old_vecs = np.asarray(z["vectors"], dtype=np.float32)
        check("npz 含 hashes 列", len(hs) == 100, str(len(hs)))

        # 改 1 行 + 加 1 条
        import time as _t
        _t.sleep(0.01)
        rows2 = list(rows)
        rows2[50] = ("tag_50", "改过的释义")
        rows2.append(("brand_new", "全新的"))
        _write_zh_csv(data_dir, rows2)

        seen["n"] = 0
        res = semantic.build_index(data_dir=data_dir, runtime_dir=runtime_dir,
                                   model="m", base_url=srv.base_url, num_gpu=0)
        check("增量只嵌 2 条（不是 101 条）", seen["n"] == 2, str(seen["n"]))
        check("增量 reused=99", res["reused"] == 99, str(res))
        check("增量后条目数 = 101", res["count"] == 101, str(res["count"]))

        # 未变化的行向量逐位不变；变化的行向量变了
        with np.load(os.path.join(runtime_dir, semantic.INDEX_FILENAME),
                     allow_pickle=True) as z:
            new_names = [str(x) for x in z["names"]]
            new_vecs = np.asarray(z["vectors"], dtype=np.float32)
        old_by_name = {f"tag_{i}": old_vecs[i] for i in range(100)}
        same = [i for i in range(100) if i != 50 and
                np.array_equal(new_vecs[new_names.index(f"tag_{i}")],
                               old_by_name[f"tag_{i}"])]
        check("未变化行向量逐位相同", len(same) == 99, f"{len(same)}/99")
        check("变化行向量确实变了",
              not np.array_equal(new_vecs[new_names.index("tag_50")],
                                 old_by_name["tag_50"]))

        # 换模型 → 全量（不复用，向量空间不同）
        seen["n"] = 0
        res = semantic.build_index(data_dir=data_dir, runtime_dir=runtime_dir,
                                   model="other", base_url=srv.base_url, num_gpu=0)
        check("换模型后全量重嵌 101 条", seen["n"] == 101, str(seen["n"]))
        check("换模型后 reused=0", res["reused"] == 0, str(res))
    finally:
        semantic.embed = real_embed
        srv.stop()


def test_legacy_index(tmp):
    print("\n5. 旧版索引（无 hashes 列）视为缺失")
    import numpy as np
    runtime_dir = os.path.join(tmp, "legacy_rt")
    data_dir = os.path.join(tmp, "legacy_data")
    _write_zh_csv(data_dir, [("a", "甲"), ("b", "乙")])
    os.makedirs(runtime_dir, exist_ok=True)
    arr = np.zeros((2, 4), dtype=np.float32)
    np.savez_compressed(
        os.path.join(runtime_dir, semantic.INDEX_FILENAME),
        vectors=arr,
        names=np.asarray(["a", "b"], dtype=object),
        zh=np.asarray(["甲", "乙"], dtype=object),
        model=np.asarray("m"),
        dim=np.asarray(4, dtype=np.int64),
        csv_mtime=np.asarray(1, dtype=np.int64),
        csv_size=np.asarray(2, dtype=np.int64),
    )
    st = semantic.index_status(data_dir=data_dir, runtime_dir=runtime_dir,
                               model="m")
    check("缺 hashes 列的索引判为 missing", st["state"] == "missing", str(st))


# --------------------------------------------------------------------------- #
# 6. 后台构建：不阻塞、单飞、状态可查
# --------------------------------------------------------------------------- #

def test_background_build(tmp):
    print("\n6. 后台构建不阻塞检索")
    import time as _t

    srv = FakeOllama()
    data_dir = os.path.join(tmp, "bg_data")
    runtime_dir = os.path.join(tmp, "bg_rt")
    _write_zh_csv(data_dir, [(f"tag_{i}", f"中文{i}") for i in range(64)])

    # 让 build_index 变慢：包一层带 sleep 的 embed
    real_embed = semantic.embed

    def slow_embed(texts, **kw):
        _t.sleep(0.5)
        return real_embed(texts, **kw)

    try:
        # 清空缓存（前面测试可能留下别的索引）
        semantic._CACHE = semantic._IndexCache()

        # 索引缺失：首查必须立即返回空，并在后台起构建
        semantic.embed = slow_embed
        t0 = _t.time()
        res = semantic.search("中文1", 5, data_dir=data_dir,
                              runtime_dir=runtime_dir, model="m",
                              base_url=srv.base_url, num_gpu=0)
        dt = _t.time() - t0
        check("索引缺失时首查立即返回空", res == [], str(res))
        check("首查不等构建（< 0.3s）", dt < 0.3, f"{dt:.2f}s")
        check("构建状态 running=True", semantic.build_status()["running"] is True,
              str(semantic.build_status()))

        # 等构建结束
        for _ in range(40):
            if not semantic.build_status()["running"]:
                break
            _t.sleep(0.1)
        check("构建结束后 running=False", semantic.build_status()["running"] is False)
        check("构建结束后 last_count=64",
              semantic.build_status()["last_count"] == 64,
              str(semantic.build_status()))

        # 构建完成后检索可用
        semantic.embed = real_embed
        res = semantic.search("中文1", 5, data_dir=data_dir,
                              runtime_dir=runtime_dir, model="m",
                              base_url=srv.base_url, num_gpu=0)
        check("构建完成后检索有结果", len(res) > 0, str(len(res)))

        # stale 时：起后台构建但本次仍返回旧索引结果（不等）
        _t.sleep(0.01)
        _write_zh_csv(data_dir, [(f"tag_{i}", f"中文{i}") for i in range(64)]
                      + [("newtag", "新")])
        st = semantic.index_status(data_dir=data_dir, runtime_dir=runtime_dir,
                                   model="m")
        check("词库改动后索引 stale", st["state"] == "stale", str(st))
        semantic.embed = slow_embed
        t0 = _t.time()
        res = semantic.search("中文1", 5, data_dir=data_dir,
                              runtime_dir=runtime_dir, model="m",
                              base_url=srv.base_url, num_gpu=0)
        dt = _t.time() - t0
        check("stale 时仍返回旧索引结果", len(res) > 0, str(len(res)))
        check("stale 时不阻塞（< 1.0s，未等增量构建）", dt < 1.0, f"{dt:.2f}s")

        for _ in range(40):
            if not semantic.build_status()["running"]:
                break
            _t.sleep(0.1)

        # 单飞：构建在跑时重复触发不应再起第二个
        semantic.embed = slow_embed
        # 手动占住构建锁模拟「已有构建在跑」
        got = semantic._BUILD_LOCK.acquire(blocking=False)
        check("测试前置：能拿到构建锁", got is True)
        try:
            started = semantic.start_rebuild(
                data_dir=data_dir, runtime_dir=runtime_dir, model="m",
                base_url=srv.base_url, num_gpu=0)
            check("已有构建在跑时不再起新的", started is False, str(started))
        finally:
            semantic._BUILD_LOCK.release()

        # 显式重建接口：立即返回是否已启动
        semantic.embed = real_embed
        started = semantic.start_rebuild(
            data_dir=data_dir, runtime_dir=runtime_dir, model="m",
            base_url=srv.base_url, num_gpu=0)
        check("空闲时可启动后台构建", started is True, str(started))
        for _ in range(40):
            if not semantic.build_status()["running"]:
                break
            _t.sleep(0.1)
        check("显式构建后索引 ready",
              semantic.index_status(data_dir=data_dir, runtime_dir=runtime_dir,
                                    model="m")["state"] == "ready")
    finally:
        semantic.embed = real_embed
        srv.stop()


# --------------------------------------------------------------------------- #

def main():
    tmp = tempfile.mkdtemp(prefix="sem_test_")
    try:
        test_protocol(tmp)
        test_index(tmp)
        test_search(tmp)
        test_incremental(tmp)
        test_legacy_index(tmp)
        test_background_build(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 68)
    if failures:
        print(f"失败 {len(failures)} 项: {', '.join(failures)}")
        sys.exit(1)
    print("全部通过")


if __name__ == "__main__":
    main()