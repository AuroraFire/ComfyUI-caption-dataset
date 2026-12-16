"""Dataset image management: add / delete / rename, with caption-adjacent files kept in step.

Why a dedicated module (mirrors the history.py / translate.py split): routes.py is
already the highest-risk file in the pack, and the logic here — filename sanitising,
rename plan calculation, index.tsv diffing — is exactly the part that needs table-driven
unit tests without aiohttp in the loop. routes.py keeps only validation, whitelist
checks and JSON shaping; everything that moves or inspects files lives here.

The dataset layout this module manipulates (see AGENTS.md):

    <dataset>/<stem>.<ext>              image
    <dataset>/<stem>.txt                caption
    <dataset>/.caption_bak/<stem>.txt.bak
    <dataset>/.caption_history/<stem>.jsonl
    <dataset>/index.tsv                 OPTIONAL truth table (number/post_id/md5/ext/uploaded)

Path knowledge for the caption-adjacent files deliberately stays in history.py
(bak_path / find_bak / history_path) — see AGENTS.md §5.14. This module only decides
*which* categories to move, never *where* each category lives.

index.tsv format (verified against a real dataset, LF line endings, UTF-8):

    # number\tpost_id\tmd5\text\tuploaded
    0001\t3244337\te2c9c5...\tjpg\t

The `md5` column is the md5 of the *image file content*, and `number` equals the file
stem. Row ↔ file association is always computed fresh from content md5 — never from
row order — so user-edited indexes (reordered rows, extra columns) survive our rewrites.
The file is only maintained when it already exists; creating one is an explicit
"rebuild" action, because a read-only browse session must not plant files in the user's
dataset (same principle as history.scan_overview never creating directories).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time

# 备份/历史文件名出自 history.py，这里只借它们的定位函数，不复制路径拼接。
from . import history as hist
from . import reviewed as rv

INDEX_FILENAME = "index.tsv"

# 批量改名的两步搬动（old → 临时名 → new）用的临时前缀。点开头：
# _pair() 与训练脚本的 *.txt 通配都看不见它。
RENAMING_PREFIX = ".renaming-"

# Windows 保留设备名的判据放在 history.py（低层、无依赖），这里借过来用。
# 那边注释记着踩过的坑：`startswith("COM")` 会把 ComfyUI 的临时导出名
# （ComfyUI_temp_ab12_00001_）整批误判成保留名。
is_reserved_name = hist.is_reserved_name


class DatasetError(Exception):
    """用户可读的失败信息。routes 层把它转成 400/409 响应。"""


# --------------------------------------------------------------------------- #
# 纯函数：文件名
# --------------------------------------------------------------------------- #

def sanitize_stem(name: str) -> str:
    """Reduce a user-provided stem to a safe bare name, or raise DatasetError.

    与 history._safe_stem 语义不同：那边是「尽力消毒后兜底改名」（历史文件丢了
    没关系），这边是「消不了毒就拒绝」（用户的图片不能被静默改成另一个名字）。
    """
    base = os.path.basename(str(name or "")).strip()
    if not base or set(base) <= {".", " "}:
        raise DatasetError("文件名不能为空")
    # 点开头的名字在数据集里会被 _pair() 与训练脚本当作隐藏文件忽略，拒绝。
    if base.startswith("."):
        raise DatasetError("文件名不能以点开头")
    cleaned = "".join(ch for ch in base if ch not in '\\/:*?"<>|' and ord(ch) >= 32)
    cleaned = cleaned.strip(" .")
    if not cleaned:
        raise DatasetError(f"文件名含非法字符: {name!r}")
    stem_part = cleaned
    if is_reserved_name(stem_part):
        raise DatasetError(f"文件名是系统保留名: {stem_part}")
    return stem_part


def _numeric_suffixes(stems: list[str]) -> dict[str, int]:
    """stem → 尾部数字（`0008` → 8）。没有数字后缀的 stem 不进表。"""
    out = {}
    for s in stems:
        m = re.fullmatch(r"(.*?)(\d+)", s)
        if m:
            out[s] = int(m.group(2))
    return out


def next_auto_stem(existing_stems: list[str], pad: int = 4) -> str:
    """下一个可用序号 stem：现最大编号 +1，撞上现存文件名就继续 +1。

    只向后找，不复用中间被删掉的号——用户删图常是「这张跑坏了」，新图顶进
    旧编号会让 index.tsv 的帖子ID 对到一张完全不同的图上。
    """
    nums = _numeric_suffixes(existing_stems)
    nxt = (max(nums.values()) + 1) if nums else 1
    names = set(existing_stems)
    while f"{nxt:0{pad}d}" in names or str(nxt) in names:
        nxt += 1
    return f"{nxt:0{pad}d}"


# --------------------------------------------------------------------------- #
# 纯函数：批量改名计划
# --------------------------------------------------------------------------- #

def _plan_conflicts(plan: list[dict], existing_stems: list[str]) -> None:
    """就地给 plan 里冲突条目打 conflict 标记。

    冲突 = 新名撞上「不参与改名的现存文件」，或撞上计划内另一条的新名。
    """
    renaming_old = {p["old_stem"] for p in plan}
    taken_by_others = {s for s in existing_stems if s not in renaming_old}
    seen_new: dict[str, str] = {}
    for p in plan:
        new = p["new_stem"]
        why = ""
        if new == p["old_stem"]:
            p["conflict"] = ""
            continue
        if new in taken_by_others:
            why = f"已被现有文件占用: {new}"
        elif new in seen_new:
            why = f"与另一条改名撞名（{seen_new[new]} → {new}）"
        p["conflict"] = why
        if not why:
            seen_new[new] = p["old_stem"]


def plan_prefix_renumber(stems: list[str], *, prefix: str, start: int, pad: int) -> list[dict]:
    """统一前缀 + 按现有顺序编号补零：[(old, new, conflict)]，顺序保持 _pair 的自然序。"""
    prefix = sanitize_stem(prefix) if prefix.strip() else ""
    if start < 0:
        raise DatasetError("起始编号不能为负")
    if pad < 1 or pad > 12:
        raise DatasetError("补零位数应在 1–12 之间")
    plan = []
    for i, old in enumerate(stems):
        plan.append({"old_stem": old, "new_stem": f"{prefix}{start + i:0{pad}d}",
                     "conflict": ""})
    _plan_conflicts(plan, stems)
    return plan


def plan_renumber(stems: list[str], *, prefix: str, start: int, pad: int) -> list[dict]:
    """按现有顺序重新编号（可选前缀）。与 plan_prefix_renumber 同构，语义差异只在前缀是否清空旧名。"""
    if not prefix.strip():
        raise DatasetError("重新编号必须带前缀——裸数字名会与现有编号混淆")
    return plan_prefix_renumber(stems, prefix=prefix, start=start, pad=pad)


def stem_number_parts(stems: list[str]) -> dict | None:
    """从现有 stem 里提取「前缀 + 数字」的公共形态。提取不出返回 None。

    返回 `{prefix, pad, numbers}`：prefix 是出现次数最多的前缀，pad 是这些 stem
    里数字段字面宽度的中位数，numbers 是**现有数字按升序排成的值集合**。

    为什么用「现有序号的集合」而不是 1..N：用户可能删过中间几张（现存最大 0175），
    从 1 重新排会把 0176/0177 空出来——那是一次「什么都没变」的空号迁移，
    但计划里会多出几十条 no-op，预览看起来很吓人。沿用既有号段则「只换顺序」
    就真的只换顺序。
    """
    pats = []
    for s in stems:
        m = re.fullmatch(r"(.*?)(\d+)", s)
        if m:
            pats.append((m.group(1), m.group(2)))
    if not pats:
        return None
    counts: dict[str, int] = {}
    for prefix, _ in pats:
        counts[prefix] = counts.get(prefix, 0) + 1
    # tie 时取字典序最小的，保证同样的输入永远同样的输出（预览可重放）
    prefix = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    widths = sorted(len(d) for p, d in pats if p == prefix)
    pad = max(1, widths[len(widths) // 2])
    numbers = sorted({int(d) for p, d in pats if p == prefix})
    return {"prefix": prefix, "pad": pad, "numbers": numbers}


def plan_reorder(stems: list[str], order: list[str]) -> list[dict]:
    """按给定顺序重编号：编号取值沿用这些条目现有的编号集合。

    `order` 是期望的先后顺序，元素必须是 stems 里的 stem。不在 order 里的
    条目排在后面并保持原有相对顺序（拖拽只会移动被拖的那一条，其余顺延，
    但接口层允许只传部分顺序，所以这里要能兜住）。

    无数字后缀的条目保持原名、标记为不变（conflict 留空，old == new 由
    调用方/前端判定为「不变」）。前缀与补零宽度来自 `stem_number_parts`，
    所以「只换顺序」不会顺手改掉用户的命名风格。
    """
    order_set = [s for s in order if s in set(stems)]
    seen = set()
    ordered: list[str] = []
    for s in order_set:
        if s not in seen:
            seen.add(s)
            ordered.append(s)
    for s in stems:
        if s not in seen:
            seen.add(s)
            ordered.append(s)

    parts = stem_number_parts(ordered)
    plan: list[dict] = []
    if not parts:
        # 一个带数字的都没有：无从换号，全部保持原名
        return [{"old_stem": s, "new_stem": s, "conflict": ""} for s in ordered]

    prefix, pad, numbers = parts["prefix"], parts["pad"], parts["numbers"]
    cursor = 0
    for s in ordered:
        if re.fullmatch(re.escape(prefix) + r"\d+", s) and cursor < len(numbers):
            plan.append({"old_stem": s,
                         "new_stem": f"{prefix}{numbers[cursor]:0{pad}d}",
                         "conflict": ""})
            cursor += 1
        else:
            # 无编号 / 不是这个前缀的条目：不参与换号
            plan.append({"old_stem": s, "new_stem": s, "conflict": ""})
    _plan_conflicts(plan, ordered)
    return plan


def plan_two_phase(plan: list[dict]) -> list[tuple[str, str]]:
    """把计划排成两步搬动序列 [(src, dst)]，避开交换型改名互相覆盖。

    第一步 old → 临时名，第二步临时名 → new。任何执行顺序下的名字交换
    （a→b 且 b→a）在单步 rename 里必有一个会覆盖对方，两步法从根上避开。
    """
    moves: list[tuple[str, str]] = []
    for i, p in enumerate(plan):
        if p.get("conflict") or p["old_stem"] == p["new_stem"]:
            continue
        tmp = f"{RENAMING_PREFIX}{int(time.time() * 1000) % 100000000}-{i}-{p['old_stem']}"
        moves.append((p["old_stem"], tmp))
    for i, p in enumerate(plan):
        if p.get("conflict") or p["old_stem"] == p["new_stem"]:
            continue
        tmp = f"{RENAMING_PREFIX}{int(time.time() * 1000) % 100000000}-{i}-{p['old_stem']}"
        moves.append((tmp, p["new_stem"]))
    return moves


# --------------------------------------------------------------------------- #
# 纯函数：index.tsv
# --------------------------------------------------------------------------- #

def index_rows(raw_text: str) -> list[list[str]]:
    """Parse index.tsv text into rows. Header (`# ...`) kept as a row of its own.

    行尾风格与列数原样保留——用户手工编辑过的索引（调整行序、加列）不能被
    我们的写法抹平。
    """
    rows = []
    for line in raw_text.split("\n"):
        if not line.strip("\r"):
            continue
        rows.append(line.split("\t"))
    return rows


def render_index(rows: list[list[str]]) -> str:
    return "\n".join("\t".join(r) for r in rows) + "\n"


def _index_md5_to_row(rows: list[list[str]]) -> dict[str, int]:
    """md5 → 行号。跳过表头与 md5 列不像哈希的行。"""
    out = {}
    for i, row in enumerate(rows):
        if not row or row[0].startswith("#") or len(row) < 3:
            continue
        md5 = row[2].strip().lower()
        if re.fullmatch(r"[0-9a-f]{32}", md5):
            out[md5] = i
    return out


def index_diff(rows: list[list[str]], md5_map: dict[str, str]) -> list[tuple[int, str]]:
    """按 md5 关联，算出 [(行号, 新 number)]。

    md5 对不上任何现存图片的行不会被返回——宁可不动那一行，也不猜
    （图片可能被外部替换过，帖子ID 或许还指得上一张没换过的图）。
    """
    md5_to_row = _index_md5_to_row(rows)
    out = []
    for img_md5, stem in md5_map.items():
        row = md5_to_row.get(img_md5.lower())
        if row is not None:
            out.append((row, stem))
    return out


# --------------------------------------------------------------------------- #
# IO 层
# --------------------------------------------------------------------------- #

def image_md5(path: str) -> str:
    """流式读取算图片内容 md5（1MB 块），不整读进内存。"""
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _move_one(src: str, dst: str) -> None:
    """os.replace 优先（同盘原子），跨设备时退回 shutil.move。目标存在则报错。"""
    if os.path.exists(dst):
        raise DatasetError(f"目标已存在: {dst}")
    try:
        os.replace(src, dst)
    except OSError:
        shutil.move(src, dst)


def _adjacent_files(root: str, stem: str) -> dict[str, str | None]:
    """一个 stem 的全部伴生文件，按类别。路径知识全部借自 history.py。"""
    return {
        "txt": os.path.join(root, stem + ".txt"),
        "bak": hist.find_bak(root, stem),
        "history": _adjacent_history(root, stem),
    }


def _adjacent_history(root: str, stem: str) -> str | None:
    return hist.find_history(root, stem)


def add_image(root: str, filename: str, data: bytes, *,
              auto_name: bool = False, overwrite: bool = False) -> dict:
    """把一张图片写进数据集根目录。只写图片，不建 .txt（新建条目应呈待标注态）。"""
    safe = sanitize_stem(filename)
    ext = os.path.splitext(safe)[1].lower()
    from .nodes import IMAGE_EXTS
    if ext not in IMAGE_EXTS:
        raise DatasetError(f"不支持的图片扩展名: {ext or '(无)'}")

    if auto_name:
        existing = [os.path.splitext(n)[0] for n in os.listdir(root)
                    if os.path.splitext(n)[1].lower() in IMAGE_EXTS]
        # 保留上传文件自己的扩展名，序号只在 stem 上分配。
        stem = next_auto_stem(existing, pad=_existing_pad(existing))
        target = os.path.join(root, stem + ext)
    else:
        stem = os.path.splitext(safe)[0]
        target = os.path.join(root, stem + ext)

    existed_image = os.path.exists(target)
    existed_txt = os.path.isfile(os.path.join(root, stem + ".txt"))
    # 冲突判据是同名**图片**：图已在不覆盖就是替换用户资产。只有字幕没有图
    # 不是冲突——补一张图进已有字幕的条目是正常操作，字幕保留（覆盖模式
    # 的语义也如此），新条目直接呈现为已标注。
    if existed_image and not overwrite:
        raise DatasetError(f"同名图片已存在: {stem}")

    # 原子写：临时文件 + os.replace，写一半崩掉不会留下半个图。
    fd, tmp = tempfile.mkstemp(dir=root, suffix=".upload-tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise DatasetError(f"写入失败: {e}") from e
    return {"stem": stem, "image": os.path.basename(target),
            "replaced": existed_image, "caption_kept": existed_txt}


def _existing_pad(existing_stems: list[str]) -> int:
    """沿用数据集现有编号的补零宽度；没有数字编号时默认 4。

    宽度取**数字后缀**的字面长度，不是整个 stem——`dog_01` 的编号宽是 2，
    不是 6。否则有前缀的数据集会生成 000002 这种 6 位号。
    """
    nums = _numeric_suffixes(existing_stems)
    if not nums:
        return 4
    # 数字后缀的字面宽度：正则的 (\d+) 段长度。`dog_01` → 2，`0008` → 4。
    # 用整个 stem 长度会把前缀也算进去，有前缀的数据集会出 000002 这种号。
    widths = []
    for s in nums:
        m = re.fullmatch(r"(.*?)(\d+)", s)
        widths.append(len(m.group(2)))
    widths.sort()
    return max(1, widths[len(widths) // 2])


def require_trash() -> None:
    """删除前的预检：缺 send2trash 直接报错，调用方在动任何文件之前拦下。"""
    _send2trash()


def image_exists(root: str, stem: str) -> bool:
    """按目录枚举判断这个 stem 是否还有图片，不拼请求名。"""
    return _resolve_image_path(root, stem) is not None


def _send2trash():
    try:
        from send2trash import send2trash
    except ImportError as e:
        raise DatasetError(
            "回收站组件未安装：请运行 pip install send2trash 后重启 ComfyUI。"
            "为了可恢复，删除功能不提供绕过回收站的硬删除。") from e
    return send2trash


def delete_stem(root: str, stem: str) -> dict:
    """把一个条目的全部文件移入回收站。缺 send2trash 时抛 DatasetError，磁盘不动。

    `stem` 不带扩展名；图片用枚举定位（`_resolve_image_path`），与读接口同一防线。
    """
    send2trash = _send2trash()

    results: dict[str, dict] = {}
    for kind, path in _adjacent_files(root, stem).items():
        if not path or not os.path.exists(path):
            results[kind] = {"state": "absent"}
            continue
        try:
            send2trash(path)
            results[kind] = {"state": "trashed"}
        except Exception as e:  # noqa: BLE001 - 单文件被占用不该断掉整批
            results[kind] = {"state": "failed", "error": str(e)}

    # 图片本身：枚举匹配真实文件名，请求里的 stem 只用来比对。
    img = _resolve_image_path(root, stem)
    if img:
        try:
            send2trash(img)
            results["image"] = {"state": "trashed"}
        except Exception as e:  # noqa: BLE001
            results["image"] = {"state": "failed", "error": str(e)}
    else:
        results["image"] = {"state": "absent"}
    return results


def rename_stem(root: str, old: str, new: str) -> dict:
    """单张改名：图片、.txt、备份、历史全部搬到新 stem，内容逐字节不变。"""
    new = sanitize_stem(new)
    if new == old:
        return {"ok": True, "old": old, "new": new, "moved": []}
    # 查重以「任何文件」为准：new.png 不在但 new.txt 在，改完一样是一对残废。
    collisions = [n for n in os.listdir(root)
                  if os.path.splitext(n)[0] == new
                  and os.path.isfile(os.path.join(root, n))
                  and os.path.splitext(n)[1].lower() != ""
                  and not n.startswith(".")]
    if collisions:
        raise DatasetError(f"目标名已被占用: {new}（{', '.join(sorted(collisions))}）")

    moved = []
    image_src = _resolve_image_path(root, old)
    if not image_src:
        raise DatasetError(f"找不到要改名的图片: {old}")
    ext = os.path.splitext(image_src)[1]
    _move_stem(root, old, new)
    moved.append(["image", new + ext])
    moved.append(["txt", new + ".txt"])
    return {"ok": True, "old": old, "new": new, "moved": moved}


def image_paths_for_stem(root: str, stem: str, *,
                         allow_hidden: bool = False) -> list[str]:
    """返回目录里与 stem 完全匹配的全部图片路径（排序后，供歧义检测）。

    stem 只用于和目录枚举结果比较，不参与路径拼接。`allow_hidden` 供两步改名
    的第二阶段使用；对外部请求仍拒绝点开头文件。
    """
    from .nodes import IMAGE_EXTS

    out = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    for name in names:
        full = os.path.join(root, name)
        if not os.path.isfile(full):
            continue
        if not allow_hidden and name.startswith("."):
            continue
        base, ext = os.path.splitext(name)
        if base == stem and ext.lower() in IMAGE_EXTS:
            out.append(full)
    return out


def _resolve_image_path(root: str, stem: str, *, allow_hidden: bool = False) -> str | None:
    """从目录枚举中按 stem 找真实文件（与 routes._resolve_image 同一防线的本模块版）。"""
    paths = image_paths_for_stem(root, stem, allow_hidden=allow_hidden)
    return paths[0] if paths else None


def _cleanup_renamings(root: str) -> int:
    """把上次执行中途崩溃留下的 .renaming-* 尽力还原。返回还原条数。

    临时名编码是 .renaming-<stamp>-<i>-<old>；第二步没跑时文件仍是老内容，
    改回 old 名即可。还原不了的就留在原地——点开头文件不进任何清单，无害。
    """
    restored = 0
    try:
        leftovers = [n for n in os.listdir(root) if n.startswith(RENAMING_PREFIX)]
    except OSError:
        return 0
    for name in leftovers:
        parts = name.split("-", 2)
        old = parts[2] if len(parts) >= 3 else None
        src = os.path.join(root, name)
        ext = os.path.splitext(name)[1]
        if old:
            dst = os.path.join(root, old + ext)
            try:
                if not os.path.exists(dst):
                    os.replace(src, dst)
                    restored += 1
            except OSError:
                pass
    return restored


def apply_rename_plan(root: str, plan: list[dict], *,
                      adjacent: bool = True) -> dict:
    """执行批量改名计划。预览之后磁盘可能又变过，逐条重校验，不一致的跳过。

    走 plan_two_phase 的两步搬动而不是逐条 rename_stem：交换型计划
    （a→b 且 b→a）在单步 rename 里必有一个撞上还没让位的对方。
    """
    _cleanup_renamings(root)

    ok, skipped, failed = [], [], []
    active = [p for p in plan if not p.get("conflict") and p["old_stem"] != p["new_stem"]]
    for p in plan:
        if p.get("conflict") or p["old_stem"] == p["new_stem"]:
            skipped.append({"old": p["old_stem"], "new": p["new_stem"],
                            "why": p.get("conflict") or "名字未变"})

    # 第一步：old（及伴生文件）→ 临时名。哪条起不了步就整条跳过。
    staged: list[tuple[dict, str]] = []
    for p in active:
        old = p["old_stem"]
        tmp = f"{RENAMING_PREFIX}{int(time.time() * 1000) % 100000000}-{len(staged)}-{old}"
        try:
            if adjacent:
                _move_stem(root, old, tmp)
            else:
                src = _resolve_image_path(root, old)
                if not src:
                    raise DatasetError(f"图片已不在: {old}")
                _move_one(src, os.path.join(root, tmp + os.path.splitext(src)[1]))
            staged.append((p, tmp))
        except DatasetError as e:
            skipped.append({"old": old, "new": p["new_stem"], "why": str(e)})
        except OSError as e:
            failed.append({"old": old, "new": p["new_stem"], "error": str(e)})

    # 第二步：临时名 → 新名。此刻所有旧名都已让位，冲突只剩「撞外部新文件」。
    for p, tmp in staged:
        old, new = p["old_stem"], p["new_stem"]
        try:
            if adjacent:
                _move_stem(root, tmp, new, from_hidden=True)
            else:
                src = _resolve_image_path(root, tmp, allow_hidden=True)
                if not src:
                    raise DatasetError(f"临时文件丢失: {tmp}")
                _move_one(src, os.path.join(root, new + os.path.splitext(src)[1]))
            ok.append({"old": old, "new": new})
        except DatasetError as e:
            skipped.append({"old": old, "new": new, "why": str(e)})
        except OSError as e:
            failed.append({"old": old, "new": new, "error": str(e)})
    return {"ok": ok, "skipped": skipped, "failed": failed}


def _move_stem(root: str, old: str, new: str, *, from_hidden: bool = False) -> None:
    """搬一个条目的图片 + 伴生文件（不做查重——那是计划层的事）。

    `from_hidden=True`：old 是两步改名的临时名（点开头），必须允许枚举命中它。
    """
    srcs = _adjacent_files(root, old)
    image_src = _resolve_image_path(root, old, allow_hidden=from_hidden)
    if not image_src:
        raise DatasetError(f"找不到要改名的图片: {old}")
    ext = os.path.splitext(image_src)[1]
    _move_one(image_src, os.path.join(root, new + ext))
    for kind, path in srcs.items():
        if not path or not os.path.exists(path):
            continue
        if kind == "txt":
            dst = os.path.join(root, new + ".txt")
        elif kind == "bak":
            dst = os.path.join(hist.bak_dir(root, create=True),
                               hist._safe_stem(new) + ".txt.bak")
        else:
            dst = hist.history_path(root, new)
        _move_one(path, dst)


# --------------------------------------------------------------------------- #
# 替换图片内容
# --------------------------------------------------------------------------- #

ARCHIVE_DIRNAME = "original"


def _detect_ext(data: bytes, fallback: str = "png") -> str:
    """按文件头判扩展名。洗图产物是 png，但不写死——用户可能配 jpg 模板。"""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:2] == b"BM":
        return "bmp"
    return fallback


def _archive_one(root: str, src: str, stem: str) -> str:
    """把原图移进 <root>/original/，同名时加时间戳避让（不覆盖上次的归档）。"""
    archive = os.path.join(root, ARCHIVE_DIRNAME)
    os.makedirs(archive, exist_ok=True)
    ext = os.path.splitext(src)[1]
    dst = os.path.join(archive, stem + ext)
    if os.path.exists(dst):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dst = os.path.join(archive, f"{stem}_{stamp}{ext}")
        n = 1
        while os.path.exists(dst):
            dst = os.path.join(archive, f"{stem}_{stamp}-{n}{ext}")
            n += 1
    _move_one(src, dst)
    return dst


def _rewrite_index_row(root: str, old_md5: str, new_md5: str, new_ext: str) -> dict | None:
    """按**旧 md5** 找到那一行，原地改写 md5 与 ext 两列。

    这里必须偏离 sync_index 的语义：那个函数「现算 md5，找不到就追加一行」，
    而替换图片时旧 md5 的行恰恰匹配不上新内容——照那个逻辑会追加出同编号第二行，
    把用户那一行（带 post_id）变成孤儿。所以**找不到就跳过，绝不追加**。

    索引不存在时返回 None（不创建）。
    """
    path = index_path(root)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8", newline="") as f:
            rows = index_rows(f.read())
    except OSError as e:
        return {"error": f"读取失败: {e}"}

    row_idx = _index_md5_to_row(rows).get((old_md5 or "").lower())
    if row_idx is None:
        # 旧 md5 对不上任何行：可能索引本来就没这一条，也可能用户手工改过。
        # 不猜、不追加，只如实报告。
        return {"updated": 0, "reason": "旧 md5 在索引里没有对应行"}
    rows[row_idx][2] = new_md5
    if len(rows[row_idx]) >= 4:
        rows[row_idx][3] = new_ext
    try:
        _write_index(root, rows)
    except OSError as e:
        return {"error": f"写入失败: {e}", "updated": 0}
    return {"updated": 1}


def replace_image(root: str, stem: str, data: bytes, *,
                  new_ext: str | None = None,
                  expected_old_md5: str | None = None) -> dict:
    """把某张图的文件内容换成 `data`，stem 不变，原图归档到 original/。

    顺序是刻意的：
      1. 先算旧 md5（替换前，索引关联要用它）
      2. 把原图移进 original/
      3. 新内容写 .tmp 再 os.replace（原子，失败不留半个文件）
      4. 索引按旧 md5 改写该行

    第 2 步在写新文件之前，所以失败路径必须把原图搬回来，否则用户丢图。
    """
    if not data:
        raise DatasetError("替换内容为空，拒绝写入")

    img = _resolve_image_path(root, stem)
    if not img:
        raise DatasetError(f"数据集里找不到这个编号的图片: {stem}")

    old_ext = os.path.splitext(img)[1].lstrip(".").lower()
    ext = (new_ext or _detect_ext(data, fallback=old_ext or "png")).lower()
    old_md5 = image_md5(img)
    if expected_old_md5 and old_md5.lower() != str(expected_old_md5).lower():
        raise DatasetError("图片在预览后已变化，请重新生成预览")
    new_md5 = hashlib.md5(data).hexdigest()

    target = os.path.join(root, f"{stem}.{ext}")
    same_target = os.path.normcase(os.path.abspath(target)) == os.path.normcase(
        os.path.abspath(img))
    if not same_target and os.path.exists(target):
        raise DatasetError(f"目标文件已存在: {stem}.{ext}")

    archived = _archive_one(root, img, stem)
    tmp = target + ".tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
    except OSError as e:
        # 回滚：清掉半截临时文件，把归档的原图搬回原位。
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        try:
            back = os.path.join(root, os.path.basename(archived))
            if not os.path.exists(back):
                shutil.move(archived, back)
        except OSError:
            pass
        raise DatasetError(f"写入新图片失败: {e}") from e

    index = _rewrite_index_row(root, old_md5, new_md5, ext)
    return {"old_md5": old_md5, "new_md5": new_md5,
            "ext": ext, "archived": os.path.basename(archived),
            "index": index}


# --------------------------------------------------------------------------- #
# index.tsv 同步
# --------------------------------------------------------------------------- #

def index_path(root: str) -> str:
    return os.path.join(os.path.abspath(root), INDEX_FILENAME)


def _write_index(root: str, rows: list[list[str]]) -> None:
    tmp = index_path(root) + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(render_index(rows))
    os.replace(tmp, index_path(root))


def sync_index(root: str, stems: list[str]) -> dict | None:
    """增/删/改名后按 md5 把涉及条目同步进 index.tsv。

    索引不存在时不动（不自动创建）。md5 关联不上的条目跳过并在结果里说明。
    同步失败不回滚文件操作本身——文件已就位，只报索引问题。
    """
    path = index_path(root)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8", newline="") as f:
            rows = index_rows(f.read())
    except OSError as e:
        return {"error": f"读取失败: {e}"}

    # 现算每张涉及图片的 md5，在索引里找行。
    md5_map: dict[str, str] = {}
    missing: list[str] = []
    for stem in stems:
        img = _resolve_image_path(root, stem)
        if not img:
            missing.append(stem)   # 图片已不在（删除场景）：行应移除
            continue
        md5_map[image_md5(img)] = stem

    md5_to_row = _index_md5_to_row(rows)
    updated, removed, added = 0, 0, 0
    for md5, stem in md5_map.items():
        row = md5_to_row.get(md5.lower())
        if row is not None:
            rows[row][0] = stem
            updated += 1
        else:
            # md5 不在索引里 = 新增的图：补一行。表头列数对齐既有行，
            # 没有的列留空（post_id 我们不知道，不能编）。
            img_path = _resolve_image_path(root, stem)
            ext = os.path.splitext(img_path or "")[1].lstrip(".").lower()
            ncols = max((len(r) for r in rows if r), default=5)
            row = [stem, "", md5, ext, ""]
            row += [""] * (ncols - len(row)) if ncols > len(row) else []
            rows.append(row)
            added += 1
    for stem in missing:
        for i, row in enumerate(rows):
            if row and not row[0].startswith("#") and row[0] == stem:
                rows.pop(i)
                removed += 1
                break

    if updated or removed or added:
        try:
            _write_index(root, rows)
        except OSError as e:
            return {"error": f"写入失败: {e}", "updated": updated,
                    "removed": removed, "added": added}
    return {"updated": updated, "removed": removed, "added": added}


def rebuild_index(root: str) -> dict:
    """按现存图片整体重建 index.tsv。唯一会创建该文件的入口。"""
    from .nodes import IMAGE_EXTS
    path = index_path(root)
    old_rows: list[list[str]] = []
    existed = os.path.isfile(path)
    if existed:
        try:
            with open(path, encoding="utf-8", newline="") as f:
                old_rows = index_rows(f.read())
        except OSError:
            old_rows = []

    # 旧索引里 md5 → 完整行，供元数据迁移。
    old_by_md5 = {}
    for row in old_rows:
        if row and not row[0].startswith("#") and len(row) >= 3:
            md5 = row[2].strip().lower()
            if re.fullmatch(r"[0-9a-f]{32}", md5):
                old_by_md5[md5] = row

    kept_meta, dropped = 0, 0
    header = old_rows[0] if (old_rows and old_rows[0]
                             and old_rows[0][0].startswith("#")) \
        else ["# number", "post_id", "md5", "ext", "uploaded"]

    new_rows = [header]
    entries = sorted(
        (n for n in os.listdir(root)
         if os.path.isfile(os.path.join(root, n)) and not n.startswith(".")
         and os.path.splitext(n)[1].lower() in IMAGE_EXTS),
        key=lambda s: (len(os.path.splitext(s)[0]), os.path.splitext(s)[0]))
    seen_md5 = set()
    for name in entries:
        stem, ext = os.path.splitext(name)
        md5 = image_md5(os.path.join(root, name))
        prev = old_by_md5.get(md5)
        if prev and md5 not in seen_md5:
            row = list(prev)
            row[0] = stem                       # number 以现名为准
            if len(row) >= 4:
                row[3] = ext.lstrip(".").lower()  # ext 同步真实扩展名
            kept_meta += 1
        else:
            if prev:
                dropped += 1
            row = [stem, "", md5, ext.lstrip(".").lower(), ""]
        seen_md5.add(md5)
        new_rows.append(row)

    try:
        _write_index(root, new_rows)
    except OSError as e:
        raise DatasetError(f"写入 index.tsv 失败: {e}") from e
    return {"existed": existed, "rows": len(new_rows) - 1,
            "kept_meta": kept_meta, "dropped": dropped}


# --------------------------------------------------------------------------- #
# 批量删除的可撤销快照
# --------------------------------------------------------------------------- #
#
# 删除本身仍走系统回收站（delete_stem）。撤销不能依赖回收站——Python 没有
# 跨版本可靠的「从回收站取回指定文件」接口。所以在真正删除之前，把要删的文件
# **复制**到 <dataset>/.caption_trash/<batch_id>/files/，并记下 index.tsv 的
# 原行与审阅时间戳；撤销就是把副本搬回去。
#
# 副本是冗余数据（原件此时在回收站里），所以旧批次用 send2trash 清掉而不是硬删；
# 缺 send2trash 时干脆不清，宁可占空间也不静默销毁。

TRASH_DIRNAME = ".caption_trash"
TRASH_KEEP_BATCHES = 3
_BATCH_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def valid_batch_id(batch_id: str) -> bool:
    return bool(_BATCH_ID_RE.match(str(batch_id or "")))


def _batch_root(root: str) -> str:
    return os.path.join(os.path.abspath(root), TRASH_DIRNAME)


def _batch_dir(root: str, batch_id: str) -> str:
    return os.path.join(_batch_root(root), batch_id)


def _stem_files(root: str, stem: str) -> dict[str, str]:
    """stem 的全部伴生文件 → {类别: 相对 root 的路径(用 / 分隔)}。只收存在的。"""
    out: dict[str, str] = {}
    img = _resolve_image_path(root, stem)
    if img:
        out["image"] = os.path.basename(img)
    txt = os.path.join(root, stem + ".txt")
    if os.path.isfile(txt):
        out["txt"] = stem + ".txt"
    bak = hist.find_bak(root, stem)
    if bak:
        out["bak"] = os.path.relpath(bak, root).replace(os.sep, "/")
    hp = hist.find_history(root, stem)
    if hp:
        out["history"] = os.path.relpath(hp, root).replace(os.sep, "/")
    return out


def _capture_index_rows(root: str, stems: list[str]) -> list[dict]:
    """记下这些 stem 在 index.tsv 里的原行与位置，供撤销时原样插回。"""
    path = index_path(root)
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8", newline="") as f:
            rows = index_rows(f.read())
    except OSError:
        return []
    wanted = set(stems)
    return [{"stem": row[0], "pos": pos, "row": row}
            for pos, row in enumerate(rows)
            if row and not row[0].startswith("#") and row[0] in wanted]


def purge_old_batches(root: str, keep: int = TRASH_KEEP_BATCHES) -> int:
    """只保留最近 keep 个批次；旧的送回收站。副本而非原件，缺库时宁可不删。"""
    base = _batch_root(root)
    if not os.path.isdir(base):
        return 0
    try:
        names = [n for n in os.listdir(base)
                 if os.path.isdir(os.path.join(base, n))]
    except OSError:
        return 0
    if len(names) <= keep:
        return 0
    try:
        send2trash = _send2trash()
    except DatasetError:
        return 0

    def _mtime(n: str) -> float:
        try:
            return os.path.getmtime(os.path.join(base, n))
        except OSError:
            return 0.0

    removed = 0
    for name in sorted(names, key=_mtime)[:-keep]:
        try:
            send2trash(os.path.join(base, name))
            removed += 1
        except Exception:  # noqa: BLE001 - 清理失败不能阻断新的删除
            continue
    return removed


def snapshot_batch(root: str, stems: list[str], batch_id: str) -> dict:
    """删除前复制选中的文件并写清单。必须在任何 delete_stem 之前完成。

    复制失败会抛 OSError / DatasetError，调用方应当中止整批删除——
    承诺了「可撤销」却拿不到快照，就不该开始删。
    """
    if not valid_batch_id(batch_id):
        raise DatasetError("非法批次号")
    bdir = _batch_dir(root, batch_id)
    if os.path.isdir(bdir):
        raise DatasetError(f"批次已存在: {batch_id}")

    purge_old_batches(root)
    reviewed_map = rv.load(root)
    captured = _capture_index_rows(root, stems)

    items = []
    for stem in stems:
        rels = _stem_files(root, stem)
        if not rels:
            continue
        for rel in rels.values():
            src = os.path.join(root, rel.replace("/", os.sep))
            dst = os.path.join(bdir, "files", rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
        items.append({"stem": stem, "files": rels,
                      "reviewed": reviewed_map.get(stem)})

    manifest = {
        "batch_id": batch_id,
        "t": int(time.time()),
        "items": items,
        "index_rows": [c for c in captured if c["stem"] in {i["stem"] for i in items}],
    }
    # 没有任何文件可快照（全是 missing）时不落盘：一个纯删除失败的请求
    # 不该在数据集里留下空批次目录。
    if not items:
        return manifest
    os.makedirs(bdir, exist_ok=True)
    with open(os.path.join(bdir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    return manifest


def _insert_index_rows(root: str, captured: list[dict]) -> int:
    """把撤销回来的索引行插回原位置；已有同名行的不重复插入。"""
    path = index_path(root)
    if not captured or not os.path.isfile(path):
        return 0
    try:
        with open(path, encoding="utf-8", newline="") as f:
            rows = index_rows(f.read())
    except OSError:
        return 0

    present = {row[0] for row in rows
               if row and not row[0].startswith("#")}
    inserted = 0
    for entry in sorted(captured, key=lambda c: int(c.get("pos") or 0)):
        stem = entry.get("stem")
        row = entry.get("row")
        if not stem or not row or stem in present:
            continue
        pos = max(0, min(int(entry.get("pos") or 0), len(rows)))
        rows.insert(pos, list(row))
        present.add(stem)
        inserted += 1
    if inserted:
        _write_index(root, rows)
    return inserted


def restore_batch(root: str, batch_id: str) -> dict:
    """把某个批次的副本搬回数据集，并恢复索引行。

    目标位置已有同名文件时跳过该文件并记入 conflicts —— 用户在删除后可能又
    上传了同名图，覆盖它就是拿旧内容盖新内容。只要有冲突就保留快照，便于二次处理。
    """
    if not valid_batch_id(batch_id):
        raise DatasetError("非法批次号")
    bdir = _batch_dir(root, batch_id)
    mpath = os.path.join(bdir, "manifest.json")
    if not os.path.isfile(mpath):
        raise DatasetError("找不到可撤销的批次")
    try:
        with open(mpath, encoding="utf-8") as f:
            manifest = json.load(f)
    except (OSError, ValueError) as e:
        raise DatasetError(f"批次清单损坏: {e}") from e

    restored, conflicts = [], []
    for item in manifest.get("items") or []:
        stem = item.get("stem")
        ok = True
        for rel in (item.get("files") or {}).values():
            src = os.path.join(bdir, "files", rel.replace("/", os.sep))
            dst = os.path.join(root, rel.replace("/", os.sep))
            if not os.path.isfile(src):
                conflicts.append({"stem": stem, "path": rel, "error": "快照文件缺失"})
                ok = False
                continue
            if os.path.exists(dst):
                conflicts.append({"stem": stem, "path": rel, "error": "目标已存在"})
                ok = False
                continue
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
            except OSError as e:
                conflicts.append({"stem": stem, "path": rel, "error": str(e)})
                ok = False
        if ok:
            restored.append(stem)

    inserted = _insert_index_rows(root, manifest.get("index_rows") or [])
    reviewed = {i["stem"]: i["reviewed"] for i in (manifest.get("items") or [])
                if i.get("stem") in restored and i.get("reviewed") is not None}

    if not conflicts:
        shutil.rmtree(bdir, ignore_errors=True)
    return {"restored": restored, "conflicts": conflicts,
            "reviewed": reviewed, "index_rows": inserted}
