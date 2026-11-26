"""Per-caption save history.

Why a separate module instead of reusing the translation cache pattern: the editor needs
to show *what a caption looked like before*, and the only record it had was a single
`.bak` written once on first overwrite. That is enough to answer "what did this file
originally say", but not "what did I change an hour ago" — and a confirm() dialog with no
diff is not a review, it's a dare.

Layout, deliberately inside the dataset so history travels with a copied dataset:

    <dataset>/.caption_history/<stem>.jsonl

One JSON object per line, append-only, newest last:

    {"t": 1794724990, "sha": "a1b2c3d4", "n": 21, "text": "...full caption..."}

Records keep the full text rather than a diff. Captions are a few hundred bytes
(kambo_v2 averages 351 B/file); storing full text makes both sides of a comparison a
direct read and removes any chance of a corrupted delta chain. Diffing happens at display
time, where it is cheap and can be thrown away.

Trimming keeps the newest `MAX_ENTRIES` records. The file is rewritten only when
trimming actually removes something, so the common path stays a single append.
"""

from __future__ import annotations

import hashlib
import json
import os
import time

# 每个字幕保留的记录条数上限。
# 60 张图 × 50 条 × ~350B ≈ 1MB，可以接受；再多对回溯没有实际帮助。
MAX_ENTRIES = 50

HISTORY_DIRNAME = ".caption_history"


def history_dir(root: str) -> str:
    """Where a dataset's history lives. Created on first use."""
    d = os.path.join(os.path.abspath(root), HISTORY_DIRNAME)
    os.makedirs(d, exist_ok=True)
    return d


def history_path(root: str, stem: str) -> str:
    """One JSONL file per caption stem.

    `stem` comes from a directory listing upstream, but this function is also reachable
    from a request. Everything except the final component is dropped and the name is
    reduced to a safe subset, so a stem like ``../../etc/passwd`` cannot walk out of the
    history directory.
    """
    safe = _safe_stem(stem)
    return os.path.join(history_dir(root), safe + ".jsonl")


def _safe_stem(stem: str) -> str:
    # os.path.basename 挡掉路径分隔符；剩下的再挡 Windows 保留字符和保留名。
    base = os.path.basename(str(stem or ""))
    out = "".join(ch for ch in base if ch not in '\\/:*?"<>|' and ord(ch) >= 32)
    out = out.strip(" .")
    if not out or out in {"CON", "PRN", "AUX", "NUL"} or out.upper().startswith("COM"):
        out = "caption"
    return out


def text_sha(text: str) -> str:
    """Short stable hash for "is this the same content" checks."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def load(root: str, stem: str) -> list[dict]:
    """Every recorded version, oldest first.

    A malformed line is skipped rather than raising: one bad record must not hide the
    rest of a file's history.

    Each row also gets a `uid` that is unique within the file. `sha` identifies the
    *content* and legitimately repeats — rolling back to an old version appends that
    exact text again, so the same sha can appear twice. Anything that needs to address
    one specific timeline entry (selection, "roll back to this one") must use `uid`,
    because picking by sha silently resolves to whichever duplicate comes first.
    """
    path = history_path(root, stem)
    if not os.path.isfile(path):
        return []
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line_no, line in enumerate(f):
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                text = row.get("text")
                if not isinstance(text, str):
                    continue
                sha = str(row.get("sha") or text_sha(text))
                out.append({
                    "t": int(row.get("t") or 0),
                    "sha": sha,
                    "uid": f"{sha}-{line_no}",
                    "n": int(row.get("n") or len(text.split())),
                    "text": text,
                })
    except OSError:
        return []
    return out


def append(root: str, stem: str, text: str, when: int | None = None) -> dict | None:
    """Record one version. Returns the row, or None when nothing was written.

    Two cases deliberately write nothing:
      * the incoming text hashes the same as the newest record — saving twice without
        editing should not create noise in the timeline;
      * the text is empty — a blank caption is a deletion, not a version worth keeping.
    """
    text = (text or "").strip()
    if not text:
        return None

    sha = text_sha(text)
    rows = load(root, stem)
    if rows and rows[-1]["sha"] == sha:
        return None

    row = {
        "t": int(when if when is not None else time.time()),
        "sha": sha,
        "n": len(text.split()),
        "text": text,
    }
    path = history_path(root, stem)
    try:
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        return None

    # 只有真的超限才重写整个文件。常见路径保持「一次追加」。
    if len(rows) + 1 > MAX_ENTRIES:
        kept = (rows + [row])[-MAX_ENTRIES:]
        _rewrite(path, kept)
    return row


def _rewrite(path: str, rows: list[dict]) -> None:
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    except OSError:
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except OSError:
            pass


def clear(root: str, stem: str) -> int:
    """Drop a caption's whole history. Returns how many records went away."""
    rows = load(root, stem)
    path = history_path(root, stem)
    try:
        if os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass
    return len(rows)


def bak_version(root: str, stem: str) -> dict | None:
    """The original text from `<stem>.txt.bak`, as a timeline entry.

    It is not stored in the JSONL because it predates the history feature and already
    exists on disk. Presenting it as the oldest node keeps "I want the very first
    version" reachable from the same UI as everything else.
    """
    path = os.path.join(os.path.abspath(root), os.path.basename(stem) + ".txt.bak")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read().strip()
        if not text:
            return None
        st = os.stat(path)
    except OSError:
        return None
    return {
        "t": int(st.st_mtime),
        "sha": text_sha(text),
        "uid": "bak",
        "n": len(text.split()),
        "text": text,
        "kind": "bak",
    }


def scan_overview(root: str) -> list[dict]:
    """Per-file change summary across a dataset, newest first.

    Deliberately NOT a reuse of `load()`: that returns every record's full `text` plus a
    computed `uid`. An overview only needs "when was this file last touched and how many
    times" — reading 500 files × 50 full captions to answer that is pure waste, and the
    dataset that motivates this feature is exactly the one big enough to notice.

    Each row is {"stem", "last_t", "count"}. Memory is O(1) per file: records are parsed
    one line at a time and only two scalars are kept.

    Never creates the history directory. A read-only query must not leave a
    `.caption_history/` behind in a dataset the user merely opened.
    """
    base = os.path.join(os.path.abspath(root), HISTORY_DIRNAME)
    if not os.path.isdir(base):
        return []

    out: list[dict] = []
    try:
        names = os.listdir(base)
    except OSError:
        return []

    for name in names:
        if not name.endswith(".jsonl"):
            continue
        full = os.path.join(base, name)
        if not os.path.isfile(full):
            continue

        stem = name[: -len(".jsonl")]
        last_t = 0
        count = 0
        try:
            with open(full, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        # 一行坏掉不代表整个文件坏掉，也不能拖累其他文件
                        continue
                    if not isinstance(row, dict):
                        continue
                    # 只需要时间和条数；正文留在磁盘上，谁要看谁再按 stem 去 load()
                    t = row.get("t")
                    if isinstance(t, (int, float)) and t > last_t:
                        last_t = int(t)
                    count += 1
        except OSError:
            continue

        if count == 0:
            continue
        out.append({"stem": stem, "last_t": last_t, "count": count})

    # 时间倒序；同一秒内的按 stem 升序，保证重复请求结果一致
    out.sort(key=lambda r: (-r["last_t"], r["stem"]))
    return out
