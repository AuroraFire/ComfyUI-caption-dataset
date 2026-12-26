"""模型目录、动态显存阈值、自定义路径与下载引擎测试。

所有 HTTP（httpx.Client）与 subprocess.Popen 全部打桩并断言调用次数；
RUNTIME_DIR / CONFIG_FILE / 模型目录全部指向临时目录，零真实网络、零真实模型写入。
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import types

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
sys.path.insert(0, PKG)

FAILED = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILED.append(name)


pkg = types.ModuleType("cdsetup")
pkg.__path__ = [PKG]
sys.modules["cdsetup"] = pkg


def _load_sub(name):
    spec = importlib.util.spec_from_file_location(f"cdsetup.{name}",
                                                 os.path.join(PKG, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"cdsetup.{name}"] = mod
    setattr(pkg, name, mod)
    spec.loader.exec_module(mod)
    return mod


mc = _load_sub("model_catalog")
ms = _load_sub("model_setup")
lm = importlib.import_module("localmt")
rc = importlib.import_module("recaption")
oa = importlib.import_module("openai_client")
ec = _load_sub("envcheck")


class FakeRequest:
    def __init__(self, body=None):
        self._body = body or {}

    async def json(self):
        return self._body


def call(handler, body=None):
    res = asyncio.run(handler(FakeRequest(body)))
    return res.status, json.loads(res.text)


# 假 httpx.Client：按请求 URL 返回注册的字节或状态码，记录全部请求
HTTP_CALLS = []
HTTP_BEHAVIOR = {}  # url -> dict(body=bytes, status=int, on_iter=callable)


class FakeStreamResp:
    def __init__(self, status_code, data):
        self.status_code = status_code
        self._data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_bytes(self, chunk_size):
        for i in range(0, len(self._data), chunk_size):
            yield self._data[i:i + chunk_size]


class FakeHttpClient:
    def __init__(self, *args, **kwargs):
        self.kwargs = kwargs

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def build_request(self, method, url, headers=None):
        return ("req", method, url, headers)

    def send(self, req, follow_redirects=True):
        return type("HResp", (), {"status_code": 200})()

    def stream(self, method, url, headers=None):
        headers = dict(headers or {})
        HTTP_CALLS.append({"method": method, "url": url, "headers": headers})
        beh = HTTP_BEHAVIOR.get(url)
        if beh is None:
            return FakeStreamResp(404, b"not found")
        status = int(beh.get("status", 200))
        data = beh.get("body", b"")
        # 自动响应 Range 头：模拟真实服务端 206
        if headers.get("Range") and "status" not in beh:
            off = int(headers["Range"].split("=")[1].split("-")[0])
            data = data[off:]
            status = 206
        return FakeStreamResp(status, data)


ms._http_client = lambda: FakeHttpClient()


def _tiny_preset(preset_id="localmt_1_8b_q4", content=b"GGUF" + b"x" * 4096):
    p = mc.get_preset(preset_id)
    sha = hashlib.sha256(content).hexdigest()
    p["files"] = [{"name": p["files"][0]["name"], "size": len(content), "sha256": sha}]
    p["target_subdir"] = ""
    mc.PRESETS[:] = [p if x["id"] == preset_id else x for x in mc.PRESETS]
    mc._BY_ID[preset_id] = p
    return p, sha


tmp = tempfile.mkdtemp(prefix="cd_model_setup_test_")
orig_models_dir = ms.MODELS_LLM_DIR
orig_min_disk = ms.MIN_FREE_DISK_MARGIN
orig_by_id = dict(mc._BY_ID)
orig_presets = list(mc.PRESETS)
try:
    models_root = os.path.join(tmp, "models", "LLM")
    os.makedirs(models_root, exist_ok=True)
    ms.MODELS_LLM_DIR = models_root
    ms.MIN_FREE_DISK_MARGIN = 1024  # 测试小文件下只需 1 KiB 余量
    cache_path = os.path.join(tmp, "runtime", "model_downloads.json")
    mgr = ms.DownloadManager(models_root=models_root, cache_path=cache_path)

    print("1. 模型目录完整性")
    check("预设 ID 唯一且共 5 档", len({p["id"] for p in orig_presets}) == 5)
    sim_files = mc.get_preset("similarity")["files"]
    check("相似度清单 23 个文件", len(sim_files) == 23, str(len(sim_files)))
    check("相似度必需文件齐（config.json / model.safetensors / tokenizer.json）",
          all(n in {f["name"] for f in sim_files}
              for n in ("config.json", "model.safetensors", "tokenizer.json", "LICENSE")))
    valid = all(
        len(f["sha256"]) == 64
        and "/" not in f["name"] and "\\" not in f["name"] and ".." not in f["name"]
        and f["size"] > 0
        for p in orig_presets for f in p["files"]
    )
    check("全部文件 sha256 为 64 位 hex、文件名为纯文件名", valid)
    recap_names = [f["name"] for f in mc.get_preset("recaption_q5")["files"]]
    check("Q5 预设文件名与 recaption 默认常量一致",
          recap_names == [rc.TORIIGATE_MODEL_NAME, rc.TORIIGATE_MMPROJ_NAME],
          str(recap_names))

    print("\n2. 下载：正常落盘、断点续传、哈希失败与取消")
    content = b"GGUF" + b"0123456789abcdef" * 5000  # ~80 KB
    p18, sha18 = _tiny_preset("localmt_1_8b_q4", content)
    url = ms.file_url("https://huggingface.co", p18, p18["files"][0]["name"])
    HTTP_BEHAVIOR[url] = {"body": content}
    HTTP_CALLS.clear()
    mgr.start("localmt_1_8b_q4")
    for _ in range(100):
        if mgr.task_snapshot()["state"] in ("done", "error"):
            break
        time.sleep(0.02)
    t1 = mgr.task_snapshot()
    target = ms.target_path_for(p18, p18["files"][0]["name"], models_root)
    check("下载成功状态 done", t1["state"] == "done", str(t1))
    check("文件已落盘且 sha 正确", os.path.isfile(target) and hashlib.sha256(open(target, "rb").read()).hexdigest() == sha18)
    check("预设安装状态变为已安装", mgr.preset_installed(p18))
    check("无残留 .part", not os.path.isfile(target + ".part"))

    # 断点续传：先放一半 .part，服务端回 206
    os.remove(target)
    part = target + ".part"
    with open(part, "wb") as f:
        f.write(content[:20000])
    HTTP_CALLS.clear()
    mgr.start("localmt_1_8b_q4")
    for _ in range(100):
        if mgr.task_snapshot()["state"] == "done":
            break
        time.sleep(0.02)
    check("续传发出 Range: bytes=20000-",
          HTTP_CALLS and HTTP_CALLS[0]["headers"].get("Range") == "bytes=20000-",
          str(HTTP_CALLS))
    check("续传后文件完整", hashlib.sha256(open(target, "rb").read()).hexdigest() == sha18)

    # 服务端不支持 Range 回 200 -> 重写后成功
    os.remove(target)
    with open(part, "wb") as f:
        f.write(b"broken-prefix")
    HTTP_BEHAVIOR[url] = {"body": content, "status": 200}
    mgr.start("localmt_1_8b_q4")
    for _ in range(100):
        if mgr.task_snapshot()["state"] == "done":
            break
        time.sleep(0.02)
    check("Range 收到 200 时截断重写并校验通过",
          mgr.task_snapshot()["state"] == "done"
          and open(target, "rb").read() == content, str(mgr.task_snapshot()))

    # SHA256 不符：删 .part、不落正式文件
    os.remove(target)
    HTTP_BEHAVIOR[url] = {"body": b"GGUF" + b"WRONG" * 10}
    mgr.start("localmt_1_8b_q4")
    for _ in range(100):
        if mgr.task_snapshot()["state"] == "error":
            break
        time.sleep(0.02)
    check("SHA256 不符返回 error 且不写正式文件",
          mgr.task_snapshot()["state"] == "error" and not os.path.exists(target),
          str(mgr.task_snapshot()))
    check("SHA256 不符时清理 .part", not os.path.exists(part))

    # 磁盘不足预检
    ms.MIN_FREE_DISK_MARGIN = 10 ** 12
    mgr.start("localmt_1_8b_q4")
    for _ in range(100):
        if mgr.task_snapshot()["state"] == "error":
            break
        time.sleep(0.02)
    check("磁盘不足直接报错、不发请求", "磁盘空间不足" in mgr.task_snapshot()["error"]
          and mgr.task_snapshot()["state"] == "error", str(mgr.task_snapshot()))
    ms.MIN_FREE_DISK_MARGIN = 1024

    # 取消：在写循环里 set cancel，验证 .part 保留且状态为 cancelled
    class SlowClient(FakeHttpClient):
        def stream(self, method, url, headers=None):
            resp = super().stream(method, url, headers)
            mgr.cancel("localmt_1_8b_q4")
            return resp

    orig_http_factory = ms._http_client
    ms._http_client = lambda: SlowClient()
    mgr.start("localmt_1_8b_q4")
    for _ in range(100):
        if mgr.task_snapshot()["state"] in ("cancelled", "error", "done"):
            break
        time.sleep(0.02)
    ms._http_client = orig_http_factory
    check("取消任务状态为 cancelled 且保留 .part 供续传",
          mgr.task_snapshot()["state"] == "cancelled" and os.path.isfile(part),
          str(mgr.task_snapshot()))

    print("\n3. 路由白名单、配置校验与状态只读")
    routes = _load_sub("routes")
    orig_rt_dir, orig_cfg_file = routes.RUNTIME_DIR, routes.CONFIG_FILE
    routes.RUNTIME_DIR = os.path.join(tmp, "rt")
    routes.CONFIG_FILE = os.path.join(routes.RUNTIME_DIR, "editor_config.json")
    os.makedirs(routes.RUNTIME_DIR, exist_ok=True)
    routes._model_setup_mgr = mgr
    try:
        s, b = call(routes.api_setup_download, {"item": "unknown_item"})
        check("未知 item 返回 400", s == 400, str((s, b)))
        s, b = call(routes.api_setup_download,
                    {"item": "localmt_7b_q4", "url": "http://evil.example/x.gguf", "path": "C:\\evil.gguf"})
        # 合法 item 会忽略 url/path 注入字段并启动，这里立即取消并检查缓存外目录未创建
        if s == 202:
            mgr.cancel("localmt_7b_q4")
            time.sleep(0.1)
        check("注入的 url/path 不改变落盘位置且未知条目已 400",
              not os.path.exists(os.path.join(tmp, "C:\\evil.gguf")), str((s, b)))
        # 直接取消掉 7b 任务
        mgr.cancel("localmt_7b_q4")
        time.sleep(0.15)

        HTTP_CALLS.clear()
        s, b = call(routes.api_setup_status)
        check("GET setup/status 200 且零外网请求", s == 200 and not HTTP_CALLS, str((s, len(HTTP_CALLS))))
        check("状态快照含 5 个条目与显存阈值标签",
              len(b["items"]) == 5 and "min_free_vram_gb" in b["items"][0], str(len(b.get("items", []))))

        # 配置：坏路径提前 400 且不半保存 root
        good_root = os.path.join(tmp, "ds_root")
        os.makedirs(good_root, exist_ok=True)
        s, b = call(routes.api_save_config,
                    {"root": good_root, "localmt_model": os.path.join(tmp, "nope.gguf")})
        cfg_now = routes._load_config()
        check("坏模型路径 400 且不半保存 root", s == 400 and cfg_now.get("root", "") != good_root,
              str((s, cfg_now.get("root"))))
        bad_ext = os.path.join(tmp, "weights.safetensors")
        open(bad_ext, "wb").write(b"x")
        s, b = call(routes.api_save_config, {"localmt_model": bad_ext})
        check("非 .gguf 后缀拒绝保存", s == 400, str(s))

        gguf1 = os.path.join(tmp, "my_small.gguf")
        open(gguf1, "wb").write(b"GGUF" + b"a" * (3 * (1 << 20)))
        gguf2 = os.path.join(tmp, "my_mmproj.gguf")
        open(gguf2, "wb").write(b"GGUF" + b"b" * 1024)
        s, b = call(routes.api_save_config, {
            "localmt_model": gguf1, "localmt_min_free_vram_gb": 0,
            "recaption_model_path": gguf1, "recaption_mmproj_path": gguf2,
            "recaption_chat_handler": "mtmd", "download_source": "hf-mirror",
        })
        check("合法自定义模型配置保存成功", s == 200 and b["ok"], str((s, b)))
        cfg_now = routes._load_config()
        check("localmt_min_free_vram_gb=0 原样保存且配置回显为 0",
              cfg_now.get("localmt_min_free_vram_gb") == 0 and routes._localmt_min_vram(cfg_now) == 0)
        check("下载源保存为 hf-mirror 且映射镜像域名",
              routes._download_source(cfg_now) == "hf-mirror"
              and ms.source_base_url("hf-mirror") == "https://hf-mirror.com")
        m1, m2 = rc.model_paths(cfg_now)
        check("recaption.model_paths(cfg) 读到配置路径", m1 == gguf1 and m2 == gguf2, f"{m1}|{m2}")
        epaths = routes._env_paths(cfg_now)
        check("routes._env_paths 与 model_paths 同源一致",
              epaths["recaption_model"] == m1 and epaths["recaption_mmproj"] == m2)

        s, b = call(routes.api_save_config, {"localmt_min_free_vram_gb": 99})
        check("超范围显存阈值 400", s == 400)
        s, b = call(routes.api_save_config, {"recaption_chat_handler": "bogus"})
        check("非法 chat handler 400", s == 400)
        s, b = call(routes.api_save_config, {"download_source": "http://evil.com"})
        check("非法下载源 400", s == 400)

        # 自动估算阈值：3MB 文件 -> max(2.0, 0.003*1.25+0.8) = 2.0；4.8GB -> ~6.8
        routes._save_config({})
        big_cfg = {"localmt_model": os.path.join(tmp, "big.gguf")}
        with open(big_cfg["localmt_model"], "wb") as f:
            f.truncate(4 * (1024 ** 3))
        est = routes._localmt_min_vram(big_cfg)
        check("自定义 4 GiB GGUF 自动估算阈值为 5.8 GB", abs(est - 5.8) < 1e-6, str(est))

        # 环境检查自定义路径一致性（只读）
        cfg_env = dict(cfg_now, localmt_model=gguf1, recaption_model_path=gguf1, recaption_mmproj_path=gguf2)
        orig_load_cfg = routes._load_config
        routes._load_config = lambda: cfg_env
        try:
            s, b = call(routes.api_env_check, {"path": "C:\\secret"})
            by_id = {it["id"]: it for g in b["groups"] for it in g["items"]}
            check("env/check 使用配置中的重描述与翻译路径而非请求参数",
                  by_id["recaption_model"]["path"] == gguf1
                  and by_id["recaption_mmproj"]["path"] == gguf2
                  and by_id["localmt_model"]["path"] == gguf1
                  and by_id["localmt_model"]["status"] == "warn",
                  str(by_id.get("localmt_model")))
        finally:
            routes._load_config = orig_load_cfg
    finally:
        routes.RUNTIME_DIR = orig_rt_dir
        routes.CONFIG_FILE = orig_cfg_file
        routes._model_setup_mgr = None

    print("\n4. LocalMT 动态预检与 handler 选择")
    calls = []

    class FakeProc:
        def __init__(self, argv, **kw):
            calls.append(argv)
            self.stdin = None
            self.stdout = None
            self.stderr = None
            self.pid = 99999

        def poll(self):
            return None

    # 直接用 _start 前的命令拼装逻辑验证（打桩 Popen + _read_line + probe_free_vram_gb）
    mt = lm.LocalMT(gguf1, min_free_vram_gb=3.0)
    check("显式 min_free_vram_gb 生效", mt.min_free_vram_gb == 3.0)
    check("未传参默认仍为 5.8", lm.LocalMT(gguf1).min_free_vram_gb == lm.MIN_FREE_VRAM_GB == 5.8)
    mt0 = lm.LocalMT(gguf1, min_free_vram_gb=0)
    orig_probe = lm.probe_free_vram_gb
    lm.probe_free_vram_gb = lambda: 0.1  # 显存极少，若 threshold=0 不应抛显存不足
    orig_popen = lm.subprocess.Popen
    orig_read = lm.LocalMT._read_line
    lm.LocalMT._read_line = lambda self, timeout: {"ready": True}
    lm.subprocess.Popen = FakeProc
    try:
        mt0._start()
        check("threshold=0 时跳过显存不足拦截启动", mt0._last_error == "", str(mt0._last_error))
        cmd_flat = str(calls[0])
        check("threshold=0 透传给 worker --min-free-vram-gb 0", "'--min-free-vram-gb', '0.0'" in cmd_flat or "'--min-free-vram-gb', '0'" in cmd_flat, cmd_flat[-120:])
        lm.probe_free_vram_gb = lambda: 2.0
        mt_small = lm.LocalMT(gguf1, min_free_vram_gb=3.0)
        try:
            mt_small._start()
            check("小阈值下 2.0 GB 空闲触发预检拦截", False, "未拦截")
        except lm.LocalMTError as e:
            check("小阈值下 2.0 GB < 3.0 GB 触发预检拦截", "3.0 GB" in str(e), str(e))
    finally:
        lm.probe_free_vram_gb = orig_probe
        lm.subprocess.Popen = orig_popen
        lm.LocalMT._read_line = orig_read

    child_e = rc.child_env({"recaption_chat_handler": "mtmd", "openai_api_key": "should-not-pass"}, "/a.gguf", "/b.gguf")
    check("child_env 传本地模型与 handler 且不主动写 OpenAI Key 变量",
          child_e[rc.ENV_CHAT_HANDLER] == "mtmd"
          and child_e[rc.ENV_MODEL] == "/a.gguf"
          and oa.ENV_API_KEY not in child_e)

    print("\n5. 相似度环境脚本参数固定")
    popen_cmds = []

    class DummyPipe:
        def readline(self):
            return b""

    class DummyPopen:
        def __init__(self, cmd, **kw):
            popen_cmds.append(cmd)
            self.stdout = DummyPipe()

        def wait(self):
            return 0

    orig_ms_popen = ms.subprocess.Popen
    ms.subprocess.Popen = DummyPopen
    try:
        mgr2 = ms.DownloadManager(models_root=models_root, cache_path=cache_path)
        mgr2._run_similarity_env()
        cmd = popen_cmds[0]
        check("相似度环境命令含 -NoProfile -ExecutionPolicy Bypass -File 且脚本指向包内固定脚本",
              "-NoProfile" in cmd and "-File" in cmd and cmd[-1].endswith(os.path.join("scripts", "setup_similarity_env.ps1"))
              and "-Recreate" not in cmd, str(cmd))
    finally:
        ms.subprocess.Popen = orig_ms_popen
finally:
    ms.MODELS_LLM_DIR = orig_models_dir
    ms.MIN_FREE_DISK_MARGIN = orig_min_disk
    mc._BY_ID.clear()
    mc._BY_ID.update(orig_by_id)
    mc.PRESETS[:] = orig_presets
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + ("全部通过" if not FAILED else f"失败 {len(FAILED)} 项: {FAILED}"))
sys.exit(0 if not FAILED else 1)
