# 架构与前端实现

面向改动者。先读 [../AGENTS.md](../AGENTS.md)、[../.claude/rules/frontend-editor.md](../.claude/rules/frontend-editor.md)。行为契约以 `openspec/specs/` 为准。

## 1. 总体边界

- `__init__.py` 是 ComfyUI 唯一入口：导出三个节点、设置 `WEB_DIRECTORY = "./js"`、调用 `routes.register()`。路由注册失败只打印，不影响节点加载。
- `nodes.py`：三个节点（`CaptionDatasetLoader`、`SaveCaptionText`、`CaptionProgressReport`），面向画布批量生图断点续跑；不依赖编辑器状态。
- `routes.py`：挂在 ComfyUI 的 aiohttp 服务器上的全部 HTTP 路由和静态页面，前缀 `/caption-editor`；负责 HTTP 校验、路径白名单、请求编排，不承载底层文件/推理逻辑。
- 领域模块留在包根，不放进子包：ComfyUI 只 import 包根 `__init__.py`，`WEB_DIRECTORY`、`runtime/`、子进程脚本路径和测试导入都依赖 `__file__`；搬进子包要改 20+ 处且易损坏用户已有凭据/缓存。分层靠 `tests/`、`runtime/`、`docs/` 分出。

### 模块地图

| 模块 | 职责 | 主要测试 |
|---|---|---|
| `captionstore.py` | 单字幕读写唯一入口：路径包含、读取、首次备份、原子写、历史追加、切句/译文信封 | `test_captionstore.py` |
| `history.py` | 历史 JSONL 存取、`uid`、备份路径与迁移、跨文件只读总览、Windows 保留名判据 | `test_history.py`、`test_datasets.py` |
| `datasets.py` | 图片增删改名替换、`index.tsv` 同步/重建、批量删除撤销快照与恢复 | `test_datasets.py`、`test_routes.py` |
| `reviewed.py` | `.caption_reviewed.json` 人工审阅标记 | `test_reviewed.py` |
| `imageconvert.py` | 图片格式转换的选项校验、只读检查、Pillow 编码与 EXIF/ICC/透明/动图/位深策略 | `test_imageconvert.py` |
| `difftext.py` | 行级/词级 diff，服务端唯一实现 | `test_routes.py`、`test_editor_frontend.js` |
| `tagdict.py` | 离线 Danbooru 词库、中文释义、热重载 | `test_tagdict.py` |
| `favorites.py` | 跨数据集收藏夹（`runtime/favorites.json`），英文内容 + 中文标注 | `test_favorites.py`、`test_routes.py` |
| `translate.py` | 百度翻译协议、请求切分、切句与 `seps`、共享翻译缓存、本地/API 批处理入口 | `test_editor.py`、`test_localmt.py`、`test_routes.py` |
| `localmt.py` / `localmt_worker.py` | 本地 MT 子进程生命周期、显存测量、stdin/stdout 行协议 | `test_localmt.py` |
| `openai_client.py` | OpenAI Chat Completions 兼容客户端唯一出口 + API Key 存取 | `test_openai_client.py`、`test_recaption.py`、`test_routes.py` |
| `recaption.py` | 一次性子进程：ToriiGate 本地或 API 重新描述 + CaptionClean 清洗链 + 提示词覆盖 | `test_recaption.py`、`test_routes.py` |
| `comfy_client.py` | 调本机 ComfyUI HTTP API 的模板校验、槽位解析、依赖裁剪、上传、提交、轮询、取图 | `test_comfy_client.py` |
| `localedit.py` | 局部编辑区域校验、mask/标记图渲染、prompt 组装、区域外像素合成 | `test_localedit.py`、`test_comfy_client.py` |
| `semantic.py` | Ollama 嵌入、语义索引增量构建、后台重建与混合检索辅助 | `test_semantic.py`、`test_routes.py` |
| `similarity.py` / `similarity_worker.py` | 图像相似度索引缓存/余弦/单链接重复组、独立 venv 子进程生命周期 | `test_similarity.py`、`test_routes.py` |
| `envcheck.py` | 环境检查只读报告：模型文件、模板、启用状态与运行快照 | `test_envcheck.py`、`test_routes.py` |
| `routes.py` | HTTP 接口与静态页；路径校验、配置、编排 | `test_routes.py` |

未列入地图的 `scripts/setup_similarity_env.ps1` 创建相似度独立 venv；`data/workflows/*.api.json` 是内置模板；`editor/manage.html` + `manage.js` 是译文管理页。

## 2. 后端分层约定

- `routes.py` 做 HTTP 适配：领域异常（`CaptionPathError` → 403、`CaptionNotFound` → 404/空、`CaptionError` → 500 或批量失败项）在这里映射；领域模块不 import `aiohttp`、不读 `routes` 全局。
- 依赖由调用方传入（`caption_envelope(text, cache)`），不要创建隐藏依赖。
- 配置更新只改变请求里出现的字段，单独提交一个字段不碰其他字段（`tests/test_routes.py` 守）。高风险校验放在字段写入前，避免提前 400 丢掉后续凭据。
- `comfy_client.py` 与 ComfyUI 只通过 HTTP 耦合，不 import ComfyUI 模块；`routes.static` 使用 `/caption-editor/web/{name:.+}` 才能服务 `vendor/` 子路径。
- 静态资源：编辑器页面在 `editor/` 由 `routes.py` 提供，Bootstrap 在 `editor/vendor/`；绝不放入 `js/`，因为 `WEB_DIRECTORY` 下所有 `*.js` 会被注入 ComfyUI 前端。

## 3. 前端文件与加载顺序

`editor/` 全部是普通 `<script>`，共享全局作用域（不是 ES module）。加载顺序的单一真相源是 `tests/script_order.js`，`editor/index.html` 与两个前端测试都对齐它（`check_globals.js` 会核对 HTML 顺序）。

| 文件 | 职责 |
|---|---|
| `core.js` | 纯函数：切句/拼接、词干、词区间、查找替换匹配、Tag 切分/识别、路径压缩、设置脏检查、引擎归一、重排纯函数等；不碰 DOM、不读 state、不异步 |
| `drag-reorder.js` | pointer 拖拽内核：5px 阈值、插入指示 class、边缘滚动、点击抑制；三处拖拽共用；不读 state |
| `splitter.js` | 三栏分隔条：拖动/键盘调整、双击/Enter 复位、localStorage 记忆；不读 state |
| `app-tag.js` | Tag 审阅模式：分块渲染、词库释义、权重浮条、拖拽接入 |
| `app-editor.js` | 逐句编辑：渲染、悬浮放大镜、选词、替换弹窗、原文模式、翻译、保存、查找替换、整句拖拽 |
| `app-fav.js` | 词汇收藏夹：两处列表共用 `renderFavoriteList()` |
| `app-history.js` | 版本历史时间线、差异渲染、跨文件改动总览 |
| `app-images.js` | 图片管理（上传/删除/改名/批量删除/撤销）、重新描述入口、工作流加工、目录浏览、定位当前、审阅标记 |
| `app-convert.js` | 图片格式转换：单张预览、批量计划/逐条执行/取消 |
| `app-local-edit.js` | 局部编辑绘制弹窗：画笔/矩形、区域指令、颜色分配、提交 |
| `app-similarity.js` | 图像相似度筛选：控件、状态轮询、构建/分数/分组请求 |
| `app-env.js` | 环境检查面板渲染与目录定位（只画，不判定） |
| `app-core.js` | 基础设施（`API`/`state`/`toast`/撤销/配置/文件列表/选文件）+ 事件绑定 + 启动（`DOMContentLoaded`） |

`core.js` 的边界：`joinSentences(sentences, seps)` 没有读 state 的默认参数，绑定当前状态由 `app-core.js: bodyText()` 完成。跨文件函数是全局隐式的，写错/漏搬只有运行时报错，因此每次前端改动后必须跑 `node tests/check_globals.js` 和 `node tests/test_editor_frontend.js`。

**TypeScript 增量迁移（Phase 1、Phase 2a 与 Phase 2 热身已完成）**：`core.js`、`app-editor.js`、`app-env.js`、`drag-reorder.js`、`splitter.js` 的源文件在 `src/editor/` 下同名 `.ts`（共享类型与未迁移 JS 的 ambient 声明在 `src/editor/types.d.ts`），对应的 5 个 `editor/*.js` 是 `npm run build`（tsc 7.1.2，classic-script 模式，无 import/export）生成的产物，已提交入库，**不要手改**。其余 `editor/app-*.js` 仍是手写 JS，产物原位加载，HTML/`script_order.js`/测试路径不变。`tests/test_editor_ts.py` 守 typecheck、双向产物新鲜度、上述 5 个文件的导出面基线（core 42 函数+8 常量、app-editor 46 函数+12 词法绑定、app-env 6 函数+3 绑定、drag-reorder 1 函数+3 常量、splitter 13 函数+3 常量）与 `node --check`。设计与 Phase 2 顺序见 [TS-MIGRATION](TS-MIGRATION.md)。

## 4. 编辑器状态与关键交互

### 4.1 数据层与 `seps`

- `state.sentences[i]` 永远存整行原文（包括 Tag 模式的完整逗号串）；保存走 `bodyText()` → `joinSentences()`，保留每句原分隔符；缺失中间分隔符退回一个空格，避免两句粘连。
- `state.seps` 与 `state.sentences` 等长；快照/删除/重切/重排同步维护。整句重排用 `core.js: reorderSentences()`：句子移动、`seps` 是位置槽不跟句子走，中间空槽补空格，新末句置空，并同步 `state.translations = moveInArray(...)`。
- Tag 数组是渲染时由 `splitTags()` 现算的临时视图，不存 state；Tag 模式不新增数据层状态，撤销/历史/保存直接复用整行文本。
- 选词高亮是全局单例：`.word.picked` / `.tag-chip.picked`、悬浮条、`wordPick` 描述同一选中；`clearWordSelection()` 必须同时扫两类选择器。Tag 的中文释义挂在独立 span，不能拼进 `.tag-chip-label`（label 文本用于定位校验）；`tagLookupKeys()` 尝试大小写/下划线/转义括号变体；机翻等于原文不算译文（`isSameAsSource`）。

### 4.2 设置弹窗脏检查

- 字段清单以 `app-core.js: readSettingsFields()` 为准（目录、凭据、提示词、API 连接、重描述后端、工作流、语义检索、相似度等）；打开弹窗在 `loadRecaptionPrompts()` 异步完成后再拍 `settingsSnapshot`，否则把未加载完的空白当改动。保存成功更新快照；`persistEngine()` 成功后刻意不更新快照，让关窗还能提示“引擎切换已生效”。
- `core.js: settingsDirtyFields()` 返回 `{pending, applied}`：`pending` 关窗会丢；`applied` 已立即落盘（目前只有翻译引擎）。`settingsDiscardMessage()` 必须分开说，不能把已生效说成“会丢失”。
- 三条约束：凭据按“有没有填”判断（界面拿不到旧值，留空 = 不改）；路径归一化（斜杠、尾斜杠、大小写）；引擎只在值真变时报告。设置为“已保存”后不误报。
- 点 X、点遮罩、按 ESC 都触发 `hide.bs.modal`；拦截只 `ev.preventDefault()`，不要 `stopImmediatePropagation()`。底部状态栏只有 `pending` 用警告色，纯 `applied` 用绿色。`wireSettingsNav`/`selectSettingsTab` 切页只改 `hidden` 与 aria，进入语义页才拉状态、离开停轮询。

### 4.3 全局快捷键

单一入口是 `app-core.js` 里 `document.addEventListener('keydown')` 的 handler。带 mod 的键放在 `if (!mod) return` 后；不带 mod 的键放在它之前并判断输入上下文（`INPUT/TEXTAREA/SELECT/isContentEditable`）。上下张调用 `step(±1)`；传入的 `step` 在 `visibleItems()` 上移动。

| 组合 | 动作 |
|---|---|
| `Ctrl+S` | 保存 |
| `Ctrl+Z` | 撤销 |
| `Ctrl+Shift+Z` / `Ctrl+Y` | 重做 |
| `Ctrl+H` | 当前文件查找替换 |
| `Ctrl+L` | 定位到列表（清搜索/审阅筛选/相似度筛选后滚动当前图） |
| `Ctrl+Alt+D` | 深浅主题切换 |
| `→` / `j` | 下一张（输入框中让开） |
| `←` / `k` | 上一张（输入框中让开） |
| `Esc` | 嵌在 ComfyUI 浮层时返回画布 |

分隔条键盘方向键要在组件内 `stopPropagation()`，避免冒泡成上下张。

### 4.4 拖拽重排

- 统一 `drag-reorder.js`，不用 HTML5 原生 `draggable`（Electron 幽灵图、触屏不触发、漏 `preventDefault` 静默失效）。pointer 移动超过 5px 才算拖拽，避免手抖变点击。
- 指示线通过 `box-shadow` 类（`drag-drop-before/after`）实现，不插 DOM、不改 border，避免布局抖动；`orientation` 可传函数（缩略图两列网格用 `flow`，列表用 `vertical`）。
- 拖完用一次性捕获 click 监听吞掉浏览器随之派发的点击，并 `setTimeout` 清理兜底（拖出容器可能没有 click）。
- Tag 与整句共用 `moveInArray` 的插入语义；整句只从 `⠿` 手柄发起（句内 `.word` 可点选，整块拖会抢鼠标）。
- 左栏拖拽只重排内存 `state.items`，松手弹同一个改名预览 `#renameModal` 并调 `/images/rename-plan`；取消 `loadList()` 回滚，确认走 `/images/rename-apply`。编号沿用现有号码集合（后端 `datasets.plan_reorder`），不从 1 重排；搜索/审阅筛选/相似度筛选/批量勾选时 `canDrag=false`；每次重建列表先销毁上一个内核。

### 4.5 三栏分隔条

`#mainRow` 在 `≥992px` 从 Bootstrap flex 栅格覆盖为 CSS Grid：左栏 | 分隔条 | 图片栏 | 分隔条 | 编辑栏（`minmax(0,1fr)`）；`<992px` 仍走原 `col-12 col-lg-*` 堆叠，分隔条隐藏。因此不要删列上的 Bootstrap 类。宽度以比例存 `captionEditor.paneWidths`；两个分隔条各自只固定另一栏、只改相邻栏；窗口变窄时按比例夹紧渲染但不回写 localStorage；双击/Enter 复位（移除行内 CSS 变量并删存储键，不写死默认比例）。`splitter.js: PANE_FIXED_WIDTH` 必须与 CSS 的 `--ce-splitter-w` / `column-gap` 一致（`test_invariants.py` 守）。

### 4.6 审阅筛选、删除按钮与空态

- 审阅标记与磁盘灯正交：灯看磁盘内容状态，审阅看 `.caption_reviewed.json`；未审不染红。`reviewMatches()` / `normalizeReviewFilter()` 在 `core.js`，`visibleItems()` 顺序：审阅筛选 → 搜索 → 相似度视图。进度从 `state.items` 算，不新增接口；筛选值存 `captionEditor.reviewFilter`，非法值回退 `all`。
- 可见集合变了，所有序号型操作跟着变：`step()` 在 `visibleItems()` 移动；当前图被筛掉时前进从第一条、后退从最后一条开始；定位到列表同时清搜索、审阅筛选和相似度筛选；切换筛选清空批量勾选。
- 筛选隐藏当前图时不自动跳走，toast 说明“列表已按筛选隐藏”，保留回看刚标记那张的机会。`emptyFileListState()` 区分真空目录/搜索无结果/审阅筛选空/相似度空，返回 `{text, clearFilter, clearSimilarity}`，空态按钮按原因给“查看全部”。
- 批量删除真正成功（`deleted`，含 `partial`）的条目才进入撤销堆栈；只有 `deleted.includes(state.currentStem)` 才清空当前编辑区，避免删别的图时清掉正在编辑的图。`clearEditorForDeleted()` 恒真式参数陷阱是实测踩过的坑。删除撤销项跨文件保留（`state.undoStack.filter(s => s.kind === 'delete')`），文本快照切换文件清空；撤销删除走 `/images/delete-undo`，失败/冲突把撤销项放回，不放重做栈。

### 4.7 语义与相似度界面

- `semanticStatusText()` 是索引状态文案唯一实现；`refreshSemanticStatus()` 取数写 DOM；`rebuildSemanticIndex()` POST 后每 2 秒轮询，结束或离开语义设置页 `stopSemanticPoll()`。语义结果用 `source: "exact" | "semantic"` 区分，三处候选渲染（“还能怎么说”、替换框输入候选、Tag 新增 tag 帮助）都必须显示 `.suggest-semantic`/`.chip-sem` 的 `≈` 标记。
- 相似度只改变 `visibleItems()` 的结果；进入相似模式锁定参照（默认当前图），点别的图只换当前不改参照；参照置顶 100%；重复组按单链接分组、组内按 stem、最小者为代表；每组留首张只勾选可见的非代表成员。模式/阈值/排序变化清空批量勾选；阈值/排序存 localStorage，模式与参照不持久化；相似度视图激活时禁用左栏拖拽；定位到列表先退出相似度筛选，空态由 `emptyFileListState()` 处理。

## 5. 前端陷阱清单（都踩过）

- `WEB_DIRECTORY` 必须 `./js`；`js/` 无 bootstrap，`editor/vendor/` 有。
- `.btn` 是 inline-block；不要覆盖 `--bs-btn-*` 和字号，交给 `.btn-sm`（曾导致放大镜按钮比同排按钮矮一半）。
- Bootstrap 的 `.btn-group`/`.d-flex`/`.row` 自带 `display` 盖过 `[hidden]`：显隐容器要补 `.localmt-bar[hidden]{display:none!important}` 这类规则；排查看 `getComputedStyle().display` 与 `offsetWidth`。
- 浏览器 fetch GET/HEAD 不能带 body；`TestClient` 不检查，必须真浏览器验收。
- 深色主题命中高亮：`animation-fill-mode: forwards` 优先于普通 `background` 覆盖，改用独立 `animation-name: word-hit-blink-dark`。
- 悬浮面板（放大镜）必须 `pointer-events: none`，否则偷走下方 `mousemove/mouseleave`；控件放固定表头不放悬浮面板。
- 缩略图网格 `.list-group` 继承 flex 改 grid 后必须写死 `grid-auto-rows: 140px`（响应式区另有 clamp），否则行重叠/间距错。
- `overflow:auto` 的 flex 子项（`#imagePane`）要 `min-height: 0`，操作按钮放滚动容器外独立 footer，否则小视口被撑破或按钮滚走。
- Electron 下 `window.prompt` 返回 null、`window.open` 开系统浏览器、`beforeunload` 拦程序化导航：用 Bootstrap 弹窗、同页浮层；离开前置 `allowLeave` 并移除监听。
- `aiohttp` 静态路由 `{name:.+}` 才能服务 `vendor/bootstrap.min.css`。
- 其他：AIOHTTP 路由改动要重启 ComfyUI；所有磁盘/模型数据一律 `textContent`；`innerHTML` 只允许字面量由 `test_invariants.py` 守。

## 6. 回归测试

前端改动：`node --check editor/*.js` 逐个、`node tests/check_globals.js`、`node tests/test_editor_frontend.js`；后端路由/前端联调：重启 ComfyUI + 真实浏览器。测试体系详见 [TESTING-RELEASE.md](TESTING-RELEASE.md)。
