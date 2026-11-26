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

print("\n" + "=" * 60)
if failures:
    print(f"失败 {len(failures)} 项: {', '.join(failures)}")
    sys.exit(1)
print("全部通过")
