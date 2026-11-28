# Tasks

## 1. 协议客户端与配置

- [x] 1.1 新建 `openai_client.py`：`chat(messages, *, timeout)` 同步函数——base_url 归一化、鉴权头、`/chat/completions`、响应校验、取正文、去 `<think>`、异常转可读说明（不含 Key）。`tests/test_openai_client.py` 用本地假 HTTP 服务（`http.server` 起在随机端口）断言：正常返回、401、429、非 JSON、缺 `choices`、base_url 带尾斜杠与不带 `/v1` 两种写法、错误文本里不含 Key
- [x] 1.2 `runtime/openai_config.json` 的读写函数（读失败返回空、写失败抛、原子写），加进 `routes.py` 顶部路径常量与 `_migrate_runtime_files()` 清单；`test_routes.py` 断言：首次读取为空、写入后可读回、迁移幂等且不覆盖
- [x] 1.3 `GET /api/config` 带回 `openai_base_url` / `openai_model` / `recaption_model` / `recaption_backend` / `openai_has_key` / `openai_key_len`，不含 Key 任何片段；`POST /api/config` 按「字段出现」处理四个非敏感字段，Key 空 = 不改、带 `*` = 不改。`test_routes.py` 断言：响应 JSON 序列化后不含 Key 原文、提交带 `*` 的 Key 后磁盘不变、单独提交 `openai_model` 不动 `root` / 百度凭据 / 其它字段

## 2. API 翻译引擎

- [x] 2.1 `translate.py` 新增 `translate_sentences_api(...)`：先查共享缓存、逐句调 `chat()`、单句异常写入该句 `error`。`test_translate.py`（新建或并入现有）断言：结果长度等于输入、命中缓存不发请求、`force=true` 跳过缓存并写回、单句失败其余正常、译文含 `<think>` 时被去掉
- [x] 2.2 `routes.VALID_ENGINES` 扩为 `("baidu", "local", "api")`，`api_translate` 加 `api` 分支；连接未配全时每句返回指明缺项的错误且不打桩的 `chat` 调用次数为 0。`test_routes.py` 打桩 `openai_client.chat` 为假函数并断言调用次数；响应 `engine` 字段为 `"api"`

## 3. API 重新描述后端

- [x] 3.1 `recaption.py` 加 `--backend {local,api}`：API 模式复用 `load_and_resize` 与同一套提示词，组 OpenAI 视觉消息、调 `chat()`、过 `process(keep_paragraphs=True)`；Key 从 `runtime/openai_config.json` 读（路径可用环境变量重定向，供测试）。`test_recaption.py` 打桩后断言：送入的图片长边等于上限、小图不放大、输出过清洗链（开场套话被去掉）、正文为空时非零退出
- [x] 3.2 `routes.api_recaption` 按配置选后端传 `--backend`；API 后端跳过 `_release_localmt_for_recaption()`、`released_localmt` 为 `False`；API 请求超时沿用 300 秒。`test_routes.py` 断言：后端为 api 时不调 `unload`、命令行带 `--backend api`；非法配置值回退 local；串行锁与 409 对两种后端都成立
- [x] 3.3 API 后端显存不足文案不再出现（不加载本地模型），本地后端的显存不足提示补一句「或改用 API 后端」。`test_routes.py` 断言两种后端的错误文案

## 4. 设置界面

- [x] 4.1 `index.html`：`#engineSelect` / `#engineSeg` 加 `api` 选项；新增 `#openaiPanel`（接口地址、API Key、翻译模型名）；重新描述页签加 `#recaptionBackendSeg`（本地模型 / API）与仅 API 时显示的 `#recaptionModel` 输入框；Key 输入框无 `value`、placeholder 由 JS 写。`node tests/check_globals.js` 通过
- [x] 4.2 `app-core.js`：`applyEngineFields` / `wireEngineSeg` / `engineSelect.onchange` / `persistEngine` 改为三态（去掉 `=== 'local' ? ... : 'baidu'`）；新增连接配置区的读写字段、`syncSettingsSub` 状态文案；`settingsDirtyFields()` 纳入四个新字段。`for f in editor/*.js; do node --check "$f"; done` 全过
- [x] 4.3 `test_editor_frontend.js` 加一节：选 api 后 `state.engine === 'api'` 且 `persistEngine` 提交 `'api'`、`localmtPanel` 隐藏 `openaiPanel` 显示；改模型名未保存关窗 → `confirm` 文案说「会丢失」；只切引擎不改其它 → 不说会丢失；Key 框从不被回填。`node tests/test_editor_frontend.js` 全过
- [x] 4.4 `settingsDiscardMessage` 相关的既有三条断言仍然通过（没有因为字段变多而误报）。跑 `test_editor_frontend.js` 确认

## 5. 收尾

- [x] 5.1 文档：`config.example.json` 加四个新字段；`README.md` 设置一节补「API（OpenAI 兼容）」引擎与重新描述后端说明；`AGENTS.md` §5.2 旁补一节「API Key 与百度凭据同等对待」、§5.13 补「API 后端不卸载本地模型」、§2 文件地图加 `openai_client.py`、§9 写明「tag 释义 / 收藏词补全的机翻兜底仍走百度」
- [ ] 5.2 提醒用户重启 ComfyUI，用真实浏览器验：切到 API 引擎 → 连接配置区出现、本地模型区隐藏；填入连接后翻译一张图；API 后端重新描述一张图并确认磁盘未动；`getComputedStyle` 量一次面板显隐
- [x] 5.3 `tests/run_all.py` 全绿（12 套 + 新增的 `test_openai_client`）；`openspec validate openai-compatible-engine` 通过；确认测试过程中没有向外部发出真实请求（假函数调用次数断言）
- [ ] 5.4 用户真实接口联调通过后，`openspec archive openai-compatible-engine -y`，核对合并后的三份主规格

## Workflow follow-up

- 归档后按 AGENTS.md §7.3 决定是否并入下一次收敛。
