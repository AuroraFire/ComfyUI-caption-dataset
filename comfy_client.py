"""调用本机 ComfyUI 的 API 格式工作流，加工一张图。

这个模块是**纯客户端**：只用 HTTP 接口（`/upload/image`、`/prompt`、`/history`、
`/view`、`/queue`、`/system_stats`、`/free`），**不 import 任何 ComfyUI 模块**。
理由有三条，缺一条都会让这个模块只能用一次：

1. `folder_paths.get_input_directory()` 就在手边，但用了它就把编辑器绑死在
   "同一进程里的 ComfyUI"上——将来编辑器搬去独立宿主时这段要重写。
2. 走 HTTP 的话，编辑器与"别人写的客户端"走完全一样的路径，出了问题可以拿 curl 复现。
3. 测试可以直接对着一个假 HTTP 服务跑，不需要起真 ComfyUI、不烧显存。

## 只认 API 格式

`POST /prompt` 吃的是 API 格式（节点 id 为键、每项含 `class_type` 与 `inputs`）。
画布存档是 UI 格式（含 `nodes`/`links`/`groups`），**不能直接提交**。
不在代码里做转换：`graphToPrompt` 要处理 links/reroute/bypass/primitive/subgraph
和 widget→input 映射，ComfyUI 前端自己都在反复改那块，跟着实现等于放弃
"ComfyUI 升级不连坐"。用户在前端 `Workflow → Export (API)` 导一次即可。

## 槽位按 class_type 定位，不写死 node id

用户重存一次工作流，node id 就会跳（删一个再加回来 = last_node_id+1）。
所以找节点一律按 `class_type`，宁可多写几行也不留一个会静默失效的映射。
**同一类型出现多个时拒绝执行**——静默取第一个在别人的工作流上表现为
"跑出来完全不是想要的东西"，比报错难查得多。

## 提交前裁掉无关节点

`Export (API)` 会把画布上的东西全带上：`Image Comparer (rgthree)`、`MarkdownNote`、
预览节点。`Image Comparer` 来自第三方插件，目标机器不一定装，留着会让提交因
"节点类型不存在"失败，而它对结果零贡献。所以按**保存链依赖闭包**裁剪。
## 中间文件只落在 ComfyUI 的 temp 目录

**ComfyUI 没有删除已上传文件的公开接口。** 实测：`DELETE /api/assets/{id}` 返回 204
但文件仍在磁盘上（只删数据库引用，见 `app/assets/services/asset_management.py`
的 `delete_asset_reference`）；`/userdata/{file}` 删的是 user 目录。全仓库的
`@ROUTES.delete` 只有这两个。

所以「用完就删」做不到，只能**把中间文件放到由 ComfyUI 自己回收的位置**：

- 输入图上传时带 `type=temp`，提交时把 `image` 写成 `"<name> [temp]"`——
  `folder_paths.annotated_filepath()` 认这个后缀，实测能通过校验并执行。
- 产物把模板里的保存节点换成 `PreviewImage`（输出落在 temp、形状与保存节点一致）。
- temp 目录在 ComfyUI 启动时被 `shutil.rmtree` 清空（`app/assets/lifecycle.py`）。

代价是中间文件要等重启才消失。但**绝不改用 output 目录**：那里没有任何回收机制。
也**绝不去 `os.remove`**：那要 import `folder_paths` 拿路径，等于把编辑器绑死在
「同一进程里的 ComfyUI」上，与换宿主的目标冲突。
"""

from __future__ import annotations

import io
import json
import math
import os
import time

import httpx
from PIL import Image

# 内置工作流。两个都基于同一份 Qwen 9 步管线，只差提示词：
#
# - `wash`（去水印）：用户实测结论（写在原工作流的 MarkdownNote 里）——相比 8 步
#   多一档 0.150000 低噪精修，3 个 seed 上锐度一致提升 7–12%，耗时只多 4 s。
# - `whitebg`（换白底）：同一图结构，提示词改成「背景替换为纯白、主体不变」。
#
# 注意 data/workflows/ 下这两份是 API 格式；wash_api.json（scripts/lora-dataset/）
# 是 8 步版且文本编码器/缓存 dtype 都是旧的，不要拿它当模板。
#
# 模板路径知识只在这里：routes 的配置读写、envcheck 的模板检查都从这里取，
# 不在别处拼 "qwen_*.api.json" 这类文件名。
_BUILTIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "workflows")

BUILTIN_WORKFLOWS = {
    "wash": {
        "label": "去水印",
        "template_name": "Qwen 洗图 9 步版",
        "file": "qwen_wash_9step.api.json",
        "desc": "去除水印、文字、链接与角标；9 步版比 8 步多一档低噪精修。",
    },
    "whitebg": {
        "label": "换白底",
        "template_name": "Qwen 换白底 9 步版",
        "file": "qwen_whitebg_9step.api.json",
        "desc": "把背景替换为纯白色，主体与细节保持不变；与洗图共用同一套 9 步管线。",
    },
    "localedit": {
        "label": "局部编辑",
        "template_name": "Qwen 局部编辑 9 步版",
        "file": "qwen_localedit_9step.api.json",
        "desc": "画笔或矩形标记区域，每个区域一句指令；区域外按原图合成。",
    },
}
DEFAULT_WORKFLOW = "wash"
# 向后兼容：旧代码/测试把「内置模板」理解成唯一的去水印模板。
BUILTIN_TEMPLATE = os.path.join(_BUILTIN_DIR, BUILTIN_WORKFLOWS[DEFAULT_WORKFLOW]["file"])


def builtin_path(workflow: str) -> str:
    """内置工作流 id → 模板绝对路径。未知 id 返回空串（由调用方报错）。"""
    item = BUILTIN_WORKFLOWS.get(str(workflow or "").strip().lower())
    return os.path.join(_BUILTIN_DIR, item["file"]) if item else ""


def workflow_catalog(custom_path: str = "") -> list[dict]:
    """给界面用的工作流目录。`custom` 项始终列出，`available` 表示路径是否已配置。"""
    items = []
    for wid, meta in BUILTIN_WORKFLOWS.items():
        items.append({
            "id": wid,
            "label": meta["label"],
            "template_name": meta["template_name"],
            "file": meta["file"],
            "path": os.path.join(_BUILTIN_DIR, meta["file"]),
            "builtin": True,
            "available": True,
            "desc": meta["desc"],
        })
    custom = str(custom_path or "").strip()
    items.append({
        "id": "custom",
        "label": "自定义模板",
        "template_name": os.path.splitext(os.path.basename(custom))[0] if custom else "",
        "file": os.path.basename(custom) if custom else "",
        "path": custom,
        "builtin": False,
        "available": bool(custom),
        "desc": "使用在设置里指定的 API 格式工作流文件。" if custom
                else "还没有指定模板路径，填写后才能选择。",
    })
    return items


# 槽位：按 class_type 找。保存节点有多个候选，取第一个存在的类型。
INPUT_CLASSES = ("LoadImage",)
# 产物节点：优先找保存节点（用户导出时通常就是它），找不到再退到 PreviewImage
# ——后者本身就是写 temp 的预览节点，行为与我们的替换目标一致。
OUTPUT_CLASSES = ("SaveImageAdvanced", "SaveImage")
OUTPUT_FALLBACK_CLASSES = ("PreviewImage",)
SEED_CLASSES = ("RandomNoise",)

# 输入图在 ComfyUI 临时目录里的文件名前缀。带前缀便于识别是谁留下的，
# 本次结束后留在 temp 里由 ComfyUI 启动清理带走。
TEMP_PREFIX = "_caption_wash_"

# 上传目标：temp 而非 input。input 目录没有任何回收机制，temp 会在启动时清空。
UPLOAD_TYPE = "temp"
# LoadImage 的路径后缀，让 folder_paths 去 temp 目录找文件。
TEMP_SUFFIX = " [temp]"

# 产物节点：把保存节点换成 PreviewImage，使输出落在 temp 而不是 output。
# 两者的 history.outputs 形状一致（outputs.<id>.images[0]），取回逻辑不用分叉。
PREVIEW_CLASS = "PreviewImage"

DEFAULT_TIMEOUT = 300          # 单张硬超时。8 GB 卡实测 60–70 s，留足余量
POLL_INTERVAL = 2.0
# 产物最小尺寸。**不按字节数判**：PNG 是无损压缩，一张 256×256 的纯色图合法地
# 只有 761 字节（实测），拿"小于 N KB 就不像图片"当判据会把正常产物拒掉。
# 判据是"能解析出正尺寸"，字节数只挡空响应。
MIN_OUTPUT_BYTES = 64
MIN_OUTPUT_SIDE = 16           # 小于这个尺度的产物一定是错的


class ComfyError(Exception):
    """所有对外错误的统一类型。消息直接给用户看，所以必须自带排查线索。"""


# --------------------------------------------------------------------------- #
# 连接层
# --------------------------------------------------------------------------- #

def normalize_base_url(base_url: str) -> str:
    """只做去尾斜杠。不自动补端口、不自动补 /v1 —— 填错时错误里带最终 URL 更好查。"""
    return str(base_url or "").strip().rstrip("/")


def _client(base_url: str, timeout: float) -> httpx.Client:
    return httpx.Client(base_url=normalize_base_url(base_url), timeout=timeout)


def _http_error(action: str, url: str, e: Exception) -> ComfyError:
    """把 httpx 异常转成可读错误。不输出异常原文——它可能带请求头。"""
    return ComfyError(
        f"{action}失败（{type(e).__name__}）：{url}\n"
        f"请确认 ComfyUI 已启动、地址配置正确。")


def server_alive(base_url: str, timeout: float = 10) -> bool:
    """ComfyUI 是否还响应。OOM 后进程可能挂着但不再响应，所以单独探一次。

    只用于**判断错误类型**，不用于重试——重试会让超时错误拖得更久。
    """
    try:
        with _client(base_url, timeout) as c:
            r = c.get("/system_stats")
            return r.status_code == 200
    except Exception:  # noqa: BLE001
        return False


def queue_idle(base_url: str, timeout: float = 8) -> bool:
    """队列是否空闲（既没有在跑的，也没有等待中的）。

    编辑器里不排队等：用户可能正在画布上跑整批，等待时间不可预测，
    界面上表现为"点了没反应"。明确拒绝让人自己决定等还是放弃。

    超时给得短（8 s）：ComfyUI 被某个节点卡住主循环时（实测 `easy sleep`
    这类节点会让整个事件循环停住），`/queue` 也不响应。那种情况下等 15 s
    再报「查询队列失败」不如早点告诉用户「服务没响应，可能正忙」。
    """
    url = normalize_base_url(base_url) + "/queue"
    try:
        with _client(base_url, timeout) as c:
            r = c.get("/queue")
            r.raise_for_status()
            data = r.json()
    except Exception as e:  # noqa: BLE001
        if not server_alive(base_url, timeout=3):
            raise ComfyError(
                f"ComfyUI 没有响应（{type(e).__name__}）。\n"
                f"可能是它正忙、或某个节点卡住了主循环；也可能是服务已退出。"
                f"请去画布看看状态再重试。") from None
        raise _http_error("查询队列", url, e) from None
    running = data.get("queue_running") or []
    pending = data.get("queue_pending") or []
    return not running and not pending


def free_cache(base_url: str, timeout: float = 30) -> bool:
    """请求 ComfyUI 释放显存缓存。失败只返回 False，由调用方决定要不要提。"""
    try:
        with _client(base_url, timeout) as c:
            c.post("/free", json={"unload_models": False, "free_memory": True})
        return True
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------- #
# 模板：加载、校验、裁剪、槽位
# --------------------------------------------------------------------------- #

def load_template(path: str | None = None) -> dict:
    """读模板并校验是 API 格式。

    `path` 为空时用内置模板；非空但文件缺失/非法时**报错而不是回退**——
    用户配了路径就认为那是生效的，静默回退会让人以为自己的模板在跑。
    """
    using_builtin = not path
    p = BUILTIN_TEMPLATE if using_builtin else path
    if not os.path.isfile(p):
        raise ComfyError(f"工作流模板不存在：{p}")
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise ComfyError(f"工作流模板无法解析：{p}\n{e}") from None

    if not isinstance(data, dict) or not data:
        raise ComfyError(f"工作流模板内容为空或不是对象：{p}")

    # UI 格式（画布存档）的特征：顶层有 nodes 数组、节点项没有 class_type。
    if isinstance(data.get("nodes"), list):
        raise ComfyError(
            f"这个文件是画布存档（UI 格式），不能直接提交：{p}\n"
            f"请在 ComfyUI 前端打开该工作流，用 Workflow → Export (API) 另存一份，"
            f"再把设置里的模板路径指向新文件。")

    bad = [k for k, v in data.items() if not isinstance(v, dict) or "class_type" not in v]
    if bad:
        raise ComfyError(
            f"工作流模板不是 API 格式：{p}\n"
            f"这些节点缺 class_type：{', '.join(map(str, bad[:5]))}\n"
            f"请在 ComfyUI 前端用 Workflow → Export (API) 重新导出。")
    return data


def find_nodes(data: dict, class_type: str) -> list[str]:
    """返回所有匹配 class_type 的节点 id（字符串）。"""
    return [nid for nid, n in data.items()
            if isinstance(n, dict) and n.get("class_type") == class_type]


def _pick_one(data: dict, classes: tuple[str, ...], role: str) -> tuple[str, str]:
    """在候选类型里找出唯一的那个节点。返回 (node_id, class_type)。

    多个候选一律报错并列出 id：此时没有可靠办法知道哪个是"要用的那个"。
    """
    found = [(nid, ct) for ct in classes for nid in find_nodes(data, ct)]
    if not found:
        raise ComfyError(
            f"模板里找不到{role}节点（期望类型：{' / '.join(classes)}）。\n"
            f"检查模板是否漏了这个节点，或保存节点是不是别的类型。")
    if len(found) > 1:
        listing = "、".join(f"#{nid}({ct})" for nid, ct in found)
        raise ComfyError(
            f"模板里有 {len(found)} 个{role}节点，无法确定用哪一个：{listing}\n"
            f"请删掉多余的，或另存一份只含一个{role}的工作流。")
    return found[0]


def resolve_slots(data: dict) -> dict:
    """把槽位解析成节点 id。"""
    in_id, _ = _pick_one(data, INPUT_CLASSES, "输入图")
    # 产物节点：先找保存节点，没有就接受 PreviewImage（用户可能导出的就是预览版）。
    #
    # 先数个数再决定要不要回退，而不是 `except ComfyError: 回退`：用 except 会把
    # 「有多个保存节点」的歧义错误一起吞掉，转去查 PreviewImage，于是用户看到
    # 「找不到输出节点（期望类型：PreviewImage）」——与事实相反，他明明有两个
    # 保存节点。歧义必须原样传出去：规格要求同类多个时 MUST 拒绝并说明歧义。
    if any(find_nodes(data, ct) for ct in OUTPUT_CLASSES):
        out_id, _ = _pick_one(data, OUTPUT_CLASSES, "保存")
    else:
        out_id, _ = _pick_one(data, OUTPUT_FALLBACK_CLASSES, "输出")
    seeds = [(nid, ct) for ct in SEED_CLASSES for nid in find_nodes(data, ct)]
    if len(seeds) > 1:
        listing = "、".join(f"#{nid}" for nid, _ in seeds)
        raise ComfyError(f"模板里有多个随机种子节点：{listing}，无法确定用哪一个。")
    return {"input": in_id, "output": out_id,
            "seed": seeds[0][0] if seeds else None}


def edit_canvas_size(width: int, height: int, resolution: int = 1024) -> tuple[int, int]:
    """与官方 `TextEncodeQwenImage21` 一致的参考图尺寸：约 resolution² 面积、
    保持宽高比、32 对齐。源 latent 要先缩到这个尺寸，才能和参考 latent 对齐。"""
    ratio = width / height
    w = max(32, round(math.sqrt(resolution * resolution * ratio) / 32) * 32)
    h = max(32, round(math.sqrt(resolution * resolution / ratio) / 32) * 32)
    return int(w), int(h)


def resolve_local_edit_slots(data: dict) -> dict:
    """局部编辑模板的槽位：按 LoadImage 的 `_meta.title` 区分三张输入图。

    不能用「第几个 LoadImage」：用户以后调整模板顺序时那是静默失效。
    标题约定写在模板里：`source` / `marked` / `mask`。
    """
    def _one_by_title(class_type: str, title: str, role: str) -> str:
        found = [
            nid for nid, node in data.items()
            if isinstance(node, dict)
            and node.get("class_type") == class_type
            and str((node.get("_meta") or {}).get("title") or "").strip() == title
        ]
        if len(found) != 1:
            raise ComfyError(
                f"局部编辑模板需要恰好一个 title={title} 的 {class_type} 节点（{role}），"
                f"实际找到 {len(found)} 个。")
        return found[0]

    source = _one_by_title("LoadImage", "source", "原图")
    marked = _one_by_title("LoadImage", "marked", "标记图")
    mask = _one_by_title("LoadImageMask", "mask", "mask")
    encoder, _ = _pick_one(data, ("TextEncodeQwenImage21",), "Qwen 文本编码")

    # 编码节点必须真的接着这三张图；否则我们注入的文件名不会被模型看见。
    enc_inputs = data[encoder].get("inputs") or {}
    if enc_inputs.get("images.image_1") != [source, 0]:
        raise ComfyError("局部编辑模板的 images.image_1 没有接到 source 节点。")
    if enc_inputs.get("images.image_2") != [marked, 0]:
        raise ComfyError("局部编辑模板的 images.image_2 没有接到 marked 节点。")

    # 源 latent 必须先缩到与参考图相同的画布，再套 noise_mask；否则采样从
    # 空 latent 或尺寸不一致的 latent 开始，区域外/主体会错位。
    scale, _ = _pick_one(data, ("ImageScale",), "画布缩放")
    vae_encode, _ = _pick_one(data, ("VAEEncode",), "源图编码")
    set_mask, _ = _pick_one(data, ("SetLatentNoiseMask",), "mask 应用")
    if (data[scale].get("inputs") or {}).get("image") != [source, 0]:
        raise ComfyError("局部编辑模板的 ImageScale 没有接 source。")
    if (data[vae_encode].get("inputs") or {}).get("pixels") != [scale, 0]:
        raise ComfyError("局部编辑模板的 VAEEncode 没有接 ImageScale。")
    set_inputs = data[set_mask].get("inputs") or {}
    if set_inputs.get("samples") != [vae_encode, 0] or set_inputs.get("mask") != [mask, 0]:
        raise ComfyError("局部编辑模板的 SetLatentNoiseMask 没有接 VAEEncode / mask。")

    if any(find_nodes(data, ct) for ct in OUTPUT_CLASSES):
        out_id, _ = _pick_one(data, OUTPUT_CLASSES, "保存")
    else:
        out_id, _ = _pick_one(data, OUTPUT_FALLBACK_CLASSES, "输出")
    seeds = [(nid, ct) for ct in SEED_CLASSES for nid in find_nodes(data, ct)]
    if len(seeds) > 1:
        listing = "、".join(f"#{nid}" for nid, _ in seeds)
        raise ComfyError(f"模板里有多个随机种子节点：{listing}，无法确定用哪一个。")
    return {"source": source, "marked": marked, "mask": mask,
            "encoder": encoder, "scale": scale, "output": out_id,
            "seed": seeds[0][0] if seeds else None}


def _is_link_value(v) -> str | None:
    """形如 ["2", 0] 的值是节点连接，返回上游节点 id；否则 None。

    判据只看形状。ComfyUI 的连接值永远是 [字符串 id, 整数槽位]，
    但用户的模板里也可能真的填一个两元素列表当普通值——所以调用方必须
    再核对这个 id 在节点表里存在（见 prune_to_output）。
    """
    if (isinstance(v, list) and len(v) == 2
            and isinstance(v[0], str) and isinstance(v[1], int)
            and not isinstance(v[1], bool)):
        return v[0]
    return None


def prune_to_output(data: dict, output_id: str) -> dict:
    """只保留保存节点及其全部上游，丢掉对比器、便签这类展示节点。

    按依赖关系算，不按类型名单硬编码——用户的模板可以任意组织。

    误判防护：`["1", 0]` 这种形状既可能是连接，也可能是用户填的普通值。
    只有当 id 在节点表里存在时才当成连接，否则当普通值忽略。
    """
    keep: set[str] = set()
    stack = [output_id]
    while stack:
        nid = stack.pop()
        if nid in keep or nid not in data:
            continue
        keep.add(nid)
        node = data[nid]
        for v in (node.get("inputs") or {}).values():
            up = _is_link_value(v)
            if up is not None and up in data:
                stack.append(up)

    # 只留保存链。注意空字典也要能返回（保存节点孤立时不报错，交给执行阶段暴露）。
    return {nid: data[nid] for nid in keep}


# --------------------------------------------------------------------------- #
# 投递与执行
# --------------------------------------------------------------------------- #

def upload_image(base_url: str, image_path: str, timeout: float = 60) -> str:
    """把图片送进 ComfyUI 的**临时目录**，返回**实际文件名**。

    落在 temp 而不是 input：ComfyUI 没有删除已上传文件的公开接口，而 temp 目录
    会在服务启动时被整体清空——这是唯一能保证「不长期堆积」的位置。

    `upload/image` 在 `overwrite` 缺省时会改名避让同名（`name (1).jpg`），
    所以显式传 `overwrite=true`，并且必须用响应里的 `name` 而不是猜原名。
    """
    stem, ext = os.path.splitext(os.path.basename(image_path))
    temp_name = f"{TEMP_PREFIX}{stem}{ext}"
    url = normalize_base_url(base_url) + "/upload/image"
    try:
        with open(image_path, "rb") as f:
            blob = f.read()
    except OSError as e:
        raise ComfyError(f"读取图片失败：{image_path}\n{e}") from None

    try:
        with _client(base_url, timeout) as c:
            r = c.post("/upload/image",
                       files={"image": (temp_name, blob, "application/octet-stream")},
                       data={"overwrite": "true", "type": UPLOAD_TYPE})
            r.raise_for_status()
            data = r.json()
    except Exception as e:  # noqa: BLE001
        raise _http_error("上传图片", url, e) from None

    name = data.get("name")
    if not name:
        raise ComfyError(f"上传图片后没有拿到文件名：{url}\n响应：{str(data)[:200]}")
    return name


def submit(base_url: str, prompt: dict, timeout: float = 60) -> str:
    """提交并返回 prompt_id。校验失败（node_errors）直接报错，不进入轮询。"""
    url = normalize_base_url(base_url) + "/prompt"
    try:
        with _client(base_url, timeout) as c:
            r = c.post("/prompt", json={"prompt": prompt, "client_id": "caption-editor"})
            if r.status_code == 400:
                # 400 是校验失败，响应体里有具体原因，比 raise_for_status 有用
                raise ComfyError(f"ComfyUI 拒绝了这个工作流：{_error_summary(r)}")
            r.raise_for_status()
            data = r.json()
    except ComfyError:
        raise
    except Exception as e:  # noqa: BLE001
        raise _http_error("提交工作流", url, e) from None

    node_errors = data.get("node_errors")
    if node_errors:
        raise ComfyError(f"工作流校验失败：{json.dumps(node_errors, ensure_ascii=False)[:400]}")
    pid = data.get("prompt_id")
    if not pid:
        raise ComfyError(f"提交后没有拿到 prompt_id：{str(data)[:300]}")
    return pid


def _error_summary(resp: httpx.Response) -> str:
    """从 error 响应里抠出能看的说明。"""
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return (resp.text or "")[:300]
    if isinstance(data, dict):
        node_errors = data.get("node_errors")
        if node_errors:
            return json.dumps(node_errors, ensure_ascii=False)[:400]
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("details") or err)[:400]
        if err:
            return str(err)[:400]
    return json.dumps(data, ensure_ascii=False)[:400]


def wait(base_url: str, prompt_id: str, timeout: float = DEFAULT_TIMEOUT,
         poll_interval: float = POLL_INTERVAL) -> dict:
    """轮询到执行完成，返回 history 条目。

    超时后**再探一次服务是否存活**，把"服务还活着但算得慢"与"服务已经崩了"
    区分成两种提示——前者让用户去画布看进度，后者让用户重启。
    """
    deadline = time.time() + timeout
    url = normalize_base_url(base_url) + f"/history/{prompt_id}"
    while time.time() < deadline:
        try:
            with _client(base_url, 20) as c:
                r = c.get(f"/history/{prompt_id}")
                r.raise_for_status()
                hist = r.json()
        except Exception:  # noqa: BLE001
            # 单次查询失败不足以断定服务崩了，但连续失败通常就是崩了。
            if not server_alive(base_url):
                raise ComfyError(
                    "ComfyUI 在执行期间失去响应，可能已崩溃（常见原因是显存不足）。\n"
                    "请重启 ComfyUI 后重试。") from None
            time.sleep(poll_interval)
            continue

        entry = hist.get(prompt_id) if isinstance(hist, dict) else None
        if entry:
            status = entry.get("status") or {}
            if status.get("status_str") == "error":
                raise ComfyError(f"执行出错：{_execution_error(status)}")
            return entry
        time.sleep(poll_interval)

    if server_alive(base_url):
        raise ComfyError(
            f"执行超过 {int(timeout)} 秒仍未完成。\n"
            f"ComfyUI 仍在响应——去画布看看是不是卡在某个节点，或队列里排了别的任务。")
    raise ComfyError(
        f"执行超过 {int(timeout)} 秒，且 ComfyUI 已不再响应。\n"
        f"可能已崩溃（常见原因是显存不足），请重启后重试。")


def _execution_error(status: dict) -> str:
    """从 history.status.messages 里取执行异常说明。"""
    msgs = status.get("messages") or []
    for m in reversed(msgs):
        if isinstance(m, list) and len(m) >= 2 and m[0] == "execution_error":
            info = m[1] if isinstance(m[1], dict) else {}
            detail = info.get("exception_message") or info.get("message") or ""
            node = info.get("node_type") or info.get("node_id") or ""
            return (f"[{node}] {detail}" if node else str(detail))[:400] or "（服务端未提供原因）"
    return "（服务端未提供原因）"


def fetch_output(base_url: str, history_entry: dict, output_id: str,
                 timeout: float = 180) -> tuple[bytes, tuple[int, int]]:
    """取回产物二进制并校验是能解析的图片。返回 (bytes, (w, h))。

    先看指定保存节点的 outputs，再退而找任意含 images 的输出——有些保存节点
    把自己的产出挂在别的键上。产物坏了就报错，绝不让坏文件去覆盖用户的原图。
    """
    images = ((history_entry.get("outputs") or {}).get(output_id) or {}).get("images") or []
    if not images:
        for out in (history_entry.get("outputs") or {}).values():
            if isinstance(out, dict) and out.get("images"):
                images = out["images"]
                break
    if not images:
        raise ComfyError("执行完成但输出里没有图片。检查保存节点是否接好了、"
                         "或模板的保存节点类型是否被支持。")

    img = images[0]
    # type 用响应里给的值：我们的产物由 PreviewImage 产出，是 "temp"。
    # 兜底写 temp 而不是 output——本流程的产物一定不在 output 里。
    params = {"filename": img.get("filename", ""),
              "subfolder": img.get("subfolder", "") or "",
              "type": img.get("type") or "temp"}
    url = normalize_base_url(base_url) + "/view"
    try:
        with _client(base_url, timeout) as c:
            r = c.get("/view", params=params)
            r.raise_for_status()
            blob = r.content
    except Exception as e:  # noqa: BLE001
        raise _http_error("取回结果图", url, e) from None

    if len(blob) < MIN_OUTPUT_BYTES:
        raise ComfyError(f"取回的结果为空或几乎为空（{len(blob)} 字节）。")
    try:
        with Image.open(io.BytesIO(blob)) as im:
            im.load()
            size = im.size
    except Exception as e:  # noqa: BLE001
        raise ComfyError(f"取回的内容不是可解析的图片（{type(e).__name__}）。") from None
    if not size or size[0] < MIN_OUTPUT_SIDE or size[1] < MIN_OUTPUT_SIDE:
        raise ComfyError(f"取回的结果图尺寸异常：{size[0]}×{size[1]}。")
    return blob, size


# --------------------------------------------------------------------------- #
# 串起来
# --------------------------------------------------------------------------- #

def _to_preview_node(node: dict) -> dict:
    """把保存节点改写成 PreviewImage，只改内存副本。

    为什么改：保存节点写 output 目录，那里没有任何回收机制；PreviewImage 写 temp，
    而 temp 在 ComfyUI 启动时被清空。两者的 history.outputs 形状一致，
    所以 `fetch_output` 不需要分叉。

    只保留 `images` 这一个输入——PreviewImage 的 schema 就只要它，
    多余的 `filename_prefix` / `format.*` 传过去会被当成未知输入。
    """
    return {"class_type": PREVIEW_CLASS,
            "inputs": {"images": node["inputs"].get("images")}}


def build_prompt(template: dict, slots: dict, uploaded_name: str,
                 seed: int | None = None) -> dict:
    """在裁剪后的模板副本上注入输入图与种子，返回可直接提交的 dict。"""
    prompt = json.loads(json.dumps(prune_to_output(template, slots["output"])))

    # 输入图：加 [temp] 后缀让 folder_paths 去临时目录找。
    prompt[slots["input"]]["inputs"]["image"] = uploaded_name + TEMP_SUFFIX

    # 产物：保存节点换成 PreviewImage，使输出落在 temp。
    if prompt[slots["output"]]["class_type"] != PREVIEW_CLASS:
        prompt[slots["output"]] = _to_preview_node(prompt[slots["output"]])
        # 换成 PreviewImage 后仍然是同一个节点 id，所以 fetch_output 照旧按 id 取。

    if slots.get("seed") and seed is not None:
        prompt[slots["seed"]]["inputs"]["noise_seed"] = int(seed)
    return prompt


def build_local_edit_prompt(template: dict, slots: dict, source_name: str,
                            marked_name: str, mask_name: str, prompt_text: str,
                            canvas_size: tuple[int, int] | None = None,
                            seed: int | None = None) -> dict:
    """注入三张临时图、画布尺寸与区域提示词，返回可直接提交的 dict。"""
    prompt = json.loads(json.dumps(prune_to_output(template, slots["output"])))
    for key, name in (("source", source_name), ("marked", marked_name),
                      ("mask", mask_name)):
        prompt[slots[key]]["inputs"]["image"] = name + TEMP_SUFFIX
    prompt[slots["encoder"]]["inputs"]["prompt"] = prompt_text
    if canvas_size:
        prompt[slots["scale"]]["inputs"]["width"] = int(canvas_size[0])
        prompt[slots["scale"]]["inputs"]["height"] = int(canvas_size[1])
    if prompt[slots["output"]]["class_type"] != PREVIEW_CLASS:
        prompt[slots["output"]] = _to_preview_node(prompt[slots["output"]])
    if slots.get("seed") and seed is not None:
        prompt[slots["seed"]]["inputs"]["noise_seed"] = int(seed)
    return prompt


def run_local_edit(base_url: str, source_path: str, marked_path: str,
                   mask_path: str, prompt_text: str, *,
                   template_path: str | None = None, seed: int | None = None,
                   timeout: float = DEFAULT_TIMEOUT,
                   check_queue: bool = True) -> dict:
    """局部编辑完整流程：上传原图 / 标记图 / mask，提交并取回结果。"""
    tpl = template_path or builtin_path("localedit")
    template = load_template(tpl)
    slots = resolve_local_edit_slots(template)   # 早失败：不给队列发无用的活

    if check_queue and not queue_idle(base_url):
        raise ComfyError("ComfyUI 正忙（队列里有任务在跑或等待）。\n"
                         "为避免排在你自己的生成任务后面干等，这次没有提交。"
                         "等画布空闲后再试。")

    try:
        with Image.open(source_path) as im:
            source_size = im.size
    except Exception as e:  # noqa: BLE001
        raise ComfyError(f"读取原图尺寸失败：{type(e).__name__}") from None
    canvas_size = edit_canvas_size(*source_size)

    source_name = upload_image(base_url, source_path)
    marked_name = upload_image(base_url, marked_path)
    mask_name = upload_image(base_url, mask_path)
    prompt = build_local_edit_prompt(
        template, slots, source_name, marked_name, mask_name, prompt_text,
        canvas_size=canvas_size, seed=seed)
    pid = submit(base_url, prompt)
    entry = wait(base_url, pid, timeout=timeout)
    blob, size = fetch_output(base_url, entry, slots["output"])
    return {"blob": blob, "size": size, "prompt_id": pid, "template": tpl}


def run_image(base_url: str, image_path: str, *, template_path: str | None = None,
              seed: int | None = None, timeout: float = DEFAULT_TIMEOUT,
              check_queue: bool = True) -> dict:
    """完整单张流程。返回 {blob, size, prompt_id, template}。

    调用方负责显存协调（先卸载本地翻译模型）——那属于宿主层的取舍，
    不该埋在这个纯客户端里。
    """
    template = load_template(template_path)
    slots = resolve_slots(template)          # 早失败：不给队列发无用的活

    if check_queue and not queue_idle(base_url):
        raise ComfyError("ComfyUI 正忙（队列里有任务在跑或等待）。\n"
                         "为避免排在你自己的生成任务后面干等，这次没有提交。"
                         "等画布空闲后再试。")

    uploaded = upload_image(base_url, image_path)
    prompt = build_prompt(template, slots, uploaded, seed=seed)
    pid = submit(base_url, prompt)
    entry = wait(base_url, pid, timeout=timeout)
    blob, size = fetch_output(base_url, entry, slots["output"])
    return {"blob": blob, "size": size, "prompt_id": pid,
            "template": template_path or BUILTIN_TEMPLATE}
