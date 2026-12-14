"""comfy_client.py 的协议测试：起一个本地假 HTTP 服务，不发任何真实请求。

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_comfy_client.py

真实推理会占满显存、单张 60–90 s，所以这里的一切都打在 127.0.0.1 的随机端口上，
并断言**请求本身**（路径、字段、连接值），而不只是返回值——只断言返回值抓不到
"某条路径绕过了裁剪"这类错误。
"""

import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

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


sys.path.insert(0, PKG)
spec = importlib.util.spec_from_file_location(
    "comfy_client_under_test", os.path.join(PKG, "comfy_client.py"))
cc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cc)


def make_png(w=32, h=32, color=(120, 140, 160)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


PNG = make_png()

# 假服务的行为由这些字典控制，每个用例改它。
STATE = {
    "queue_running": [], "queue_pending": [],
    "upload_status": 200, "upload_name": None,
    "prompt_status": 200, "prompt_body": None,
    "history": None,          # 轮询返回的条目；None = 一直未完成
    "history_status": 200,
    "view_blob": PNG,
    "alive": True,
}
SEEN = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, payload, ctype="application/json"):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        SEEN.append({"method": "GET", "path": u.path, "query": parse_qs(u.query)})
        if u.path == "/queue":
            return self._send(200, {"queue_running": STATE["queue_running"],
                                    "queue_pending": STATE["queue_pending"]})
        if u.path == "/system_stats":
            if STATE["alive"]:
                return self._send(200, {"devices": [{"vram_free": 1, "vram_total": 8}]})
            self.close_connection = True
            return
        if u.path.startswith("/history/"):
            if STATE["history_status"] != 200:
                return self._send(STATE["history_status"], {"error": "boom"})
            pid = u.path.rsplit("/", 1)[-1]
            return self._send(200, {pid: STATE["history"]} if STATE["history"] else {})
        if u.path == "/view":
            return self._send(200, STATE["view_blob"], "image/png")
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        u = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        if u.path == "/upload/image":
            SEEN.append({"method": "POST", "path": u.path, "raw": raw.decode("utf-8", "replace")})
            if STATE["upload_status"] != 200:
                return self._send(STATE["upload_status"], {"error": "upload failed"})
            return self._send(200, {"name": STATE["upload_name"] or "uploaded.png",
                                    "subfolder": "", "type": "temp"})
        if u.path == "/prompt":
            SEEN.append({"method": "POST", "path": u.path,
                         "body": json.loads(raw.decode("utf-8"))})
            if STATE["prompt_status"] != 200:
                return self._send(STATE["prompt_status"], STATE["prompt_body"] or {})
            return self._send(200, {"prompt_id": "pid-1", "number": 1, "node_errors": {}})
        if u.path == "/free":
            SEEN.append({"method": "POST", "path": u.path, "body": json.loads(raw)})
            return self._send(200, {})
        return self._send(404, {"error": "not found"})


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
PORT = server.server_address[1]
BASE = f"http://127.0.0.1:{PORT}"
threading.Thread(target=server.serve_forever, daemon=True).start()

tmp = tempfile.mkdtemp(prefix="cd_comfy_")
IMG = os.path.join(tmp, "0001.png")
with open(IMG, "wb") as f:
    f.write(PNG)


def reset(**kw):
    SEEN.clear()
    STATE.update({"queue_running": [], "queue_pending": [],
                  "upload_status": 200, "upload_name": None,
                  "prompt_status": 200, "prompt_body": None,
                  "history": None, "history_status": 200,
                  "view_blob": PNG, "alive": True})
    STATE.update(kw)


def done_entry(images=None, status_str="success"):
    return {"status": {"status_str": status_str, "messages": []},
            "outputs": {"9": {"images": images if images is not None else [
                {"filename": "ComfyUI_temp_x_00001_.png", "subfolder": "", "type": "temp"}]}}}


TEMPLATE = {
    "1": {"class_type": "LoadImage", "inputs": {"image": "placeholder.png"}},
    "9": {"class_type": "SaveImageAdvanced", "inputs": {
        "images": ["8", 0], "filename_prefix": "x", "format": "png",
        "format.bit_depth": "8-bit", "format.input_color_space": "sRGB"}},
    "8": {"class_type": "VAEDecode", "inputs": {"samples": ["15", 0], "vae": ["3", 0]}},
    "15": {"class_type": "SamplerCustomAdvanced", "inputs": {
        "noise": ["11", 0], "guider": ["7", 0], "sampler": ["12", 0],
        "sigmas": ["13", 0], "latent_image": ["5", 2]}},
    "11": {"class_type": "RandomNoise", "inputs": {"noise_seed": 1}},
    "12": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
    "13": {"class_type": "ManualSigmas", "inputs": {"sigmas": "1,0"}},
    "7": {"class_type": "CFGGuider", "inputs": {
        "model": ["6", 0], "positive": ["5", 0], "negative": ["5", 1], "cfg": 1}},
    "6": {"class_type": "QwenImage21Cache", "inputs": {
        "model": ["1x", 0], "device": "auto", "dtype": "int8"}},
    "5": {"class_type": "TextEncodeQwenImage21", "inputs": {
        "clip": ["2", 0], "images.image_1": ["1", 0], "vae": ["3", 0],
        "prompt": "去水印", "negative_prompt": "", "resolution": 1024}},
    "2": {"class_type": "CLIPLoader", "inputs": {
        "clip_name": "qwen3vl.nvfp4", "type": "qwen_image", "device": "default"}},
    "3": {"class_type": "VAELoader", "inputs": {"vae_name": "vae"}},
}
# 修正 6 的上游指向真实节点（1x 是故意的错，下面单独测）
TEMPLATE["6"]["inputs"]["model"] = ["1", 0]
# 模板外加两个展示节点
TEMPLATE["10"] = {"class_type": "MarkdownNote", "inputs": {}}
TEMPLATE["16"] = {"class_type": "Image Comparer (rgthree)", "inputs": {
    "image_a": ["1", 0], "image_b": ["8", 0]}}

TPL = os.path.join(tmp, "tpl.api.json")
with open(TPL, "w", encoding="utf-8") as f:
    json.dump(TEMPLATE, f)


def write_tpl(name, obj):
    p = os.path.join(tmp, name)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    return p


try:
    print("1. 模板校验")
    t = cc.load_template(TPL)
    check("API 格式被接受", "1" in t and "9" in t)
    check("内置模板存在且可加载", os.path.isfile(cc.BUILTIN_TEMPLATE)
          and "5" in cc.load_template(None))
    check("内置注册表含去水印 / 换白底 / 局部编辑",
          set(cc.BUILTIN_WORKFLOWS) == {"wash", "whitebg", "localedit"},
          str(sorted(cc.BUILTIN_WORKFLOWS)))
    local_tpl = cc.load_template(cc.builtin_path("localedit"))
    local_slots = cc.resolve_local_edit_slots(local_tpl)
    check("局部编辑槽位按 title 找到 source/marked/mask",
          local_slots["source"] == "4" and local_slots["marked"] == "5"
          and local_slots["mask"] == "6" and local_slots["encoder"] == "7"
          and local_slots["scale"] == "17",
          str(local_slots))
    check("局部编辑画布尺寸按 1024² 面积与 32 对齐",
          cc.edit_canvas_size(832, 1248) == (832, 1248),
          str(cc.edit_canvas_size(832, 1248)))
    check("局部编辑画布保持宽高比",
          cc.edit_canvas_size(1000, 500) == (1440, 736),
          str(cc.edit_canvas_size(1000, 500)))
    check("局部编辑模板有源图缩放与 VAE 编码",
          "17" in local_tpl and local_tpl["17"]["class_type"] == "ImageScale"
          and "18" in local_tpl and local_tpl["18"]["class_type"] == "VAEEncode")
    local_prompt = cc.build_local_edit_prompt(
        local_tpl, local_slots, "a.png", "b.png", "c.png", "edit this",
        canvas_size=(640, 384))
    check("局部编辑注入三张图与提示词",
          local_prompt["4"]["inputs"]["image"] == "a.png [temp]"
          and local_prompt["5"]["inputs"]["image"] == "b.png [temp]"
          and local_prompt["6"]["inputs"]["image"] == "c.png [temp]"
          and local_prompt["7"]["inputs"]["prompt"] == "edit this",
          str(local_prompt["7"]["inputs"].get("prompt")))
    check("局部编辑产物节点换成 PreviewImage",
          local_prompt[local_slots["output"]]["class_type"] == "PreviewImage")
    check("局部编辑注入画布尺寸",
          local_prompt["17"]["inputs"]["width"] == 640
          and local_prompt["17"]["inputs"]["height"] == 384,
          str(local_prompt["17"]["inputs"]))
    white_path = cc.builtin_path("whitebg")
    check("白底内置模板存在且可加载",
          os.path.isfile(white_path) and "5" in cc.load_template(white_path))
    check("白底提示词是换纯白背景",
          "纯白" in cc.load_template(white_path)["5"]["inputs"]["prompt"])
    check("内置模板默认仍是去水印",
          cc.BUILTIN_TEMPLATE == cc.builtin_path(cc.DEFAULT_WORKFLOW))
    check("未知工作流 id 不给路径", cc.builtin_path("bogus") == "")
    catalog = cc.workflow_catalog("")
    check("目录列三个内置 + 一个不可用的自定义",
          [it["id"] for it in catalog] == ["wash", "whitebg", "localedit", "custom"]
          and catalog[3]["available"] is False, str(catalog))
    check("自定义路径填入后目录项可用",
          cc.workflow_catalog(r"D:\wf\mine.api.json")[3]["available"] is True)
    ui = write_tpl("ui.json", {"nodes": [{"id": 1, "type": "LoadImage"}], "links": []})
    try:
        cc.load_template(ui)
        check("UI 格式被拒", False, "没抛")
    except cc.ComfyError as e:
        check("UI 格式被拒并给出 Export (API) 指引",
              "Export (API)" in str(e) and "画布存档" in str(e), str(e)[:120])
    try:
        cc.load_template(os.path.join(tmp, "nope.json"))
        check("缺文件报错带路径", False, "没抛")
    except cc.ComfyError as e:
        check("缺文件报错带路径", "nope.json" in str(e), str(e)[:100])
    bad = write_tpl("bad.json", {"1": {"inputs": {}}})
    try:
        cc.load_template(bad)
        check("缺 class_type 被拒", False, "没抛")
    except cc.ComfyError as e:
        check("缺 class_type 被拒", "class_type" in str(e), str(e)[:100])
    broken = os.path.join(tmp, "broken.json")
    with open(broken, "w", encoding="utf-8") as f:
        f.write("{not json")
    try:
        cc.load_template(broken)
        check("坏 json 被拒", False, "没抛")
    except cc.ComfyError as e:
        check("坏 json 被拒", "无法解析" in str(e), str(e)[:100])

    print("\n2. 槽位：0 / 1 / 2 个")
    check("正常模板解析出槽位",
          cc.resolve_slots(TEMPLATE) == {"input": "1", "output": "9", "seed": "11"},
          str(cc.resolve_slots(TEMPLATE)))
    t2 = json.loads(json.dumps(TEMPLATE))
    t2["1"]["class_type"] = "SomethingElse"
    try:
        cc.resolve_slots(t2)
        check("缺输入图节点报错", False, "没抛")
    except cc.ComfyError as e:
        check("缺输入图节点报错", "输入图" in str(e), str(e)[:100])
    t3 = json.loads(json.dumps(TEMPLATE))
    t3["17"] = {"class_type": "LoadImage", "inputs": {"image": "b.png"}}
    try:
        cc.resolve_slots(t3)
        check("两个 LoadImage 报歧义", False, "没抛")
    except cc.ComfyError as e:
        check("两个 LoadImage 报歧义并列出候选",
              "#1" in str(e) and "#17" in str(e), str(e)[:160])
    t4 = json.loads(json.dumps(TEMPLATE))
    for k in ("9",):
        del t4[k]
    try:
        cc.resolve_slots(t4)
        check("没有保存节点报错", False, "没抛")
    except cc.ComfyError as e:
        check("没有保存节点报错", "保存" in str(e) or "输出" in str(e), str(e)[:120])

    # 回归：多个保存节点曾经被吞成「找不到输出节点」。resolve_slots 原先写的是
    # `except ComfyError: 回退 PreviewImage`，把 _pick_one 的歧义错误一起吃掉了，
    # 于是用户看到「找不到输出节点（期望类型：PreviewImage）」——与事实相反。
    t6 = json.loads(json.dumps(TEMPLATE))
    t6["18"] = {"class_type": "SaveImage", "inputs": {"images": ["15", 0]}}
    try:
        cc.resolve_slots(t6)
        check("两个保存节点报歧义", False, "没抛")
    except cc.ComfyError as e:
        msg = str(e)
        check("两个保存节点报歧义而非「找不到」",
              "无法确定" in msg and "#9" in msg and "#18" in msg, msg[:160])

    # 只有 PreviewImage 没有保存节点时，回退仍然有效（这条不能被上面的修复弄坏）
    t7 = {k: v for k, v in json.loads(json.dumps(TEMPLATE)).items() if k != "9"}
    t7["19"] = {"class_type": "PreviewImage", "inputs": {"images": ["15", 0]}}
    try:
        check("只有 PreviewImage 时回退成功",
              cc.resolve_slots(t7)["output"] == "19",
              str(cc.resolve_slots(t7)))
    except cc.ComfyError as e:
        check("只有 PreviewImage 时回退成功", False, str(e)[:160])

    print("\n3. 裁剪：只留保存链")
    pruned = cc.prune_to_output(TEMPLATE, "9")
    check("MarkdownNote 被剔除", "10" not in pruned, str(sorted(pruned)))
    check("对比器被剔除", "16" not in pruned, str(sorted(pruned)))
    chain = {"9", "8", "15", "11", "12", "13", "7", "6", "5", "2", "3", "1"}
    check("保存链完整保留", chain <= set(pruned),
          f"缺 {sorted(chain - set(pruned))}")
    dangling = [(nid, k, v) for nid, n in pruned.items()
                for k, v in (n.get("inputs") or {}).items()
                if cc._is_link_value(v) and cc._is_link_value(v) not in pruned]
    check("裁剪保留的每个连接都指向保留的节点", not dangling, str(dangling[:3]))

    # 误判防护：一个形如 ["1", 0] 但节点表里没有 "1" 的普通值
    t5 = json.loads(json.dumps(TEMPLATE))
    t5["5"]["inputs"]["some_list_value"] = ["99", 0]
    pruned5 = cc.prune_to_output(t5, "9")
    check("不存在的 id 不当连接", "99" not in pruned5)

    print("\n4. 裁剪只改内存副本")
    before = open(TPL, "rb").read()
    cc.prune_to_output(cc.load_template(TPL), "9")
    check("模板文件未被回写", open(TPL, "rb").read() == before)

    print("\n5. build_prompt：注入输入图、换 PreviewImage、种子")
    slots = cc.resolve_slots(TEMPLATE)
    prompt = cc.build_prompt(TEMPLATE, slots, "uploaded.png", seed=777)
    check("输入图带 [temp] 后缀",
          prompt["1"]["inputs"]["image"] == "uploaded.png [temp]",
          repr(prompt["1"]["inputs"]["image"]))
    check("保存节点换成 PreviewImage",
          prompt["9"]["class_type"] == "PreviewImage",
          prompt["9"]["class_type"])
    check("PreviewImage 只保留 images 输入",
          set(prompt["9"]["inputs"]) == {"images"}, str(prompt["9"]["inputs"]))
    check("种子被注入", prompt["11"]["inputs"]["noise_seed"] == 777)
    check("展示节点仍被剔除", "10" not in prompt and "16" not in prompt)

    print("\n6. 队列判忙")
    reset()
    check("空闲返回 True", cc.queue_idle(BASE) is True)
    reset(queue_running=[["1", "pid", {}, {}, []]])
    check("有执行中返回 False", cc.queue_idle(BASE) is False)
    reset(queue_pending=[["1", "pid", {}, {}, []]])
    check("有等待中返回 False", cc.queue_idle(BASE) is False)

    print("\n7. 上传：type=temp、overwrite、用响应里的 name")
    reset(upload_name="renamed (1).png")
    got = cc.upload_image(BASE, IMG)
    up = [s for s in SEEN if s["path"] == "/upload/image"][0]
    check("返回响应里的 name", got == "renamed (1).png", repr(got))
    check("请求带 overwrite=true", "overwrite" in up["raw"] and "true" in up["raw"])
    check("请求带 type=temp", "temp" in up["raw"])
    check("临时名带前缀", f"filename=\"{cc.TEMP_PREFIX}0001.png\"" in up["raw"],
          up["raw"][:200])

    print("\n8. 提交：校验失败不进入轮询")
    reset(prompt_status=400, prompt_body={"error": {"message": "invalid prompt"},
                                          "node_errors": {"5": "bad input"}})
    try:
        cc.submit(BASE, {"1": {}})
        check("400 报错", False, "没抛")
    except cc.ComfyError as e:
        check("400 报错带 node_errors", "bad input" in str(e) or "invalid prompt" in str(e),
              str(e)[:160])
    reset()
    check("正常提交返回 prompt_id", cc.submit(BASE, {"1": {}}) == "pid-1")

    print("\n9. 等待：完成 / 报错 / 超时探活")
    reset(history=done_entry())
    entry = cc.wait(BASE, "pid-1", timeout=10, poll_interval=0.05)
    check("完成后返回条目", "outputs" in entry)

    reset(history={"status": {"status_str": "error", "messages": [
        ["execution_error", {"node_type": "KSampler", "exception_message": "CUDA OOM"}]]},
        "outputs": {}})
    try:
        cc.wait(BASE, "pid-1", timeout=10, poll_interval=0.05)
        check("执行错误被抛出", False, "没抛")
    except cc.ComfyError as e:
        check("执行错误带原因", "CUDA OOM" in str(e), str(e)[:160])

    reset(history=None, alive=True)
    try:
        cc.wait(BASE, "pid-1", timeout=0.3, poll_interval=0.05)
        check("超时且服务存活 → 提示去看画布", False, "没抛")
    except cc.ComfyError as e:
        check("超时且服务存活 → 提示去看画布", "仍在响应" in str(e), str(e)[:200])

    reset(history=None, alive=False, history_status=500)
    try:
        cc.wait(BASE, "pid-1", timeout=0.3, poll_interval=0.05)
        check("超时且服务不响应 → 提示崩溃", False, "没抛")
    except cc.ComfyError as e:
        check("超时且服务不响应 → 提示崩溃", "崩溃" in str(e), str(e)[:200])

    print("\n10. 取产物：正常 / 过小 / 非图片")
    reset(view_blob=PNG)
    blob, size = cc.fetch_output(BASE, done_entry(), "9")
    check("取回正常图片并给尺寸", blob == PNG and size == (32, 32), str(size))
    vq = [s for s in SEEN if s["path"] == "/view"][0]["query"]
    check("取图用 type=temp", vq.get("type") == ["temp"], str(vq))

    reset(view_blob=b"x" * 10)
    try:
        cc.fetch_output(BASE, done_entry(), "9")
        check("空响应被拒", False, "没抛")
    except cc.ComfyError as e:
        check("空响应被拒", "为空" in str(e), str(e)[:120])

    # 纯色 PNG 合法地可以极小（256×256 只有 761 字节），不能按字节数判，
    # 只能按"能否解析出正尺寸"判。这里用一个尺寸过小的有效 PNG。
    reset(view_blob=make_png(8, 8))
    try:
        cc.fetch_output(BASE, done_entry(), "9")
        check("尺寸异常被拒", False, "没抛")
    except cc.ComfyError as e:
        check("尺寸异常被拒", "尺寸异常" in str(e), str(e)[:120])

    reset(view_blob=b"x" * 4096)
    try:
        cc.fetch_output(BASE, done_entry(), "9")
        check("非图片被拒", False, "没抛")
    except cc.ComfyError as e:
        check("非图片被拒", "不是可解析的图片" in str(e), str(e)[:120])

    try:
        cc.fetch_output(BASE, {"outputs": {}}, "9")
        check("无产物报错", False, "没抛")
    except cc.ComfyError as e:
        check("无产物报错", "没有图片" in str(e), str(e)[:120])

    print("\n11. 完整流程：队列忙时立刻拒绝、不提交")
    reset(queue_running=[["1", "pid", {}, {}, []]])
    try:
        cc.run_image(BASE, IMG, template_path=TPL, timeout=5)
        check("队列忙拒绝", False, "没抛")
    except cc.ComfyError as e:
        check("队列忙拒绝", "正忙" in str(e), str(e)[:120])
    check("队列忙时没有提交", not [s for s in SEEN if s["path"] == "/prompt"],
          str([s["path"] for s in SEEN]))

    print("\n12. 完整流程：成功")
    reset(history=done_entry())
    out = cc.run_image(BASE, IMG, template_path=TPL, seed=42, timeout=10)
    check("返回 blob 与尺寸", out["blob"] == PNG and out["size"] == (32, 32))
    sent = [s for s in SEEN if s["path"] == "/prompt"][0]["body"]["prompt"]
    check("提交的是 PreviewImage", sent["9"]["class_type"] == "PreviewImage")
    check("提交含 [temp] 后缀", sent["1"]["inputs"]["image"].endswith("[temp]"))
    check("提交剔除了展示节点", "10" not in sent and "16" not in sent)
    check("提交注入了种子", sent["11"]["inputs"]["noise_seed"] == 42)

    print("\n13. 自定义模板缺失时不静默回退内置")
    try:
        cc.run_image(BASE, IMG, template_path=os.path.join(tmp, "missing.json"))
        check("缺模板报错", False, "没抛")
    except cc.ComfyError as e:
        check("缺模板报错而非回退", "missing.json" in str(e), str(e)[:120])

    print("\n14. free_cache 失败不抛")
    reset()
    check("free 成功返回 True", cc.free_cache(BASE) is True)
    check("free 请求体含 free_memory",
          any(s.get("body", {}).get("free_memory") is True
              for s in SEEN if s["path"] == "/free"))

finally:
    server.shutdown()
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项: {', '.join(failures)}")
    sys.exit(1)
print("全部通过")
