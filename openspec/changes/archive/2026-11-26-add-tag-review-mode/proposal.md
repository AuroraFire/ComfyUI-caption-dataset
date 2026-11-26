# Proposal: Tag 审阅模式

## Why

数据集里的字幕大量是 Danbooru tags 堆砌（实测 dagasi 177 张中 105 张，平均 51 个 tag、最多 110 个）。现有编辑器只有「逐句散文」和「整段原文」两种视图，审 tag 文件时整行 tags 被当成一个句子，中文区塞进一锅粥的机翻，无法按 tag 粒度删除、查词、改写法、补漏。

## What Changes

- 打开文件时按内容自动识别 tags 形态，进入 tag 审阅视图：每个 tag 一个可点选的 chip。
- chip 支持删除、选中后前移/后移/置顶、替换、收藏。
- 行尾提供新增入口，追加新 tag。
- 每个 chip 挂词库中文释义（离线、免费），不做整行机翻。
- 手动切换优先于自动识别，避免用户切了模式后打开下一个文件又被改回。

**不改变数据层**：`state.sentences[i]` 始终存整行原文，tag 数组是渲染时的临时视图。

## Capabilities

### New Capabilities

- `tag-review`: tag 形态字幕的识别、分块渲染、单 tag 级编辑与重排，以及词库中文释义的挂载

### Modified Capabilities

无。

## Impact

- 改动：`editor/core.js`（切分/拼回/识别纯函数）、`editor/app.js`（渲染与交互）、`editor/index.html`（工具栏按钮）、`editor/style.css`（chip 样式）
- 不动：`routes.py` 及所有 `.py`，因此不需要重启 ComfyUI
- 不新增状态字段：tag 数组不进入 `state`
