# Tasks

## 1. 配置与开关落地

- [x] 1.1 在 `routes.py` 的配置读写里新增 `embedding_enabled`（默认 `false`）、`ollama_base_url`（默认 `http://127.0.0.1:11434`）、`embedding_model`（默认 `qwen3-embedding:0.6b`）、`embedding_num_gpu`（默认 `0`）；按 §5.17 保持「字段出现才改、只出现一项时不碰其它项」。验证：在 `tests/test_routes.py` 加断言——只提交 `embedding_enabled` 时 root/凭据/引擎均不变。
- [x] 1.2 `ollama_base_url` 只接受回环地址，非回环值保存时拒绝并说明原因（参照 `api_reveal` 的路径白名单写法）。验证：`test_routes.py` 断言 `http://192.168.1.5:11434` 被拒、`http://localhost:11434` 被接受。
- [x] 1.3 `config.example.json` 补四个字段与注释；`runtime/editor_config.json` 不在仓库内，无需改。验证：`config.example.json` 可被 `json.load` 解析，字段齐全。

## 2. `semantic.py`：Ollama 客户端与索引

- [x] 2.1 实现 Ollama 客户端：`embed(texts, *, model, base_url, num_gpu, timeout)` 走 `POST /api/embed`，分批 32 条；返回向量列表。验证：`tests/test_semantic.py` 用 `http.server` 起一个假 Ollama，断言请求体含 `model`/`options.num_gpu`，响应被正确解析；**不打外网**。
- [x] 2.2 实现 `probe_service()`：短超时（≤2 s）`GET /api/tags`，返回 `{reachable, models[:]}`；任何异常都返回 `reachable=False` 而不抛。验证：假服务不启动时 `reachable=False`；启动时返回模型清单。
- [x] 2.3 实现索引构建：读 `Tags-zh-full-pack.csv` + `danbooru.csv`，两条 CSV 按 tag 名 join，构造 `"{中文} {英文名}"` 语料（`|` 换空格），只保留有中文的条目；分批 embed；`numpy.savez_compressed` 写 `runtime/tag_embeddings.npz`，内嵌 `model`、`dim`、`csv_mtime`、`csv_size`、`names`、`zh`、`vectors`。验证：`test_semantic.py` 用小样本 CSV（含/不含中文各若干）构建，断言条目数 == 有中文的条目数、维度正确、`names` 顺序与向量行一致。
- [x] 2.4 实现 `index_status()`（只读）：比对索引内嵌的 `model`/`dim`/`csv_mtime`/`csv_size` 与当前值，返回 `missing | stale | ready`，附条目数；索引文件损坏视为 `missing`。验证：逐项篡改指纹字段/删除索引/写入坏字节，断言状态正确且不抛异常。
- [x] 2.5 实现 `semantic_search(q, k, cache)`：加载索引（内存缓存，进程内单例），query 一次 embed，`vectors @ q` 取 top-k，返回 `[{name, zh, score}]`；索引缺失/过期时返回 `[]` 并触发后台构建（单飞）。验证：`test_semantic.py` 用可控向量（手写一个 3×3 小矩阵）断言 top-k 顺序与余弦值。

## 3. 混合检索接入 `routes.api_tags_search`

- [x] 3.1 改写 `api_tags_search`：先 `tagdict` 字面检索；`len(literal) >= limit` 或能力关闭 → 直接返回（不发 embed）。否则 `await asyncio.to_thread(semantic_search, ...)` 补足，去重（按 `name`，字面优先保留位置），每项加 `source: "exact"|"semantic"`。验证：`test_routes.py` 打桩 `semantic.semantic_search`，断言 ①字面够数时假函数调用次数为 0；②字面空时结果来自语义；③重叠 tag 只出现一次且位置取字面。
- [x] 3.2 降级路径：`probe_service` 不可达、模型缺失、embed 抛异常或超时时，`api_tags_search` 返回字面结果且 HTTP 200。验证：打桩 `semantic_search` 抛 `TimeoutError`，断言响应 `mode` 与字面一致、无 500。
- [x] 3.3 空查询短路：`q` 为空/纯空白直接返回空列表，不调用 embed。验证：`test_routes.py` 断言假 embed 调用次数 0。

## 4. 环境检查接入

- [x] 4.1 `envcheck.py` 新增「语义检索」条目（`id="semantic"`，`group` 归入「状态」或新增分组）：读入参快照（enabled、reachable、models、index_status），三项判定 + 修复指引（启动服务 / `ollama pull <model>` / 「下次检索将重建索引」）。验证：`test_envcheck.py`（或 `test_routes.py` 内）对四种组合断言 status/fix 文案：未启用→ok 且 `enabled=False` 不计入汇总；不可达→fail；模型缺→fail；索引 stale→warn；就绪→ok 且 detail 含条目数。
- [x] 4.2 `routes.api_env_check` 在**能力启用时**才调用 `semantic.probe_service()` 与 `index_status()` 组装快照传入；停用时不探测，避免 §5.25 ① 的只读边界被无谓突破。验证：断言停用时 `probe_service` 调用次数 0；`env/check` 响应结构与既有字段兼容（带 path 参数与不带的响应仍完全一致）。
- [x] 4.3 `POST /api/env/reveal` 白名单加入 `semantic` 条目，服务端推导到 `runtime/` 目录；未知 ID 仍 400。验证：`test_routes.py` 断言 `semantic` 打开的是 runtime 目录、`bogus` 返回 400。

## 5. 前端来源标注

- [x] 5.1 `editor/app-editor.js` 的 `loadReplaceHelp` / `loadTagSuggestions` / `loadFallbackSuggestions` 读取结果项的 `source`，对 `semantic` 项加一个可识别标记（如前置 `≈` 与 tooltip「语义扩展」）；纯字面结果不出现任何标记。验证：`node --check editor/app-editor.js`；`tests/test_editor_frontend.js` 加断言——喂入含 `source:"semantic"` 的假结果，渲染出标记；全部 `exact` 时无标记。
- [x] 5.2 设置弹窗新增「语义检索」面板：启用开关、服务地址、模型名、`num_gpu`，并把它们纳入 `settingsDirtyFields` 的 `pending`（未保存即关窗要提示）；按 §5.24 ⑪ 显示「当前使用」状态（开/关、地址、模型）。验证：`core.js` 单测（`test_editor_frontend.js`）断言改任一字段使 `pending` 非空、未改不报；`node --check` 全部 `editor/*.js`。

## 6. 集成验证与文档

- [x] 6.1 端到端：在本机 Ollama 上真跑一次索引构建 + 中文查询（`银发`/`半透明衣服`），确认首位结果相关；再关掉 Ollama 确认降级为字面且界面无错。验证：真浏览器（`browser-use` IAB）打开替换弹窗观察，不用 curl 猜 DOM；记录索引文件体积与构建耗时。
- [x] 6.2 跑齐测试：`tests/run_all.py` 全绿（新增 `test_semantic.py` 也被自动发现；`--fast` 下不依赖 torch 的应能通过）。验证：命令退出码 0。
- [x] 6.3 更新 `AGENTS.md`：文件地图加 `semantic.py` 行；§5 新增一节记「语义检索」的不变量（语料必须含中文、字面优先、to_thread、CPU 默认、回环地址白名单）。验证：`git diff` 只动文档与预期代码；`node --check` 与 `run_all.py` 仍绿。

## Workflow follow-up

- 归档前确认 `openspec validate semantic-tag-retrieval` 通过，再把 delta 合并进 `openspec/specs/semantic-tag-retrieval/` 与 `openspec/specs/environment-check/`。
- 合并到 `main` 前按 §7.3 五步清单逐条执行；打 `v1.3` tag，注释里写明「语义检索为可选增强，默认关闭」。