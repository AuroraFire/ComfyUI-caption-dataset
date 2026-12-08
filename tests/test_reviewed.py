"""Verify reviewed.py: the manual review-mark store.

读取失败一律降级为空（辅助文件坏了不能让编辑器用不了），写入失败必须抛
（界面显示已审、磁盘没有 = 静默失败）。

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_reviewed.py
"""

import importlib.util
import json
import os
import shutil
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))       # tests/
PKG = os.path.dirname(HERE)                              # 包根，源码所在
sys.path.insert(0, PKG)

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        failures.append(name)


spec = importlib.util.spec_from_file_location("reviewed", os.path.join(PKG, "reviewed.py"))
rv = importlib.util.module_from_spec(spec)
sys.modules["reviewed"] = rv
spec.loader.exec_module(rv)

tmp = tempfile.mkdtemp(prefix="cd_rv_", dir=HERE)
import atexit
atexit.register(lambda: shutil.rmtree(tmp, ignore_errors=True))


def new_root(name):
    d = os.path.join(tmp, name)
    os.makedirs(d, exist_ok=True)
    return d


print("=" * 68)
print("1. 空与损坏都降级为空")

root = new_root("empty")
check("无文件返回空", rv.load(root) == {})

# 损坏 JSON
with open(rv.path(root), "w", encoding="utf-8") as f:
    f.write("{ this is not json")
check("损坏 JSON 返回空且不抛", rv.load(root) == {})

# 合法 JSON 但不是对象
with open(rv.path(root), "w", encoding="utf-8") as f:
    json.dump([1, 2, 3], f)
check("非对象返回空", rv.load(root) == {})

# 值坏了但键是好的：保留键，时间归 0
with open(rv.path(root), "w", encoding="utf-8") as f:
    json.dump({"a": "not-a-number", "b": 123}, f)
got = rv.load(root)
check("坏值保留键、时间归 0", got.get("a") == 0, str(got))
check("好值原样读出", got.get("b") == 123, str(got))

print("=" * 68)
print("2. 标记 / 取消往返")

root = new_root("roundtrip")
state = rv.set_marked(root, "001", True)
check("标记后返回含该键", "001" in state, str(state))
check("落盘可读回", "001" in rv.load(root))
check("时间戳是正整数", isinstance(rv.load(root)["001"], int) and rv.load(root)["001"] > 0)

rv.set_marked(root, "002", True)
check("累加第二个", len(rv.load(root)) == 2, str(rv.load(root)))

state = rv.set_marked(root, "001", False)
check("取消后键消失（不是写 false）", "001" not in state, str(state))
check("取消后磁盘上也消失", "001" not in rv.load(root))
check("其它条目不受影响", "002" in rv.load(root))

check("取消不存在的键不报错", rv.set_marked(root, "ghost", False) is not None)

print("=" * 68)
print("2.1 批量清除审阅键 remove_many")

root = new_root("remove_many")
for stem in ("a", "b", "c"):
    rv.set_marked(root, stem, True)

saves = []
real_save = rv.save


def counting_save(r, state):
    saves.append(dict(state))
    real_save(r, state)


rv.save = counting_save
try:
    state = rv.remove_many(root, ["a", "b", "ghost", "a"])
finally:
    rv.save = real_save

check("一次写入清除多个键", len(saves) == 1, str(len(saves)))
check("要清的键都没了", "a" not in state and "b" not in state, str(state))
check("没点名的键保留", "c" in state, str(state))
check("磁盘同步", "a" not in rv.load(root) and "c" in rv.load(root))

# 幂等：没有可删的键时不再触碰文件
rv.save = counting_save
try:
    rv.remove_many(root, ["a", "b"])
finally:
    rv.save = real_save
check("幂等：无键可删时不再写入", len(saves) == 1, str(len(saves)))

root = new_root("remove_many_empty")
rv.remove_many(root, ["x"])
check("无键可删时不创建文件", not os.path.exists(rv.path(root)), rv.path(root))
check("目录里无临时文件残留",
      [n for n in os.listdir(root) if "reviewed-tmp" in n] == [],
      str(os.listdir(root)))

print("=" * 68)
print("3. stem 消毒")

root = new_root("sanitize")
rv.set_marked(root, "../../evil", True)
keys = list(rv.load(root))
check("路径成分被剥掉", all("/" not in k and "\\" not in k for k in keys), str(keys))
check("没写到数据集外",
      not os.path.exists(os.path.join(tmp, "evil")), str(keys))

try:
    rv.set_marked(root, "", True)
    check("空 stem 被拒", False, "没抛")
except ValueError:
    check("空 stem 被拒", True)

print("=" * 68)
print("4. 原子写与文件形态")

root = new_root("atomic")
rv.set_marked(root, "a", True)
p = rv.path(root)
check("文件名点开头", os.path.basename(p).startswith("."), p)
check("不是 .txt/.png（训练脚本扫不到）",
      not p.endswith(".txt") and not p.endswith(".png"), p)

with open(p, encoding="utf-8") as f:
    raw = f.read()
check("内容是合法 JSON", json.loads(raw) == {"a": rv.load(root)["a"]}, raw[:60])

# 目录里不该留临时文件
leftovers = [n for n in os.listdir(root) if "reviewed-tmp" in n]
check("无临时文件残留", leftovers == [], str(leftovers))

print("=" * 68)
print("5. 写失败抛出")

root = new_root("readonly")
# 用「root 不存在」制造写失败：mkstemp 会抛
try:
    rv.save(os.path.join(tmp, "no-such-dir"), {"a": 1})
    check("写失败时抛 OSError", False, "没抛")
except OSError:
    check("写失败时抛 OSError", True)

print("=" * 68)
if failures:
    print(f"FAILED {len(failures)} 项:")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("all passed")
