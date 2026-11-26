# Proposal: 改动总览改为缩略图卡片矩阵

## Why

上一版用了 `<table>`，但编号列吃掉了全部剩余宽度（实测 760px），其余四列加起来才 330px，中间一大片空白。本质仍是「一行一条纵向罗列」，20 条要滚 20 屏。

审数据集时用户是**按图认图**的——图片本身信息量最大，编号只是辅助。把图当主体、信息叠在图上，才能一屏看全。

## What Changes

- 从表格改为缩略图卡片矩阵：卡片流，列数随宽度自适应。
- 缩略图当视觉主体（固定 3:4 长宽比），编号叠左下角、状态徽章叠右上角、时间与条数在底栏。
- 卡片尺寸统一，行高整齐。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `history-overview`: 界面形态从表格改为缩略图卡片矩阵，明确禁止「一行一条」与「单行等宽铺开」两种低密度形态

## Impact

- 改动：`editor/index.html`（容器）、`editor/app.js`（`renderHistoryOverview`）、`editor/style.css`
- 不动：后端接口、缩略图端点
- **纯前端，不需要重启 ComfyUI**
