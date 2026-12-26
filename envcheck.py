"""环境检查：本地模型文件、工作流模板与当前运行状态。

这个模块**只读**：`stat` 文件、读前 4 字节、解析 json、读取调用方给的运行快照。
不加载推理模型、不发网络请求、不写盘、不碰显存。

路径与启用状态由 `routes` 按既有规则解析后传入；运行快照也由对象的所有者提供。
本模块不认识配置字段，也不拥有任何模型生命周期。

文件检测与配置启用是两条独立的轴：停用的功能仍如实报告磁盘状态，但不计入当前
配置的问题汇总。运行状态只是快照，不影响文件检测或汇总。
"""

from __future__ import annotations

import os

from . import comfy_client as cc
from . import recaption as rc

STATUS_OK = "ok"
STATUS_WARN = "warn"
STATUS_FAIL = "fail"

GGUF_MAGIC = b"GGUF"

# 体积下限（字节）。取的是「这个模型最薄的量化档也不应该低于」的宽松值 ——
# 目的是抓「下到一半的残文件」与「Git LFS 指针、网页占位文件」这类情况，
# 不是精确判断量化档。**体积问题只报警告**，硬判据是文件头。
MIN_BYTES = {
    "localmt": 1 << 30,        # 1 GiB。Hy-MT3-7B 最薄的量化也在 4 GiB 量级
    "torii": 256 << 20,        # 256 MiB。ToriiGate-0.5 的 Q5_K_L 约 3.6 GiB
    "mmproj": 64 << 20,        # 64 MiB。BF16 mmproj 约 644 MiB
    "similarity_model": 512 << 20,  # 512 MiB。WeMM 0.9B BF16 约 1.9 GB
}


def _human_size(n: int) -> str:
    """给用户看的体积。用 GB 而不是 GiB —— 训练集里的人说的是 GB。"""
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f} GB"
    return f"{n / (1 << 20):.0f} MB"


def _item(item_id: str, name: str, group: str, status: str,
          detail: str, path: str = "", fix: str = "", *, enabled: bool = True,
          runtime: dict | None = None) -> dict:
    """一条检查结论。`fix` 只在启用项需要动手时才给。"""
    return {"id": item_id, "name": name, "group": group, "status": status,
            "detail": detail, "path": path, "fix": fix, "enabled": enabled,
            "runtime": runtime or {"state": "on_demand", "label": "按需运行"}}


def _check_model(item_id: str, name: str, group: str, path: str, min_bytes: int,
                 *, enabled: bool, runtime: dict, fix_hint: str) -> dict:
    """一个 gguf 文件的四步判定：存在 → 可读 → 魔数 → 体积。"""
    suffix = "" if enabled else " · 当前配置未启用"

    if not path:
        return _item(item_id, name, group, STATUS_FAIL,
                     ("配置里没有路径" if enabled else "未配置路径") + suffix, path,
                     fix_hint if enabled else "", enabled=enabled, runtime=runtime)

    if not os.path.isfile(path):
        return _item(item_id, name, group, STATUS_FAIL, "文件不存在" + suffix, path,
                     fix_hint if enabled else "", enabled=enabled, runtime=runtime)

    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError as e:
        return _item(item_id, name, group, STATUS_FAIL,
                     f"无法读取（{type(e).__name__}）{suffix}", path,
                     fix_hint if enabled else "", enabled=enabled, runtime=runtime)

    if head != GGUF_MAGIC:
        fix = ("这个文件可能是下错的文件、或下载中断留下的残片。"
               "重新下载完整的 .gguf 覆盖它。" + fix_hint)
        return _item(item_id, name, group, STATUS_FAIL,
                     f"不是 GGUF 文件（开头是 {head!r}）{suffix}", path,
                     fix if enabled else "", enabled=enabled, runtime=runtime)

    if size < min_bytes:
        fix = ("文件头是对的，但体积远小于常规大小。"
               "确认下载是否中断，必要时重新下载。")
        return _item(item_id, name, group, STATUS_WARN,
                     f"只有 {_human_size(size)}，可能没下载完整{suffix}", path,
                     fix if enabled else "", enabled=enabled, runtime=runtime)

    return _item(item_id, name, group, STATUS_OK,
                 f"已找到 · {_human_size(size)}{suffix}", path,
                 enabled=enabled, runtime=runtime)


def _check_template(item_id: str, name: str, group: str, template_path: str,
                    *, runtime: dict) -> dict:
    """工作流模板：存在性 → JSON → API 格式 → 槽位，复用运行时校验。"""
    custom = bool(template_path)
    shown = template_path or cc.BUILTIN_TEMPLATE
    kind = "自定义模板" if custom else "内置模板"

    try:
        data = cc.load_template(template_path or None)
    except cc.ComfyError as e:
        fix = str(e).replace(shown, "模板文件")
        return _item(item_id, name, group, STATUS_FAIL,
                     f"{kind}不可用", shown, fix, runtime=runtime)

    try:
        slots = cc.resolve_slots(data)
    except cc.ComfyError as e:
        return _item(item_id, name, group, STATUS_FAIL,
                     f"{kind}槽位不完整", shown, str(e), runtime=runtime)

    in_cls = data[slots["input"]].get("class_type", "?")
    out_cls = data[slots["output"]].get("class_type", "?")
    return _item(item_id, name, group, STATUS_OK,
                 f"{kind} · {len(data)} 个节点 · {in_cls} → {out_cls}", shown,
                 runtime=runtime)


def _run_one(builder, *, item_id: str, name: str, group: str, path: str = "",
             **kwargs) -> dict:
    """跑一项检查，任何意外都变成这一项的 `fail`，不带倒整份结果。"""
    try:
        return builder(item_id, name, group, path, **kwargs)
    except Exception as e:  # noqa: BLE001
        return _item(item_id, name, group, STATUS_FAIL,
                     f"检查本身出错（{type(e).__name__}: {e}）", path,
                     enabled=kwargs.get("enabled", True),
                     runtime=kwargs.get("runtime"))


def _site_packages_for(python_path: str) -> str | None:
    """从 venv 的 python 路径推出 site-packages；找不到返回 None。"""
    if not python_path:
        return None
    venv = os.path.dirname(os.path.dirname(os.path.abspath(python_path)))
    direct = os.path.join(venv, "Lib", "site-packages")
    if os.path.isdir(direct):
        return direct
    lib = os.path.join(venv, "lib")
    try:
        for name in sorted(os.listdir(lib)):
            sp = os.path.join(lib, name, "site-packages")
            if os.path.isdir(sp):
                return sp
    except OSError:
        pass
    return None


def _dist_version(site_packages: str, pkg: str) -> str | None:
    """读 *.dist-info 目录名里的版本号，不导入包（保持只读、不花时间）。"""
    prefix = pkg.replace("-", "_") + "-"
    try:
        names = os.listdir(site_packages)
    except OSError:
        return None
    for name in names:
        if not name.endswith(".dist-info"):
            continue
        if name.lower().startswith(prefix.lower()):
            return name[len(prefix):-len(".dist-info")]
    return None


def _check_similarity_env(item_id: str, name: str, group: str, path: str,
                          *, enabled: bool, runtime: dict,
                          required: str = "5.11.0") -> dict:
    """相似度独立 venv：解释器存在 + site-packages 里依赖版本元数据。"""
    fix = "运行 scripts/setup_similarity_env.ps1 创建独立 venv（默认 ComfyUI 根目录 .venv_similarity）。"
    if not path:
        return _item(item_id, name, group, STATUS_FAIL, "未配置解释器路径",
                     path, fix, enabled=enabled, runtime=runtime)
    if not os.path.isfile(path):
        return _item(item_id, name, group, STATUS_FAIL, "解释器不存在", path,
                     fix, enabled=enabled, runtime=runtime)
    sp = _site_packages_for(path)
    if sp is None:
        return _item(item_id, name, group, STATUS_WARN,
                     "解释器已找到，但未找到 venv 的 site-packages，无法确认依赖版本",
                     path, fix, enabled=enabled, runtime=runtime)
    tf = _dist_version(sp, "transformers")
    torch_v = _dist_version(sp, "torch")
    if not tf or tf != required:
        return _item(item_id, name, group, STATUS_FAIL,
                     f"transformers 版本 {tf or '未安装'}，需要 {required}",
                     path, fix, enabled=enabled, runtime=runtime)
    if not torch_v:
        return _item(item_id, name, group, STATUS_FAIL, "未安装 torch", path,
                     fix, enabled=enabled, runtime=runtime)
    return _item(item_id, name, group, STATUS_OK,
                 f"已找到 · transformers {tf} · torch {torch_v}", path,
                 enabled=enabled, runtime=runtime)


def _check_similarity_model(item_id: str, name: str, group: str, path: str,
                            *, enabled: bool, runtime: dict,
                            min_bytes: int, fix_hint: str) -> dict:
    """模型目录：config.json + 至少一个 .safetensors 权重。"""
    if not path:
        return _item(item_id, name, group, STATUS_FAIL, "未配置模型目录", path,
                     fix_hint if enabled else "", enabled=enabled, runtime=runtime)
    if not os.path.isdir(path):
        return _item(item_id, name, group, STATUS_FAIL, "目录不存在", path,
                     fix_hint if enabled else "", enabled=enabled, runtime=runtime)
    cfg = os.path.join(path, "config.json")
    if not os.path.isfile(cfg):
        return _item(item_id, name, group, STATUS_FAIL, "缺少 config.json",
                     path, fix_hint if enabled else "", enabled=enabled,
                     runtime=runtime)
    total = 0
    files = 0
    try:
        for name_ in os.listdir(path):
            if not name_.endswith(".safetensors"):
                continue
            try:
                size = os.path.getsize(os.path.join(path, name_))
            except OSError:
                continue
            if size > 0:
                total += size
                files += 1
    except OSError as e:
        return _item(item_id, name, group, STATUS_FAIL,
                     f"无法读取（{type(e).__name__}）", path,
                     fix_hint if enabled else "", enabled=enabled, runtime=runtime)
    if files == 0:
        return _item(item_id, name, group, STATUS_FAIL,
                     "没有 .safetensors 权重文件", path,
                     fix_hint if enabled else "", enabled=enabled, runtime=runtime)
    if total < min_bytes:
        return _item(item_id, name, group, STATUS_WARN,
                     f"权重只有 {_human_size(total)}（{files} 个文件），可能没下载完整",
                     path, "确认下载是否中断，必要时重新下载。", enabled=enabled,
                     runtime=runtime)
    return _item(item_id, name, group, STATUS_OK,
                 f"已找到 · {files} 个权重文件 · {_human_size(total)}", path,
                 enabled=enabled, runtime=runtime)


def _similarity_runtime(st: dict) -> dict:
    qs = st.get("worker") or {}
    if st.get("build_running"):
        return {"state": "running", "label": "构建索引中"}
    if qs.get("busy"):
        return {"state": "running", "label": "运行中"}
    if qs.get("loaded"):
        remaining = qs.get("unload_in_seconds")
        label = (f"已加载，{remaining:.0f} 秒后卸载" if remaining is not None
                 else "已加载")
        return {"state": "loaded", "label": label}
    return {"state": "on_demand", "label": "按需运行"}


def run_check(*, localmt_model: str, template_path: str,
              localmt_enabled: bool, local_recaption_enabled: bool,
              localmt_status: dict | None, local_recaption_running: bool,
              wash_running: bool, semantic_status: dict | None = None,
              similarity_status: dict | None = None,
              recaption_model: str | None = None,
              recaption_mmproj: str | None = None,
              localmt_min_bytes: int | None = None) -> dict:
    """跑一遍全部检查，返回可直接渲染的结构；从不抛异常。

    semantic_status / similarity_status 由 routes 组装（只读快照）。
    本模块不认识服务地址、不发网络请求——这是检查「只读」边界的一部分。
    """
    default_model, default_mmproj = rc.model_paths()
    model = recaption_model if recaption_model is not None else default_model
    mmproj = recaption_mmproj if recaption_mmproj is not None else default_mmproj
    mt_min_bytes = MIN_BYTES["localmt"] if localmt_min_bytes is None else localmt_min_bytes

    if localmt_status and localmt_status.get("busy"):
        localmt_runtime = {"state": "running", "label": "加载或翻译中"}
    elif localmt_status and localmt_status.get("loaded"):
        remaining = localmt_status.get("unload_in_seconds")
        label = (f"已加载，{remaining:.0f} 秒后卸载" if remaining is not None
                 else "已加载")
        localmt_runtime = {"state": "loaded", "label": label}
    else:
        localmt_runtime = {"state": "on_demand", "label": "按需运行"}

    recaption_runtime = ({"state": "running", "label": "运行中"}
                         if local_recaption_running
                         else {"state": "on_demand", "label": "按需运行"})
    workflow_runtime = ({"state": "running", "label": "运行中"} if wash_running
                        else {"state": "on_demand", "label": "按需运行"})

    models = [
        _run_one(_check_model, item_id="localmt_model", name="本地翻译模型",
                 group="models", path=localmt_model,
                 min_bytes=mt_min_bytes, enabled=localmt_enabled,
                 runtime=localmt_runtime,
                 fix_hint="可在「设置 › 模型准备」一键下载低显存 1.8B 或质量档 7B，"
                          "也可填入本地已有的 .gguf 路径。"),
        _run_one(_check_model, item_id="recaption_model",
                 name="重新描述模型（ToriiGate）", group="models", path=model,
                 min_bytes=MIN_BYTES["torii"], enabled=local_recaption_enabled,
                 runtime=recaption_runtime,
                 fix_hint="把 ToriiGate-0.5_Q5_K_L.gguf 放到 models/LLM/ 下，"
                          "或用环境变量 RECAPTION_MODEL 指定路径。"),
        _run_one(_check_model, item_id="recaption_mmproj",
                 name="重新描述的视觉投影（mmproj）", group="models", path=mmproj,
                 min_bytes=MIN_BYTES["mmproj"], enabled=local_recaption_enabled,
                 runtime=recaption_runtime,
                 fix_hint="把 mmproj_BF16.gguf 放到 models/LLM/ 下，"
                          "或用环境变量 RECAPTION_MMPROJ 指定路径。"
                          "它必须和模型权重来自同一次下载。"),
    ]

    workflows = [_run_one(_check_template, item_id="wash_template",
                          name="工作流模板", group="workflows",
                          path=template_path, runtime=workflow_runtime)]

    groups = [
        {"id": "models", "name": "模型文件", "items": models},
        {"id": "workflows", "name": "工作流模板", "items": workflows},
    ]

    # 图像相似度：环境 + 模型目录。快照缺失（老调用方）时不显示。
    if similarity_status is not None:
        st = similarity_status
        sim_runtime = _similarity_runtime(st)
        required = str(st.get("transformers_required") or "5.11.0")
        sim_items = [
            _run_one(_check_similarity_env, item_id="similarity_env",
                     name="相似度运行环境（独立 venv）", group="similarity",
                     path=str(st.get("python") or ""), enabled=True,
                     runtime=sim_runtime, required=required),
            _run_one(_check_similarity_model, item_id="similarity_model",
                     name="图像相似度模型（WeMM-Embedding-Omni-0.9B）",
                     group="similarity", path=str(st.get("model") or ""),
                     min_bytes=MIN_BYTES["similarity_model"], enabled=True,
                     runtime=sim_runtime,
                     fix_hint="把 WeMM-Embedding-Omni-0.9B 的 BF16 权重"
                              "（config.json + *.safetensors）放进 "
                              "models/LLM/WeMM-Embedding-Omni-0.9B/，"
                              "或在设置 › 图像相似度里改模型目录。"),
        ]
        groups.append({"id": "similarity", "name": "图像相似度",
                       "items": sim_items})

    # 语义检索依赖：能力启用时才出现并计入汇总；停用时如实报告但不算问题。
    semantic_item = _check_semantic(semantic_status)
    if semantic_item is not None:
        groups.append({"id": "semantic", "name": "语义检索",
                       "items": [semantic_item]})

    active = [it for g in groups for it in g["items"] if it["enabled"]]
    summary = {
        "ok": sum(it["status"] == STATUS_OK for it in active),
        "warn": sum(it["status"] == STATUS_WARN for it in active),
        "fail": sum(it["status"] == STATUS_FAIL for it in active),
        "enabled": len(active),
        "disabled": sum(not it["enabled"] for g in groups for it in g["items"]),
        "total": sum(len(g["items"]) for g in groups),
        "healthy": all(it["status"] == STATUS_OK for it in active),
    }
    return {"groups": groups, "summary": summary}


def _check_semantic(st: dict | None) -> dict | None:
    """语义检索条目。st 缺失（routes 判定能力未启用）时返回 None。

    四项事实：服务可达、模型存在、索引状态（就绪 / 缺失 / 过期，过期时
    区分词库更新与模型更换）、是否有后台构建在进行。
    索引缺失/过期只报 warn——下次检索会自动重建，不算环境故障。
    """
    if st is None:
        return None
    enabled = bool(st.get("enabled"))
    base_url = st.get("base_url") or ""
    model = st.get("model") or ""
    group = "semantic"

    if not enabled:
        return _item("semantic", "语义检索（tag 向量索引）", group, STATUS_OK,
                     "当前配置未启用", base_url, enabled=False)

    if not st.get("reachable"):
        return _item("semantic", "语义检索（tag 向量索引）", group, STATUS_FAIL,
                     f"本机嵌入服务不可达：{base_url}", base_url,
                     fix="启动 Ollama（ollama serve），或确认设置里的服务地址。",
                     enabled=True)

    models = st.get("models") or []
    if model and model not in models:
        return _item("semantic", "语义检索（tag 向量索引）", group, STATUS_FAIL,
                     f"服务可达，但缺少嵌入模型：{model}", base_url,
                     fix=f"在终端运行 ollama pull {model}。", enabled=True)

    index = st.get("index") or {}
    state = index.get("state")
    reason = index.get("reason") or ""
    count = int(index.get("count") or 0)
    build = st.get("build") or {}
    if build.get("running"):
        return _item("semantic", "语义检索（tag 向量索引）", group, STATUS_OK,
                     f"索引构建中（原有 {count} 条，构建期间检索仍可用）",
                     base_url, enabled=True)
    if state == "ready":
        return _item("semantic", "语义检索（tag 向量索引）", group, STATUS_OK,
                     f"就绪 · {count} 条", base_url, enabled=True)
    # missing / stale → warn：检索时会自动重建
    if state == "missing":
        detail = "索引尚未构建（首次检索时会在后台重建）"
    elif reason == "model_changed":
        detail = "索引已过期：嵌入模型已更换，下次检索会重建"
    elif reason == "dictionary_changed":
        detail = f"索引已过期：词库已更新，下次检索会增量重建（当前 {count} 条）"
    else:
        detail = f"索引已过期（下次检索会重建，当前 {count} 条）"
    return _item("semantic", "语义检索（tag 向量索引）", group, STATUS_WARN,
                 detail, base_url, enabled=True)
