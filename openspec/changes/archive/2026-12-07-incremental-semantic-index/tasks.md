# Tasks

## 1. 词库热重载（tagdict）

- [x] 1.1 `TagDict` 增加 `_files_changed()`：对 `DANBOORU_CSV` 与 `ZH_CSV` 各取 `(mtime_ns, size)`，与加载时记下的指纹比对；`ensure_loaded()` 未加载时加载、已加载但指纹变化时重读、指纹未变直接返回。验证：`tests/test_tagdict.py` 加用例——加载后追加一行 CSV，`ensure_loaded()` 后 `search`/`search_chinese` 能命中新词，且 `_by_name` 含该键。
- [x] 1.2 重载失败保留旧表：读取抛 `OSError` 时不清空 `_by_name`、只记日志。验证：删掉 CSV 后调 `ensure_loaded()`，`search` 仍返回旧数据且不抛异常。
- [x] 1.3 指纹未变不重读：连续两次 `ensure_loaded()` 不打开 CSV 文件。验证：`test_tagdict.py` 用计数版 `open` 断言文件未变时重读次数为 0（首次加载那一次不计入）。
- [x] 1.4 在 `AGENTS.md` §5.26 补充「词库更新后字面层也要感知」这一条与实测证据，验证：文档中能检索到 `_files_changed` 关键词。

## 2. 增量索引重建（semantic.py）

- [x] 2.1 `build_index()` 改为增量：先加载既有索引（若存在且模型名一致），按 `sha1(f"{name}\0{zh}")` 建旧条目哈希表，逐条复用或收集待嵌入，只对 `to_embed` 调 `embed()`。验证：`tests/test_semantic.py` 加用例——建索引后改 1 行 + 加 1 行并重建，断言假 Ollama 收到的嵌入条数 ≤ 4（不是全量）。
- [x] 2.2 `.npz` 增加 `hashes` 列（每条一个 sha1 字符串）。验证：`test_semantic.py` 断言 `np.load` 能读到 `hashes` 且长度等于条目数。
- [x] 2.3 `index_status()` 在缺少 `hashes` 列时返回 `missing`。验证：构造一个只有旧七列的 `.npz`，断言 `index_status` 返回 `missing`。
- [x] 2.4 增量重建保持向量与条目顺序正确：复用向量与新增向量按新词库顺序拼装，再整体 L2 归一。验证：改一行后重建，断言该行向量不等于旧向量、其余行向量与旧值逐位相等。
- [x] 2.5 模型名变化时不复用旧向量（全量重建）。验证：`test_semantic.py` 断言换模型后嵌入条数等于全量。

## 3. 后台构建与状态（semantic.py）

- [x] 3.1 新增模块级构建状态快照 `_BUILD_STATE`（`running` / `started_at` / `last_error` / `last_count`）与只读查询 `build_status()`，读取不加锁。验证：`test_semantic.py` 断言空闲时 `running` 为 false、构建后 `last_count` 等于条目数。
- [x] 3.2 `search()` 改为不在调用线程同步重建：stale 时非阻塞拿 `_BUILD_LOCK`，拿到就起 daemon 线程重建并**立即**用旧索引返回结果；拿不到直接返回旧索引结果。验证：用一个慢速假 Ollama（每批 sleep），断言陈旧索引下的 `search` 在 1 秒内返回且结果为条数 > 0。
- [x] 3.3 旧索引不可用（missing / 损坏）时，行为保持原样：本次返回空列表并触发一次后台构建。验证：删除索引后首查返回 `[]`，再查（构建完成后）返回非空。
- [x] 3.4 并发触发只构建一次：多线程同时 `search`，断言假 Ollama 全量嵌入只发生一轮。验证：`test_semantic.py` 统计全量批次调用次数为 1。

## 4. 接口与前端（routes.py / editor/）

- [x] 4.1 新增 `GET /api/semantic/status`：返回 `{enabled, index: {state, count, reason}, build: {running, last_error}}`；能力关闭时返回 `enabled: false` 且不探测 Ollama。验证：`test_routes.py` 断言关闭时 `enabled` 为 false、探测函数调用 0 次。
- [x] 4.2 新增 `POST /api/semantic/rebuild`：能力未启用 → 400；已启用 → 非阻塞起后台构建，返回 `{"ok": true, "started": true}`；构建已在跑 → `{"ok": true, "started": false, "reason": "already_running"}`。验证：`test_routes.py` 断言三种分支的状态码与 `started` 字段。
- [x] 4.3 `_semantic_snapshot` / 环境检查带上过期原因（`dictionary_changed` / `model_changed`），文案区分「词库已更新」「模型已更换」。验证：`test_routes.py` 与 `test_envcheck.py` 断言 reason 透传到条目说明。
- [x] 4.4 设置 › 语义检索面板加索引状态行与「重建语义索引」按钮；点按钮后轮询状态直到 `running` 为 false，状态行显示条目数。验证：`test_editor_frontend.js` 断言按钮点击发出 `POST /api/semantic/rebuild`、状态文本随返回更新（打桩 `api`）。
- [x] 4.5 全部前端文件通过 `node --check`。验证：`for f in editor/*.js; do node --check "$f"; done` 无输出。

## 5. 集成验证

- [x] 5.1 全量测试通过：`.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/run_all.py` 全绿。
- [x] 5.2 真机端到端（另起 8199 实例，不碰用户 8188）：建好索引后修改词库新增一个 tag，不重启服务，确认字面检索与语义检索都能命中；确认修改期间检索耗时无异常增长。
- [x] 5.3 在 `AGENTS.md` §5.26 记录增量重建的实测数字（19.1s → 0.06s、2 条 vs 10633 条）与「旧索引无 hashes 列 → 全量重建一次」的兼容说明。
- [x] 5.4 清理验证产物（测试数据集临时文件、临时索引、8199 实例），确认 `git status` 无非预期文件。

## Workflow follow-up

- Archive the change after review: `openspec archive incremental-semantic-index -y`，确认 19 个 spec 仍通过 `--strict`。
- 提交信息需说明：增量判据为何用内容哈希、后台化为何返回旧索引、tagdict 指纹为何每次都 stat。