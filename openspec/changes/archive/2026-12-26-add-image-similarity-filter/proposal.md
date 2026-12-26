# Proposal

## Why

数据集里的近似重复图（同图缩放/压缩/重绘）和同角色、同构图的一批图，现在只能逐张目测。需要一层基于视觉嵌入的相似度筛选：既能以当前图为参照找相似图，也能在全库范围按高阈值列出近似重复组，直接衔接批量清理。

## What Changes

- 新增独立运行环境 `<ComfyUI>/.venv_similarity`（手动执行一次性安装脚本），运行 `tencent/WeMM-Embedding-Omni-0.9B`（BF16、1024 维、`transformers==5.11.0`），与 ComfyUI 共享 venv 隔离。
- 新增子进程 worker：惰性加载、空闲自卸载、构建前卸载本地翻译模型、与重新描述/工作流加工共用 `_recaption_lock`。
- 新增嵌入索引缓存：`runtime/image_embeddings/<root-hash>.npz`，按 `(mtime_ns, size)` 增量重算，后台构建、可手动重建，不写数据集目录。
- 新增接口：`/api/similarity/status`、`/api/similarity/build`、`/api/similarity/scores`、`/api/similarity/groups`。
- 左栏工具栏新增相似度控件（模式：关闭 / 与当前图相似 / 重复组；阈值滑块 + 「相似」「近乎重复」预设；排序：按相似度 / 按编号；参照 chip）；当前图卡片新增「找相似」按钮。
- 重复组模式按组展示，每组编号最小者为代表；批量删除栏新增「每组留首张」。
- 设置页新增「图像相似度」面板（运行环境解释器、模型目录、空闲卸载秒数）；环境检查新增运行环境与模型检查项。
- 本次只做图像↔图像相似度；不接文本→图像检索，不做 pHash 兜底，不做独立浮层列表。

## Capabilities

### New Capabilities

- `image-similarity`: 图像相似度嵌入的模型运行环境、索引缓存、以当前图为参照的筛选与排序、全局重复组视图、与既有筛选规则的耦合、环境检查与设置字段。

### Modified Capabilities

（无）

## Impact

- 后端：新增 `similarity.py`、`similarity_worker.py`；修改 `routes.py`、`envcheck.py`、`config.example.json`。
- 前端：新增 `editor/app-similarity.js`；修改 `editor/core.js`、`editor/app-core.js`、`editor/app-images.js`、`editor/index.html`、`editor/style.css`、`tests/script_order.js`。
- 运维/文档：新增 `scripts/setup_similarity_env.ps1`、README 安装与模型下载说明。
- 测试：新增 `tests/test_similarity.py`；扩充 `tests/test_routes.py`、`tests/test_envcheck.py`、`tests/test_editor_frontend.js`。

## 范围外

- 文本→图像检索（模型支持但不接入）。
- 感知哈希 / SSIM 等像素级兜底。
- 独立浮层相似图列表。
- 自动创建 venv、自动 pip 安装、自动下载模型。
- 自动释放 ComfyUI 画布模型（只卸载本地翻译模型，其余由用户手动保证显存空闲）。
- 复杂聚类算法（重复组采用阈值内单链接聚类）。
