# Tasks

## 1. 纯逻辑

- [x] 1.1 `core.js` 新增 `normalizeReviewFilter(mode)`：非法值回退 `all`
- [x] 1.2 `core.js` 新增 `reviewMatches(item, mode)`：all / unreviewed / reviewed
- [x] 1.3 缺失 `reviewed` 字段按未审处理；空 item 返回 false

## 2. 列表与进度

- [x] 2.1 `state.reviewFilter` 默认 `all`，从 `localStorage` 恢复
- [x] 2.2 `reviewFilteredItems()` + `visibleItems()` 先筛选再搜索
- [x] 2.3 左栏新增「全部 / 未审 / 已审」下拉，切换时持久化
- [x] 2.4 左栏显示「已审 X / Y（Z%）」，筛选时附带未审/已审范围
- [x] 2.5 搜索提示的分母改为审阅筛选后的集合
- [x] 2.6 三种空态分开：真空目录 / 筛选为空 / 搜索为空；筛选为空带「查看全部」

## 3. 交互一致性

- [x] 3.1 `step(delta)` 改为在 `visibleItems()` 内移动
- [x] 3.2 当前图被筛掉时，前进从第一条、后退从最后一条开始
- [x] 3.3 边界提示改成「筛选结果的最后一个 / 第一个」
- [x] 3.4 `locateCurrentInList()` 同时清搜索与审阅筛选
- [x] 3.5 在筛选视图里标记/取消后，行消失但当前图保持打开，并 toast 说明
- [x] 3.6 切换审阅筛选时清空批量删除勾选（可见集合变了）

## 4. 测试

- [x] 4.1 `reviewMatches` 六种取值 + 空 item + 非法 mode
- [x] 4.2 `visibleItems` 的筛选 + 搜索组合，`searchHits` 不能绕过筛选
- [x] 4.3 进度计数、百分比、筛选范围
- [x] 4.4 三种空态文案与「查看全部」
- [x] 4.5 搜索提示分母使用筛选后总数
- [x] 4.6 非法筛选值回退并持久化 `all`
- [x] 4.7 `step` 在筛选结果内移动，当前图被筛掉时从首/尾进入
- [x] 4.8 `locateCurrentInList` 清除审阅筛选并持久化
- [x] 4.9 `node --check` + `node tests/check_globals.js` + `node tests/test_editor_frontend.js`
- [x] 4.10 切换筛选清空勾选的回归断言

## 5. 收尾

- [x] 5.1 重启/刷新后在真实数据集上确认：筛选、进度、上下张、定位到列表
      （2026-12-08 无头 Chrome 真实页面 20 项通过；98 张真实数据集）
- [x] 5.2 合并后更新 README 与 AGENTS §9（移除「只看待标注」）
