# Design

## D1 模型与运行环境：WeMM-Embedding-Omni-0.9B，独立 venv

- 模型：`tencent/WeMM-Embedding-Omni-0.9B` 的 HF BF16 权重（约 1.9 GB，1024 维，Apache-2.0，`trust_remote_code=True`）。图像单独编码不加 instruction，取默认 1024 维并 L2 归一化。
- 运行环境：`<ComfyUI>/.venv_similarity`（手动执行 `scripts/setup_similarity_env.ps1` 创建），固定 `transformers==5.11.0`（模型处理器加载时硬校验该版本）。不升级 ComfyUI 共享 venv 的 transformers。不放插件 `runtime/`：部分 Windows 安装的 `custom_nodes` 带 Low 完整性标签，其下 exe 以低完整性运行会读不到自己的 `pyvenv.cfg`（实测 venv 无法启动）。
- 模型目录：默认 `<ComfyUI>/models/LLM/WeMM-Embedding-Omni-0.9B/`，可由配置 `similarity_model` 覆盖；`similarity_python` 可覆盖解释器路径。程序不自动联网、不自动 pip install。
- 不用 GGUF：官方 GGUF 链路依赖腾讯定制 llama.cpp 构建且含 POSIX 专属调用，Windows 不可直接使用。

被否决：`Qwen3-VL-Embedding-2B`（质量更高、可直接用共享 venv，但用户明确选择 WeMM 0.9B）；感知哈希（无法覆盖同角色/同构图语义相似）；Ollama（无 WeMM 官方支持）；主进程加载（VRAM 无法按需回收）。

## D2 推理进程：独立 worker 子进程

`similarity_worker.py` 由 `<ComfyUI>/.venv_similarity` 的 Python 以 `-I` 启动，沿用 `localmt_worker.py` 的 stdin/stdout 行协议与协议通道隔离（fd 1 重定向到 stderr）。惰性加载、空闲 120 s 看门狗自退出（`os._exit(0)`）。`ImageSimilarity` 管理器按配置变更重建实例。

构建前调用 `_release_localmt_for_recaption()` 卸载本地翻译引擎释放显存；不调用 ComfyUI `/free`，不碰画布模型。构建任务与重新描述/工作流加工共用 `_recaption_lock`（忙则 409），`_inference_task="similarity"`。

## D3 索引缓存

`runtime/image_embeddings/<sha1(normcase(abspath(root)))>.npz`：
- `stems` / `vectors`(float32, L2) / `mtimes`(int64 ns) / `sizes`(int64) / `model` / `dim` / `preprocess`。
- 增量判据是每张图的 `(mtime_ns, size)`；模型、维度或预处理版本变化整份重建。
- 仅删除/改名导致的行剔除不需要加载模型；有新增/改动图才拉起 worker。
- 后台任务（`asyncio.to_thread` 跑 numpy/子进程 I/O）通过模块级标量快照报告进度；失败保留旧索引并记录 `last_error`。
- 不写数据集目录，不改动任何图片/字幕文件。

## D4 接口

- `GET /api/similarity/status?root=`：只读，返回 python/model 是否存在、索引 `state`(ready/stale/missing) 与 missing/changed/removed 计数、构建进度与错误。
- `POST /api/similarity/build?root=[&force=1]`：校验路径与锁后立即返回，后台构建；`started=false` 表示已在运行。
- `GET /api/similarity/scores?root=&stem=`：返回参照图对全库每张图的余弦相似度（四位小数），要求索引 ready。
- `GET /api/similarity/groups?root=&threshold=`：按阈值做单链接聚类，只返回成员 ≥2 的组，组内按 `(len(stem), stem)` 顺序（编号最小者为首个/代表），每个成员给组内最大相似度分数。

路径校验复用 `_dataset_root`；阈值夹在 [0,1]。索引读有按 `(path, mtime_ns, size)` 的小缓存。

## D5 前端形态

新增 `editor/app-similarity.js`，纯函数放在 `core.js`：

- 模式：`off` / `similar` / `duplicates`。`similar` 锁定参照图（点击「找相似」或选模式时以当前图为参照），之后点击列表其他图不改变参照；参照 chip 显示「参照：stem ×」，× 关闭筛选。
- 「与当前图相似」：参照图始终置顶（100%，标「参照」）；其余按相似度 ≥ 阈值过滤。默认按相似度降序，可切「按编号」；列表行显示百分比。阈值滑块 0.50–0.99，预设「相似」0.75、「近乎重复」0.92；阈值与排序记 `localStorage`。
- 「重复组」：只显示有重复的组，组按规模降序；组头显示「重复组 N 张 · 代表 stem」；组内按编号升序；隐藏单张。批量删除栏显示「每组留首张」，一键勾选当前可见的每组非代表图。
- 图卡片底部操作区新增「找相似」按钮；无当前图时禁用。
- 筛选与搜索、审阅筛选 AND 组合；切换模式/阈值/排序清空批量勾选；筛选生效时禁用左栏拖拽；`step()` 在可见集合内导航；空列表提示区分原因并给「查看全部」清除入口；当前图在重复组模式被隐藏时 toast 说明。
- 当前图「定位到列表」同时清除相似度筛选与搜索、审阅筛选。

## D6 环境检查与设置

- envcheck 只读：检查解释器文件、venv `site-packages` 里的 `transformers` 版本元数据与 `torch` 是否存在、模型目录 `config.json` 与 `.safetensors` 总大小；批量构建运行中/worker 已加载状态由 routes 提供快照。路径只来自配置推导，不接受请求参数；`api_env_reveal` 支持目录型条目的固定 ID。
- 设置页新增「图像相似度」面板：解释器路径、模型目录、空闲卸载秒数（≥10），随「保存设置」落盘，纳入 `settingsDirtyFields`。

## 测试策略

- `test_similarity.py`：纯函数（索引读写/增量计划/分数/单链接分组/阈值边界）+ 用假 worker 脚本跑通 `ImageSimilarity` 协议与错误路径（不依赖 torch/真模型）。
- `test_routes.py`：配置字段独立保存、状态/构建/分数/分组接口、锁忙 409、未就绪 409/404、环境检查条目。
- `test_envcheck.py`：运行环境与模型文件四态、运行快照不影响汇总、只读。
- `test_editor_frontend.js`：纯函数（归一化、过滤排序、分组序号、留首张、空列表文案）与 DOM 渲染/交互桩。
