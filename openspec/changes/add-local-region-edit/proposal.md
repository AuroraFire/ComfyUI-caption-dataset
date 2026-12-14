# Proposal: 工作流加工支持带区域的局部编辑

## Why

Qwen-Image-2.1 支持「圈圈 / 涂抹 / 单独 mask」标记局部区域，官方示例可在一张图里
同时改发色、去手表、换衣服。当前工作流加工只能对整张图套固定提示词，做不到
「只改这里、别动别处」。

数据集图片经常只需要改一个局部（去掉配饰、改颜色、修掉瑕疵），整图重绘会连带
改变主体与背景，后续还需要重新校对字幕。局部编辑能减少这种无谓改动。

## What Changes

- 新增内置工作流 **Qwen 局部编辑**（`localedit`）。
- 选中它后点「工作流加工」不再直接推理，而是打开专用绘制弹窗：
  - 画笔涂抹、矩形框两种工具；支持撤销、清空当前区域。
  - 最多 4 个区域，每个区域一个颜色、一行独立指令。
  - 画完点「生成预览」，走既有预览 → 替换原图 / 放弃流程。
- 后端按区域渲染一张标记图与一张二值 mask：
  - 标记图作为第二张参考图（彩色线条只做位置提示）。
  - mask 用于采样时的 `noise_mask`，并用原图把区域外合成回去。
- 严格的区域外保留：合成后区域外（羽化带以外）像素与原图一致。
- 标记图与 mask 只作为 ComfyUI 临时输入，不写进数据集；不修改字幕。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `comfy-workflow-invocation`: 新增「局部编辑」工作流与多区域绘制 UI；新增多输入
  （原图 / 标记图 / mask）与区域外合成要求。

## Impact

- 改动：`localedit.py`（新增：标记图/mask 渲染、prompt 组装、合成）、
  `comfy_client.py`（局部编辑模板槽位与三图上传）、`routes.py`（`/wash/run` 分支）、
  `editor/app-local-edit.js`（新增前端弹窗）、`editor/{index.html, style.css,
  app-images.js}`、测试与 openspec。
- 模板只用核心节点：`TextEncodeQwenImage21` 出条件与参考 latent，
  `ImageScale + VAEEncode` 把原图编码成源 latent，`SetLatentNoiseMask` 套区域 mask。
  不依赖第三方编码节点。
- **改了 `routes.py`，需重启 ComfyUI 才能验证。**