"""Line-level diff for the caption version viewer.

Kept in Python and served over the API instead of implemented in the browser for one
reason: there is exactly one diff implementation to test. A JS copy would mean two
places to fix when the output looks wrong, and the browser copy would be the one nobody
has tests for.

The algorithm is a plain LCS over lines. Captions are small (a few hundred characters,
typically 1–10 lines after splitting on paragraph breaks), so the O(n·m) table is
irrelevant — and unlike a Myers diff it is short enough to read and verify.
"""

from __future__ import annotations

import re

# A line-level diff on a single-line caption degenerates into "everything changed",
# which is useless when the edit was one word. Any side longer than this is re-split on
# sentence boundaries before diffing.
MAX_LINE_CHARS = 400


def _lines(text: str) -> list[str]:
    """Split for diffing: paragraphs first, then sentences if still too coarse."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return []
    lines = [ln for ln in text.split("\n")]
    # 单行且很长 → 按句号再切一层，否则「改了一个词」会显示成整段替换
    if len(lines) == 1 and len(lines[0]) > MAX_LINE_CHARS:
        lines = _split_sentences_keep(lines[0])
    return lines


def _split_sentences_keep(line: str) -> list[str]:
    """Split after sentence punctuation, keeping the punctuation with its sentence."""
    out, buf = [], ""
    for ch in line:
        buf += ch
        if ch in ".!?":
            out.append(buf)
            buf = ""
    if buf:
        out.append(buf)
    return [s.strip() for s in out if s.strip()]


def _lcs_matrix(a: list[str], b: list[str]) -> list[list[int]]:
    """Lengths of longest common subsequences of every prefix pair."""
    n, m = len(a), len(b)
    # table[i][j] = LCS length of a[:i] and b[:j]
    table = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        row = table[i]
        below = table[i + 1]
        ai = a[i]
        for j in range(m - 1, -1, -1):
            if ai == b[j]:
                row[j] = below[j + 1] + 1
            else:
                row[j] = below[j] if below[j] >= row[j + 1] else row[j + 1]
    return table


def diff_lines(old: str, new: str) -> dict:
    """Compute a side-by-side line diff.

    Returns {"rows": [...], "stats": {...}} where each row is one of

        {"op": "equal",  "old": "<line>", "new": "<line>", "old_no": N, "new_no": N}
        {"op": "delete", "old": "<line>", "new": "",       "old_no": N, "new_no": None}
        {"op": "insert", "old": "",       "new": "<line>", "old_no": None, "new_no": N}
        {"op": "replace","old": "<line>", "new": "<line>", "old_no": N, "new_no": N}

    A delete+insert pair at the same position is emitted as one "replace" row so the
    viewer can put them on the same visual line — otherwise a one-word edit pushes every
    following line out of alignment.
    """
    a, b = _lines(old), _lines(new)
    table = _lcs_matrix(a, b)

    rows: list[dict] = []
    i = j = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            rows.append({"op": "equal", "old": a[i], "new": b[j],
                         "old_no": i + 1, "new_no": j + 1})
            i += 1
            j += 1
        elif table[i + 1][j] >= table[i][j + 1]:
            rows.append({"op": "delete", "old": a[i], "new": "",
                         "old_no": i + 1, "new_no": None})
            i += 1
        else:
            rows.append({"op": "insert", "old": "", "new": b[j],
                         "old_no": None, "new_no": j + 1})
            j += 1
    while i < len(a):
        rows.append({"op": "delete", "old": a[i], "new": "",
                     "old_no": i + 1, "new_no": None})
        i += 1
    while j < len(b):
        rows.append({"op": "insert", "old": "", "new": b[j],
                     "old_no": None, "new_no": j + 1})
        j += 1

    rows = _pair_replacements(rows)

    # identical 要按归一化后的换行判断：CRLF 和 LF 是同一个内容的两种编码，
    # 拿原始字符串比会把「没改过」报成「有改动」。
    def _norm(s: str) -> str:
        return (s or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    return {
        "rows": rows,
        "stats": {
            "added": sum(1 for r in rows if r["op"] == "insert"),
            "removed": sum(1 for r in rows if r["op"] == "delete"),
            "changed": sum(1 for r in rows if r["op"] == "replace"),
            "same": sum(1 for r in rows if r["op"] == "equal"),
        },
        "identical": _norm(old) == _norm(new),
    }


def _pair_replacements(rows: list[dict]) -> list[dict]:
    """Merge adjacent delete/insert runs into replace rows, one pair at a time.

    LCS emits "delete a, insert b" for a changed line. Left as two rows they read as
    "a line vanished, an unrelated line appeared"; paired up, the viewer can show them
    on one row and the reader sees the actual edit.
    """
    out: list[dict] = []
    k = 0
    while k < len(rows):
        if rows[k]["op"] != "delete":
            out.append(rows[k])
            k += 1
            continue

        # 收集一段连续的 delete
        dels = []
        while k < len(rows) and rows[k]["op"] == "delete":
            dels.append(rows[k])
            k += 1
        # 紧跟的一段连续 insert
        ins = []
        while k < len(rows) and rows[k]["op"] == "insert":
            ins.append(rows[k])
            k += 1

        # 成对的合成 replace，多出来的原样保留
        for idx in range(max(len(dels), len(ins))):
            d = dels[idx] if idx < len(dels) else None
            n = ins[idx] if idx < len(ins) else None
            if d and n:
                left_parts, right_parts = word_diff(d["old"], n["new"])
                out.append({"op": "replace", "old": d["old"], "new": n["new"],
                            "old_no": d["old_no"], "new_no": n["new_no"],
                            # 词级标注：整行替换时告诉前端「具体哪个词变了」，
                            # 否则读的人得自己逐字比对
                            "old_parts": left_parts,
                            "new_parts": right_parts})
            elif d:
                out.append(d)
            else:
                out.append(n)
    return out


# 词级 diff 只用于给「整行替换」加重点标记，不单独成行。
_WORD_SPLIT = re.compile(r"([A-Za-z0-9'’\-]+)")


def word_diff(old: str, new: str) -> tuple[list[dict], list[dict]]:
    """Split a replaced line into segments, marking which parts actually differ.

    Returns two parallel lists of {"text", "same"} — one for each side. The viewer
    renders ``same=False`` segments with the highlight, so a one-word edit inside a
    300-character caption reads as one highlighted word instead of a fully red line.

    Tokenisation mirrors editor/app.js's WORD_SPLIT so punctuation and spacing land on
    the same side they came from; joining all segments reproduces the input exactly.
    """
    a = _WORD_SPLIT.split(old or "")
    b = _WORD_SPLIT.split(new or "")

    # 在这些小块上再跑一次 LCS，但只保留同一性判断
    table = _lcs_matrix(a, b)
    i = j = 0
    left: list[dict] = []
    right: list[dict] = []

    def push(bucket: list[dict], text: str, same: bool) -> None:
        if not text:
            return
        # 相邻同类合并，避免把 "kambo" 拆成 k/a/m/b/o 五个小片
        if bucket and bucket[-1]["same"] is same:
            bucket[-1]["text"] += text
        else:
            bucket.append({"text": text, "same": same})

    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            push(left, a[i], True)
            push(right, b[j], True)
            i += 1
            j += 1
        elif table[i + 1][j] >= table[i][j + 1]:
            push(left, a[i], False)
            i += 1
        else:
            push(right, b[j], False)
            j += 1
    while i < len(a):
        push(left, a[i], False)
        i += 1
    while j < len(b):
        push(right, b[j], False)
        j += 1

    # 空片段会让前端渲染出多余的高亮块，过滤掉
    left = [p for p in left if p["text"]]
    right = [p for p in right if p["text"]]
    return left, right
