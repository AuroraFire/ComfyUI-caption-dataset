# 配置、推理与运行时

面向改动者。按路径规则见 [../.claude/rules/model-runtime.md](../.claude/rules/model-runtime.md)、[../.claude/rules/backend-python.md](../.claude/rules/backend-python.md)。数据集文件布局另见 [DATASET-STORAGE.md](DATASET-STORAGE.md)。

## 1. 运行时文件与配置

`runtime/` 整个目录 gitignore（只留 `.gitkeep`），包含：

| 文件/目录 | 内容 |
|---|---|
| `editor_config.json` | 非敏感配置：`root` / `recent_roots`、翻译引擎、OpenAI 地址与模型名、重描述后端/模型、`localmt_model`/`localmt_idle_timeout`、语义检索字段、ComfyUI 地址/工作流/自定义模板路径、相似度解释器/模型/空闲秒数 |
| `baidu_config.json` | 百度 APP ID + **明文密钥** |
| `openai_config.json` | API Key（仅 `api_key` 一个键） |
| `translation_cache.jsonl` | 句级翻译缓存（三个引擎共享） |
| `favorites.json` | 跨数据集收藏夹 |
| `recaption_prompts.json` | 重新描述提示词覆盖 |
| `thumb_cache/` | 缩略图缓存 |
| `wash_staging/` | 工作流加工结果暂存 |
| `convert_staging/` | 图片格式转换预览暂存 |
| `tag_embeddings.npz` | 语义检索索引 |
| `image_embeddings/` | 图像相似度索引 |

- **路径常量集中在 `routes.py` 顶部**（`RUNTIME_DIR` / `CONFIG_FILE` / `CACHE_FILE` / `FAVORITES_FILE` / `RECAPTION_PROMPTS_FILE` 等）；`recaption.py` 是 `-I` 子进程，自己拼 `runtime/recaption_prompts.json`，必须和 routes 指向同一文件；`openai_client.key_path(runtime_dir)`、`translate.config_path` 接收调用方路径，不设模块级路径常量（测试会改 `RUNTIME_DIR`，常量会指到真实目录）。别处不要写裸文件名。
- 老安装自动迁移：`routes._migrate_runtime_files()` 在 `register()` 把包根旧状态文件搬进 `runtime/`，幂等、不覆盖已存在文件；`baidu_config.json` / `openai_config.json` 也在迁移清单中。
- 配置写入用 `.tmp` + `os.replace`；`GET /api/config` 绝不返回 APP ID 或密钥片段（连 `2026***` 都不给），只给 `baidu_has_app_id`、`baidu_app_id_len`、`has_secret`、`openai_has_key`、`openai_key_len` 等布尔/长度。旧版返回遮罩值被前端回填后覆盖真实凭据是实际事故。
- 前端凭据输入框永远不填值，留空 = 不改，placeholder 说明已配置位数；后端 `api_save_config` 再挡一次：带 `*` 的值当成没填，保留磁盘原值。保存响应也带同一组状态字段刷新界面。
- `POST /api/config` 按“字段是否出现”判断修改，不是按值非空：单独提交 `translate_engine`/`comfy_wash_workflow` 不能碰目录、凭据或其他字段；测试用临时 `CONFIG_FILE` 验证。非法引擎/后端值不落盘、沿用原值。
- 路径/模板/工作流/回环地址等可能提前 `return 400` 的校验放在字段写入前（模板存在性、`custom` 需要模板、`ollama_base_url` 回环、相似度秒数 ≥10 等）。注意 `root` 分支当前先于这些校验保存，扩展时要避免进一步半保存。

### 凭据与 API Key

- 百度凭据 `translate.load_credentials(RUNTIME_DIR)`；`credentials_look_valid` 只判断非空（百度不保证固定长度，真正是否有效只能实际调用看 52003）。
- OpenAI Key 只经 `openai_client.load_api_key / save_api_key`；读失败降级空，写失败必须抛。Key 单独存 `runtime/openai_config.json`，不进 `editor_config.json`（后者被设置弹窗整份读写/测试替换）。`routes` 每次从 `RUNTIME_DIR` 现算路径，不设模块级常量。
- 重新描述子进程通过环境变量 `CAPTION_OPENAI_API_KEY` / `CAPTION_OPENAI_BASE_URL` / `CAPTION_OPENAI_MODEL` / `CAPTION_OPENAI_TIMEOUT` 接收连接（定义在 `openai_client.ENV_API_*`）；`recaption.py` 在 `-I` 下把自身目录加进 `sys.path` 再 import `openai_client`。不走命令行参数（任务管理器/ps 可见），也不让子进程读 `runtime/`。

## 2. 翻译引擎与缓存

三引擎：`baidu`（默认）、`local`（Hy-MT3）、`api`（OpenAI 兼容）。

- 句级缓存 `TranslationCache`：键为 `(from, to, text)` 哈希，不含引擎，所以切换引擎不重译已花钱的句子；追加写 JSONL，加载时后写覆盖；`force=true`（重翻）跳过查询并把成功结果写回。译文管理页可列/改/删/压缩/导出缓存。缓存读写失败不阻断主流程，写失败静默忽略是既有行为。
- **译文不写回 `.txt`**：字幕文件只存英文；中文仅校对辅助，来自缓存/翻译响应。
- 逐句发请求：`translate_sentences`（百度）与 `translate._translate_batch`（本地/API 共用）都在整批开头查缓存、逐句调引擎；单句失败记 `error` 不中断整批；同批重复句各发一次是既有行为（三引擎一致），不是 bug。
- 百度：`split_sentences_with_seps` 用标点后空白切句并排除缩写；`split_for_api` 按 1800 字上限切块；0.8s 级串行 `guard()`；可重试错误码有限次；`force` 语义同上。长句切分只对百度真正调 API 的块。
- 本地引擎入口 `translate_sentences_local`，API 入口 `translate_sentences_api`（调用方把 `openai_client.translate` 绑定连接）。未配全时不静默回落其他引擎：每句返回错误说明且零请求。
- **前端引擎三态**：`core.js: normalizeEngine()` 认识 `baidu | local | api`，非法/缺省回退 `baidu`；后端 `VALID_ENGINES` 兜底。不能写“非 local 即 baidu”。`translateReadiness(cfg)` 按当前引擎判断就绪：百度看凭据，本地恒就绪（可加载），API 看接口地址/Key/模型名。`persistEngine()` 只提交 `translate_engine` 一个字段并落盘（切完直接点翻译不能等保存设置）。
- **译文三态**：`state.translations[i]` 是 `null`（没翻过）/ `{text}`（有译文）/ `{error}`（失败）。判据统一 `core.js: hasTranslation(entry)`（要求非空 `text` 字符串），任何过滤/批量判断都不能用 `!entry`；否则上一轮的 `{error}` 会被当成已翻译而跳过，红字残留在屏幕上。`{error}` 的对象形态是实测踩过的坑。
- Tag 释义缓存三态：`resolveTagGloss` 返回中文 / `''`（词库确实无，可缓存）/ `null`（本次没查成，不缓存）；机翻等于原文不算译文。
- 收藏词 `favorites.py`：英文 `text` 是插入内容，中文 `zh` 仅展示；`fill_gloss()` 只补空缺绝不覆盖已有 `zh`；旧文件无 `zh` 正常；两处列表（替换弹窗/工具栏面板）共用 `renderFavoriteList()`，内容用 `textContent`。收藏中文字典优先、百度机翻兜底（`routes._favorite_zh`），**即使翻译引擎选 API 或本地，收藏/标签释义兜底仍走百度**（范围外行为，别误以为三引擎统一）。后台补全一次最多 `FAVORITE_GLOSS_BATCH=8` 条，失败键记忆在进程内 `_GLOSS_FAILED`。

## 3. 本地翻译引擎（Hy-MT3）

- `localmt.py: LocalMT` 管理一个长期子进程 `localmt_worker.py`（默认空闲 120s 自动退出）；首次翻译或显式 `/api/localmt/load` 才启动（惰性），可显式卸载；进程崩溃后下次请求重建。不用在线程内加载模型：llama.cpp 权重无法在宿主进程内可靠释放，终止子进程是归还几 GB 显存的唯一保证。
- 预检：`LocalMT` 支持 `min_free_vram_gb` 参数（`None` 回退旧默认 `MIN_FREE_VRAM_GB = 5.8`；`0` 跳过预检；正数为指定阈值），父子进程 `_start()` 与 worker 各检查一次 `--min-free-vram-gb`。路由 `_localmt_min_vram(cfg)` 按「`localmt_min_free_vram_gb` 手动值（0–24，非法 400）→ 内置预设阈值（1.8B 估算 3.0 GB、7B 实测 5.8 GB）→ 自定义文件大小估算 `max(2.0, GiB*1.25+0.8)` → 文件缺失回退 5.8」计算；阈值变化会触发 `_get_localmt()` 卸载旧 worker 重建，状态接口返回实例实际阈值。显存测不到（`None`）不阻断加载。缺模型报清楚错误。
- worker 启动时隔离 stdout 协议通道（顺序重要）：复制原 stdout 为私有 `_proto_out` → `os.dup2(2, 1)` → `sys.stdout = sys.stderr` → `stdin`/`stderr` 显式 `utf-8`。原因：`import llama_cpp` 在导入期由 C 扩展直接向 fd 1 打横幅，`verbose=False` 管不住；父进程同时仍跳过不可解析行并校验响应 `id`，防止崩溃/三 fork 噪声。Windows 父子管道都显式 `encoding="utf-8"`，否则中文译文按 GBK 解码会炸。请求/响应行 JSON 含 `id`、`op`（`translate`/`ping`/`exit`），协议串位时父进程杀掉 worker 报错，绝不返回别人的译文。
- 空闲卸载由 worker 自己的 daemon 看门狗线程计时（`for line in sys.stdin` 空闲永久阻塞，不能把计时放在循环体），超时先 flush 协议再 `os._exit(0)`；不能 `sys.exit()`（只退线程）也不能让父进程计时（ComfyUI 重启留下孤儿占显存）。`last_active` 在每次请求（含失败）后更新。
- 显存/内存状态：`_proc_memory_mb(pid)` 返回 `(rss_mb, vram_mb | None)`；Windows/WDDM 下进程级读数常不可得，返回 `None`，UI 改显示整机已用 `vram_used_gb`，绝不把 `None` 变 0.0。PDH 的 `PdhExpandWildCardPathW` 等必须显式声明 argtypes；状态码按 `& 0xFFFFFFFF` 比较（`wintypes.LONG` 是有符号的，`PDH_MORE_DATA` 会变负数）。`status()` 用于界面/`/api/localmt/status`（会探测显存），环境检查必须用 `quick_status()`（非阻塞锁，不启动 worker、不探测显存）。

## 4. 重新描述（ToriiGate / API）

- `recaption.py` 是一次性子进程（`python -I`），不是常驻服务；每次点击重新描述重读 `recaption_prompts.json`，改提示词不用重启 ComfyUI。提示词覆盖只存覆盖项：空串/删键回默认，文件坏退默认；三种 mode `system/character/style`。
- 本地后端 `_caption_local`：惰性 import `llama_cpp`，用 `Qwen35ChatHandler` 加载 ToriiGate-0.5_Q5_K_L + mmproj（`Qwen35ChatHandler`、seed 1234、`max_tokens 1536`），模型路径只在 `recaption.model_paths()`（默认 `<ComfyUI>/models/LLM/`，`RECAPTION_MODEL` / `RECAPTION_MMPROJ` 环境变量优先；`TORIIGATE_MODEL_NAME` / `TORIIGATE_MMPROJ_NAME` 常量同处）。异常打印 `recaption failed: ...` 并以非零退出。
- API 后端 `_caption_api`：同一套提示词/图片缩放，使用 `oa.vision_message()` + `oa.chat()`；缺任何连接项时非零退出且不发请求。**API 后端不卸载本地翻译模型**（推理在服务端）。
- 本地重描述自定义模型与 handler：`recaption.model_paths(cfg)` 按 `CAPTION_RECAPTION_*` / `RECAPTION_*` 环境变量 > `cfg` 的 `recaption_model_path` / `recaption_mmproj_path` > 默认 `models/LLM/` 约定名解析（非空配置须为已存在的 `.gguf`）；`recaption_chat_handler` 支持 `qwen35`（默认 `Qwen35ChatHandler`）与 `mtmd`（`MTMDChatHandler`，实验性，缺失时清晰报错不回退错误架构）。`_run_recaption_subprocess` 通过 `rc.child_env` 把这些值经环境变量传给 `-I` 子进程；`routes._env_paths` 与 `api_env_check` 调用同一 `model_paths(cfg)` 保证环境检查与推理一致。

## 12. 模型准备与一键下载

- **模型目录 `model_catalog.py`**：5 个固定预设 ID（`localmt_1_8b_q4`、`localmt_7b_q4`、`recaption_q4`、`recaption_q5`、`similarity`），全部 pin 死 commit revision、精确字节数与 SHA256。WeMM 只下 23 个必需文件（含 LICENSE），落 `<ComfyUI>/models/LLM/WeMM-Embedding-Omni-0.9B/`；其余 GGUF 落 `models/LLM/` 下。
- **下载引擎 `model_setup.py`**：`DownloadManager` 同进程全局一次只跑一个任务（不占 `_recaption_lock` 推理锁，但覆盖正在使用的本地翻译文件时若推理锁占用返回 409，否则先卸载 `_localmt`）。`httpx` 流式写入 `.part`：Range 续传 `206` 追加 / `200` 截断重写 / `416` 且大小吻合转校验；开始前检查磁盘剩余 ≥ 待下字节 + 1 GiB；完成后核对 size + SHA256 再 `os.replace` 原子落盘。哈希结果按 `(path, size, mtime_ns)` 缓存在 `runtime/model_downloads.json`，安装状态快速判断只看 `size + GGUF 魔数`。
- **下载源与接口**：`download_source` 仅接受 `huggingface`（默认）或 `hf-mirror`；所有新增模型配置字段与模型路径在 `api_save_config` **最开头统一校验**，杜绝半保存。路由：`GET /api/setup/status`（只读、零外网、用 `quick_status`）、`POST /api/setup/download`、`POST /api/setup/cancel`、`POST /api/setup/probe-source`（显式元数据探测）、`POST /api/setup/similarity-env`（固定参数调 `scripts/setup_similarity_env.ps1`，不含 `-Recreate`）。前端面板在 `src/editor/app-env.ts`，「设为当前」直接调现有 `POST /api/config`。
- 两种后端都经过同一清洗链 `run_recaption → process(text, keep_paragraphs=True)`（剥思考段/开头冒号、CaptionClean 后处理）；清洗链只用于重新描述，**不能用于逐句翻译**（会改坏中文）。
- 路由编排（`api_recaption`）：root 存在、stem 从 `_pair` 查回真实项、`_safe_join`；锁忙返回 409；锁内 `_inference_task` 设 `recaption_local`/`recaption_api`；本地后端先 `_release_localmt_for_recaption()`（失败只记日志不阻断），API 不卸载；子进程 `asyncio.to_thread` 执行，300s 超时（常量 `DEFAULT_RECAPTION_TIMEOUT`），结果只从 `--out` 临时文件读取，成功/失败都删除临时文件；stdout 不可当结果（llama.cpp 加载横幅）。结果作为未保存草稿返回前端，不直接改 `.txt`。
- 重新描述没有对称的显存预检（无降级路径；失败就是失败，不像翻译可降级百度）；卸载本地 MT 是单向的，重写后不自动装回（空闲自卸载按需重建即可）。

## 5. OpenAI 兼容客户端

- `openai_client.chat()` 是翻译 API 引擎和 API 重新描述的**唯一协议出口**；`translate()` 只是包一层翻译 system prompt。同步 `httpx.Client`，由调用方放到线程/子进程。返回内容先剥 `…` 思考段，支持 `content` 为字符串或分段数组。
- URL：`normalize_base_url()` 只去首尾空白与末尾 `/`，`endpoint()` 拼 `/chat/completions`，**不自动补 `/v1`**（有的网关路由在根下，补了会 404）；错误说明带最终 URL（不含 Key）便于核对。
- 错误：HTTP 非 200 按状态给提示（401/403 鉴权、429 限流/额度、404 地址/模型、5xx 服务端），响应体截断 200 字前先把 Key 替换为 `***`；`httpx` 异常绝不输出异常原文（可能含请求头），只输出类型名 + 归一化 URL；超时用 `:g` 格式（`int()` 会把 <1s 显示为 0 秒）。错误文本绝不能包含 API Key。
- 未实现且范围外：流式输出、自动重试、“测试连接”按钮。不要自行补上。

## 6. 本机 ComfyUI 工作流与局部编辑

`comfy_client.py` 把本机 ComfyUI 当服务，不当宿主：只用 HTTP，不 import 任何 ComfyUI 模块（含 `folder_paths`），这样编辑器将来搬独立宿主不用重写，出问题能用 curl 复现。

- **只认 API 格式**：`load_template()` 拒绝 UI 画布存档（顶层 `nodes` 列表）与缺 `class_type` 的节点，错误提示在 ComfyUI 前端 `Workflow → Export (API)`。模板缺失/非法报错不回退。`data/workflows/` 内置：
  - `wash`：`qwen_wash_9step.api.json`（默认去水印 9 步）
  - `whitebg`：`qwen_whitebg_9step.api.json`（提示词变体，换纯白背景；节点 id/槽位与 wash 保持一致）
  - `localedit`：`qwen_localedit_9step.api.json`（局部编辑）
  注册表 `BUILTIN_WORKFLOWS` 是唯一来源；`BUILTIN_TEMPLATE` 只是默认 `wash` 的兼容别名，别处不要拼 `qwen_*.api.json`。旧的 8 步 `wash_api.json` 不是内置模板。
- **内置模板的前置条件**：三个内置 9 步模板都要求 **ComfyUI ≥ v0.37.0**（`TextEncodeQwenImage21`、`QwenImage21Cache` 自 v0.37.0 引入），且依赖第三方节点包 `ComfyUI-GGUF` 的 `UnetLoaderGGUF`（非 ComfyUI 原生节点）及对应的 Qwen-Image-2.1 GGUF/CLIP/VAE 权重；输出槽位优先 `SaveImageAdvanced`（v0.23.0 起）并回退 `SaveImage`。编辑器核心功能不要求 ComfyUI 版本（`PromptServer.instance.routes` + `WEB_DIRECTORY` 早期即有），但推荐新前端（≥ v0.20）。
- **槽位**：`resolve_slots()` 按 `class_type` 找输入 `LoadImage`、输出 `SaveImageAdvanced/SaveImage`（都没有才回退 `PreviewImage`）、可选 `RandomNoise`；不写死 node id。同类多个拒绝并列出候选 id；**先数个数再决定回退**（旧写法用 `except ComfyError` 回退会把“有多个保存节点”的歧义吞掉，误报找不到输出）。局部编辑用 `resolve_local_edit_slots()`：按 `LoadImage` 的 `_meta.title` 找 `source`/`marked`、`LoadImageMask` 找 `mask`，并校验 `TextEncodeQwenImage21` 的 `images.image_1/2`、`ImageScale`、`VAEEncode`、`SetLatentNoiseMask` 连接关系；局部编辑固定用内置模板，自定义模板只服务普通加工。
- **裁剪**：`prune_to_output()` 从输出节点 BFS 沿 `inputs` 中形如 `["id", slot]` 的连接找闭包；只有 id 在节点表里存在才算连接；裁剪只改内存副本，不回写模板文件。展示节点（MarkdownNote/对比器）会被剔除。
- **临时文件**：ComfyUI 没有可用删除接口（`DELETE /api/assets/{id}` 只删引用、文件仍在磁盘），所以中间文件只落 `temp`，由 ComfyUI 启动清空：上传 `POST /upload/image` 带 `type=temp`、文件名前缀 `_caption_wash_`，模板输入写 `<name> [temp]`；输出把保存节点换成 `PreviewImage`（同样写 temp，`outputs.<id>.images[0]` 形状一致），`fetch_output()` 按 `type=temp` 取。**绝不改用 output 目录，也绝不 `os.remove`**。
- 轮询：提交 `/prompt`，400/`node_errors` 直接报错；`wait()` 轮询 `/history/<prompt_id>`，超时后再探一次存活，区分“仍在响应去看画布”和“已失联可能崩溃”；执行错误提取 `execution_error`。产物校验只要求能解析为图片且宽高 ≥16，`MIN_OUTPUT_BYTES=64` 只挡空响应，不按字节数判有效性（256×256 纯色 PNG 可合法到 761 字节）。队列忙 `queue_idle()` 为 false 在提交前拒绝（避免排在自己生成任务后面干等），路由在拿锁/卸载前先查。
- **工作流选择**：`_comfy_wash_workflow` 优先级 = 请求显式 `workflow` → 配置 `comfy_wash_workflow` → 只有老配置 `comfy_wash_template` 时视为 `custom` → 默认 `wash`。`custom` 需要非空模板路径；清空模板会把 `custom` 降回默认。保存模板路径时归一绝对路径并校验存在，和 `custom` 校验一起放在字段写入前。工具栏切换立即 `POST /api/config` 只提交 `comfy_wash_workflow`（与翻译引擎同先例）；设置页同名选择随“保存设置”走并计入 `settingsDirtyFields` 的 `pending`。加工请求显式带 `workflow`，不依赖切换请求先落盘。设置 › 工作流加工必须显示“当前使用”的模板（内置/自定义 + basename + 完整路径），否则用户填了路径看不到是否生效。
- **两阶段暂存**：`POST /api/wash/run` 跑推理把结果写 `runtime/wash_staging/<token>.png` 返回 token + 预览 URL（不暴露 ComfyUI `/view`，产物可能已被清）；`GET /api/wash/preview` 从暂存读流；`POST /api/wash/apply` 才 `datasets.replace_image()`（归档 + 改索引 + 清审阅，清审阅失败不影响返回）；`POST /api/wash/discard` 删暂存；`GET /api/wash/staging` 只读统计。token 只接受 `^[0-9a-f]{32}$`，非法拼路径一律 400。`_clear_staging(keep)` 清其他旧暂存；不做定时器（数量天然有限，避免预览竞态）。加工与重新描述共用 `_recaption_lock`，冲突 409。
- **局部编辑**：Qwen-Image-2.1 的标记只是位置提示，不是硬边界，必须两步都做：区域并集作 `noise_mask`（模板 `SetLatentNoiseMask`）+ 生成后用原图在 mask 外像素合成（`localedit.composite_result`，羽化 mask 防硬边）。前端只传矢量数据（原图像素坐标），`localedit.validate_regions` 校验：最多 4 区域、每区必须有像素且有指令≤500 字、颜色来自 8 个高饱和色且不重复、笔画≤200/点≤2000/矩形≤50；后端 `render()` 在临时目录画 `mask.png`/`marked.png`（临时目录请求结束删除，数据集里永远不出现），并扩展羽化采样 mask。`build_prompt()` 用颜色称呼区域（Qwen 提示格式不支持坐标）；前端按图片像素统计从 8 色里挑出现最少的 4 色。`comfy_client.run_local_edit()` 计算约 1024² 面积、保持宽高比、32 对齐的画布尺寸（`edit_canvas_size`）并注入模板。API 现场按源图尺寸缩放对齐。

## 7. 语义检索（可选增强）

- 默认关闭（`embedding_enabled` 缺省 false）。开启后调用本机 Ollama `/api/embed`，默认模型 `qwen3-embedding:0.6b`、默认 `num_gpu=0`（CPU；GPU 只快约 20ms 却占 1-1.6 GB 显存，会和本地推理抢 8 GB 卡；数值为历史测量）。`_normalize_num_gpu` 只把负数归一成 `-1`，0 保持 0，**绝不把 -1 夹成 0**（会导致界面选 GPU、磁盘存 CPU）。`ollama_base_url` 默认 `http://127.0.0.1:11434`，只接受 http/https 回环主机（`urllib.parse` 解析，拒绝 `127.0.0.1.evil.com`）。地址非法校验在所有配置字段写入前。
- **语料与索引**：`semantic._corpus_text(name, zh)` 生成 `"{zh} {name}"`；只索引有中文释义的条目（约 1.06 万条），从 `Tags-zh-full-pack.csv` 直接读取，不 join `danbooru.csv`——中文包里有些条目在 danbooru 主表不存在，join 会丢掉它们（例如 `bunny_girl` 只在中文包出现，字面检索查不到，语义层可以补回）。只嵌英文名会导致中文查询跨语言失配。
- 索引文件 `runtime/tag_embeddings.npz` 内嵌 `model/dim/csv_mtime/csv_size/hashes` 及 `names/zh/vectors`；条目身份 `sha1(f"{name}\x00{zh}")`，增量按内容哈希复用旧向量（改 1 行只重嵌 1 条，不是全量 6 分钟）；条目哈希包含中文释义。旧索引没有 `hashes` 列 → `index_status` 视作 missing → 全量重建一次。索引损坏也视作 missing 不抛。向量 L2 归一存 float32。
- **后台构建与检索**：`semantic.search()` 同步、无事件循环依赖；调用方必须经 `asyncio.to_thread`（`_semantic_augment` 已做），否则卡死 aiohttp。`search()` 遇缺索引/损坏直接起后台重建并返回空（本次降级）；有缓存但 stale 时**不在调用线程重建**，起后台线程并继续用旧索引返回（构建期间可用），拿不到构建锁（已有构建）直接用旧索引。任何 embed 失败/服务不可用/超时返回空列表不抛，调用方回退字面结果。
- 状态快照 `build_status()` 返回标量 `{running, started_at, last_error, last_count}`，读取不加锁；`_BUILD_STATE` 仅标量。`api_semantic_status` 不探测 Ollama；`api_semantic_rebuild` 显式触发后台构建立即返回。前端每 2 秒轮询直到结束或离开面板。
- **混合检索**（`routes.api_tags_search`）：先字面检索（中文走 `search_chinese`，否则 `search`）；`len(literal) >= limit` 直接返回，不发 embed（常见前缀快路径）；不足时 `_semantic_augment` 在 `to_thread` 里查语义，结果用 `td.DICT.get(raw)` 补 count/alias 并按**归一后的正名**去重，输出 `source: "semantic"`；字面项标 `source: "exact"`。CSS 标记和 `tagSearchCache` 的 `searchEpoch` 机制见 [ARCHITECTURE.md](ARCHITECTURE.md)。
- 词库热重载：`TagDict.ensure_loaded()` 每次比对两份 CSV 的 `(mtime_ns, size)`，变了就重读（不做 N 秒缓存，否则改完立刻查看不到变化）；`_reload` 先建新表再整体替换，读取失败保留旧表，首次加载失败不记指纹让下次重试。

## 8. 图像相似度

- 模型为腾讯微信视觉团队的 0.9B 多模态嵌入模型（常量见 `similarity.MODEL_ID` / `routes.DEFAULT_SIMILARITY_MODEL_NAME`，BF16、1024 维，处理器硬校验 `transformers==5.11.0`）。模型与推理环境故意不放 `custom_nodes`：Windows 某些安装给自定义节点目录带 Low 完整性标签，其下任何 exe 以低完整性运行，读不到自己的 `pyvenv.cfg`，venv 直接起不来。默认独立 venv `<ComfyUI>/.venv_similarity`（`scripts/setup_similarity_env.ps1` 创建，含 CUDA torch 与模型推理依赖，不下载模型权重）；模型目录默认 `<ComfyUI>/models/LLM/<模型名>`；均可配置。
- 进程管理在 `similarity.py: ImageSimilarity`：按需启动 `similarity_worker.py` 子进程（独立 venv 的 Python，`-I`），stdin/stdout 行 JSON 协议；启动时不阻塞事件循环（调用方在 `to_thread`）。worker 复用与 localmt 相同的协议隔离和空闲看门狗（`os._exit(0)`，`similarity_worker.py` 自己在加载完成后重置 `last_active` 防止加载耗时超过 idle_timeout 立刻退出）。父进程读 stderr 的线程必须存在，否则 transformers 横幅写满管道会死锁。`quick_status()` 非阻塞、只读，不启动 worker；`unload()` 终止并回收。
- 索引 `runtime/image_embeddings/<sha1(normcase(abspath(root)))>.npz`，存 `stems/vectors/mtimes/sizes/model/dim/preprocess`；读回校验形状/有限值/再归一化，损坏当 None（重建）。`PREPROCESS_VERSION` 变更令索引过期全量重建。映射用每张图 `(mtime_ns, size)` 指纹；`plan_build()` 复用指纹一致的向量，只嵌新增/变化的图；`build_index()` 输出按 `images` 顺序，删除的图自动消失；嵌入向量必须维度匹配且有限、非零。写索引用临时文件 + `os.replace`，失败保留旧索引。索引只写 `runtime/`，绝不写数据集目录。
- 路由与并发：`GET /api/similarity/status` 只读状态（扫描目录、读索引，不发网络/不启动 worker）；`POST /api/similarity/build` 检查解释器与模型目录存在，已在构建返回 started:false，`_recaption_lock` 忙返回 409（与重描述/工作流串行），拿锁后设 `_inference_task="similarity"` 并后台执行；只有 `todo` 非空时才调 `_release_localmt_for_recaption()`（仅剔除删除行不启动模型/不卸载翻译），不调用 ComfyUI `/free`，不自动装依赖/下模型，不启动画布模型。`GET /api/similarity/scores` 以参照图算全库余弦（四位小数、参照自己 1.0）；`GET /api/similarity/groups` 单链接聚类，只返回成员 ≥2 的组，组按规模降序（同规模按代表位置），组内按索引顺序（编号升序），首个成员是代表，成员分值为组内最大余弦。两接口在索引缺失或过期时返回 409，不静默重算；参照不在索引返回 404。
- 前端视图规则见 [ARCHITECTURE.md](ARCHITECTURE.md) §4.7。

## 9. 环境检查

- `GET /api/env/check` 无参数、只读：不加载模型、不写盘、不占显存、不访问外网。路径由 `routes._env_paths(cfg)` 从配置和既有推导函数（`recaption.model_paths()`、`_localmt_model()`、`_comfy_wash_template_for()`、相似度路径等）现算，请求里的 `root/path/template` 全部忽略（测试对比带参数与不带参数响应相同）。不能用来探测任意路径。
- 检查动作：模型文件 `stat`、读前 4 字节判 GGUF 魔数、体积比较（小于 `MIN_BYTES` 只 `warn`，魔数/缺失/不可读 `fail`）；模板复用 `comfy_client.load_template()` + `resolve_slots()`（四类错误文案一致）；相似度检查解释器存在、venv `site-packages` 的 `dist-info` 里 `transformers` 版本与 torch、模型目录 `config.json` + 非空 `.safetensors`；语义索引状态由 `semantic.index_status()` 只读比对。
- **网络边界**：模块自身不发网络请求；但当 `embedding_enabled` 为真时，`routes._semantic_snapshot(cfg)` 会调 `semantic.probe_service(base_url)` 做一次短超时 `GET /api/tags`（只回环地址；只读探测，不加载模型）。停用时 `_semantic_snapshot` 返回 None，语义分组不显示，也完全不探测 Ollama。
- 运行状态由所有者提供，检查不创建实例、不启动/卸载模型：翻译状态直接读已有 `_localmt.quick_status()`（不能用 `_get_localmt()`，配置变化时会卸载旧进程），且仅当旧实例 `model_path` 与新配置路径相同才显示；配置停用后仍存活的翻译进程继续显示已加载与倒计时。重新描述/工作流/相似度运行状态读 `_inference_task` 与对应快照；API 重描述不点亮本地模型或工作流；配置停用不隐藏正在运行的任务；运行状态不影响文件结论与汇总。
- 汇总只统计 `enabled` 项：`ok/warn/fail/healthy/enabled/disabled/total`；**不再有 `unused` 状态**。停用项仍如实显示磁盘 `ok/fail`，但不计入 fail/warn、不影响 healthy，也不给修复指引。每项用 `_run_one` 独立捕获异常转成该项 fail，`run_check()` 永远不抛异常。检查不阻断保存/引擎切换/编辑器打开，也不参与 `settingsDirtyFields`。
- 目录定位 `POST /api/env/reveal` 只收固定 item id（`localmt_model`、`recaption_model`、`recaption_mmproj`、`wash_template`、`semantic`、`similarity_env`、`similarity_model`），路径由 `_env_paths` 重算、打开父目录；未知 id 400、目录缺失 404、打开失败 500；请求里的 `path` 忽略。

## 10. 缩略图缓存（运行时）

- 位置 `runtime/thumb_cache/`；缓存键 `_thumb_key(root, stem, src, width)` = `sha256(abspath(root)\0stem\0mtime-size\0width)` 取前 20 位十六进制，文件名 `<safe_stem>-<width>-<hash>.jpg`；`_safe_stem_name()` 生成与清理共用。源图 mtime/size 变则键变，旧缩略图成为孤儿。
- 清理按**可达集合**而非时间：扫描配置 `root` + `recent_roots` 下每张现存图片，按 `THUMB_WIDTHS_IN_USE`（当前 `(160, 200)`，改前端 `w=` 时必须同步，`test_invariants.py` 守）重算键；磁盘有而不可达的才删。失败方向偏向保留：目录 `listdir` 失败整目录跳过（外置盘掉线不能误删）；图片 `stat` 失败把该 stem 全部缓存前缀保护；单文件删除失败计数 `failed` 继续。不要改缓存文件名结构（会作废全部缓存）。
- 不做启动自动清理（外置机械盘扫几千张拖慢启动）；只在设置页手动触发。`GET /api/thumb/cache` 只读，要删必须 `POST /api/thumb/cache/clean`；接口不返回也不会自动创建空数据集目录。
- 转换/替换成功后按 `_safe_stem_name(stem)+"-"` 前缀清该 stem 缩略图并让前端主图 URL 带 `v=` 刷新，不要等键自然过期。

## 11. 测试与历史测量说明

- 相关测试：`tests/test_editor.py`（百度/切句/缓存）、`test_localmt.py`、`test_openai_client.py`、`test_recaption.py`、`test_comfy_client.py`、`test_localedit.py`、`test_semantic.py`、`test_similarity.py`、`test_envcheck.py`、`test_routes.py`、`test_editor_frontend.js`。涉及外部计费/模型的路径必须整段打桩并断言调用次数，见 [../.claude/rules/testing.md](../.claude/rules/testing.md)。
- 文档中的显存/耗时数字（如 8 GB 卡、5.6/5.8 GB、155s 全量重建、GPU 20ms 等）是过去在特定机器/数据集上的实测记录，用于解释阈值来源，不是跨硬件保证。修改阈值前请在自己的环境重测并把日期与条件写进说明。
