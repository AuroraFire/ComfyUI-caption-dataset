# Proposal: 基于工作流重新描述图像

## Why

审阅 dagasi 这类数据集时，caption 大量是 Danbooru tags 堆砌，而训练目标要散文式提示词。现在只能手动把 tags 改写成散文，或回到画布重新排队——来回切换很烦。

画布上已有的两份工作流（人物版 / 画风版）是这件事的批量版。缺的是单张交互版：在编辑器里对当前图点一下，得到散文草稿。

## What Changes

- 编辑器工具栏加「重新描述」按钮与「人物/画风」切换。
- 后端在独立子进程里加载多模态模型，按所选模式重写当前图。
- 结果作为**未保存草稿**回填编辑器：变散文视图、橙灯亮、可撤销。
- 每次调用都是全新子进程，跑完显存、权重全部归还。
- 提示词可在设置弹窗个性化覆盖，留空即用默认。

**反目标**：绝不能因为一次重写就把真实字幕覆盖掉。草稿未保存前磁盘原样。

## Capabilities

### New Capabilities

- `image-recaption`: 从编辑器对当前图触发散文重写、草稿回填语义、显存释放保证、提示词模式与个性化覆盖

### Modified Capabilities

无。

## Impact

- 新增：`recaption.py`（子进程推理入口）
- 改动：`routes.py`（重写端点与提示词端点）、`editor/app.js`、`editor/index.html`
- 不动：`nodes.py`、`translate.py`、`history.py`、两份工作流 json
- **改了 `routes.py`，需要重启 ComfyUI 一次才生效**
