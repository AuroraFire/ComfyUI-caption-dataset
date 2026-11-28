"""openai_client.py 的协议测试：起一个本地假 HTTP 服务，不发任何真实请求。

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_openai_client.py

真实请求是真实计费，所以这里的一切都打在 127.0.0.1 的随机端口上。
"""

import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))       # tests/
PKG = os.path.dirname(HERE)                              # 包根
failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        failures.append(name)


spec = importlib.util.spec_from_file_location(
    "openai_client_under_test", os.path.join(PKG, "openai_client.py"))
oa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oa)

FAKE_KEY = "sk-fake-" + "k" * 24

# 假服务的行为由这个字典控制，每个用例改它。
BEHAVIOR = {"status": 200, "body": None, "content": "你好", "delay": 0.0}
SEEN = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # 静音
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8")
        SEEN.append({"path": self.path, "auth": self.headers.get("Authorization"),
                     "body": json.loads(raw)})
        if BEHAVIOR["delay"]:
            time.sleep(BEHAVIOR["delay"])
        status = BEHAVIOR["status"]
        if BEHAVIOR["body"] is not None:
            payload = BEHAVIOR["body"]
            ctype = "text/html"
        else:
            payload = json.dumps({"choices": [{"message": {"content": BEHAVIOR["content"]}}]})
            ctype = "application/json"
        data = payload.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
PORT = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()

tmp = tempfile.mkdtemp(prefix="cd_openai_")

MSG = [{"role": "user", "content": "Long hair."}]


def reset(**kw):
    SEEN.clear()
    BEHAVIOR.update({"status": 200, "body": None, "content": "你好", "delay": 0.0})
    BEHAVIOR.update(kw)


def chat(base=None, **kw):
    args = {"base_url": base or f"http://127.0.0.1:{PORT}/v1", "api_key": FAKE_KEY,
            "model": "test-model"}
    args.update(kw)
    return oa.chat(MSG, **args)


try:
    print("1. 正常路径")
    reset()
    out = chat()
    check("返回正文", out == "你好", repr(out))
    check("路径是 /v1/chat/completions", SEEN[0]["path"] == "/v1/chat/completions",
          SEEN[0]["path"])
    check("鉴权头是 Bearer", SEEN[0]["auth"] == f"Bearer {FAKE_KEY}", str(SEEN[0]["auth"]))
    check("模型名原样发送", SEEN[0]["body"]["model"] == "test-model", str(SEEN[0]["body"]))
    check("messages 原样发送", SEEN[0]["body"]["messages"] == MSG, str(SEEN[0]["body"]))

    print("\n2. base_url 归一化")
    for label, base in (("带尾斜杠", f"http://127.0.0.1:{PORT}/v1/"),
                        ("带两层尾斜杠", f"http://127.0.0.1:{PORT}/v1//"),
                        ("不带 /v1", f"http://127.0.0.1:{PORT}")):
        reset()
        want = base.rstrip("/") + "/chat/completions"
        chat(base=base)
        check(f"{label} → {want.split(str(PORT))[1]}", SEEN[0]["path"] == want.split(str(PORT))[1],
              SEEN[0]["path"])
    check("normalize 去首尾空白", oa.normalize_base_url("  https://h/v1/ ") == "https://h/v1")
    check("normalize 空串不炸", oa.normalize_base_url(None) == "")

    print("\n3. 去思考段与分段正文")
    reset(content="<think>先想一想</think>真正的译文")
    check("去掉闭合的 think", chat() == "真正的译文")
    reset(content="<think>没闭合的思考")
    try:
        chat()
        check("只有没闭合的 think 等于空", False, "没抛")
    except oa.OpenAIError as e:
        check("只有没闭合的 think 等于空", "空文本" in str(e), str(e))
    # content 是分段数组（部分网关这样返回）
    class SegHandler(Handler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            data = json.dumps({"choices": [{"message": {"content": [
                {"type": "text", "text": "第一段"},
                {"type": "text", "text": "第二段"}]}}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    server.RequestHandlerClass = SegHandler
    try:
        check("分段 content 被拼接", chat() == "第一段第二段")
    finally:
        server.RequestHandlerClass = Handler

    print("\n4. 服务端错误 → 可读说明")
    cases = ((401, "鉴权失败"), (403, "鉴权失败"), (429, "过于频繁"),
             (404, "接口地址不存在"), (503, "服务端出错"))
    for status, hint in cases:
        reset(status=status, body=f"error {status}")
        try:
            chat()
            check(f"HTTP {status} 抛错", False, "没抛")
        except oa.OpenAIError as e:
            check(f"HTTP {status} 带状态码", f"HTTP {status}" in str(e), str(e))
            check(f"HTTP {status} 给出提示", hint in str(e), str(e))
            check(f"HTTP {status} 是 OpenAIError", True)

    print("\n5. 错误文本不含 Key")
    reset(status=401, body=f"bad key {FAKE_KEY} rejected")
    try:
        chat()
    except oa.OpenAIError as e:
        check("响应体里的 Key 被替换", FAKE_KEY not in str(e), str(e))
        check("替换后留有标记", "***" in str(e), str(e))

    print("\n6. 响应结构不符 / 空")
    reset(body="<html>gateway error</html>")
    try:
        chat()
        check("非 JSON 抛错", False, "没抛")
    except oa.OpenAIError as e:
        check("非 JSON 抛错", "不是预期" in str(e), str(e))
    reset()
    # 200 但结构不对：由 SegHandler 式的特化处理器返回
    class BadHandler(Handler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            data = json.dumps({"error": {"message": "no choices"}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    server.RequestHandlerClass = BadHandler
    try:
        chat()
        check("缺 choices 抛错", False, "没抛")
    except oa.OpenAIError as e:
        check("缺 choices 抛错", "不是预期" in str(e), str(e))
    finally:
        server.RequestHandlerClass = Handler
    reset(content="")
    try:
        chat()
        check("空正文抛错", False, "没抛")
    except oa.OpenAIError as e:
        check("空正文抛错", "空文本" in str(e), str(e))
    reset(content="   <think>只有思考</think>  ")
    try:
        chat()
        check("只有思考段等于空", False, "没抛")
    except oa.OpenAIError as e:
        check("只有思考段等于空", "空文本" in str(e), str(e))

    print("\n7. 超时与连不上")
    reset(delay=1.5)
    try:
        chat(timeout=0.3)
        check("超时抛错", False, "没抛")
    except oa.OpenAIError as e:
        check("超时抛错", "超时" in str(e) and "0.3" in str(e), str(e))
        check("超时的说明带 URL", f"127.0.0.1:{PORT}/v1/chat/completions" in str(e),
              str(e))
        check("超时说明不带 Key", FAKE_KEY not in str(e), str(e))
    # 关着的端口在有的环境立刻拒绝、有的环境挂到超时：两种都必须是可读说明。
    try:
        chat(base="http://127.0.0.1:9/v1", timeout=0.5)
        check("连不上抛错", False, "没抛")
    except oa.OpenAIError as e:
        check("连不上抛错", ("连接接口失败" in str(e) or "超时" in str(e)), str(e))
        check("连不上的说明带 URL", "127.0.0.1:9/v1/chat/completions" in str(e), str(e))
        check("连不上说明不带 Key", FAKE_KEY not in str(e), str(e))

    print("\n8. translate() 与 vision_message()")
    reset()
    out = oa.translate("Long hair.", "zh", base_url=f"http://127.0.0.1:{PORT}/v1",
                       api_key=FAKE_KEY, model="m")
    check("translate 返回正文", out == "你好", repr(out))
    sent = SEEN[0]["body"]["messages"]
    check("translate 是 system + user", [m["role"] for m in sent] == ["system", "user"])
    check("目标语言是 Chinese", "into Chinese" in sent[0]["content"], sent[0]["content"])
    check("原文在 user 消息里", sent[1]["content"] == "Long hair.")
    reset()
    oa.translate("x", "ja", base_url=f"http://127.0.0.1:{PORT}/v1",
                 api_key=FAKE_KEY, model="m")
    check("ja → Japanese", "into Japanese" in SEEN[0]["body"]["messages"][0]["content"])
    reset()
    oa.translate("x", "zh-CN", base_url=f"http://127.0.0.1:{PORT}/v1",
                 api_key=FAKE_KEY, model="m")
    check("zh-CN → Chinese", "into Chinese" in SEEN[0]["body"]["messages"][0]["content"])
    check("未知语言用代码本身", oa.lang_name("xx") == "xx")

    vm = oa.vision_message("PROMPT", "SYSTEM", b"\xff\xd8jpeg")
    check("视觉消息是 system + user", [m["role"] for m in vm] == ["system", "user"])
    check("system 原样", vm[0]["content"] == "SYSTEM")
    check("user 是分段数组", isinstance(vm[1]["content"], list))
    check("文本段在前", vm[1]["content"][0] == {"type": "text", "text": "PROMPT"})
    url = vm[1]["content"][1]["image_url"]["url"]
    check("图片是 data URL", url.startswith("data:image/jpeg;base64,"), url[:40])
    import base64
    check("图片内容可还原", base64.b64decode(url.split(",", 1)[1]) == b"\xff\xd8jpeg")

    print("\n9. API Key 存取")
    key_file = oa.key_path(tmp)
    check("路径在 runtime 目录下", key_file.startswith(tmp) and
          os.path.basename(key_file) == "openai_config.json", key_file)
    check("没有文件时读到空", oa.load_api_key(tmp) == "")
    oa.save_api_key(tmp, "  " + FAKE_KEY + "  ")
    check("写入后可读回（去空白）", oa.load_api_key(tmp) == FAKE_KEY)
    check("文件里只有 api_key 一个键",
          set(json.load(open(key_file, encoding="utf-8"))) == {"api_key"})
    check("不留临时文件", not os.path.exists(key_file + ".tmp"))
    with open(key_file, "w", encoding="utf-8") as f:
        f.write("{not json")
    check("损坏时降级为空", oa.load_api_key(tmp) == "")
    with open(key_file, "w", encoding="utf-8") as f:
        f.write('["not", "a", "dict"]')
    check("非字典时降级为空", oa.load_api_key(tmp) == "")
    with open(key_file, "w", encoding="utf-8") as f:
        f.write(json.dumps({"api_key": None}))
    check("缺键时为空", oa.load_api_key(tmp) == "")
    # 用一个同名文件挡住目录：makedirs 会失败
    with open(os.path.join(tmp, "nope"), "w", encoding="utf-8") as f:
        f.write("x")
    try:
        oa.save_api_key(os.path.join(tmp, "nope", "x"), "k")
        check("写失败必须抛", False, "没抛")
    except OSError:
        check("写失败必须抛", True)

    print("\n10. child_env")
    env = oa.child_env(tmp, {"openai_base_url": " https://h/v1 ",
                             "recaption_model": "vm"}, timeout=42)
    check("带 Key", env[oa.ENV_API_KEY] == "")
    check("带接口地址（已归一化）", env[oa.ENV_API_BASE_URL] == "https://h/v1",
          repr(env[oa.ENV_API_BASE_URL]))
    check("带模型名", env[oa.ENV_API_MODEL] == "vm")
    check("带超时", env[oa.ENV_API_TIMEOUT] == "42")
    check("保留原环境", env.get("PATH") == os.environ.get("PATH"))
finally:
    server.shutdown()
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项: {', '.join(failures)}")
    sys.exit(1)
print("全部通过")
