# TypeScript 增量迁移：审计与设计

> 状态：**Phase 1、Phase 2a 与 Phase 2 可选热身已实现（2026-12-24）**——`src/editor/` 现有 `core.ts`、`app-editor.ts`、`app-env.ts`、`drag-reorder.ts`、`splitter.ts`（共享类型在 `types.d.ts`），对应 5 个 `editor/*.js` 产物提交入库并由 `tests/test_editor_ts.py` 锁死；Phase 2 其余文件（`app-core`、`app-images`、`app-tag`、`app-convert`、`app-local-edit`、`app-similarity`、`app-history`、`app-fav` 等）未开始。下文保留原审计与设计内容供对照。
> 范围：仅前端 `editor/` 的构建链与 `core.js` 迁移。**不改 Python 后端**，不引入 bundler / ES module，不改脚本加载方式，不把本次工作变成模块化重构。

## 1. 结论

- 可行，且能做到零后端改动、零运行时新依赖：新增 `src/editor/` 放 TypeScript 源文件，用 `tsc` 7.1.2 的 classic-script 模式编译回 `editor/*.js`（**产物提交入库**）。浏览器、`routes.py` 静态路由、`editor/index.html`、`tests/script_order.js`、以及两个 Node 前端测试都无需改路径。
- Phase 1 只迁 `core.js`（42 个函数 + 8 个顶层 `const`，纯函数、无 DOM/state/异步）。严格配置下原始 `core.js` 直接当 `.ts` 编译会有 97 个诊断（主要是隐式 `any`）且 `noEmitOnError` 不产出——这是需要类型标注的工作量；原型中放宽 strict 并补一处标注后，编译产物替换临时副本，`node --check`、`check_globals.js`（仍为 361 个全局函数）、`test_editor_frontend.js` 全部通过。按 §2.2 完成标注后，最终 strict 配置预计可产出同形产物（需在 Phase 1 实现时用实际编译验证）。
- 关键约束是**保持普通 `<script>` 的全局语义**：源文件不得出现 `import` / `export`（含 `import type` / `export type`），顶层跨文件函数必须仍是 `function` 声明；类型放非模块的 `.d.ts`。TS 7.1.2 没有 `module: "none"`，且不再提供关闭 `"use strict"` 注入的开关；实测对 `core.js` 无影响（全文无 `this` / `arguments`，测试全绿）。
- Phase 2 顺序建议：先 `app-editor.js`，再（可选热身的 `app-env.js` / `drag-reorder.js` / `splitter.js`），最后 `app-core.js`；`manage.js` 是独立页面、`js/caption_editor_hotkey.js` 是画布 ES module，均不在本次范围内。

## 2. 审计发现

### 2.1 加载链、全局作用域与测试约束

- 编辑器页加载 13 个普通 `<script>`，共享全局作用域；顺序唯一真相是 [tests/script_order.js](../tests/script_order.js)，[editor/index.html](../editor/index.html) 与两个前端测试都对齐它（`core.js` 必须第一、`app-core.js` 最后）。[tests/check_globals.js](../tests/check_globals.js) 用 `vm.runInContext` 真跑每个文件，通过 `Object.keys(sandbox)` 差集找**函数声明**、查同名覆盖，并核对 HTML 里的 `<script src="/caption-editor/web/...">`；正则要求标签不带 `type`/`defer`/查询串，且注释里也不能混入匹配的假标签。
- [tests/test_editor_frontend.js](../tests/test_editor_frontend.js) 按同一顺序把 13 个文件灌进同一个 `vm` 沙箱：`get(name)` 用 `vm.runInContext(name)` 既取全局函数属性，也取全局词法 `const`/`let`。测试会直接改 `state.*`、`findState`、`washState`、`batchDeletePlan`、`localEdit*` 等可变绑定，还会临时替换 `selectFile`、`searchTags`、`api`、`openLocalEditModal` —— 这些函数必须是**可写的全局函数声明**，不能变成 `const` 箭头函数或模块导出。
- `check_globals.js` 只认顶层 `function` 声明（`const`/`let` 在全局词法域，不在 `Object.keys` 里），并通过值差集把函数记入 owner 表；跨脚本同名 `const`/`let` 重复声明仍会在 vm 加载时报 `SyntaxError`，但把跨文件函数改写成 `const foo = () => {}` 会失去全局对象属性/可写性（测试打桩依赖），也不再出现在 owner 表里。因此保持“跨文件可调用项 = `function` 声明”的约定。
- [routes.py](../routes.py) 的静态路由把 `editor/` 下**任意相对路径文件**直接 `FileResponse`（无扩展名白名单、无显式 `Cache-Control`）；`index.html` / `manage.html` 才有 `no-cache`。因此 TS 源码放在 `editor/` 外（`src/editor/`）更干净；产物仍需提交，ComfyUI 运行时不依赖 Node/npm。`__init__.py` 的 `WEB_DIRECTORY="./js"` 只注入 `js/`，不要把产物或源码放到 `js/`。
- [tests/test_invariants.py](../tests/test_invariants.py) 会对 `editor/*.js` 的**原始文本**做扫描（注释也算）：
  - `innerHTML` 赋值只允许字面量拼接，禁止模板字符串插值；
  - 所有 `[?&]w=(\d+)` 的集合必须等于 `routes.THUMB_WIDTHS_IN_USE`（`{160, 200}`）；
  - `editor/splitter.js` 中须有字面量 `const PANE_FIXED_WIDTH = <数字>;`（迁移 `splitter.js` 时才受影响）。
  TS 默认保留注释，所以**不要**在 TS 源码注释里写 `?w=512`、`.innerHTML = variable` 之类的示例；产物会原样带出并触发不变量失败。`test_editor_frontend.js` 只在 vm 里读取并执行 JS、不扫描或快照 JS 源码文本；它只对 `index.html` 做子串断言。
- `editor/manage.js` 是独立页面（`manage.html` 只加载 vendor + 它），与 `app-core.js` 有 9 个同名顶层声明（`API`、`state`、`api`、`toast`、`THEME_KEY`、`currentTheme`、`applyTheme`、`toggleTheme`、`bindEvents`），不能与编辑器脚本进同一个 TS 全局程序。`js/caption_editor_hotkey.js` 是 ES module（`import { app } from "../../scripts/app.js"`），属于画布扩展，不在本次范围。

### 2.2 `core.js` 审计

- [editor/core.js](../editor/core.js)：815 行、**42 个函数 + 8 个顶层 `const`**，无 DOM / `state` / `fetch` / 异步，完全符合纯函数边界。消费方：`app-core.js`（`joinSentences`、`looksLikeTags`、`moveInArray`、`shortPath`、`checkBaiduCredentials`、`captionBadge`、`fmtBytes`、审阅/相似度/引擎/设置的归一与文案）、`app-editor.js`（词干、词区间、查找替换、tag 切分、重排、`hasTranslation` 等）、`app-tag.js`、`app-fav.js`、`app-history.js`（`shortAgo`）、`app-images.js`、`app-convert.js`（`fmtBytes`）、`app-similarity.js`（整组相似度纯函数与 `SIMILARITY_PRESETS`）。`drag-reorder.js` / `splitter.js` / `app-local-edit.js` / `app-env.js` 不依赖 `core.js`。
- 跨文件仍以**全局词法绑定**暴露的常量：`BAIDU_MIN_LEN`（`app-core.js`）、`SIMILARITY_PRESETS`（`app-core.js`、`app-similarity.js`）；其余 6 个常量只在 `core.js` 内部使用（测试通过 vm 间接覆盖）。`SIMILARITY_MIN/MAX`、`SIMILARITY_MODES/SORTS`、`TRANSLATE_ENGINES`、`RECAPTION_BACKENDS` 的值和名字不要改。
- 测试会故意给 `core.js` 传脏数据/旧数据：`fmtBytes(undefined | 'abc' | -5)`、`hasTranslation(null | undefined | {cached: true} | {error} | {text: ''})`、`normalizeEngine(undefined | 'nope')`、`similarityStatusText` 的残缺状态、`settingsDirtyFields(null, null)` / 半截快照、`reviewMatches(null, 'all')`、`translateReadiness(null)`、`duplicateOrderedItems(items, null)`、`duplicateKeepPlan(null, …)`、`duplicateKeepPlan` 用测试 realm 构造的 `Set` 与 `Map`。因此类型要**如实建模现有的宽容输入**（相关参数都带 `| null | undefined`），不能借 strict 之名改运行行为；测试文件本身是 JS、不在 TS 工程里受类型检查，这样标注是为了忠实描述运行时契约。
- 首次 strict 化会强制碰到的改动点（都是类型层修正，不是行为重构）：
  - `findMatches` 的 `hay/needle` 三元表达式在 TS 里不能关联收窄 → 直接 `const needle = caseSensitive ? query : query.toLowerCase();`（行为等价）。
  - `replaceAllMatches` 的 `Map<number, FindMatch[]>`、`byIndex.get(...)`、`next[index]` 在 `noUncheckedIndexedAccess` 下需局部断言；`moveInArray` 的 `splice` 解构、`shortPath` 的 `parts[...]`、`fmtBytes` 的 `units[i]` 同理，用 `!` 保留原有抛错/越界语义，不加静默兜底。
  - `similarityStatusText` 的 `st.index || {}`、`translateReadiness` 的 `cfg || {}`、`settingsDirtyFields` 的 `current || {}` 需显式标注目标类型；`similarityScoreOf` / `duplicateKeepPlan` 的跨 realm 鸭子类型判断（`typeof scores.get === 'function'`、`typeof visibleStems.has === 'function'`）保留运行时判断，用结构化断言过类型，**不要换 `instanceof Map/Set`**；`duplicateOrderedItems` 的 `new Map(list.map(...))` 需显式元组类型。
  - `normalizeSimilarityMode/Sort`、`normalizeEngine`、`normalizeRecaptionBackend` 用 `as const` 元组 + 收窄返回联合类型；`similarityStatusText` 需要 `StatusText` 返回标注，否则 `tone` 会宽化成 `string`。
  - `hasTranslation` 参数用宽容的 `TranslationLike`（带 `[key: string]: unknown` 索引签名，接受 `{cached: true}` 这类缺字段对象）；存入 `state.translations` 的领域类型仍是三态 `null | {text} | {error}`。
  - `shortAgo` 的 `pad`、`similarityFilterAndSort` 的 `score`、`settingsDirtyFields` 的 `text/path/noSlash/asBool` 需要补参数类型；隐式 `any`（`new Set()`、`new Map()`、`const out = []`、`pending/applied/parts`）补显式泛型/标注。
- 必须原样保留的语义（迁移时不做“顺手清理”）：
  - `||` / `??` / `== null` 的区别：`joinSentences` 缺失分隔符退回空格、`replaceAtRange` 用 `||`、`replaceAllMatches` 用 `??`、`settingsDirtyFields` 的 `String(v == null ? '' : v)`、`Number(...) || 0` 等；
  - 严格布尔比较：`reviewed === true` / `!== true`、`python_exists === false` / `model_exists === false`、`typeof entry.text === 'string'`、`typeof v === 'number'`；
  - 所有返回新数组/对象的不可变性、`tone` 字面量、中文文案与字段顺序；
  - 对实际上不接受 `null` 的入参（`wordStem`、`dedupe`、`shortPath`、`splitSentencesClientWithSeps`）保持 `string`，不要为了“安全”加运行时兜底。

### 2.3 工具链实测（本机 Node 24.22.1 / npm 12.0.2 / TypeScript 7.1.2）

在系统临时目录做了完整探针（未触碰仓库），关键结论：

| 项 | 实测结果 | 对设计的影响 |
|---|---|---|
| `module: "none"` | TS 7.1.2 已移除（`TS6046`）；`module: "esnext"` + `moduleDetection: "legacy"` 对无 import/export 的 `.ts` 产出与原文件同形的普通脚本 | 用 `esnext` + `legacy`；不要用 `moduleDetection: "force"`（会自动追加 `export {};`） |
| 意外模块语法 | TS 7 对 `export function` / `export {}` **不报错**（常规配置下原样输出）；无 `"type"` 时 Node 24 的 `node --check` 会按自动检测当 ESM 返回 0 | `package.json` 写 `"type": "commonjs"`，`node --check` 才能对 export 报错；`check_globals.js` 的 vm 加载也会报 SyntaxError，二者兜底 |
| 默认严格性 | TS 7 默认 `strict: true`；`alwaysStrict` 默认 `true` 且 `alwaysStrict: false` 被移除（`TS5108`），无论 `strict` 怎么设都注入 `"use strict";` | 接受产物首行 `"use strict";`；`core.js` 已核对无 `this`/`arguments`，模拟编译测试全绿；Phase 2 每个文件前要做 sloppy-mode 检查 |
| 目标/库 | 默认 target 是 `es2026`，需显式 `es2022`；`lib: ["es2022","dom"]`、`types: []` 足够（无需 `@types/node`） | 保持 `const`、原生 `async`、正则/模板字面量；避免降级 helper 污染全局 |
| `allowJs` + `rootDir`/`outDir` | TS 7 会把 `outDir`（`editor/`）从 include 自动排除，同时 include `editor/*.js` 会被静默忽略；include `outDir` 之外的 JS（如 `js/*.js`）会报 `TS5055`/`TS6059`，去掉 `rootDir` 时 tsc 会把 JS 重排复制进 `outDir` | 构建配置只含 `src/editor/**/*.ts`；未迁移 JS 不进编译程序 |
| 现有 `jsconfig.json` | 用 TS 7 跑 `--noEmit` 有 1660 个错误（JS 无标注 + strict 默认开），且会扫描生成的 `editor/core.js` | Phase 1 删除 `jsconfig.json`，避免误导；需要时另建 `noEmit` 的 JS 检查配置 |
| `incremental: true` | 会生成 `.tsbuildinfo`，且实测删掉产物后重跑退出 0 却不重产出 | Phase 1 关闭 |
| `noEmitOnError` | 默认 false，有类型错误仍会写产物；设为 true 后错误时不覆盖 `editor/*.js` | 必须开启 |
| `newLine` / BOM / sourceMap | `newLine: "lf"` 产出 LF 无 BOM；`sourceMap` 的 `sources` 依赖 outDir 相对位置，临时目录校验时字节会变 | 显式 `newLine: "lf"`；Phase 1 不开 sourceMap；`removeComments` 关（保留中文文档注释）、`declaration` 关 |
| 产物稳定性 | 同一源码编译到两个不同临时 outDir，JS 字节完全一致（无时间戳/绝对路径） | 可做严格字节级新鲜度校验 |
| 原始 `core.js` + 严格配置 | 97 个诊断（主要是 `TS7006` 隐式 any，另有 null/索引类型），`noEmitOnError` 下不产出文件 | 预期工作量；标注完成前 `npm run build` 失败且不覆盖旧产物是正确保护 |
| 真实 `core.js` 原型（放宽 strict + 1 处标注） | 815 行 → 828 行，一次性格式重排（约 836 行增删），注释保留，首行 `"use strict";`；替换后 `check_globals.js` 仍为 361 个全局函数、`test_editor_frontend.js` 全部通过 | 首迁 diff 较大属预期，评审以 `src/editor/core.ts` 为准；最终 strict 产物预计形状相同，需先按 §2.2 标注并在实现时实际验证 |
| 根 `package.json` | 本机 ComfyUI 的 custom node 加载只读 `__init__.py` / `pyproject.toml`，不读 `package.json`；同级 `rgthree-comfy` 已有 package.json + tsconfig；`editor/` 静态路由不会暴露根目录新文件。注意 `"type": "commonjs"` 会覆盖整棵目录树，`js/caption_editor_hotkey.js`（ES module）会因此被 Node 判成 CJS | 根 `package.json` 安全；`private: true` + `type: commonjs`；新增 `js/package.json` `{"private": true, "type": "module"}` 让 `node --check js/caption_editor_hotkey.js` 继续通过（浏览器忽略 package.json，ComfyUI 只注入 `*.js`） |
| TypeScript 体积 | `npm install --save-dev --save-exact typescript@7.1.2` 约 35 MB `node_modules`（TS 7 原生编译器按平台装 optional 二进制）；`package-lock.json` 需入库 | `node_modules/`、`*.tsbuildinfo` 加入 `.gitignore`；只做 devDependency |

### 2.4 Phase 2 边界速览（为 Phase 1 类型设计留口）

| 文件 | 行数 / 函数数 | 顶层可变词法 | 迁移难度与要点 |
|---|---:|---|---|
| `app-core.js` | 2648 / 83 | 11（`state`、`API`、计时器、`settingsSnapshot` 等） | 高：全局 hub，`state` 40 个属性、129 个 DOM id、启动/事件/测试打桩锚点，**最后迁** |
| `app-editor.js` | 1442 / 46 | 12（`findState`、`wordPick`、`selectionBar`、`pendingReplace` 等） | 高：编辑核心、6 个跨文件共享绑定，**Phase 2 先迁** |
| `app-images.js` | 1263 / 44 | 7（`washState`、`browseTarget`、`batchDeletePlan` 等） | 高：图片管理 hub |
| `app-tag.js` | 673 / 23 | 3（`tagGlossCache`、`pendingAddTag`…） | 中高：与 app-editor/fav 互相调用 |
| `app-convert.js` | 738 / 28 | 8（`convert*` 流程变量） | 中高：DOM 密集 |
| `app-local-edit.js` | 524 / 21 | 12 | 中高：canvas API + `washState` |
| `app-similarity.js` | 477 / 21 | 3 | 中：`state.sim*` 集中 |
| `app-history.js` | 474 / 11 | 1（`historyState`，另有动态属性） | 中：动态属性、回滚写 state |
| `app-fav.js` | 449 / 22 | 3 | 中：共享 `selectionBar`/`pendingReplace` |
| `app-env.js` | 197 / 6 | 3 | 低：无 state，可做热身 |
| `drag-reorder.js` / `splitter.js` | 193 / 1、266 / 13 | 3 / 3 | 低–中：只碰 DOM；splitter 受 `PANE_FIXED_WIDTH` 正则约束 |
| `manage.js` | 483 / 18 | 3 | 独立页面、与 app-core 重名，单独处理 |

`state` 的关键形状：`sentences: string[]` / `seps: string[]` 等长平行数组；`translations` 三态；`items: FileItem[]`（`routes.py:525-539` 的 9 个字段，客户端会原地改 `has_caption`/`backed_up`/`reviewed`/`image*`）；`simScores: Map|Record|null`、`simGroups: SimilarityGroup[]|null`、`simStatus`；`undoStack` 混放文本快照与删除撤销项；`selected`/`unsaved`/`favoriteKeys`/`searchHits` 是 `Set`。跨文件共享的全局词法还有 `tagGlossCache`、`selectionBar`、`pendingReplace`、`replaceToken`、`magApi`、`inputHelpTimer`、`pendingAddTag`、`addTagTimer`、`washState`、`browseTarget`；`window.browseParent` 是运行时挂的动态属性。audit 时全仓库 `editor/*.js` 未发现任何 `this` / `arguments` 使用（forced strict 的主要风险点是未声明赋值等，Phase 2 逐文件用 strict 副本跑测试确认）。

## 3. 推荐方案

### 3.1 目录与产物

```text
src/editor/
  types.d.ts          # global（无 import/export）的领域类型，只擦除、不产出 JS
  core.ts             # classic script 源文件：无 import/export，顶层 function/const
tsconfig.json
package.json          # private, "type": "commonjs", devDependency typescript 7.1.2
package-lock.json
js/package.json       # private, "type": "module"：保住画布扩展 ES module 的 Node 归类
   │  npm run build  (tsc -p tsconfig.json，1:1 输出)
   ▼
editor/core.js        # 编译产物，提交入库；浏览器 / vm 测试 / routes.py 直接读取
editor/app-*.js …     # 未迁移文件保持手写 JS 不动
```

- **源码放 `editor/` 外**：`routes.py` 会公开 `editor/` 下任意文件；放 `src/editor/` 不会被静态路由暴露，也不会被 `test_invariants.py` 的 `editor/*.js` 扫描误伤。
- **产物原位输出到 `editor/`**：`editor/index.html`、`tests/script_order.js`、`tests/check_globals.js`、`tests/test_editor_frontend.js`、`tests/test_invariants.py`、`routes.py` 全部零改动。
- **产物提交入库**：ComfyUI 运行时只服务磁盘上的 `editor/core.js`，面向用户的安装环境不应要求 Node/npm。开发者改 `src/editor/*.ts` 后运行 `npm run build` 并提交产物；`tests/test_editor_ts.py` 负责防漂移。
- **每文件 1:1 迁移**：Phase 2 把 `src/editor/app-editor.ts` 编译为 `editor/app-editor.js`，仍在原路径、原顺序加载。TS 全局脚本程序会把同一项目内多个 `.ts` 的顶层声明放在同一全局作用域，恰好镜像浏览器语义（重复声明会直接报 `TS2451`/`TS2393`）。
- 暂不采用的方案：
  - `.ts` 与 `.js` 同放 `editor/`：源码会被静态路由暴露，且源/产物混在一起易误改产物。
  - 输出到 `editor/dist/` 或 `build/`：要改 HTML、ORDER、测试与路由，收益为零。
  - bundler / ES module：破坏现有 Electron/iframe 验证过的加载契约，属于另一个“模块化”项目；本方案只争取类型安全。
  - 只上 JSDoc + `checkJs`：现有 `jsconfig.json` 在 TS 7 下已有 1660 个错误，且无法获得 strict 的增量收益。

### 3.2 `tsconfig.json`（建议稿）

```json
{
  "compilerOptions": {
    "target": "es2022",
    "lib": ["es2022", "dom"],
    "types": [],
    "module": "esnext",
    "moduleDetection": "legacy",
    "rootDir": "src/editor",
    "outDir": "editor",
    "strict": true,
    "noUncheckedIndexedAccess": true,
    "noImplicitReturns": true,
    "noFallthroughCasesInSwitch": true,
    "noUnusedLocals": true,
    "erasableSyntaxOnly": true,
    "isolatedModules": true,
    "verbatimModuleSyntax": true,
    "newLine": "lf",
    "noEmitOnError": true
  },
  "include": ["src/editor/**/*.ts"]
}
```

说明：不写 `noEmit`（`npm run typecheck` 用 CLI `--noEmit`，同一份配置直接可 emit）；不写 `alwaysStrict`（TS 7 已移除关闭选项）；不开 `exactOptionalPropertyTypes`（与现有显式 `undefined` 传参摩擦大）、`noUnusedParameters`、`sourceMap`、`removeComments`、`declaration`、`incremental`。`include` 的 `**/*.ts` 会带上 `.d.ts` 且不产出 JS。

### 3.3 `package.json` 与脚本（建议稿）

```json
{
  "name": "comfyui-caption-dataset",
  "version": "0.0.0",
  "private": true,
  "type": "commonjs",
  "scripts": {
    "build": "tsc -p tsconfig.json",
    "typecheck": "tsc -p tsconfig.json --noEmit",
    "check": "tsc -p tsconfig.json --noEmit && node tests/check_globals.js && node tests/test_editor_frontend.js"
  },
  "devDependencies": {
    "typescript": "7.1.2"
  }
}
```

TypeScript 精确锁 `7.1.2`（不用 `^`）：emit 排版/行为变化会破坏字节级新鲜度比较。`package-lock.json` 入库；当前环境默认 registry 是 npmmirror，若希望 lockfile 在别的网络环境可复现，落地时可用官方 registry 重新生成。`"type": "commonjs"` 保持现有 `tests/*.js` 的 `require` 语义，并让 `node --check` 能识别误加的 `export`；它同时作用于整个目录树，所以必须加 `js/package.json`（`{"private": true, "type": "module"}`），否则 `node --check js/caption_editor_hotkey.js` 会把合法 ESM 判成 CJS 报错。`npm ci` / `npm run build` 都在包根（本仓库目录）执行；`tests/run_all.py` 启动子进程时 cwd 是 ComfyUI 根，因此 TS 测试必须自己锚定包根（见 §3.6）。

### 3.4 核心数据结构（`src/editor/types.d.ts` 起步范围）

`types.d.ts` 不能有顶层 `import`/`export`，否则会成为模块、全局类型不可见。Phase 1 先定义 `core.ts` 需要与跨 Phase 2 共享的领域类型（只定义类型，不 `declare` 任何运行时变量）：

```ts
type ReviewFilter = 'all' | 'unreviewed' | 'reviewed';
type TranslateEngine = 'baidu' | 'local' | 'api';
type RecaptionBackend = 'local' | 'api';
type SimilarityMode = 'off' | 'similar' | 'duplicates';
type SimilaritySort = 'similarity' | 'stem';
type StatusTone = 'ok' | 'warn' | 'busy' | 'muted';
type SettingsValue = string | number | boolean | null | undefined;

interface FileItem {
  stem: string; image: string; image_mtime_ns: number; image_size: number;
  has_caption: boolean; caption_mtime: number; caption_size: number;
  backed_up: boolean; reviewed: boolean;
}
interface Reviewable { reviewed?: boolean; }
interface Captionable { has_caption?: boolean; }
interface WordHitTokens { readonly tokens: readonly string[]; }
interface StemItem { stem: string; }

interface WordOffset { start: number; end: number; }
interface FindMatch { index: number; start: number; end: number; text: string; }
interface SentenceSplit { sentences: string[]; seps: string[]; }
interface CaptionBadge { text: string; title: string; }
interface ReadinessBadge { ready: boolean; label: string; title: string; }
interface StatusText { text: string; tone: StatusTone; }
interface SettingsDirty { pending: string[]; applied: string[]; }
interface SettingsDirtyLike {
  readonly pending?: readonly string[];
  readonly applied?: readonly string[];
}

// 存储态是三态；hasTranslation 的入参用宽容的 TranslationLike（索引签名接受任意附加字段）
type TranslationEntry = null | { text: string } | { error: string };
interface TranslationLike {
  readonly text?: unknown; readonly error?: unknown;
  readonly [key: string]: unknown;
}

interface SimilarityIndexStatus {
  state?: string; count?: number; reason?: string;
  missing?: number; changed?: number; removed?: number;
}
interface SimilarityBuildStatus {
  running?: boolean; busy_other?: boolean; done?: number; total?: number;
  last_error?: string; root?: string; started_at?: number;
}
interface SimilarityStatus {
  ok?: boolean; root?: string; python?: string; python_exists?: boolean;
  model?: string; model_exists?: boolean;
  index?: SimilarityIndexStatus; build?: SimilarityBuildStatus;
}
interface SimilarityGroup {
  representative: string; stems: readonly string[];
  size?: number; scores?: Readonly<Record<string, number>>;
}
type SimilarityScores =
  | ReadonlyMap<string, number>
  | Readonly<Record<string, unknown>>;
interface SimilarityFilterOptions {
  refStem?: string | null | undefined;
  scores?: SimilarityScores | null | undefined;
  threshold?: number | string | null | undefined;
  sort?: SimilaritySort | string | null | undefined;
}

interface ReadinessConfig {
  translate_engine?: string | null;
  baidu_configured?: boolean | null;
  openai_base_url?: string | null;
  openai_has_key?: boolean | null;
  openai_model?: string | null;
}
interface SettingsFieldsSnapshot {
  root: string; appId: string; secret: string;
  system: string; character: string; style: string;
  translate_engine: string;
  openaiBaseUrl: string; openaiKey: string; openaiModel: string;
  recaptionBackend: string; recaptionModel: string;
  comfyWashWorkflow: string; comfyWashTemplate: string; comfyBaseUrl: string;
  embeddingEnabled: boolean; ollamaBaseUrl: string;
  embeddingModel: string; embeddingNumGpu: string;
  similarityPython: string; similarityModel: string; similarityIdleTimeout: string;
}
type SettingsFieldsInput = Partial<Record<keyof SettingsFieldsSnapshot, SettingsValue>>;
```

参数可空性/宽容签名（实现时照此标注）：`captionBadge(item: Captionable | null | undefined)`、`reviewMatches(item: Reviewable | null | undefined, mode: unknown)`、`hasTranslation(entry: TranslationLike | null | undefined)`、`translateReadiness(cfg: ReadinessConfig | null | undefined)`、`settingsDirtyFields(current: SettingsFieldsInput | null | undefined, saved: SettingsFieldsInput | null | undefined)`、`settingsDiscardMessage(dirty: SettingsDirtyLike | null | undefined)`、`similarityStatusText(st: SimilarityStatus | null | undefined)`、`similarityScoreOf(scores: SimilarityScores | null | undefined, stem: string)`、`similarityFilterAndSort<T extends StemItem>(items: readonly T[] | null | undefined, options: SimilarityFilterOptions = {})`、`duplicateOrderedItems<T extends StemItem>(items: readonly T[] | null | undefined, groups: readonly (SimilarityGroup | null | undefined)[] | null | undefined)`、`duplicateKeepPlan(groups: readonly (SimilarityGroup | null | undefined)[] | null | undefined, visibleStems: ReadonlySet<string> | readonly string[] | null | undefined)`；`joinSentences` / `moveInArray` / `moveTag` / `reorderSentences` / `findMatches` / `replaceAllMatches` 的数组入参按 §2.2 同样接受 `null | undefined`。归一函数 `normalizeEngine` / `normalizeRecaptionBackend` / `normalizeSimilarityMode` / `normalizeSimilaritySort` / `normalizeReviewFilter` 的入参为 `unknown`。`hasTranslation` 也可以直接把入参标成 `unknown`（内部先 `typeof entry === 'object'` 再读 `text`），两种写法都保持运行时不变。

`EditorState`、`EditorConfig`、`UndoEntry`、`HistoryState`、`LocalEditRegion`、`PendingReplace`、`Bootstrap` ambient 等随 Phase 2 首次使用它们的文件一起加入（可先按审计结果写在设计评审里）。Phase 2 开始后 `.d.ts` 里的 `declare const state` / `declare function …` 只用于**还没迁移的 JS 文件**；可写词法绑定（`selectionBar`、`pendingReplace`、`replaceToken`、`pendingAddTag`、`addTagTimer`、`magApi`、`inputHelpTimer`、`washState`、`browseTarget`）必须用 `declare let`，对象型常量（`state`、`wordPick`、`findState`、`tagGlossCache`、`API`）与函数用 `declare const` / `declare function`；对应文件迁成 `.ts` 时同步删掉 ambient 声明，避免重复声明。

### 3.5 Phase 1 编码规则（迁移 `core.js`）

1. 只改 `src/editor/core.ts`；`editor/core.js` 由 `npm run build` 生成。在 `core.ts` 顶部保留说明注释（TS 7 会先注入 `"use strict";`，产物里它就是第 1 行，来源注释紧随其后；提醒不要手改 `editor/core.js`）。
2. 不放任何 `import`/`export`（包括 `import type`/`export type`）；不用 `enum`、`namespace`、`const enum`、类包装、IIFE；跨文件函数保持顶层 `function` 声明，常量保持顶层 `const` 原名。不新增 tsc helper / 全局临时变量。
3. 保留原有分节注释与文档注释（`removeComments` 关闭）；但注释里不要写 `?w=数字` 或 `.innerHTML = 标识符`。
4. 按第 2.2 节的强制改动清单做**纯类型层**修正；`||`/`??`/`== null`、跨 realm 鸭子类型、严格布尔比较、数组不可变性、中文文案与返回形状全部原样保留。`noUncheckedIndexedAccess` 用局部 `!`/断言解决已由逻辑证明的越界，不加额外 fallback 改变行为。
5. 常量数组用 `as const`（运行期擦除，值/名字不变）；归一函数入参保持 `unknown`，返回值收窄为联合类型。
6. 首次提交的 `editor/core.js` 会出现一次性重排 diff：把 `src/editor/core.ts` 当评审对象，产物由 `tests/test_editor_ts.py` 锁死。
7. 不改 `editor/index.html`、`tests/script_order.js`、`tests/check_globals.js`、`tests/test_editor_frontend.js`、任何 `app-*.js`、任何 Python；不改 `routes.py`。

### 3.6 编译与测试流程

- `npm run build`：生成 `editor/core.js`；`noEmitOnError: true` 保证类型错误时不会覆盖已有产物。
- `npm run typecheck`：`tsc -p tsconfig.json --noEmit`，只检查 TS 源（当前只 `core.ts` + `types.d.ts`）。
- 新增 `tests/test_editor_ts.py`（自动被 [tests/run_all.py](../tests/run_all.py) 的 `test_*.py` 发现，**不用改 `run_all.py`**）：
  1. 用 `PKG/node_modules/typescript/bin/tsc`（通过 `node` 启动，跨平台）找本地编译器；**本地没装时直接失败**并提示“未安装本地 typescript，请在包根执行 `npm ci`”（输出 `失败`、退出 1），不静默跳过——否则唯一的类型/新鲜度门禁会变成假绿，也违反 `.claude/rules/testing.md` 只有 `--fast` 缺 torch 才允许跳过的约定。运行时/终端用户仍不需要 npm，只有开发测试套件要求先 `npm ci`。
  2. 所有 tsc 子进程显式 `cwd=PKG`（或传绝对路径 `-p PKG/tsconfig.json`），临时 `outDir` 用绝对路径；这是因为 `run_all.py` 用 `cwd=COMFY_ROOT` 启动所有测试，而包根的 `tsconfig.json` 不在该 cwd 下。比对一律锚定 `PKG/editor/`。
  3. 先跑 `tsc -p tsconfig.json --noEmit`；再 `tsc -p tsconfig.json --outDir <系统临时目录>`（`tempfile.TemporaryDirectory(prefix="cd_ts_")`，结束清理），把临时输出逐个文件与 `editor/` 下对应产物做字节比较；缺产物/不一致/零输出都算失败，输出 `失败 N 项` 并退出 1，成功输出 `全部通过`。
  4. **反向新鲜度检查**：测试里维护生成产物清单（Phase 1 为 `['core.js']`，每次迁移新文件时同步增加）；清单里的每个名字都必须有对应的 `src/editor/<name>.ts`（或已登记的源），否则视为删源后遗留的过期产物并失败。这样以后删除 TS 源文件（还有其他文件在 emit）不会留下仍被 `script_order` 加载的旧 JS。
  5. **导出面基线断言**：在 `vm` 里加载编译后的 `editor/core.js`，核对顶层函数名集合等于 Phase 1 记录的 42 个名字、8 个顶层 `const` 仍可解析（尤其跨文件使用的 `BAIDU_MIN_LEN`、`SIMILARITY_PRESETS`），且没有新增 tsc helper/额外全局——防止“361 总数不变但 core 内部删/改名/混入 helper”漏检。
  6. 对产物逐个 `node --check`（根 `package.json` 的 `commonjs` 上下文能抓出误加的 `export`），确认没有 `import `/`export `/`Object.defineProperty(exports` 之类模块痕迹；同时 `node --check js/caption_editor_hotkey.js`（验证 `js/package.json` 的 `type: module` 生效）。
  7. 每次检查约 1.6 秒（Node 启动多几次略增）；失败文案提示运行 `npm run build` 更新产物。
- 现有门禁保持不变：`node tests/check_globals.js`（检查 13 个文件、361 个全局函数、重复声明、HTML 顺序、加载即报错）、`node tests/test_editor_frontend.js`、`tests/test_invariants.py`（扫描生成后的 `editor/core.js`）、`tests/run_all.py`。首次迁移验收时 `check_globals.js` 的全局函数数应仍是 **361**，并与测试 5 的 42 函数/8 常量基线互相印证。
- 文档需写明：改 `src/editor/*.ts` 后先 `npm ci`（首次）/保留 `node_modules`，再 `npm run build`，然后跑全套；`test_editor_ts.py` 通过即代表 tsc 实际运行过（不存在跳过分支）。

### 3.7 Phase 1 文件改动清单

| 文件 | 动作 | 说明 |
|---|---|---|
| `package.json`、`package-lock.json` | 新增 | 精确 `typescript@7.1.2` devDependency；`private`、`type: commonjs`、脚本 |
| `js/package.json` | 新增 | `{"private": true, "type": "module"}`；抵消根 `type: commonjs` 对整个目录树的影响，保持 `js/caption_editor_hotkey.js` 的 ESM 归类与 `node --check` 通过 |
| `tsconfig.json` | 新增 | 见 §3.2 |
| `src/editor/types.d.ts` | 新增 | 见 §3.4 |
| `src/editor/core.ts` | 新增 | `editor/core.js` 的 TS 迁移，行为等价 |
| `editor/core.js` | 重新生成并提交 | 由 `npm run build` 覆盖；不手改 |
| `tests/test_editor_ts.py` | 新增 | typecheck + 双向产物新鲜度 + core 导出面基线 + 模块痕迹/`node --check` 校验；缺本地 tsc 时失败并提示 `npm ci` |
| `.gitignore` | 修改 | 加 `node_modules/`、`*.tsbuildinfo` |
| `jsconfig.json` | 删除 | TS 7 下已失效且误导；VS Code 用 `tsconfig.json` |
| 文档与规则 | 修改 | `.claude/rules/frontend-editor.md` 与 `.claude/rules/testing.md` 的 `paths:` frontmatter 加 `src/editor/**`（并按需加 `package.json`、`tsconfig.json`）、“适用”行同步；`AGENTS.md` §1 目录清单、§2 先读路由、§5 测试命令（`npm ci` / `npm run build` / `npm run typecheck`）、§8 文档索引加 `docs/TS-MIGRATION.md`；`docs/ARCHITECTURE.md §3`、`docs/TESTING-RELEASE.md`、`README.md` 目录树/测试说明同步 TS 源、产物与命令 |

**明确不改**：所有 Python 模块（`routes.py`、`captionstore.py`、`*`）、`editor/index.html`、`editor/manage.html`/`editor/manage.js`、其余 `editor/*.js`、`js/caption_editor_hotkey.js`、`tests/script_order.js`、`tests/check_globals.js`、`tests/test_editor_frontend.js`、`tests/test_invariants.py`（新增 `js/package.json` 只是模块归类元数据，不改扩展代码）。

### 3.8 Phase 1 验收标准

1. 在包根 `npm ci` 后，`npm run build`、`npm run typecheck` 均退出 0（未完成类型标注前 `build` 报 97 个诊断且不产出是预期中间态）；重跑 `npm run build` 后 `git diff --exit-code editor/` 为空（产物可复现）。
2. `node --check` 逐个通过全部 `editor/*.js` 与 `js/caption_editor_hotkey.js`；生成的 `editor/core.js` 在 `"use strict";` 后有来源注释、无 `import`/`export`/CommonJS 包装/额外全局 helper；`test_editor_ts.py` 的导出面基线断言确认 42 个顶层函数名、8 个顶层 `const` 与原 `core.js` 一致。
3. `node tests/check_globals.js` 通过且仍是“检查了 13 个文件，发现 361 个全局函数”；`node tests/test_editor_frontend.js` 输出 `全部通过`。
4. 完整测试（ComfyUI `.venv` Python，从 ComfyUI 根执行以覆盖 `run_all.py` 的真实 cwd）`tests/run_all.py` 全绿；其中 `test_editor_ts.py` 实际调用了本地 tsc（没有跳过分支，缺 `node_modules` 会失败并提示 `npm ci`）、`test_invariants.py` 通过、`test_routes.py` 无需改动。
5. 真机浏览器（`ego-browser`）打开 `/caption-editor` 并硬刷新（静态 JS 无 `Cache-Control`）：编辑器正常加载，执行几个覆盖 `core.js` 的只读/交互冒烟（切换文件、Tag 模式、查找替换、翻译引擎徽标/设置关窗提示、相似度面板）。Python 未改，无需因本项重启 ComfyUI；若重启过则更稳妥。`GET /caption-editor/web/core.js` 返回 200 且内容与磁盘一致。
6. 未提交 `runtime/`、`node_modules/`、凭据、临时文件；`git status` 除预期改动外干净。

## 4. Phase 2 路线（Phase 1 验证收益后再启动）

1. **Phase 2a：`app-editor.js`**（1442 行 / 46 函数）。`app-core.js` 不在 TS 工程里，只加 JSDoc `@type` 帮不到 `app-editor.ts`；**必须**在 `src/editor/types.d.ts` 增加 `EditorState`/`EditorConfig`/`UndoEntry`/`PendingReplace`/`WordPick`/`FindState` 等类型，以及只针对未迁移 JS 的 ambient 声明（`declare const state`、`declare let selectionBar/pendingReplace/...`、`declare function api/markDirty/pushHistory/...`），让 `app-editor.ts` 能类型化读取 `state` 与调用 `app-core` 的函数；JSDoc 仅作为 JS 文件 IntelliSense 的额外补充。迁完仍落 `editor/app-editor.js`，跑同一套门禁，并在同一次提交里删除已被 `.ts` 取代的 ambient 声明。
2. **可选热身**：`app-env.js`（无 state，197 行）、`drag-reorder.js`、`splitter.js`（需保持 `const PANE_FIXED_WIDTH = <数字>;` 的 emit 形状，否则同步改 `test_invariants.py` 的正则或其读取对象）。`app-similarity.js`、`app-history.js`、`app-fav.js` 也可在此阶段并行推进，但它们依赖 `app-editor` 的共享 lexicals。
3. **Phase 2b：`app-core.js`**（2648 行 / 83 函数）最后迁：它持有 `state`、`API`、`api`、`selectFile`、所有启动/事件绑定，是测试 `get('state')`、`selectFile =`、`api =` 打桩的锚点。需要为大量 `getElementById()` 结果补 `HTMLElement | null` / 输入元素类型（或增加小的 `byId<T>` 辅助并保持运行时行为）、为 `bootstrap` 补 ambient 声明、核对 `window.browseParent` 等动态属性；这些函数必须保持顶层 `function` 声明（可写全局）。
4. **之后**：`app-images.js`、`app-tag.js`、`app-convert.js`、`app-local-edit.js`。`manage.js` 单独建 `src/manage/manage.ts` + `tsconfig.manage.json`（`rootDir: "src/manage"`、`outDir: "editor"`）与独立 build 脚本，主 `tsconfig.json` 的 `include` 不含该目录——它和 `app-core.js` 有 9 个同名顶层声明，不能进同一个全局脚本程序。`js/caption_editor_hotkey.js` 不进本次迁移（ES module 画布扩展），但 `js/package.json` 的 module 归类要保留。
5. Phase 2 前必须检查的通用风险：
   - **forced `"use strict"`**：每个文件迁移前用 strict 模式（可在临时副本里加 `"use strict";` 或先用 TS 编译）跑一遍 `check_globals.js` + `test_editor_frontend.js`；审计时 `this`/`arguments` 均为 0 命中，但仍需查未声明赋值、重复参数名、块级函数声明等 sloppy 语义。
   - **跨文件全局词法**：`selectionBar`、`pendingReplace`、`replaceToken`、`tagGlossCache`、`pendingAddTag`、`addTagTimer`、`washState`、`browseTarget` 等必须保持原顶层 `const`/`let` 形态（不能包进 IIFE/模块）；TS 全局脚本程序跨 `.ts` 文件可见，未迁移的 JS 消费方通过 ambient 声明衔接。
   - **测试直接改全局**：`findState`、`wordPick`、`washState`、`batchDeletePlan`、`localEdit*`、`selectFile`、`api`、`searchTags`、`openLocalEditModal` 的可变性/可写性不能丢。
   - **DOM/Bootstrap 类型量**：`app-core.js` 129 个 DOM id、`document.*` 257 处；建议先引入小的 `byId`/`inputEl` 类型辅助（只在 TS 侧，编译成普通调用，不改行为），避免把迁移变成几千行类型断言。
   - 不把 `manage.js` 与编辑器脚本放进同一 TS 程序（9 个同名声明，含 `bindEvents`）。

## 5. 风险与待拍板项

| 风险 | 缓解 |
|---|---|
| 生成产物与 TS 源漂移 / 有人误改 `editor/core.js` | `"use strict";` 之后的顶部来源注释 + `tests/test_editor_ts.py` 字节级新鲜度校验 + 文档写明只改 `src/editor/*.ts` |
| 删掉/改名 TS 源后遗留过期 `editor/*.js` | `tests/test_editor_ts.py` 维护生成产物清单（Phase 1 为 `core.js`），清单项无对应源即失败（反向新鲜度检查） |
| 根 `"type": "commonjs"` 把 `js/caption_editor_hotkey.js` 判成 CJS，破坏 `node --check` | 新增 `js/package.json`（`private` + `type: module`）；验收里跑 `node --check js/caption_editor_hotkey.js` |
| 误加 `import`/`export` 使文件变模块 | TS 配置 `moduleDetection: legacy`；`"type": "commonjs"` + `node --check`；`check_globals.js` 的 vm 加载报 SyntaxError；`tests/test_editor_ts.py` 扫描产物 |
| TS 源码注释触发 `test_invariants.py` 原始文本扫描（`w=` / `innerHTML`） | 规则中写明禁止示例；产物检查由 `test_invariants.py` 兜底 |
| TS 7 强制 `"use strict"` 影响 Phase 2 旧代码 | `core.js` 已实测无影响；Phase 2 每文件 strict 副本回归，不通过就不迁该文件 |
| 误开 `incremental` 或用 `allowJs`+`outDir` 导致不重编译/覆盖 JS | 配置审查：`incremental` 关闭；构建只 include `src/editor/**/*.ts` |
| 离线用户没有 npm / 网络受限 | 产物提交入库，ComfyUI 运行时零 Node 依赖；开发测试套件缺本地 tsc 会失败并提示 `npm ci`（不静默跳过）；lockfile 可在实现时用官方 registry 生成 |
| 首次迁移 diff 巨大难评审 | 评审 `src/editor/core.ts`；把 `editor/core.js` 标注为产物，并用测试保证二者一致 |

需要确认的决策（推荐项已写在正文）：

1. **TypeScript 版本**：精确锁 `7.1.2`（当前 latest、与同机 `rgthree-comfy` 同属 7.x，但强制 `"use strict"` 且无 `module: "none"`）还是退回 5.x（可用 `module: "none"`，但偏离当前生态）。建议 `7.1.2`。
2. **源码/产物布局**：`src/editor/*.ts` → 提交 `editor/*.js`（推荐）；不采用同目录 `.ts` 或 build 子目录。
3. **测试门禁策略**：本地无 `node_modules/typescript` 时 `test_editor_ts.py` **直接失败**并提示在包根 `npm ci`（推荐；`run_all.py` 只把输出里的“全部通过”判 pass，静默跳过会造成假绿，也违反 testing 规则只允许 `--fast` 缺 torch 跳过的约定）。若某环境确实不能装 npm，只能手动单跑 `check_globals.js` / `test_editor_frontend.js`，不把 TS 测试算通过。
4. **删除 `jsconfig.json`**：建议 Phase 1 删除；若希望保留 JS 侧 IntelliSense，日后再建独立 `noEmit` 配置（不能与 emit 配置混用）。
5. **新增 `js/package.json`**：由根 `"type": "commonjs"` 触发，必须随 Phase 1 一起加，否则 `js/` 的 ESM 画布扩展在 Node 侧被误判。浏览器忽略该文件，ComfyUI 只注入 `*.js`。

---

参考证据：`editor/core.js`、`tests/check_globals.js`、`tests/test_editor_frontend.js`、`tests/script_order.js`、`tests/test_invariants.py`、`tests/run_all.py`、`routes.py:547-568`、`editor/index.html:1538-1555`、`docs/ARCHITECTURE.md`、`docs/TESTING-RELEASE.md`、`.claude/rules/frontend-editor.md`、`.claude/rules/testing.md`。

---

## 6. Phase 1 实施记录（2026-12-19）

按 §3.7 清单全部落地，另有三个实现期发现：

1. **Windows Low 完整性标签坑**：某些 Windows 安装的 `custom_nodes` 目录带 `Mandatory Label\Low Mandatory Level`（继承给整棵子树）。从该目录启动的 `tsc.exe` 会被 Windows 降为 Low 进程，读不到同目录 `lib.d.ts`，启动即 panic（`bundled: .../lib/lib.d.ts does not exist`）。解决：把 `node_modules` 装到普通目录，再在项目根用 `mklink /J node_modules <外部目录>` 链回；`node_modules` 本身 gitignore。`tests/test_editor_ts.py` 检测到 `panic: bundled` 时会给出这条提示。
2. **`findMatches` 的 `needle`**：按 §2.2 改为 `const needle = caseSensitive ? query : query.toLowerCase();`；`similarityScoreOf`/`duplicateKeepPlan` 保留 `typeof .get/.has === 'function'` 的跨 realm 判断，只做结构化断言；`hasTranslation` 入参用 `TranslationLike`；归一函数入参 `unknown`、返回 `as const` 联合；`joinSentences`/`moveInArray`/`reorderSentences` 等宽容可空。严格配置（含 `noUncheckedIndexedAccess`）下 `core.ts` 无诊断，产物 836 行，首行 `"use strict";`，`check_globals.js` 仍为 13 文件 / 361 全局函数。
3. `package-lock.json` 用官方 registry 重新生成（无 npmmirror 引用）；`jsconfig.json` 已删除；`.gitignore` 增 `node_modules/` 与 `*.tsbuildinfo`。

## 7. Phase 2a 实施记录（2026-12-19）

`app-editor.js` 已迁到 `src/editor/app-editor.ts`，产物 `editor/app-editor.js` 原位覆盖（46 函数 + 12 个顶层 `const`/`let` 全部保留原名与可写性）。

- `src/editor/types.d.ts` 新增 Phase 2 共享类型：`EditorState`（完整 `state` 形状）、`FindState`、`PendingReplace`、`MagApi`、`DragReorderOptions`、`SearchMeta`、`SearchHits`、`TagItem`、`TagLookupItem`、`FavoriteItem`、`UndoEntry`，以及**只针对尚未迁移 JS 文件**的 ambient 声明（`declare const state`、`tagGlossCache`、`bootstrap`；`api`/`toast`/`markDirty`/`bodyText`/`pushHistory`/`loadList`/`highlightCurrentFile`/`setSaveState`；`isFavorite`/`ensureFavorites`/`fillMissingGlosses`/`toggleFavorite`/`bindFavoriteContextMenu`/`renderFavorites`/`showResultDialog`/`applyEnglishEdit`/`syncFavorite*`；`syncHistoryButton`；`resolveTagGloss`/`renderTagMode`/`syncTagModeButton`/`buildPair`/`updateWordCount`；`enableDragReorder`）。对应 JS 文件迁成 `.ts` 时同步删除这些 ambient。
- 类型层修正（行为不变）：DOM 查询按用途断言为 `HTMLButtonElement`/`HTMLInputElement`/`HTMLTextAreaElement`（`findQueryText`/`findCaseSensitive`/`replaceAllInput`/`replaceInput` 等）；事件回调参数标 `MouseEvent`/`WheelEvent`/`KeyboardEvent` 的按用到的字段标 `MouseEvent`；`e` 统一 `(e as Error).message`；`toggleRawMode` 的 `hasZh` 改为 `'text' in t && t.text`（三态联合收窄）；`renderSuggest` 的 `bindFavoriteContextMenu(b, w, m ? m.zh || '' : '')` 修掉了 `metaItems=null` 时原本会抛 `Cannot read properties of undefined (reading 'zh')` 的路径（`loadFallbackSuggestions` 传 `null` 时本就会走到）；`afterReplace` 的未使用局部 `stale` 删除（原变量从未被读取）。
- `tests/test_editor_ts.py`：`GENERATED` 增 `app-editor.js`；新增 app-editor 导出面基线（46 函数 + 12 个顶层词法绑定可解析）。`check_globals.js` 仍为 13 文件 / 361 全局函数；`test_editor_frontend.js` 全绿。

## 8. Phase 2 热身实施记录（2026-12-24）
### app-env.js → app-env.ts

- 新建 `src/editor/app-env.ts` 为唯一源，`npm run build` 原位生成 `editor/app-env.js`；保留 6 个顶层函数（`renderEnvReport`、`renderEnvItem`、`revealEnvPath`、`renderEnvError`、`refreshEnvCheck`、`wireEnvPanel`）与 3 个顶层词法绑定（`const ENV_STATUS_LABEL`、`const ENV_STATUS_MARK`、`let envChecking`）。
- `src/editor/types.d.ts` 无改动：`types.d.ts` 原本没有属于 `app-env.js` 的 ambient 声明，跨文件用到的 `api` / `toast` 复用已有 `declare function`，无需新增或删除。`EnvReport` / `EnvItem` / `EnvItemRuntime` / `EnvStatusSummary` 作为文件内接口直接定义在 `app-env.ts`（只被本文件签名使用，不进入 JS 产物）。
- 类型层修正（运行时语句不变）：`ENV_STATUS_LABEL`/`ENV_STATUS_MARK` 标 `Record<string, string>`（保持未知 `status` 索引回退 `|| status` / `|| '?'` 的原逻辑），`envChecking` 标 `boolean`，`getElementById('btnEnvRecheck')` 断言为 `HTMLButtonElement | null`，`revealEnvPath` 的 `row` 参数标 `HTMLElement | null` 以对应原代码 `if (row)` 判空，`catch (e)` 用 `(e as Error).message || String(e)` 保留原非 Error 回退逻辑。调用方把 `item.id`（`string | undefined`）传给 `revealEnvPath(itemId, ...)`，参数类型标 `string | null | undefined` 如实反映原 JS 调用。
- strict 检查：原文件顶部补 `'use strict';` 后在 vm 沙箱内执行 `renderEnvReport`（含正常与 `null` 入参）、`renderEnvItem` 路径分支、`renderEnvError`、`refreshEnvCheck`、`wireEnvPanel`，无 `this`/`arguments`/未声明赋值问题。
- `tests/test_editor_ts.py`：`GENERATED` 增 `app-env.js`，新增 `APP_ENV_FUNCTIONS`（6 个）与 `APP_ENV_LEXICALS`（3 个），独立沙箱探针核对函数名集合、无非函数多余全局、3 个词法绑定类型及 `envChecking === false`。
- 验证：`npm run build`、`npm run typecheck`、`check_globals.js`（13 文件 / 361 全局函数）、`test_editor_frontend.js`、`test_editor_ts.py`、`test_invariants.py` 全部通过。


### drag-reorder.js → drag-reorder.ts

`drag-reorder.js` 已迁到 `src/editor/drag-reorder.ts`，产物 `editor/drag-reorder.js` 原位由 `npm run build` 生成（首行 `"use strict";`，第 2 行紧接 `/*` 来源注释块；源文件省略手写 `'use strict';` 由 tsc 注入，无重复）。

- **导出面基线**：1 个顶层函数声明 `enableDragReorder` + 3 个顶层 `const`（`DRAG_THRESHOLD = 5`、`DRAG_EDGE = 28`、`DRAG_SCROLL_STEP = 14`），无 tsc helper 或额外全局；内部闭包类型 `DragReorderContext` 编译后完全擦除。
- **ambient 清理**：删掉 `src/editor/types.d.ts` 末尾的 `declare function enableDragReorder(opts: DragReorderOptions): { destroy(): void } | null;`（改由 `drag-reorder.ts` 自身声明），保留并复用 `types.d.ts` 里已有的 `interface DragReorderOptions`（`container: HTMLElement`、`itemSelector: string`、`orientation?: 'vertical' | 'flow' | (() => 'vertical' | 'flow')`、`onCommit: (move: { from: number; to: number }) => void` 等字段未改）。
- **类型修正点（行为不变）**：
  - 函数签名标为 `opts: Partial<DragReorderOptions> | null | undefined`（宽容接受脏入参，兼容 `opts || {}` 解构），返回 `{ destroy(): void } | null`；实现里 `if (!container || !itemSelector || typeof onCommit !== 'function') return null` 与解构默认值（`handleSelector = null`、`orientation = 'vertical'`、`lineClass = 'list-line'` 等）原样保留。
  - 原实现未使用的解构变量 `lineClass` 在 `noUnusedLocals` 下用 `void lineClass;`（纯表达式语句，运行时不产生可观察副作用）避免 TS6133，未改解构本身。
  - 守卫之后的闭包内 `container` / `itemSelector` / `onCommit` 用局部 `!` 非空断言过 TS 窄化（TS 不对跨函数闭包保留属性窄化）；`list[i]!` 对应 `noUncheckedIndexedAccess`；原代码两处未读的 `let insertAt` 改为 `const insertAt`（仅声明修饰差异，无行为差异）。
  - 事件参数标 `PointerEvent`（`onPointerDown`/`onPointerMove`/`lineTarget`/`autoScroll`）与 `MouseEvent`（吞 click 的 `swallow`），`onPointerUp()` 保持无参签名以兼容 `pointercancel`/`pointerup` 监听；`ev.target.closest` 按原代码鸭子类型写法标 `{ closest?: (selector: string) => Element | null }`（不强加 `Element` 转换，保留 `ev.target.closest && ...` 判断顺序）；`autoScroll` 的 `box` 标 `Element | null`（使用 `scrollHeight`/`clientHeight`/`scrollTop`/`parentElement`）；内部 `ctx.drop` 的 `target` 字段保留写入但 `onPointerUp` 只读 `from`/`to`，与原逻辑一致。
  - sloppy-mode 检查：原文件已带 `'use strict'`，全文无 `this`/`arguments`、无未声明赋值、无重复参数名；额外用旧 `HEAD:editor/drag-reorder.js` 与编译产物在模拟 pointer 事件序列下对比 DOM class、监听器、定时器与 `onCommit` 调用日志，结果完全一致。
- **验证结果**：`npm run build`、`npm run typecheck` 通过；`node tests/check_globals.js` 仍为 13 文件 / 361 全局函数；`node tests/test_editor_frontend.js` 全绿；`test_editor_ts.py`（`GENERATED` 增 `drag-reorder.js`，新增 `DRAG_REORDER_FUNCTIONS`/`DRAG_REORDER_CONSTS` 与 vm 导出面探针）与 `test_invariants.py` 通过；ComfyUI `.venv` Python 跑 `tests/run_all.py` 共 22 套全部通过（0 失败 0 跳过）。


### splitter.js → splitter.ts

`editor/splitter.js`（266 行）已迁到 `src/editor/splitter.ts`，产物 `editor/splitter.js` 由 `npm run build` 原位生成（首行 `"use strict";`、第 2 行紧跟 `/*` 来源块注释，无 import/export、无 tsc helper）。

- **导出面基线**（`tests/test_editor_ts.py` 的 `SPLITTER_FUNCTIONS` / `SPLITTER_CONSTS` + 带 `window`/`document`/`localStorage` 桩的独立 vm 沙箱探针守）：
  - 13 个顶层 `function` 原名且可写：`paneLayoutWide`、`clampPaneWidth`、`loadPaneWidths`、`savePaneWidths`、`paneColumnWidths`、`setPaneAria`、`applyPaneWidths`、`setPanePx`、`resetPaneWidths`、`intendedPaneWidths`、`startPaneDrag`、`nudgePane`、`initPaneSplitters`；vm 断言顶层新增函数集合精确等于这 13 个，非函数全局（`extras`）为空。
  - 3 个顶层 `const` 保持词法绑定（不在 `Object.keys(sb)` 上，探针用 `vm.runInContext` 取值核对）：`PANE_WIDTHS_KEY = 'captionEditor.paneWidths'`、`PANE_MIN_WIDTH = { left: 150, image: 220, editor: 340 }`（核对 `left`/`image`/`editor` 三个数值）、`PANE_FIXED_WIDTH = 40`。
- **类型修正点（全部为编译期类型标注，擦除后无运行时差异）**：
  - 文件内定义局部接口 `PaneMinWidths { left: number; image: number; editor: number }` 与 `PaneWidthRatio { left: number; image: number }`；`PANE_MIN_WIDTH: PaneMinWidths`，比例宽度入参/返回值统一标 `PaneWidthRatio`（可空返回 `PaneWidthRatio | null`）。
  - `row` 参数标 `HTMLElement`（用到 `row.style.setProperty/removeProperty`）；`startPaneDrag` 标 `(ev: PointerEvent, row: HTMLElement, splitter: HTMLElement, which: string)`；`clampPaneWidth` / `setPanePx` / `nudgePane` 的数值参数与返回值标 `number`。
  - `initPaneSplitters` 写为 `row.querySelectorAll<HTMLElement>('.pane-splitter')`：泛型参数编译时完全擦除（产物仍是 `row.querySelectorAll('.pane-splitter')`），同时让 `Element` 默认推导为 `Event` 的 `addEventListener` 回调拿到 `PointerEvent`/`KeyboardEvent`（`ev.key`、`ev.shiftKey`、`ev.clientX` 均通过 strict 检查）。
  - `PANE_FIXED_WIDTH` 不加类型注解，源码直写 `const PANE_FIXED_WIDTH = 40;`；源码省略原 `'use strict';`（由 tsc 注入产物首行），顶部 `/* ... */` 块注释紧跟其后。
  - `src/editor/types.d.ts` **未改动**：splitter 只碰 DOM/`localStorage`/`window`，不依赖其他 JS 全局；`initPaneSplitters` 仅被未迁移的 `app-core.js`（非 TS）调用，本文件内跨函数调用自解析。若在 `types.d.ts` 再加同名 `declare function` 反而会触发 `TS2451` 重复声明。
- **`PANE_FIXED_WIDTH` 正则验证结果**：`tests/test_invariants.py` 用 `r"const\s+PANE_FIXED_WIDTH\s*=\s*(\d+)\s*;"` 在生成的 `editor/splitter.js` 原文中只匹配到一处 `const PANE_FIXED_WIDTH = 40;`，捕获值为 `40`，与 `style.css` 计算值一致；注释中未出现任何干扰匹配的字样，`test_invariants.py` 通过。
- **测试结果（worktree `D:\cdts-work\kimi-splitter`，ComfyUI `.venv` Python）**：
  - `npm run build`、`npm run typecheck`：退出 0。
  - `node tests/check_globals.js`：通过，仍为 13 文件 / 361 个全局函数。
  - `node tests/test_editor_frontend.js`：全部通过（含 16c 三栏分隔条夹紧与持久化用例）。
  - `python -I tests/test_editor_ts.py`：全部通过（typecheck、字节级新鲜度、反向清单、core/app-editor/splitter 导出面基线、`node --check` 与来源注释检查）。
  - `python -I tests/test_invariants.py`：全部通过。
  - `python -I tests/run_all.py`：22 套全部通过（通过 22 / 失败 0 / 跳过 0；worktree 不在 ComfyUI 目录树下，回退使用启动它的 `.venv` `sys.executable`，无目录层级失败）。
  - 额外做了新旧 `splitter.js` 差分验证：在带 DOM 桩的 vm 沙箱里对比 `HEAD` 原 JS 与 tsc 产物，在 8 组场景（宽/窄屏、已存比例/空存储/坏 JSON、隐私模式抛错、pointer capture 抛错、右键忽略、无 `matchMedia` 回退、分隔条数量异常，覆盖拖拽 move/up、键盘 Enter/方向键/Shift、双击、window resize）下事件日志、localStorage 内容与返回值逐字节一致。
  - 未重启 ComfyUI、未做真实浏览器人工验收（纯 0 行为差异迁移，Python/路由/HTML/加载顺序均未改；浏览器侧行为由上述差分与全套 vm 测试背书）。
