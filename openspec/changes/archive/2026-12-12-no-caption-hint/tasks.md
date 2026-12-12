# Tasks

## 1. 无字幕徽标（dataset-browsing）

- [x] 1.1 `core.js` 增加纯函数 `captionBadge(item)`：无字幕返回文案，有字幕返回 `null`
- [x] 1.2 `app-core.js` 列表视图在文件名后、审阅标记前渲染 `.caption-tag`
- [x] 1.3 缩略图视图在 `.thumb-wrap` 右上角渲染 `.caption-tag.thumb`
- [x] 1.4 `style.css` 增加中性灰描边与右上角深色角标样式
- [x] 1.5 `tests/test_editor_frontend.js` 覆盖纯函数、列表顺序、缩略图角标、有字幕不显示

## 2. 空状态与整段编辑（caption-editing）

- [x] 2.1 `app-editor.js` 把空状态改成两行可操作指引（DOM 文本节点）
- [x] 2.2 `toggleRawMode` 守卫改为 `state.currentStem`
- [x] 2.3 `renderEditor` 先判断整段模式，再判断空句子
- [x] 2.4 测试覆盖空状态文案、空字幕进入整段模式、无选中文件被拒绝、应用后切句并退出

## 3. 验证

- [x] 3.1 `node --check` 改动的 JS 文件
- [x] 3.2 `node tests/check_globals.js`（267 个全局函数通过）
- [x] 3.3 `tests/run_all.py` 16 套全绿；前端 506 条断言通过
- [x] 3.4 只读预览页验证 0006 缩略图右上角出现「无字幕」（独立代理，验完已关）
- [x] 3.5 合并到 dev：`35baee8`（fast-forward）
