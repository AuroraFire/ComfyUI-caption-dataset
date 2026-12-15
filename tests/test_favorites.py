"""Verify the global favorites store without a live ComfyUI server.

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_favorites.py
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
failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        failures.append(name)


spec = importlib.util.spec_from_file_location("favorites_under_test",
                                             os.path.join(PKG, "favorites.py"))
fav = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fav)

tmp = tempfile.mkdtemp(prefix="cd_favorites_")
path = os.path.join(tmp, "favorites.json")

try:
    print("1. 比较键")
    check("大小写与连续空格归一", fav.key("  Long   Hair  ") == "long hair",
          fav.key("  Long   Hair  "))
    check("中间标点保留", fav.key("long hair, blue eyes") == "long hair, blue eyes",
          fav.key("long hair, blue eyes"))
    check("空文本没有键", fav.key("   ") == "")

    print("\n2. 新增与去重")
    first, created = fav.add(path, "  Long   Hair  ", when=100)
    check("首次新增", created is True, str(created))
    check("只去首尾空白", first["text"] == "Long   Hair", repr(first["text"]))
    check("返回比较键", first["key"] == "long hair", str(first["key"]))
    check("初始使用次数为 0", first["uses"] == 0, str(first["uses"]))

    again, created = fav.add(path, "long hair", when=200)
    check("重复不新增", created is False, str(created))
    check("保留第一次的展示文本", again["text"] == "Long   Hair",
          repr(again["text"]))
    check("文件只有一条", len(fav.list_items(path)) == 1,
          str(fav.list_items(path)))

    check("标点不同不算重复", fav.add(path, "long hair, blue eyes", when=210)[1] is True)

    print("\n3. 使用次数与排序")
    used = fav.touch(path, "LONG   HAIR", when=300)
    check("touch 命中", used is not None)
    check("使用次数加一", used and used["uses"] == 1, str(used))
    check("最近使用排在最前", fav.list_items(path)[0]["text"] == "Long   Hair",
          str([x["text"] for x in fav.list_items(path)]))
    check("不存在的收藏返回 None", fav.touch(path, "no such favorite") is None)

    print("\n4. 删除与持久化")
    check("删除命中一条", fav.remove(path, " long   hair ") == 1)
    check("删除后只剩一条", len(fav.list_items(path)) == 1,
          str(fav.list_items(path)))
    check("删除不存在返回 0", fav.remove(path, "long hair") == 0)

    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    check("落盘是带版本的对象", raw.get("version") == 1, str(raw)[:80])
    check("落盘保留展示文本", raw["items"][0]["text"] == "long hair, blue eyes",
          str(raw["items"][0]))

    print("\n5. 边界")
    try:
        fav.add(path, "   ")
        check("空收藏被拒绝", False, "没有抛异常")
    except ValueError:
        check("空收藏被拒绝", True)

    try:
        fav.add(path, "x" * (fav.MAX_TEXT + 1))
        check("超长收藏被拒绝", False, "没有抛异常")
    except ValueError:
        check("超长收藏被拒绝", True)

    with open(path, "w", encoding="utf-8") as f:
        f.write("{not json")
    check("损坏文件按空收藏处理", fav.list_items(path) == [])

    print("\n6. 中文释义")
    os.remove(path) if os.path.isfile(path) else None

    item, created = fav.add(path, "long hair", zh="  长  头发 ", when=100)
    check("新增时保存中文", item["zh"] == "长 头发", repr(item["zh"]))
    check("中文算新增", created is True, str(created))

    again, created = fav.add(path, "LONG  HAIR", when=200)
    check("无中文的重复收藏不新增", created is False, str(created))
    check("重复时不丢原有中文", again["zh"] == "长 头发", repr(again["zh"]))

    # 老数据（没有 zh 字段）重复收藏时要把中文补上，展示文本仍不变
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "items": [
            {"text": "Womb", "created": 1, "last_used": 1, "uses": 0}]}, f)
    check("老收藏读出来是空中文", fav.list_items(path)[0]["zh"] == "",
          repr(fav.list_items(path)[0]["zh"]))
    filled, created = fav.add(path, "womb", zh="子宫", when=300)
    check("重复收藏补上老数据的中文", filled["zh"] == "子宫", repr(filled["zh"]))
    check("补中文不算新增", created is False, str(created))
    check("补中文不改展示文本", filled["text"] == "Womb", repr(filled["text"]))

    # fill_gloss 只补空缺，不覆盖已有释义
    check("已有中文不再覆盖",
          fav.fill_gloss(path, "womb", "别的意思") is None)
    check("已有中文保持不变", fav.list_items(path)[0]["zh"] == "子宫",
          repr(fav.list_items(path)[0]["zh"]))
    check("缺失条目返回 None", fav.fill_gloss(path, "nope", "找不到") is None)

    item, _ = fav.add(path, "tongue", when=400)
    check("新收藏没有中文时为空", item["zh"] == "", repr(item["zh"]))
    got = fav.fill_gloss(path, "TONGUE", "舌头")
    check("fill_gloss 补空缺", got and got["zh"] == "舌头", str(got))
    check("fill_gloss 不改展示文本", got and got["text"] == "tongue",
          str(got)[:60])

    # 中文要归一成单行，前端是把它塞进 chip 里的
    one, _ = fav.add(path, "ahoge", zh="呆\n毛  天线", when=500)
    check("中文压成单行", one["zh"] == "呆 毛 天线", repr(one["zh"]))
    long_zh, _ = fav.add(path, "very long", zh="字" * (fav.MAX_ZH + 50), when=600)
    check("中文超长被截断", len(long_zh["zh"]) == fav.MAX_ZH, str(len(long_zh["zh"])))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项: {', '.join(failures)}")
    sys.exit(1)
print("全部通过")
