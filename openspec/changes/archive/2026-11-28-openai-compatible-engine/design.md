# Design

## Context

- 翻译引擎由 `translate_engine` ∈ {`baidu`, `local`} 决定，`routes.VALID_ENGINES` 是唯一判据，`_translate_engine()` 非法值回退 baidu。两个引擎都经 `translate.py` 先查同一份句级缓存，再调各自后端。
- 百度凭据存在 `runtime/baidu_config.json`（gitignore），读取接口只给布尔 + 位数，`api_save_config` 拒收带 `*` 的值（AGENTS.md §5.2）。
- 重新描述是 `routes._run_recaption_subprocess` 起 `recaption.py` 一次性子进程，结果只从 `--out` 临时文件读；调用前 `_release_localmt_for_recaption()` 卸载本地翻译模型腾显存（§5.13）。
- 前端引擎是两态写死的：`engineSeg` 两个分段按钮代理隐藏的 `#engineSelect`，`wireEngineSeg` / `applyEngineFields` / `persistEngine` / `engineSelect.onchange` 里都有 `=== 'local' ? 'local' : 'baidu'` 这类二元判断。设置弹窗判脏走 `settingsDirtyFields()` → `{pending, applied}`（§5.18）。
- 百度翻译已经依赖 `httpx`（`requirements.txt` 标为必需），所以 API 路径不需要新依赖。
- 项目规矩：读辅助文件失败降级、写失败必须抛；凭据界面只给布尔 + 位数；写进 DOM 的内容走 `textContent`。

## Goals / Non-Goals

**Goals:**
- API 引擎在对外契约上与另两个引擎完全对等：同样的输入输出形状、同一份缓存、不静默降级。
- 一套连接配置同时服务翻译与重新描述，两者只差模型名。
- 所有对外调用集中在一个模块，测试可以整模块打桩，绝不发出真实请求。

**Non-Goals:**
- 流式输出、并发批量请求、自动重试与退避（单句一个请求、失败即返回错误，与本地引擎一致）。
- 连接测试按钮（「测试连接」）。未配全时的错误说明已经够定位问题，需要再加。
- 把 tag 释义 / 收藏词补全的机翻兜底改走 API。那两条路是词级别的短文本，继续走百度；本 change 在文档里写明这个差异。

## Decisions

### D1. 新模块 `openai_client.py`，协议调用只有这一份

`chat(messages, *, images=None, timeout) -> str` 一个同步函数：拼 URL、带鉴权头、发 `POST {base}/chat/completions`、校验响应、取出 `choices[0].message.content`、去掉思考段。

- 为什么不是并进 `translate.py`：重新描述也要用，而 `recaption.py` 是 `-I` 子进程、不 import `routes`。独立模块两边都能 import。
- 为什么同步函数：调用方已经在 `asyncio.to_thread` 里（本地引擎、重新描述子进程都是这条路），同步 `httpx.Client` 最简单，也避免在 aiohttp 事件循环里混另一套异步客户端。
- 备选「用 aiohttp」（服务已有）：会让 `recaption.py` 子进程也要起事件循环，且两处调用方式不同。否决。

### D2. base_url 归一化：末尾斜杠去掉，再拼 `/chat/completions`

用户填 `https://api.openai.com/v1`、`https://host/v1/`、`https://host`（部分网关不带 `/v1`）都要能用。规则只有一条：去尾斜杠 + `/chat/completions`。不做「自动补 `/v1`」的猜测——补了会让明确填了不带 `/v1` 的网关（它自己路由 `/chat/completions`）变成 404，而用户填错时错误说明里带状态码和最终 URL（不含 Key），一眼能看出来。

### D3. Key 存 `runtime/openai_config.json`，不放 `editor_config.json`

与百度凭据同一模式：Key 所在文件整体 gitignore，`editor_config.json` 里只放非敏感的 `openai_base_url` / `openai_model` / `recaption_model` / `recaption_backend`。

- 备选「全放 editor_config.json」：那个文件虽然也在 `runtime/` 下，但它由设置弹窗整份读写、被测试用临时文件替换；把 Key 混进去后任何一处 `json.dump(cfg)` 都可能把 Key 写进日志或测试产物。分开存，Key 的读写只有一个函数。
- 路径常量加在 `routes.py` 顶部那一组里（§3.1），`recaption.py` 子进程自己拼同一个相对路径（与 `recaption_prompts.json` 的既有做法一致），两处必须指向同一文件。
- 迁移：`_migrate_runtime_files()` 的清单加上这个文件名，老安装把包根旧文件搬进 `runtime/`。

### D4. 配置读写契约与引擎字段一致

`POST /api/config` 按「字段是否出现」判断（§5.17）：`openai_base_url` / `openai_model` / `recaption_model` 出现就写（空串 = 清空）；`recaption_backend` 只在 ∈ {`local`, `api`} 时写；`openai_api_key` 出现且不含 `*` 且非空才写，空串或带 `*` = 不改。`GET /api/config` 与保存响应带回 `openai_base_url` / `openai_model` / `recaption_model` / `recaption_backend` / `openai_has_key` / `openai_key_len`。

`VALID_ENGINES` 扩成三元组，`_translate_engine()` 的回退逻辑不用改。

### D5. 翻译：逐句一个请求，提示词与本地引擎对齐

`translate.translate_sentences_api(sentences, client_cfg, cache, ...)`：结构照抄 `translate_sentences_local`——先查缓存、逐句调、单句异常写成该句的 `error`。系统提示词要求「只输出译文」。调用在 `to_thread` 里。

- 为什么不一次请求翻整批：单句失败不中断整批是规格约束，整批一个请求时一句出错整批都要重来；且逐句与另两个引擎的缓存粒度一致。
- 代价是请求数 = 未命中句数。短字幕（个位数句）无感；在 Non-Goals 的「并发批量」里留待以后。

### D6. 重新描述 API 路径留在 `recaption.py` 子进程里，而不是在服务进程直接调

`recaption.py` 加 `--backend api`：走 `build_messages` 的同一套 system / 提示词 / 图片编码（复用 `load_and_resize`，保证长边上限一致），只把消息格式换成 OpenAI 视觉消息，然后 `chat()`，再过 `process(text, keep_paragraphs=True)`。

- 为什么不直接在 `routes` 里调：串行锁、409、`--out` 临时文件、硬超时、失败文案这一整套已经在子进程路径上，换后端不该复制一份。
- 子进程用 `-I`，**连接参数由父进程经环境变量传入**（`openai_client.ENV_API_*` + `child_env()`），不走命令行参数（命令行对同用户可见）也不让子进程自己读 `runtime/`（路径知识留在 routes 一处）。`recaption.py` 靠把自身目录加进 `sys.path` 来 import `openai_client`。
- API 后端时 `routes.api_recaption` 跳过 `_release_localmt_for_recaption()`，`released_localmt` 恒为 `False`。
- 超时：API 请求的超时沿用 `RECAPTION_TIMEOUT`（300 s），由 `chat(timeout=...)` 传入；子进程的 `subprocess.run(timeout=)` 继续作为外层兜底。
- `<think>` 去除与开头的 `": "` 剥离已在 `run_recaption` 里，两种后端共用同一段后处理，不另写。

### D7. 前端三态：把二元判断收敛成一个小映射

`engineSeg` 加第三个按钮 `data-engine="api"`；`applyEngineFields` 的显隐改成按引擎查表：`local` → 显示 `localmtPanel` / `localmtBar`；`api` → 显示 `openaiPanel`；其余都隐藏。`wireEngineSeg` 与 `engineSelect.onchange` 里的 `=== 'local' ? ... : 'baidu'` 改为直接取 `dataset.engine` / `select.value`，由后端 `VALID_ENGINES` 兜底非法值。

重新描述页签：在提示词区上方加一组同样的分段按钮（`recaptionBackendSeg`，代理隐藏的 `#recaptionBackend`），下面一行「重新描述模型名」输入框只在 API 时显示。它和目录、凭据、提示词一样属于 **pending**（点保存才落盘），所以自动纳入 `settingsDirtyFields()`，不需要新的判脏分支。

API Key 输入框永远不回填，placeholder 写「已配置 N 位（留空 = 不改）」，与百度两个框完全一致。

### D8. 清洗链只作用于重新描述

`process()` 是为「描述图像的散文」写的（去 "The image features"、改写角色名、补主语），用在逐句译文上会把正常中文改坏。API 翻译只做 `<think>` 去除与首尾空白；API 重新描述过完整 `process()`，保证三个后端来源的描述风格一致、角色名不泄漏。

## Risks / Trade-offs

- [真实计费] 测试误发请求 → `openai_client.chat` 是唯一出口，`test_routes.py` / `test_recaption.py` 一律把它换成假函数；断言里加一条「假函数被调用的次数」，防止某条路径绕过打桩。
- [Key 泄漏进错误信息] `httpx` 异常的字符串可能带请求头 → `chat()` 捕获所有异常后只输出类型名 + 归一化后的 URL，不输出异常原文里的请求细节；响应体只截前 200 字符且先做 Key 替换。
- [网关兼容性参差] 有的网关不支持 `image_url` 的 data URL、有的把思考段放在 `reasoning_content` 而不是正文里 → 前者返回服务端的原始错误说明（带状态码），后者天然不受影响（我们只读 `content`）。不做逐网关适配。
- [前端三态改漏] `=== 'local' ? 'local' : 'baidu'` 散在四处 → `test_editor_frontend.js` 加断言：选 api 后 `state.engine === 'api'`、`persistEngine` 提交的是 `'api'`、`localmtPanel` 隐藏、`openaiPanel` 显示。
- [子进程读不到 Key] `-I` 隔离模式下不继承 `sys.path`，但文件读取不受影响；测试用环境变量指定临时 `runtime` 目录，不碰真实 Key 文件。
- [回滚] 全部是新增字段与新增分支：把 `translate_engine` / `recaption_backend` 改回旧值即恢复原行为；删掉新模块与路由分支即可完全回退，没有数据迁移需要撤销。

## Migration Plan

1. 部署后无需任何操作：未配置连接时，引擎默认仍是 baidu、重新描述默认仍是本地，行为与 v1.2 完全一致。
2. 老安装（包根有状态文件的）：`_migrate_runtime_files()` 把 `openai_config.json` 一并搬进 `runtime/`，幂等、不覆盖。
