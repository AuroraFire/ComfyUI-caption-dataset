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
(a few hundred bytes per file); storing full text makes both sides of a comparison a
direct read and removes any chance of a corrupted delta chain. Diffing happens at display
time, where it is cheap and can be thrown away.

Trimming keeps the newest `MAX_ENTRIES` records. The file is rewritten only when
trimming actually removes something, so the common path stays a single append.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time

# 每个字幕保留的记录条数上限。
# 60 张图 × 50 条 × ~350B ≈ 1MB，可以接受；再多对回溯没有实际帮助。
MAX_ENTRIES = 50

HISTORY_DIRNAME = ".caption_history"

# 备份（首次覆盖前的原文）放这里，不再和字幕并排在数据集根目录。
# 点开头：训练脚本按 *.txt 扫不到，数据集根目录交出去时也是干净的。
BAK_DIRNAME = ".caption_bak"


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


def find_history(root: str, stem: str) -> str | None:
    """已存在的历史文件路径；不存在返回 None。

    与 history_path 分开：那个会 makedirs（写入路径），这个只 stat。
    删除/快照这类「先看看有没有」的流程不能用前者，否则给一个没有历史的
    条目删一次就会凭空造出 `.caption_history/`。
    """
    safe = _safe_stem(stem)
    p = os.path.join(os.path.abspath(root), HISTORY_DIRNAME, safe + ".jsonl")
    return p if os.path.isfile(p) else None


# Windows 保留设备名。COM1–COM9 / LPT1–LPT9 才算保留，裸 COM/LPT 也算。
# 判据放在这里（低层、不依赖别的模块），datasets.py 反过来引用它。
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", "COM", "LPT"}
_RESERVED_PREFIXED = re.compile(r"^(COM|LPT)[1-9]$", re.IGNORECASE)


def is_reserved_name(stem: str) -> bool:
    """stem 是否是 Windows 保留设备名。

    只认精确的 COM/CON/NUL… 与 COM1–COM9/LPT1–LPT9。**不要**写成
    startswith("COM")——`ComfyUI_temp_ab12_00001_` 这种 ComfyUI 临时导出名
    会被整批误判成保留名（实测踩过：一上传就报"系统保留名"）。
    """
    up = str(stem or "").strip(" .").upper()
    return up in _RESERVED_NAMES or bool(_RESERVED_PREFIXED.match(up))


def _safe_stem(stem: str) -> str:
    # os.path.basename 挡掉路径分隔符；剩下的再挡 Windows 保留字符和保留名。
    base = os.path.basename(str(stem or ""))
    out = "".join(ch for ch in base if ch not in '\\/:*?"<>|' and ord(ch) >= 32)
    out = out.strip(" .")
    if not out or is_reserved_name(out):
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


def bak_dir(root: str, create: bool = False) -> str:
    """Where backups live: `<dataset>/.caption_bak/`.

    Inside the dataset (so a copied dataset carries its backups) but in a dot-prefixed
    subdirectory, so a training script globbing `*.txt` never picks them up and the
    dataset root stays clean enough to hand off as-is.

    `create=False` by default: a read-only lookup must not leave a directory behind.
    """
    d = os.path.join(os.path.abspath(root), BAK_DIRNAME)
    if create:
        os.makedirs(d, exist_ok=True)
    return d


def bak_path(root: str, stem: str) -> str:
    """Canonical location of one backup (may not exist yet)."""
    return os.path.join(bak_dir(root), _safe_stem(stem) + ".txt.bak")


def legacy_bak_path(root: str, stem: str) -> str:
    """Where backups used to live, before they moved into `.caption_bak/`.

    Kept so datasets prepared by an older version still restore correctly even if the
    migration has not run yet.
    """
    return os.path.join(os.path.abspath(root), os.path.basename(stem) + ".txt.bak")


def find_bak(root: str, stem: str) -> str | None:
    """Absolute path of the existing backup, new location first, then the old one.

    Returns None when neither exists. Two stats is the price of keeping old datasets
    working; both hit the OS cache and cost nothing measurable next to a caption read.
    """
    new = bak_path(root, stem)
    if os.path.isfile(new):
        return new
    old = legacy_bak_path(root, stem)
    if os.path.isfile(old):
        return old
    return None


def migrate_baks(root: str) -> int:
    """Move legacy root-level `*.txt.bak` files into `.caption_bak/`. Idempotent.

    Called lazily from the paths that actually touch backups rather than at startup:
    a user's config may list several datasets, and scanning them all on boot would slow
    startup and could hit offline drives for no benefit.

    Never overwrites an existing backup — two copies can legitimately differ (the user
    may have bounced between versions), and silently dropping one is worse than leaving
    the old file where it is. Never touches anything but `*.txt.bak` at the dataset root.

    Returns how many files were moved. Errors are swallowed on purpose: a failed cleanup
    must not break the save/list/restore that triggered it.
    """
    root_abs = os.path.abspath(root)
    try:
        names = os.listdir(root_abs)
    except OSError:
        return 0

    pending = [n for n in names
               if n.endswith(".txt.bak") and os.path.isfile(os.path.join(root_abs, n))]
    if not pending:
        return 0          # 无遗留文件时不创建空目录

    moved = 0
    for name in pending:
        src = os.path.join(root_abs, name)
        dst = os.path.join(bak_dir(root, create=True), name)
        if os.path.exists(dst):
            continue      # 保留既有那份
        try:
            shutil.move(src, dst)
            moved += 1
        except OSError as e:
            print(f"[caption-dataset] 迁移备份失败 {name}: {e}", file=sys.stderr)
    return moved


def bak_version(root: str, stem: str) -> dict | None:
    """The original text from the backup, as a timeline entry.

    It is not stored in the JSONL because it predates the history feature and already
    exists on disk. Presenting it as the oldest node keeps "I want the very first
    version" reachable from the same UI as everything else.
    """
    path = find_bak(root, stem)
    if path is None:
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
