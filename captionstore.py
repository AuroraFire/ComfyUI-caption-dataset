"""Single-caption store: path, read, save, and sentence/translation envelope.

One caption has four write paths (normal save, history rollback, trigger apply,
trigger remove) and five read paths (caption get, search, history timeline, history
diff, trigger classify). They all crossed the same seam — containment check, the
first-overwrite backup in `.caption_bak/`, atomic tmp+replace, history append, and
splitting the text into sentences with cached translations — so this module owns
that sequence once. The earlier in-routes duplicates each had its own error policy.

The module does not import aiohttp and never reads routes globals: callers pass the
translation cache in (`caption_envelope(text, cache)`), and errors are domain
exceptions that routes maps to HTTP. Backup path knowledge stays in `history.py`.
"""

from __future__ import annotations

import os
import shutil

from . import history as hist
from . import translate as tr


class CaptionError(Exception):
    """A caption operation failed (read error, write error, path escape)."""


class CaptionNotFound(CaptionError):
    """The caption file does not exist."""


class CaptionPathError(CaptionError):
    """The requested caption path escapes the dataset root."""


def contained_path(root: str, *parts: str) -> str:
    """Resolve `parts` under `root`, refusing anything that escapes it.

    `realpath` resolves symlinks as well as `..` so a link inside the dataset that
    points outside cannot be used to reach an arbitrary file (path-safety spec).
    """
    root_abs = os.path.realpath(root)
    target = os.path.realpath(os.path.join(root_abs, *parts))
    if target != root_abs and not target.startswith(root_abs + os.sep):
        raise CaptionPathError("路径越界")
    return target


def caption_path(root: str, stem: str) -> str:
    """Absolute path of `<stem>.txt` inside `root`; raises on escape."""
    return contained_path(root, stem + ".txt")


def read_caption_at(path: str, stem: str = "") -> str:
    """Read a caption already resolved by `caption_path`."""
    if not os.path.isfile(path):
        raise CaptionNotFound(stem)
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as e:
        raise CaptionError(f"读取失败: {e}") from e


def read_caption(root: str, stem: str) -> str:
    """Read the caption text. Missing file and unreadable file are distinct errors."""
    return read_caption_at(caption_path(root, stem), stem)


def caption_envelope(text: str, cache) -> dict:
    """Sentence split + separators + cached translations for one caption.

    `seps` is positional and equal-length to `sentences` (see AGENTS.md §5.1).
    `cache` is a TranslationCache (or anything with `.get(sent, "en", "zh")`).
    """
    sentences = tr.split_sentences(text)
    seps = [sep for _, sep in tr.split_sentences_with_seps(text)]
    translations = []
    for s in sentences:
        hit = cache.get(s, "en", "zh")
        translations.append({"text": hit} if hit is not None else None)
    return {"sentences": sentences, "seps": seps, "translations": translations}


def _ensure_bak(root: str, stem: str, caption_file: str) -> None:
    """Snapshot the caption into `.caption_bak/` before it gets overwritten.

    Only the first overwrite is captured — that backup is the "what did this say
    originally" record and must not be refreshed by later saves. Also migrates any
    legacy root-level `.bak` files first: the moment a user touches a backup is the
    moment the dataset gets tidied.
    """
    if not os.path.isfile(caption_file):
        return
    hist.migrate_baks(root)
    bak = hist.bak_path(root, stem)
    if os.path.isfile(bak):
        return
    try:
        os.makedirs(os.path.dirname(bak), exist_ok=True)
        shutil.copy2(caption_file, bak)
    except OSError:
        pass


def save_caption(root: str, stem: str, text: str) -> str:
    """Backup (first time) + atomic write + history append. Returns the caption path.

    Write failures raise `CaptionError` so batch callers (trigger apply/remove) can
    record a per-stem failure without aborting the rest.
    """
    path = caption_path(root, stem)
    if os.path.isfile(path):
        _ensure_bak(root, stem, path)

    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text.rstrip() + "\n")
        os.replace(tmp, path)
    except OSError as e:
        raise CaptionError(f"写入失败: {e}") from e

    # 内容与上一条相同则不写（history.append 内部判断），
    # 所以「点保存但没改动」不会在时间线里制造噪声。
    # history_path() 会 makedirs，目录创建失败也是 OSError；统一转成 CaptionError，
    # 批量调用方（触发词 apply/remove）才能记 per-stem 失败而不中断整批。
    try:
        hist.append(root, stem, text)
    except OSError as e:
        raise CaptionError(f"写入历史失败: {e}") from e
    return path
