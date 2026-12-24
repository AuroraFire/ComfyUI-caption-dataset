# AGENTS.md — ComfyUI-caption-dataset

说明 [README.md](README.md)，契约 [openspec/specs/](openspec/specs/)，路径规则 [.claude/rules/](.claude/rules/)，细节 [docs/](docs/)。

## 1. 项目定位与架构

ComfyUI 自定义节点包：`nodes.py`（3 个批量生图字幕断点续跑节点）+ `editor/`（挂在 ComfyUI 8188 端口上的校对网页，`__init__.py` 注册节点与 aiohttp 路由）。功能：逐句校对与翻译（百度/本地 MT/OpenAI 兼容）、Tag 审阅、收藏、历史、图片/格式转换、重描述、局部编辑、工作流加工、语义检索、相似度、环境检查。

目录：`tests/`（`run_all.py` 自动发现）、`runtime/`、`data/*.csv`、`data/workflows/`、`openspec/specs|changes`、`editor/`（编辑器脚本，`core.js`、`app-editor.js`、`app-env.js`、`drag-reorder.js`、`splitter.js` 是编译产物）、`src/editor/`（TS 源：对应的 5 个 `.ts` + `types.d.ts`）、`js/`（仅画布扩展，`WEB_DIRECTORY="./js"`）、`package.json`/`tsconfig.json`（TS 构建）。模块留包根，地图见 [ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 2. 先读什么

- `routes.py`/配置/HTTP → [backend-python](.claude/rules/backend-python.md) + [RUNTIME](docs/RUNTIME.md)
- `editor/`、`src/editor/`、`js/` → [frontend-editor](.claude/rules/frontend-editor.md) + [ARCHITECTURE](docs/ARCHITECTURE.md) + [TS-MIGRATION](docs/TS-MIGRATION.md)
- 数据集/字幕/历史/图片/转换 → [dataset-safety](.claude/rules/dataset-safety.md) + [DATASET-STORAGE](docs/DATASET-STORAGE.md)
- 模型/翻译/ComfyUI/语义/相似度/环境检查 → [model-runtime](.claude/rules/model-runtime.md) + [RUNTIME](docs/RUNTIME.md)
- 测试/发布/合并 → [testing](.claude/rules/testing.md) + [TESTING-RELEASE](docs/TESTING-RELEASE.md)
- 行为变化 → `openspec/specs/` + `openspec/changes/`

## 3. 不可违反的安全铁律

- **凭据**：`runtime/baidu_config.json`、`runtime/openai_config.json` 含明文密钥，不提交/打印/复制；配置接口只回布尔/长度，带 `*` 当未填；只留 `runtime/`。
- **只读与隔离**：不改 `data/*.csv`；测试用临时目录并清理字幕、图片、`.caption_bak/`、`.caption_history/`、`.caption_reviewed.json`、`.caption_trash/`、`original/`、`index.tsv`，不在真实数据集留产物。
- **路径**：包含校验用 `captionstore.contained_path`；图片按目录枚举，不拼请求 stem。`/api/reveal` 仅配置 root/recent_roots；`/api/env/check` 无参数；`/api/env/reveal` 仅固定 id。图片/批量/加工/转换/审阅/索引/触发词写接口要配置白名单；字幕保存/回滚/还原目前只做包含校验。
- **删除与写入**：删除只用 `send2trash`，缺库 501，绝不硬删；批量删除先建 `.caption_trash/<batch_id>/` 快照，失败整批不删，恢复冲突跳过并留快照。字幕写入只走 `captionstore.save_caption`（首次覆盖备份 `.caption_bak/`、原子写、记历史）。
- **网络与计费**：除显式功能（百度/OpenAI、回环 Ollama/ComfyUI）不新增外网请求或遥测；测试打桩所有计费/外部服务并断言调用次数；`ollama_base_url` 只允许回环。
- **DOM 与 Electron**：磁盘/用户/模型内容一律 `textContent`，`innerHTML` 只允许字面量（`test_invariants.py` 守）；Electron 不用 `window.prompt` / `window.open`。
- **重启**：改 Python/routes 必须重启 ComfyUI 才生效；未验证就如实说明。

## 4. 核心不变量（摘要）

- **段落/前端**：`seps` 与 `sentences` 等长、`joinSentences()` 拼回；Tag 模式只改渲染，不写 `state.sentences`；重排 `seps` 留槽、`translations` 同搬。`core.js` 纯函数，脚本顺序以 `script_order.js` 为准；交互细节按前端规则。
- **字幕/历史/审阅**：统一经 `captionstore.py`；历史 `uid` 定位事件、`sha` 标识内容；`scan_overview()` 只读不建目录；diff 只服务端算；备份首次覆盖才建；`.caption_reviewed.json` 读失败降级空、写失败报错、取消删键；审阅与磁盘灯正交。
- **翻译/API**：译文不写回 `.txt`（缓存 `runtime/translation_cache.jsonl`）；三态 `null/{text}/{error}` 与引擎三态 `normalizeEngine()`；唯一 API 出口 `openai_client.chat()`，错误不含 Key；清洗链只用于重新描述。
- **图片/索引**：`index.tsv` 存在才维护、按 md5 关联；替换按旧 md5 原地改行，找不到不追加；改名两步搬动；转换只换编码、`no_change` 禁应用；批量删除可撤销。
- **推理/ComfyUI**：本地 MT、ToriiGate、相似度、加工共用 `_recaption_lock`/`_inference_task` 串行；本地推理前按需卸载本地 MT，API 重描述不卸载；子进程 stdout 先隔离为协议通道，看门狗 `os._exit(0)`；显存读不到报 `None` 不报 0。工作流只走 HTTP 不 import ComfyUI，只认 API 格式；槽位按 `class_type` 或局部编辑 `_meta.title` 找，同类多个拒绝；提交前裁剪依赖闭包；中间文件只落 `temp`；结果两阶段暂存确认后才改数据集；局部编辑用 `noise_mask` + 区域外合成。
- **语义/相似度/环境检查**：语料须中文+英文名且直读中文包，索引只写 `runtime/`，后台增量构建、不可用降级空、默认关闭且 CPU、Ollama 只限回环；相似度用 `custom_nodes` 外独立 `.venv_similarity`，索引只写 `runtime/image_embeddings/`，过期 409；环境检查只读、无参数、不加载模型、不写盘、不访问外网，语义启用时 `routes` 会对回环 Ollama 发短超时 `GET /api/tags`，单项失败不影响其余项，结论不阻断保存/编辑。

## 5. 测试与验证

在 ComfyUI 根目录用其 `.venv`，测试加 `-I`：

```bash
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/run_all.py
python custom_nodes/ComfyUI-caption-dataset/tests/run_all.py --fast
```

`run_all.py` 自动发现 `tests/test_*.py`、`test_editor_frontend.js`、`check_globals.js`；`--fast` 仅跳过缺 `torch`，`audit_captions.py` 非测试。改前端要逐文件 `node --check`；全套全绿才算改完；HTTP/UI 须重启 ComfyUI 并真实浏览器验证。详见 [TESTING-RELEASE](docs/TESTING-RELEASE.md)。

改 `src/editor/*.ts`（目前是 `core.ts`、`app-editor.ts`、`app-env.ts`、`drag-reorder.ts`、`splitter.ts`）：在包根先 `npm ci`（首次），再 `npm run build` 生成对应的 `editor/*.js`（产物提交入库，**不要手改已迁移的 `editor/*.js` 产物**），然后跑全套；`test_editor_ts.py` 做 typecheck + 产物新鲜度 + 导出面基线，缺本地 `node_modules/typescript` 会直接失败并提示 `npm ci`（不跳过）。

## 6. OpenSpec 流程

外部行为变化先开 change（`openspec new change <名字>`）：写 `proposal.md` → `specs/<capability>/spec.md` → `design.md` → `tasks.md`，`openspec validate` 后实现，`openspec archive <名字> -y` 归档。修 bug、注释、样式、补测试直接改。`openspec/specs|changes` 是真源；`.agents/`、`.zcode/skills/` 是 gitignored 生成物，用 `openspec update` 重建。

## 7. Git 流程

日常在 `dev`，`main` 只标稳定点，当前无 remote。提交前确认分支与干净工作区、无敏感文件；提交信息中文，写结论与根因。合并 `main` 用 `--ff-only` 后切回 `dev`（清单见 [TESTING-RELEASE](docs/TESTING-RELEASE.md)）。tag 用 `vX.Y` 并注明未做项。不提交 `runtime/`、凭据、缓存、`.bak`/`.tmp`。

## 8. 文档与规则索引

- 规则（按路径加载）：见 §2 的五个 `.claude/rules/*.md`。
- 文档：[ARCHITECTURE](docs/ARCHITECTURE.md)、[RUNTIME](docs/RUNTIME.md)、[DATASET-STORAGE](docs/DATASET-STORAGE.md)、[TESTING-RELEASE](docs/TESTING-RELEASE.md)、[TS-MIGRATION](docs/TS-MIGRATION.md)、[TODO](TODO.md)、[CHANGELOG](CHANGELOG.md)。

## 9. 旧编号引用对照

| 旧编号 | 现在位置 |
|---|---|
| §2 | 本文件 §1、[ARCHITECTURE](docs/ARCHITECTURE.md) 模块地图 |
| §3.1、§3.2 | 本文件 §3 与 `.claude/rules/*` |
| §4、§7.3 | 本文件 §5–§7、[TESTING-RELEASE](docs/TESTING-RELEASE.md) |
| §5.1、§5.14 | [DATASET-STORAGE](docs/DATASET-STORAGE.md) |
| §5.2、§5.13、§5.24 | [RUNTIME](docs/RUNTIME.md) |
| §5.9、§5.18、§5.21、§5.29、§6.1、§6.2、§6.2.1、§6.5、§6.6 | [ARCHITECTURE](docs/ARCHITECTURE.md) |
| 其余 §5、§6 | 按主题查 §8 三份专题文档 |
