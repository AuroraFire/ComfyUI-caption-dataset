# Proposal: 改动总览改为表格 + 缩略图

## Why

原来的总览是一行行纯文本（`0021 [已备份] 31 分钟前 · 1 条`）。数据集审阅时用户是**按图认图**的——编号和画面之间没有联系，看到「0018」想不起是哪张。

加缩略图后能直接认出图；改成表格则让「编号 / 状态 / 时间 / 条数」四列对齐，扫读一列比扫读一堆长短不一的句子快得多。

## What Changes

- 总览从列表改为表格：缩略图、编号、状态、最近改动、记录条数五列。
- 每行带 96px 缩略图。
- 表头固定在顶部，滚动时列含义始终可见。
- 文件已不存在的行压低透明度且不可点（原来是文字徽章）。
- 弹窗宽度从 `modal-lg` 放宽到 `modal-xl`，容得下五列。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `history-overview`: 界面以表格形式呈现，每条带缩略图

## Impact

- 改动：`editor/index.html`（表格结构）、`editor/app.js`（`renderHistoryOverview`）、`editor/style.css`
- 不动：后端接口、`/api/thumb`（复用现有缩略图端点）
- **纯前端，不需要重启 ComfyUI**
