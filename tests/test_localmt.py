"""本地翻译引擎的测试。

不打桩模型推理——那要加载 4.8GB 权重，普通测试跑不起。这里守的是：
  · 纯逻辑（提示词构造、输出清洗）
  · 引擎管理器的生命周期契约（用假 worker 脚本替身）
  · 与百度共享缓存（这条最重要：切引擎不该重翻）
  · 错误路径（文件缺失、崩溃、超时）都能转成可读错误
"""

import asyncio
import importlib
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))       # tests/：临时文件写这里
PKG = os.path.dirname(HERE)                              # 包根，源码所在
sys.path.insert(0, PKG)

FAILED = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        FAILED.append(name)


def load(name):
    return importlib.import_module(name)


lm = load("localmt")
wk = load("localmt_worker")
tr = load("translate")


# --------------------------------------------------------------------------- #
print("\n1. 提示词与输出清洗")
# --------------------------------------------------------------------------- #

msgs = wk.build_messages("hello world", "zh")
check("返回两条消息", len(msgs) == 2, str(msgs))
check("首条是 system", msgs[0]["role"] == "system")
check("末条是 user", msgs[1]["role"] == "user")
check("user 内容是原文", msgs[1]["content"] == "hello world")
check("system 指明目标语言", "Chinese" in msgs[0]["content"], msgs[0]["content"])
check("system 要求不加解释", "without additional explanation" in msgs[0]["content"])

check("英文目标", "English" in wk.build_messages("x", "en")[0]["content"])
check("未知语言直接用代码", "xx" in wk.build_messages("x", "xx")[0]["content"])

check("去外层双引号", wk.clean_output('"你好"') == "你好")
check("去外层中文引号", wk.clean_output("“你好”") == "你好")
check("去 Translation 前缀", wk.clean_output("Translation: 你好") == "你好")
check("去 译文 前缀", wk.clean_output("译文：你好") == "你好")
check("去首尾空白", wk.clean_output("  你好  ") == "你好")
check("空串仍是空串", wk.clean_output("") == "")
check("中间引号保留", wk.clean_output('他说"你好"') == '他说"你好"')
check("单个引号不动", wk.clean_output('"') == '"')


# --------------------------------------------------------------------------- #
print("\n2. 模型文件缺失时明确报错")
# --------------------------------------------------------------------------- #

engine = lm.LocalMT(os.path.join(HERE, "no_such_model_xyz.gguf"), idle_timeout=5)
try:
    engine.translate("hello")
    check("缺文件应抛错", False, "没抛异常")
except lm.LocalMTError as e:
    check("缺文件抛出 LocalMTError", True)
    check("错误信息指明路径", "不存在" in str(e) and "no_such_model_xyz" in str(e), str(e))
except Exception as e:  # noqa: BLE001
    check("缺文件抛出 LocalMTError", False, f"抛了 {type(e).__name__}: {e}")

st = engine.status()
check("状态不触发加载", st["loaded"] is False)
check("状态报告文件不存在", st["model_exists"] is False)
check("未加载时无卸载倒计时", st["unload_in_seconds"] is None)


# --------------------------------------------------------------------------- #
print("\n3. 用假 worker 验证生命周期协议")
# --------------------------------------------------------------------------- #

# 一个替身 worker：说同样的协议，但不加载任何模型。
# 这样能测「管理器是否按协议正确收发」，而不必付 4.8GB 的代价。
FAKE = os.path.join(HERE, "_fake_worker_for_test.py")
with open(FAKE, "w", encoding="utf-8") as f:
    f.write('''import sys, json
def emit(o):
    sys.stdout.write(json.dumps(o) + "\\n"); sys.stdout.flush()
emit({"id": 0, "ok": True, "ready": True, "model": "fake"})
for line in sys.stdin:
    line = line.strip()
    if not line: continue
    req = json.loads(line)
    if req.get("op") == "exit":
        emit({"id": req.get("id"), "ok": True}); break
    text = req.get("text") or ""
    if text == "BOOM":
        emit({"id": req.get("id"), "ok": False, "error": "模拟失败"})
    else:
        emit({"id": req.get("id"), "ok": True, "translated": "ZH:" + text})
''')

try:
    orig = lm._worker_script
    lm._worker_script = lambda: FAKE
    # 假 worker 不占显存，预检必须让路
    orig_min = lm.MIN_FREE_VRAM_GB
    lm.MIN_FREE_VRAM_GB = 0

    eng = lm.LocalMT(os.path.join(HERE, "fake.gguf"), idle_timeout=60)
    # 假 worker 不校验模型文件是否存在；管理器会校验，所以造一个空文件
    with open(eng.model_path, "wb") as f:
        f.write(b"x")

    check("首次翻译返回结果", eng.translate("hello") == "ZH:hello")
    st = eng.status()
    check("加载后状态为已加载", st["loaded"] is True)
    check("有 pid", st["pid"] > 0)
    check("有卸载倒计时", st["unload_in_seconds"] is not None)

    check("复用进程再翻一句", eng.translate("world") == "ZH:world")
    check("pid 未变（复用了）", eng.status()["pid"] == st["pid"])

    try:
        eng.translate("BOOM")
        check("单句失败应抛错", False, "没抛异常")
    except lm.LocalMTError as e:
        check("单句失败抛 LocalMTError", "模拟失败" in str(e), str(e))
    check("失败后进程仍在", eng.status()["loaded"] is True)

    eng.unload()
    check("卸载后为未加载", eng.status()["loaded"] is False)

    # 崩溃自愈：杀进程后再翻译，应重建
    eng.translate("a")
    pid1 = eng.status()["pid"]
    eng._proc.kill()
    eng._proc.wait()
    import time
    time.sleep(0.2)
    check("崩溃后状态为未加载", eng.status()["loaded"] is False)
    check("崩溃后可重建并翻译", eng.translate("b") == "ZH:b")
    check("重建后是新进程", eng.status()["pid"] != pid1)

    eng.unload()
finally:
    lm._worker_script = orig
    lm.MIN_FREE_VRAM_GB = orig_min
    try:
        os.remove(FAKE)
    except OSError:
        pass
    for p in ("fake.gguf",):
        try:
            os.remove(os.path.join(HERE, p))
        except OSError:
            pass


# --------------------------------------------------------------------------- #
print("\n4. 两个引擎共用缓存（切引擎不重翻）")
# --------------------------------------------------------------------------- #

class _FakeEngine:
    """Stands in for LocalMT: records calls, returns a prefixed translation."""

    def __init__(self):
        self.calls = []

    def translate(self, text, to_lang="zh"):
        self.calls.append((text, to_lang))
        return "LOCAL:" + text


tmpdir = tempfile.mkdtemp()
cache_path = os.path.join(tmpdir, "cache.jsonl")
cache = tr.TranslationCache(cache_path)

# 先模拟「百度已经译过并写入缓存」
cache.put_source("She wears a black dress.", "en", "zh", "她穿着黑色连衣裙。")

fake = _FakeEngine()
res = asyncio.run(tr.translate_sentences_local(
    ["She wears a black dress."], fake, cache, from_lang="en", to_lang="zh"))
check("已缓存句子命中", res[0]["cached"] is True, str(res[0]))
check("命中时不调用引擎", fake.calls == [], str(fake.calls))
check("返回的是缓存译文", res[0]["translated"] == "她穿着黑色连衣裙。")

# 未缓存句子才调引擎
fake2 = _FakeEngine()
res = asyncio.run(tr.translate_sentences_local(
    ["A brand new sentence."], fake2, cache, from_lang="en", to_lang="zh"))
check("未缓存句子调引擎", fake2.calls == [("A brand new sentence.", "zh")], str(fake2.calls))
check("返回引擎译文", res[0]["translated"] == "LOCAL:A brand new sentence.")
check("标记为非缓存", res[0]["cached"] is False)

# 新译文写回缓存，百度路径也能命中
check("本地译文写回缓存", cache.get("A brand new sentence.", "en", "zh")
      == "LOCAL:A brand new sentence.")

# force 跳过缓存
fake3 = _FakeEngine()
res = asyncio.run(tr.translate_sentences_local(
    ["She wears a black dress."], fake3, cache, force=True))
check("force 跳过缓存", fake3.calls != [], str(fake3.calls))
check("force 返回新译文", res[0]["translated"].startswith("LOCAL:"))
check("force 写回覆盖", cache.get("She wears a black dress.", "en", "zh").startswith("LOCAL:"))

# 单句失败不中断整批
class _FlakyEngine:
    def translate(self, text, to_lang="zh"):
        if text == "bad":
            raise RuntimeError("引擎炸了")
        return "OK:" + text


res = asyncio.run(tr.translate_sentences_local(
    ["good1", "bad", "good2"], _FlakyEngine(), cache))
check("整批长度不变", len(res) == 3)
check("好句子正常", res[0]["translated"] == "OK:good1" and res[2]["translated"] == "OK:good2")
check("坏句子带错误", res[1]["error"] is not None and "引擎炸了" in res[1]["error"])
check("坏句子无译文", res[1]["translated"] == "")

# 空输入
check("空输入返回空列表", asyncio.run(tr.translate_sentences_local([], fake, cache)) == [])

import shutil
shutil.rmtree(tmpdir, ignore_errors=True)


# --------------------------------------------------------------------------- #
print("\n5. 引擎选择与配置回退")
# --------------------------------------------------------------------------- #

# 复刻 routes._translate_engine 的判定，确认非法值回退 baidu
def pick(cfg):
    eng = str(cfg.get("translate_engine") or "").strip().lower()
    return eng if eng in ("baidu", "local") else "baidu"


check("缺省回退 baidu", pick({}) == "baidu")
check("空串回退 baidu", pick({"translate_engine": ""}) == "baidu")
check("非法值回退 baidu", pick({"translate_engine": "google"}) == "baidu")
check("识别 local", pick({"translate_engine": "local"}) == "local")
check("识别 baidu", pick({"translate_engine": "baidu"}) == "baidu")
check("大小写不敏感", pick({"translate_engine": "LOCAL"}) == "local")
check("首尾空白被忽略", pick({"translate_engine": "  local  "}) == "local")


# --------------------------------------------------------------------------- #
print("\n6. 资源状态字段完整")
# --------------------------------------------------------------------------- #

st = lm.LocalMT(os.path.join(HERE, "nope.gguf")).status()
for key in ("loaded", "model", "model_exists", "pid", "ram_mb", "vram_mb",
            "vram_measurable", "vram_used_gb", "idle_seconds", "idle_timeout",
            "unload_in_seconds", "uptime_seconds", "last_error", "free_vram_gb"):
    check(f"状态含 {key}", key in st, str(sorted(st)))

check("默认空闲时长 120s", lm.DEFAULT_IDLE_TIMEOUT == 120.0)
check("默认空闲时长可覆盖",
      lm.LocalMT("x", idle_timeout=45).idle_timeout == 45.0)

# 环境检查的快照必须不等待推理锁，也不做任何显存探测。
import threading
import time

engine = lm.LocalMT(os.path.join(HERE, "nope.gguf"))
real_memory = lm._proc_memory_mb
real_free = lm.probe_free_vram_gb
real_used = lm.probe_used_vram_gb
probe_calls = []
lm._proc_memory_mb = lambda pid: probe_calls.append("process") or (1.0, None)
lm.probe_free_vram_gb = lambda: probe_calls.append("free") or 1.0
lm.probe_used_vram_gb = lambda: probe_calls.append("used") or 2.0
try:
    class FakeProc:
        pid = 123
        def poll(self): return None

    engine._proc = FakeProc()
    engine._last_used = time.time()
    light = engine.quick_status()
    check("已加载时 quick_status 也不探测显存", probe_calls == [], str(probe_calls))
    check("quick_status 报告已加载", light["loaded"] is True, str(light))
    check("quick_status 带卸载倒计时", light["unload_in_seconds"] is not None, str(light))

    default = engine.status()
    check("默认状态仍探测显存", probe_calls == ["process", "free", "used"],
          str(probe_calls))

    probe_calls.clear()
    acquired = threading.Event()
    release = threading.Event()
    def hold_lock():
        with engine._lock:
            acquired.set()
            release.wait(2)
    holder = threading.Thread(target=hold_lock)
    holder.start()
    acquired.wait(1)
    started = time.monotonic()
    busy = engine.quick_status()
    elapsed = time.monotonic() - started
    release.set()
    holder.join()
    check("锁忙时 quick_status 立即返回", busy.get("busy") is True, str(busy))
    check("锁忙时不伪造已加载", busy.get("loaded") is None, str(busy))
    check("锁忙等待小于 0.1 秒", elapsed < 0.1, f"{elapsed:.3f}s")
finally:
    engine._proc = None
    lm._proc_memory_mb = real_memory
    lm.probe_free_vram_gb = real_free
    lm.probe_used_vram_gb = real_used


print("\n" + "=" * 68)
if FAILED:
    print(f"失败 {len(FAILED)} 项：")
    for n in FAILED:
        print("  -", n)
    sys.exit(1)
print("全部通过")
