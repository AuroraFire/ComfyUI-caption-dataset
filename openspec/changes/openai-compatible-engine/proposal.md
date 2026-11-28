# Proposal

## Why

现在翻译只有「百度（按字数计费）」和「本地模型（占 5.6 GB 显存）」两条路，重新描述只有「本地 ToriiGate」一条路。很多用户手里有 OpenAI 兼容的接口或中转网关，译文质量比百度好、又不用占显存，却用不上；显卡不够 8 GB 的用户则完全没法重新描述。

## What Changes

- 翻译引擎增加第三个选项「API」：走 OpenAI Chat Completions 兼容协议，直连 OpenAI 与各类兼容网关是同一件事（只差接口地址）。
- 重新描述增加后端选择：「本地模型」或「API」。API 后端把图片按同样的长边上限缩放后以视觉消息送入模型，仍用「人物 / 画风」两套提示词。
- 设置弹窗增加一套**共用连接配置**：接口地址、API Key；翻译与重新描述**各填一个模型名**（翻译不需要视觉，重新描述需要）。
- API Key 与百度凭据同等对待：界面只显示「已配置 / 位数」，带 `*` 的值拒绝落盘。
- API 重新描述的输出继续过现有清洗链；API 翻译只取纯文本，不过清洗链。
- API 重新描述不占本机显存，因此**不触发**本地翻译模型的卸载。
- API 路径沿用既有约束：翻译共用句级缓存、单句失败不中断整批、不静默回落到别的引擎；重新描述串行、不写盘、结果当草稿回填。
- 设置弹窗「重新描述」页签的文案从「需要本地模型文件」改为按所选后端说明。

不做：多个命名连接配置；逐次在重写弹窗里选后端；词库兜底的机翻（tag 释义 / 收藏词补全）改走 API；流式输出；API 后端的提示词模板与本地不同。

## Capabilities

### New Capabilities
- `openai-compatible-backend`: 通过 OpenAI Chat Completions 兼容协议接入外部模型服务的连接配置、凭据保护，以及它作为翻译引擎和重新描述后端时的对外行为。

### Modified Capabilities
- `local-mt-translation`: 「引擎选择可配置」从两种引擎改为三种，新增的 API 引擎纳入同一套切换、缓存共享与不静默降级约束。
- `image-recaption`: 重新描述新增「本地模型 / API」后端选择；「全新子进程」与「显存卸载」两条约束限定为仅本地后端适用。

## Impact

- 后端：`routes.py`（配置读写、`/api/translate` 分支、`/api/recaption` 分支）、新增 `openai_client.py`（协议调用，打桩点）、`recaption.py`（API 模式）、`translate.py`（API 翻译函数）
- 前端：`editor/index.html`（分段按钮、连接配置区、重新描述后端）、`editor/app-core.js`（引擎三态、配置快照判脏）、`editor/app-images.js`（重写时的后端提示）
- 配置：`editor_config.json` 新增 `openai_base_url` / `openai_model` / `recaption_model` / `recaption_backend`；API Key 单独存 `runtime/` 下一个 gitignore 的文件
- 依赖：HTTP 客户端复用百度引擎已必需的 `httpx`，不新增依赖
- 测试：`test_routes.py`、`test_recaption.py`、`test_editor_frontend.js` 各加一节；全部 API 调用必须打桩，不得发出真实请求（真实计费）
