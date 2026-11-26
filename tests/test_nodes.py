"""Direct unit test of SaveCaptionText / CaptionDatasetLoader logic.

Runs under the ComfyUI venv (needs torch + PIL only). Builds its own throwaway images,
so it never reads from a real dataset folder and runs anywhere.
"""

import importlib.util
import os
import shutil
import sys
import tempfile

# Git Bash 的控制台是 GBK，stdout 里出现 ✓ 之类的符号会直接抛 UnicodeEncodeError，
# 把测试结果吞掉。统一改 UTF-8 并让不可编码字符降级。
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))       # tests/
PKG = os.path.dirname(HERE)                              # 包根
MODULE = os.path.join(PKG, "nodes.py")

spec = importlib.util.spec_from_file_location("cdn", MODULE)
cdn = importlib.util.module_from_spec(spec)
sys.modules["cdn"] = cdn
spec.loader.exec_module(cdn)

sandbox = tempfile.mkdtemp(prefix="caption_test_")
images = os.path.join(sandbox, "images")
caps = os.path.join(sandbox, "caps")
os.makedirs(images)
os.makedirs(caps)

# 自己造 5 张小图。原版从某个固定的本机目录拷真图，别人 clone 下来跑不了；
# 节点逻辑只关心"有几个 .png 文件"，图片内容无关。
from PIL import Image

for i in range(1, 6):
    Image.new("RGB", (8, 8), (i * 10, 20, 30)).save(
        os.path.join(images, f"{i:03d}.png"))

loader = cdn.CaptionDatasetLoader()
saver = cdn.SaveCaptionText()

print("=" * 70)
print("测试 1：首次运行取前 2 张")
r = loader.load_batch(images, 2, "txt", True, caps, 512)
print("  进度:", r[3])
print("  剩余:", r[4])
assert r[4] == 3, r[4]
assert [i.shape for i in r[0]][0][0] == 1
first_names = list(r[1])
print("  文件名:", first_names)

print("\n测试 2：保存第 1 批（整体覆写，不追加）")
status, count = saver.save("caption A", first_names[0], caps, "txt", "utf-8")
status2, count2 = saver.save("caption B", first_names[1], caps, "txt", "utf-8")
print("  ", status, "/", status2)
for n in first_names:
    p = os.path.join(caps, n + ".txt")
    print(f"  {n}.txt = {open(p, encoding='utf-8').read()!r}")

print("\n测试 3：同一文件再存一次（模拟重标）—— 必须是覆盖，不是追加")
saver.save("REWRITTEN", first_names[0], caps, "txt", "utf-8")
p = os.path.join(caps, first_names[0] + ".txt")
body = open(p, encoding="utf-8").read()
print(f"  {first_names[0]}.txt = {body!r}")
assert body.strip() == "REWRITTEN", f"追加了！内容 = {body!r}"
assert "caption A" not in body

print("\n测试 4：第二次运行 —— 跳过已标注，接着取下一批")
r2 = loader.load_batch(images, 5, "txt", True, caps, 512)
print("  进度:", r2[3])
print("  剩余:", r2[4])
print("  文件名:", list(r2[1]))
assert first_names[0] not in r2[1]
assert first_names[1] not in r2[1]
assert len(r2[1]) == 3

print("\n测试 5：批次列表是逐项执行（批量=5 时一次给 5 项）")
big = loader.load_batch(images, 5, "txt", False, caps, 512)
print("  全部重标模式取到:", len(big[0]), "张")
assert len(big[0]) == 5

print("\n测试 6：全部标注完成时的短路")
for f in os.listdir(images):
    if f.lower().endswith(".png"):
        stem = os.path.splitext(f)[0]
        with open(os.path.join(caps, stem + ".txt"), "w", encoding="utf-8") as fh:
            fh.write("done\n")
try:
    loader.load_batch(images, 5, "txt", True, caps, 512)
    print("  ✗ 没有报错")
except Exception as e:
    print("  ✓ 正确报错:", str(e)[:70], "...")

print("\n测试 7：字幕目录留空 = 与图片同目录")
r3 = loader.load_batch(images, 5, "txt", True, "", 512)
print("  解析出的字幕目录:", r3[2])
assert os.path.normpath(r3[2]) == os.path.normpath(images)

print("\n测试 8：图片与文件名数量一致性")
assert len(r3[0]) == len(r3[1])
print(f"  images={len(r3[0])} file_names={len(r3[1])} ✓")

shutil.rmtree(sandbox)
print("\n" + "=" * 70)
print("全部通过")
