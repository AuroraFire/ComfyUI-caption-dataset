"""Verify datasets.py: filename sanitising, auto numbering, rename plans, index sync,
and the add/delete/rename IO layer (send2trash stubbed — nothing is actually deleted).

datasets.py imports history.py and lazily reaches into nodes.py (IMAGE_EXTS), so the
module loader fakes the package like test_routes.py does. Temporary files live under
tests/ (HERE), never inside a real dataset.

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_datasets.py
"""

import asyncio
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types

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


# routes.py 的同款包伪装：datasets 相对导入 .history，IO 层惰性导入 .nodes
import types

pkg = types.ModuleType("cdpack")
pkg.__path__ = [PKG]
sys.modules["cdpack"] = pkg

for name in ("nodes", "history", "datasets"):
    spec = importlib.util.spec_from_file_location(f"cdpack.{name}",
                                                 os.path.join(PKG, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"cdpack.{name}"] = mod
    setattr(pkg, name, mod)
    spec.loader.exec_module(mod)

ds = sys.modules["cdpack.datasets"]
hist = sys.modules["cdpack.history"]

tmp = tempfile.mkdtemp(prefix="cd_ds_", dir=HERE)
# 崩溃/断言失败也要把临时目录带走——tests/ 里不堆一次性产物
import atexit
atexit.register(lambda: shutil.rmtree(tmp, ignore_errors=True))


def new_root(name: str) -> str:
    d = os.path.join(tmp, name)
    os.makedirs(d, exist_ok=True)
    return d


def put_image(root: str, stem: str, ext: str = ".png", body: bytes = b"IMG") -> None:
    with open(os.path.join(root, stem + ext), "wb") as f:
        f.write(body + stem.encode())


def put_txt(root: str, stem: str, text: str) -> None:
    with open(os.path.join(root, stem + ".txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def read_file(root: str, name: str) -> str:
    with open(os.path.join(root, name), encoding="utf-8") as f:
        return f.read()


def write_file(root: str, name: str, text: str) -> None:
    """按相对路径写文件，自动建父目录（快照清单里有 .caption_bak/ 这类子路径）。"""
    path = os.path.join(root, name.replace("/", os.sep))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def expect_error(fn, needle: str = ""):
    try:
        fn()
        return None
    except ds.DatasetError as e:
        if needle and needle not in str(e):
            return f"错误文案不含 {needle!r}: {e}"
        return None
    except Exception as e:  # noqa: BLE001
        return f"抛了 {type(e).__name__} 而不是 DatasetError: {e}"


print("=" * 68)
print("1. 文件名消毒")

cases = [
    ("cat_01", None),
    ("..", "不能为空"),
    ("", "不能为空"),
    (".hidden", "点开头"),
    ("a/b", "非法字符"),
    ("a\\b", "非法字符"),
    ("CON", "保留名"),
    ("com1", "保留名"),
]
for raw, err in cases:
    if err is None:
        check(f"正常名放行 {raw}", ds.sanitize_stem(raw) == raw)
    else:
        why = expect_error(lambda r=raw: ds.sanitize_stem(r), err)
        check(f"非法名拒绝 {raw!r}", why is None, why or "")

check("非法字符剥除后可用", ds.sanitize_stem("a<b>") == "ab")

# ComfyUI 的临时导出名以 COM 开头，但完全合法。曾经用 startswith("COM")
# 一律当保留名拒绝，整批上传全失败（用户实测报"文件名是系统保留名"）。
for name in ("ComfyUI_temp_agbyi_00005_", "ComfyUI_temp_x_00001_", "COMIC_01", "LPTrack"):
    why = expect_error(lambda n=name: ds.sanitize_stem(n), "")
    check(f"COM 开头非保留名放行 {name}", why is None, why or "")

# 真正的保留名仍要拒
for name in ("COM1", "COM9", "LPT1", "com1", "COM", "nul", "AUX"):
    why = expect_error(lambda n=name: ds.sanitize_stem(n), "保留名")
    check(f"真保留名仍拒绝 {name}", why is None, why or "")
check("COM0 不是保留名", ds.is_reserved_name("COM0") is False)
check("COM10 不是保留名", ds.is_reserved_name("COM10") is False)

# history 的消毒兜底也要认同一套判据（那边是改名而不是报错）
check("history 对 ComfyUI 临时名不兜底", hist._safe_stem("ComfyUI_temp_agbyi_00005_")
      == "ComfyUI_temp_agbyi_00005_")
check("history 对真保留名兜底", hist._safe_stem("COM1") == "caption")

print("=" * 68)
print("2. 自动命名")

check("最大编号+1", ds.next_auto_stem(["0001", "0003", "0008"], pad=4) == "0009")
check("空目录从 1", ds.next_auto_stem([], pad=4) == "0001")
check("无数字编号从 1", ds.next_auto_stem(["a", "b"], pad=4) == "0001")
check("撞名继续跳", ds.next_auto_stem(["0001", "0009"], pad=4) == "0010")
check("空洞不复用", ds.next_auto_stem(["0001", "0003"], pad=4) == "0004")
# 补零宽度跟数字后缀的字面宽度，不跟整个 stem（带前缀的数据集不出 000002）
check("前缀 stem 的宽度取后缀", ds._existing_pad(["dog_01"]) == 2)
check("裸数字宽度", ds._existing_pad(["0008"]) == 4)
check("混合取中位", ds._existing_pad(["0001", "dog_01"]) in (2, 4))  # 中位取法二选一，关键是不出 6 位

print("=" * 68)
print("3. 改名计划")

plan = ds.plan_prefix_renumber(["a", "b", "x"], prefix="cat_", start=1, pad=2)
check("前缀补齐", [p["new_stem"] for p in plan] == ["cat_01", "cat_02", "cat_03"])
plan = ds.plan_renumber(["009", "a", "010"], prefix="img_", start=5, pad=3)
check("顺序重编号", [p["new_stem"] for p in plan] == ["img_005", "img_006", "img_007"])

# 冲突：新名撞上不参与改名的现存文件
plan = ds.plan_prefix_renumber(["a", "b"], prefix="", start=1, pad=1)
# a→1, b→2；若现存还有 c（不参与），传进 existing 的只有参与者，所以另测
plan = ds.plan_prefix_renumber(["a", "b"], prefix="", start=1, pad=1)
ds._plan_conflicts(plan, ["a", "b", "1"])   # "1" 是不参与的现存文件
check("撞不参与文件被标记", plan[0]["conflict"] != "", plan[0]["conflict"])
check("无冲突的不标记", plan[1]["conflict"] == "")

# 计划内互撞：两条都改到同一个新名
plan = [{"old_stem": "p", "new_stem": "same", "conflict": ""},
        {"old_stem": "q", "new_stem": "same", "conflict": ""}]
ds._plan_conflicts(plan, ["p", "q"])
check("计划内撞名被标记", plan[1]["conflict"] != "", plan[1]["conflict"])

why = expect_error(lambda: ds.plan_renumber(["a"], prefix="", start=1, pad=4), "前缀")
check("重编号无前缀被拒", why is None, why or "")
why = expect_error(lambda: ds.plan_prefix_renumber(["a"], prefix="x", start=1, pad=99), "补零")
check("补零位数超界被拒", why is None, why or "")

# 交换型：两步序列先全部进临时名，再全部到新名
moves = ds.plan_two_phase([{"old_stem": "a", "new_stem": "b", "conflict": ""},
                           {"old_stem": "b", "new_stem": "a", "conflict": ""}])
tmps = [m[0] for m in moves if m[0].startswith(ds.RENAMING_PREFIX)]
check("两步法先全进临时名", len(tmps) == 2, str(moves))
check("第二步全部落到新名", all(m[1] in ("a", "b") for m in moves[2:]))

# --- 顺序重编号（拖拽落点）：只换顺序，不改命名风格 ---------------------
parts = ds.stem_number_parts(["0001", "0002", "0003"])
check("提取无前缀 4 位号", parts == {"prefix": "", "pad": 4, "numbers": [1, 2, 3]}, str(parts))
parts = ds.stem_number_parts(["cat_0001", "cat_0002"])
check("提取带前缀", parts == {"prefix": "cat_", "pad": 4, "numbers": [1, 2]}, str(parts))
check("无数字返回 None", ds.stem_number_parts(["a", "b"]) is None)
check("宽度取数字段而非整名", ds.stem_number_parts(["dog_01"])["pad"] == 2)

# 把 0003 拖到最前 → 0003 拿第一个号，其余顺延
plan = ds.plan_reorder(["0001", "0002", "0003"], ["0003", "0001", "0002"])
check("顺序重编号按期望顺序", [p["new_stem"] for p in plan] == ["0001", "0002", "0003"],
      str([(p["old_stem"], p["new_stem"]) for p in plan]))
check("顺序重编号首条是拖动项", plan[0]["old_stem"] == "0003")
check("顺序重编号无冲突", all(p["conflict"] == "" for p in plan), str(plan))

# 号段沿用现有集合，不从 1 重排：删掉 0002 后现存的号是 1、3
plan = ds.plan_reorder(["0001", "0003"], ["0003", "0001"])
nums = [p["new_stem"] for p in plan]
check("沿用既有号段不补空号", sorted(nums) == ["0001", "0003"], str(nums))

# 无编号条目保持原名
plan = ds.plan_reorder(["0001", "0002", "reference"], ["0001", "reference", "0002"])
by_old = {p["old_stem"]: p["new_stem"] for p in plan}
check("无编号条目保持原名", by_old["reference"] == "reference", str(by_old))

# 只传部分顺序：未提到的条目排在后面，相对顺序不变
plan = ds.plan_reorder(["0001", "0002", "0003"], ["0003"])
check("未提到的排在后面", [p["old_stem"] for p in plan] == ["0003", "0001", "0002"],
      str([p["old_stem"] for p in plan]))

# 全都没有数字：全部不变
plan = ds.plan_reorder(["a", "b"], ["b", "a"])
check("无数字时全部不变", all(p["old_stem"] == p["new_stem"] for p in plan), str(plan))

# order 里有不存在的 stem：不认识就忽略，不制造幽灵条目
plan = ds.plan_reorder(["0001", "0002"], ["ghost", "0002", "0001"])
check("未知 stem 被忽略", [p["old_stem"] for p in plan] == ["0002", "0001"],
      str([p["old_stem"] for p in plan]))

print("=" * 68)
print("4. index.tsv 解析")

raw = "# number\tpost_id\tmd5\text\tuploaded\n0001\t123\te2c9c5fac5c0eadfeaff3f3d5c4e854e\tjpg\t\n0002\t\t0badbad0bad0bad0bad0bad0bad0bad0\tjpg\t\n"
rows = ds.index_rows(raw)
check("表头保留", rows[0][0] == "# number")
check("非法 md5 行不参与关联", ds.index_diff(rows, {"e2c9c5fac5c0eadfeaff3f3d5c4e854e": "x"}) == [(1, "x")])
check("重写保行尾风格", ds.render_index(rows).endswith("\n"))
check("重写往返一致", ds.render_index(ds.index_rows(ds.render_index(rows))) == ds.render_index(rows))

print("=" * 68)
print("5. 添加图片")

root = new_root("add")
ds.add_image(root, "cat.png", b"IMGDATA")
check("保留原名写入", os.path.isfile(os.path.join(root, "cat.png")))
check("不自动建 txt", not os.path.isfile(os.path.join(root, "cat.txt")))

root = new_root("add_auto")
put_image(root, "0001")
put_image(root, "0008", ext=".jpg")
info = ds.add_image(root, "whatever.png", b"X", auto_name=True)
check("自动编号接最大值", info["stem"] == "0009", info["stem"])
check("保留上传扩展名", os.path.isfile(os.path.join(root, "0009.png")))

root = new_root("add_conflict")
put_image(root, "0003")
put_txt(root, "0003", "old caption")
why = expect_error(lambda: ds.add_image(root, "0003.png", b"Y"), "已存在")
check("同名冲突被拒", why is None, why or "")
check("拒绝后原文件未动", read_file(root, "0003.txt") == "old caption")

info = ds.add_image(root, "0003.png", b"NEWIMG", overwrite=True)
check("覆盖模式替换图片", read_file(root, "0003.txt") == "old caption"
      and os.path.isfile(os.path.join(root, "0003.png")))
check("覆盖保留字幕", info["caption_kept"] is True)

# 覆盖「只有字幕没有图」的同名条目也不该报冲突——写图片本身不冲突
root2 = new_root("add_txt_only")
put_txt(root2, "solo", "text only")
info2 = ds.add_image(root2, "solo.png", b"I", overwrite=False)
check("字幕存在但无图时不冲突", info2["stem"] == "solo", str(info2))

why = expect_error(lambda: ds.add_image(root, "evil.exe", b"Z"), "扩展名")
check("非法扩展名被拒", why is None, why or "")

print("=" * 68)
print("6. 删除（send2trash 打桩）")

root = new_root("del")
put_image(root, "0005")
put_txt(root, "0005", "cap")
# 备份 + 历史
hist.bak_dir(root, create=True)
with open(os.path.join(root, ".caption_bak", "0005.txt.bak"), "w", encoding="utf-8") as f:
    f.write("bak")
hist.append(root, "0005", "cap")

trashed = []


def fake_send2trash(path):
    trashed.append(os.path.normpath(path))
    os.remove(path)   # 模拟「移走」


sys.modules["send2trash"] = types.SimpleNamespace(send2trash=fake_send2trash)
result = ds.delete_stem(root, "0005")
for kind in ("image", "txt", "bak", "history"):
    check(f"{kind} 进回收站", result[kind]["state"] == "trashed", str(result.get(kind)))
check("目录内已无 0005 文件",
      not any(n.startswith("0005") for n in os.listdir(root)))
check("备份目录内已无 0005",
      not any(n.startswith("0005") for n in os.listdir(os.path.join(root, ".caption_bak"))))

# 缺关联文件不阻断
root = new_root("del_sparse")
put_image(root, "0006")
result = ds.delete_stem(root, "0006")
check("无备份/历史时删除成功",
      result["bak"]["state"] == "absent" and result["history"]["state"] == "absent")

# 缺 send2trash 硬失败
root = new_root("del_nolib")
put_image(root, "0007")
sys.modules["send2trash"] = None   # 让 import 失败
saved_import = __import__
sys.modules.pop("send2trash", None)
real_import = __builtins__.__import__ if hasattr(__builtins__, "__import__") else __import__


def no_send2trash(name, *a, **kw):
    if name == "send2trash":
        raise ImportError("stubbed out")
    return real_import(name, *a, **kw)


builtins_mod = __import__("builtins")
builtins_mod.__import__ = no_send2trash
try:
    why = expect_error(lambda: ds.delete_stem(root, "0007"), "send2trash")
    check("缺库时明确报错", why is None, why or "")
    check("缺库时磁盘未动", os.path.isfile(os.path.join(root, "0007.png")))
finally:
    builtins_mod.__import__ = real_import
    sys.modules["send2trash"] = types.SimpleNamespace(send2trash=fake_send2trash)

print("=" * 68)
print("7. 单张改名")

root = new_root("rename")
put_image(root, "0010")
put_txt(root, "0010", "caption text\n")
hist.bak_dir(root, create=True)
with open(os.path.join(root, ".caption_bak", "0010.txt.bak"), "w", encoding="utf-8") as f:
    f.write("orig")
hist.append(root, "0010", "caption text")

res = ds.rename_stem(root, "0010", "cat_01")
check("图片改名", os.path.isfile(os.path.join(root, "cat_01.png")))
check("字幕跟随且逐字节不变", read_file(root, "cat_01.txt") == "caption text\n")
check("备份跟随", os.path.isfile(os.path.join(root, ".caption_bak", "cat_01.txt.bak")))
check("历史跟随", os.path.isfile(os.path.join(root, ".caption_history", "cat_01.jsonl")))
check("旧名不再存在", not any(n.startswith("0010") for n in os.listdir(root)))

put_image(root, "0011")
why = expect_error(lambda: ds.rename_stem(root, "0010", "0011"), "占用")
check("新名冲突被拒", why is None, why or "")
why = expect_error(lambda: ds.rename_stem(root, "cat_01", "a/b"), "")
check("非法新名被拒", why is None, why or "")

print("=" * 68)
print("8. 批量执行")

root = new_root("batch")
put_image(root, "a")
put_image(root, "b")
put_txt(root, "a", "A")
put_txt(root, "b", "B")
plan = [{"old_stem": "a", "new_stem": "b", "conflict": ""},
        {"old_stem": "b", "new_stem": "a", "conflict": ""}]
result = ds.apply_rename_plan(root, plan)
check("交换型改名成功", len(result["ok"]) == 2, str(result))
check("内容互换无丢失",
      read_file(root, "a.txt") == "B" and read_file(root, "b.txt") == "A")

# 计划与磁盘不一致 → 跳过
plan = [{"old_stem": "a", "new_stem": "c", "conflict": ""},
        {"old_stem": "ghost", "new_stem": "d", "conflict": ""}]
result = ds.apply_rename_plan(root, plan)
check("图片不在的条目跳过", len(result["ok"]) == 1 and result["ok"][0]["new"] == "c",
      str(result))

print("=" * 68)
print("9. 索引同步")

root = new_root("index")
put_image(root, "0001", ext=".jpg", body=b"AAA")
put_image(root, "0002", ext=".jpg", body=b"BBB")
md5_1 = ds.image_md5(os.path.join(root, "0001.jpg"))
md5_2 = ds.image_md5(os.path.join(root, "0002.jpg"))
with open(os.path.join(root, "index.tsv"), "w", encoding="utf-8", newline="\n") as f:
    f.write(f"# number\tpost_id\tmd5\text\tuploaded\n"
            f"0001\t111\t{md5_1}\tjpg\t\n0002\t222\t{md5_2}\tjpg\t\n")

# 改名 → number 更新
res = ds.rename_stem(root, "0001", "cat_01")
idx = ds.sync_index(root, ["cat_01"])
check("改名同步索引", idx and idx.get("updated") == 1, str(idx))
check("number 已更新", read_file(root, "index.tsv").startswith(
    "# number\tpost_id\tmd5\text\tuploaded\ncat_01\t111\t"))

# 无索引不创建
root2 = new_root("noindex")
put_image(root2, "a")
res2 = ds.rename_stem(root2, "a", "b")
check("无索引返回 None", ds.sync_index(root2, ["b"]) is None)
check("无索引不创建文件", not os.path.isfile(os.path.join(root2, "index.tsv")))

# 删除 → 行移除
root3 = new_root("delindex")
put_image(root3, "0001", body=b"C")
md5_3 = ds.image_md5(os.path.join(root3, "0001.png"))
with open(os.path.join(root3, "index.tsv"), "w", encoding="utf-8", newline="\n") as f:
    f.write(f"# number\tpost_id\tmd5\text\tuploaded\n0001\t333\t{md5_3}\tpng\t\n")
sys.modules["send2trash"] = types.SimpleNamespace(
    send2trash=lambda p: os.remove(p))
ds.delete_stem(root3, "0001")
idx = ds.sync_index(root3, ["0001"])
check("删除移除对应行", read_file(root3, "index.tsv").count("\n") == 1, repr(read_file(root3, "index.tsv")))

# md5 对不上 → 不动行
root4 = new_root("md5mismatch")
put_image(root4, "0009", body=b"D")
with open(os.path.join(root4, "index.tsv"), "w", encoding="utf-8", newline="\n") as f:
    f.write("# number\tpost_id\tmd5\text\tuploaded\n0009\t999\t" + "0" * 32 + "\tpng\t\n")
ds.rename_stem(root4, "0009", "0010")
idx = ds.sync_index(root4, ["0010"])
check("md5 不匹配时不更新", idx and idx.get("updated") == 0, str(idx))
check("原行保留", "0009" in read_file(root4, "index.tsv"))

# 新增的图：md5 不在索引里 → 补一行
root5 = new_root("addindex")
put_image(root5, "old", body=b"E")
md5_e = ds.image_md5(os.path.join(root5, "old.png"))
with open(os.path.join(root5, "index.tsv"), "w", encoding="utf-8", newline="\n") as f:
    f.write("# number\tpost_id\tmd5\text\tuploaded\n"
            f"old\t555\t{md5_e}\tpng\t\n")
ds.add_image(root5, "new.png", b"F")
idx = ds.sync_index(root5, ["new"])
check("新增图补行", idx and idx.get("added") == 1, str(idx))
check("新行 number 正确", "new	" in read_file(root5, "index.tsv"))
check("新行 md5 正确", ds.image_md5(os.path.join(root5, "new.png")) in read_file(root5, "index.tsv"))

print("=" * 68)
print("10. 重建索引")

root = new_root("rebuild")
put_image(root, "0001", ext=".jpg", body=b"AAA")   # md5 与旧索引一致 → 元数据保留
put_image(root, "0002", body=b"NEW")                # 新文件 → 新行
put_image(root, "0003", ext=".jpg", body=b"AAA")    # md5 撞 0001（重复内容）
md5_a = ds.image_md5(os.path.join(root, "0001.jpg"))
with open(os.path.join(root, "index.tsv"), "w", encoding="utf-8", newline="\n") as f:
    f.write(f"# number\tpost_id\tmd5\text\tuploaded\n"
            f"oldname\t777\t{md5_a}\tjpg\t\n"
            f"ghost\t888\t{'f' * 32}\tjpg\t\n")
result = ds.rebuild_index(root)
check("保留 md5 匹配行的 post_id", "777" in read_file(root, "index.tsv"))
check("number 改为现名", read_file(root, "index.tsv").splitlines()[1].startswith("0001\t"))
check("孤儿行被移除", "ghost" not in read_file(root, "index.tsv"))
check("新文件补行", "0002" in read_file(root, "index.tsv"))
check("返回统计", result["kept_meta"] >= 1 and result["rows"] >= 3, str(result))

print("=" * 68)
print("11. 路由层：白名单与注册")

# 把 routes 模块载进来（aiohttp 必须可用 —— ComfyUI venv 里有）
for name in ("translate", "tagdict", "difftext", "favorites", "captionstore", "routes"):
    spec = importlib.util.spec_from_file_location(f"cdpack.{name}",
                                                 os.path.join(PKG, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"cdpack.{name}"] = mod
    setattr(pkg, name, mod)
    try:
        spec.loader.exec_module(mod)
    except Exception as e:  # noqa: BLE001
        # test 环境没有 server 模块不影响 handler 函数本身
        if "server" not in str(e):
            raise

routes = sys.modules["cdpack.routes"]
paths = {p for _, p, _ in routes.ROUTES}
for need in ("/caption-editor/api/images/add", "/caption-editor/api/image/delete",
             "/caption-editor/api/image/rename", "/caption-editor/api/images/rename-plan",
             "/caption-editor/api/images/rename-apply", "/caption-editor/api/index/rebuild"):
    check(f"接口 {need}", need in paths)

# _writable_root 三态：用临时目录 + 打桩 _load_config
cfg_dir = new_root("cfgroot")
other_dir = new_root("outside")
routes._load_config = lambda: {"root": cfg_dir, "recent_roots": [other_dir]}


class FakeRequest:
    def __init__(self, query):
        self.query = query
        self.match_info = {}


def expect_http(fn, status):
    """status=None 表示期待「不抛」。抛了则返回偏差描述。"""
    try:
        fn()
        return None if status is None else f"没抛（期待 {status}）"
    except Exception as e:  # noqa: BLE001
        got = getattr(e, "status", None)
        if status is None:
            return f"意外抛出 {type(e).__name__}: {e}"
        return None if got == status else f"status={got}"


why = expect_http(lambda: routes._writable_root(
    FakeRequest({"root": cfg_dir})), None)
check("白名单内放行", why is None, why or "")

# Windows 下大小写与斜杠方向差异不误判
cased = cfg_dir.upper().replace("\\", "/") if sys.platform == "win32" else cfg_dir
why = expect_http(lambda: routes._writable_root(
    FakeRequest({"root": cased})), None)
check("大小写斜杠归一化放行", why is None, why or "")

why = expect_http(lambda: routes._writable_root(
    FakeRequest({"root": new_root("unlisted")})), 403)
check("配置外目录被拒 403", why is None, why or "")

print("\n== 替换图片内容 replace_image ==")

R = new_root("replace")
put_image(R, "0003", ".jpg", b"OLD")
put_txt(R, "0003", "a caption")
old_md5_0003 = ds.image_md5(os.path.join(R, "0003.jpg"))
TAB = chr(9)
NL = chr(10)
index_before = ("# number" + TAB + "post_id" + TAB + "md5" + TAB + "ext" + TAB
                + "uploaded" + NL + "0003" + TAB + "999888" + TAB + old_md5_0003
                + TAB + "jpg" + TAB + NL + "0004" + TAB + "777666" + TAB
                + "a" * 32 + TAB + "jpg" + TAB + NL)
with open(os.path.join(R, "index.tsv"), "w", encoding="utf-8", newline="") as f:
    f.write(index_before)

PNG_MAGIC = bytes([137, 80, 78, 71, 13, 10, 26, 10])
NEW_PNG = PNG_MAGIC + b"new content here"
res = ds.replace_image(R, "0003", NEW_PNG)
check("返回旧 md5", res["old_md5"] == old_md5_0003, str(res)[:120])
check("扩展名按文件头判为 png", res["ext"] == "png", res["ext"])
check("根目录只剩一个该 stem 的图片",
      len([n for n in os.listdir(R) if n.startswith("0003.") and not n.endswith(".txt")]) == 1,
      str([n for n in os.listdir(R) if n.startswith("0003")]))
check("原图归档到 original/", os.path.isfile(os.path.join(R, "original", "0003.jpg")),
      str(os.listdir(os.path.join(R, "original")) if os.path.isdir(os.path.join(R, "original")) else "no dir"))
check("新内容已写入", open(os.path.join(R, "0003.png"), "rb").read() == NEW_PNG)
check("字幕未被改动", read_file(R, "0003.txt") == "a caption")
check("不留 .tmp", not [n for n in os.listdir(R) if n.endswith(".tmp")])

rows = ds.index_rows(read_file(R, "index.tsv"))
check("索引行数不变（不追加）", len(rows) == 3, f"{len(rows)} 行")
row3 = [r for r in rows if r and r[0] == "0003"]
check("0003 行仍只有一条", len(row3) == 1, str(row3))
if row3:
    check("md5 已更新", row3[0][2] == ds.image_md5(os.path.join(R, "0003.png")), row3[0][2])
    check("ext 已更新为 png", row3[0][3] == "png", row3[0][3])
    check("post_id 保持不变", row3[0][1] == "999888", row3[0][1])

R2 = new_root("replace_noidx")
put_image(R2, "0001", ".png", b"AAA")
ds.replace_image(R2, "0001", PNG_MAGIC + b"BBB")
check("无索引时不创建 index.tsv", not os.path.exists(os.path.join(R2, "index.tsv")))
check("无索引时替换仍成功", open(os.path.join(R2, "0001.png"), "rb").read().endswith(b"BBB"))

R3 = new_root("replace_mismatch")
put_image(R3, "0007", ".jpg", b"X")
with open(os.path.join(R3, "index.tsv"), "w", encoding="utf-8", newline="") as f:
    f.write("# number" + TAB + "post_id" + TAB + "md5" + TAB + "ext" + TAB + "uploaded"
            + NL + "0007" + TAB + "123" + TAB + "b" * 32 + TAB + "jpg" + TAB + NL)
r3 = ds.replace_image(R3, "0007", PNG_MAGIC + b"Y")
rows3 = ds.index_rows(read_file(R3, "index.tsv"))
check("md5 对不上时索引不追加", len(rows3) == 2, f"{len(rows3)} 行")
check("如实报告未更新", r3["index"] and r3["index"].get("updated") == 0, str(r3["index"]))

R4 = new_root("replace_archive")
put_image(R4, "0009", ".png", b"first")
os.makedirs(os.path.join(R4, "original"), exist_ok=True)
with open(os.path.join(R4, "original", "0009.png"), "wb") as f:
    f.write(b"earlier")
ds.replace_image(R4, "0009", PNG_MAGIC + b"second")
arch = sorted(os.listdir(os.path.join(R4, "original")))
check("已有归档不被覆盖", len(arch) == 2 and "0009.png" in arch, str(arch))

why = expect_error(lambda: ds.replace_image(R4, "nope", b"z"), "找不到")
check("找不到图片时报错", why is None, why or "")

why = expect_error(lambda: ds.replace_image(R4, "0009", b""), "为空")
check("空内容被拒", why is None, why or "")

R5 = new_root("replace_expected_md5")
put_image(R5, "0010", ".png", b"ORIGINAL")
put_txt(R5, "0010", "keep me")
wrong_md5 = "0" * 32
why = expect_error(
    lambda: ds.replace_image(R5, "0010", PNG_MAGIC + b"NEW",
                             expected_old_md5=wrong_md5),
    "预览后已变化")
check("替换前 md5 不一致被拒", why is None, why or "")
check("md5 不一致时原图保留",
      open(os.path.join(R5, "0010.png"), "rb").read() == b"ORIGINAL" + b"0010")
check("md5 不一致时不创建 original/",
      not os.path.exists(os.path.join(R5, "original")))

put_image(R5, "0011", ".jpg", b"OLD")
put_image(R5, "0011", ".png", PNG_MAGIC + b"EXISTING")
why = expect_error(
    lambda: ds.replace_image(R5, "0011", PNG_MAGIC + b"NEW"),
    "目标文件已存在")
check("跨扩展名撞上已有文件被拒", why is None, why or "")
check("撞名时旧图仍在",
      open(os.path.join(R5, "0011.jpg"), "rb").read().startswith(b"OLD"))
check("撞名时不归档", not os.path.exists(os.path.join(R5, "original")))

dup_paths = ds.image_paths_for_stem(R5, "0011")
check("image_paths_for_stem 找出同 stem 双图",
      sorted(os.path.basename(p) for p in dup_paths)
      == ["0011.jpg", "0011.png"], str(dup_paths))
check("单图 stem 只返回一个路径",
      len(ds.image_paths_for_stem(R5, "0010")) == 1,
      str(ds.image_paths_for_stem(R5, "0010")))

# ------------------------------------------------------------------ #
print("\n批量删除的可撤销快照")

RS = new_root("batch_snapshot")
put_image(RS, "0001", ".png", PNG_MAGIC + b"one")
put_image(RS, "0002", ".png", PNG_MAGIC + b"two")
for stem in ("0001", "0002"):
    write_file(RS, stem + ".txt", "cap " + stem)
os.makedirs(os.path.join(RS, ".caption_bak"), exist_ok=True)
write_file(RS, ".caption_bak/0001.txt.bak", "old")
os.makedirs(os.path.join(RS, ".caption_history"), exist_ok=True)
write_file(RS, ".caption_history/0001.jsonl", '{"t": 1}\n')
md5_1 = ds.image_md5(os.path.join(RS, "0001.png"))
write_file(RS, "index.tsv",
           "# number\tpost_id\tmd5\text\tuploaded\n"
           f"0001\t111\t{md5_1}\tpng\t\n")

manifest = ds.snapshot_batch(RS, ["0001", "0002"], "batchA")
check("清单包含两个条目", len(manifest["items"]) == 2, str(manifest))
check("快照复制了图片", os.path.isfile(
    os.path.join(RS, ".caption_trash", "batchA", "files", "0001.png")))
check("快照复制了备份",
      os.path.isfile(os.path.join(RS, ".caption_trash", "batchA", "files",
                                  ".caption_bak", "0001.txt.bak")))
check("清单记录了索引行", len(manifest["index_rows"]) == 1, str(manifest["index_rows"]))
check("非法批次号被拒",
      expect_error(lambda: ds.snapshot_batch(RS, ["0001"], "../x"), "批次号") is None)
check("重复批次号被拒",
      expect_error(lambda: ds.snapshot_batch(RS, ["0001"], "batchA"), "批次") is None)

# 模拟删除：把文件挪走并移除索引行，然后撤销。
for rel in ("0001.png", "0001.txt", "0002.png", "0002.txt",
            ".caption_bak/0001.txt.bak", ".caption_history/0001.jsonl"):
    os.remove(os.path.join(RS, rel))
write_file(RS, "index.tsv", "# number\tpost_id\tmd5\text\tuploaded\n")

restored = ds.restore_batch(RS, "batchA")
check("撤销恢复两个 stem", sorted(restored["restored"]) == ["0001", "0002"],
      str(restored))
check("图片与字幕回来了",
      os.path.isfile(os.path.join(RS, "0001.png"))
      and os.path.isfile(os.path.join(RS, "0001.txt")),
      str(os.listdir(RS)))
check("备份与历史回来了",
      os.path.isfile(os.path.join(RS, ".caption_bak", "0001.txt.bak"))
      and os.path.isfile(os.path.join(RS, ".caption_history", "0001.jsonl")))
check("索引行插回", "0001\t111" in read_file(RS, "index.tsv"),
      repr(read_file(RS, "index.tsv")))
check("无冲突时批次目录被清理",
      not os.path.isdir(os.path.join(RS, ".caption_trash", "batchA")))
check("不可重复撤销",
      expect_error(lambda: ds.restore_batch(RS, "batchA"), "找不到") is None)

# 冲突：删除后用户又放了同名图，撤销不得覆盖。
RC = new_root("batch_conflict")
put_image(RC, "0003", ".png", PNG_MAGIC + b"old")
write_file(RC, "0003.txt", "old cap")
ds.snapshot_batch(RC, ["0003"], "batchC")
os.remove(os.path.join(RC, "0003.png"))
os.remove(os.path.join(RC, "0003.txt"))
put_image(RC, "0003", ".png", PNG_MAGIC + b"new")
conf = ds.restore_batch(RC, "batchC")
check("同名冲突被报告",
      [c["path"] for c in conf["conflicts"]] == ["0003.png"], str(conf["conflicts"]))
check("冲突时不覆盖新图",
      b"new" in open(os.path.join(RC, "0003.png"), "rb").read())
check("冲突时保留快照",
      os.path.isdir(os.path.join(RC, ".caption_trash", "batchC")))

print("=" * 68)
if failures:
    print(f"FAILED {len(failures)} 项:")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("all passed")

# 清理临时目录
shutil.rmtree(tmp, ignore_errors=True)
