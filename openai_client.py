"""OpenAI Chat Completions 兼容客户端：翻译引擎「API」与重新描述后端「API」共用的出口。

直连 OpenAI 和各类兼容网关是同一件事，只差接口地址。这里只有三个东西：

- ``chat()``            发一次 Chat Completions 请求，返回回复正文（已去思考段）
- ``translate()``       在 chat() 上包一层翻译提示词，给 translate.py 用
- ``load_api_key()`` / ``save_api_key()``
                        API Key 的唯一读写口。Key 单独存 runtime/openai_config.json，
                        和百度凭据同一模式（见 AGENTS.md §5.2）

**为什么是同步函数**：两个调用方都已经在线程里（本地引擎与重新描述子进程走
``asyncio.to_thread`` / 独立进程），同步 httpx.Client 最简单，也不用 在 aiohttp
事件循环里再混一套异步客户端。

**为什么单独一个模块**：``recaption.py`` 是 ``python -I`` 子进程，不 import
``routes``；协议调用放在这里，两边都能用，测试也只需打桩这一个出口——
真实请求是真实计费。

错误文本的硬约束：绝不包含 API Key。httpx 的异常字符串可能带请求头，所以
所有异常都被转成「类型名 + 归一化后的 URL」，响应体截断前先把 Key 替换掉。
"""

from __future__ import annotations

import json
import os
import re

import httpx

DEFAULT_TIMEOUT = 300

# 重新描述子进程（recaption.py，`python -I`）的 API 连接参数由父进程经环境变量传入。
# 走环境变量而不是命令行参数：命令行在任务管理器 / ps 里对同用户可见，Key 不该
# 出现在那里；也不让子进程自己读 runtime/ 下的文件——路径知识留在 routes 一处。
ENV_API_KEY = "CAPTION_OPENAI_API_KEY"
ENV_API_BASE_URL = "CAPTION_OPENAI_BASE_URL"
ENV_API_MODEL = "CAPTION_OPENAI_MODEL"
ENV_API_TIMEOUT = "CAPTION_OPENAI_TIMEOUT"


def child_env(runtime_dir: str, cfg: dict, *, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """给 recaption.py 子进程用的环境：在当前环境上追加四个连接变量。"""
    return {**os.environ,
            ENV_API_KEY: load_api_key(runtime_dir),
            ENV_API_BASE_URL: normalize_base_url(cfg.get("openai_base_url")),
            ENV_API_MODEL: str(cfg.get("recaption_model") or "").strip(),
            ENV_API_TIMEOUT: str(timeout)}
# 错误说明里最多带多少字符的服务端响应体：够认出 "invalid model" 这类原因，
# 又不至于把整页 HTML 网关错误塞进一句红字。
_BODY_SNIPPET = 200

_THINK_BLOCK = re.compile(r"<think>.*?(?:</think>|$)", re.S | re.I)

# 语言代码 → 提示词里的语言名。没列到的直接把代码交给模型（"ja" 这类它认识）。
_LANG_NAMES = {"zh": "Chinese", "en": "English", "ja": "Japanese", "ko": "Korean",
               "fr": "French", "de": "German", "es": "Spanish", "ru": "Russian"}

TRANSLATE_SYSTEM = ("You are a translator. Translate the user's text into {lang}. "
                    "Output only the translation: no explanations, no quotes, "
                    "no notes, no original text. Keep line breaks as they are.")


class OpenAIError(Exception):
    """A failure with a message meant for the user. Never contains the API key."""


# --------------------------------------------------------------------------- #
# API Key 存取
# --------------------------------------------------------------------------- #

def key_path(runtime_dir: str) -> str:
    return os.path.join(runtime_dir, "openai_config.json")


def load_api_key(runtime_dir: str) -> str:
    """读失败降级为空：辅助文件坏了不该让编辑器打不开（同 history.scan_overview）。"""
    path = key_path(runtime_dir)
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("api_key") or "").strip()


def save_api_key(runtime_dir: str, api_key: str) -> None:
    """写失败必须抛：写不进磁盘却让界面显示已配置，重开就丢——那是静默失败。"""
    path = key_path(runtime_dir)
    os.makedirs(runtime_dir, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"api_key": api_key.strip()}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# --------------------------------------------------------------------------- #
# 请求
# --------------------------------------------------------------------------- #

def normalize_base_url(base_url: str) -> str:
    """去首尾空白与末尾斜杠。

    不自动补 /v1：有的网关自己把 /chat/completions 路由在根下，补了会 404；
    用户填错时错误说明里带最终 URL（不含 Key），一眼能看出来。
    """
    return str(base_url or "").strip().rstrip("/")


def endpoint(base_url: str) -> str:
    return normalize_base_url(base_url) + "/chat/completions"


def strip_think(text: str) -> str:
    """去掉 <think>…</think>（含没闭合的），只留正文。"""
    return _THINK_BLOCK.sub("", text or "").strip()


def _content_text(content) -> str:
    """choices[0].message.content 可能是字符串，也可能是分段数组。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "") for part in content if isinstance(part, dict))
    return ""


def _status_hint(status: int) -> str:
    if status in (401, 403):
        return "鉴权失败，请检查 API Key"
    if status == 429:
        return "请求过于频繁或额度已用完"
    if status == 404:
        return "接口地址不存在，请检查接口地址与模型名"
    if status >= 500:
        return "服务端出错"
    return "请求被拒绝"


def _snippet(body: str, api_key: str) -> str:
    body = (body or "").strip()
    if api_key:
        body = body.replace(api_key, "***")
    body = " ".join(body.split())
    return body[:_BODY_SNIPPET]


def chat(messages: list, *, base_url: str, api_key: str, model: str,
         timeout: float = DEFAULT_TIMEOUT) -> str:
    """发一次 Chat Completions，返回去掉思考段的正文。

    ``messages`` 原样发给服务端（翻译是纯文本，重新描述是 OpenAI 视觉消息）。
    任何失败都抛 OpenAIError，文本可直接显示给用户。
    """
    url = endpoint(base_url)
    payload = {"model": model, "messages": messages}
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, json=payload,
                               headers={"Authorization": f"Bearer {api_key}"})
    except httpx.TimeoutException:
        # 不用 int()：小于 1 秒的超时会显示成「超过 0 秒」。
        raise OpenAIError(
            f"API 请求超时（超过 {timeout:g} 秒）：{url}") from None
    except httpx.HTTPError as e:
        # 不带 e：httpx 的异常文本可能含请求头。
        raise OpenAIError(f"连接接口失败（{type(e).__name__}）：{url}") from None
    except OSError as e:
        raise OpenAIError(f"连接接口失败（{type(e).__name__}）：{url}") from None

    if resp.status_code != 200:
        raise OpenAIError(
            f"API 返回 HTTP {resp.status_code}：{_status_hint(resp.status_code)}"
            f"（{_snippet(resp.text, api_key)}）")

    try:
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise OpenAIError(
            "API 返回的内容不是预期的 Chat Completions 结构"
            f"（{_snippet(resp.text, api_key)}）") from None

    text = strip_think(_content_text(content))
    if not text:
        raise OpenAIError("API 返回了空文本")
    return text


def lang_name(code: str) -> str:
    code = str(code or "").strip().lower()
    base = code.split("-")[0] if code else ""
    return _LANG_NAMES.get(base) or (code or "the target language")


def translate(text: str, to_lang: str, *, base_url: str, api_key: str, model: str,
              timeout: float = DEFAULT_TIMEOUT) -> str:
    """翻一句。签名与本地引擎的 ``.translate(text, to_lang)`` 对齐。"""
    return chat(
        [{"role": "system", "content": TRANSLATE_SYSTEM.format(lang=lang_name(to_lang))},
         {"role": "user", "content": text}],
        base_url=base_url, api_key=api_key, model=model, timeout=timeout)


def vision_message(prompt: str, prompt_system: str, image_jpeg: bytes) -> list:
    """重新描述用的消息：system + 一条带图的用户消息（data URL）。"""
    import base64
    b64 = base64.b64encode(image_jpeg).decode("ascii")
    return [
        {"role": "system", "content": prompt_system},
        {"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url",
             "image_url": {"url": "data:image/jpeg;base64," + b64}},
        ]},
    ]
