"""HTTP routes for the caption editor.

Mounted on ComfyUI's own aiohttp server, so the editor is just another page at
http://127.0.0.1:8188/caption-editor — no second process to start or forget.

Every path arriving from the browser is resolved inside a dataset root and rejected if it
escapes. The server is loopback-only today, but a path parameter that can be steered
anywhere on disk is the kind of thing that stops being harmless the moment someone adds
`--listen 0.0.0.0`.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import asynccontextmanager

from aiohttp import web

from . import translate as tr
from . import tagdict as td
from . import comfy_client as cc
from . import recaption as rc
from . import history as hist
from . import difftext as dt
from . import favorites as fav
from . import datasets as ds
from . import reviewed as rv
from . import openai_client as oa
from . import semantic as sem
from . import localedit as le
from . import captionstore as cs
from . import imageconvert as ic
from . import similarity as simi
from . import model_catalog as mcat
from . import model_setup as msetup
from .nodes import IMAGE_EXTS

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
# The editor is deliberately NOT under web/: ComfyUI serves every *.js in a pack's
# WEB_DIRECTORY as a canvas extension, so vendored Bootstrap would be injected into the
# ComfyUI frontend and executed there. editor/ is served only by the routes below.
EDITOR_DIR = os.path.join(PLUGIN_DIR, "editor")

# 运行时状态（配置、凭据、翻译缓存、收藏、缩略图）全部收在 runtime/ 下，与源码分开，
# 整个目录都在 .gitignore 里。凭据是明文，绝不能和源码混在同一层被误提交。
RUNTIME_DIR = os.path.join(PLUGIN_DIR, "runtime")
CONFIG_FILE = os.path.join(RUNTIME_DIR, "editor_config.json")
CACHE_FILE = os.path.join(RUNTIME_DIR, "translation_cache.jsonl")
FAVORITES_FILE = os.path.join(RUNTIME_DIR, "favorites.json")
RECAPTION_PROMPTS_FILE = os.path.join(RUNTIME_DIR, "recaption_prompts.json")

# 从包根迁到 runtime/ 的文件与目录名。老安装升级后第一次用到时自动搬过去，
# 不改内容、不覆盖已存在的新文件。见 _migrate_runtime_files()。
_LEGACY_STATE_FILES = (
    "editor_config.json",
    "translation_cache.jsonl",
    "favorites.json",
    "recaption_prompts.json",
    "baidu_config.json",      # 凭据；由 translate.config_path 定位
    "openai_config.json",     # API Key；由 openai_client.key_path 定位
)
_LEGACY_STATE_DIRS = ("thumb_cache",)


def _migrate_runtime_files() -> None:
    """把包根目录下的旧运行时状态搬到 runtime/。幂等，失败只记日志。

    路径知识只在这里一处：别处再写 "editor_config.json" 这类裸文件名就会
    在升级后指向错误的位置。用 shutil.move 而不是 copy，避免根目录留双份。
    """
    os.makedirs(RUNTIME_DIR, exist_ok=True)
    for name in _LEGACY_STATE_FILES:
        src = os.path.join(PLUGIN_DIR, name)
        dst = os.path.join(RUNTIME_DIR, name)
        if os.path.isfile(src) and not os.path.exists(dst):
            try:
                shutil.move(src, dst)
            except OSError as e:  # noqa: BLE001
                print(f"[caption-dataset] 迁移 {name} 到 runtime/ 失败: {e}", flush=True)
    for name in _LEGACY_STATE_DIRS:
        src = os.path.join(PLUGIN_DIR, name)
        dst = os.path.join(RUNTIME_DIR, name)
        if os.path.isdir(src) and not os.path.exists(dst):
            try:
                shutil.move(src, dst)
            except OSError as e:  # noqa: BLE001
                print(f"[caption-dataset] 迁移 {name}/ 到 runtime/ 失败: {e}", flush=True)


ROUTE_PREFIX = "/caption-editor"

_cache: tr.TranslationCache | None = None


def _get_cache() -> tr.TranslationCache:
    global _cache
    if _cache is None:
        _cache = tr.TranslationCache(CACHE_FILE)
    return _cache


# --------------------------------------------------------------------------- #
# 翻译引擎选择
#
# 三个引擎共用 TranslationCache（键是 (from, to, text)，不含引擎），所以切引擎时
# 已经译过的句子不会重做。选择存在 editor_config.json 里，每次请求现读 ——
# 改完不需要重启 ComfyUI，和 recaption 提示词覆盖同一套思路。
# --------------------------------------------------------------------------- #

# 默认模型放在 ComfyUI 根目录的 models/LLM/ 下，推导方式和 recaption.py 的
# _models_dir() 一致。用户可在设置页改成任意路径；这里不写死任何人的本机路径。
DEFAULT_LOCALMT_MODEL = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "models", "LLM", "Hy-MT3-7B-Q4_K_M.gguf")
VALID_ENGINES = ("baidu", "local", "api")
# 重新描述的后端：本地 ToriiGate 子进程，或 OpenAI 兼容接口。
VALID_RECAPTION_BACKENDS = ("local", "api")
DEFAULT_RECAPTION_TIMEOUT = 300

# 本机 ComfyUI 的地址。工作流加工（去水印等）全部通过它的公开 HTTP 接口完成，
# 不 import 任何 ComfyUI 模块——这样编辑器将来搬去独立宿主时这段不用重写。
DEFAULT_COMFY_BASE_URL = "http://127.0.0.1:8188"
# 结果暂存目录：推理完先落这里，用户确认预览后才写进数据集。
COMFY_WASH_STAGING = os.path.join(RUNTIME_DIR, "wash_staging")
WASH_TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")
# 单张加工的硬超时。8 GB 卡实测 60–90 s（9 步版），300 s 留足余量；
# 超过这个数基本是卡住了，早报错让用户去画布看比无限等好。
WASH_TIMEOUT = 300


def _comfy_base_url(cfg: dict) -> str:
    return str(cfg.get("comfy_base_url") or "").strip() or DEFAULT_COMFY_BASE_URL


def _comfy_wash_template(cfg: dict) -> str:
    """自定义模板路径。空串 = 没有配置自定义工作流。"""
    return str(cfg.get("comfy_wash_template") or "").strip()


def _comfy_wash_workflow(cfg: dict, requested: str | None = None) -> str:
    """当前选中的工作流 id：内置 id 或 `custom`。

    优先级：请求里显式给的值 → 配置字段 → 老配置兼容 → 默认。
    老配置只有 `comfy_wash_template`、没有工作流字段时视为 `custom`，行为与升级前
    一致。`custom` 即使模板路径为空也原样返回（不静默回退到内置）——由加工入口
    报「请先填写模板路径」，保存逻辑则保证正常路径下不会留下这种组合。
    """
    want = str(requested or "").strip().lower()
    if want:
        # 未知 id 返回空串，由调用方报错；custom 留给模板路径检查。
        return want if (want in cc.BUILTIN_WORKFLOWS or want == "custom") else ""
    want = str(cfg.get("comfy_wash_workflow") or "").strip().lower()
    if want in cc.BUILTIN_WORKFLOWS or want == "custom":
        return want
    if _comfy_wash_template(cfg):
        return "custom"
    return cc.DEFAULT_WORKFLOW


def _comfy_wash_template_for(cfg: dict, workflow: str | None = None) -> str:
    """把工作流 id 解析成模板路径。调用方应先用 `_comfy_wash_workflow` 校验。"""
    wid = workflow or _comfy_wash_workflow(cfg)
    if wid == "custom":
        return _comfy_wash_template(cfg)
    return cc.builtin_path(wid)


def _comfy_public(cfg: dict) -> dict:
    """配置接口里的工作流加工字段。模板路径原样回显，前端据此判断用内置还是自定义。"""
    custom = _comfy_wash_template(cfg)
    return {
        "comfy_base_url": _comfy_base_url(cfg),
        "comfy_wash_template": custom,
        "comfy_wash_workflow": _comfy_wash_workflow(cfg),
        "wash_workflows": cc.workflow_catalog(custom),
    }


# --------------------------------------------------------------------------- #
# 语义检索（可选增强）
#
# 词库的字面检索做不到「中文说法 → 英文 tag」，这里用本机 Ollama 的嵌入模型
# 补一层语义召回。默认关闭：没装 Ollama 的人不该因为这项功能报错。
# 见 semantic.py 与 openspec/specs/semantic-tag-retrieval/。
# --------------------------------------------------------------------------- #

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_EMBEDDING_MODEL = "qwen3-embedding:0.6b"


def _embedding_enabled(cfg: dict) -> bool:
    """默认关闭。只有显式写成真值的几种写法才算开。"""
    val = cfg.get("embedding_enabled", False)
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def _ollama_base_url(cfg: dict) -> str:
    return str(cfg.get("ollama_base_url") or "").strip() or DEFAULT_OLLAMA_BASE_URL


def _embedding_model(cfg: dict) -> str:
    return str(cfg.get("embedding_model") or "").strip() or DEFAULT_EMBEDDING_MODEL


def _normalize_num_gpu(value) -> int:
    """把 num_gpu 规整成 Ollama 认的两个值：``0``（纯 CPU）或 ``-1``（全部层上 GPU）。

    Ollama 的语义是「层数」：未指定或负数 = 尽可能多加载到 GPU，0 = 不进 GPU。
    所以**不能把负数夹成 0** —— 那会把用户选的 GPU 静默改成 CPU，落盘后
    重新打开设置又显示回 CPU，看起来像显示 bug，实际是值被写坏了。
    """
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 0
    return -1 if n < 0 else n


def _embedding_num_gpu(cfg: dict) -> int:
    """Ollama 的 num_gpu：0 = 纯 CPU（缺省），-1 = 全部层上 GPU。

    默认 CPU 是有意的：GPU 模式只快约 20ms，却要占 1.23 GB 显存，
    会和 ToriiGate / Hy-MT3 抢 8 GB 卡（AGENTS.md §5.13）。
    """
    return _normalize_num_gpu(cfg.get("embedding_num_gpu", 0))


def _embedding_public(cfg: dict) -> dict:
    """配置接口里的语义检索字段。不含任何凭据（Ollama 没有 Key）。"""
    return {
        "embedding_enabled": _embedding_enabled(cfg),
        "ollama_base_url": _ollama_base_url(cfg),
        "embedding_model": _embedding_model(cfg),
        "embedding_num_gpu": _embedding_num_gpu(cfg),
    }


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _is_loopback_url(url: str) -> bool:
    """服务端会拿这个地址发请求，所以只接受回环主机。

    解析用 urllib.parse 而不是字符串前缀：``http://127.0.0.1.evil.com``
    前缀看着像回环，实际不是。scheme 限 http/https，防止 file:// 之类。
    """
    from urllib.parse import urlparse
    try:
        u = urlparse(url)
    except ValueError:
        return False
    if u.scheme not in ("http", "https"):
        return False
    return (u.hostname or "").strip().lower() in _LOOPBACK_HOSTS


def _recaption_backend(cfg: dict) -> str:
    """重新描述后端。非法或缺省值一律回退 local（v1.2 及之前的唯一路径）。"""
    val = str(cfg.get("recaption_backend") or "").strip().lower()
    return val if val in VALID_RECAPTION_BACKENDS else "local"

_localmt: object | None = None
_similarity: object | None = None


def _translate_engine(cfg: dict) -> str:
    """当前引擎。非法或缺省值一律回退 baidu。"""
    eng = str(cfg.get("translate_engine") or "").strip().lower()
    return eng if eng in VALID_ENGINES else "baidu"


def _localmt_model(cfg: dict) -> str:
    return str(cfg.get("localmt_model") or "").strip() or DEFAULT_LOCALMT_MODEL


VALID_DOWNLOAD_SOURCES = ("huggingface", "hf-mirror")
VALID_RECAPTION_CHAT_HANDLERS = ("qwen35", "mtmd")


def _download_source(cfg: dict) -> str:
    v = str(cfg.get("download_source") or "").strip()
    return v if v in VALID_DOWNLOAD_SOURCES else mcat.DEFAULT_SOURCE


def _recaption_chat_handler(cfg: dict) -> str:
    v = str(cfg.get("recaption_chat_handler") or "").strip()
    return v if v in VALID_RECAPTION_CHAT_HANDLERS else "qwen35"


def _localmt_min_vram(cfg: dict) -> float:
    """当前本地翻译生效的空闲显存预检阈值（0 表示关闭预检）。"""
    raw = cfg.get("localmt_min_free_vram_gb")
    if raw is not None and str(raw).strip() != "":
        try:
            return float(raw)
        except (TypeError, ValueError):
            pass
    model = _localmt_model(cfg)
    base = os.path.basename(model).lower()
    for p in mcat.PRESETS:
        if p["group"] == "localmt":
            if os.path.normcase(model) == os.path.normcase(
                    msetup.target_path_for(p, p["files"][0]["name"])):
                return float(p["min_free_vram_gb"])
            if base == p["files"][0]["name"].lower():
                return float(p["min_free_vram_gb"])
    try:
        size_gib = os.path.getsize(model) / (1024 ** 3)
        return max(2.0, round(size_gib * 1.25 + 0.8, 1))
    except OSError:
        return float(mcat.get_preset("localmt_7b_q4")["min_free_vram_gb"])


def _localmt_min_bytes(cfg: dict) -> int:
    return mcat.localmt_min_bytes_for(_localmt_model(cfg))


def _model_setup_manager() -> msetup.DownloadManager:
    """惰性创建全局下载管理器；测试替换 RUNTIME_DIR 时按缓存路径重建。"""
    global _model_setup_mgr, _model_setup_cache_file
    want = os.path.join(RUNTIME_DIR, msetup.HASH_CACHE_FILENAME)
    if _model_setup_mgr is None or _model_setup_cache_file != want:
        _model_setup_mgr = msetup.DownloadManager(models_root=None, cache_path=want)
        _model_setup_cache_file = want
    return _model_setup_mgr


_model_setup_mgr: msetup.DownloadManager | None = None
_model_setup_cache_file = ""


def _openai_settings(cfg: dict) -> dict:
    """API 连接配置的全貌：接口地址 / Key / 两个模型名 / 缺了哪几项。

    Key 的路径每次从 RUNTIME_DIR 现算，不设模块级常量：测试会把 RUNTIME_DIR 换到
    临时目录，常量会继续指向真实目录（CONFIG_FILE 就得靠测试手工替换才不出事）。
    """
    base_url = str(cfg.get("openai_base_url") or "").strip()
    model = str(cfg.get("openai_model") or "").strip()
    recaption_model = str(cfg.get("recaption_model") or "").strip()
    api_key = oa.load_api_key(RUNTIME_DIR)
    return {
        "base_url": base_url, "api_key": api_key,
        "model": model, "recaption_model": recaption_model,
        # 缺项给用户看的名字。连接本身缺了两种后端都用不了。
        "missing_common": [n for n, v in (("接口地址", base_url),
                                          ("API Key", api_key)) if not v],
        "missing_translate": [] if model else ["翻译模型名"],
        "missing_recaption": [] if recaption_model else ["重新描述模型名"],
    }


def _openai_caller(cfg: dict):
    """翻译引擎用的调用函数；连接没配全时返回 None（由调用方给出可读错误）。"""
    st = _openai_settings(cfg)
    if st["missing_common"] or st["missing_translate"]:
        return None

    def call(text: str, to_lang: str) -> str:
        return oa.translate(text, to_lang, base_url=st["base_url"],
                            api_key=st["api_key"], model=st["model"])
    return call


def _openai_public(cfg: dict) -> dict:
    """配置接口里的 API 字段。绝不返回 Key 的任何片段，只给布尔和长度。"""
    st = _openai_settings(cfg)
    return {
        "openai_base_url": st["base_url"],
        "openai_model": st["model"],
        "recaption_model": st["recaption_model"],
        "recaption_backend": _recaption_backend(cfg),
        "openai_has_key": bool(st["api_key"]),
        "openai_key_len": len(st["api_key"]),
    }


def _get_localmt():
    """The engine singleton, configured from the current config file.

    Rebuilt when the model path or idle timeout changed, so edits take effect without
    a restart — the worker is torn down and the next request spawns a fresh one.
    """
    global _localmt
    from . import localmt as lm

    cfg = _load_config()
    model = _localmt_model(cfg)
    timeout = cfg.get("localmt_idle_timeout") or lm.DEFAULT_IDLE_TIMEOUT
    try:
        timeout = float(timeout)
    except (TypeError, ValueError):
        timeout = lm.DEFAULT_IDLE_TIMEOUT

    cur = _localmt
    if (cur is None or getattr(cur, "model_path", None) != model
            or getattr(cur, "idle_timeout", None) != timeout):
        if cur is not None:
            try:
                cur.unload()
            except Exception:  # noqa: BLE001
                pass
        _localmt = lm.LocalMT(model, idle_timeout=timeout)
    return _localmt


# --------------------------------------------------------------------------- #
# 图像相似度（WeMM-Embedding-Omni-0.9B，独立 venv + 子进程）
#
# 模型要求 transformers==5.11.0，不能和 ComfyUI 共享 venv；推理在
# similarity_worker.py 子进程里跑，索引缓存只写 runtime/。见 similarity.py 与
# openspec/changes/add-image-similarity-filter/。
# --------------------------------------------------------------------------- #

DEFAULT_SIMILARITY_MODEL_NAME = "WeMM-Embedding-Omni-0.9B"
_COMFY_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_SIMILARITY_MODEL = os.path.join(
    _COMFY_ROOT, "models", "LLM", DEFAULT_SIMILARITY_MODEL_NAME)
# 独立 venv 放在 ComfyUI 根目录（和共享的 .venv 并列），**不放插件 runtime/**：
# 部分 Windows 安装给 custom_nodes 设了 Low 完整性标签，其下任何 exe 会以低完整性
# 运行并连自己的 pyvenv.cfg 都读不到（实测 venv 启动报 failed to locate pyvenv.cfg）。
DEFAULT_SIMILARITY_VENV = os.path.join(_COMFY_ROOT, ".venv_similarity")
SIMILARITY_MODEL_ID = "tencent/" + DEFAULT_SIMILARITY_MODEL_NAME
DEFAULT_SIMILARITY_IDLE_TIMEOUT = simi.DEFAULT_IDLE_TIMEOUT


def _similarity_python(cfg: dict) -> str:
    raw = str(cfg.get("similarity_python") or "").strip()
    if raw:
        return raw
    if os.name == "nt":
        return os.path.join(DEFAULT_SIMILARITY_VENV, "Scripts", "python.exe")
    return os.path.join(DEFAULT_SIMILARITY_VENV, "bin", "python")


def _similarity_model(cfg: dict) -> str:
    return str(cfg.get("similarity_model") or "").strip() or DEFAULT_SIMILARITY_MODEL


def _similarity_idle_timeout(cfg: dict) -> float:
    raw = cfg.get("similarity_idle_timeout", DEFAULT_SIMILARITY_IDLE_TIMEOUT)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_SIMILARITY_IDLE_TIMEOUT
    return value if value >= 10 else DEFAULT_SIMILARITY_IDLE_TIMEOUT


def _similarity_public(cfg: dict) -> dict:
    return {
        "similarity_python": _similarity_python(cfg),
        "similarity_model": _similarity_model(cfg),
        "similarity_idle_timeout": _similarity_idle_timeout(cfg),
    }


def _get_similarity():
    """The similarity worker manager, rebuilt when its paths or timeout change."""
    global _similarity
    cfg = _load_config()
    python = _similarity_python(cfg)
    model = _similarity_model(cfg)
    timeout = _similarity_idle_timeout(cfg)
    cur = _similarity
    if (cur is None or cur.python_path != python or cur.model_dir != model
            or cur.idle_timeout != timeout):
        if cur is not None:
            try:
                cur.unload()
            except Exception:  # noqa: BLE001
                pass
        _similarity = simi.ImageSimilarity(python, model, idle_timeout=timeout)
    return _similarity


def _load_config() -> dict:
    if not os.path.isfile(CONFIG_FILE):
        return {}
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def _save_config(cfg: dict) -> None:
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CONFIG_FILE)


def _safe_join(root: str, *parts: str) -> str:
    """Resolve `parts` under `root`, refusing anything that escapes it."""
    try:
        return cs.contained_path(root, *parts)
    except cs.CaptionPathError as e:
        raise web.HTTPForbidden(text=str(e)) from e


def _dataset_root(request) -> str:
    """The dataset folder, from the query string, validated against the allow-list."""
    raw = (request.query.get("root") or "").strip()
    if not raw:
        raise web.HTTPBadRequest(text="缺少 root 参数")
    root = os.path.abspath(raw)
    if not os.path.isdir(root):
        raise web.HTTPNotFound(text=f"目录不存在: {root}")
    return root


def _writable_root(request) -> str:
    """Dataset folder for *write* operations: existence AND config whitelist.

    读接口只校验目录存在 + 三层路径防线；写操作（上传/删除/批量移动）是新攻击面，
    额外要求目标目录在配置白名单里——判据与 api_reveal 相同（normcase 归一化，
    大小写与斜杠方向差异不误判）。读不收紧是有意的：临时看一个新目录不该先去
    设置页加配置，而往磁盘写东西必须先声明过这个目录归你管。
    """
    root = _dataset_root(request)
    cfg = _load_config()
    allowed = [cfg.get("root") or ""] + list(cfg.get("recent_roots") or [])
    allowed_norm = {os.path.normcase(os.path.abspath(p)) for p in allowed if p}
    if os.path.normcase(root) not in allowed_norm:
        raise web.HTTPForbidden(text="写操作只允许作用于配置里的数据集目录")
    return root


async def _json_body(request) -> dict:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        raise web.HTTPBadRequest(text="请求体不是 JSON")
    return body if isinstance(body, dict) else {}


def _pair(root: str) -> list[dict]:
    """Every image in the folder with its caption state."""
    try:
        entries = os.listdir(root)
    except OSError as e:
        raise web.HTTPInternalServerError(text=f"读取目录失败: {e}") from e

    images = {}
    for name in entries:
        full = os.path.join(root, name)
        if not os.path.isfile(full):
            continue
        stem, ext = os.path.splitext(name)
        if ext.lower() in IMAGE_EXTS:
            try:
                ist = os.stat(full)
                image_mtime_ns, image_size = int(ist.st_mtime_ns), int(ist.st_size)
            except OSError:
                image_mtime_ns, image_size = 0, 0
            images[stem] = (name, image_mtime_ns, image_size)

    items = []
    # 审阅状态整个目录只读一次：循环里 load() 会把同一个几 KB 文件读 N 遍。
    reviewed_map = rv.load(root)
    for stem in sorted(images, key=lambda s: (len(s), s)):
        image_name, image_mtime_ns, image_size = images[stem]
        txt_path = os.path.join(root, stem + ".txt")
        stat = None
        try:
            stat = os.stat(txt_path)
        except OSError:
            pass
        items.append({
            "stem": stem,
            "image": image_name,
            "image_mtime_ns": image_mtime_ns,
            "image_size": image_size,
            "has_caption": stat is not None and stat.st_size > 2,
            "caption_mtime": int(stat.st_mtime) if stat else 0,
            "caption_size": stat.st_size if stat else 0,
            # 是否被人工改写过（有备份）。注意这和「当前有没有未保存改动」是两件事：
            # 后者只存在于编辑器内存里，磁盘上无从判断。
            # 新旧两处都认：迁移未必已经跑过。
            "backed_up": hist.find_bak(root, stem) is not None,
            # 人工审阅标记：与上面的磁盘内容状态正交（"待标注但已审"合法）。
            "reviewed": stem in reviewed_map,
        })
    return items


# --------------------------------------------------------------------------- #
# Page
# --------------------------------------------------------------------------- #

async def page(request):
    index = os.path.join(EDITOR_DIR, "index.html")
    if not os.path.isfile(index):
        raise web.HTTPNotFound(text="编辑器前端缺失")
    return web.FileResponse(index, headers={"Cache-Control": "no-cache"})


async def page_manage(request):
    path = os.path.join(EDITOR_DIR, "manage.html")
    if not os.path.isfile(path):
        raise web.HTTPNotFound(text="译文管理页缺失")
    return web.FileResponse(path, headers={"Cache-Control": "no-cache"})


async def static(request):
    # {name} matches one path segment, so vendor/bootstrap.min.css would 404. The regex
    # form lets a subdirectory through while _safe_join still refuses traversal.
    name = request.match_info["name"]
    path = _safe_join(EDITOR_DIR, *name.split("/"))
    if not os.path.isfile(path):
        raise web.HTTPNotFound()
    return web.FileResponse(path)


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #

async def api_config(request):
    """Report configuration state without ever returning the secret key."""
    cfg = _load_config()
    app_id, secret = tr.load_credentials(RUNTIME_DIR)
    configured = tr.credentials_look_valid(app_id, secret)

    # 历史里可能有已经被删除/移动的目录。点它只会得到 404「目录不存在」，
    # 所以在源头上滤掉，避免用户对着一堆死链接。只影响显示，不动存储文件
    # （万一目录是临时断开的外置盘，重新接上后还会回来）。
    recent = [r for r in cfg.get("recent_roots", [])
              if r and os.path.isdir(r)]

    return web.json_response({
        "root": cfg.get("root", ""),
        "recent_roots": recent,
        "baidu_configured": configured,
        "baidu_has_creds": bool(app_id and secret),
        # 绝不返回 APP ID 的任何片段，哪怕是 "1234***"。
        # 曾经返回过遮罩值，前端把它填进输入框，用户点保存时就把这串带星号的
        # 假值写回了 baidu_config.json —— 真实凭据被静默覆盖。
        # 界面上只需要知道"有没有存"，所以只给布尔和长度。
        "baidu_has_app_id": bool(app_id),
        "baidu_app_id_len": len(app_id),
        "has_secret": bool(secret),
        "cache_entries": len(_get_cache()._data),
        # 翻译引擎：baidu | local | api。缺省 baidu —— 它是既有路径，
        # 不会因为模型文件丢了就完全没有中文可看。
        "translate_engine": _translate_engine(cfg),
        "localmt_enabled": bool(_localmt_model(cfg)),
        "localmt_model": _localmt_model(cfg),
        "localmt_min_free_vram_gb": _localmt_min_vram(cfg),
        "download_source": _download_source(cfg),
        "recaption_model_path": str(cfg.get("recaption_model_path") or "").strip(),
        "recaption_mmproj_path": str(cfg.get("recaption_mmproj_path") or "").strip(),
        "recaption_chat_handler": _recaption_chat_handler(cfg),
        **_openai_public(cfg),
        **_comfy_public(cfg),
        **_embedding_public(cfg),
        **_similarity_public(cfg),
    })


def _env_paths(cfg: dict) -> dict:
    """环境检查与目录定位共用的固定目标，路径知识仍只在既有推导函数里。"""
    model, mmproj = rc.model_paths(cfg)
    return {
        "localmt_model": _localmt_model(cfg),
        "recaption_model": model,
        "recaption_mmproj": mmproj,
        "wash_template": _comfy_wash_template_for(cfg) or cc.BUILTIN_TEMPLATE,
        # 语义检索没有单个文件：定位到索引所在目录（runtime/）。
        "semantic": os.path.join(RUNTIME_DIR, sem.INDEX_FILENAME),
        "similarity_env": _similarity_python(cfg),
        "similarity_model": _similarity_model(cfg),
    }


async def api_env_check(request):
    """环境检查：本地模型文件与工作流模板是否就位、格式对不对。**只读。**

    不接收任何参数。每一次被检查的路径都由本机配置推导（`_localmt_model` /
    `recaption.model_paths` / `_comfy_wash_template`），所以：

    - 请求里带来的 root / path / template 全被忽略，接口不能被用来探测任意路径；
    - 改了配置再查就跟着变，不会出现「检查用旧路径、执行用新路径」。

    检查本身不加载模型、不发网络请求、不写盘、不占显存（见 envcheck 模块文档），
    所以可以被任意重复调用。结论不做缓存：十几次 stat 加两次小 JSON 解析，
    缓存带来的失效问题比它省下的时间更贵。
    """
    from . import envcheck as ec

    cfg = _load_config()
    paths = _env_paths(cfg)
    # 直接读已有实例：_get_localmt() 在配置变化时会卸载旧子进程，检查不能有副作用。
    # 配置已改成另一个模型、但还没发起翻译时，旧实例的驻留状态不属于新配置。
    lm = _localmt if _localmt and _localmt.model_path == paths["localmt_model"] else None
    return web.json_response(ec.run_check(
        localmt_model=paths["localmt_model"],
        template_path=_comfy_wash_template_for(cfg),
        # 「当前是否启用」也在这里算好：envcheck 不认识配置字段与合法值集合，
        # 归一化规则只留在 routes 一处（与 GET /api/config 用的是同一组函数）。
        localmt_enabled=_translate_engine(cfg) == "local",
        local_recaption_enabled=_recaption_backend(cfg) == "local",
        localmt_status=lm.quick_status() if lm else None,
        localmt_min_bytes=_localmt_min_bytes(cfg),
        recaption_model=paths["recaption_model"],
        recaption_mmproj=paths["recaption_mmproj"],
        local_recaption_running=_inference_task == "recaption_local",
        wash_running=_inference_task == "wash",
        semantic_status=_semantic_snapshot(cfg),
        similarity_status=_similarity_snapshot(cfg),
    ))


def _localmt_quick_snapshot() -> dict:
    lm = _localmt
    return lm.quick_status() if lm is not None else {}


async def api_setup_status(request):
    """模型准备面板快照：只读、零外网、不加载模型、不探测显存。"""
    cfg = _load_config()
    mgr = _model_setup_manager()
    st = await asyncio.to_thread(
        mgr.status, cfg, _localmt_quick_snapshot(), _localmt_model(cfg))
    st["ok"] = True
    st["download_source"] = _download_source(cfg)
    st["similarity_python"] = _similarity_python(cfg)
    st["similarity_model_dir"] = _similarity_model(cfg)
    return web.json_response(st)


async def api_setup_download(request):
    body = await request.json()
    item = str(body.get("item") or "").strip()
    if mcat.get_preset(item) is None:
        return web.json_response({"ok": False, "error": f"未知的模型条目：{item}"},
                                 status=400)
    overwrite = bool(body.get("overwrite"))
    cfg = _load_config()
    # 覆盖本地翻译模型文件时先检查推理锁并卸载驻留 worker，避免边写边读
    preset = mcat.get_preset(item)
    mgr = _model_setup_manager()
    touches_localmt = preset["group"] == "localmt"
    if touches_localmt:
        cur_mt = os.path.normcase(os.path.abspath(_localmt_model(cfg)))
        for f in preset["files"]:
            t = os.path.normcase(os.path.abspath(
                msetup.target_path_for(preset, f["name"])))
            if t == cur_mt and _recaption_lock.locked():
                return web.json_response({"ok": False,
                                          "error": "当前有推理任务正在运行，不能覆盖本地翻译模型"},
                                         status=409)
            if t == cur_mt and _localmt is not None and _localmt.loaded:
                await asyncio.to_thread(_localmt.unload)
    try:
        mgr.start(item, overwrite=overwrite, source=_download_source(cfg))
    except msetup.SetupError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=e.status)
    return web.json_response({"ok": True, "started": True}, status=202)


async def api_setup_cancel(request):
    body = await request.json()
    item = str(body.get("item") or "").strip()
    if mcat.get_preset(item) is None:
        return web.json_response({"ok": False, "error": f"未知的模型条目：{item}"},
                                 status=400)
    cancelled = _model_setup_manager().cancel(item)
    return web.json_response({"ok": True, "cancelled": cancelled})


async def api_setup_probe_source(request):
    body = await request.json()
    item = str(body.get("item") or "").strip()
    source = str(body.get("source") or _download_source(_load_config())).strip()
    if source not in VALID_DOWNLOAD_SOURCES:
        source = mc_default_source()
    mgr = _model_setup_manager()
    try:
        result = await asyncio.to_thread(mgr.probe_source, item, source)
    except msetup.SetupError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=e.status)
    return web.json_response({"ok": True, **result})


def mc_default_source() -> str:
    return mcat.DEFAULT_SOURCE


async def api_setup_similarity_env(request):
    """运行包内固定相似度环境脚本；忽略 body 中任何路径/参数。"""
    try:
        _model_setup_manager().start_similarity_env()
    except msetup.SetupError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=e.status)
    return web.json_response({"ok": True, "started": True}, status=202)


def _similarity_snapshot(cfg: dict) -> dict:
    """给环境检查用的相似度快照。**只读**：不启动 worker、不建索引。"""
    python = _similarity_python(cfg)
    model = _similarity_model(cfg)
    cur = _similarity
    if cur is not None and (cur.python_path != python or cur.model_dir != model):
        cur = None
    return {
        "python": python,
        "model": model,
        "worker": cur.quick_status() if cur is not None else None,
        "build_running": bool(_sim_build.get("running")),
        "transformers_required": simi.REQUIRED_TRANSFORMERS,
    }


def _semantic_snapshot(cfg: dict) -> dict | None:
    """给环境检查用的语义检索快照。**只读**：不建索引、不加载模型。

    停用时返回 None，envcheck 据此不显示该分组，也就不会去探测服务——
    保持「能力没开就不碰 Ollama」的边界。启用时探测一次（短超时 GET /api/tags），
    并只读地比对索引状态。
    """
    enabled = _embedding_enabled(cfg)
    if not enabled:
        return None
    base_url = _ollama_base_url(cfg)
    model = _embedding_model(cfg)
    probe = sem.probe_service(base_url)
    st = sem.index_status(data_dir=td.DATA_DIR, runtime_dir=RUNTIME_DIR,
                          model=model)
    build = sem.build_status()
    return {
        "enabled": True,
        "reachable": bool(probe.get("reachable")),
        "models": probe.get("models") or [],
        "base_url": base_url,
        "model": model,
        # reason：stale 时区分「词库已更新」与「模型已更换」，界面据此给不同文案。
        "index": {"state": st.get("state"), "count": st.get("count") or 0,
                  "reason": st.get("reason") or ""},
        "build": {"running": build["running"],
                  "last_error": build["last_error"]},
    }


# --------------------------------------------------------------------------- #
# 词库（Danbooru）
#
# 编辑器里点词之后的「还能怎么说」，以及打中文查英文，都走这两个接口。
# 词库在 data/ 下离线可用，首次搜索才加载（实测 0.15s），不拖慢启动。
# --------------------------------------------------------------------------- #

async def api_tags_search(request):
    """按英文前缀/子串搜 tag，也可用中文搜。

    q 的语言不靠前端判断：含中日韩字符就查中文列，否则查英文名。
    结果按「匹配程度 → Danbooru 热度」排序，常见的词排在前面。
    """
    q = (request.query.get("q") or "").strip()
    try:
        limit = int(request.query.get("limit") or 20)
    except ValueError:
        limit = 20
    limit = max(1, min(limit, 50))
    if not q:
        return web.json_response({"items": [], "total": 0})

    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in q)
    literal = (td.DICT.search_chinese(q, limit) if has_cjk
               else td.DICT.search(q, limit))
    for item in literal:
        item["source"] = "exact"

    # 字面结果已够数就不发嵌入请求——常见前缀查询（whi/bre）永远走快路径，
    # 也避免把 GPU 让给没有必要的向量计算（design.md D5）。
    items = literal
    if len(literal) < limit and _embedding_enabled(_load_config()):
        extra = await _semantic_augment(q, limit - len(literal), {i["name"] for i in literal})
        items = literal + extra

    return web.json_response({
        "items": items,
        "total": td.DICT.size,
        "mode": "zh" if has_cjk else "en",
    })


async def _semantic_augment(q: str, k: int, taken: set[str]) -> list[dict]:
    """语义补足。任何失败都返回空列表，让调用方只返回字面结果。

    嵌入调用是阻塞 IO，必须放到线程池——直接在这里同步调用会卡住整个
    aiohttp 事件循环（表现为「查个词整页转圈」）。
    语义结果用 tagdict 补齐 count/category/别名，与字面结果形状一致。
    """
    cfg = _load_config()
    model = _embedding_model(cfg)
    base_url = _ollama_base_url(cfg)
    num_gpu = _embedding_num_gpu(cfg)
    try:
        hits = await asyncio.to_thread(
            sem.search, q, k + len(taken),
            data_dir=td.DATA_DIR, runtime_dir=RUNTIME_DIR,
            model=model, base_url=base_url, num_gpu=num_gpu)
    except Exception:  # noqa: BLE001 —— 语义是增强，失败不该影响字面结果
        return []

    out: list[dict] = []
    for h in hits:
        raw = h.get("name") or ""
        if not raw:
            continue
        # 用**归一后的正名**做去重键，不是语义返回的原始写法。
        # 索引里存的是字幕里的写法（older），tagdict.get 会把别名解析成正名
        # （older → aged_up）。若按原始名去重，older 和 aged_up 会被当成两条
        # 分别放进结果，同一个 tag 出现两次（实测「银发」查询里 aged_up 重复）。
        base = td.DICT.get(raw)
        canonical = (base.get("name") if base else raw) or raw
        if canonical in taken:
            continue
        taken.add(canonical)
        item = dict(base) if base else {"name": raw, "zh": h.get("zh", ""),
                                        "count": 0, "category": "", "aliases": []}
        item.setdefault("zh", h.get("zh", ""))
        item["source"] = "semantic"
        item["score"] = round(float(h.get("score") or 0), 4)
        out.append(item)
        if len(out) >= k:
            break
    return out


async def api_tags_lookup(request):
    """查某个词的确切信息（含别名解析）。

    前端点中一个词时用它拿中文解释：boobs / tits 都会解析成 breasts。
    """
    name = (request.query.get("name") or "").strip()
    item = td.DICT.get(name) if name else None
    return web.json_response({"item": item, "found": item is not None})


async def api_tags_info(request):
    """词库规模，用来在界面上显示「已加载 14 万条」。"""
    return web.json_response({"size": td.DICT.size})


async def api_semantic_status(request):
    """语义索引与构建状态（只读、不触发构建、不探测 Ollama 是否健康）。

    能力关闭时返回 enabled=false 且**不探测服务**——保持「能力没开就不碰
    Ollama」的边界（与 _semantic_snapshot 一致）。
    """
    cfg = _load_config()
    if not _embedding_enabled(cfg):
        return web.json_response({"ok": True, "enabled": False})
    model = _embedding_model(cfg)
    st = sem.index_status(data_dir=td.DATA_DIR, runtime_dir=RUNTIME_DIR,
                          model=model)
    build = sem.build_status()
    return web.json_response({
        "ok": True,
        "enabled": True,
        "model": model,
        "index": {"state": st.get("state"), "count": st.get("count") or 0,
                  "reason": st.get("reason") or ""},
        "build": {"running": build["running"],
                  "last_error": build["last_error"]},
    })


async def api_semantic_rebuild(request):
    """显式触发索引重建。**立即返回**，构建在后台线程进行（分钟级）。

    不等待的理由：真实规模 CPU 建索引约 6 分钟，等待会先撞上 HTTP 超时，
    界面也只能转圈。前端拿到 started 后自行轮询 status 看进度。
    """
    cfg = _load_config()
    if not _embedding_enabled(cfg):
        return web.json_response(
            {"ok": False, "error": "语义检索未启用"}, status=400)
    started = sem.start_rebuild(
        data_dir=td.DATA_DIR, runtime_dir=RUNTIME_DIR,
        model=_embedding_model(cfg), base_url=_ollama_base_url(cfg),
        num_gpu=_embedding_num_gpu(cfg))
    if not started:
        return web.json_response({"ok": True, "started": False,
                                  "reason": "already_running"})
    return web.json_response({"ok": True, "started": True})


# --------------------------------------------------------------------------- #
# 图像相似度筛选
#
# 索引缓存只在 runtime/；构建在后台任务里做，轮询 status 看进度。构建与重新
# 描述/工作流加工共用 _recaption_lock，忙则 409；构建前自动卸载本地翻译模型。
# --------------------------------------------------------------------------- #

_SIM_INDEX_CACHE: dict = {"key": None, "data": None}
_sim_build: dict = {
    "running": False, "root": "", "done": 0, "total": 0,
    "last_error": "", "last_count": 0, "started_at": 0.0,
}
_sim_task = None


def _sim_model_meta() -> dict:
    return {"model": SIMILARITY_MODEL_ID, "dim": simi.EMBEDDING_DIM,
            "preprocess": simi.PREPROCESS_VERSION}


def _load_similarity_index_cached(path: str):
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_mtime_ns, st.st_size)
    if _SIM_INDEX_CACHE["key"] == key:
        return _SIM_INDEX_CACHE["data"]
    data = simi.load_index(path)
    _SIM_INDEX_CACHE["key"] = key
    _SIM_INDEX_CACHE["data"] = data
    return data


def _similarity_index_state(root: str):
    images = simi.scan_images(root, IMAGE_EXTS)
    path = simi.index_path(RUNTIME_DIR, root)
    index = _load_similarity_index_cached(path)
    st = simi.index_status(index, images, **_sim_model_meta())
    return images, path, index, st


def _sim_build_snapshot(root: str) -> dict:
    same = bool(_sim_build["root"]) and (
        os.path.normcase(_sim_build["root"]) == os.path.normcase(root))
    return {
        "running": bool(_sim_build["running"] and same),
        "busy_other": bool(_sim_build["running"] and not same),
        "done": int(_sim_build["done"]) if same else 0,
        "total": int(_sim_build["total"]) if same else 0,
        "last_error": str(_sim_build["last_error"]) if same else "",
        "root": str(_sim_build["root"] or ""),
        "started_at": float(_sim_build["started_at"] or 0.0),
    }


async def api_similarity_status(request):
    """相似度索引与运行环境状态（只读、不启动模型、不触发构建）。"""
    root = _dataset_root(request)
    cfg = _load_config()
    python = _similarity_python(cfg)
    model = _similarity_model(cfg)
    _images, _path, _index, st = await asyncio.to_thread(
        _similarity_index_state, root)
    return web.json_response({
        "ok": True,
        "root": root,
        "python": python,
        "python_exists": os.path.isfile(python),
        "model": model,
        "model_exists": simi.model_dir_ready(model),
        "index": st,
        "build": _sim_build_snapshot(root),
    })


async def _run_similarity_build(root: str, force: bool, cfg: dict):
    global _inference_task, _sim_task
    try:
        path = simi.index_path(RUNTIME_DIR, root)
        images = await asyncio.to_thread(simi.scan_images, root, IMAGE_EXTS)
        old = await asyncio.to_thread(simi.load_index, path)
        meta = _sim_model_meta()
        _reusable, todo = simi.plan_build(images, old, force=force, **meta)
        _sim_build["total"] = len(todo)
        _sim_build["done"] = 0
        if todo:
            # 跟重新描述同一先例：只用我们自己的翻译引擎腾显存，不碰画布模型。
            # 仅剔除已删除行时不必启动模型，也就没必要动翻译引擎。
            await _release_localmt_for_recaption()

        def embed_one(image_path: str):
            return _get_similarity().embed_image(image_path)

        def on_progress(done, total, stem):
            _sim_build["done"] = done

        data = await asyncio.to_thread(
            simi.build_index, images, old, embed_one,
            force=force, on_progress=on_progress, **meta)
        await asyncio.to_thread(simi.save_index, path, data)
        _SIM_INDEX_CACHE["key"] = None
        _SIM_INDEX_CACHE["data"] = None
        _sim_build["last_count"] = len(data["stems"])
        _sim_build["done"] = len(todo)
    except Exception as e:  # noqa: BLE001 —— 后台任务：错误留给 status 轮询
        _sim_build["last_error"] = str(e) or type(e).__name__
        print(f"[caption-dataset] 相似度索引构建失败: {e}", file=sys.stderr)
    finally:
        _sim_build["running"] = False
        _inference_task = ""
        _sim_task = None
        if _recaption_lock.locked():
            _recaption_lock.release()


async def api_similarity_build(request):
    """触发后台构建/增量更新。立即返回，进度看 status；force=1 整份重建。"""
    global _inference_task, _sim_task
    root = _dataset_root(request)
    force = str(request.query.get("force") or "").strip().lower() in (
        "1", "true", "yes", "on")
    cfg = _load_config()
    python = _similarity_python(cfg)
    model = _similarity_model(cfg)
    if not os.path.isfile(python):
        return web.json_response(
            {"ok": False, "error": f"相似度运行环境不存在：{python}。"
             f"请先运行 scripts/setup_similarity_env.ps1 创建独立 venv。"},
            status=400)
    if not simi.model_dir_ready(model):
        return web.json_response(
            {"ok": False, "error": f"相似度模型不存在或不完整：{model}。"
             f"请先把 {SIMILARITY_MODEL_ID} 的 BF16 权重下载到该目录。"},
            status=400)
    if _sim_build["running"]:
        return web.json_response({"ok": True, "started": False,
                                  "reason": "already_running"})
    if _recaption_lock.locked():
        return web.json_response(
            {"ok": False, "error": "已有推理任务在运行，请稍候"}, status=409)
    await _recaption_lock.acquire()
    _inference_task = "similarity"
    _sim_build.update(running=True, root=root, done=0, total=0,
                      last_error="", started_at=time.time())
    try:
        _sim_task = asyncio.create_task(_run_similarity_build(root, force, cfg))
    except Exception as e:  # noqa: BLE001
        _sim_build["running"] = False
        _inference_task = ""
        if _recaption_lock.locked():
            _recaption_lock.release()
        raise web.HTTPInternalServerError(text=f"启动相似度构建失败：{e}") from e
    return web.json_response({"ok": True, "started": True})


async def api_similarity_scores(request):
    """以参照图为基准，返回全库每张图的余弦相似度（前端按阈值即时过滤）。"""
    root = _dataset_root(request)
    stem = str(request.query.get("stem") or "").strip()
    if not stem:
        raise web.HTTPBadRequest(text="缺少 stem")
    _images, _path, index, st = await asyncio.to_thread(
        _similarity_index_state, root)
    if index is None or st["state"] == "missing":
        return web.json_response(
            {"ok": False, "error": "相似度索引尚未构建", "index": st}, status=409)
    if st["state"] != "ready":
        return web.json_response(
            {"ok": False, "error": "相似度索引已过期，请先重建", "index": st},
            status=409)
    if stem not in index["stems"]:
        return web.json_response(
            {"ok": False, "error": f"索引里没有这张图片：{stem}"}, status=404)
    scores = await asyncio.to_thread(simi.scores_for, index, stem)
    return web.json_response({
        "ok": True, "reference": stem, "dim": index["dim"],
        "scores": scores, "count": len(index["stems"]),
    })


async def api_similarity_groups(request):
    """按阈值做单链接聚类，返回成员 ≥2 的重复组。"""
    root = _dataset_root(request)
    raw = request.query.get("threshold")
    try:
        threshold = float(raw) if raw not in (None, "") else 0.92
    except (TypeError, ValueError):
        raise web.HTTPBadRequest(text="threshold 无效")
    threshold = max(0.0, min(1.0, threshold))
    _images, _path, index, st = await asyncio.to_thread(
        _similarity_index_state, root)
    if index is None or st["state"] == "missing":
        return web.json_response(
            {"ok": False, "error": "相似度索引尚未构建", "index": st}, status=409)
    if st["state"] != "ready":
        return web.json_response(
            {"ok": False, "error": "相似度索引已过期，请先重建", "index": st},
            status=409)
    groups = await asyncio.to_thread(simi.find_groups, index, threshold)
    return web.json_response({
        "ok": True, "threshold": round(threshold, 4), "groups": groups,
        "total": len(groups), "count": len(index["stems"]),
    })


# --------------------------------------------------------------------------- #
# 词汇收藏夹
#
# 收藏跨数据集共享，所以这里不接 root。文本是用户选中的英文词/短语，
# 只影响替换框里的候选，不会写回字幕文件。
#
# 每条收藏还带一句中文。英文才是要插进字幕的内容，中文是给人看的：
# 列表里不写中文的话，几十个收藏词根本认不出哪条是哪条。
# --------------------------------------------------------------------------- #

# 一次补多少条缺中文的收藏。旧数据没有 zh 字段，加载时补；
# 上限存在的意义是别让一次请求把整份收藏都送去机器翻译（按字数计费）。
FAVORITE_GLOSS_BATCH = 8
# 查不到中文的收藏键。进程内记忆，重启后清空（届时会再试一次，也算合理）。
_GLOSS_FAILED: set[str] = set()


async def _favorite_zh(text: str, allow_translate: bool = True) -> str:
    """收藏词的中文：先查 Danbooru 词库，查不到再用机器翻译。

    词库命中的中文是人工整理的 tag 译名，比机翻准；而且命中时不用调外部
    API，省一次计费。短语（"long hair, blue eyes"）几乎不会命中词库，
    自然落到机翻那条路。

    allow_translate=False 只查本地词库：新增收藏时走这条，接口可以立刻返回，
    机翻留给后台补全（见 api_favorite_gloss）。否则右键收藏一个生僻词，
    用户要盯着按钮等一次网络往返。
    """
    name = str(text or "").strip()
    if not name:
        return ""

    # 词库的键是下划线形式（long_hair），而字幕里是空格。两种都试一次：
    # "long hair" 命中 long_hair 的中文比机翻准，还免费。
    for candidate in (name, name.replace(" ", "_")):
        hit = td.DICT.get(candidate)
        if hit and hit.get("zh"):
            return fav.display_zh(hit["zh"])

    if not allow_translate:
        return ""

    app_id, secret = tr.load_credentials(RUNTIME_DIR)
    if not app_id or not secret:
        return ""
    try:
        results = await tr.translate_sentences(
            [name], app_id, secret, _get_cache(), from_lang="en", to_lang="zh")
    except Exception:  # noqa: BLE001 - 中文只是展示用，取不到不该让收藏失败
        return ""
    row = results[0] if results else None
    return fav.display_zh(row.get("translated") or "") if row else ""


async def api_favorites(request):
    items = fav.list_items(FAVORITES_FILE)
    return web.json_response({"items": items, "total": len(items)})


async def api_favorite_add(request):
    body = await request.json()
    text = str(body.get("text") or "")
    # 前端已经查过词义时可以直接带上中文，省一次外部调用
    zh = fav.display_zh(body.get("zh"))
    try:
        if not zh:
            # 新增时只查本地词库，机翻交给 /favorites/gloss 在后台补
            zh = await _favorite_zh(text, allow_translate=False)
        item, created = fav.add(FAVORITES_FILE, text, zh=zh)
    except (TypeError, ValueError) as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)
    except OSError as e:
        return web.json_response({"ok": False, "error": f"保存收藏失败: {e}"},
                                 status=500)
    return web.json_response({"ok": True, "created": created, "item": item})


async def api_favorite_gloss(request):
    """给缺中文的老收藏补上中文，一次最多 FAVORITE_GLOSS_BATCH 条。

    老版本只存英文，文件里没有 zh 字段。补全放在加载时做：用户看到的是
    一份完整的中文列表，不需要自己挨个点。

    查不到中文的键记进 _GLOSS_FAILED（进程内），后续调用跳过它——
    否则每次加载都会把同 8 条送去机翻，而排在后面的收藏永远轮不到。
    """
    items = fav.list_items(FAVORITES_FILE)
    missing = [row for row in items
               if not row.get("zh") and row["key"] not in _GLOSS_FAILED]
    missing = missing[:FAVORITE_GLOSS_BATCH]
    filled = 0
    for row in missing:
        gloss = await _favorite_zh(row["text"])
        if gloss and fav.fill_gloss(FAVORITES_FILE, row["text"], gloss):
            filled += 1
        else:
            _GLOSS_FAILED.add(row["key"])
    items = fav.list_items(FAVORITES_FILE)
    return web.json_response({"ok": True, "items": items, "filled": filled,
                              "remaining": sum(1 for r in items
                                               if not r.get("zh")
                                               and r["key"] not in _GLOSS_FAILED)})


async def api_favorite_remove(request):
    body = await request.json()
    text = str(body.get("text") or "")
    if not fav.key(text):
        return web.json_response({"ok": False, "error": "缺少收藏内容"}, status=400)
    try:
        removed = fav.remove(FAVORITES_FILE, text)
    except OSError as e:
        return web.json_response({"ok": False, "error": f"保存收藏失败: {e}"},
                                 status=500)
    return web.json_response({"ok": True, "removed": removed})


async def api_favorite_use(request):
    body = await request.json()
    text = str(body.get("text") or "")
    if not fav.key(text):
        return web.json_response({"ok": False, "error": "缺少收藏内容"}, status=400)
    try:
        item = fav.touch(FAVORITES_FILE, text)
    except OSError as e:
        return web.json_response({"ok": False, "error": f"保存收藏失败: {e}"},
                                 status=500)
    if item is None:
        return web.json_response({"ok": False, "error": "收藏不存在"}, status=404)
    return web.json_response({"ok": True, "item": item})


async def api_save_config(request):
    body = await request.json()
    cfg = _load_config()

    # 所有可能 400 的校验一律放在任何 _save_config 之前，杜绝半保存。
    root = str(body.get("root") or "").strip().strip('"')
    if root and not os.path.isdir(os.path.abspath(root)):
        return web.json_response({"ok": False, "error": f"目录不存在: {os.path.abspath(root)}"}, status=400)
    want_tpl = ""
    if "comfy_wash_template" in body:
        want_tpl = str(body.get("comfy_wash_template") or "").strip().strip('"')
        if want_tpl:
            want_tpl = os.path.abspath(want_tpl)
            if not os.path.isfile(want_tpl):
                return web.json_response(
                    {"ok": False, "error": f"模板文件不存在：{want_tpl}"}, status=400)

    want_wf = ""
    if "comfy_wash_workflow" in body:
        want_wf = str(body.get("comfy_wash_workflow") or "").strip().lower()
        if want_wf == "custom":
            existing_tpl = os.path.abspath(str(body.get("comfy_wash_template") or cfg.get("comfy_wash_template") or "").strip().strip('"')) if (want_tpl or cfg.get("comfy_wash_template")) else ""
            if not (want_tpl or existing_tpl or _comfy_wash_template(cfg)):
                return web.json_response(
                    {"ok": False, "error": "选择自定义工作流前，请先填写模板路径"}, status=400)
        elif want_wf not in cc.BUILTIN_WORKFLOWS:
            want_wf = ""

    want_ollama = ""
    if "ollama_base_url" in body:
        want_ollama = str(body.get("ollama_base_url") or "").strip().rstrip("/")
        if want_ollama and not _is_loopback_url(want_ollama):
            return web.json_response(
                {"ok": False,
                 "error": "语义检索的服务地址只支持本机（127.0.0.1 / localhost / ::1）"},
                status=400)

    want_download_source = ""
    if "download_source" in body:
        want_download_source = str(body.get("download_source") or "").strip()
        if want_download_source not in VALID_DOWNLOAD_SOURCES:
            return web.json_response({"ok": False,
                                      "error": f"不支持的下载源：{want_download_source}"},
                                     status=400)
    want_mt_min_vram = None
    if "localmt_min_free_vram_gb" in body:
        try:
            v = float(body.get("localmt_min_free_vram_gb"))
        except (TypeError, ValueError):
            v = -1
        if v != 0 and not (1.0 <= v <= 24.0):
            return web.json_response(
                {"ok": False,
                 "error": "显存预检阈值须为 0（跳过预检）或 1.0–24.0 GB 之间的数值"},
                status=400)
        want_mt_min_vram = v
    gguf_fields = {}
    for field in ("localmt_model", "recaption_model_path", "recaption_mmproj_path"):
        if field in body:
            raw = str(body.get(field) or "").strip().strip('"')
            if raw:
                full = os.path.abspath(raw)
                if not full.lower().endswith(".gguf"):
                    return web.json_response(
                        {"ok": False, "error": f"路径必须是 .gguf 文件：{full}"},
                        status=400)
                if not os.path.isfile(full):
                    return web.json_response(
                        {"ok": False, "error": f"模型文件不存在：{full}"}, status=400)
                gguf_fields[field] = full
            else:
                gguf_fields[field] = ""
    want_handler = ""
    if "recaption_chat_handler" in body:
        want_handler = str(body.get("recaption_chat_handler") or "").strip().lower()
        if want_handler not in VALID_RECAPTION_CHAT_HANDLERS:
            return web.json_response({"ok": False,
                                      "error": f"不支持的 chat handler：{want_handler}"},
                                     status=400)

    # 校验全部通过，开始写盘
    if root:
        cfg["root"] = os.path.abspath(root)
        recent = [r for r in cfg.get("recent_roots", []) if r != cfg["root"]]
        cfg["recent_roots"] = ([cfg["root"]] + recent)[:8]
        _save_config(cfg)

    # 翻译引擎选择。非法值不落盘（沿用原值），并回报实际生效的值。
    # 单独判断"字段是否出现"而不是"值是否非空"：切回 baidu 时必须能保存，
    # 若按非空判断就永远切不回去。
    if "translate_engine" in body:
        want = str(body.get("translate_engine") or "").strip().lower()
        if want in VALID_ENGINES:
            cfg["translate_engine"] = want
            _save_config(cfg)
    if want_download_source:
        cfg["download_source"] = want_download_source
        _save_config(cfg)
    if want_mt_min_vram is not None:
        cfg["localmt_min_free_vram_gb"] = want_mt_min_vram
        _save_config(cfg)
    if want_handler:
        cfg["recaption_chat_handler"] = want_handler
        _save_config(cfg)
    for field, value in gguf_fields.items():
        if value:
            cfg[field] = value
        else:
            cfg.pop(field, None)
        _save_config(cfg)
    if "localmt_idle_timeout" in body:
        try:
            timeout = float(body.get("localmt_idle_timeout"))
        except (TypeError, ValueError):
            timeout = 0
        if timeout >= 10:
            cfg["localmt_idle_timeout"] = timeout
            _save_config(cfg)

    # API 连接配置。四个非敏感字段按「字段是否出现」处理（出现即写，空串 = 清空），
    # 与 translate_engine 同一条契约；单独提交其中一个不碰其它字段。
    # recaption_backend 非法值不落盘，沿用原值。
    # 接口地址保存时就归一化（去尾斜杠），界面回显的与实际请求的一致。
    if "openai_base_url" in body:
        cfg["openai_base_url"] = oa.normalize_base_url(body.get("openai_base_url"))
        _save_config(cfg)
    for field in ("openai_model", "recaption_model"):
        if field in body:
            cfg[field] = str(body.get(field) or "").strip()
            _save_config(cfg)
    if "recaption_backend" in body:
        want = str(body.get("recaption_backend") or "").strip().lower()
        if want in VALID_RECAPTION_BACKENDS:
            cfg["recaption_backend"] = want
            _save_config(cfg)
    # 工作流加工的连接与模板。与上面同一条契约：出现即写，空串 = 清空（回默认）。
    # 模板路径存**绝对路径**，因为子进程/后续请求的工作目录不保证是包根。
    if "comfy_base_url" in body:
        want = str(body.get("comfy_base_url") or "").strip()
        if want:
            cfg["comfy_base_url"] = want.rstrip("/")
        else:
            cfg.pop("comfy_base_url", None)
        _save_config(cfg)
    if "comfy_wash_template" in body:
        # 路径已在校验段归一成绝对路径并确认存在，这里只决定存还是清。
        if want_tpl:
            cfg["comfy_wash_template"] = want_tpl
        else:
            cfg.pop("comfy_wash_template", None)
            # 清空自定义模板后不能让选择停在 custom —— 那会让下一次加工必然失败。
            if str(cfg.get("comfy_wash_workflow") or "").strip().lower() == "custom":
                cfg["comfy_wash_workflow"] = cc.DEFAULT_WORKFLOW
        _save_config(cfg)
    if want_wf:
        # 上面的模板块可能刚把 custom 降级回默认；以当前配置为准再判一次。
        if want_wf != "custom" or _comfy_wash_template(cfg):
            cfg["comfy_wash_workflow"] = want_wf
            _save_config(cfg)
    # 语义检索：四个字段都按「出现即写」处理。地址已在校验段确认是回环，
    # 空串表示回默认地址；模型名空串同样回默认。
    if "embedding_enabled" in body:
        cfg["embedding_enabled"] = bool(body.get("embedding_enabled"))
        _save_config(cfg)
    if "ollama_base_url" in body:
        if want_ollama:
            cfg["ollama_base_url"] = want_ollama
        else:
            cfg.pop("ollama_base_url", None)
        _save_config(cfg)
    if "embedding_model" in body:
        want_model = str(body.get("embedding_model") or "").strip()
        if want_model:
            cfg["embedding_model"] = want_model
        else:
            cfg.pop("embedding_model", None)
        _save_config(cfg)
    if "embedding_num_gpu" in body:
        # -1 = 全部层上 GPU，必须原样保存；夹成 0 会把用户选的 GPU 悄悄改成 CPU。
        cfg["embedding_num_gpu"] = _normalize_num_gpu(body.get("embedding_num_gpu"))
        _save_config(cfg)
    # 图像相似度：解释器/模型目录留空 = 回默认；空闲秒数沿用 localmt 的 >=10 判据。
    for field in ("similarity_python", "similarity_model"):
        if field in body:
            want = str(body.get(field) or "").strip().strip('"')
            if want:
                cfg[field] = os.path.abspath(want)
            else:
                cfg.pop(field, None)
            _save_config(cfg)
    if "similarity_idle_timeout" in body:
        try:
            timeout = float(body.get("similarity_idle_timeout"))
        except (TypeError, ValueError):
            timeout = 0
        if timeout >= 10:
            cfg["similarity_idle_timeout"] = timeout
            _save_config(cfg)
    # API Key 与百度凭据同等对待：留空 = 不改，带 '*' 的值一律当没填。
    if "openai_api_key" in body:
        api_key = str(body.get("openai_api_key") or "").strip()
        if "*" in api_key:
            api_key = ""
        if api_key:
            oa.save_api_key(RUNTIME_DIR, api_key)

    app_id = str(body.get("app_id") or "").strip()
    secret = str(body.get("secret_key") or "").strip()
    # 遮罩值绝不能落盘。前端曾经把 "1234***" 填进输入框并回传，真实凭据被
    # 静默覆盖。现在前端不再回填，但这里再挡一次：带 '*' 的当成"没填"，
    # 保留原有值。宁可让用户重新贴一次，也不能把凭据写坏。
    if "*" in app_id:
        app_id = ""
    if "*" in secret:
        secret = ""
    if app_id or secret:
        old_id, old_secret = tr.load_credentials(RUNTIME_DIR)
        tr.save_credentials(RUNTIME_DIR,
                            app_id or old_id,
                            secret or old_secret)

    # 保存后前端要用这些字段刷新 placeholder 和「位数不足」提示，
    # 所以和 GET /config 返回同一组凭据状态（仍然只给布尔和长度）。
    app_id, secret = tr.load_credentials(RUNTIME_DIR)
    return web.json_response({"ok": True, "config": {
        "root": cfg.get("root", ""),
        "recent_roots": cfg.get("recent_roots", []),
        "baidu_configured": tr.credentials_look_valid(app_id, secret),
        "baidu_has_creds": bool(app_id and secret),
        "baidu_has_app_id": bool(app_id),
        "baidu_app_id_len": len(app_id),
        "has_secret": bool(secret),
        "translate_engine": _translate_engine(cfg),
        "localmt_model": _localmt_model(cfg),
        **_openai_public(cfg),
        **_comfy_public(cfg),
        **_embedding_public(cfg),
        **_similarity_public(cfg),
    }})


async def api_list(request):
    root = _dataset_root(request)
    items = _pair(root)
    captioned = sum(1 for i in items if i["has_caption"])
    return web.json_response({
        "root": root,
        "items": items,
        "stats": {"total": len(items), "captioned": captioned,
                  "pending": len(items) - captioned},
    })


# --------------------------------------------------------------------------- #
# 以文搜图
# --------------------------------------------------------------------------- #

# 匹配时可以向前/向后各带这么多字符做上下文。60 字够看出是哪一句，
# 再长左栏那点宽度也就是一行省略号。
_SNIPPET_PAD = 45


def word_prefix_re(q: str) -> re.Pattern:
    """词首匹配：``tail`` 命中 tail / tails / tail_raised，不命中 retail / detail。

    前面那个 lookbehind 是关键——没有它 ``search`` 会命中 ``research``，
    用户搜什么都能出一堆无关图，比搜不到更糟。后面允许任意字母数字续接，
    所以复数和下划线连接的 tag 都能覆盖。
    """
    return re.compile(r"(?<![a-z0-9])" + re.escape(q) + r"[a-z0-9'’\-]*",
                      re.IGNORECASE)


def match_english(text: str, q: str) -> tuple[int, int, int]:
    """Return (hits, first_start, first_end); start/end are -1 when nothing matched.

    单词走词首匹配；含空格的短语（中文查询机器翻译出来的）退化成忽略大小写的
    子串匹配——把一句译文的每个词都要求词首命中，条件过严，几乎必然搜不到。
    """
    q = (q or "").strip()
    if not q or not text:
        return 0, -1, -1
    rx = re.compile(re.escape(q), re.IGNORECASE) if re.search(r"\s", q) else word_prefix_re(q)
    first = rx.search(text)
    if first is None:
        return 0, -1, -1
    return len(rx.findall(text)), first.start(), first.end()


def make_snippet(text: str, start: int, end: int, pad: int = _SNIPPET_PAD) -> str:
    """One-line excerpt around a match, trimmed to word boundaries where possible."""
    if start < 0:
        return ""
    lo, hi = max(0, start - pad), min(len(text), end + pad)
    if lo > 0:
        sp = text.rfind(" ", lo, start)
        if sp != -1:
            lo = sp + 1
    if hi < len(text):
        sp = text.find(" ", hi)
        if sp != -1:
            hi = sp
    body = text[lo:hi].strip()
    # 换行在左栏里会撑成两行，压成单行空格
    body = re.sub(r"\s+", " ", body)
    return ("…" if lo > 0 else "") + body + ("…" if hi < len(text) else "")


def _read_caption_or_empty(root: str, stem: str) -> str:
    """Read for views that treat a missing or unreadable caption as empty text.

    A path escape is never «empty»: it stays a 403, matching every other endpoint.
    """
    try:
        return cs.read_caption(root, stem)
    except cs.CaptionPathError as e:
        raise web.HTTPForbidden(text=str(e)) from e
    except cs.CaptionError:
        return ""


async def api_search(request):
    """以文搜图：按字幕正文或编号过滤当前数据集。

    词首匹配英文原文；中文查询走两条路取并集——
      ① 缓存反查：句子翻过中文才能命中（覆盖不全，但要即时）
      ② 先把这个中文词翻成英文，再去搜英文原文（没翻译过的图也能搜到）
    """
    root = _dataset_root(request)
    q = (request.query.get("q") or "").strip()
    items = _pair(root)
    if not q:
        return web.json_response({"ok": True, "q": "", "mode": "none",
                                  "items": [], "scanned": len(items)})

    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in q)
    ql = q.lower()

    # 中文查询先翻成英文。翻不出来（没配凭据/超额）就只走缓存反查，
    # 并在响应里说清楚，免得让人以为「真的一张都没有」。
    en_query, en_source = "", None
    if has_cjk:
        app_id, secret = tr.load_credentials(RUNTIME_DIR)
        if app_id and secret:
            try:
                res = await tr.translate_sentences([q], app_id, secret, _get_cache(),
                                                   from_lang="zh", to_lang="en")
                if res and res[0] and not res[0].get("error"):
                    en_query = (res[0].get("translated") or "").strip()
                    en_source = "machine"
            except Exception:  # noqa: BLE001 - 搜索不能因为翻译挂了就 500
                en_query = ""
        else:
            en_source = "no_credentials"
    else:
        en_query = q

    out = []
    for it in items:
        stem = it["stem"]
        # 编号命中：原来的按编号找图能力必须保留，一个框同时干两件事
        stem_hit = ql in stem.lower()

        text = _read_caption_or_empty(root, stem)
        en_hits, en_start, en_end = match_english(text, en_query)

        zh_hits = 0
        zh_first = None
        if has_cjk and text:
            for sent in tr.split_sentences(text):
                zh = _get_cache().get(sent, "en", "zh")
                if zh and q in zh:
                    zh_hits += 1
                    if zh_first is None:
                        zh_first = (sent, zh)

        if not (stem_hit or en_hits or zh_hits):
            continue

        if en_hits:
            snippet, field, zh_text = make_snippet(text, en_start, en_end), "en", ""
        elif zh_hits:
            # 命中的是中文，但仍然把对应的英文原句给出来——
            # 中文只是校对辅助，源头在英文，用户要能看见到底哪句匹配了。
            snippet, field, zh_text = zh_first[0], "zh", zh_first[1]
        else:
            snippet, field, zh_text = "", "name", ""

        out.append({
            "stem": stem,
            "image": it["image"],
            "has_caption": it["has_caption"],
            "backed_up": it["backed_up"],
            "caption_mtime": it["caption_mtime"],
            "caption_size": it["caption_size"],
            "hits": en_hits + zh_hits + (1 if stem_hit and not (en_hits or zh_hits) else 0),
            "field": field,
            "snippet": snippet,
            "zh": zh_text,
        })

    return web.json_response({
        "ok": True,
        "q": q,
        "mode": "zh" if has_cjk else "en",
        "en_query": en_query,
        "en_source": en_source,
        "items": out,
        "scanned": len(items),
        "stems": [o["stem"] for o in out],
    })


async def api_image(request):
    root = _dataset_root(request)
    name = request.query.get("name") or ""
    path = _safe_join(root, os.path.basename(name))
    if not os.path.isfile(path):
        raise web.HTTPNotFound(text="图片不存在")
    return web.FileResponse(path, headers={"Cache-Control": "max-age=3600"})


def _thumb_dir() -> str:
    """Where generated thumbnails live. Created on first use."""
    d = os.path.join(RUNTIME_DIR, "thumb_cache")
    os.makedirs(d, exist_ok=True)
    return d


# 前端实际请求的缩略图宽度：editor/app.js 里文件列表用 160、改动总览卡片用 200。
# 缓存清理靠这个集合判断「哪些宽度还算在用」——**改前端那两处 w= 时必须同步改这里**，
# 否则旧宽度的缓存会被当成孤儿删掉（不致命，但会让下次打开重新解码一遍）。
THUMB_WIDTHS_IN_USE = (160, 200)


def _safe_stem_name(stem: str) -> str:
    """把 stem 变成能放进 Windows 文件名/前缀的安全形式。

    stem 来自目录列表，但文件名里仍不能直接塞任意字符：Windows 不允许
    \\ / : * ? " < > |，NUL 会截断路径，保留名（CON/PRN/…）也特殊。
    缓存文件名只需要可读，不需要原样保留，所以把不安全字符换掉。

    生成（`_thumb_key`）与清理（`_reachable_thumbs` 的前缀保护）共用这一份，
    否则两边清洗规则一旦分叉，前缀保护就会漏掉本该保护的文件。
    """
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", stem)
    return "img" if safe in ("", ".", "..") else safe


def _thumb_key(root: str, stem: str, src: str, width: int) -> str:
    """缓存文件名（不含目录）。生成与清理共用，保证两边算出同一个键。

    Key includes the source file's mtime and size, so regenerating the image
    automatically invalidates the old thumbnail instead of serving a stale one.

    这个函数被两处调用：`_thumb_path` 生成缩略图、`_reachable_thumbs` 判断缓存
    是否可达。**不要在这里以外的地方复制哈希逻辑**——两份实现一旦漂移，清理会算出
    一批可达、生成时算出另一批，表现为缩略图反复重新生成。

    stat 失败时用 "0-0"，这与 api_thumb 的行为一致：生成失败时也写不出可用缓存，
    所以不存在「一个真实缓存文件恰好用了 0-0 戳」的情况被误判。清理侧对这种情况
    会额外保守处理，见 `_reachable_thumbs`。
    """
    try:
        st = os.stat(src)
        stamp = f"{int(st.st_mtime)}-{st.st_size}"
    except OSError:
        stamp = "0-0"
    raw = f"{os.path.abspath(root)}\x00{stem}\x00{stamp}\x00{width}"
    h = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]
    return f"{_safe_stem_name(stem)}-{width}-{h}.jpg"


def _thumb_path(root: str, stem: str, src: str, width: int) -> str:
    """Cache path for one thumbnail."""
    return os.path.join(_thumb_dir(), _thumb_key(root, stem, src, width))


def _reachable_thumbs() -> tuple[set[str], set[str]]:
    """返回 (可达文件名集合, 受保护的文件名前缀集合)。

    判据是「可达」而不是「按时间淘汰」：扫描 root + recent_roots 下每个仍存在的
    目录，对每张现存图片按 THUMB_WIDTHS_IN_USE 重算缓存键。磁盘上有、这里没有的，
    就是不可达的残留（源图改了 mtime、图被删了、或数据集目录被换掉了）。

    **失败时一律偏向「保留」**，宁可少删：
    - 目录 listdir 失败（外置盘掉线）→ 整个目录跳过，不把它的缓存判孤儿
    - 图片 stat 失败（正被写入）→ 算出的键是 "0-0" 戳，跟真实缓存对不上。
      这种情况下该图**所有宽度**的真实键都算不出来，所以把 `{safe_stem}-` 作为
      前缀保护起来，任何以它开头的缓存文件都不删。
    这两种情况都不能当成「不存在」，否则用户插回硬盘后会发现缩略图全没了。
    """
    cfg = _load_config()
    roots = []
    for r in [cfg.get("root")] + list(cfg.get("recent_roots") or []):
        r = str(r or "").strip()
        if r:
            roots.append(os.path.abspath(r))

    reachable: set[str] = set()
    protected: set[str] = set()
    for root in dict.fromkeys(roots):     # 去重且保持顺序
        try:
            entries = os.listdir(root)
        except OSError:
            # 目录不存在或读不了：无法列举就不能断言里面的图都不存在。跳过。
            continue
        for entry in entries:
            stem, ext = os.path.splitext(entry)
            if ext.lower() not in IMAGE_EXTS:
                continue
            src = os.path.join(root, entry)
            if not os.path.isfile(src):
                continue
            try:
                os.stat(src)
            except OSError:
                # 读不到 stat = 真实键算不出来 → 用前缀保护，绝不删这个 stem 的任何缓存
                protected.add(_safe_stem_name(stem))
                continue
            for width in THUMB_WIDTHS_IN_USE:
                reachable.add(_thumb_key(root, stem, src, width))
    return reachable, protected


def _resolve_image(root: str, stem: str) -> str:
    """Find the image whose stem matches, inside `root` only.

    Security note: this does NOT join the caller's string into a path. It lists the
    directory and compares stems, so a stem like ``../secret`` simply matches nothing
    and the request 404s. That is deliberately different from ``_safe_join`` usage
    elsewhere: here the filename comes from the directory listing, never from the
    request, so there is nothing to traverse.

    Static analysers flag this function for "not using _safe_join"; the protection is
    the allow-list by construction, which is stronger than a string check. The final
    `_safe_join` call is a belt-and-braces assertion in case this is ever refactored
    to accept a name.
    """
    try:
        entries = os.listdir(root)
    except OSError as e:
        raise web.HTTPInternalServerError(text=f"读取目录失败: {e}") from e

    for entry in entries:
        s, ext = os.path.splitext(entry)
        if s == stem and ext.lower() in IMAGE_EXTS:
            path = os.path.join(root, entry)
            # entry 来自 listdir，理论上不可能越界；仍然过一遍断言，
            # 万一将来有人改成直接用请求里的名字，这里会立刻拒绝。
            _safe_join(root, entry)
            return path
    raise web.HTTPNotFound(text="图片不存在")


async def api_thumb(request):
    """Small JPEG preview for the file list.

    The dataset images are 1–2 MB each; 60 of them would be ~93 MB if the list
    loaded the originals. Generating a cached thumbnail keeps the list responsive
    and the payload tiny.
    """
    root = _dataset_root(request)
    stem = os.path.basename(request.query.get("stem") or "")
    if not stem or stem in (".", ".."):
        raise web.HTTPBadRequest(text="缺少 stem")

    try:
        width = int(request.query.get("w") or 96)
    except ValueError:
        width = 96
    # Clamp: below 32 the image is useless, above 512 it stops being a thumbnail.
    width = max(32, min(512, width))

    src = _resolve_image(root, stem)

    thumb = _thumb_path(root, stem, src, width)
    if not os.path.isfile(thumb):
        try:
            from PIL import Image  # imported lazily: only the list needs it
            with Image.open(src) as im:
                im = im.convert("RGB")
                im.thumbnail((width, width * 3), Image.LANCZOS)
                tmp = thumb + ".tmp"
                im.save(tmp, "JPEG", quality=82, optimize=True)
                os.replace(tmp, thumb)
        except Exception as e:  # noqa: BLE001 - a broken image must not 500 the list
            raise web.HTTPInternalServerError(
                text=f"生成缩略图失败: {type(e).__name__}: {e}") from e

    # Long cache: the filename contains mtime+size, so a changed image gets a new URL.
    return web.FileResponse(thumb, headers={"Cache-Control": "max-age=86400"})


def _thumb_cache_stats() -> dict:
    """扫一遍缓存目录，分出「在用」与「可回收」两类并统计字节数。"""
    directory = _thumb_dir()
    reachable, protected = _reachable_thumbs()

    files = 0
    total = 0
    reclaimable_files = 0
    reclaimable_bytes = 0
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        files += 1
        total += size
        if name in reachable:
            continue
        # 前缀保护：读不到 stat 的图，其真实键算不出来，整段 stem 都留着
        if any(name.startswith(p + "-") for p in protected):
            continue
        reclaimable_files += 1
        reclaimable_bytes += size

    return {
        "files": files,
        "bytes": total,
        "reclaimable_files": reclaimable_files,
        "reclaimable_bytes": reclaimable_bytes,
    }


async def api_thumb_cache(request):
    """Report thumbnail cache usage. Read-only — never deletes (see spec)."""
    return web.json_response({"ok": True, **_thumb_cache_stats()})


async def api_thumb_cache_clean(request):
    """Delete thumbnails whose source image is gone. Keeps everything reachable.

    A single file that cannot be removed (held open by another process on Windows)
    is counted as failed and the rest are still processed — an interrupted cleanup
    must not leave the user unable to reclaim anything.
    """
    directory = _thumb_dir()
    reachable, protected = _reachable_thumbs()

    deleted = 0
    freed = 0
    failed = 0
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        if name in reachable:
            continue
        if any(name.startswith(p + "-") for p in protected):
            continue
        try:
            size = os.path.getsize(path)
            os.remove(path)
            deleted += 1
            freed += size
        except OSError:
            failed += 1

    return web.json_response(
        {"ok": True, "deleted": deleted, "freed_bytes": freed, "failed": failed})


async def api_caption_get(request):
    root = _dataset_root(request)
    stem = os.path.basename(request.query.get("stem") or "")
    if not stem:
        raise web.HTTPBadRequest(text="缺少 stem")
    try:
        path = cs.caption_path(root, stem)
    except cs.CaptionPathError as e:
        raise web.HTTPForbidden(text=str(e)) from e
    try:
        text = cs.read_caption_at(path, stem)
    except cs.CaptionNotFound:
        return web.json_response({"stem": stem, "text": "", "exists": False,
                                  "sentences": [], "translations": []})
    except cs.CaptionError as e:
        raise web.HTTPInternalServerError(text=str(e)) from e

    # 缓存按句子内容哈希：改了英文就查不到旧中文，这正是期望行为；
    # 没有这一份，切文件时译文只活在前端内存里，中文全丢。
    envelope = cs.caption_envelope(text, _get_cache())
    try:
        mtime = int(os.stat(path).st_mtime)
    except OSError:
        mtime = 0
    return web.json_response({
        "stem": stem, "text": text, "exists": True,
        **envelope,
        "mtime": mtime,
    })


async def api_caption_save(request):
    """Write one caption. A `.bak` is kept the first time a file is overwritten."""
    body = await request.json()
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    stem = os.path.basename(str(body.get("stem") or ""))
    if not stem:
        raise web.HTTPBadRequest(text="缺少 stem")
    text = str(body.get("text") or "")

    try:
        cs.save_caption(root, stem, text)
    except cs.CaptionPathError as e:
        raise web.HTTPForbidden(text=str(e)) from e
    except cs.CaptionError as e:
        raise web.HTTPInternalServerError(text=str(e)) from e

    return web.json_response({"ok": True, "stem": stem, "bytes": len(text),
                              "mtime": int(time.time())})


# --------------------------------------------------------------------------- #
# 版本历史 / 差异对比
# --------------------------------------------------------------------------- #

async def api_history(request):
    """一个字幕的全部历史版本，最旧在前。.bak 作为最早的一条挂上去。"""
    root = _dataset_root(request)
    stem = os.path.basename(request.query.get("stem") or "")
    if not stem:
        raise web.HTTPBadRequest(text="缺少 stem")

    rows = hist.load(root, stem)
    # .bak 是首次覆盖前的快照，早于任何一条保存记录。
    # 放进同一个时间线，用户就不必记住「还有一种更老的版本在另一个地方」。
    bak = hist.bak_version(root, stem)
    if bak:
        # 与已有记录同内容就不重复展示（早期版本可能已经把原文记进历史了）
        if not rows or rows[0]["sha"] != bak["sha"]:
            rows = [bak] + rows
        else:
            rows[0] = {**rows[0], "kind": "bak"}

    # 当前磁盘内容单独给一份，前端要拿它和选中的历史版本对比
    current = _read_caption_or_empty(root, stem).strip()

    return web.json_response({
        "ok": True,
        "stem": stem,
        "current": current,
        "current_sha": hist.text_sha(current) if current else "",
        "items": rows,
        "max": hist.MAX_ENTRIES,
    })


async def api_history_overview(request):
    """跨文件的改动总览：哪些文件改过、最近改的是哪个。

    只读。不回滚、不预览、不改任何东西——单文件回滚仍在 /api/history 那套里做。
    正文留在磁盘上不读：总览只要时间戳和条数（见 history.scan_overview）。

    **`unsaved` 不在这里返回**：它是浏览器内存里的状态（`state.unsaved`），
    服务端无从知道。曾经想用「GET + body」把前端那份传上来，但浏览器的 fetch
    规范**禁止 GET/HEAD 带 body**（`Request with GET/HEAD method cannot have body`），
    aiohttp 的 TestClient 不检查这条，所以测试绿了、真浏览器一用就炸。
    现在由前端在渲染时自己合并（见 app.js renderHistoryOverview）——
    本来就在它手里的数据，没必要绕服务器一圈。
    """
    root = _dataset_root(request)
    rows = hist.scan_overview(root)

    # 文件是否还在数据集里 + 有没有 .bak
    present = {it["stem"]: it for it in _pair(root)}

    items = []
    for r in rows:
        stem = r["stem"]
        meta = present.get(stem)
        items.append({
            "stem": stem,
            "last_t": r["last_t"],
            "count": r["count"],
            "backed_up": bool(meta and meta.get("backed_up")),
            # 文件被外部删掉了：能看见记录，但点不过去
            "missing": meta is None,
        })

    return web.json_response({
        "ok": True,
        "root": root,
        "items": items,
        "files": len(items),
        "total": sum(i["count"] for i in items),
        "max": hist.MAX_ENTRIES,
    })


async def api_history_diff(request):
    """把某个历史版本和当前内容做行级对比。

    对比在服务端做，是为了让 diff 只有一份实现（difftext.py）并且有测试覆盖；
    浏览器里再写一遍就会多出一处没人测的分叉。
    """
    root = _dataset_root(request)
    stem = os.path.basename(request.query.get("stem") or "")
    if not stem:
        raise web.HTTPBadRequest(text="缺少 stem")
    sha = (request.query.get("sha") or "").strip()

    rows = hist.load(root, stem)
    target = None
    if sha in ("", "current"):
        target = None            # 与磁盘当前内容比 → 左边就是当前内容
    else:
        for row in rows:
            if row["sha"] == sha:
                target = row
                break
        if target is None:
            bak = hist.bak_version(root, stem)
            if bak and bak["sha"] == sha:
                target = bak

    if sha not in ("", "current") and target is None:
        raise web.HTTPNotFound(text="找不到这个版本，可能已被历史裁剪")

    current = _read_caption_or_empty(root, stem).strip()

    old_text = current if target is None else target["text"]
    # 目标是历史版本时，对比方向是「历史 → 现在」，
    # 用 diff(old=历史, new=当前) 读起来才是「我改了什么」。
    result = dt.diff_lines(old_text, current)
    return web.json_response({"ok": True, "sha": sha, "stem": stem, **result})


async def api_history_rollback(request):
    """把字幕恢复到某个历史版本。

    回滚本身也是一次保存：写文件、记一条新历史（内容等于选中的旧版）。
    这样时间线保持「只追加」，不会因为回滚而丢掉中间过程。
    """
    body = await request.json()
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    stem = os.path.basename(str(body.get("stem") or ""))
    if not stem:
        raise web.HTTPBadRequest(text="缺少 stem")
    sha = str(body.get("sha") or "").strip()
    uid = str(body.get("uid") or "").strip()
    if not sha and not uid:
        raise web.HTTPBadRequest(text="缺少 sha")

    # 优先按 uid 定位。sha 只标识「内容」，回滚会把同一份内容再记一遍，
    # 于是同一个 sha 在时间线上可能有两行；按 sha 找会取到较早的那行，
    # 时间戳就和用户点的那条对不上了（实测确认框里会显示错的日期）。
    target = None
    rows = hist.load(root, stem)
    if uid:
        for row in rows:
            if row["uid"] == uid:
                target = row
                break
        if target is None and uid == "bak":
            target = hist.bak_version(root, stem)
    if target is None and sha:
        for row in rows:
            if row["sha"] == sha:
                target = row
                break
    if target is None:
        bak = hist.bak_version(root, stem)
        if bak and (bak["sha"] == sha or bak["uid"] == uid):
            target = bak
    if target is None:
        raise web.HTTPNotFound(text="找不到这个版本，可能已被历史裁剪")

    text = target["text"]
    # 回滚本身也是一次保存：首次备份 + 原子写 + 记一条新历史，
    # 与正常保存同一套语义。
    try:
        cs.save_caption(root, stem, text)
    except cs.CaptionPathError as e:
        raise web.HTTPForbidden(text=str(e)) from e
    except cs.CaptionError as e:
        raise web.HTTPInternalServerError(text=str(e)) from e

    return web.json_response({"ok": True, "stem": stem, "text": text,
                              **cs.caption_envelope(text, _get_cache())})


async def api_restore(request):
    """Restore from the .bak created on first save."""
    body = await request.json()
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    stem = os.path.basename(str(body.get("stem") or ""))
    if not stem:
        raise web.HTTPBadRequest(text="缺少 stem")
    path = _safe_join(root, stem + ".txt")
    bak = hist.find_bak(root, stem)
    if bak is None:
        return web.json_response({"ok": False, "error": "没有备份可还原"}, status=404)
    try:
        shutil.copy2(bak, path)
        text = cs.read_caption_at(path, stem)
    except cs.CaptionError as e:
        raise web.HTTPInternalServerError(text=f"还原失败: {e}") from e
    except OSError as e:
        raise web.HTTPInternalServerError(text=f"还原失败: {e}") from e
    return web.json_response({"ok": True, "text": text,
                              **cs.caption_envelope(text, _get_cache())})


async def api_translate(request):
    body = await request.json()
    sentences = body.get("sentences") or []
    if not isinstance(sentences, list) or not sentences:
        return web.json_response({"ok": False, "error": "没有待翻译的句子"}, status=400)

    sentences = [str(s) for s in sentences]
    cfg = _load_config()
    engine = _translate_engine(cfg)
    from_lang = str(body.get("from") or "en")
    to_lang = str(body.get("to") or "zh")
    # 「重翻」按钮传 force=true：跳过缓存，并把新结果写回去
    force = bool(body.get("force"))

    if engine == "api":
        # 同样不静默回落。连接没配全时逐句给出缺项说明，且绝不发请求。
        call = _openai_caller(cfg)
        if call is None:
            st = _openai_settings(cfg)
            missing = "、".join(st["missing_common"] + st["missing_translate"])
            results = [{"text": s_, "translated": "", "cached": False,
                        "error": f"API 引擎未配置：缺少{missing}（在设置里填写）"}
                       for s_ in sentences]
        else:
            results = await tr.translate_sentences_api(
                sentences, call, _get_cache(),
                from_lang=from_lang, to_lang=to_lang, force=force,
            )
    elif engine == "local":
        # 不静默回落百度：各引擎输出风格不同，隐式切换会让人分不清译文来自哪里。
        # 本地不可用时给出可读错误 + 切换指引，由用户决定。
        lm = _get_localmt()
        results = await tr.translate_sentences_local(
            sentences, lm, _get_cache(),
            from_lang=from_lang, to_lang=to_lang, force=force,
        )
    else:
        app_id, secret = tr.load_credentials(RUNTIME_DIR)
        results = await tr.translate_sentences(
            sentences, app_id, secret, _get_cache(),
            from_lang=from_lang, to_lang=to_lang, force=force,
        )
        # 凭据缺失时把提示指向「可改用其他引擎」，而不是断言翻译不可用
        if not app_id or not secret:
            for r in results:
                if r and r.get("error"):
                    r["error"] = ("百度引擎未配置凭据；可在设置里改用本地模型或 API 引擎，"
                                  "或填入 app_id / secret_key")

    errors = [r for r in results if r and r.get("error")]
    return web.json_response({
        "ok": not errors,
        "engine": engine,
        "results": results,
        "errors": len(errors),
        "cached": sum(1 for r in results if r and r.get("cached")),
    })


# --------------------------------------------------------------------------- #
# 本地翻译引擎：状态 / 加载 / 卸载
#
# 模型子进程常驻并带有空闲自退（默认 120s），所以「加载」其实是惰性的：
# 第一次翻译就触发。这里的 /load 是给「我想提前预热」用的显式入口。
# 状态查询绝不触发加载 —— 界面每秒轮询它，不能因此把 4.5GB 模型拉起来。
# --------------------------------------------------------------------------- #

async def api_localmt_status(request):
    from . import localmt as lm_mod

    cfg = _load_config()
    lm = _get_localmt()
    data = lm.status()
    data["engine"] = _translate_engine(cfg)
    data["model_default"] = DEFAULT_LOCALMT_MODEL
    data["min_free_vram_gb"] = lm_mod.MIN_FREE_VRAM_GB
    return web.json_response({"ok": True, **data})


async def api_localmt_load(request):
    """Warm the model up now. Runs off the event loop; errors come back as readable text."""
    lm = _get_localmt()
    try:
        await asyncio.to_thread(lm.ensure_loaded)
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(e) or type(e).__name__},
                                 status=500)
    return web.json_response({"ok": True, **lm.status()})


async def api_localmt_unload(request):
    lm = _get_localmt()
    try:
        await asyncio.to_thread(lm.unload)
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(e)}, status=500)
    return web.json_response({"ok": True, **lm.status()})


async def api_translate_clear(request):
    """Drop the on-disk cache. Used when a translation comes back wrong and must redo."""
    global _cache
    try:
        if os.path.isfile(CACHE_FILE):
            os.remove(CACHE_FILE)
    except OSError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=500)
    _cache = tr.TranslationCache(CACHE_FILE)
    return web.json_response({"ok": True})


# --------------------------------------------------------------------------- #
# 译文管理
#
# 译文存在句级哈希缓存里，所以一条记录不和某个文件绑定：同一句英文出现在多个字幕里
# 也只存一份。这里返回的 used_by 是「反查」出来的，让用户知道这句话在哪些图上生效。
# --------------------------------------------------------------------------- #

def _translation_usage(root: str, wanted_keys: set[str]) -> dict[str, list[str]]:
    """Map translation key -> stems whose caption contains that sentence.

    Reads every .txt in the root and splits it with the same splitter the editor uses,
    so keys match exactly. Only keys in `wanted_keys` are looked up.
    """
    usage: dict[str, list[str]] = {}
    if not root or not os.path.isdir(root) or not wanted_keys:
        return usage
    try:
        names = os.listdir(root)
    except OSError:
        return usage
    for name in names:
        if not name.lower().endswith(".txt"):
            continue
        stem = name[:-4]
        try:
            with open(os.path.join(root, name), encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        for sent in tr.split_sentences(text):
            k = tr.TranslationCache.key(sent, "en", "zh")
            if k in wanted_keys:
                usage.setdefault(k, []).append(stem)
    return usage


async def api_translations(request):
    """List cached translations, with the query (if any) applied server-side.

    Search matches either language. Filtering here rather than in the browser keeps the
    payload small when the cache grows to thousands of sentences.
    """
    q = (request.query.get("q") or "").strip().lower()
    root = (request.query.get("root") or "").strip()
    rows = _get_cache().items()

    if q:
        rows = [r for r in rows
                if q in (r["s"] or "").lower() or q in (r["v"] or "").lower()]

    usage = _translation_usage(root, {r["k"] for r in rows}) if root else {}
    out = [{**r, "used_by": usage.get(r["k"], [])} for r in rows]
    return web.json_response({
        "ok": True,
        "total": len(_get_cache()._data),
        "shown": len(out),
        "items": out,
        "orphans": sum(1 for r in out if root and not r["used_by"]),
    })


async def api_translation_update(request):
    body = await request.json()
    key = str(body.get("key") or "").strip()
    text = body.get("text")
    if not key:
        return web.json_response({"ok": False, "error": "缺少 key"}, status=400)
    if not isinstance(text, str) or not text.strip():
        return web.json_response({"ok": False, "error": "译文不能为空，删除请用删除"},
                                 status=400)
    if not _get_cache().update(key, text.strip()):
        return web.json_response({"ok": False, "error": "找不到这条译文"}, status=404)
    return web.json_response({"ok": True, "key": key})


async def api_translation_delete(request):
    body = await request.json()
    keys = body.get("keys")
    if isinstance(body.get("key"), str):
        keys = [body["key"]]
    if not isinstance(keys, list) or not keys:
        return web.json_response({"ok": False, "error": "缺少 key"}, status=400)

    cache = _get_cache()
    removed = sum(1 for k in keys if cache.delete(str(k)))
    return web.json_response({"ok": True, "removed": removed})


async def api_translation_forget(request):
    """Drop the cached translation for the given source sentences.

    The browser cannot build cache keys itself (they are sha256 of the sentence), and
    "delete this Chinese line" in the editor has to remove the cached translation too —
    otherwise switching away and back would resurrect it from the cache.
    """
    body = await request.json()
    sentences = body.get("sentences")
    if not isinstance(sentences, list) or not sentences:
        return web.json_response({"ok": False, "error": "缺少 sentences"}, status=400)

    cache = _get_cache()
    removed = 0
    for s in sentences:
        if cache.delete(tr.TranslationCache.key(str(s), "en", "zh")):
            removed += 1
    return web.json_response({"ok": True, "removed": removed})


async def api_translations_compact(request):
    """Collapse the append-only log. Same data, much smaller file."""
    return web.json_response({"ok": True, **_get_cache().compact()})


async def api_translations_export(request):
    """Download every translation as a bilingual TSV or CSV.

    TSV by default because captions contain commas constantly and quoting them all makes
    the file annoying to diff. A BOM is prepended so Excel on Windows detects UTF-8
    instead of rendering the Chinese as mojibake.
    """
    fmt = (request.query.get("format") or "tsv").lower()
    root = (request.query.get("root") or "").strip()
    rows = _get_cache().items()
    usage = _translation_usage(root, {r["k"] for r in rows}) if root else {}

    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["key", "english", "chinese", "files", "updated"])
        for r in rows:
            w.writerow([r["k"], r["s"], r["v"], ";".join(usage.get(r["k"], [])),
                        _fmt_time(r["t"])])
        body, mime, ext = buf.getvalue(), "text/csv", "csv"
    else:
        buf = io.StringIO()
        buf.write("key\tenglish\tchinese\tfiles\tupdated\n")
        for r in rows:
            line = "\t".join([
                r["k"],
                (r["s"] or "").replace("\t", " ").replace("\n", " "),
                (r["v"] or "").replace("\t", " ").replace("\n", " "),
                ";".join(usage.get(r["k"], [])),
                _fmt_time(r["t"]),
            ])
            buf.write(line + "\n")
        body, mime, ext = buf.getvalue(), "text/tab-separated-values", "tsv"

    data = ("\ufeff" + body).encode("utf-8")
    return web.Response(
        body=data, content_type=mime,
        headers={"Content-Disposition":
                 f'attachment; filename="captions-bilingual.{ext}"'},
    )


def _fmt_time(ts: int) -> str:
    if not ts:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


async def api_browse(request):
    """List sub-directories so the UI can offer a folder picker instead of a text box."""
    raw = (request.query.get("path") or "").strip()
    if not raw:
        import string
        drives = [f"{d}:\\" for d in string.ascii_uppercase if os.path.isdir(f"{d}:\\")]
        return web.json_response({"path": "", "parent": None, "dirs": drives})
    path = os.path.abspath(raw)
    if not os.path.isdir(path):
        return web.json_response({"error": "目录不存在"}, status=404)
    try:
        names = os.listdir(path)
    except OSError as e:
        return web.json_response({"error": str(e)}, status=500)
    dirs = []
    for n in sorted(names):
        full = os.path.join(path, n)
        if os.path.isdir(full) and not n.startswith("."):
            dirs.append(n)
    parent = os.path.dirname(path.rstrip(os.sep))
    if parent == path:
        parent = ""
    return web.json_response({"path": path, "parent": parent, "dirs": dirs})


async def api_reveal(request):
    """在系统资源管理器里打开数据集目录。

    只允许打开配置里的 root 和 recent_roots —— 这个接口会在服务端机器上
    启动一个进程，如果接受任意路径，就等于给了「让 ComfyUI 代你打开任何目录」
    的能力。虽然现在只监听 127.0.0.1，但哪天有人加 --listen 0.0.0.0
    这条就成了漏洞。路径必须来自配置，不接受请求里带来的新路径。

    stem 可选：带上就顺便选中那个文件，省得在一堆图里自己找。
    """
    body = await request.json()
    raw = str(body.get("path") or "").strip()
    stem = str(body.get("stem") or "").strip()
    if not raw:
        raise web.HTTPBadRequest(text="缺少 path")

    target = os.path.abspath(raw)
    if not os.path.isdir(target):
        raise web.HTTPNotFound(text=f"目录不存在: {target}")

    # 白名单：当前 root + 所有历史目录。os.path.normcase 让 Windows 的
    # 大小写差异和斜杠方向不至于误判。
    cfg = _load_config()
    allowed = [cfg.get("root") or ""] + list(cfg.get("recent_roots") or [])
    allowed_norm = {os.path.normcase(os.path.abspath(p)) for p in allowed if p}
    if os.path.normcase(target) not in allowed_norm:
        raise web.HTTPForbidden(text="只能打开配置里的数据集目录")

    if stem:
        # 文件也必须在这个目录里，不能让 stem 拼成 ../.. 逃出去
        picked = os.path.join(target, os.path.basename(stem))
        if not os.path.isfile(picked):
            stem = ""
        else:
            _safe_join(target, os.path.basename(stem))
            target = picked

    _open_path(target, select=bool(stem))
    return web.json_response({"ok": True, "path": target, "selected": bool(stem)})


def _open_path(target: str, *, select: bool = False) -> None:
    """打开目录，或选中一个文件。平台差异只在这一处。"""
    try:
        if sys.platform == "win32":
            # explorer 选中文件用 /select,；打开目录直接给路径。
            # 注意它常常返回非 0 退出码，所以不检查 returncode。
            args = ["explorer", f"/select,{target}"] if select else ["explorer", target]
            subprocess.Popen(args, close_fds=True)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", target] if select else ["open", target],
                             close_fds=True)
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(target) if select else target],
                             close_fds=True)
    except OSError as e:
        raise web.HTTPInternalServerError(text=f"打开资源管理器失败: {e}") from e


async def api_env_reveal(request):
    """打开环境检查条目所在目录。只接受固定 ID，不接受客户端路径。"""
    body = await request.json()
    item_id = str(body.get("id") or "").strip()
    paths = _env_paths(_load_config())
    if item_id not in paths:
        raise web.HTTPBadRequest(text="未知的环境检查条目")

    target = os.path.abspath(paths[item_id])
    if not os.path.isdir(target):
        target = os.path.dirname(target)
    if not os.path.isdir(target):
        raise web.HTTPNotFound(text=f"目录不存在: {target}")

    _open_path(target)
    return web.json_response({"ok": True, "path": target})


RECAPTION_TIMEOUT = DEFAULT_RECAPTION_TIMEOUT
_recaption_lock = asyncio.Lock()
_inference_task = ""


@asynccontextmanager
async def _inference_task_scope(kind: str):
    """Name the lock holder so read-only panels never confuse API recaption with a local job."""
    global _inference_task
    async with _recaption_lock:
        _inference_task = kind
        try:
            yield
        finally:
            _inference_task = ""


async def _release_localmt_for_recaption() -> bool:
    """Drop the local MT model so the recaption subprocess gets the VRAM.

    Returns True only when a model was actually loaded and got unloaded, so the caller
    can tell the user why their translation engine went away.

    A failure here must NOT block recaption: the cleanup is secondary to what the user
    asked for, and the subprocess may still succeed via WDDM paging. Log and continue.
    """
    try:
        lm = _get_localmt()
        # 不调 status()：它会跑两次 nvidia-smi（实测每次约 50ms），
        # 在这条要立刻开重写的路径上是白付的等待。只关心「有没有加载」。
        if not lm.loaded:
            return False
        await asyncio.to_thread(lm.unload)
        print("[caption-dataset] 重新描述前已卸载本地翻译模型（释放显存）",
              file=sys.stderr)
        return True
    except Exception as e:  # noqa: BLE001 - 清理失败不该挡住重写
        print(f"[caption-dataset] 卸载本地翻译模型失败（继续重写）: {e}",
              file=sys.stderr)
        return False


def _run_recaption_subprocess(image_path, mode, backend="local", cfg=None):
    """Run recaption.py as a one-shot child process, returning the prose it wrote.

    The prose comes back ONLY from the ``--out`` temp file: ``import llama_cpp``
    prints 4 banner lines to stdout, so stdout is never read as the result. The
    temp file is unlinked on every exit path (success, non-zero exit, timeout,
    read error).

    ``backend`` 选择子进程走本地模型还是 API；两者的串行锁、409、临时文件、硬超时
    都是同一套，换后端不该复制一份。
    """
    # 用 __file__ 定位，而不是 PLUGIN_DIR：后者是模块级变量，测试会为了把
    # 缩略图缓存重定向到临时区而临时改写它（且不恢复）。script 必须始终指向
    # 真实插件目录，否则子进程找不到 recaption.py。
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "recaption.py")
    cfg = cfg or _load_config()
    fd, out_path = tempfile.mkstemp(suffix=".txt")
    os.close(fd)
    try:
        try:
            if backend == "api":
                child_env = oa.child_env(RUNTIME_DIR, cfg, timeout=RECAPTION_TIMEOUT)
            else:
                m_path, mp_path = rc.model_paths(cfg)
                child_env = rc.child_env(cfg, m_path, mp_path)
                for k in ("RECAPTION_MODEL", "RECAPTION_MMPROJ"):
                    if os.environ.get(k) and not cfg.get(
                            "recaption_model_path" if k == "RECAPTION_MODEL" else "recaption_mmproj_path"):
                        child_env[k] = os.environ[k]
            proc = subprocess.run(
                [sys.executable, "-I", script, "--image", image_path,
                 "--mode", mode, "--out", out_path, "--backend", backend],
                capture_output=True, text=True, timeout=RECAPTION_TIMEOUT,
                env=child_env)
        except subprocess.TimeoutExpired:
            raise web.HTTPInternalServerError(text="重新描述超时（超过 300 秒）")
        if proc.returncode != 0:
            tail = (proc.stderr or "").strip().splitlines()
            detail = tail[-1] if tail else f"exit code {proc.returncode}"
            raise web.HTTPInternalServerError(text=f"重新描述失败：{detail}")
        try:
            with open(out_path, encoding="utf-8") as f:
                text = f.read().strip()
        except OSError as e:
            raise web.HTTPInternalServerError(text=f"读取结果失败：{e}")
        if not text:
            raise web.HTTPInternalServerError(text="重新描述返回了空文本")
        return text
    finally:
        os.unlink(out_path)


async def api_recaption(request):
    """一键重新描述当前图：起子进程跑本地模型或调 API，散文当草稿回给前端。

    不接任意路径 —— root 校验目录、stem 从 _pair 查回真实文件名、再走
    _safe_join 拼绝对路径。子进程跑在线程执行器里（不阻塞事件循环），
    进程内一把锁保证同一时刻只有一次重写，再来返回 409。
    """
    body = await request.json()

    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")

    stem = os.path.basename(str(body.get("stem") or ""))
    if not stem:
        raise web.HTTPBadRequest(text="缺少 stem")

    mode = str(body.get("mode") or "")
    if mode not in ("character", "style"):
        raise web.HTTPBadRequest(text="mode 无效")

    item = next((it for it in _pair(root) if it["stem"] == stem), None)
    if item is None:
        raise web.HTTPNotFound(text="图片不存在")

    image_path = _safe_join(root, item["image"])

    if _recaption_lock.locked():
        return web.json_response({"ok": False, "error": "已有一次重新描述在运行，请稍候"},
                                 status=409)
    async with _inference_task_scope("recaption"):
        return await _run_recaption_task(image_path, mode)


async def _run_recaption_task(image_path, mode):
    global _inference_task
    # 两个模型在 8GB 卡上装不下（ToriiGate ~4.6GB + MT3 ~5.6GB > 7.96GB 上限）。
    # 实测不卸载也不会崩——Windows WDDM 会把 MT3 的权重换页到系统内存，
    # 重写照样成功、MT3 之后也能用。但那是环境行为，不是契约：
    # 独占显存模式会直接 OOM，而 recaption.py 的 except 会把它吞成一句
    # 看不出原因的 "recaption failed: ..."。所以主动腾地方。
    #
    # 卸载放在锁内：并发到达的第二个重写请求已被上面的 409 拦下，
    # 这里不会出现两次卸载。
    backend = _recaption_backend(_load_config())
    _inference_task = "recaption_api" if backend == "api" else "recaption_local"
    if backend == "api":
        # API 推理在服务端，不占本机显存：没有理由卸载用户的本地翻译模型。
        st = _openai_settings(_load_config())
        missing = "、".join(st["missing_common"] + st["missing_recaption"])
        if missing:
            raise web.HTTPInternalServerError(
                text=f"API 重新描述未配置：缺少{missing}（在设置里填写）")
        freed = False
    else:
        freed = await _release_localmt_for_recaption()
    text = await asyncio.to_thread(_run_recaption_subprocess, image_path, mode,
                                   backend, _load_config())

    return web.json_response({"ok": True, "text": text,
                              "released_localmt": freed})


# --------------------------------------------------------------------------- #
# 工作流加工（去水印等）：调用本机 ComfyUI 的 API 格式工作流
# --------------------------------------------------------------------------- #
#
# 三段式，因为推理要 60–90 s 而用户必须看着图决定要不要换：
#
#   POST /api/wash/run      → 跑推理，产物写 runtime/wash_staging/<token>.png，
#                             返回 token + 预览 URL + 两侧尺寸；**磁盘不动**
#   GET  /api/wash/preview  → 从暂存读流返回图片
#   POST /api/wash/apply    → 用户确认后才替换图片（归档 + 改索引 + 清审阅）
#   POST /api/wash/discard  → 放弃，删暂存
#
# 为什么不用 ComfyUI 的 /view 当预览地址：那个产物可能已经被清掉（用户随时能在
# 画布上清空输出），而且它指向的是"另一个服务"，前端不该知道第二个服务的存在。
#
# 协议细节全在 comfy_client.py，这里只管：路径白名单、串行锁、显存协调、暂存生命周期。

def _wash_staging_dir() -> str:
    os.makedirs(COMFY_WASH_STAGING, exist_ok=True)
    return COMFY_WASH_STAGING


def _wash_staging_path(token: str) -> str:
    """token 必须是 32 位十六进制。不匹配一律当非法，绝不拼进路径。"""
    if not WASH_TOKEN_RE.match(str(token or "")):
        raise web.HTTPBadRequest(text="token 无效")
    return os.path.join(_wash_staging_dir(), token + ".png")


def _clear_staging(keep: str | None = None) -> int:
    """删暂存里的旧文件。`keep` 是本次要保留的 token（无扩展名）。

    不做定时清理：暂存只在用户真正用这个功能时产生，数量天然有限；
    定时器要处理"用户正在看预览"这类竞态，收益不抵复杂度。
    """
    d = _wash_staging_dir()
    removed = 0
    for name in os.listdir(d):
        if keep and name == keep + ".png":
            continue
        full = os.path.join(d, name)
        if not os.path.isfile(full):
            continue
        try:
            os.remove(full)
            removed += 1
        except OSError:
            # 被占用的文件留着，下次再清。清理失败不该挡住这次加工。
            pass
    return removed


def _wash_image_size(path: str):
    """读图片宽高。读不出来返回 None——尺寸只是显示用，缺了不该报错。"""
    try:
        from PIL import Image
        with Image.open(path) as im:
            return list(im.size)
    except Exception:  # noqa: BLE001
        return None


async def api_wash_run(request):
    """跑一次工作流加工，结果进暂存，等用户确认。**绝不在这里动数据集。**

    root 与其它写接口同一套：query 带一份、body 也带一份（前端两处都发），
    所以这里从 body 取、再用 _writable_root_of 验白名单——不要用 _writable_root，
    它只读 query，body-only 的请求会报「缺少 root 参数」。
    """
    from . import comfy_client as cc

    body = await _json_body(request)
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    _writable_root_of(root)

    stem = os.path.basename(str(body.get("stem") or ""))
    if not stem:
        raise web.HTTPBadRequest(text="缺少 stem")

    # 按目录枚举取真实文件名，不拼路径（与 /api/recaption 同一条防线）。
    item = next((it for it in _pair(root) if it["stem"] == stem), None)
    if item is None:
        return web.json_response({"ok": False, "error": "图片不存在"}, status=404)
    image_path = _safe_join(root, item["image"])

    cfg = _load_config()
    base_url = _comfy_base_url(cfg)
    # 工具栏在请求里显式带 workflow，避免「切换的落盘请求还没回来就点加工」的竞态。
    requested = str(body.get("workflow") or "").strip().lower()
    workflow = _comfy_wash_workflow(cfg, requested or None)
    if not workflow:
        return web.json_response({"ok": False, "error": "未知的工作流选择"}, status=400)
    template = _comfy_wash_template_for(cfg, workflow)
    if not template:
        return web.json_response(
            {"ok": False, "error": "选了自定义工作流，但还没有填写模板路径"}, status=400)
    meta = cc.BUILTIN_WORKFLOWS.get(workflow) or {}
    workflow_label = meta.get("label") or "自定义模板"

    # 局部编辑的标记图/mask 只活到本次请求结束；数据集里永远看不到它们。
    local_tmp = None
    try:
        rendered = None
        if workflow == "localedit":
            local_tmp = tempfile.mkdtemp(prefix="caption_localedit_")
            try:
                rendered = await asyncio.to_thread(
                    le.render, image_path, body.get("regions"), local_tmp)
            except le.LocalEditError as e:
                return web.json_response({"ok": False, "error": str(e)}, status=400)

        if _recaption_lock.locked():
            return web.json_response(
                {"ok": False, "error": "已有一次本地推理在运行（重新描述或工作流加工），请稍候"},
                status=409)

        # 队列忙在拿锁之前就拒掉。放在锁内/卸载模型之后的话，用户要先等锁、
        # 再等本地模型卸载（约 1–2 秒，还可能触发 ComfyUI 那边的显存回收），
        # 最后才被告知"队列忙"——那是白等。
        try:
            if not await asyncio.to_thread(cc.queue_idle, base_url):
                return web.json_response(
                    {"ok": False, "error": "ComfyUI 正忙（队列里有任务在跑或等待）。\n"
                                           "为避免排在你自己的生成任务后面干等，这次没有提交。"
                                           "等画布空闲后再试。"}, status=409)
        except cc.ComfyError as e:
            return web.json_response({"ok": False, "error": str(e)}, status=502)

        async with _inference_task_scope("wash"):
            # 去水印在 ComfyUI 里跑、ToriiGate 在自己的子进程里跑，争的是同一块显卡。
            # 放进同一把锁是正确语义，也顺带让并发变明确的 409。
            freed = await _release_localmt_for_recaption()
            try:
                # 阻塞的 httpx / PIL 调用全部丢进线程，别占事件循环。
                # check_queue=False：上面已经查过了，客户端里不必再查一遍
                # （多查一次就是多一个 8 秒超时的机会）。
                if workflow == "localedit":
                    result = await asyncio.to_thread(
                        cc.run_local_edit, base_url, image_path,
                        rendered["marked_path"], rendered["mask_path"],
                        rendered["prompt"], timeout=WASH_TIMEOUT,
                        check_queue=False)
                    # 区域外必须来自原图：采样 mask 只是让模型少改别处，
                    # 真正保证边界的是这一步合成。
                    blob, size = await asyncio.to_thread(
                        le.composite_result, result["blob"], image_path,
                        rendered["mask_image"])
                    result["blob"] = blob
                    result["size"] = size
                else:
                    result = await asyncio.to_thread(
                        cc.run_image, base_url, image_path,
                        template_path=template, timeout=WASH_TIMEOUT,
                        check_queue=False)
            except (cc.ComfyError, le.LocalEditError) as e:
                return web.json_response({"ok": False, "error": str(e)}, status=502)
            finally:
                # 无论成败都请 ComfyUI 释放显存；失败只记日志，不影响结果。
                try:
                    await asyncio.to_thread(cc.free_cache, base_url)
                except Exception as e:  # noqa: BLE001
                    print(f"[caption-dataset] 请 ComfyUI 释放显存失败: {e}", file=sys.stderr)

            token = secrets.token_hex(16)
            _clear_staging(keep=token)
            staged = _wash_staging_path(token)
            with open(staged, "wb") as f:
                f.write(result["blob"])

        return web.json_response({
            "ok": True,
            "token": token,
            "preview_url": f"{ROUTE_PREFIX}/api/wash/preview?token={token}",
            "orig_size": rendered["source_size"] if rendered else _wash_image_size(image_path),
            "new_size": list(result["size"]),
            "released_localmt": freed,
            "template": os.path.basename(result["template"]),
            "workflow": workflow,
            "workflow_label": workflow_label,
            "stem": stem,
        })
    finally:
        if local_tmp:
            shutil.rmtree(local_tmp, ignore_errors=True)


async def api_wash_preview(request):
    """从暂存读流返回结果图。不碰 ComfyUI，也不碰数据集。"""
    token = request.query.get("token") or ""
    path = _wash_staging_path(token)      # 非法 token 在这里就是 400
    if not os.path.isfile(path):
        return web.json_response({"ok": False, "error": "预览已失效，请重新加工"},
                                 status=404)
    return web.FileResponse(path, headers={"Cache-Control": "no-store"})


async def api_wash_apply(request):
    """用户确认后落地：替换图片 + 清审阅标记。暂存成功后删除。"""
    body = await _json_body(request)
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    _writable_root_of(root)
    token = str(body.get("token") or "")
    path = _wash_staging_path(token)
    if not os.path.isfile(path):
        return web.json_response({"ok": False, "error": "预览已失效，请重新加工"},
                                 status=404)

    stem = os.path.basename(str(body.get("stem") or ""))
    if not stem:
        raise web.HTTPBadRequest(text="缺少 stem")
    if not any(it["stem"] == stem for it in _pair(root)):
        return web.json_response({"ok": False, "error": "图片不存在"}, status=404)

    try:
        with open(path, "rb") as f:
            blob = f.read()
        result = ds.replace_image(root, stem, blob)
    except ds.DatasetError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)

    # 人审的是旧图，画面换掉后那个确认不再成立。字幕不动——去水印不改变画的是什么。
    reviewed_cleared = False
    try:
        before = rv.load(root)
        if stem in before:
            rv.set_marked(root, stem, False)
            reviewed_cleared = True
    except Exception as e:  # noqa: BLE001 - 清标记失败不该让替换回滚
        print(f"[caption-dataset] 清除审阅标记失败: {e}", file=sys.stderr)

    try:
        os.remove(path)
    except OSError:
        pass

    return web.json_response({"ok": True, "stem": stem,
                              "reviewed_cleared": reviewed_cleared, **result})


async def api_wash_discard(request):
    """放弃这次结果。幂等：文件已经不在也返回成功。"""
    body = await _json_body(request)
    token = str(body.get("token") or "")
    path = _wash_staging_path(token)
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        return web.json_response({"ok": False, "error": f"删除暂存失败: {e}"}, status=500)
    return web.json_response({"ok": True})


async def api_wash_staging(request):
    """只读：暂存占用情况。设置页或排查时用得上。"""
    d = _wash_staging_dir()
    items = []
    for name in os.listdir(d):
        full = os.path.join(d, name)
        if not os.path.isfile(full):
            continue
        try:
            st = os.stat(full)
        except OSError:
            continue
        items.append({"token": os.path.splitext(name)[0], "bytes": st.st_size,
                      "t": int(st.st_mtime)})
    return web.json_response({"ok": True, "items": items,
                              "total_bytes": sum(i["bytes"] for i in items)})


# --------------------------------------------------------------------------- #
# 重新描述提示词（个性化覆盖）
# --------------------------------------------------------------------------- #
#
# 默认提示词在 recaption.py 里（继续和 workflow 对齐、被测试锁定）。用户在设置
# 弹窗里能改的，是 recaption_prompts.json 这个 gitignored 覆盖文件。它只存「覆盖」：
# 缺键回退默认、空串或删键 = 用默认、删文件 = 全部恢复默认。
#
# 关键点：/api/recaption 每次起子进程，子进程启动时重新读这个文件，所以改完
# 提示词**不用重启 ComfyUI**（只有新增/修改 routes.py 这条路由需要重启一次）。

async def api_recaption_prompts_get(request):
    """返回当前生效的三段提示词（默认 + 文件覆盖后的合并结果）。"""
    overrides = {}
    try:
        if os.path.isfile(RECAPTION_PROMPTS_FILE):
            with open(RECAPTION_PROMPTS_FILE, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                overrides = data
    except (OSError, json.JSONDecodeError):
        overrides = {}

    out = {
        "system": str(overrides.get("system") or "").strip(),
        "character": str(overrides.get("character") or "").strip(),
        "style": str(overrides.get("style") or "").strip(),
    }
    return web.json_response({"ok": True, "prompts": out,
                              "has_custom": any(v for v in out.values())})


async def api_recaption_prompts_save(request):
    """保存个性化提示词覆盖。空串/缺失 = 删键 = 回退默认。"""
    body = await request.json()
    keys = ("system", "character", "style")
    # 只收这三个键，忽略前端多带的字段，避免文件里混进垃圾
    overrides = {k: str(body.get(k) or "").strip() for k in keys}

    # 空串一律删键：语义统一成「用默认」，不留 "" 让文件变脏
    overrides = {k: v for k, v in overrides.items() if v}

    if overrides:
        tmp = RECAPTION_PROMPTS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(overrides, f, ensure_ascii=False, indent=1)
        os.replace(tmp, RECAPTION_PROMPTS_FILE)
    else:
        # 全空 = 恢复默认 = 删文件
        try:
            os.remove(RECAPTION_PROMPTS_FILE)
        except OSError:
            pass

    return web.json_response({"ok": True,
                              "prompts": {k: overrides.get(k, "") for k in keys},
                              "has_custom": bool(overrides)})


# --------------------------------------------------------------------------- #
# 数据集图片管理：增 / 删 / 改名 / 索引
#
# 全部走 _writable_root 白名单 + datasets.py 的实现。设计要点见
# openspec/changes/dataset-image-management/design.md：
#   - 删除只进回收站，缺 send2trash 报错不降级
#   - index.tsv 存在才同步，md5 关联，绝不自动创建
#   - 批量改名 = GET 预览（不改盘）+ POST 应用（两步搬动）
# --------------------------------------------------------------------------- #

def _sync_or_500(root: str, stems: list[str]) -> dict | None:
    """索引同步失败不回滚文件操作，但要如实告诉前端。"""
    try:
        return ds.sync_index(root, stems)
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


async def api_image_add(request):
    """multipart 上传，逐文件处理逐文件报结果。"""
    root = _writable_root(request)
    reader = await request.multipart()
    auto_name = False
    overwrite = False
    results = []
    while True:
        part = await reader.next()
        if part is None:
            break
        if part.name == "auto_name":
            auto_name = (await part.text()).strip() in ("1", "true", "on")
            continue
        if part.name == "overwrite":
            overwrite = (await part.text()).strip() in ("1", "true", "on")
            continue
        if part.name != "files":
            continue
        filename = part.filename or ""
        data = await part.read(decode=False)
        if not data:
            results.append({"file": filename, "ok": False, "error": "空文件"})
            continue
        try:
            info = ds.add_image(root, filename, data,
                                auto_name=auto_name, overwrite=overwrite)
            results.append({"file": filename, "ok": True, **info})
        except ds.DatasetError as e:
            results.append({"file": filename, "ok": False, "error": str(e)})

    added = [r["stem"] for r in results if r.get("ok")]
    index = _sync_or_500(root, added) if added else None
    return web.json_response({"ok": any(r.get("ok") for r in results),
                              "results": results, "index": index})


async def api_image_delete(request):
    body = await _json_body(request)
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    stem = os.path.basename(str(body.get("stem") or ""))
    if not stem:
        raise web.HTTPBadRequest(text="缺少 stem")
    _writable_root_of(root)

    # 图片定位交给 datasets.delete_stem（枚举匹配，不用请求名拼路径）。
    try:
        files = ds.delete_stem(root, stem)
    except ds.DatasetError as e:
        # 缺 send2trash 等硬失败：501，明确文案，磁盘不动。
        raise web.HTTPNotImplemented(text=str(e))
    index = _sync_or_500(root, [stem])
    return web.json_response({"ok": True, "stem": stem, "files": files,
                              "index": index})


def _writable_root_of(root: str) -> str:
    """同 _writable_root，但吃已解析的目录（body 传 root 的接口用）。"""
    cfg = _load_config()
    allowed = [cfg.get("root") or ""] + list(cfg.get("recent_roots") or [])
    allowed_norm = {os.path.normcase(os.path.abspath(p)) for p in allowed if p}
    if os.path.normcase(root) not in allowed_norm:
        raise web.HTTPForbidden(text="写操作只允许作用于配置里的数据集目录")
    return root


def _writable_body_root(body: dict) -> str:
    raw_root = str(body.get("root") or "").strip()
    if not raw_root:
        raise web.HTTPBadRequest(text="缺少 root")
    root = os.path.abspath(raw_root)
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    _writable_root_of(root)
    return root


def _validate_stem_value(value) -> str:
    if not isinstance(value, str):
        raise web.HTTPBadRequest(text="stem 必须是字符串")
    if (not value or value in (".", "..") or "/" in value or "\\" in value
            or os.path.isabs(value) or os.path.basename(value) != value):
        raise web.HTTPBadRequest(text=f"非法 stem: {value!r}")
    return value


async def api_image_rename(request):
    body = await _json_body(request)
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    old = os.path.basename(str(body.get("stem") or ""))
    new = str(body.get("new_stem") or "")
    if not old or not new.strip():
        raise web.HTTPBadRequest(text="缺少 stem 或 new_stem")
    _writable_root_of(root)

    try:
        result = ds.rename_stem(root, old, new)
    except ds.DatasetError as e:
        raise web.HTTPBadRequest(text=str(e))
    index = _sync_or_500(root, [result["new"]])
    return web.json_response({"ok": True, **result, "index": index})


async def api_rename_plan(request):
    """批量改名预览：纯计算，不改盘。"""
    root = _dataset_root(request)
    rule = (request.query.get("rule") or "").strip()
    prefix = request.query.get("prefix") or ""
    try:
        start = int(request.query.get("start") or "1")
        pad = int(request.query.get("pad") or "4")
    except ValueError:
        raise web.HTTPBadRequest(text="start / pad 必须是整数")

    items = _pair(root)
    scope = (request.query.get("scope") or "all").strip()
    if scope == "filtered":
        # 前端传当前过滤命中的 stems，只对这些条目出计划。
        wanted = set((request.query.get("stems") or "").split(","))
        stems = [it["stem"] for it in items if it["stem"] in wanted]
    else:
        stems = [it["stem"] for it in items]

    try:
        if rule == "prefix":
            plan = ds.plan_prefix_renumber(stems, prefix=prefix, start=start, pad=pad)
        elif rule == "renumber":
            plan = ds.plan_renumber(stems, prefix=prefix, start=start, pad=pad)
        elif rule == "reorder":
            # order 是拖拽后的期望顺序。只切分去空；「不在现存集合里的 stem」由
            # plan_reorder 过滤，接口层不静默归一化用户输入以外的判断。
            order = [s.strip() for s in (request.query.get("order") or "").split(",")]
            plan = ds.plan_reorder(stems, [s for s in order if s])
        else:
            raise web.HTTPBadRequest(text="rule 必须是 prefix / renumber / reorder")
    except ds.DatasetError as e:
        raise web.HTTPBadRequest(text=str(e))
    return web.json_response({"ok": True, "plan": plan,
                              "existing": [it["stem"] for it in items]})


async def api_rename_apply(request):
    body = await _json_body(request)
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    _writable_root_of(root)
    plan = body.get("plan")
    if not isinstance(plan, list) or not plan:
        raise web.HTTPBadRequest(text="缺少 plan")

    cleaned = []
    for p in plan:
        if not isinstance(p, dict):
            continue
        try:
            old = os.path.basename(str(p.get("old_stem") or ""))
            new = ds.sanitize_stem(str(p.get("new_stem") or ""))
        except ds.DatasetError:
            continue
        if old:
            cleaned.append({"old_stem": old, "new_stem": new,
                            "conflict": str(p.get("conflict") or "")})

    try:
        result = ds.apply_rename_plan(root, cleaned)
    except ds.DatasetError as e:
        raise web.HTTPBadRequest(text=str(e))
    touched = [r["new"] for r in result["ok"]]
    index = _sync_or_500(root, touched) if touched else None
    return web.json_response({"ok": True, **result, "index": index,
                              "hint": "批量改名后缩略图缓存会留孤儿，可在设置页清理一次"})


def _delete_request(body: dict) -> tuple[str, list[str]]:
    """批量删除两个接口共用的入参校验：白名单目录 + 去重保序的 stem 列表。

    stem 只接受单个文件名。请求里的 ``..\\x`` / ``a/b`` 一类带路径成分的值直接
    400，不静默 basename —— 删除是破坏性操作，猜用户想删哪一个比拒绝更危险。
    """
    raw_root = str(body.get("root") or "").strip()
    if not raw_root:
        raise web.HTTPBadRequest(text="缺少 root")
    root = os.path.abspath(raw_root)
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    _writable_root_of(root)

    raw = body.get("stems")
    if not isinstance(raw, list):
        raise web.HTTPBadRequest(text="stems 必须是列表")
    if len(raw) > 1000:
        raise web.HTTPBadRequest(text="stems 最多 1000 条")
    stems, seen = [], set()
    for value in raw:
        value = _validate_stem_value(value)
        if value not in seen:
            seen.add(value)
            stems.append(value)
    if not stems:
        raise web.HTTPBadRequest(text="stems 不能为空")
    return root, stems


async def api_delete_plan(request):
    """批量删除预览：只读。不写磁盘，也不创建任何隐藏目录/文件。"""
    body = await _json_body(request)
    root, stems = _delete_request(body)

    by_stem = {it["stem"]: it for it in _pair(root)}
    items, missing = [], []
    for stem in stems:
        it = by_stem.get(stem)
        if it is None:
            missing.append(stem)
            items.append({"stem": stem, "image": None, "has_caption": False,
                          "backed_up": False, "reviewed": False, "exists": False})
            continue
        items.append({"stem": stem, "image": it["image"],
                      "has_caption": it["has_caption"],
                      "backed_up": it["backed_up"],
                      "reviewed": it["reviewed"], "exists": True})
    return web.json_response({"ok": True, "items": items, "missing": missing,
                              "total": len(items)})


async def api_delete_apply(request):
    """批量删除：先做可撤销快照，再逐条复用 delete_stem。"""
    body = await _json_body(request)
    root, stems = _delete_request(body)

    # 预检必须在任何删除动作之前：缺库时整批磁盘完全不动。
    try:
        ds.require_trash()
    except ds.DatasetError as e:
        raise web.HTTPNotImplemented(text=str(e))

    # 批次号由前端生成（多批 chunk 共用一个），非法值直接拒绝。
    batch_id = str(body.get("batch_id") or "").strip()
    if not batch_id:
        batch_id = secrets.token_hex(8)
    if not ds.valid_batch_id(batch_id):
        raise web.HTTPBadRequest(text="非法 batch_id")

    # 快照失败就不删：承诺可撤销却拿不到副本，删除必须停下。
    try:
        ds.snapshot_batch(root, stems, batch_id)
    except ds.DatasetError as e:
        raise web.HTTPBadRequest(text=str(e))
    except OSError as e:
        raise web.HTTPInternalServerError(text=f"创建撤销快照失败: {e}")

    results, deleted, failed = [], [], []
    for stem in stems:
        if not ds.image_exists(root, stem):
            results.append({"stem": stem, "state": "missing", "files": {}})
            continue
        try:
            files = ds.delete_stem(root, stem)
        except Exception as e:  # noqa: BLE001 - 单条失败不能断掉整批
            results.append({"stem": stem, "state": "failed", "files": {},
                            "error": str(e)})
            failed.append(stem)
            continue

        bad = [k for k, v in files.items() if v.get("state") == "failed"]
        trashed = [k for k, v in files.items() if v.get("state") == "trashed"]
        if bad and trashed:
            state = "partial"
        elif bad:
            state = "failed"
        elif trashed:
            state = "deleted"
        else:
            state = "missing"
        item = {"stem": stem, "state": state, "files": files}
        if bad:
            item["error"] = "；".join(f"{k}: {files[k].get('error', '')}" for k in bad)
        results.append(item)
        if state in ("deleted", "partial"):
            # 图片已经离开目录，索引行必须同步移除；partial 只是伴生文件没删干净。
            deleted.append(stem)
        elif state == "failed":
            failed.append(stem)

    index = _sync_or_500(root, deleted) if deleted else None
    review_error = ""
    if deleted:
        try:
            rv.remove_many(root, deleted)
        except OSError as e:
            # 文件和索引已经处理完，不能因为辅助标记写失败就报 500 让前端以为没删。
            review_error = str(e)

    payload = {"ok": not failed, "results": results, "deleted": deleted,
               "failed": failed, "index": index, "batch_id": batch_id}
    if review_error:
        payload["review_error"] = review_error
    return web.json_response(payload)


async def api_delete_undo(request):
    """撤销一次批量删除：把快照副本搬回数据集，恢复索引行与审阅键。"""
    body = await _json_body(request)
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    _writable_root_of(root)
    batch_id = str(body.get("batch_id") or "").strip()
    if not batch_id:
        raise web.HTTPBadRequest(text="缺少 batch_id")
    if not ds.valid_batch_id(batch_id):
        raise web.HTTPBadRequest(text="非法 batch_id")

    try:
        result = ds.restore_batch(root, batch_id)
    except ds.DatasetError as e:
        raise web.HTTPNotFound(text=str(e))
    except OSError as e:
        raise web.HTTPInternalServerError(text=f"撤销失败: {e}")

    review_error = ""
    if result.get("reviewed"):
        try:
            rv.restore_many(root, result["reviewed"])
        except OSError as e:
            # 文件已回来，审阅键补不上只降级报警，不让整次撤销失败。
            review_error = str(e)

    payload = {"ok": not result.get("conflicts"), **result}
    if review_error:
        payload["review_error"] = review_error
    return web.json_response(payload)


# --------------------------------------------------------------------------- #
# 图片格式转换
#
# 单张：先编码到 runtime/convert_staging，预览确认后才调用 replace_image。
# 批量：计划只读；执行按条重新校验文件签名，单条失败不阻断其余条目。
# 所有路径知识仍走 datasets/reviewed，路由只负责校验、暂存和结果编排。
# --------------------------------------------------------------------------- #

CONVERT_TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")


def _convert_staging_dir(create: bool = False) -> str:
    d = os.path.join(RUNTIME_DIR, "convert_staging")
    if create:
        os.makedirs(d, exist_ok=True)
    return d


def _convert_token(token) -> str:
    value = str(token or "")
    if not CONVERT_TOKEN_RE.fullmatch(value):
        raise web.HTTPBadRequest(text="token 无效")
    return value


def _purge_convert_token(token: str) -> int:
    token = _convert_token(token)
    d = _convert_staging_dir()
    if not os.path.isdir(d):
        return 0
    removed = 0
    for name in os.listdir(d):
        if name == token + ".json" or name.startswith(token + "."):
            try:
                os.remove(os.path.join(d, name))
                removed += 1
            except OSError:
                pass
    return removed


def _clear_old_convert_staging(max_age: int = 86400) -> int:
    d = _convert_staging_dir()
    if not os.path.isdir(d):
        return 0
    cutoff = time.time() - max_age
    removed = 0
    for name in os.listdir(d):
        full = os.path.join(d, name)
        if not os.path.isfile(full):
            continue
        try:
            if os.path.getmtime(full) < cutoff:
                os.remove(full)
                removed += 1
        except OSError:
            pass
    return removed


def _read_convert_meta(token: str) -> dict | None:
    path = os.path.join(_convert_staging_dir(), token + ".json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_convert_staging(token: str, blob: bytes, ext: str, meta: dict) -> None:
    if ext not in ic.TARGETS:
        raise OSError("非法目标扩展名")
    d = _convert_staging_dir(create=True)
    _clear_old_convert_staging()
    image_path = os.path.join(d, f"{token}.{ext}")
    meta_path = os.path.join(d, f"{token}.json")
    image_tmp = image_path + ".tmp"
    meta_tmp = meta_path + ".tmp"
    try:
        with open(image_tmp, "wb") as f:
            f.write(blob)
        os.replace(image_tmp, image_path)
        with open(meta_tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        os.replace(meta_tmp, meta_path)
    except OSError:
        for path in (image_tmp, image_path, meta_tmp, meta_path):
            try:
                os.remove(path)
            except OSError:
                pass
        raise


def _convert_options_from_body(body: dict) -> dict:
    source = body.get("options") if isinstance(body.get("options"), dict) else body
    try:
        return ic.normalize_options(source)
    except ic.ImageConvertError as e:
        raise web.HTTPBadRequest(text=e.message) from e


def _invalidate_thumbs_for_stem(stem: str) -> int:
    d = os.path.join(RUNTIME_DIR, "thumb_cache")
    if not os.path.isdir(d):
        return 0
    prefix = _safe_stem_name(stem) + "-"
    removed = 0
    try:
        names = os.listdir(d)
    except OSError:
        return 0
    for name in names:
        if not name.startswith(prefix):
            continue
        try:
            os.remove(os.path.join(d, name))
            removed += 1
        except OSError:
            pass
    return removed


def _build_convert_plan(root: str, stems: list[str], opts: dict) -> list[dict]:
    reviewed_map = rv.load(root)
    items = []
    for stem in stems:
        paths = ds.image_paths_for_stem(root, stem)
        names = [os.path.basename(p) for p in paths]
        if not paths:
            items.append({
                "stem": stem, "image": None, "images": [], "exists": False,
                "reviewed": False, "size": 0, "mtime_ns": 0,
                "status": "missing", "reason_code": "missing",
                "reason": "图片不存在", "warnings": [],
            })
            continue
        if len(paths) > 1:
            items.append({
                "stem": stem, "image": names[0], "images": names, "exists": True,
                "reviewed": stem in reviewed_map, "size": 0, "mtime_ns": 0,
                "status": "conflict", "reason_code": "duplicate_ext",
                "reason": "同一 stem 存在多张图片：" + "、".join(names),
                "warnings": [],
            })
            continue
        path = paths[0]
        try:
            plan = ic.plan_image(path, opts)
            items.append({
                **plan,
                "stem": stem,
                "image": names[0],
                "images": names,
                "exists": True,
                "reviewed": stem in reviewed_map,
            })
        except ic.ImageConvertError as e:
            try:
                st = os.stat(path)
                size, mtime_ns = int(st.st_size), int(st.st_mtime_ns)
            except OSError:
                size, mtime_ns = 0, 0
            items.append({
                "stem": stem, "image": names[0], "images": names, "exists": True,
                "reviewed": stem in reviewed_map, "size": size, "mtime_ns": mtime_ns,
                "status": "error", "reason_code": e.code, "reason": e.message,
                "warnings": [],
            })
    return items


def _plan_counts(items: list[dict]) -> dict:
    counts = {
        "total": len(items), "ready": 0, "blocked": 0, "conflict": 0,
        "missing": 0, "error": 0, "reviewed_ready": 0, "transparent": 0,
        "animated": 0, "same_format_lossy": 0, "bit_depth": 0,
    }
    for item in items:
        status = item.get("status")
        if status in counts:
            counts[status] += 1
        if status == "ready":
            if item.get("reviewed"):
                counts["reviewed_ready"] += 1
            if item.get("transparent"):
                counts["transparent"] += 1
        if item.get("animated"):
            counts["animated"] += 1
        codes = {w.get("code") for w in (item.get("warnings") or [])}
        if "same_format_lossy" in codes:
            counts["same_format_lossy"] += 1
        if "bit_depth_reduced" in codes:
            counts["bit_depth"] += 1
    return counts


def _plan_json_items(items: list[dict]) -> list[dict]:
    """Serialize mtime_ns as a decimal string for browser transport.

    POSIX/Windows nanosecond timestamps are around 1.8e18 today, well above
    JavaScript's Number.MAX_SAFE_INTEGER (9e15).  Sending them as JSON numbers
    lets the browser round the last digits, so the apply-time signature check
    rejects untouched files as "changed".  The frontend passes the string back
    verbatim and _convert_apply_request parses it with int().
    """
    out = []
    for item in items:
        copy = dict(item)
        try:
            copy["mtime_ns"] = str(int(item.get("mtime_ns") or 0))
        except (TypeError, ValueError):
            copy["mtime_ns"] = "0"
        out.append(copy)
    return out


def _convert_apply_items(root: str, opts: dict, items: list[dict]) -> dict:
    reviewed_map = rv.load(root)
    results = []
    converted, unchanged, failed, blocked_list, skipped = [], [], [], [], []

    for item in items:
        stem = item["stem"]
        paths = ds.image_paths_for_stem(root, stem)
        names = [os.path.basename(p) for p in paths]
        if not paths:
            results.append({"stem": stem, "state": "missing", "reason": "图片不存在"})
            skipped.append(stem)
            continue
        if len(paths) > 1:
            results.append({
                "stem": stem, "state": "conflict", "images": names,
                "reason": "同一 stem 存在多张图片：" + "、".join(names),
            })
            skipped.append(stem)
            continue

        path = paths[0]
        try:
            st = os.stat(path)
        except OSError as e:
            results.append({"stem": stem, "state": "missing", "reason": str(e)})
            skipped.append(stem)
            continue
        signature_ok = (
            os.path.basename(path) == item.get("image")
            and int(st.st_size) == int(item.get("size"))
            and int(st.st_mtime_ns) == int(item.get("mtime_ns"))
        )
        if not signature_ok:
            results.append({
                "stem": stem, "state": "changed", "image": names[0],
                "reason": "预览后图片已变化，跳过",
            })
            skipped.append(stem)
            continue

        try:
            conv = ic.convert_path(path, opts)
        except ic.ImageConvertError as e:
            state = "blocked" if e.code == "animated" else "failed"
            results.append({
                "stem": stem, "state": state, "image": names[0],
                "reason_code": e.code, "error": e.message,
            })
            (blocked_list if state == "blocked" else failed).append(stem)
            continue
        except Exception as e:  # noqa: BLE001 - 单张失败不能断掉整批
            results.append({
                "stem": stem, "state": "failed", "image": names[0],
                "error": str(e),
            })
            failed.append(stem)
            continue

        base = {
            "stem": stem, "image": conv["source_image"],
            "old_size": conv["source_size"], "new_size": conv["size"],
            "ext": conv["ext"], "warnings": conv.get("warnings") or [],
        }
        if conv.get("no_change"):
            unchanged.append(stem)
            results.append({
                **base, "state": "unchanged", "no_change": True,
                "reviewed_cleared": False,
            })
            continue

        try:
            replaced = ds.replace_image(
                root, stem, conv["bytes"], new_ext=conv["ext"],
                expected_old_md5=conv["source_md5"])
        except ds.DatasetError as e:
            state = "changed" if "预览后已变化" in str(e) else "failed"
            results.append({
                **base, "state": state, "error": str(e),
            })
            (skipped if state == "changed" else failed).append(stem)
            continue
        except Exception as e:  # noqa: BLE001
            results.append({**base, "state": "failed", "error": str(e)})
            failed.append(stem)
            continue

        _invalidate_thumbs_for_stem(stem)
        converted.append(stem)
        results.append({
            **base, "state": "converted",
            "old_image": conv["source_image"],
            "new_image": f"{stem}.{replaced['ext']}",
            "archived": replaced["archived"], "index": replaced["index"],
            "reviewed": stem in reviewed_map,
            "reviewed_cleared": stem in reviewed_map,
        })

    review_error = ""
    if converted:
        try:
            rv.remove_many(root, converted)
        except OSError as e:
            review_error = str(e)
            for result in results:
                if result.get("state") == "converted":
                    result["reviewed_cleared"] = False

    converted_results = [r for r in results if r.get("state") == "converted"]
    payload = {
        "results": results,
        "converted": converted,
        "unchanged": unchanged,
        "failed": failed,
        "blocked": blocked_list,
        "skipped": skipped,
        "counts": {
            "total": len(results),
            "converted": len(converted),
            "unchanged": len(unchanged),
            "failed": len(failed),
            "blocked": len(blocked_list),
            "skipped": len(skipped),
        },
        "old_bytes": sum(int(r.get("old_size") or 0) for r in converted_results),
        "new_bytes": sum(int(r.get("new_size") or 0) for r in converted_results),
    }
    if review_error:
        payload["review_error"] = review_error
    return payload


async def api_image_convert_preview(request):
    """Encode one image into staging and return a real before/after preview."""
    body = await _json_body(request)
    root = _writable_body_root(body)
    raw_stem = str(body.get("stem") or "").strip()
    if not raw_stem:
        raise web.HTTPBadRequest(text="缺少 stem")
    stem = _validate_stem_value(raw_stem)
    opts = _convert_options_from_body(body)

    paths = ds.image_paths_for_stem(root, stem)
    if not paths:
        return web.json_response({"ok": False, "error": "图片不存在"}, status=404)
    if len(paths) > 1:
        names = [os.path.basename(p) for p in paths]
        return web.json_response({
            "ok": False,
            "error": "同一 stem 存在多张图片：" + "、".join(names),
            "code": "duplicate_ext",
        }, status=409)

    path = paths[0]
    try:
        result = await asyncio.to_thread(ic.convert_path, path, opts)
    except ic.ImageConvertError as e:
        if e.code == "animated" and e.info:
            _, warnings = ic.plan_warnings(e.info, opts)
            return web.json_response({
                "ok": True,
                "blocked": True,
                "code": "animated",
                "message": e.message,
                "target": opts["target"],
                "options": opts,
                "source": e.info,
                "source_image": os.path.basename(path),
                "warnings": warnings,
                "allow_apply": False,
            })
        status = 400 if e.code in ("unreadable", "empty") else 500
        return web.json_response({"ok": False, "error": e.message,
                                  "code": e.code}, status=status)

    token = secrets.token_hex(16)
    meta = {
        "token": token,
        "root": root,
        "stem": stem,
        "source_image": result["source_image"],
        "source_md5": result["source_md5"],
        "source_size": result["source_size"],
        "source_mtime_ns": result["source_mtime_ns"],
        "target": opts["target"],
        "ext": result["ext"],
        "no_change": bool(result["no_change"]),
        "warnings": result.get("warnings") or [],
        "created": int(time.time()),
    }
    try:
        _write_convert_staging(token, result["bytes"], result["ext"], meta)
    except OSError as e:
        return web.json_response({"ok": False, "error": f"写入预览暂存失败: {e}"},
                                 status=500)

    return web.json_response({
        "ok": True,
        "blocked": False,
        "token": token,
        "preview_url": f"{ROUTE_PREFIX}/api/image/convert/preview?token={token}",
        "target": opts["target"],
        "options": opts,
        "source": result["source"],
        "source_image": result["source_image"],
        "source_md5": result["source_md5"],
        "source_mtime_ns": result["source_mtime_ns"],
        "new_image": f"{stem}.{result['ext']}",
        "result": {
            "ext": result["ext"], "format": result["format"],
            "mime": result["mime"], "size": result["size"],
            "width": result["width"], "height": result["height"],
            "mode": result["mode"],
        },
        "no_change": bool(result["no_change"]),
        "allow_apply": not bool(result["no_change"]),
        "warnings": result.get("warnings") or [],
        "reviewed": stem in rv.load(root),
    })


async def api_image_convert_preview_image(request):
    """Serve a staged conversion preview by unguessable token only."""
    token = _convert_token(request.query.get("token"))
    meta = _read_convert_meta(token)
    if not meta:
        return web.json_response({"ok": False, "error": "预览已失效"},
                                 status=404)
    ext = str(meta.get("ext") or "")
    if ext not in ic.TARGETS:
        return web.json_response({"ok": False, "error": "预览已失效"},
                                 status=404)
    path = os.path.join(_convert_staging_dir(), f"{token}.{ext}")
    if not os.path.isfile(path):
        return web.json_response({"ok": False, "error": "预览已失效"},
                                 status=404)
    return web.FileResponse(path, headers={"Cache-Control": "no-store"})


async def api_image_convert_apply(request):
    """Apply a staged single-image conversion after rechecking the source."""
    body = await _json_body(request)
    root = _writable_body_root(body)
    raw_stem = str(body.get("stem") or "").strip()
    if not raw_stem:
        raise web.HTTPBadRequest(text="缺少 stem")
    stem = _validate_stem_value(raw_stem)
    token = _convert_token(body.get("token"))
    meta = _read_convert_meta(token)
    if (not meta
            or os.path.normcase(os.path.abspath(str(meta.get("root") or "")))
            != os.path.normcase(root)
            or meta.get("stem") != stem):
        return web.json_response({"ok": False, "error": "预览已失效，请重新生成"},
                                 status=404)
    if meta.get("no_change"):
        return web.json_response({
            "ok": False, "no_change": True,
            "error": "转换结果与原文件相同，无需替换",
        }, status=400)
    ext = str(meta.get("ext") or "")
    if ext not in ic.TARGETS:
        return web.json_response({"ok": False, "error": "预览已失效，请重新生成"},
                                 status=404)

    paths = ds.image_paths_for_stem(root, stem)
    if not paths:
        return web.json_response({"ok": False, "error": "图片不存在"}, status=404)
    if len(paths) > 1:
        names = [os.path.basename(p) for p in paths]
        return web.json_response({
            "ok": False,
            "error": "同一 stem 存在多张图片：" + "、".join(names),
            "code": "duplicate_ext",
        }, status=409)

    path = paths[0]
    try:
        current_md5 = ds.image_md5(path)
    except OSError as e:
        return web.json_response({"ok": False, "error": f"读取原图失败: {e}"},
                                 status=400)
    if current_md5.lower() != str(meta.get("source_md5") or "").lower():
        return web.json_response({
            "ok": False,
            "error": "原图在预览后已变化，请重新生成预览",
        }, status=409)

    staged_path = os.path.join(_convert_staging_dir(), f"{token}.{ext}")
    try:
        with open(staged_path, "rb") as f:
            blob = f.read()
    except OSError as e:
        return web.json_response({"ok": False, "error": f"读取预览失败: {e}"},
                                 status=404)
    if not blob:
        return web.json_response({"ok": False, "error": "预览内容为空"},
                                 status=500)

    try:
        replaced = await asyncio.to_thread(
            ds.replace_image, root, stem, blob,
            new_ext=ext,
            expected_old_md5=str(meta.get("source_md5") or ""))
    except ds.DatasetError as e:
        status = 409 if "预览后已变化" in str(e) else 400
        return web.json_response({"ok": False, "error": str(e)}, status=status)

    _invalidate_thumbs_for_stem(stem)
    was_reviewed = stem in rv.load(root)
    review_error = ""
    if was_reviewed:
        try:
            rv.remove_many(root, [stem])
        except OSError as e:
            review_error = str(e)
    _purge_convert_token(token)

    target_path = os.path.join(root, f"{stem}.{replaced['ext']}")
    try:
        new_mtime_ns = int(os.stat(target_path).st_mtime_ns)
    except OSError:
        new_mtime_ns = 0

    payload = {
        "ok": True,
        "stem": stem,
        "target": meta.get("target"),
        "ext": replaced["ext"],
        "old_image": meta.get("source_image"),
        "new_image": f"{stem}.{replaced['ext']}",
        "old_size": meta.get("source_size"),
        "new_size": len(blob),
        "new_mtime_ns": new_mtime_ns,
        "archived": replaced["archived"],
        "index": replaced["index"],
        "reviewed_cleared": bool(was_reviewed and not review_error),
        "warnings": meta.get("warnings") or [],
    }
    if review_error:
        payload["review_error"] = review_error
    return web.json_response(payload)


async def api_image_convert_discard(request):
    body = await _json_body(request)
    token = _convert_token(body.get("token"))
    _purge_convert_token(token)
    return web.json_response({"ok": True})


async def api_images_convert_plan(request):
    """Read-only batch conversion preview."""
    body = await _json_body(request)
    root, stems = _delete_request(body)
    opts = _convert_options_from_body(body)
    items = await asyncio.to_thread(_build_convert_plan, root, stems, opts)
    return web.json_response({
        "ok": True,
        "target": opts["target"],
        "options": opts,
        "items": _plan_json_items(items),
        "counts": _plan_counts(items),
    })


def _convert_apply_request(body: dict):
    root = _writable_body_root(body)
    opts = _convert_options_from_body(body)
    raw_items = body.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise web.HTTPBadRequest(text="items 不能为空")
    if len(raw_items) > 1000:
        raise web.HTTPBadRequest(text="items 最多 1000 条")
    items, seen = [], set()
    for entry in raw_items:
        if not isinstance(entry, dict):
            raise web.HTTPBadRequest(text="item 必须是对象")
        stem = _validate_stem_value(entry.get("stem"))
        if stem in seen:
            continue
        seen.add(stem)
        image = str(entry.get("image") or "")
        if not image or image != os.path.basename(image) or "/" in image or "\\" in image:
            raise web.HTTPBadRequest(text=f"非法图片名: {image!r}")
        try:
            size = int(entry.get("size"))
            mtime_ns = int(entry.get("mtime_ns"))
        except (TypeError, ValueError) as e:
            raise web.HTTPBadRequest(text="缺少预览签名 size / mtime_ns") from e
        items.append({
            "stem": stem, "image": image, "size": size, "mtime_ns": mtime_ns,
        })
    return root, opts, items


async def api_images_convert_apply(request):
    """Apply batch conversion items one by one with per-item failure isolation."""
    body = await _json_body(request)
    root, opts, items = _convert_apply_request(body)
    result = await asyncio.to_thread(_convert_apply_items, root, opts, items)
    return web.json_response({
        "ok": True,
        "target": opts["target"],
        "options": opts,
        **result,
    })


async def api_index_rebuild(request):
    body = await _json_body(request)
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    _writable_root_of(root)
    try:
        result = ds.rebuild_index(root)
    except ds.DatasetError as e:
        raise web.HTTPInternalServerError(text=str(e))
    return web.json_response({"ok": True, **result})


async def api_review(request):
    """标记 / 取消某条目的「已审阅」。写盘失败要报错，不能让界面显示成功的假象。"""
    body = await _json_body(request)
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    stem = os.path.basename(str(body.get("stem") or ""))
    if not stem:
        raise web.HTTPBadRequest(text="缺少 stem")
    marked = bool(body.get("marked"))
    _writable_root_of(root)   # 写操作：目录必须在配置白名单里

    try:
        state = rv.set_marked(root, stem, marked)
    except ValueError as e:
        raise web.HTTPBadRequest(text=str(e))
    except OSError as e:
        # 写不进磁盘就说写不进。前端收到非 2xx 不会改本地状态，
        # 避免"界面显示已审、重开就没了"的静默失败。
        raise web.HTTPInternalServerError(text=f"写入审阅状态失败: {e}")

    return web.json_response({"ok": True, "stem": stem, "marked": marked,
                              "reviewed_count": len(state)})


# --------------------------------------------------------------------------- #
# 触发词批量前置
#
# LoRA 训练要求每条字幕开头都带触发词，此前只能靠外部脚本逐张手工加。这里做成
# 「预览（纯计算）→ 确认 → 一次写完」：写盘语义与 api_caption_save 完全同构
# （_ensure_bak 首次备份 / tmp+replace 原子写 / hist.append 历史），单张失败不中断。
# 行为契约见 openspec/specs/caption-editing/（2026-11-28 归档）。
# --------------------------------------------------------------------------- #

def _trigger_normalize(raw) -> list:
    """逗号 / 换行切分，去空、去重、保序。接受字符串或已切好的列表。

    两种形状都必须收：plan 的 query 参数是字符串，apply 的 JSON body 里前端
    发的是列表。曾只收字符串——列表进来当空处理，用户点应用必得
    400 缺少触发词（测试恰好全用字符串、浏览器验证又拦了请求，两层
    各测各的把形状错配漏了过去）。

    触发词是训练标识符，不改大小写：Kamonbo 与 kamonbo 是两个词，换大小写
    重跑会被判定为「没前置过」再前置一份——这是有意的大小写敏感。
    """
    if isinstance(raw, str):
        parts = re.split(r"[,\n]+", raw)
    elif isinstance(raw, list):
        parts = [str(x) for x in raw]
    else:
        return []
    out, seen = [], set()
    for part in parts:
        word = part.strip()
        if word and word not in seen:
            seen.add(word)
            out.append(word)
    return out


def _trigger_prefixed(text: str, triggers: list) -> bool:
    """字幕开头前 K 个逗号块（K = 触发词个数）已包含全部触发词 → 已前置。

    只看开头：触发词出现在字幕中部不算（规格写明 MUST NOT 依赖全文）。
    顺序无关、大小写敏感、块比前先去首尾空白。
    """
    if not triggers:
        return False
    blocks = [b.strip() for b in text.split(",")[:len(triggers)]]
    return all(t in blocks for t in triggers)


def _trigger_apply(text: str, triggers: list) -> str:
    return ", ".join(triggers) + ", " + text


def _trigger_strip(text: str, triggers: list) -> tuple:
    """移除开头**连续**匹配触发词的逗号块，返回 (new_text, removed_count)。

    前置的逆操作。贪心消耗：从第一块起，块（trim 后）命中任一所填触发词就继续，
    第一个不匹配的块即停。这个契约保证只收回前置上去的内容——错词先于正确词
    出现（`错词, 正确词, …`）时，只填错词即可单独收回、正确词不动。
    绝不碰字幕中部的同名内容词。
    """
    if not triggers:
        return text, 0
    tset = set(triggers)
    blocks = text.split(",")
    i = 0
    while i < len(blocks) and blocks[i].strip() in tset:
        i += 1
    if i == 0:
        return text, 0
    return ",".join(blocks[i:]).lstrip(), i


def _trigger_classify(root: str, triggers: list) -> dict:
    """逐张分类：modified（将前置）/ skipped（开头已含）/ missing（无字幕）。

    纯读。读失败的文件单独进 errors——预览不该因为一张被占用的文件整个失败，
    也不能把它悄悄算成任何一类。
    """
    prepend = {"modified": [], "skipped": [], "missing": [], "errors": []}
    remove = {"matched": [], "unmatched": [], "missing": [], "errors": []}
    for it in _pair(root):
        stem = it["stem"]
        # 注意不能用 _pair 的 has_caption：那是 size>2（列表灯的「待标注」判据），
        # 空字幕会被当成无字幕。这里只看文件存不存在——空字幕前置后就是触发词本身。
        try:
            text = cs.read_caption(root, stem)
        except cs.CaptionNotFound:
            prepend["missing"].append(stem)
            remove["missing"].append(stem)
            continue
        except cs.CaptionError as e:
            detail = str(e) or type(e).__name__
            prepend["errors"].append({"stem": stem, "error": detail})
            remove["errors"].append({"stem": stem, "error": detail})
            continue
        # 已含触发词 → skipped；前置分支原来的 (modified, skipped)[prefixed]
        # 元组下标其实是对的，别再"顺手改对称"把它改反（今天两个方向各反过一次）
        if _trigger_prefixed(text, triggers):
            prepend["skipped"].append(stem)
        else:
            prepend["modified"].append(stem)
        # remove 分支原来的元组下标才是真的反了：strip 到了块（>0）应该进 matched
        if _trigger_strip(text, triggers)[1] > 0:
            remove["matched"].append(stem)
        else:
            remove["unmatched"].append(stem)
    return {"prepend": prepend, "remove": remove}


async def api_trigger_plan(request):
    """批量前置预览：纯计算，不改盘。"""
    root = _dataset_root(request)
    triggers = _trigger_normalize(request.query.get("triggers"))
    if not triggers:
        raise web.HTTPBadRequest(text="缺少触发词")
    return web.json_response({"ok": True, "triggers": triggers,
                              **_trigger_classify(root, triggers)})


async def api_trigger_apply(request):
    """把触发词前置到整个数据集所有字幕的开头。

    执行前重算分类而不是信任前端回传的预览——两次请求之间文件可能变过。
    每张走与 api_caption_save 相同的写盘语义；单张失败记入 failed 继续。
    """
    body = await _json_body(request)
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    _writable_root_of(root)   # 整批写盘：目录必须在配置白名单里
    triggers = _trigger_normalize(body.get("triggers"))
    if not triggers:
        raise web.HTTPBadRequest(text="缺少触发词")

    cls = _trigger_classify(root, triggers)["prepend"]
    result = {"ok": True, "triggers": triggers, "modified": [],
              "skipped": cls["skipped"], "missing": cls["missing"],
              "errors": cls["errors"], "failed": []}
    for stem in cls["modified"]:
        try:
            text = cs.read_caption(root, stem)
            new_text = _trigger_apply(text, triggers)
            cs.save_caption(root, stem, new_text)
        except cs.CaptionError as e:
            result["failed"].append({"stem": stem,
                                     "error": str(e) or type(e).__name__})
            continue
        result["modified"].append(stem)
    return web.json_response(result)


async def api_trigger_remove(request):
    """把触发词从字幕开头连续匹配的块里成批移除——前置的逆操作。

    批量前置直接写盘，编辑器撤销栈管不到磁盘（应用后当前文件重载、撤销栈清空），
    打错触发词必须有成批收回的路。写盘语义与前置完全相同。
    """
    body = await _json_body(request)
    root = os.path.abspath(str(body.get("root") or ""))
    if not os.path.isdir(root):
        raise web.HTTPBadRequest(text="目录无效")
    _writable_root_of(root)
    triggers = _trigger_normalize(body.get("triggers"))
    if not triggers:
        raise web.HTTPBadRequest(text="缺少触发词")

    cls = _trigger_classify(root, triggers)["remove"]
    result = {"ok": True, "triggers": triggers, "modified": [],
              "unmatched": cls["unmatched"], "missing": cls["missing"],
              "errors": cls["errors"], "failed": []}
    for stem in cls["matched"]:
        try:
            text = cs.read_caption(root, stem)
            new_text, _ = _trigger_strip(text, triggers)
            cs.save_caption(root, stem, new_text)
        except cs.CaptionError as e:
            result["failed"].append({"stem": stem,
                                     "error": str(e) or type(e).__name__})
            continue
        result["modified"].append(stem)
    return web.json_response(result)


ROUTES = [
    ("GET", "/caption-editor", page),
    ("GET", "/caption-editor/manage", page_manage),
    # {name:.+} so nested paths like vendor/bootstrap.min.css resolve; a plain {name}
    # would only match a single segment and 404 the vendored assets.
    ("GET", "/caption-editor/web/{name:.+}", static),
    ("GET", "/caption-editor/api/config", api_config),
    ("POST", "/caption-editor/api/config", api_save_config),
    # 环境检查：只读、无参数，路径全部来自本机配置（见 api_env_check）
    ("GET", "/caption-editor/api/env/check", api_env_check),
    ("POST", "/caption-editor/api/env/reveal", api_env_reveal),
    # 模型准备：预设下载/取消/源探测/相似度独立环境（条目白名单，不接收任意路径或 URL）
    ("GET", "/caption-editor/api/setup/status", api_setup_status),
    ("POST", "/caption-editor/api/setup/download", api_setup_download),
    ("POST", "/caption-editor/api/setup/cancel", api_setup_cancel),
    ("POST", "/caption-editor/api/setup/probe-source", api_setup_probe_source),
    ("POST", "/caption-editor/api/setup/similarity-env", api_setup_similarity_env),
    ("GET", "/caption-editor/api/tags/search", api_tags_search),
    ("GET", "/caption-editor/api/tags/lookup", api_tags_lookup),
    ("GET", "/caption-editor/api/tags/info", api_tags_info),
    # 语义索引状态与显式重建（rebuild 立即返回，构建在后台）
    ("GET", "/caption-editor/api/semantic/status", api_semantic_status),
    ("POST", "/caption-editor/api/semantic/rebuild", api_semantic_rebuild),
    # 图像相似度：索引状态/后台构建/参照分数/重复组
    ("GET", "/caption-editor/api/similarity/status", api_similarity_status),
    ("POST", "/caption-editor/api/similarity/build", api_similarity_build),
    ("GET", "/caption-editor/api/similarity/scores", api_similarity_scores),
    ("GET", "/caption-editor/api/similarity/groups", api_similarity_groups),
    ("GET", "/caption-editor/api/favorites", api_favorites),
    ("POST", "/caption-editor/api/favorites/add", api_favorite_add),
    ("POST", "/caption-editor/api/favorites/gloss", api_favorite_gloss),
    ("POST", "/caption-editor/api/favorites/remove", api_favorite_remove),
    ("POST", "/caption-editor/api/favorites/use", api_favorite_use),
    ("GET", "/caption-editor/api/list", api_list),
    # 以文搜图：就地过滤文件列表用
    ("GET", "/caption-editor/api/search", api_search),
    ("GET", "/caption-editor/api/image", api_image),
    ("GET", "/caption-editor/api/thumb", api_thumb),
    ("GET", "/caption-editor/api/thumb/cache", api_thumb_cache),
    ("POST", "/caption-editor/api/thumb/cache/clean", api_thumb_cache_clean),
    ("GET", "/caption-editor/api/caption", api_caption_get),
    ("POST", "/caption-editor/api/caption", api_caption_save),
    ("POST", "/caption-editor/api/restore", api_restore),
    # 版本历史：时间线 + 双栏 diff + 回滚
    ("GET", "/caption-editor/api/history", api_history),
    # 跨文件改动总览（只读）：哪些文件改过、最近改的是哪个
    ("GET", "/caption-editor/api/history/overview", api_history_overview),
    ("GET", "/caption-editor/api/history/diff", api_history_diff),
    ("POST", "/caption-editor/api/history/rollback", api_history_rollback),
    ("POST", "/caption-editor/api/translate", api_translate),
    ("POST", "/caption-editor/api/translate/clear", api_translate_clear),
    # 本地翻译引擎：状态查询不触发加载，加载/卸载是显式动作
    ("GET", "/caption-editor/api/localmt/status", api_localmt_status),
    ("POST", "/caption-editor/api/localmt/load", api_localmt_load),
    ("POST", "/caption-editor/api/localmt/unload", api_localmt_unload),
    # 译文管理页
    ("GET", "/caption-editor/api/translations", api_translations),
    ("POST", "/caption-editor/api/translations/update", api_translation_update),
    ("POST", "/caption-editor/api/translations/delete", api_translation_delete),
    ("POST", "/caption-editor/api/translations/forget", api_translation_forget),
    ("POST", "/caption-editor/api/translations/compact", api_translations_compact),
    ("GET", "/caption-editor/api/translations/export", api_translations_export),
    ("GET", "/caption-editor/api/browse", api_browse),
    # 在系统资源管理器里打开数据集目录（只接受配置里的路径）
    ("POST", "/caption-editor/api/reveal", api_reveal),
    # 一键重新描述当前图（起子进程跑 ToriiGate，串行锁）
    ("POST", "/caption-editor/api/recaption", api_recaption),
    # 重新描述提示词：个性化覆盖（设置弹窗里改，子进程每次启动重读）
    ("GET", "/caption-editor/api/recaption/prompts", api_recaption_prompts_get),
    ("POST", "/caption-editor/api/recaption/prompts", api_recaption_prompts_save),
    # 数据集图片管理：全部写操作走 _writable_root 白名单
    ("POST", "/caption-editor/api/images/add", api_image_add),
    ("POST", "/caption-editor/api/image/delete", api_image_delete),
    ("POST", "/caption-editor/api/image/rename", api_image_rename),
    ("GET", "/caption-editor/api/images/rename-plan", api_rename_plan),
    ("POST", "/caption-editor/api/images/rename-apply", api_rename_apply),
    # 批量删除：plan 只读预览，apply 逐条执行（进回收站，可恢复）
    ("POST", "/caption-editor/api/images/delete-plan", api_delete_plan),
    ("POST", "/caption-editor/api/images/delete-apply", api_delete_apply),
    # 撤销上一次批量删除（从 .caption_trash/<batch>/ 快照恢复）
    ("POST", "/caption-editor/api/images/delete-undo", api_delete_undo),
    # 图片格式转换：单张暂存预览 + 批量只读计划/逐条执行
    ("POST", "/caption-editor/api/image/convert/preview", api_image_convert_preview),
    ("GET", "/caption-editor/api/image/convert/preview", api_image_convert_preview_image),
    ("POST", "/caption-editor/api/image/convert/apply", api_image_convert_apply),
    ("POST", "/caption-editor/api/image/convert/discard", api_image_convert_discard),
    ("POST", "/caption-editor/api/images/convert-plan", api_images_convert_plan),
    ("POST", "/caption-editor/api/images/convert-apply", api_images_convert_apply),
    ("POST", "/caption-editor/api/index/rebuild", api_index_rebuild),
    # 人工审阅标记（与磁盘内容状态正交，存在 <dataset>/.caption_reviewed.json）
    ("POST", "/caption-editor/api/review", api_review),
    # 触发词批量前置：预览纯计算不改盘；执行走 _writable_root + 保存语义
    ("GET", "/caption-editor/api/triggers/plan", api_trigger_plan),
    ("POST", "/caption-editor/api/triggers/apply", api_trigger_apply),
    ("POST", "/caption-editor/api/triggers/remove", api_trigger_remove),
    # 工作流加工：run 只产出暂存，apply 才动磁盘（替换+归档+改索引+清审阅）
    ("POST", "/caption-editor/api/wash/run", api_wash_run),
    ("GET", "/caption-editor/api/wash/preview", api_wash_preview),
    ("POST", "/caption-editor/api/wash/apply", api_wash_apply),
    ("POST", "/caption-editor/api/wash/discard", api_wash_discard),
    ("GET", "/caption-editor/api/wash/staging", api_wash_staging),
]


def register():
    """Attach the routes to ComfyUI's server. Safe to call once at import.

    PromptServer.instance.routes is an aiohttp RouteTableDef. Its `route()` is a
    decorator *factory*: `table.route(method, path)` returns a decorator that must then be
    applied to the handler. Calling `table.route(method, path, handler)` raises TypeError,
    and `add_route` does not exist on RouteTableDef at all.
    """
    from server import PromptServer  # imported late so the module stays testable

    # 老安装升级后把包根下的运行时状态搬进 runtime/。放在这里而不是模块导入时：
    # register() 只在真正挂载路由时调一次，测试直接 import 不会动用户的真实文件。
    _migrate_runtime_files()

    table = PromptServer.instance.routes
    for method, path, handler in ROUTES:
        table.route(method, path)(handler)
