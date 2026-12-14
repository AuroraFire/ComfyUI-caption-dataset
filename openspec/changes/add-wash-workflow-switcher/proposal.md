# Proposal: 工作流加工支持多个内置工作流并在工具栏切换

## Why

工作流加工目前只有一个内置模板（Qwen 洗图 9 步版，用于去水印），用户想换白底只能：

- 自己在 ComfyUI 里改提示词、导出 API json；
- 到设置里把「工作流模板」指向这个文件；
- 整个过程离开当前图，且每次切换都要重进设置。

换白底和去水印都是 LoRA 数据集预处理的常见操作，两者共用同一套 Qwen 9 步管线，
只差提示词。把它们做成两个内置工作流，并允许在工具栏直接切换，可以省掉导出与
改配置的往返。

## What Changes

- 新增内置工作流 **Qwen 换白底 9 步版**（与洗图同管线，提示词改为纯白背景）。
- 工作流加工从「一个内置模板 + 一个自定义路径」变成「一组可选工作流」：
  - 内置：`去水印`、`换白底`
  - 自定义：用户配置的 API json（可选）
- 工具栏「工作流加工」旁新增工作流下拉框，切换后立即生效并持久化。
- 设置 › 工作流加工 增加「加工工作流」选择，仍然随「保存设置」生效。
- 自定义模板路径仍保留；只有显式选中「自定义」时才使用它，不再无条件覆盖内置。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `comfy-workflow-invocation`: 内置模板从单个改为可选的多个；新增「在工具栏切换
  当前加工工作流」的要求；自定义模板改为显式选择而不是自动覆盖。

## Impact

- 改动：`comfy_client.py`（内置工作流注册表）、`routes.py`（选择与配置）、
  `data/workflows/qwen_whitebg_9step.api.json`（新增）、
  `editor/{index.html,app-core.js,app-images.js,core.js,style.css}`。
- 兼容：老配置只有 `comfy_wash_template` 时继续按「自定义」生效；没有该字段时
  默认「去水印」。
- **改了 `routes.py`，需重启 ComfyUI 才能验证。**