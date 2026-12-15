# Proposal

## Why

编辑器三栏宽度写死在 Bootstrap 栅格里：文件列表固定约 1/6，图片栏在宽屏固定 1/3。实际使用时，长文件名的文件列表经常不够宽，而竖图又经常被图片栏的宽度限制；用户只能缩放整个浏览器窗口来腾地方。两条栏边界（文件/图片、图片/文本）目前只是空隙，没有任何可操作入口。

## What Changes

- 在文件列表与图片栏之间、图片栏与编辑栏之间各加一条可拖拽分隔条（splitter / sash）。
- 拖动左分隔条调整文件列表宽度，拖动右分隔条调整图片栏宽度；编辑栏吃掉剩余空间。
- 双击分隔条或聚焦后按 `Enter` 恢复默认比例；聚焦后按方向键可微调。
- 宽度以比例存进 `localStorage`，刷新与下次打开保持；窗口缩放时按比例夹紧，窄屏（<992px）仍回到原来的堆叠布局。
- 只改前端布局与样式，不改后端、接口或数据格式。

## Capabilities

### New Capabilities

- `editor-layout`: 编辑器三栏的可调宽度、分隔条交互与布局记忆。

### Modified Capabilities

（无）

## Impact

- 前端：`editor/index.html`（给三栏加类名、插入两条分隔条）、`editor/style.css`（宽屏 CSS Grid 与分隔条样式）、新增 `editor/splitter.js`、`editor/app-core.js`（启动时初始化）。
- 测试：`tests/script_order.js` 增加加载顺序；`tests/test_editor_frontend.js` 增加宽度夹紧与持久化断言；`tests/check_globals.js` 自动核对脚本顺序。
- 文档：`AGENTS.md` 文件地图与 §5.29。

## 范围外

- 上下分栏、拖拽交换栏位顺序、整页布局预设。
- 把宽度同步到服务端（只记在本机浏览器）。
- 小屏（<992px）也强行并排三栏。
