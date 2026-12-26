---
paths:
  - "recaption.py"
  - "localmt.py"
  - "localmt_worker.py"
  - "openai_client.py"
  - "translate.py"
  - "semantic.py"
  - "similarity.py"
  - "similarity_worker.py"
  - "comfy_client.py"
  - "localedit.py"
  - "envcheck.py"
  - "routes.py"
  - "config.example.json"
  - "scripts/setup_similarity_env.ps1"
  - "model_catalog.py"
  - "model_setup.py"
  - "data/workflows/*.json"
---

# 模型与外部运行时规则

完整原理、路径与测试索引见 [docs/RUNTIME.md](../../docs/RUNTIME.md)。

## 推理锁与显存协调

- `routes._recaption_lock` + `_inference_task` 串行化本地重描述、API 重描述、工作流加工和相似度构建；占用时新任务返回 409（相似度构建另有 `_sim_build.running`）。`_inference_task` 取值 `recaption_local` / `recaption_api` / `wash` / `similarity`，环境检查据此点亮运行状态，不要凭锁忙推断。
- 本地重描述、工作流加工、相似度构建前调用 `_release_localmt_for_recaption()` 卸载本地翻译模型（相似度只有 `todo` 非空时才需要启动模型，仅剔除/改名不要卸载）；卸载失败只记日志，不阻断主任务；API 重描述在服务端推理，**不**卸载本地翻译模型。
- 8 GB 卡上 ToriiGate、Hy-MT3、相似度模型与 ComfyUI 画布模型会争显存；不要依赖 Windows 换页。`localmt` 预检阈值默认 5.8 GB（实测），可由预设阈值或 `localmt_min_free_vram_gb` 覆盖（`0` = 跳过预检，界面标为估算时须如实说明）；重描述与相似度没有对称预检，因为它们没有降级路径。相似度构建不调用 ComfyUI `/free`，不自动装依赖或从非白名单源下载模型；队列忙在拿锁/卸载之前拒绝。
- 模型下载只走 `model_catalog.py` 的白名单条目与 pin 死的 commit + SHA256（`model_setup.py`），禁止接收请求传来的任意 URL/repo/落盘路径；下载写 `.part` 校验通过才原子落盘。`localmt`/`recaption` 自定义 `.gguf` 路径与 `download_source` 等配置在 `api_save_config` 任何 `_save_config` 之前统一校验；环境检查与重描述推理共用 `recaption.model_paths(cfg)`。模型准备面板只读状态接口（`/api/setup/status`）零外网、不加载模型，只用 `quick_status()`。
- 显存读数读不到时返回 `None`，界面可改显示整机已用；不要把未知写成 0。`localmt.py` 的 PDH 状态码必须按无符号 32 位比较（`& 0xFFFFFFFF`）。

## 本地子进程

- `localmt_worker.py` 与 `similarity_worker.py` 用 stdin/stdout 行 JSON 协议。启动时按顺序隔离：复制原 fd 1 为私有协议通道 → `os.dup2(2, 1)` → `sys.stdout = sys.stderr` → `sys.stdin`/`sys.stderr` 显式 UTF-8。父进程仍要跳过非 JSON 残留行并校验 `id`；父子管道显式 `encoding="utf-8"`。
- 空闲卸载由子进程自己的 daemon 看门狗线程计时，超时用 `os._exit(0)`（`sys.exit()` 只退线程，主循环仍阻塞 stdin 占显存）；不要改成父进程定时器（ComfyUI 重启会丢定时器留下孤儿进程）。
- 本地 MT 与相似度都只在需要时惰性启动 worker；`quick_status()` 用非阻塞锁获取，绝不等待长推理、绝不启动进程；环境检查不能调用 `_get_localmt()`（配置变化时会卸载旧子进程），只能读已有实例。

## 翻译与 OpenAI 兼容 API

- 翻译引擎只有 `baidu` / `local` / `api`，前端统一 `normalizeEngine()`，后端 `VALID_ENGINES` 兜底；非法值不落盘。引擎切换立即落盘只提交 `translate_engine` 字段；失败不静默回落其他引擎。翻译缓存键为 `(from, to, text)`，三引擎共用，任何引擎都不把中文写回 `.txt`。
- 所有 OpenAI 兼容协议调用只经 `openai_client.chat()`；翻译用 `openai_client.translate()`，重新描述用 `vision_message()` + `chat()`。测试必须打桩该出口并断言调用次数（真实请求真实计费）。只有流式、自动重试、“测试连接”按钮未实现，非需求不要悄悄加。
- API Key 单独存 `runtime/openai_config.json`（仅 `api_key`），`editor_config.json` 只放非敏感接口地址与模型名；Key 绝不出现在错误文本、命令行或日志。`recaption.py` 子进程通过 `ENV_API_*` 环境变量收连接参数；`httpx` 异常只转成“类型名 + URL”，响应体片段先替换 Key 再截断；超时文案用 `:g` 不用 `int()`。接口地址只去尾斜杠并拼 `/chat/completions`，**不自动补 `/v1`**。
- 逐句翻译不整批发（守住单句失败不中断整批）；同批重复句仍各发一次是既有行为。`_translate_batch` 是本地/API 共用入口。`recaption.process()` 清洗链只用于重新描述（两种后端共用），不能用于逐句译文。
- 提示词覆盖存 `runtime/recaption_prompts.json`（缺键回退默认、空串/删键回默认），子进程每次启动重读，不需要重启 ComfyUI。模型路径推导只在 `recaption.model_paths()`（`RECAPTION_MODEL` / `RECAPTION_MMPROJ` 环境变量优先）。

## 本机 ComfyUI 工作流与局部编辑

- 只通过公开 HTTP 调本机 ComfyUI：`comfy_client.py` 不 import 任何 ComfyUI 模块，也不读取 ComfyUI 目录。只认 API 格式（顶层节点含 `class_type`）；遇到 UI 画布存档报错并指引 `Workflow → Export (API)`。
- 槽位按 `class_type` 找（`LoadImage` / `SaveImageAdvanced|SaveImage` 回退 `PreviewImage` / `RandomNoise`），绝不写死 node id；多个同类拒绝并列出候选。局部编辑用独立 `resolve_local_edit_slots()`：三张输入按 `_meta.title` = `source` / `marked` / `mask`，并校验连接图确实接到编码器、缩放、VAE 编码和 `SetLatentNoiseMask`。
- 提交前用 BFS 裁剪到输出节点依赖闭包；仅当两元素列表的 id 在节点表里存在才当连接。裁剪只改内存副本，不回写模板文件。
- 中间文件只能落 ComfyUI `temp`：上传带 `type=temp`，`image` 写 `<name> [temp]`；保存节点换 `PreviewImage`（同样写 temp 且 outputs 形状相同）；绝不改用 output 目录或 `os.remove`（需要 ComfyUI 内部路径/删除接口，实测不可用）。产物有效性按可解析尺寸且 ≥16px 判断，不按字节数；输入/输出支持的重命名细节在 `comfy_client.py`。
- 工作流注册表只有 `comfy_client.BUILTIN_WORKFLOWS`（`wash` / `whitebg` / `localedit`），`BUILTIN_TEMPLATE` 仅默认 `wash` 兼容别名；不要在别处拼 `qwen_*.api.json`。选择优先级：请求显式 `workflow` → 配置 `comfy_wash_workflow` → 仅老配置 `comfy_wash_template` 视为 `custom` → 默认 `wash`。模板路径保存时校验存在并归一绝对路径，校验与 `ollama_base_url` 等必须在字段写入之前。`custom` 仅模板路径非空有效；清空模板会把选择降回默认。设置/界面显示“当前使用”的模板。工具栏切换立即落盘只提交 `comfy_wash_workflow`，加工请求显式带 `workflow` 避免竞态。
- 结果两阶段：`run` 写 `runtime/wash_staging/<token>.png` 返回预览 URL，不暴露 ComfyUI `/view`；token 只接受 `^[0-9a-f]{32}$`；`apply` 才调 `datasets.replace_image()`（清审阅失败不 500）；`discard` 删暂存。局部编辑固定用内置模板，不接受自定义模板。后端用 `localedit.render()` 把前端矢量区域渲染成 mask/标记图到临时目录，请求结束删除；生成后用 `localedit.composite_result()` 在 mask 外保留原图。颜色只接受 `localedit.COLORS` 的 8 个名字，前端按图片像素挑出现最少的 4 个；每个区域最多 4 个、指令 ≤500 字、笔画/点/矩形有上限。

## 语义检索与相似度

- 语义检索默认关闭；语料必须同时含中文释义与英文名（`semantic._corpus_text`），索引直接读 `Tags-zh-full-pack.csv`，只索引有中文的条目，不能 join `danbooru.csv` 丢掉只有中文包才有的条目。索引存 `runtime/tag_embeddings.npz`，内含 `model/dim/csv_mtime/csv_size/hashes`；条目身份是 `sha1(name\0zh)`，按内容哈希增量复用，旧索引缺 `hashes` 视作 missing 全量重建，索引损坏当 missing。构建在后台线程，`search()` 不阻塞：stale 用旧索引并起后台重建，缺失/损坏本次返回空；任何异常返回空不抛，调用方的 `embed` 走 `asyncio.to_thread`。
- Ollama 地址只接受 `http://`/`https://` 回环主机（`_is_loopback_url` 用 `urllib.parse` 解析，拒绝 `127.0.0.1.evil.com`）；`embedding_num_gpu` 默认 0，负数（`-1`）必须原样保留，不能夹成 0。词库 CSV 变化按 `(mtime_ns, size)` 热重载，先建新表再整体替换，失败保留旧表。前端 `tagSearchCache` 键含 `searchEpoch`，保存设置后作废；三处渲染点都要标 `≈` 语义来源。
- 图像相似度跑在独立 venv（默认 `<ComfyUI>/.venv_similarity`，与 `.venv` 并列，**绝不放 `custom_nodes` 下**：Windows Low 完整性标签会让其下 exe 读不到 `pyvenv.cfg`），要求 `transformers==5.11.0`；模型目录默认 `<ComfyUI>/models/LLM/<模型名>`（见 `similarity.py` 常量）。推理只在 `similarity_worker.py` 子进程，脚本在 `similarity.py` 中按 `__file__` 定位；API 不自动装依赖或下载模型。
- 相似度索引在 `runtime/image_embeddings/<sha1(normcase(abspath(root)))>.npz`，含 `model/dim/preprocess` 与每张图 `(mtime_ns, size)`；嵌入前 L2 归一、存 float32；构建按指纹增量复用、删除自动剔除；写索引用临时文件 + `os.replace`，失败保留旧索引；**绝不往数据集目录写任何相似度文件**。索引缺失/过期时 scores/groups 返回 409，不做静默重算。前端相似度筛选规则见 [frontend-editor.md](frontend-editor.md)。

## 环境检查

- 路径与启用状态由 `routes` 解析后传入 `envcheck.run_check()`；模块只做 `stat`、读魔数、解析 JSON、复用 `comfy_client.load_template()` / `resolve_slots()`、读取调用方给的运行快照与 venv `dist-info` 版本；不加载模型、不写盘、不访问外网。语义检索启用时，`routes._semantic_snapshot()` 会对本机回环 Ollama 发一次短超时 `GET /api/tags`（不加载模型）；停用时返回 None，不探测；`similarity_status` 不启动 worker。
- 文件状态 `ok/warn/fail` 与 `enabled` 分两条轴：停用项仍报磁盘事实但不计入 `summary.fail/warn`，不影响 `healthy`；不再使用 `unused`。每项独立失败，`run_check` 从不抛异常；检查结论不阻断保存/编辑，也不参与 `settingsDirtyFields`。`POST /api/env/reveal` 只收固定 id，未知 400、目录缺失 404、打开失败 500。

## 测试

`tests/test_localmt.py`、`test_openai_client.py`、`test_recaption.py`、`test_comfy_client.py`、`test_localedit.py`、`test_envcheck.py`、`test_semantic.py`、`test_similarity.py`、`test_routes.py`、`test_editor_frontend.js`。任何涉及真实计费/模型加载的测试都必须打桩；详情见 [testing.md](testing.md)。
