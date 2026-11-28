"""Baidu Translate client with a disk cache.

Baidu's standard (free) tier allows roughly 1 QPS and bills per character, so a caption
editor that re-translates a whole folder on every page load would burn quota on text that
has not changed. Every translated sentence is therefore cached on disk, keyed by a hash of
(sentence, from, to). Cache hits cost nothing and are instant.

The signature follows Baidu's scheme: MD5(appid + q + salt + secret). Credentials are read
from a JSON file next to this package so they never sit in the frontend.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import re
import time

BAIDU_URL = "https://fanyi-api.baidu.com/api/trans/vip/translate"

# Baidu's documented error codes; the ones worth retrying are separated out.
RETRYABLE = {"54003", "52001", "52002"}
ERROR_MESSAGES = {
    "52000": "成功",
    "52001": "请求超时",
    "52002": "系统错误",
    "52003": "未授权用户，检查 appid 是否正确",
    "54000": "必填参数为空",
    "54001": "签名错误，检查 secret_key",
    "54003": "访问频率受限，请降低请求频率",
    "54004": "账户余额不足",
    "54005": "长query请求频繁，请降低长query的发送频率",
    "58000": "客户端IP非法",
    "58001": "译文语言方向不支持",
    "58002": "服务当前已关闭",
    "90107": "认证未通过或未生效",
}

# Baidu bills per character and rejects very long q in one call.
MAX_Q_LEN = 1800


class BaiduError(Exception):
    """A translation failure with a message meant for the user."""


def config_path(plugin_dir: str) -> str:
    return os.path.join(plugin_dir, "baidu_config.json")


# 只用来抓「明显贴少了」的情况，不当作正确性判据。
# 实测一个可用的凭据是 app_id 17 位 + 密钥 20 位，所以不能写死 16/32：
# 百度没有承诺固定长度，长度的唯一权威判据是真正调一次接口。
BAIDU_ID_MIN_LEN = 8
BAIDU_SECRET_MIN_LEN = 8


def credentials_look_valid(app_id: str, secret_key: str) -> bool:
    """Whether the credentials are non-empty (a necessary but not sufficient check).

    Deliberately does NOT check exact lengths. An earlier version assumed the
    documented 16/32-character sizes; a real working key turned out to be 17 + 20
    characters, so that check only produced false alarms on a perfectly good key.
    Baidu does not guarantee a fixed length, and the only authoritative test is an
    actual API call (see error 52003).
    """
    return bool(app_id and secret_key)




def load_credentials(plugin_dir: str) -> tuple[str, str]:
    path = config_path(plugin_dir)
    if not os.path.isfile(path):
        return "", ""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return "", ""
    return str(data.get("app_id") or "").strip(), str(data.get("secret_key") or "").strip()


def save_credentials(plugin_dir: str, app_id: str, secret_key: str) -> None:
    path = config_path(plugin_dir)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"app_id": app_id.strip(), "secret_key": secret_key.strip()},
                  f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


class TranslationCache:
    """Disk-backed sentence cache.

    One JSON file per dataset root would grow unbounded and get rewritten on every
    translation, so entries go into a single append-only JSONL file keyed by a hash. On
    load the last occurrence of a key wins, which makes rewrites cheap.

    Records are kept whole (key + translation + source + time) rather than as a
    key→string map, because the editor's 译文管理 page lists and edits them. Edits and
    deletions rewrite the file: appending a tombstone would leave the old text on disk,
    and a user who deletes a bad translation reasonably expects it gone.
    """

    def __init__(self, path: str):
        self.path = path
        self._data: dict[str, dict] = {}
        self._lock = asyncio.Lock()
        self._load()

    def _load(self) -> None:
        if not os.path.isfile(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    key = row.get("k")
                    val = row.get("v")
                    if isinstance(key, str) and isinstance(val, str):
                        self._data[key] = {
                            "k": key,
                            "v": val,
                            "s": str(row.get("s") or ""),
                            "t": int(row.get("t") or 0),
                        }
        except OSError:
            pass

    def _rewrite(self) -> None:
        """Replace the file with the in-memory records. Drops duplicates and deletions."""
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                for row in self._data.values():
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
            os.replace(tmp, self.path)
        except OSError:
            try:
                os.path.isfile(tmp) and os.remove(tmp)
            except OSError:
                pass

    @staticmethod
    def key(text: str, from_lang: str, to_lang: str) -> str:
        raw = f"{from_lang}\x00{to_lang}\x00{text}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def get(self, text: str, from_lang: str, to_lang: str) -> str | None:
        row = self._data.get(self.key(text, from_lang, to_lang))
        return row["v"] if row else None

    def _store(self, key: str, translated: str, source: str) -> None:
        self._data[key] = {"k": key, "v": translated, "s": source,
                           "t": int(time.time())}
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(self._data[key], ensure_ascii=False) + "\n")
        except OSError:
            pass

    def put(self, text: str, from_lang: str, to_lang: str, translated: str) -> None:
        self._store(self.key(text, from_lang, to_lang), translated, "")

    def put_source(self, text: str, from_lang: str, to_lang: str,
                   translated: str) -> None:
        """Same as put, but records the source sentence alongside the result.

        The cache is keyed by hash so the mapping is one-way; storing the sentence is
        what lets a reviewer audit what the machine actually translated.
        """
        self._store(self.key(text, from_lang, to_lang), translated, text)

    # -- 译文管理（编辑器「译文管理」页用） ---------------------------------

    def items(self) -> list[dict]:
        """Every record, newest first."""
        rows = list(self._data.values())
        rows.sort(key=lambda r: (-r["t"], r["s"] or r["k"]))
        return rows

    def get_by_key(self, key: str) -> dict | None:
        return self._data.get(key)

    def update(self, key: str, translated: str) -> bool:
        """Replace one translation, keeping the sentence it belongs to."""
        row = self._data.get(key)
        if row is None:
            return False
        self._data[key] = {"k": key, "v": translated,
                           "s": row["s"], "t": int(time.time())}
        self._rewrite()
        return True

    def delete(self, key: str) -> bool:
        if key not in self._data:
            return False
        del self._data[key]
        self._rewrite()
        return True

    def compact(self) -> dict:
        """Collapse duplicate append-log lines into one row per key."""
        before = 0
        try:
            with open(self.path, encoding="utf-8") as f:
                before = sum(1 for line in f if line.strip())
        except OSError:
            pass
        self._rewrite()
        return {"before": before, "after": len(self._data),
                "dropped": max(0, before - len(self._data))}

    async def guard(self) -> None:
        """Free tier allows ~1 QPS; serialise calls instead of getting 54003."""
        async with self._lock:
            await asyncio.sleep(1.0 / 1.2)


async def _call_baidu(client, q: str, app_id: str, secret_key: str,
                      from_lang: str, to_lang: str, retries: int = 2) -> str:
    last_error = ""
    for attempt in range(retries + 1):
        salt = random.randint(32768, 65536)
        sign = hashlib.md5(
            (app_id + q + str(salt) + secret_key).encode("utf-8")
        ).hexdigest()
        payload = {
            "q": q, "from": from_lang, "to": to_lang,
            "appid": app_id, "salt": str(salt), "sign": sign,
        }
        try:
            resp = await client.post(BAIDU_URL, data=payload)
        except Exception as e:  # noqa: BLE001 - network layer, surfaced as BaiduError
            last_error = f"网络错误: {type(e).__name__}"
            if attempt < retries:
                await asyncio.sleep(1 + attempt)
                continue
            raise BaiduError(last_error) from e

        # httpx 用 status_code；早期这里写成 resp.status，会抛 AttributeError
        if resp.status_code != 200:
            last_error = f"HTTP {resp.status_code}"
            if attempt < retries:
                await asyncio.sleep(1 + attempt)
                continue
            raise BaiduError(f"百度返回 HTTP {resp.status_code}")

        # httpx 的 Response.json() 不接受 content_type（那是 requests 的参数），
        # 它直接把 kwargs 转给 json.loads。这里自己解析文本，换成百度返回非 JSON 时
        # 能报出实际内容，而不是一句 JSONDecodeError。
        try:
            data = json.loads(resp.text)
        except ValueError as e:  # noqa: BLE001
            head = (resp.text or "")[:120].replace("\n", " ")
            raise BaiduError(f"百度返回的不是 JSON: {e} | 原始响应: {head}") from e

        if "error_code" in data:
            code = str(data["error_code"])
            msg = ERROR_MESSAGES.get(code, f"未知错误({code})")
            last_error = f"{msg} [错误码 {code}]"
            if code in RETRYABLE and attempt < retries:
                await asyncio.sleep(1 + attempt)
                continue
            raise BaiduError(last_error)

        results = data.get("trans_result") or []
        if not results:
            raise BaiduError("百度返回了空结果")
        return "\n".join(str(item.get("dst", "")) for item in results)

    raise BaiduError(last_error or "翻译失败")


def split_for_api(text: str, limit: int = MAX_Q_LEN) -> list[str]:
    """Split a long sentence on word boundaries so no chunk exceeds Baidu's limit."""
    if len(text) <= limit:
        return [text]
    parts, buf = [], ""
    for word in text.split(" "):
        if buf and len(buf) + 1 + len(word) > limit:
            parts.append(buf)
            buf = word
        else:
            buf = f"{buf} {word}".strip()
    if buf:
        parts.append(buf)
    return parts


async def translate_sentences(sentences: list[str], app_id: str, secret_key: str,
                              cache: TranslationCache, from_lang: str = "en",
                              to_lang: str = "zh", force: bool = False) -> list[dict]:
    """Translate a batch of sentences via Baidu, reusing the cache.

    Returns one record per input sentence: {"text", "translated", "cached", "error"}.
    A failure on one sentence does not abort the batch — the editor shows it inline.

    force=True skips the cache lookup ("重翻"): the old entry is not trusted, and a
    successful call overwrites it so the corrected text sticks next time.

    Cache lookup happens here rather than in the caller so both engines share it: the
    key is (from, to, text) with no engine in it, which is what makes switching engines
    reuse already-paid-for translations instead of redoing them.
    """
    if not sentences:
        return []

    out: list[dict] = [None] * len(sentences)  # type: ignore[list-item]
    pending: list[int] = []

    for i, s in enumerate(sentences):
        hit = None if force else cache.get(s, from_lang, to_lang)
        if hit is not None:
            out[i] = {"text": s, "translated": hit, "cached": True, "error": None}
        else:
            pending.append(i)

    if not pending:
        return out

    if not app_id or not secret_key:
        for i in pending:
            out[i] = {"text": sentences[i], "translated": "",
                      "cached": False,
                      "error": "未配置百度翻译 app_id / secret_key"}
        return out

    import httpx

    # Baidu's domestic API is faster without the system proxy; trust_env=False mirrors
    # what the Prompt-Assistant implementation does, but keeps certificate verification on.
    async with httpx.AsyncClient(trust_env=False, timeout=15.0) as client:
        for i in pending:
            sentence = sentences[i]
            try:
                chunks = split_for_api(sentence)
                translated_parts = []
                for chunk in chunks:
                    await cache.guard()
                    translated_parts.append(
                        await _call_baidu(client, chunk, app_id, secret_key,
                                          from_lang, to_lang)
                    )
                translated = "\n".join(translated_parts)
                cache.put_source(sentence, from_lang, to_lang, translated)
                out[i] = {"text": sentence, "translated": translated,
                          "cached": False, "error": None}
            except BaiduError as e:
                out[i] = {"text": sentence, "translated": "", "cached": False,
                          "error": str(e)}
            except Exception as e:  # noqa: BLE001 - never fail the whole batch
                out[i] = {"text": sentence, "translated": "", "cached": False,
                          "error": f"{type(e).__name__}: {e}"}

    return out


_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")
# 同样的切点，但把分隔符一起捕获出来，供「保存时按原样拼回去」用。
_SEP_SPLIT = re.compile(r"(?<=[.!?])(\s+)")

# Abbreviations whose trailing dot is not a sentence end. Checked against the last word
# before the boundary, lowercased with punctuation stripped.
_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc",
    "e.g", "i.e", "cf", "al", "approx", "fig", "no", "vol", "pp",
}


def split_sentences_with_seps(text: str) -> list[tuple[str, str]]:
    """Split prose into (sentence, separator_after) pairs.

    The separator is the whitespace that followed the sentence in the source, so
    ``"".join(s + sep for s, sep in pairs) == text.strip()`` always holds. The editor
    needs this: it stores sentences as an array and rebuilds the file on save, and a
    plain ``" ".join`` silently flattened every ``\\n\\n`` paragraph break into a space.

    Captions are mostly one-line prose today (0 of 60 sample files contained an internal
    newline), so this hole was invisible — but a flattened paragraph is the kind of
    damage nobody notices until the LoRA trains on it.
    """
    text = text.strip()
    if not text:
        return []

    parts = _SEP_SPLIT.split(text)
    out: list[list[str]] = []
    for k in range(0, len(parts), 2):
        piece = parts[k].strip()
        sep = parts[k + 1] if k + 1 < len(parts) else ""
        if not piece:
            continue

        if out:
            prev = out[-1]
            # The token that the split landed after, e.g. "e.g." -> "e.g"
            tail = prev[0].rsplit(" ", 1)[-1].rstrip(".!?").lower()
            # A single letter ("A.") is an initial, not a sentence end.
            if tail in _ABBREVIATIONS or (len(tail) == 1 and tail.isalpha()):
                # 拼接要沿用原来的分隔符，不能用硬编码的空格——
                # 否则「e.g.」后面跟的是换行时，那次换行就丢了
                prev[0] = f"{prev[0]}{prev[1]}{piece}"
                prev[1] = sep
                continue

        out.append([piece, sep])

    return [(s, sep) for s, sep in out]


def split_sentences(text: str) -> list[str]:
    """Split prose into sentences for the side-by-side view.

    A naive split on [.!?] cuts "e.g." and "Dr." in half, which in a caption reads as a
    fragment and would then get translated as one. Boundaries after a known abbreviation
    are dropped, and the two pieces are re-joined.
    """
    return [s for s, _ in split_sentences_with_seps(text)]


# --------------------------------------------------------------------------- #
# 本地引擎
#
# 与百度共用同一份 TranslationCache、同一个结果结构、同一条「单句失败不中断整批」
# 约定——上层路由不需要知道当前用的是哪个引擎。差异只在「怎么拿到译文」，
# 以及本地引擎有一份进程生命周期（见 localmt.py）。
# --------------------------------------------------------------------------- #

async def _translate_batch(sentences: list[str], call, cache: TranslationCache,
                           from_lang: str = "en", to_lang: str = "zh",
                           force: bool = False) -> list[dict]:
    """先查共享缓存，再把未命中的句子逐句交给 ``call(text, to_lang)``。

    本地引擎与 API 引擎共用这一段：两者只在「怎么拿到译文」上不同。逐句调而不是
    整批一个请求，是为了守「单句失败不中断整批」——整批发时一句出错整批重来。
    阻塞的调用放在线程里，aiohttp 期间继续响应别的请求。
    """
    if not sentences:
        return []

    out: list[dict] = [None] * len(sentences)  # type: ignore[list-item]
    pending: list[int] = []

    for i, s in enumerate(sentences):
        hit = None if force else cache.get(s, from_lang, to_lang)
        if hit is not None:
            out[i] = {"text": s, "translated": hit, "cached": True, "error": None}
        else:
            pending.append(i)

    if not pending:
        return out

    for i in pending:
        sentence = sentences[i]
        try:
            translated = await asyncio.to_thread(call, sentence, to_lang)
        except Exception as e:  # noqa: BLE001 - 单句失败不中断整批
            out[i] = {"text": sentence, "translated": "", "cached": False,
                      "error": str(e) or type(e).__name__}
        else:
            if translated:
                cache.put_source(sentence, from_lang, to_lang, translated)
            out[i] = {"text": sentence, "translated": translated,
                      "cached": False, "error": None}

    return out


async def translate_sentences_local(sentences: list[str], engine,
                                    cache: TranslationCache, from_lang: str = "en",
                                    to_lang: str = "zh", force: bool = False) -> list[dict]:
    """Translate a batch with the local model, reusing the same cache as Baidu.

    `engine` is a localmt.LocalMT (or any object with .translate(text, to_lang)).
    """
    return await _translate_batch(sentences, engine.translate, cache,
                                  from_lang, to_lang, force)


async def translate_sentences_api(sentences: list[str], call, cache: TranslationCache,
                                  from_lang: str = "en", to_lang: str = "zh",
                                  force: bool = False) -> list[dict]:
    """Translate a batch through the OpenAI-compatible engine, same cache as Baidu.

    `call` is ``openai_client.translate`` already bound to the configured connection:
    ``call(text, to_lang) -> str``, raising on failure. See openai_client.py.
    """
    return await _translate_batch(sentences, call, cache, from_lang, to_lang, force)
