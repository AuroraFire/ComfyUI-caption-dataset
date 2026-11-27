# Design

## Context

`editor/app.js` 现状：

- 列表渲染 `renderFileList()` → `buildFileRow()`，每行 `data-stem` 存条目身份
- `highlightCurrentFile()` 切图时给 `.active` 并 `scrollIntoView({block:'nearest'})`
  —— **被动**，只在 `selectFile()` 里触发
- 搜索状态在 `state.fileQuery` + `state.searchHits` + `state.searchByStem`
  + `state.searchMeta` 四处，`searchSeq` 递增作废在途请求；清空路径已有
  （`scheduleSearch()` 里 `if (!q)` 分支：置 null 并 `state.searchSeq += 1`）
- 全局快捷键在 `document.addEventListener('keydown')`，已占用
  Ctrl+S / Ctrl+Z / Ctrl+Shift+Z / Ctrl+Y / Ctrl+H / Ctrl+Alt+D
- 图片卡片：`.card-header`（标题 + 6 个按钮）+ `.card-body#imagePane`
- `.image-pane { overflow:auto; display:flex; align-items:flex-start; justify-content:center }`
  → 图片竖向靠上，大图可滚，内容不足时下方是空白

见 proposal.md 的动机与 specs/dataset-browsing/spec.md 的行为契约。

## Goals / Non-Goals

**Goals:**

- 一个明确的回程动作：从图片回到它在几百条列表里的位置
- 复用现有 `.active` 与渲染路径，不引入第二套"当前项"真相
- 下方空白真正被用起来，且大图时不影响看图

**Non-Goals:**

- 不做列表虚拟化（几百条 DOM 现在没有性能问题，实测 355 条流畅）
- 不改 `highlightCurrentFile()` 的被动滚动（切图时仍自动滚，这是有用的）
- 不加"上一处/下一处标记"之类的浏览历史

## Decisions

### D1: 按钮放在 `#imagePane` 之外，作为 card 的独立 footer 行

**不放进 `.image-pane` 内部**：那个容器 `overflow:auto`，放进去的按钮会随图片
一起滚走（大图时用户根本看不到）。改成在 `.card-body` 之后加一个
`.image-actions` 的固定 footer，`flex: 0 0 auto`，图片滚动它不动。

**卡片本身是 `h-100` + `d-flex` 吗**：现在 `.card.h-100` 只有 header + body，
body 里 `align-items:flex-start` 让内容靠上。加 footer 后把 card 变
`d-flex flex-column`，`#imagePane` 加 `flex: 1 1 auto` 吃掉剩余高度——
这样下方空白自然归 `imagePane`，footer 贴底。

被否决：把按钮绝对定位在 pane 底部。`position:absolute` 会覆盖在图片上，
违背「大图时不被遮挡」这条场景。

### D2: 定位动作 = 清过滤 → 重渲染 → 居中滚动

复用一个新函数 `locateCurrentInList()`：

1. 无 `state.currentStem` → 直接返回（按钮本就置灰，这是第二道保险）
2. `state.fileQuery` 非空 → 走现有清空路径（四个 search 字段置空 + `searchSeq += 1`
   + 清空 `#fileSearch` 的 value），然后 `renderFileList()`
3. 找 `#fileList .list-group-item[data-stem=...]`，`scrollIntoView({block:'center'})`

**为什么必须清过滤**（用户已确认此方案）：`visibleItems()` 在过滤态只返回命中的
条目，当前图若不含搜索词，DOM 里根本没有那一行。写"滚不到的提示"是个死路——
用户点定位就是想看到它周围还有谁，弹出"被过滤了"再让他自己去清，多一步且反直觉。

**为什么用 `block:'center'` 而不是 `nearest'`**：`nearest` 是"露出即可"，
在列表贴近边缘时只露一条缝，看不出上下文。定位动作的语义是"我要看它和邻居"，
居中才符合。

**用 `data-stem` 属性选择器还是遍历**：`buildFileRow()` 已写 `el.dataset.stem`，
属性选择器要求转义特殊字符（stem 可能含 `"` 之外任意合法文件名字符）。
更稳的是遍历 `.list-group-item` 比较 `dataset.stem` —— 与 `highlightCurrentFile()`
同一写法，不引入 CSS 转义问题。

### D3: 快捷键选 Ctrl+L

已占用 S/Z/Y/H 与 Alt+D。`Ctrl+L` 在浏览器是"聚焦地址栏"，但在 Electron 浮层里
没有地址栏；编辑器内也没有输入框会吃掉它（全局 handler 在 `document` 上，
且 `ev.preventDefault()` 会拦下默认行为）。语义上 L = Locate，好记。

被否决：`Ctrl+G`（在很多工具里是"下一个匹配"，与定位语义混淆）；
`Ctrl+Home`（跳到列表顶部，不等于定位到当前）。

**必须在 `if (!mod) return` 之后加分支**，与现有快捷键同一位置，保持单一入口。

### D4: 按钮置灰判据复用 `syncImageActionButtons()`

`📂`/`✏️`/`🗑` 已经有一套「当前有没有选中条目」的判据
（`currentImageItem()` 非空）。新按钮加进同一个函数即可，不新增判据来源——
否则会出现三个按钮亮着、一个灰着的不一致状态。

## Risks / Trade-offs

- **[清过滤会丢掉用户正在看的搜索结果]** → 可接受且是有意的：用户主动点了
  "定位到列表"，表达的就是"我要看完整列表里的它"。搜索框内容清空后立即可见，
  用户能马上重新输入。
- **[大列表居中滚动可能触发缩略图重新请求]** → 无影响：`img.loading='lazy'`，
  居中后浏览器按需加载该屏缩略图；已有磁盘缓存（`_thumb_key`），不重复编码。
- **[`.card` 布局改动影响其他断点]** → 只在 `#imagePane` 加 `flex:1`，
  窄屏堆叠时卡片高度由内容决定，`flex:1` 在非定高容器里等价于 `auto`，无副作用。
  需在 1280 与窄视口各验一次。

## Migration Plan

纯前端增量，无数据迁移、无接口变更。回滚 = revert 提交。
