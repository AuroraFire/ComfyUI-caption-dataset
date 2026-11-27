# Tasks

## 1. HTML：图片卡片底部操作区

- [x] 1.1 `editor/index.html` 的图片卡片：`.card` 加 `d-flex flex-column`，`#imagePane` 加 `flex:1`（让下方空白归 pane，footer 贴底）
- [x] 1.2 在 `.card-body#imagePane` 之后新增 `<div class="image-actions" id="imageActions">`，内含按钮 `#btnLocateCurrent`（文字「定位到列表」，`disabled` 初始态）
- [x] 1.3 按钮 `title` 写明快捷键：`定位到列表中的当前位置（Ctrl+L）`

## 2. CSS：操作区与布局

- [x] 2.1 `.image-actions`：`flex: 0 0 auto`、居中、上边距、细上边框，颜色走主题变量（`--ce-border` / `--ce-muted`）
- [x] 2.2 `#imagePane` 加 `flex: 1 1 auto`（在 card 变成 column flex 后吃掉剩余高度）
- [x] 2.3 确认窄屏（堆叠）下 `.image-actions` 不产生多余空白：卡片高度非定高时 `flex:1` 退化为 `auto`

## 3. JS：定位动作

- [x] 3.1 新增 `locateCurrentInList()`：
      - 无 `state.currentStem` → 返回
      - `state.fileQuery` 非空 → 清搜索（`fileQuery=''`、`searchHits=null`、`searchByStem=null`、`searchMeta=null`、`searchSeq+=1`、`#fileSearch.value=''`）→ `renderFileList()`
      - 遍历 `#fileList .list-group-item` 比对 `dataset.stem`，命中则 `scrollIntoView({block:'center', behavior:'smooth'})`
      - 找不到时 toast 提示（理论不可达，防御性）
- [x] 3.2 `syncImageActionButtons()` 加新按钮的置灰判据（复用 `currentImageItem()`）
- [x] 3.3 在 `bindEvents()` 里接 `#btnLocateCurrent.onclick = locateCurrentInList`
- [x] 3.4 全局 keydown 加 `Ctrl+L` 分支（放在 `if (!mod) return` 之后、与现有分支同级），`preventDefault()` + 调同一函数
- [x] 3.5 清搜索时同步刷新过滤提示（`#fileFilterHint` 置空、去 `active` 类）——`renderFileList()` 已按 `state.fileQuery` 处理，验证一遍

## 4. 测试

- [x] 4.1 `tests/test_editor_frontend.js` 加断言：`locateCurrentInList` 存在且为函数；清过滤后四个 search 字段为空
- [x] 4.2 断言 `syncImageActionButtons` 在没有 `currentStem` 时把 `#btnLocateCurrent` 设为 disabled
- [x] 4.3 `node --check editor/app.js` / `editor/core.js`
- [x] 4.4 新增函数与 `core.js` 无同名（`comm -12` 为空）

## 5. 真机与文档

- [x] 5.1 重启不需要（纯前端），刷新页面即可；IAB 验证：小图时按钮在下方空白可见、点击后列表居中滚到当前行
- [x] 5.2 IAB 验证：搜索过滤后当前图不在结果里 → 点定位 → 过滤被清空、滚到当前图、编辑区内容未变
- [x] 5.3 IAB 验证：Ctrl+L 与点按钮效果一致；大图时按钮不遮挡图片
- [x] 5.4 窄视口（992px 以下堆叠）确认布局不破
- [x] 5.5 AGENTS.md §5 视情况补一条（若发现新的踩坑点）
- [x] 5.6 中文 commit
