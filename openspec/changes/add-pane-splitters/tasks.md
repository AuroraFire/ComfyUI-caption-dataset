# Tasks

## 1. 结构

- [x] 1.1 `editor/index.html`：`#mainRow` 加 id，三栏加 `pane-col-*` 类，插入两条 `role="separator"` 分隔条
- [x] 1.2 `editor/style.css`：`≥992px` 五列 Grid、`<992px` 隐藏分隔条、抓握线与拖动光标
- [x] 1.3 `editor/splitter.js`：pointer 拖拽、最小宽度夹紧、比例持久化、双击/`Enter` 复位、方向键微调
- [x] 1.4 `editor/app-core.js`：`DOMContentLoaded` 启动时调用 `initPaneSplitters()`

## 2. 测试

- [x] 2.1 `tests/script_order.js`：把 `splitter.js` 排在 `core.js` / `drag-reorder.js` 之后
- [x] 2.2 `tests/test_editor_frontend.js`：覆盖宽度夹紧、比例保存/读取、坏 JSON 与越界值
- [x] 2.3 `node tests/check_globals.js` 通过（11 个文件，脚本顺序与 `index.html` 一致）
- [x] 2.4 `node tests/test_editor_frontend.js` 全部通过

## 3. 真机验证

- [x] 3.1 1600px 宽度：左分隔条向右拖 90px，文件列表 260→350，编辑栏 740→650
- [x] 3.2 1600px 宽度：右分隔条向左拖 70px，图片栏 520→450，编辑栏 650→720
- [x] 3.3 刷新后宽度保持；双击后回到 2/4/6 默认比例
- [x] 3.4 854px 宽度：分隔条隐藏、三栏堆叠；回到 1600px 后恢复保存的比例
- [x] 3.5 `node --check` 检查 `splitter.js` 与 `app-core.js`

## 4. 文档

- [x] 4.1 `AGENTS.md` 文件地图加入 `editor/splitter.js`，脚本数量改为 11
- [x] 4.2 `AGENTS.md` 增加 §5.29：Grid 接管范围、比例存储、40px 常量同步、复位规则
