"""Danbooru 词库测试：加载、前缀搜索、中文搜索、别名解析。

词库是 data/ 下的真实 CSV，所以这个测试同时验证数据文件在位。
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))       # tests/
PKG = os.path.dirname(HERE)                              # 包根，源码所在
sys.path.insert(0, PKG)

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}" + (f" — {detail}" if detail else ""))
        failures.append(name)


# 直接用模块级的实现，但绕开包导入（避免拉进 nodes.py 的 torch 依赖）
import importlib.util

spec = importlib.util.spec_from_file_location("tagdict_standalone",
                                              os.path.join(PKG, "tagdict.py"))
tagdict = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tagdict)

D = tagdict.DICT

print("\n1. 词库加载")
D.ensure_loaded()
size = D.size
check("加载成功", size > 100000, f"只有 {size} 条")
check("数据文件在位", os.path.isfile(tagdict.DANBOORU_CSV))
check("中文文件在位", os.path.isfile(tagdict.ZH_CSV))

print("\n2. 英文前缀搜索")
r = D.search("breas", 10)
names = [x["name"] for x in r]
check("搜到结果", len(r) > 0, str(names))
check("breasts 排第一", names and names[0] == "breasts", str(names[:3]))
check("按热度降序", all(r[i]["count"] >= r[i + 1]["count"]
                        for i in range(len(r) - 1)), str([x["count"] for x in r]))

print("\n3. 中文搜索")
r = D.search_chinese("乳房", 5)
names = [x["name"] for x in r]
check("中文能搜到", len(r) > 0, str(names))
check("乳房 → breasts 在首位", names and names[0] == "breasts", str(names[:3]))

r = D.search_chinese("尾巴", 5)
check("尾巴 → tail 在首位", r and r[0]["name"] == "tail",
      str([x["name"] for x in r[:3]]))

print("\n4. 别名解析")
for alias, expect in [("boobs", "breasts"), ("tits", "breasts"), ("breast", "breasts")]:
    hit = D.get(alias)
    check(f"{alias} → {expect}", hit and hit["name"] == expect,
          str(hit["name"]) if hit else "None")

check("不存在的词返回 None", D.get("zzzznotatag9999") is None)
check("空字符串返回 None", D.get("") is None)

print("\n5. 中文解释覆盖")
hit = D.get("breasts")
check("breasts 有中文", hit and hit["zh"], str(hit.get("zh")) if hit else "")
# 热度前 100 的 tag 中文覆盖率应高于 90%（实测 91.8% 于前 3000）
top = D.search("", 1)  # 空查询返回空；改用已知高频词抽样
hot = ["1girl", "solo", "long_hair", "breasts", "smile", "looking_at_viewer"]
withzh = sum(1 for n in hot if (D.get(n) or {}).get("zh"))
check("高频词大多有中文", withzh >= 5, f"{withzh}/{len(hot)}")

print("\n6. 边界")
check("空查询返回空列表", D.search("") == [])
check("纯空格返回空列表", D.search("   ") == [])
check("limit 被限制在 50 以内", len(D.search("a", 999)) <= 50)
check("大小写不敏感", [x["name"] for x in D.search("BREASTS", 3)] ==
      [x["name"] for x in D.search("breasts", 3)])

print("\n7. 词库热重载（文件变化后不重启即可见）")
import shutil
import tempfile
import time as _time

tmp = tempfile.mkdtemp(prefix="tdreload_")
try:
    ddir = os.path.join(tmp, "data")
    os.makedirs(ddir)
    dan = os.path.join(ddir, "danbooru.csv")
    zhp = os.path.join(ddir, "Tags-zh-full-pack.csv")

    def write_csv(path, rows):
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("".join(r + "\n" for r in rows))

    write_csv(dan, ["white_hair,0,100,", "long_hair,0,200,"])
    write_csv(zhp, ["white_hair,白发"])

    # 换掉模块级路径（真实 CSV 不动）
    real_dan, real_zh = tagdict.DANBOORU_CSV, tagdict.ZH_CSV
    tagdict.DANBOORU_CSV, tagdict.ZH_CSV = dan, zhp
    try:
        T = tagdict.TagDict()
        T.ensure_loaded()
        check("热重载：初始加载", "white_hair" in T._by_name)
        check("热重载：初始查不到 silver_hair",
              [h["name"] for h in T.search("silver", 5)] == [])
        check("热重载：初始中文查不到银发",
              T.search_chinese("银发", 5) == [])

        # 模拟用户加词（mtime 需要跨过一个时间戳粒度）
        _time.sleep(1.05)
        write_csv(dan, ["white_hair,0,100,", "long_hair,0,200,", "silver_hair,0,50,"])
        write_csv(zhp, ["white_hair,白发", "silver_hair,银发"])

        T.ensure_loaded()
        check("新增词条立即可查（英文）",
              [h["name"] for h in T.search("silver", 5)] == ["silver_hair"],
              str([h["name"] for h in T.search("silver", 5)]))
        check("新增词条立即可查（中文）",
              [h["name"] for h in T.search_chinese("银发", 5)] == ["silver_hair"],
              str([h["name"] for h in T.search_chinese("银发", 5)]))
        check("新增词条带中文", (T.get("silver_hair") or {}).get("zh") == "银发")

        # 改释义
        _time.sleep(1.05)
        write_csv(zhp, ["white_hair,白发", "silver_hair,银白色头发"])
        T.ensure_loaded()
        check("修改释义立即可见",
              (T.get("silver_hair") or {}).get("zh") == "银白色头发",
              str((T.get("silver_hair") or {}).get("zh")))

        # 指纹未变不重读：统计 csv 的 open 次数，未变时应为 0
        import builtins
        real_open = builtins.open
        calls = {"n": 0}

        def counting_open(*a, **kw):
            path = a[0] if a else kw.get("file")
            if isinstance(path, str) and path.endswith(".csv"):
                calls["n"] += 1
            return real_open(*a, **kw)

        builtins.open = counting_open
        try:
            T.ensure_loaded()
            T.ensure_loaded()
        finally:
            builtins.open = real_open
        check("文件未变不重读（0 次 open）", calls["n"] == 0, f"{calls['n']} 次")

        # 重载失败保留旧表：删掉 CSV 后仍能查旧数据
        good_zh = (T.get("silver_hair") or {}).get("zh")
        os.remove(dan)
        _time.sleep(1.05)
        T.ensure_loaded()
        check("重载失败保留旧词库", (T.get("silver_hair") or {}).get("zh") == good_zh,
              "旧数据丢了")
        # 文件恢复后应能再次读到
        write_csv(dan, ["silver_hair,0,50,"])
        _time.sleep(1.05)
        T.ensure_loaded()
        check("文件恢复后重新加载", "silver_hair" in T._by_name)
    finally:
        tagdict.DANBOORU_CSV, tagdict.ZH_CSV = real_dan, real_zh
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n" + "=" * 60)
if failures:
    print(f"失败 {len(failures)} 项: {', '.join(failures)}")
    sys.exit(1)
print("全部通过")
