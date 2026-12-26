# Proposal: 数据集图片格式转换

## Why

数据集里的图片可能混有 PNG、JPEG、WebP、BMP、TIFF、GIF 等格式，训练脚本或
ComfyUI 工作流往往只接受其中一两种。逐个用外部工具转换既要手工保持文件名和字幕
配对，也容易漏掉 `original/` 归档、`index.tsv` 与人工审阅状态。

## What Changes

- 在编辑器中新增单张与批量图片格式转换，原地替换数据集图片并保持 stem 不变。
- 目标格式为 PNG（固定无损优化）、JPEG（质量默认 90）、WebP（有损/无损，默认
  有损质量 90）；输出扩展名统一为 `.png` / `.jpg` / `.webp`。
- 单张转换先编码到暂存并展示真实前后对比；批量转换先出只读计划，再逐张执行，
  支持中途取消、单张失败不阻断与逐条结果汇总。
- 转换只改编码，不缩放、不裁剪、不调色；保留透明（JPEG 按选定背景铺底）、
  保留 ICC、固化 EXIF 方向并剥离其余元数据；动图/多页图默认跳过，显式允许时
  仅取第一帧。
- 原图归档到 `original/`，字幕/备份/历史不动，`index.tsv` 同步 md5 与 ext；
  成功转换清除人工审阅标记。首版不提供一键撤销。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `dataset-image-management`: 新增单张与批量格式转换、编码参数、预览/执行语义、
  元数据与特殊图片处理、归档/索引/审阅一致性和批量失败/取消行为。

## Impact

- 新增 `imageconvert.py`（Pillow 编解码与图片检查），`datasets.py` 扩展替换前
  md5 校验与 stem 多扩展名检测，`routes.py` 增加转换暂存、预览、批量计划与执行接口。
- 前端新增转换弹窗与 `editor/app-convert.js`，在图片操作区和左栏工具栏加入入口，
  并让通用勾选用于批量删除与批量转换。
- `index.tsv`、`.caption_reviewed.json`、`original/` 与缩略图缓存按现有语义联动。
- 依赖 ComfyUI 已安装的 Pillow；无新增第三方依赖。改了 `routes.py` 需要重启
  ComfyUI 后才能真机验证。
