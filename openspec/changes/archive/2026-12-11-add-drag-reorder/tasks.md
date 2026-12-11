# Tasks

## 1. 纯逻辑（core.js，可单独断言）

- [x] 1.1 `moveInArray(list, from, to)`：抽出再插入，越界/同位原样返回（`moveTag` 改为委托它）
- [x] 1.2 `reorderSentences(sentences, seps, from, to)`：seps 走位置槽、末位清空、缺失补空格
- [x] 1.3 `stemNumberParts(stem)`：提取 `{prefix, digits, number}`，无数字返回 null
- [x] 1.4 `reorderStemPlan(stems, order)`：新顺序 → 计划（号段沿用既有序号集合）
- [x] 1.5 `tests/test_editor_frontend.js` 第 16b 节补 18 条断言

## 2. 后端

- [x] 2.1 `datasets.stem_number_parts()`：前缀（多数派）、补零宽度（中位）、号码集合（升序）
- [x] 2.2 `datasets.plan_reorder(stems, order)`：`order` 过滤未知项、未提到的排后面、复用 `_plan_conflicts`
- [x] 2.3 `GET /images/rename-plan?rule=reorder&order=...` 接线
- [x] 2.4 `tests/test_datasets.py` 补 9 条计划断言
- [x] 2.5 真实数据集（95 张、缺 0002）验证：0147 拖到最前 → 95 条换号、号段沿用 {1,3,4,…}、无冲突

## 3. 拖拽内核

- [x] 3.1 `editor/drag-reorder.js`：`enableDragReorder({container, itemSelector, handleSelector, ignoreSelector, orientation, canDrag, onCommit})`
- [x] 3.2 5px 阈值、`pointerup` 后吞一次 click（并加 setTimeout 兜底清监听）
- [x] 3.3 插入指示线用 `drag-drop-before/after` 类 + `box-shadow`（不加 border，避免布局抖动）
- [x] 3.4 容器边缘自动滚动；自动找最近可滚动祖先
- [x] 3.5 `orientation` 支持函数（左栏缩略图两列网格 vs 列表一列）
- [x] 3.6 加入 `tests/script_order.js` 与 `index.html`

## 4. tag 模式

- [x] 4.1 `renderTagMode` 后按行挂 chip 拖拽，提交走 `applyTagList`（与 ← → 置顶 同一条路径）
- [x] 4.2 `.tag-chip-del` 列入 `ignoreSelector`，点 × 不触发拖拽
- [x] 4.3 真机验证：`artist_name` 拖到第 3 位 → 整行重拼、撤销标题正确、数据层仍是整行文本

## 5. 散文模式

- [x] 5.1 `buildPair` 加 `⠿` 手柄 + `.has-grip` 两列网格布局
- [x] 5.2 只从手柄发起拖拽（`handleSelector`）
- [x] 5.3 `state.translations` 同步 `moveInArray`（否则中文串句）
- [x] 5.4 真机验证：第 1 句拖到第 3 位、序号重编、灯变未保存、Ctrl+Z 撤销后回到「已加载」

## 6. 左栏列表

- [x] 6.1 `renderFileList` 后挂条目拖拽；重复挂载前先销毁旧内核
- [x] 6.2 搜索/审阅筛选/批量勾选时 `canDrag` 返回 false
- [x] 6.3 落位 → `openReorderPreview()`，隐藏规则行、复用同一个 `#renameModal`
- [x] 6.4 `hidden.bs.modal` 里复位规则行 + `loadList()` 回滚顺序
- [x] 6.5 真机验证：拖 0001→0003 后得交换型计划；取消后顺序回到 0001,0003,0004；磁盘无改动、无 `.renaming-*` 残留

## 7. 验证与文档

- [x] 7.1 `node --check` 全部文件 + `check_globals.js`（265 个全局符号通过）
- [x] 7.2 `tests/run_all.py` 16 套全绿
- [x] 7.3 真机浏览器三处各拖一次（8199 独立实例，验完已关）
- [x] 7.4 AGENTS.md 新增 §5.28、文件地图补 `drag-reorder.js`、§9 划掉「拖拽重排」
- [ ] 7.5 提醒用户重启 ComfyUI（Desktop 托管的 8188 仍是旧代码）
