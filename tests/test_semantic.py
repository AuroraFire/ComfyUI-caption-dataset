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

def main():
    tmp = tempfile.mkdtemp(prefix="sem_test_")
    try:
        test_protocol(tmp)
        test_index(tmp)
        test_search(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 68)
    if failures:
        print(f"失败 {len(failures)} 项: {', '.join(failures)}")
        sys.exit(1)
    print("全部通过")


if __name__ == "__main__":
    main()