"""Caption store module: path guard, read/write, backup, history, envelope.

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_captionstore.py
"""

import importlib.util
import json
import os
import shutil
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))       # tests/
PKG = os.path.dirname(HERE)                              # 包根
sys.path.insert(0, PKG)

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        failures.append(name)


import types

pkg = types.ModuleType("cdpack")
pkg.__path__ = [PKG]
sys.modules["cdpack"] = pkg

for name in ("translate", "history", "captionstore"):
    spec = importlib.util.spec_from_file_location(f"cdpack.{name}",
                                                 os.path.join(PKG, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"cdpack.{name}"] = mod
    setattr(pkg, name, mod)
    spec.loader.exec_module(mod)

cs = sys.modules["cdpack.captionstore"]
hist = sys.modules["cdpack.history"]

tmp = tempfile.mkdtemp(prefix="cd_cs_", dir=HERE)
root = os.path.join(tmp, "dataset")
os.makedirs(root)

print("1. caption_path 越界防护")
inside = cs.caption_path(root, "001")
check("目录内路径放行", inside.startswith(os.path.abspath(root)) and inside.endswith("001.txt"), inside)
for bad in ("../outside", "..\\outside", "C:\\Windows\\win.ini"):
    try:
        cs.caption_path(root, bad)
        check(f"拒绝 {bad}", False, "没有抛异常")
    except cs.CaptionPathError:
        check(f"拒绝 {bad}", True)
    except Exception as e:  # noqa: BLE001
        check(f"拒绝 {bad}", False, type(e).__name__)

print("\n2. 读写与异常分类")
try:
    cs.read_caption(root, "missing")
    check("不存在的字幕抛 CaptionNotFound", False, "没有抛异常")
except cs.CaptionNotFound:
    check("不存在的字幕抛 CaptionNotFound", True)

cs.save_caption(root, "001", "First version.")
check("写入内容正确", cs.read_caption(root, "001").strip() == "First version.")
check("以换行结尾", cs.read_caption(root, "001").endswith("\n"))
check("首次保存不产生备份",
      not os.path.isfile(hist.bak_path(root, "001")))

cs.save_caption(root, "001", "Second version.")
bak = hist.bak_path(root, "001")
check("覆盖时生成首次备份", os.path.isfile(bak))
check("备份保存的是原文",
      open(bak, encoding="utf-8").read().strip() == "First version.")
cs.save_caption(root, "001", "Third version.")
check("后续保存不刷新备份",
      open(bak, encoding="utf-8").read().strip() == "First version.")
check("当前内容为最新", cs.read_caption(root, "001").strip() == "Third version.")

print("\n3. 历史记录")
rows = hist.load(root, "001")
texts = [r["text"] for r in rows]
check("历史按次记录", texts == ["First version.", "Second version.", "Third version."], str(texts))
cs.save_caption(root, "001", "Third version.")
check("同内容不重复记历史", len(hist.load(root, "001")) == 3,
      str(len(hist.load(root, "001"))))

print("\n4. 信封：切句 / 分隔符 / 译文")
class FakeCache:
    def __init__(self, mapping):
        self.mapping = mapping
    def get(self, s, from_lang, to_lang):
        return self.mapping.get(s)


para = "First. Second.\n\nThird."
env = cs.caption_envelope(para, FakeCache({"First.": "第一。"}))
check("切句数量", env["sentences"] == ["First.", "Second.", "Third."], str(env["sentences"]))
check("seps 与句子等长", len(env["seps"]) == len(env["sentences"]), str(env["seps"]))
check("空行记在第二句后", env["seps"][1] == "\n\n", repr(env["seps"][1]))
check("命中缓存返回译文", env["translations"][0] == {"text": "第一。"}, str(env["translations"]))
check("未命中为 None", env["translations"][1] is None, str(env["translations"]))
env_empty = cs.caption_envelope(para, FakeCache({}))
check("空缓存时译文全为 None",
      env_empty["translations"] == [None, None, None], str(env_empty["translations"]))

print("\n5. 写入失败抛 CaptionError")
real_replace = os.replace
def boom_replace(src, dst):
    raise OSError("disk full")
os.replace = boom_replace
try:
    try:
        cs.save_caption(root, "002", "x")
        check("写失败抛 CaptionError", False, "没有抛异常")
    except cs.CaptionError as e:
        check("写失败抛 CaptionError", "写入失败" in str(e), str(e))
finally:
    os.replace = real_replace

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项：")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("全部通过")
shutil.rmtree(tmp, ignore_errors=True)
