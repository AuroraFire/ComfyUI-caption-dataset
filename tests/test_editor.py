"""Offline checks for the caption editor's pure logic.

ComfyUI's routes need the live server, but sentence splitting, cache behaviour and the
Baidu signature are plain Python and can be verified here. Run with the ComfyUI venv:

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_editor.py
"""

import hashlib
import importlib.util
import json
import os
import random
import shutil
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))       # tests/
PKG = os.path.dirname(HERE)                              # 包根
MODULE = os.path.join(PKG, "translate.py")

spec = importlib.util.spec_from_file_location("cd_translate", MODULE)
tr = importlib.util.module_from_spec(spec)
sys.modules["cd_translate"] = tr
spec.loader.exec_module(tr)

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        failures.append(name)


print("=" * 68)
print("1. 切句")
text = ("trig_word, a female creature with blue fur, a cream muzzle and red eyes lies prone "
        "with her hips raised in an overgrown corridor, seen from behind so her "
        "backside and long tail dominate the frame. She wears a tight dark police "
        "uniform, her bare soles pointing toward the camera, and she glances back at "
        "the viewer with a blush. Rain water drips from her sleeve "
        "onto the concrete floor.")
sents = tr.split_sentences(text)
check("3 句", len(sents) == 3, str(len(sents)))
check("每句以句末标点结尾", all(s.endswith((".", "!", "?")) for s in sents),
      str([s[-1] for s in sents]))
check("拼回等于原句", " ".join(sents) == text)

# 缩写不应被切开
abbr = tr.split_sentences("Use e.g. this one. Then stop.")
check("e.g. 不被当句末", len(abbr) == 2, str(abbr))

empty = tr.split_sentences("   ")
check("空串返回空列表", empty == [], str(empty))

# 分隔符保真：编辑器按 (句子, 分隔符) 存，保存时拼回去必须逐字节还原原文。
# 原来前端写死 " ".join，多段落 caption 一保存就把空行压平，逐句视图上看不出来。
print("   分隔符保真")
para = "First line here. Second one.\n\nNew paragraph starts. It ends."
pairs = tr.split_sentences_with_seps(para)
check("段落切句数", len(pairs) == 4, str([p[0] for p in pairs]))
check("空行被记在第二句后",
      pairs[1][1] == "\n\n", repr(pairs[1][1]))
check("拼回与原文逐字节一致",
      "".join(s + sep for s, sep in pairs) == para,
      repr("".join(s + sep for s, sep in pairs)))
check("split_sentences 仍返回纯句子",
      tr.split_sentences(para) == [p[0] for p in pairs])

# 缩写合并时也要沿用原分隔符，否则「e.g.」后的换行会丢
abbr_nl = "Use e.g.\nthis one. Done."
pairs2 = tr.split_sentences_with_seps(abbr_nl)
check("缩写合并后仍逐字节还原",
      "".join(s + sep for s, sep in pairs2) == abbr_nl,
      repr("".join(s + sep for s, sep in pairs2)))

print("\n2. 长句切块（百度单次上限）")
long_sentence = "word " * 500  # 2500 chars
chunks = tr.split_for_api(long_sentence, limit=1800)
check("被切成多块", len(chunks) > 1, str(len(chunks)))
check("每块不超限", all(len(c) <= 1800 for c in chunks),
      str([len(c) for c in chunks]))
short = tr.split_for_api("short text", limit=1800)
check("短句不切", short == ["short text"], str(short))

print("\n3. 翻译缓存")
tmpdir = tempfile.mkdtemp(prefix="cd_cache_")
try:
    cache_path = os.path.join(tmpdir, "cache.jsonl")
    c1 = tr.TranslationCache(cache_path)
    c1.put_source("Hello world", "en", "zh", "你好世界")
    check("写入后可读", c1.get("Hello world", "en", "zh") == "你好世界",
          str(c1.get("Hello world", "en", "zh")))
    check("语言不同则未命中", c1.get("Hello world", "en", "ja") is None)

    # 新实例从磁盘恢复
    c2 = tr.TranslationCache(cache_path)
    check("重启后仍在", c2.get("Hello world", "en", "zh") == "你好世界")

    # 同键覆盖：最后写入的胜出
    c2.put_source("Hello world", "en", "zh", "您好，世界")
    c3 = tr.TranslationCache(cache_path)
    check("覆盖生效", c3.get("Hello world", "en", "zh") == "您好，世界",
          str(c3.get("Hello world", "en", "zh")))

    # 源句被记录，便于审计
    lines = [json.loads(l) for l in open(cache_path, encoding="utf-8") if l.strip()]
    check("缓存记录了源句", any(row.get("s") == "Hello world" for row in lines))
finally:
    shutil.rmtree(tmpdir, ignore_errors=True)

print("\n4. 百度签名算法")
app_id, secret, q = "2015063000000001", "12345678", "apple"
salt = 1435660288
expected = hashlib.md5((app_id + q + str(salt) + secret).encode("utf-8")).hexdigest()
# 官方文档给出的示例值
check("签名与百度文档示例一致", expected == "f89f9594663708c1605f3d736d01d2d4", expected)

print("\n5. 错误码表")
check("54003 可重试", "54003" in tr.RETRYABLE)
check("54004 不可重试（余额不足）", "54004" not in tr.RETRYABLE)
check("错误码有中文说明", "54004" in tr.ERROR_MESSAGES)

print("\n6. 凭据读写")
tmpdir = tempfile.mkdtemp(prefix="cd_cred_")
try:
    check("初始为空", tr.load_credentials(tmpdir) == ("", ""))
    tr.save_credentials(tmpdir, " app1 ", " secret1 ")
    check("保存后读回（已去空格）",
          tr.load_credentials(tmpdir) == ("app1", "secret1"),
          str(tr.load_credentials(tmpdir)))
    with open(tr.config_path(tmpdir), encoding="utf-8") as f:
        data = json.load(f)
    check("落盘为 JSON", data == {"app_id": "app1", "secret_key": "secret1"}, str(data))
finally:
    shutil.rmtree(tmpdir, ignore_errors=True)

print("\n7. HTTP 调用（用假 client，不联网）")
# 回归：曾经写成 resp.status，httpx 的 Response 只有 status_code，
# 于是每次真实翻译都在成功响应上抛 AttributeError，缓存里一条都存不下来。
import asyncio


class _FakeResp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = payload if isinstance(payload, str) else json.dumps(payload)

    async def json(self, content_type=None):
        return self._payload


class _FakeClient:
    def __init__(self, resp):
        self.resp = resp
        self.calls = 0
        self.last_data = None

    async def post(self, url, data=None, **kw):
        self.calls += 1
        self.last_data = data
        return self.resp


ok = _FakeClient(_FakeResp(200, {"trans_result": [{"dst": "苹果"}]}))
got = asyncio.run(tr._call_baidu(ok, "apple", "app", "sec", "en", "zh"))
check("200 正常返回译文", got == "苹果", got)
check("请求体带 q/appid/salt/sign",
      {"q", "appid", "salt", "sign"} <= set(ok.last_data or {}), str(ok.last_data))

# 500 且不可重试（retries=0）→ BaiduError，不能是 AttributeError
bad = _FakeClient(_FakeResp(500, {}))
try:
    asyncio.run(tr._call_baidu(bad, "apple", "app", "sec", "en", "zh", retries=0))
    check("HTTP 500 抛 BaiduError", False, "没有抛错")
except tr.BaiduError as e:
    check("HTTP 500 抛 BaiduError", "500" in str(e), str(e))
except AttributeError as e:
    check("HTTP 500 抛 BaiduError", False, f"仍是 AttributeError: {e}")

# 错误码路径
err = _FakeClient(_FakeResp(200, {"error_code": "54004"}))
try:
    asyncio.run(tr._call_baidu(err, "apple", "app", "sec", "en", "zh", retries=0))
    check("错误码转成中文提示", False, "没有抛错")
except tr.BaiduError as e:
    check("错误码转成中文提示", "余额不足" in str(e), str(e))

# 空结果
blank = _FakeClient(_FakeResp(200, {"trans_result": []}))
try:
    asyncio.run(tr._call_baidu(blank, "apple", "app", "sec", "en", "zh", retries=0))
    check("空结果报错", False, "没有抛错")
except tr.BaiduError as e:
    check("空结果报错", "空结果" in str(e), str(e))

# 非 JSON 响应（百度风控页、网关错误页）要报出原文，不能只说 JSONDecodeError
html = _FakeClient(_FakeResp(200, "<html>blocked</html>"))
try:
    asyncio.run(tr._call_baidu(html, "apple", "app", "sec", "en", "zh", retries=0))
    check("非 JSON 响应报错", False, "没有抛错")
except tr.BaiduError as e:
    check("非 JSON 响应报错", "原始响应" in str(e) and "blocked" in str(e), str(e))

print("\n8. force 跳过缓存（真调 translate_sentences）")
# translate_sentences 内部 `import httpx`，所以替换 sys.modules 就能塞进假客户端，
# 不联网也能验证「重翻」确实重新请求而不是读缓存。
import types


class _FakeAsyncClient:
    made = []

    def __init__(self, *a, **kw):
        self.inner = _FakeClient(_FakeResp(200, {"trans_result": [{"dst": "新译文"}]}))
        _FakeAsyncClient.made.append(self.inner)

    async def __aenter__(self):
        return self.inner

    async def __aexit__(self, *a):
        return False


fake_httpx = types.ModuleType("httpx")
fake_httpx.AsyncClient = _FakeAsyncClient
real_httpx = sys.modules.get("httpx")
sys.modules["httpx"] = fake_httpx
try:
    tmpdir = tempfile.mkdtemp(prefix="cd_force_")
    try:
        fc = tr.TranslationCache(os.path.join(tmpdir, "c.jsonl"))
        fc.put_source("Hello", "en", "zh", "旧译文")

        cached_run = asyncio.run(
            tr.translate_sentences(["Hello"], "app", "sec", fc))
        check("不 force 时读缓存、不发请求",
              cached_run[0]["cached"] and cached_run[0]["translated"] == "旧译文"
              and not _FakeAsyncClient.made,
              str(cached_run))

        forced_run = asyncio.run(
            tr.translate_sentences(["Hello"], "app", "sec", fc, force=True))
        check("force 时重新请求", len(_FakeAsyncClient.made) == 1,
              str(len(_FakeAsyncClient.made)))
        check("force 返回新译文",
              forced_run[0]["translated"] == "新译文" and not forced_run[0]["cached"],
              str(forced_run))
        check("force 结果写回缓存", fc.get("Hello", "en", "zh") == "新译文",
              str(fc.get("Hello", "en", "zh")))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
finally:
    if real_httpx is not None:
        sys.modules["httpx"] = real_httpx
    else:
        sys.modules.pop("httpx", None)

print("\n9. 译文管理（列表 / 编辑 / 删除 / 压缩）")
tmpdir = tempfile.mkdtemp(prefix="cd_mgr_")
try:
    p = os.path.join(tmpdir, "cache.jsonl")
    c = tr.TranslationCache(p)
    c.put_source("First sentence.", "en", "zh", "第一句。")
    c.put_source("Second sentence.", "en", "zh", "第二句。")
    c.put_source("First sentence.", "en", "zh", "第一句改。")  # 同键覆盖

    items = c.items()
    check("列表去重到 2 条", len(items) == 2, str(len(items)))
    check("列表保留原句", all(r["s"] for r in items), str([r["s"] for r in items]))
    check("列表有时间戳", all(r["t"] > 0 for r in items))
    check("覆盖后是最新译文",
          c.get("First sentence.", "en", "zh") == "第一句改。",
          str(c.get("First sentence.", "en", "zh")))

    # 编辑
    k1 = tr.TranslationCache.key("First sentence.", "en", "zh")
    check("按键取到记录", c.get_by_key(k1) is not None)
    check("编辑成功", c.update(k1, "人工校对版"), "update 返回 False")
    check("编辑后读到新值", c.get("First sentence.", "en", "zh") == "人工校对版",
          str(c.get("First sentence.", "en", "zh")))
    check("编辑保留原句", c.get_by_key(k1)["s"] == "First sentence.",
          str(c.get_by_key(k1)))

    # 编辑要落盘，不能只在内存
    c2 = tr.TranslationCache(p)
    check("编辑已写入磁盘", c2.get("First sentence.", "en", "zh") == "人工校对版",
          str(c2.get("First sentence.", "en", "zh")))

    # 删除
    k2 = tr.TranslationCache.key("Second sentence.", "en", "zh")
    check("删除返回 True", c.delete(k2))
    check("删除后读不到", c.get("Second sentence.", "en", "zh") is None)
    check("删除不存在的返回 False", c.delete("deadbeef") is False)

    c3 = tr.TranslationCache(p)
    check("删除已落盘", c3.get("Second sentence.", "en", "zh") is None)
    check("删除后文件里不含旧句子",
          "Second sentence." not in open(p, encoding="utf-8").read())

    # 压缩：重复写入后行数应下降
    for _ in range(5):
        c3.put_source("First sentence.", "en", "zh", "人工校对版")
    raw_lines = sum(1 for l in open(p, encoding="utf-8") if l.strip())
    out = c3.compact()
    check("压缩前有重复行", raw_lines > 1, str(raw_lines))
    check("压缩后只剩唯一键", out["after"] == 1, str(out))
    check("压缩丢弃了重复行", out["dropped"] > 0, str(out))
    after_lines = sum(1 for l in open(p, encoding="utf-8") if l.strip())
    check("文件行数等于去重条数", after_lines == 1, str(after_lines))
finally:
    shutil.rmtree(tmpdir, ignore_errors=True)

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项: {', '.join(failures)}")
    sys.exit(1)
print("全部通过")
