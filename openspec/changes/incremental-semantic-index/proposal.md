# Proposal

## Why

用户更新词库（改几行释义、加几个新 tag）后，当前实现会把**整份 10633 条**重新嵌入一遍。实测（假 Ollama，真实规模）改 1 行耗时 19.1 秒、嵌入 10633 条，真机 CPU 约 6 分钟——而这 10633 条里有 10632 条一个字都没变。

同一时期还暴露两个相关问题：

1. **字面词库根本感知不到词库更新。** `TagDict` 是进程内单例，`_loaded` 一旦为真就再不读盘。实测：改完 CSV 后 `search("silver")` 仍返回 `[]`、`_by_name` 里没有新词、`search_chinese("银发")` 也是空——不重启 ComfyUI 新词完全不可用。这比语义索引的问题更根本：字面层看不到新词，语义层补出来的新 tag 也没法用 `td.DICT.get()` 补 count / category。
2. **重建会同步阻塞一次检索。** 实测 3 个并发请求里有一个卡了 13 秒（真实词库约 6 分钟）。规格已承诺「构建期间可用」，但实现让构建发生在调用线程里。

## What Changes

- **增量索引重建**：按 `(英文名, 中文释义)` 的内容哈希判断某条要不要重新嵌入，命中的直接复用旧向量。实测改 1 行 + 加 1 条只需重嵌 2 条，**19.1s → 0.06s**；零变更时的固定开销（重排 + 压缩落盘）0.03s。
- **词库热重载**：`TagDict` 增加 `(mtime, size)` 指纹比对，文件变化就重读。使字面检索与新词在**不重启**的情况下可用。
- **构建后台化**：索引过期时不在调用线程同步重建；先返回基于旧索引的结果或字面结果，重建在后台单飞线程里进行。
- **显式重建入口**：新增 `POST /api/semantic/rebuild`（立即返回 `started`，不阻塞），设置 › 语义检索 面板加「重建语义索引」按钮，并显示索引状态（条目数 / 就绪 / 过期原因 / 构建中）。
- 环境检查的语义分组补充展示「索引过期」的具体原因（词典已更新 / 模型已更换），而不只是笼统的 warn。

## Capabilities

### New Capabilities

（无）

### Modified Capabilities

- `semantic-tag-retrieval`：索引重建策略从「指纹一变即全量重建」改为「按条目内容哈希增量重建」；「索引构建过程可观测且可控」补齐显式重建动作与不阻塞保证。
- `tag-dictionary`：新增词库文件变化后热重载的要求（`(mtime, size)` 指纹），使新词无需重启即可检索。

## Impact

- `semantic.py`：`build_index()` 改为增量；`.npz` 增加 `hashes` 列；新增 `rebuild_async` / 构建状态查询；`search()` 不再在调用线程重建。
- `tagdict.py`：`TagDict` 增加 `_files_changed()` 与重载路径；`ensure_loaded()` 不再是一次性开关。
- `routes.py`：新增 `POST /api/semantic/rebuild`、`GET /api/semantic/status`；`_semantic_snapshot` 带上过期原因。
- `editor/`：`index.html` 语义面板加状态行与重建按钮；`app-core.js` 绑定与状态渲染。
- 测试：`test_semantic.py`（增量、哈希复用、后台构建、并发不阻塞）、`test_tagdict.py`（热重载）、`test_routes.py`（两个新接口）。
- 兼容：既有 `.npz` 没有 `hashes` 列 → 视为缺失并走一次全量重建，之后恢复增量；用户无需手工删除索引。