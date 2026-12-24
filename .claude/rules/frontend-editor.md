---
paths:
  - "editor/**"
  - "src/editor/**"
  - "js/**"
  - "package.json"
  - "tsconfig.json"
---

# 编辑器前端规则

适用：`editor/**`、`src/editor/**`、`js/**` 与 TS 构建配置（`package.json`/`tsconfig.json`）。完整架构、状态机与踩坑记录见 [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md)，TS 迁移见 [docs/TS-MIGRATION.md](../../docs/TS-MIGRATION.md)。

## 加载与全局作用域

- 编辑器是普通 `<script>`（不是 ES module），所有脚本共享全局作用域；加载顺序的唯一真相是 `tests/script_order.js`，`editor/index.html` 与测试都对齐它。新增/移动脚本必须同步该文件并跑 `node tests/check_globals.js` 与 `node tests/test_editor_frontend.js`。
- `editor/core.js` 只放**纯函数**：不碰 DOM、不读 `state`、不异步；给定入参返回结果。`joinSentences(sentences, seps)` 的默认参数由 `app-core.js: bodyText()` 绑定 state。`drag-reorder.js` / `splitter.js` 只碰 DOM、不读 state。
- `editor/core.js`、`app-editor.js`、`app-env.js`、`drag-reorder.js`、`splitter.js` 是编译产物：唯一源文件是 `src/editor/` 下同名 `.ts`（共享类型与未迁移 JS 的 ambient 声明在 `src/editor/types.d.ts`）。改这五个必须改 `.ts` 后 `npm run build`，**不要手改产物**；`tests/test_editor_ts.py` 守 typecheck、字节级新鲜度与导出面基线（core 42 函数 + 8 常量；app-editor 46 函数 + 12 词法绑定；app-env 6 函数 + 3 绑定；drag-reorder 1 函数 + 3 常量；splitter 13 函数 + 3 常量）。TS 源保持 classic script：不得出现 `import`/`export`（含 `import type`/`export type`）、`enum`/`namespace`，跨文件函数保持顶层 `function` 声明；注释里不要写 `?w=数字` 或 `.innerHTML = 标识符`（会随产物触发 `test_invariants.py` 扫描）。
- `editor/vendor/` 是本地化 Bootstrap，不能移进 `js/`（`WEB_DIRECTORY="./js"` 会把所有 `*.js` 注入画布）；`tests/test_invariants.py` 守这条。

## DOM、安全与 Electron

- 磁盘/用户/模型返回内容一律 `textContent`；`innerHTML` 只允许写死字面量拼接，禁止插值（`tests/test_invariants.py` + `test_editor_frontend.js` XSS 回归）。模型输出同样按不可信数据处理。
- Electron 下 `window.prompt()` 返回 null，`window.open()` 会开系统浏览器：用 Bootstrap 弹窗/同页浮层；离开前记得 `allowLeave` 并移除 `beforeunload` 监听。
- `fetch` 的 GET/HEAD 不能带 body；纯前端状态（如未保存标记）不要绕服务器往返。`TestClient` 不检查这条，UI 改动必须真浏览器验收。
- Bootstrap 的 `.btn-group`/`.d-flex`/`.row` 自带 `display` 会盖过 `[hidden]`（如 `.localmt-bar[hidden]` 必须显式 `display:none !important`）。排查时同时看 `hidden` 属性、`getComputedStyle().display` 与 `offsetWidth`。
- `.btn` 是 inline-block，不要覆盖 `--bs-btn-*` 尺寸；交给 `.btn-sm`。缩略图网格写死 `grid-auto-rows: 140px`（响应式区另有 clamp）。`overflow:auto` 的 flex 子项补 `min-height: 0`，操作按钮放在滚动容器外的 footer。悬浮面板必须 `pointer-events: none`。深色主题命中高亮用独立 `animation-name`，不能只覆盖 `background`。`aiohttp` 静态路由保持 `{name:.+}`（`routes.py`）。

## 状态与交互不变量

- `state.sentences[i]` 始终是整行原文（Tag 模式也是整行）；tag 数组只是 `splitTags()` 渲染视图，不要新增 tag 数组状态。保存必须走 `bodyText()` → `joinSentences()`，保留 `seps`。
- 整句重排用 `core.js: reorderSentences()`（`seps` 留位置槽、新末句清空、中间空槽补空格），并同步搬 `state.translations`；Tag/整句共用 `moveInArray` 插入语义。
- 选词高亮是全局单例：任何清空选中都要扫 `.word.picked, .tag-chip.picked`，清空入口是 `clearWordSelection()`。
- 全局快捷键集中在 `app-core.js` 的 `document` keydown handler：带 mod 的在 `if (!mod) return` 后；不带 mod 的放前面并判 `INPUT/TEXTAREA/SELECT/isContentEditable`。上下张复用 `step(±1)`，不要另写逻辑；新键先看 `docs/ARCHITECTURE.md` 的快捷键表。
- 设置弹窗关闭走 `hide.bs.modal`：`settingsDirtyFields()` 返回 `pending`（关窗会丢）与 `applied`（已立即落盘，目前只有翻译引擎）；文案由 `settingsDiscardMessage()` 生成，绝不能把已生效的改动说成“会丢失”。快照在异步加载完提示词之后再拍；保存成功后更新快照，`persistEngine()` 成功后**不**更新快照。字段清单以 `app-core.js: readSettingsFields()` 为准，不要硬编码“几样东西”。
- 拖拽内核 `drag-reorder.js`：pointer 事件、5px 阈值、`box-shadow` 指示线（不插 DOM、不改 border）、拖完吞一次 click 并带定时兜底；整句只从 `⠿` 手柄发起。左栏拖拽只改内存顺序，松手必须走改名预览；搜索/审阅筛选/相似度视图/批量勾选时 `canDrag` 必须为 false。重复挂载前先 `destroy()` 旧内核（`fileListDragHandle`）。
- 三栏分隔条只在 `≥992px` 接管栅格，保持列上 `col-12 col-lg-*` 类；宽度存比例（`captionEditor.paneWidths`），拖动只改相邻栏；窗口变窄按比例夹紧但**不回写** localStorage；双击/Enter 移除行内变量并删存储键。`PANE_FIXED_WIDTH` 必须与 CSS `--ce-splitter-w` / `column-gap` 同步（`test_invariants.py` 守）。

## 翻译、语义与相似度界面

- 引擎是三态 `baidu/local/api`：统一走 `core.js: normalizeEngine()`；就绪徽标走 `translateReadiness()`；`persistEngine()` 只提交 `translate_engine` 一个字段。译文三态判断走 `hasTranslation()`，`{error}` 不算已翻译；tag 释义三态 `resolveTagGloss` 返回 `null` 表示本次没查成、不能缓存为“没有”。
- 语义检索：`≈` 来源标记必须在三处渲染点（`renderSuggest`、`showInputChips`、`loadAddTagHelp`）同时存在；搜索缓存键含 `searchEpoch`，保存设置后 `invalidateTagSearchCache()`；状态行文案只由 `semanticStatusText()` 给；离开语义设置面板/构建结束必须 `stopSemanticPoll()`。
- 相似度视图只改变 `visibleItems()` 的结果（审阅筛选 → 搜索 → 相似度视图）；进入模式锁定参照，点别的图不改参照；“每组留首张”只勾选可见的非代表成员；模式/阈值/排序变化清空批量勾选；空列表按原因给“查看全部”，被筛掉当前图只提示不自动跳走。阈值/排序存 localStorage，模式与参照不持久化。

## 验证

- 改动 `editor/*.js`：`node --check editor/*.js`（逐个文件），跑 `node tests/check_globals.js` 与 `node tests/test_editor_frontend.js`。
- 改动 `src/editor/*.ts`：包根 `npm ci`（首次）→ `npm run build` → `npm run typecheck` → 跑全套（`test_editor_ts.py` 会比对源与产物；缺本地 TypeScript 直接失败并提示 `npm ci`）。
- 迁移新文件到 `src/editor/`：把对应的 `declare function`/`declare const` ambient 从 `src/editor/types.d.ts` 删掉（避免重复声明），把产物名加入 `tests/test_editor_ts.py` 的 `GENERATED` 并登记导出面基线。
- HTML/Python 路由联动或 UI 行为：重启 ComfyUI 后用真实浏览器（`ego-browser`）验证；量尺寸用 `getBoundingClientRect()` / `getComputedStyle()`，不要目测截图。
