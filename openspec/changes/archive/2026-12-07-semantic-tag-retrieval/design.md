# Design

## Context

见 `proposal.md` 的 Why。这里只记影响技术选型的现状与实测约束。

现状：`tagdict.py` 把 14 万条 Danbooru tag 全量驻留内存（约 20 MB），检索是纯 Python 前缀/子串扫描；`routes.api_tags_search` 同步调用它，再按 `q` 是否含 CJK 选择中英两条路径。这个调用链是同步的、无 IO 的，所以能直接跑在 aiohttp 协程里。

本机实测（ComfyUI venv，8151 MiB 显卡）：

| 指标 | 数值 |
|---|---|
| `qwen3-embedding:0.6b` 向量维度 | 1024 |
| 单条查询延迟 | GPU 11–28 ms（暖机均值 19 ms）/ CPU-only 41 ms |
| 建索引吞吐 | GPU ~99–108 docs/s / CPU 28 docs/s |
| 中文包条目数 | 10,633（`Tags-zh-full-pack.csv`） |
| 全量建索引耗时 | GPU ~110 s / CPU ~6.4 min |
| Ollama 报告的模型显存 | `size_vram` 1.23 GB（Q8_0, ctx 4096） |

已存在的硬约束：
- §5.13：ToriiGate（4.6 GB）+ Hy-MT3（5.6 GB）在 8 GB 卡上互斥。任何额外占显存的常驻方都会加剧这个矛盾。
- §5.25：环境检查必须只读、无副作用、不接受外部路径。
- `tag-dictionary` 规格明确「MUST NOT 依赖网络」——本能力通过本机 HTTP 调 Ollama，因此必须是独立的 capability。
- 前端 `searchTags()` 已有 200 条上限的结果缓存，语义结果同样受益。

## Goals / Non-Goals

**Goals：**
- 语义检索作为可选增强层，开启后让中文说法与组合短语能命中官方 tag。
- 关闭时对现有行为零影响、零请求、零索引。
- 与字面检索合并而非替换，字面精度不倒退。

**Non-Goals：**
- 不引入向量数据库（faiss/chroma/lancedb）。1 万条 × 1024 维 = 约 40 MB float32，一次矩阵乘即可全量比对，暴力检索就是最优解。
- 不把语义能力接入重新描述 / 翻译 / 打字补全（见 proposal 的范围外说明）。
- 不做多语言模型或在线 API 兜底；只支持本机 Ollama。
- 不在本 change 内支持索引增量更新（词库变更即整份重建，代价可接受）。

## Decisions

### D1：新建 `semantic.py`，不改 `tagdict.py` 的检索路径

`tagdict.py` 是「离线、无网络、同步」的纯内存索引，规格也如此承诺。把 HTTP 调用塞进去会破坏这条承诺，也会让 `TagDict.search()` 从纯函数变成可能阻塞的函数。

做法：`semantic.py` 独立承担 Ollama 客户端、索引构建、向量检索；`routes.api_tags_search` 负责编排「先字面、不足则语义补足」。

备选：在 `TagDict` 上挂一个可选语义后端。否决——`tagdict.py` 目前 182 行、零依赖、易测；让它认识 Ollama 会让 §4 里「打桩必需外部服务」的测试成本扩散到核心模块。

### D2：索引语料 = 「中文释义 + 英文名」拼接

实测决定性数据（同一个模型、同一个查询「银发」）：

| 语料构造 | Top-1 | 余弦 |
|---|---|---|
| 仅英文名 | `age_regression` | 0.592 |
| 中文释义 + 英文名 | `silver_hair` | 0.771 |

只嵌英文名时，中文查询属于跨语言检索，在单语语料上必然失配。拼接后同一个查询立刻正确。这条不是偏好，是功能成立与否的分界。

实现上用 `f"{中文} {英文名}"`（中文里的 `|` 同义分隔符先换成空格）。没有中文释义的条目（约 13 万条中的非覆盖部分）不进入语义索引——它们的英文前缀检索仍然有效，语义层只服务「能理解中文/白话」这个增量价值。

备选：用 Qwen3-Embedding 的 instruction 前缀（`Instruct: ...\nQuery: ...`）。实测未必要——数据表明拼接语料已经足够好，加 instruction 会让查询端与文档端不对称，增加调试面。留作 Open Question。

### D3：只索引有中文释义的 1.06 万条，而不是全量 14 万条

理由三条：其一，无中文条目在语义层没有增量价值（用户问中文，答英文名，语料里没有桥）；其二，14 万条建索引耗时与内存都放大 13 倍（140k × 1024 × 4B ≈ 570 MB）；其三，实测这 1.06 万条已覆盖高频词，`head_tilt`/`arm_tattoo`/`focus_blur` 都在其中。

代价：冷门 tag 只能靠字面检索——那本来也是它们唯一可用的路径。

### D4：暴力余弦 + numpy，不建 ANN 索引

10633 × 1024 的 float32 矩阵约 41 MB。一次 `vecs @ q` 在 numpy 里是几毫秒量级，远小于 embed 本身（19–41 ms）。引入 faiss 需要新增二进制依赖，且对 1 万条的规模是纯浪费。

索引文件存 `.npz`（`numpy.savez_compressed`），与 ComfyUI venv 里已有的 numpy 2.4.4 兼容，无新增依赖。

### D5：混合检索的合并规则写死为「字面优先、语义补足、去重」

```
literal = tagdict.search(q, limit)
if len(literal) >= limit or not semantic.enabled():
    return literal                      # 不发 embed
semantic = semantic.search(q, limit - len(literal))
return dedupe(literal + semantic)      # 字面在前，保留首次出现
```

「字面已够数就不 embed」这一条同时解决了两个问题：常见前缀查询（`whi`、`bre`)永远走快路径；以及避免把 GPU 让给高频无必要的向量计算。

备选：RRF（倒数排名融合）。否决——字面结果是精确前缀匹配，语义是模糊邻近，两者分数不可比；RRF 会让语义的模糊结果混进字面的确定结果中段，用户看到「打 whi 时 white_hair 不再第一」。字面优先是精度而不是口味问题。

### D6：检索的 embed 调用放 `asyncio.to_thread`，索引构建是单飞 + 后台

`routes.py` 全是 aiohttp 协程。embed HTTP 调用是阻塞 IO，直接 await 一个同步 httpx 请求会卡死整个事件循环——表现为「查个词，编辑器整页转圈」。所有 embed/HTTP 调用走 `await asyncio.to_thread(...)`。

索引构建用一把模块级 `threading.Lock` 做单飞：第一个触发者构建，其余在锁外降级为字面结果（规格要求「构建期间可用」）。构建不阻塞检索响应。

备选：把整个 semantic 做成子进程。否决——Ollama 已经是独立进程，再加一层进程管理只增加 §5.10/§5.11 那类 stdout/生命周期坑，收益为零。

### D7：默认让 Ollama 用 CPU 跑（`num_gpu=0`），不做自动切换

GPU 模式单查询 19 ms vs CPU 41 ms，对一个人机交互的弹窗无感；但 GPU 模式占 1.23 GB 显存，会加剧 §5.13 的矛盾。默认 CPU 是「用 22 ms 换 1.23 GB 显存」的划算交易。

不自动切换的理由与 §5.25 一致：自动判断需要探测显存/显存占用，那是副作用，且会引入「检查导致模型被卸载」这类问题。要 GPU 的用户在配置里显式开。

`num_gpu` 作为配置项暴露，默认 `0`。取值只有两档：`0`（纯 CPU）与 `-1`（尽可能多加载到 GPU；Ollama 的语义是「层数」，未指定或负数都表示尽量上 GPU）。**归一化不得把负数夹成 0**——那会把用户选的 GPU 静默改写成 CPU，写入磁盘后从界面无法察觉（实测 `/api/ps`：GPU 模式 1.6 GB 全在显存）。`routes._normalize_num_gpu()` 是读写共用的唯一归一化点。

### D8：配置字段与密钥边界

三个字段进 `editor_config.json`（非敏感）：`embedding_enabled`、`ollama_base_url`、`embedding_model`，外加 `embedding_num_gpu`。Ollama 没有 Key 概念，因此不涉及 §5.2/§5.23 的凭据文件。

`ollama_base_url` 只允许回环地址（`127.0.0.1` / `localhost` / `::1`）。理由：这个地址会被服务端用于发请求，接受任意主机等于给了 SSRF 面；与 §5.4 `api_reveal` 白名单同一思路。

### D9：环境检查读取 embedding 状态，但不触发构建

`envcheck.run_check` 只接收调用方传入的 embedding 快照：服务可达性、模型清单、索引指纹比对结果——这些都由 `semantic.py` 的只读函数提供（`probe_service()` 一次短超时 GET `/api/tags`、`index_status()` 只 stat 索引与 CSV）。

**不调用**会触发构建的函数。这与 §5.25 ⑥「运行状态只由所有者提供」同一模式，也满足 §5.25 ① 的只读承诺——探测 `/api/tags` 不会让 Ollama 加载模型。

### D10：前端只加「来源」标注，不改检索调用

后端在每项结果里加 `source: "exact" | "semantic"`。前端 `loadReplaceHelp` / `loadTagSuggestions` 拿到后给语义项加一个小标记（如淡色「≈」），不改 `searchTags()` 的请求形状、不改缓存逻辑。这样前端改动面最小，且 §5.18 的设置弹窗脏检查不受影响。

## Risks / Trade-offs

- **索引构建 2–6 分钟被误认为卡死** → 构建在后台单飞，期间检索降级返回；设置/环境检查里显示「索引构建中」。首次点击最坏等 2 分钟才看到语义结果，需在环境检查文案里说清。
- **`silver hair`（英文）语义召回反而被 `shiny`/`gray_hair` 压住**（实测 Top-1 是 `shiny` 0.710，`silver_hair` 第 5） → 这正是 D5「字面优先」的意义：英文 `silver` 前缀会先在字面层命中 `silver_hair`，语义只补不足。若字面层意外没命中，语义结果质量会低于中文查询，属已知弱点，可接受。
- **`回头看` 实测 Top-1 是 `despair`（0.590），`looking_back` 在第 5** → 语义对短中文动作词不稳。缓解：混合模式下语义只补不足位置，且可在 UI 上把语义项明显标注为「扩展」。
- **Ollama 版本/模型名漂移** → 配置存模型名，探测失败只降级，不影响主流程；环境检查会明确指出缺模型。
- **`.npz` 索引随模型换代而失效** → 索引内嵌 `model` 与 `dim` 字段，不一致即重建。换模型后首次检索会慢一次。
- **CPU 建索引 6.4 分钟占满多核** → 构建是后台线程、分批（32 条/批）嵌入，批间可让出 CPU；对 ComfyUI 绘图任务的争抢有限但存在，可选 `num_gpu` 或干脆等空闲时构建。
- **中文字典只有 1 万条，冷门 tag 永久无中文桥** → 非目标，字面检索仍覆盖；未来若要扩，需更大中文包，不在本 change。

## Migration Plan

1. 合入后默认 `embedding_enabled: false`，所有用户行为不变；`config.example.json` 补上四个字段与说明。
2. 用户开启后：首次语义检索触发后台构建 → 写 `runtime/tag_embeddings.npz`。无需手工迁移。
3. 回滚：把 `embedding_enabled` 置回 `false` 即可完全停用；`runtime/tag_embeddings.npz` 可留可删（gitignore 覆盖，不影响任何功能）。
4. 环境检查新增一项默认显示「未启用」，不改变既有面板结构。

## Open Questions

- 是否使用 Qwen3-Embedding 的 instruction 前缀（D2 备选）来进一步区分 query 与 document 侧。当前实测拼接语料已足够，先不做；若后续中文召回质量不足再验证。
- 索引构建是否需要进度上报（分片 → SSE 或轮询）。当前设计只有「构建中/就绪」两态；若用户反馈等待不可感知再加。
- 是否把语义补足扩展到「收藏夹补全」（`_favorite_zh` 的词库 miss 分支）。属后续独立 change，不在本次范围。