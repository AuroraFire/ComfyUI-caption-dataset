# Proposal

## Why

现有的 tag 检索是纯字面匹配（前缀 / 子串），实测 8 个真实查询里 6 个零命中：`银发`、`歪头`、`背景虚化`、`回头看`、`半透明衣服`、`手的纹身` 全部搜不到；任何含空格的组合短语（`long hair blue eyes`、`smiling woman`）也一律落空。用户想用「我记得有这么个说法」去找官方 tag 时，词库帮不上忙。

本机已装 Ollama 与 `qwen3-embedding:0.6b`。实测把词库建成向量索引后，上述 6 个零命中查询全部能召回到正确 tag（`银发→silver_hair` 0.771、`背景虚化→focus_blur` 0.855、`半透明衣服→transparent_clothing` 第 2 位）。补上这块能力的边际成本很小，而收益直接落在用户每天用的替换弹窗上。

## What Changes

- 新增语义检索模块：把 Danbooru 词库（1.06 万条有中文的条目）建成向量索引，支持「中文说法 → 英文 tag」与「描述性短语 → 官方 tag」。
- 索引语料 MUST 为「中文释义 + 英文名」拼接，不能只用英文名——实测只用英文名时中文查询会返回完全无关的条目（`银发 → age_regression`）。
- 检索采用**混合模式**：字面结果优先，语义结果补足，不做替换。字面命中已够数时不发 embed 请求。
- 索引缓存到 `runtime/`，以词库 CSV 的 `(mtime, size)` 指纹判新旧；指纹不符才重建。首次建索引约 2 分钟（GPU）或 6 分钟（CPU），只在后台触发一次。
- 新增三个配置字段：`embedding_enabled`（默认 `false`）、`ollama_base_url`、`embedding_model`。
- 环境检查新增一项：Ollama 可达、模型已拉取、索引新鲜度。
- 前端只在替换弹窗标注哪些候选来自「语义扩展」，不改检索调用逻辑。
- **范围外（明确不做）**：不把语义检索接进重新描述与翻译（生成长文本会把检索结果挤成噪声）；不接打字时的自动补全（前缀补全要确定性、低延迟）；不做 GPU/CPU 自动切换（避免显存探测副作用）；不在本 change 内扩展到收藏夹补全与数据集 tag 检索——先只做替换弹窗一个位置，验证后再议。

## Capabilities

### New Capabilities

- `semantic-tag-retrieval`: Ollama 向量检索作为 tag 词库的可选增强层——索引构建与新鲜度、混合检索合并规则、不可用时的降级、配置项与环境检查项。刻意独立于 `tag-dictionary`：后者承诺「MUST NOT 依赖网络」，而本能力通过本机 HTTP 调用 Ollama，把两者塞进同一份规格会直接冲突。

### Modified Capabilities

- `environment-check`: 新增「语义检索依赖」检查项（Ollama 可达 / 模型存在 / 索引新鲜），并明确该项停用时不计入汇总。

## Impact

- 新增代码：`semantic.py`（索引构建、指纹、混合检索、Ollama 客户端），约 300 行。
- 修改：`routes.py`（`api_tags_search` 走混合检索、配置读写新增三个字段、环境检查传入 embedding 状态）、`envcheck.py`（新增一项检查，仍保持只读）、`editor/app-editor.js`（候选来源标注）、`config.example.json`。
- 运行时产物：`runtime/tag_embeddings.npz`（该目录已 gitignore），新增环境变量或配置驱动的模型名。
- 依赖：无新增 Python 包（`numpy` 已在 ComfyUI venv 里，2.4.4）；需要外部 Ollama 服务。
- 并发：检索走 `asyncio.to_thread`，MUST NOT 阻塞 aiohttp 事件循环；默认允许 Ollama 用 CPU 跑，避免与 ToriiGate（4.6 GB）/ Hy-MT3（5.6 GB）争 1.23 GB 显存。
- 行为变更需开 change（本文件），归档时把 delta 合并进 `openspec/specs/semantic-tag-retrieval/`，并修改 `environment-check`。