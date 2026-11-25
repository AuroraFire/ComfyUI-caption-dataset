"""Global favorite replacement words for the caption editor.

Favorites deliberately do not belong to a dataset: the same word or phrase is useful
when correcting different caption folders. Storage is one small JSON file next to the
editor config, not inside the user's dataset.

The display text keeps the exact punctuation and internal spacing the user selected.
Only the comparison key folds case and repeated whitespace, so duplicate favorites
cannot overwrite the first saved form.

Each favorite also carries a Chinese gloss. The English text is what gets inserted into
the caption; the gloss is there so the list can be read and searched in Chinese. It is
resolved once at save time (Danbooru dictionary first, machine translation second) and
then stored, so a saved favorite never needs another lookup to display.
"""

from __future__ import annotations

import json
import os
import threading
import time

MAX_TEXT = 500
MAX_ZH = 200
MAX_ITEMS = 2000

_LOCK = threading.RLock()


def display_text(text: str) -> str:
    """Text as it will be inserted: trim the edges, keep everything inside."""
    return str(text or "").strip()


def display_zh(text: str) -> str:
    """Chinese gloss, single line and capped so it cannot blow up the list."""
    return " ".join(str(text or "").split())[:MAX_ZH]


def key(text: str) -> str:
    """Comparison key: case-folded and whitespace-normalized, punctuation kept."""
    return " ".join(display_text(text).split()).lower()


def _public(item: dict) -> dict:
    return {
        "text": item["text"],
        "zh": item.get("zh") or "",
        "key": key(item["text"]),
        "created": int(item.get("created") or 0),
        "last_used": int(item.get("last_used") or 0),
        "uses": int(item.get("uses") or 0),
    }


def _load(path: str) -> list[dict]:
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return []

    raw = data.get("items") if isinstance(data, dict) else data
    if not isinstance(raw, list):
        return []

    items = []
    seen = set()
    for row in raw:
        if not isinstance(row, dict):
            continue
        text = display_text(row.get("text"))
        k = key(text)
        if not k or k in seen:
            continue
        seen.add(k)
        items.append({
            "text": text,
            # 老文件没有 zh 字段：按空处理，下次「补中文」时会补上
            "zh": display_zh(row.get("zh")),
            "created": int(row.get("created") or 0),
            "last_used": int(row.get("last_used") or 0),
            "uses": int(row.get("uses") or 0),
        })
    return items


def _save(path: str, items: list[dict]) -> None:
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "items": items}, f,
                      ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError:
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def _sorted(items: list[dict]) -> list[dict]:
    return sorted(
        items,
        key=lambda row: (int(row.get("last_used") or 0),
                         int(row.get("created") or 0),
                         row.get("text", "").lower()),
        reverse=True,
    )


def list_items(path: str) -> list[dict]:
    """All favorites, most recently used first."""
    with _LOCK:
        return [_public(row) for row in _sorted(_load(path))]


def add(path: str, text: str, zh: str = "",
        when: int | None = None) -> tuple[dict, bool]:
    """Add a favorite, or return the existing one when the key already exists.

    The first saved display text wins. A later duplicate only proves the user
    selected the same word again; rewriting its spacing would make insertion
    less predictable.

    The Chinese gloss is different: an older row may have been saved before
    glosses existed, so a duplicate carrying a gloss fills that gap in place.
    The display text is still never rewritten.
    """
    exact = display_text(text)
    k = key(exact)
    if not k:
        raise ValueError("收藏内容不能为空")
    if len(exact) > MAX_TEXT:
        raise ValueError(f"收藏内容不能超过 {MAX_TEXT} 个字符")
    gloss = display_zh(zh)

    now = int(when if when is not None else time.time())
    with _LOCK:
        items = _load(path)
        for row in items:
            if key(row["text"]) == k:
                if gloss and not row.get("zh"):
                    row["zh"] = gloss
                    _save(path, _sorted(items))
                return _public(row), False

        row = {"text": exact, "zh": gloss, "created": now,
               "last_used": now, "uses": 0}
        items = _sorted(items + [row])[:MAX_ITEMS]
        _save(path, items)
        return _public(row), True


def fill_gloss(path: str, text: str, zh: str) -> dict | None:
    """Attach a Chinese gloss to an existing favorite that has none.

    Returns the updated item, or None when the favorite is missing or already has
    a gloss. A non-empty existing gloss is never overwritten: the user may have
    seen and accepted it, and a later automatic lookup must not silently change it.
    """
    gloss = display_zh(zh)
    k = key(text)
    if not k or not gloss:
        return None
    with _LOCK:
        items = _load(path)
        hit = None
        for row in items:
            if key(row["text"]) == k:
                if row.get("zh"):
                    return None
                row["zh"] = gloss
                hit = row
                break
        if hit is None:
            return None
        _save(path, _sorted(items))
        return _public(hit)


def remove(path: str, text: str) -> int:
    """Remove every row with the same comparison key. Returns the count removed."""
    k = key(text)
    if not k:
        return 0
    with _LOCK:
        items = _load(path)
        kept = [row for row in items if key(row["text"]) != k]
        removed = len(items) - len(kept)
        if removed:
            _save(path, kept)
        return removed


def touch(path: str, text: str, when: int | None = None) -> dict | None:
    """Mark a favorite as used without changing its saved display text."""
    k = key(text)
    if not k:
        return None
    now = int(when if when is not None else time.time())
    with _LOCK:
        items = _load(path)
        hit = None
        for row in items:
            if key(row["text"]) == k:
                row["last_used"] = now
                row["uses"] = int(row.get("uses") or 0) + 1
                hit = row
                break
        if hit is None:
            return None
        _save(path, _sorted(items))
        return _public(hit)
