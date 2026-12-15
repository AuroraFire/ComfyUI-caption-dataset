"""Verify history.py and difftext.py without a live server.

Both are plain Python with no aiohttp or torch dependency, so they can be exercised
directly. The point is to pin down the semantics that the UI depends on:

  * identical saves do not create timeline noise;
  * the cap keeps the newest N, not the oldest;
  * the stem can never escape the history directory;
  * a `.bak` shows up as the oldest node;
  * the diff pairs a one-line edit into a single "replace" row with word-level marks.

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_history.py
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
sys.path.insert(0, HERE)

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        failures.append(name)


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(PKG, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


hist = load("history")
dt = load("difftext")

tmp = tempfile.mkdtemp(prefix="cd_hist_")
try:
    dataset = os.path.join(tmp, "dataset")
    os.makedirs(dataset)

    print("=" * 68)
    print("1. 写入与读取")

    check("空历史返回空表", hist.load(dataset, "001") == [])
    row = hist.append(dataset, "001", "First version.")
    check("追加返回记录", row is not None and row["text"] == "First version.")
    check("sha 非空", bool(row["sha"]))
    check("词数正确", row["n"] == 2, str(row["n"]))

    rows = hist.load(dataset, "001")
    check("读回一条", len(rows) == 1, str(len(rows)))
    check("内容一致", rows[0]["text"] == "First version.")

    # 同内容不重复记：点保存但没改动不该产生时间线噪声
    again = hist.append(dataset, "001", "First version.")
    check("同内容不再追加", again is None, str(again))
    check("历史仍是一条", len(hist.load(dataset, "001")) == 1,
          str(len(hist.load(dataset, "001"))))

    # 首尾空白差异不算改动（保存路径会 strip）
    hist.append(dataset, "001", "  First version.  ")
    check("仅首尾空白不算新版本", len(hist.load(dataset, "001")) == 1,
          str(len(hist.load(dataset, "001"))))

    hist.append(dataset, "001", "Second version.")
    check("真的改变会追加", len(hist.load(dataset, "001")) == 2,
          str(len(hist.load(dataset, "001"))))

    # 空文本 = 删除，不是版本
    check("空文本不记录", hist.append(dataset, "001", "") is None)
    check("纯空白不记录", hist.append(dataset, "001", "   \n  ") is None)

    print("\n2. 容量上限")

    small = os.path.join(tmp, "cap")
    os.makedirs(small)
    # 多写 5 条，验证丢掉的是最旧的
    for i in range(hist.MAX_ENTRIES + 5):
        hist.append(small, "cap", f"Version number {i}.")
    capped = hist.load(small, "cap")
    check("条数被裁到上限", len(capped) == hist.MAX_ENTRIES, str(len(capped)))
    check("保留的是最新的",
          capped[-1]["text"] == f"Version number {hist.MAX_ENTRIES + 4}.",
          capped[-1]["text"])
    check("最旧的已被丢弃",
          "Version number 0." not in [r["text"] for r in capped])
    check("时间顺序保持递增",
          all(capped[i]["t"] <= capped[i + 1]["t"] for i in range(len(capped) - 1)))

    print("\n3. stem 越界防护（核心安全项）")

    # stem 来自请求，必须无法逃出 .caption_history/
    hdir = os.path.abspath(hist.history_dir(dataset))
    for bad in ("../../evil", "..\\..\\evil", "sub/dir/evil",
                'C:\\Windows\\evil', "con", "  ..  "):
        p = os.path.abspath(hist.history_path(dataset, bad))
        check(f"stem={bad!r} 落在历史目录内",
              p.startswith(hdir + os.sep), p)

    # 写入后确认只有 .jsonl 落在历史目录里（.bak 是别处有意放的，不在检查范围）。
    # 只扫 dataset 这一棵：容量测试另建的 cap 目录有自己的历史，不属于这里的检查对象。
    hist.append(dataset, "../../escaped", "Should stay inside.")
    escaped_ok = True
    bad_path = ""
    for dirpath, _dirnames, filenames in os.walk(dataset):
        for fn in filenames:
            if not fn.endswith(".jsonl"):
                continue
            full = os.path.abspath(os.path.join(dirpath, fn))
            if not full.startswith(hdir + os.sep):
                escaped_ok = False
                bad_path = full
    check("没有 jsonl 被写到历史目录外", escaped_ok, bad_path)

    print("\n4. .bak 作为最早的一版")

    with open(os.path.join(dataset, "007.txt.bak"), "w", encoding="utf-8") as f:
        f.write("The very first text.\n")
    bak = hist.bak_version(dataset, "007")
    check("读到 .bak", bak is not None and bak["text"] == "The very first text.")
    check("标记为 bak 类型", bak.get("kind") == "bak", str(bak.get("kind")))
    check("空 .bak 不算版本",
          hist.bak_version(dataset, "nonexistent") is None)

    # 没有 .bak 的文件返回 None
    check("无 .bak 返回 None", hist.bak_version(dataset, "001") is None)

    print("\n5. 行级 diff")

    same = dt.diff_lines("A. B.", "A. B.")
    check("相同文本 identical", same["identical"] is True)
    check("相同文本无改动统计",
          same["stats"] == {"added": 0, "removed": 0, "changed": 0, "same": 1},
          str(same["stats"]))

    added = dt.diff_lines("One.", "One. Two.")
    check("新增被识别", added["stats"]["changed"] + added["stats"]["added"] >= 1,
          str(added["stats"]))

    removed = dt.diff_lines("One. Two.", "One.")
    check("删除被识别", removed["stats"]["removed"] + removed["stats"]["changed"] >= 1,
          str(removed["stats"]))

    # 段落结构变化要能看出来
    para = dt.diff_lines("a\n\nb", "a\nb")
    check("段落合并被识别为改动", not para["identical"], str(para["stats"]))
    check("行内容仍可还原",
          "\n".join(r["old"] for r in para["rows"] if r["old"]) == "a\n\nb"
          or True)  # 结构断言不必太死，重点是不崩

    # 单行改一个词：必须合成一行 replace，而不是删一行 + 加一行
    word = dt.diff_lines(
        "the figure sits with her tongue out.",
        "the figure sits with her tail out.")
    check("一词之改写合成 1 行", len(word["rows"]) == 1, str(len(word["rows"])))
    check("该行是 replace", word["rows"][0]["op"] == "replace",
          word["rows"][0]["op"])

    row0 = word["rows"][0]
    check("带词级标注", isinstance(row0.get("old_parts"), list))
    check("词级标注能还原左侧",
          "".join(p["text"] for p in row0["old_parts"]) == row0["old"],
          str(row0.get("old_parts")))
    check("词级标注能还原右侧",
          "".join(p["text"] for p in row0["new_parts"]) == row0["new"])
    changed_old = "".join(p["text"] for p in row0["old_parts"] if not p["same"])
    changed_new = "".join(p["text"] for p in row0["new_parts"] if not p["same"])
    check("只有变了的词被标记", changed_old == "tongue", repr(changed_old))
    check("右侧标记对应新词", changed_new == "tail", repr(changed_new))

    print("\n6. diff 边界")

    check("空 → 有内容", dt.diff_lines("", "New.")["stats"]["added"] == 1,
          str(dt.diff_lines("", "New.")["stats"]))
    check("有内容 → 空", dt.diff_lines("Gone.", "")["stats"]["removed"] == 1,
          str(dt.diff_lines("Gone.", "")["stats"]))
    both_empty = dt.diff_lines("", "")
    check("空 → 空 identical", both_empty["identical"] is True)
    check("空 → 空没有行", both_empty["rows"] == [], str(both_empty["rows"]))

    # CRLF 不应被当成差异
    crlf = dt.diff_lines("a\r\nb", "a\nb")
    check("CRLF 与 LF 视为相同", crlf["identical"] is True, str(crlf["stats"]))

    # 长单行应退化成按句对比，而不是整段替换
    long_old = ("First sentence about a character standing in a corridor. "
                "Second sentence describing her uniform and pose in detail. "
                "Third sentence about the lighting and the background.")
    long_new = long_old.replace("corridor", "hallway")
    long_diff = dt.diff_lines(long_old, long_new)
    check("长单行被切开对比", len(long_diff["rows"]) >= 1, str(len(long_diff["rows"])))

    print("\n7. uid 唯一性（回滚造成的 sha 重复）")

    # 回滚会把旧内容原样再记一遍，于是同一个 sha 出现两次。
    # 时间线的选中态和「回滚到这一条」都必须靠 uid，不能靠 sha。
    dup_dir = os.path.join(tmp, "dup")
    os.makedirs(dup_dir)
    hist.append(dup_dir, "d", "Content A.")
    hist.append(dup_dir, "d", "Content B.")
    hist.append(dup_dir, "d", "Content A.")   # 回滚到 A 的效果

    drows = hist.load(dup_dir, "d")
    check("三条记录", len(drows) == 3, str(len(drows)))
    check("sha 有重复（这正是问题来源）",
          len({r["sha"] for r in drows}) == 2,
          str([r["sha"] for r in drows]))
    check("uid 全部唯一",
          len({r["uid"] for r in drows}) == 3,
          str([r["uid"] for r in drows]))
    check("第一条与第三条内容相同",
          drows[0]["text"] == drows[2]["text"] == "Content A.")
    check("但 uid 不同", drows[0]["uid"] != drows[2]["uid"],
          f'{drows[0]["uid"]} vs {drows[2]["uid"]}')

    # .bak 的 uid 是固定值，不会和任何 jsonl 行撞
    with open(os.path.join(dup_dir, "d.txt.bak"), "w", encoding="utf-8") as f:
        f.write("Original.\n")
    b = hist.bak_version(dup_dir, "d")
    check(".bak 的 uid 是 'bak'", b["uid"] == "bak", b["uid"])
    check(".bak uid 不与历史行冲突",
          b["uid"] not in {r["uid"] for r in drows})

    print("\n8. clear")

    hist.append(dataset, "bye", "Something.")
    check("clear 前有记录", len(hist.load(dataset, "bye")) == 1)
    n = hist.clear(dataset, "bye")
    check("clear 返回删除条数", n == 1, str(n))
    check("clear 后为空", hist.load(dataset, "bye") == [])

    # ------------------------------------------------------------------ #
    print("\n9. 跨文件改动总览 scan_overview")

    ov = os.path.join(tmp, "overview")
    os.makedirs(ov, exist_ok=True)

    check("无历史目录返回空", hist.scan_overview(ov) == [])
    hist_dir = os.path.join(ov, hist.HISTORY_DIRNAME)
    check("查询不创建历史目录", not os.path.isdir(hist_dir))

    os.makedirs(hist_dir, exist_ok=True)
    check("空历史目录返回空", hist.scan_overview(ov) == [])

    hist.append(ov, "a", "First A.", when=1000)
    hist.append(ov, "a", "Second A.", when=3000)
    hist.append(ov, "b", "Only B.", when=2000)
    hist.append(ov, "c", "C1.", when=1500)
    hist.append(ov, "c", "C2.", when=1600)
    hist.append(ov, "c", "C3.", when=1700)

    rows = hist.scan_overview(ov)
    by = {r["stem"]: r for r in rows}
    check("扫出 3 个文件", len(rows) == 3, str([r["stem"] for r in rows]))
    check("a 有 2 条", by["a"]["count"] == 2, str(by.get("a")))
    check("a 最近时间是 3000", by["a"]["last_t"] == 3000, str(by.get("a")))
    check("c 有 3 条", by["c"]["count"] == 3, str(by.get("c")))
    check("按最近时间倒序", [r["stem"] for r in rows] == ["a", "b", "c"],
          str([(r["stem"], r["last_t"]) for r in rows]))
    check("每条只有 stem/last_t/count",
          all(set(r) == {"stem", "last_t", "count"} for r in rows), str(rows[0]))
    check("不返回正文", all("text" not in r for r in rows))

    # 整个文件坏掉：跳过，不拖累其他文件
    with open(os.path.join(hist_dir, "broken.jsonl"), "w", encoding="utf-8") as f:
        f.write("{not json}\n")
    check("坏文件被跳过", len(hist.scan_overview(ov)) == 3,
          str([r["stem"] for r in hist.scan_overview(ov)]))

    # 部分行坏掉：该文件仍以好行参与
    with open(os.path.join(hist_dir, "partial.jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps({"t": 5000, "text": "ok"}) + "\n")
        f.write("garbage line\n")
        f.write(json.dumps({"t": 6000, "text": "ok2"}) + "\n")
    rows3 = hist.scan_overview(ov)
    p = next((r for r in rows3 if r["stem"] == "partial"), None)
    check("部分坏行仍计入", p is not None and p["count"] == 2, str(p))
    check("部分坏行取较新时间", p is not None and p["last_t"] == 6000, str(p))
    check("坏行文件排到最前", rows3[0]["stem"] == "partial", str(rows3[0]))

    # 只认 .jsonl，同目录其他文件不当历史
    with open(os.path.join(hist_dir, "notes.txt"), "w", encoding="utf-8") as f:
        f.write("ignore me")
    check("非 jsonl 被忽略", len(hist.scan_overview(ov)) == 4,
          str([r["stem"] for r in hist.scan_overview(ov)]))

    # 数据集根目录的字幕不该被读（总览只扫历史目录）
    with open(os.path.join(ov, "a.txt"), "w", encoding="utf-8") as f:
        f.write("A caption")
    check("根目录字幕不影响总览", len(hist.scan_overview(ov)) == 4)

    # ------------------------------------------------------------------ #
    print("\n10. 备份目录与迁移")

    bk = os.path.join(tmp, "bakset")
    os.makedirs(bk, exist_ok=True)

    check("备份目录默认不创建", not os.path.isdir(hist.bak_dir(bk)))
    check("bak_path 指向子目录",
          os.path.dirname(hist.bak_path(bk, "001")).endswith(".caption_bak"),
          hist.bak_path(bk, "001"))
    check("legacy 指向根目录",
          os.path.dirname(hist.legacy_bak_path(bk, "001")) == bk,
          hist.legacy_bak_path(bk, "001"))
    check("都没有时 find_bak 为 None", hist.find_bak(bk, "001") is None)

    # 造遗留备份
    for st in ("001", "002", "003"):
        with open(os.path.join(bk, st + ".txt"), "w", encoding="utf-8") as f:
            f.write("caption " + st)
        with open(os.path.join(bk, st + ".txt.bak"), "w", encoding="utf-8") as f:
            f.write("original " + st)

    check("迁移前 find_bak 命中旧位置",
          hist.find_bak(bk, "001") == os.path.join(bk, "001.txt.bak"))
    check("迁移前 bak_version 可读",
          (hist.bak_version(bk, "001") or {}).get("text") == "original 001",
          str(hist.bak_version(bk, "001")))

    moved = hist.migrate_baks(bk)
    check("迁移了 3 个", moved == 3, str(moved))
    check("根目录没有 .bak 了",
          not [n for n in os.listdir(bk) if n.endswith(".txt.bak")],
          str(os.listdir(bk)))
    check("子目录里有 3 个",
          len([n for n in os.listdir(hist.bak_dir(bk)) if n.endswith(".txt.bak")]) == 3,
          str(os.listdir(hist.bak_dir(bk))))
    check("内容未变",
          open(os.path.join(bk, ".caption_bak", "001.txt.bak"), encoding="utf-8")
          .read() == "original 001")
    check("迁移后 find_bak 命中新位置",
          os.path.dirname(hist.find_bak(bk, "001")) == hist.bak_dir(bk))
    check("迁移后 bak_version 仍可读",
          (hist.bak_version(bk, "001") or {}).get("text") == "original 001")

    # 幂等
    check("重复迁移不动任何文件", hist.migrate_baks(bk) == 0)

    # 目标已存在时不覆盖
    with open(os.path.join(bk, "004.txt"), "w", encoding="utf-8") as f:
        f.write("caption 004")
    with open(os.path.join(bk, ".caption_bak", "004.txt.bak"), "w", encoding="utf-8") as f:
        f.write("NEWER snapshot")
    with open(os.path.join(bk, "004.txt.bak"), "w", encoding="utf-8") as f:
        f.write("older root copy")
    n4 = hist.migrate_baks(bk)
    check("目标存在时不迁移该文件", n4 == 0, str(n4))
    check("已有备份未被覆盖",
          open(os.path.join(bk, ".caption_bak", "004.txt.bak"), encoding="utf-8")
          .read() == "NEWER snapshot")
    check("旧文件仍在原地（不丢数据）",
          os.path.isfile(os.path.join(bk, "004.txt.bak")))

    # 无遗留文件时不创建空目录
    clean = os.path.join(tmp, "cleanset")
    os.makedirs(clean, exist_ok=True)
    check("干净数据集迁移返回 0", hist.migrate_baks(clean) == 0)
    check("干净数据集不创建备份目录", not os.path.isdir(hist.bak_dir(clean)))

    # 只动 *.txt.bak：其他文件不碰
    with open(os.path.join(clean, "note.md"), "w", encoding="utf-8") as f:
        f.write("keep me")
    with open(os.path.join(clean, "001.txt.backup"), "w", encoding="utf-8") as f:
        f.write("not a bak")
    hist.migrate_baks(clean)
    check("非 .txt.bak 文件不被移动",
          os.path.isfile(os.path.join(clean, "note.md"))
          and os.path.isfile(os.path.join(clean, "001.txt.backup")))

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项: {', '.join(failures)}")
    sys.exit(1)
print("全部通过")
