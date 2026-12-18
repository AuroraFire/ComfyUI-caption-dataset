"""Repo-wide invariants that were previously only written in AGENTS.md.

If one of these breaks, the failure message names the fix; the matching prose was
removed so the check is the single source of truth.

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_invariants.py
"""

import ast
import glob
import os
import re
import sys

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


def read(rel):
    with open(os.path.join(PKG, rel), encoding="utf-8") as f:
        return f.read()


print("1. WEB_DIRECTORY 只放画布扩展")
init_src = read("__init__.py")
m = re.search(r'^WEB_DIRECTORY\s*=\s*["\']([^"\']+)["\']', init_src, re.M)
check("WEB_DIRECTORY 是 ./js", m and m.group(1) == "./js", m.group(1) if m else "未声明")
js_files = sorted(os.listdir(os.path.join(PKG, "js")))
check("js/ 下没有 vendored bootstrap",
      not any("bootstrap" in n for n in js_files), str(js_files))
check("bootstrap 仍在 editor/vendor/",
      os.path.isfile(os.path.join(PKG, "editor", "vendor", "bootstrap.min.css"))
      and os.path.isfile(os.path.join(PKG, "editor", "vendor", "bootstrap.bundle.min.js")))

print("\n2. data/*.csv：gitattributes binary + CRLF")
attrs = read(".gitattributes").splitlines()
check(".gitattributes 有 *.csv binary", "*.csv binary" in [l.strip() for l in attrs],
      str([l for l in attrs if "csv" in l]))
for name in ("danbooru.csv", "Tags-zh-full-pack.csv"):
    raw = open(os.path.join(PKG, "data", name), "rb").read()
    crlf = raw.count(b"\r\n")
    lone_lf = raw.replace(b"\r\n", b"").count(b"\n")
    check(f"{name} 为 CRLF 且无裸 LF", crlf > 0 and lone_lf == 0,
          f"crlf={crlf} lone_lf={lone_lf}")

print("\n3. 缩略图宽度：前端 w= 与 THUMB_WIDTHS_IN_USE 一致")
routes_src = read("routes.py")
tree = ast.parse(routes_src)
thumb_widths = None
for node in tree.body:
    if isinstance(node, ast.Assign):
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id == "THUMB_WIDTHS_IN_USE":
                thumb_widths = ast.literal_eval(node.value)
check("routes.THUMB_WIDTHS_IN_USE 存在且为元组", thumb_widths is not None, str(thumb_widths))
front_widths = set()
for path in glob.glob(os.path.join(PKG, "editor", "*.js")):
    src = open(path, encoding="utf-8").read()
    for m in re.finditer(r"[?&]w=(\d+)", src):
        front_widths.add(int(m.group(1)))
if thumb_widths is not None:
    check("前端 w= 的取值集合 == THUMB_WIDTHS_IN_USE",
          front_widths == set(thumb_widths),
          f"frontend={sorted(front_widths)} backend={sorted(thumb_widths)}；"
          "改一边要同步另一边")

print("\n4. 三栏分隔条：PANE_FIXED_WIDTH 与 CSS 实际占位一致")
splitter_src = read("editor/splitter.js")
m = re.search(r"const\s+PANE_FIXED_WIDTH\s*=\s*(\d+)\s*;", splitter_src)
pane_fixed = int(m.group(1)) if m else None
css = read("editor/style.css")
media_start = css.find("@media (min-width: 992px)")
row_start = css.find("#mainRow", media_start)
row_block = css[row_start:css.find("}", row_start)] if row_start != -1 else ""
m = re.search(r"--ce-splitter-w:\s*([0-9.]+)px", row_block)
splitter_w = float(m.group(1)) if m else None
m = re.search(r"column-gap:\s*([0-9.]+)rem", row_block)
gap_rem = float(m.group(1)) if m else None
var_count = row_block.count("var(--ce-splitter-w)")
css_total = (splitter_w * var_count + gap_rem * 4 * 16
             if splitter_w is not None and gap_rem is not None else None)
check("PANE_FIXED_WIDTH 与 CSS 计算值一致",
      pane_fixed is not None and css_total is not None and abs(pane_fixed - css_total) < 1e-6,
      f"PANE_FIXED_WIDTH={pane_fixed} css={css_total} "
      f"(splitter={splitter_w}px x {var_count} + gap={gap_rem}rem x 4)")
check("网格里两条分隔条轨道", var_count == 2, f"var(--ce-splitter-w) 出现 {var_count} 次")

print("\n5. innerHTML 只允许写死字面量（用户数据/磁盘内容走 textContent）")
def find_innerhtml_violations(src):
    out = []
    for m in re.finditer(r"\.innerHTML\s*=\s*", src):
        pos = m.end()
        line = src[:m.start()].count("\n") + 1
        while pos < len(src):
            c = src[pos]
            if c.isspace() or c in "+()":
                pos += 1
                continue
            if c == ";":
                break
            if c in "'\"":
                q = c
                pos += 1
                while pos < len(src) and src[pos] != q:
                    if src[pos] == "\\":
                        pos += 1
                    pos += 1
                pos += 1
                continue
            if c == "`":
                end = pos + 1
                while end < len(src) and src[end] != "`":
                    if src[end] == "\\":
                        end += 1
                    end += 1
                if "${" in src[pos:end]:
                    out.append((line, "模板字符串插值"))
                pos = end + 1
                continue
            out.append((line, src[pos:pos + 30].splitlines()[0]))
            break
    return out


all_violations = []
for path in sorted(glob.glob(os.path.join(PKG, "editor", "*.js"))):
    rel = os.path.relpath(path, PKG)
    for line, snippet in find_innerhtml_violations(open(path, encoding="utf-8").read()):
        all_violations.append(f"{rel}:{line} {snippet!r}")
check("innerHTML 赋值全是字面量拼接", not all_violations, "; ".join(all_violations))

print("\n6. 相似度排序下拉框：右侧箭头与文字不重叠")
m = re.search(r"\.similarity-controls #similaritySort\s*\{([^}]*)\}", css, re.S)
sort_block = m.group(1) if m else ""
m = re.search(r"padding:\s*([^;]+);", sort_block)
pad_parts = m.group(1).split() if m else []
right_raw = pad_parts[1] if len(pad_parts) >= 2 else "0"
try:
    right_px = float(right_raw[:-3]) * 16 if right_raw.endswith("rem") else float(right_raw[:-2])
except ValueError:
    right_px = 0.0
m = re.search(r"background-size:\s*([0-9.]+)px", sort_block)
arrow_px = float(m.group(1)) if m else 16.0
check("similaritySort 右内边距给箭头留足空间",
      right_px >= arrow_px + 12,
      f"padding-right={right_px}px arrow={arrow_px}px block={sort_block.strip()!r}")
check("similaritySort 没有过窄的固定最大宽度",
      not re.search(r"max-width:\s*[0-9.]+px", sort_block),
      sort_block.strip())

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项：")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("全部通过")
