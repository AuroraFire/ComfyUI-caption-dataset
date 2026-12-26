# Design

## Context

现有图片管理把 `datasets.replace_image()` 作为唯一的原地替换入口：它保持 stem、
把原图移到 `original/`、写临时文件后原子替换，并按替换前 md5 更新 `index.tsv`
的 md5 与 ext。单张工作流加工的预览把字节暂存在 `runtime/wash_staging/`，
确认后才调用该入口；批量删除则先出只读计划，再按条执行并汇总结果。

现有 `_pair()` 以 stem 建图，但同 stem 若存在两个图片扩展名只会覆盖字典中的一项，
因此转换必须在入口处显式拒绝歧义条目。主图 URL 与缩略图缓存都不包含扩展名之外的
内容版本；同扩展名重压必须主动刷新这两层缓存。

## Goals / Non-Goals

**Goals:**

- 复用 `replace_image()` 的归档、原子写与索引语义，不另造一套替换管线。
- 单张预览所见即所写；批量先计划、后逐条执行，支持取消与失败隔离。
- 把格式相关的 Pillow 细节集中在一个可单测模块中，路由只做校验与编排。
- 让转换结果可解释：参数、警告、字节数变化、失败原因都在界面上可见。

**Non-Goals:**

- 缩放、裁剪、调色、手工旋转、滤镜或批量压缩到指定文件大小。
- 动画保留、多帧编辑或彩色 profile 管理界面。
- 转换批次的一键撤销；恢复依赖 `original/` 归档。

## Decisions

### 1. 新增 `imageconvert.py`，路由只编排

`imageconvert.py` 暴露三类纯文件能力：

- `normalize_options()`：校验目标格式、质量、WebP 无损、背景色与首帧选项。
- `inspect_image()`：只读打开并给出格式、尺寸、帧数、透明、位深、EXIF 方向与 ICC
  等元数据，供批量计划与动图拦截使用。
- `convert_path()` / `convert_bytes()`：读取一次源文件，计算源 md5，完成方向固化、
  色彩/透明/位深规范化、元数据剥离与目标编码，返回编码字节和完整报告。

避免把 Pillow 分支写进 `routes.py`：路由已经承担鉴权、白名单、暂存与响应编排，
再堆图像细节会让单元测试必须走 aiohttp。也不在浏览器用 Canvas 转码：浏览器不能
可靠处理 TIFF/16 位/CMYK/ICC，且不同 Electron 版本的编码参数不一致。

### 2. 编码策略

- 先读入源字节一次，再在内存中 `Image.open`，保证预览编码与源 md5 对应同一份内容。
- 多帧/多页图默认抛 `animated` 可识别错误；显式允许后 `seek(0)` 并复制首帧。
- 取 EXIF Orientation，调用 `ImageOps.exif_transpose()` 固化到像素；输出不传 EXIF。
- 16 位灰度（`I;16*` 等）按比例缩到 8 位，而不是 Pillow 直接 `convert("L")`
  的饱和截断；没有有效范围的 `I`/`F` 做安全归一化。非常规模式转 RGB/RGBA。
- CMYK 带 ICC 时优先用 `PIL.ImageCms` 转 sRGB，输出写 sRGB profile；无 ICC 或
  转换失败时退回 RGB 转换且不错误嵌入 CMYK profile。其他 RGB/L 源的 ICC 原样保留。
- 透明图在 PNG/WebP 保留 alpha；JPEG 目标用选定背景色合成。只有实际存在非全不透明
  像素时才需要铺底警告。
- PNG 保存 `optimize=True`；JPEG 保存 `quality` + `optimize=True`；WebP 有损
  `quality`，无损 `lossless=True`。WebP 以 RGB/RGBA 编码，PNG/JPEG 保留灰度。
- `encoded == source_bytes` 时报告 `no_change=True`；此时不写最终文件、不归档、
  不清审阅。编码结果更大时附 `larger` 警告但允许。

### 3. 单张暂存与接口

新增接口：

- `POST /api/image/convert/preview`：校验目标与源图，编码结果写入
  `runtime/convert_staging/<token>.<ext>` 和同 token 的 JSON 元数据（源路径、
  stem、源 md5/大小/mtime、目标与 no_change），返回预览 URL、报告与警告。
- `GET /api/image/convert/preview`：仅按 32 位十六进制 token 读取暂存图片。
- `POST /api/image/convert/apply`：读取暂存元数据，确认源图 md5 未变后调用
  `replace_image(..., expected_old_md5=...)`；成功后清审阅、清缩略图、删暂存。
- `POST /api/image/convert/discard`：幂等删除该 token 的暂存文件与元数据。

暂存路径每次从 `RUNTIME_DIR` 现算，不设模块级常量，测试替换 `RUNTIME_DIR` 时不会
写进真实运行目录。旧暂存按创建时间在下次预览时清理；`discard` 与弹窗关闭负责
即时清理。

动图未允许首帧时，预览接口返回 `blocked` 说明而不是 400，让前端保留弹窗并显示
「仅转换第一帧」选项；重新勾选后再次请求即可。

### 4. 批量计划与逐条执行

新增接口：

- `POST /api/images/convert-plan`：接收 stem 列表与选项，逐条只读检查后返回
  `ready / blocked / conflict / missing / error` 状态、文件大小/mtime 签名、
  元数据与警告，以及汇总计数。
- `POST /api/images/convert-apply`：接收带预期签名（图片名、大小、mtime_ns）的
  条目列表，执行前逐条重新校验；每条独立转换与写盘，返回该条状态与结果。
  计划响应里的 `mtime_ns` 用十进制字符串传输，前端原样回传：纳秒时间戳约
  1.8e18，超过 JS 的 `Number.MAX_SAFE_INTEGER`（9e15），用 JSON 数字会在浏览器
  里悄悄舍入末尾几十纳秒，把未变动的文件误判成签名失效。

前端执行时逐条调用执行接口，每张完成即更新进度；取消只需在两张之间停止发请求，
不会中断正在原子写的半成品。后端接口仍支持一次多条，便于测试与未来调用，且内部
逐条循环、单条异常继续。计划与执行复用批量删除的入参防线（白名单、去重、单文件名、
1000 条上限）。

批量计划不预编码：若先把整批编码到磁盘，既占大量暂存空间，又会在执行时重复编码或
长期保留大临时文件。计划只读文件头和元数据，真正的字节大小在逐条执行后汇报；
单张则因为体量小且需要肉眼比较，采用真实编码预览。

### 5. `datasets.py` 的最小扩展

- 新增 `image_paths_for_stem()`：返回同一 stem 的全部图片路径，供计划与执行识别歧义。
- `replace_image()` 增加可选 `expected_old_md5`：在归档前比对，防止预览后被外部
  改动的内容被覆盖；默认不传，保持旧调用兼容。
- 跨扩展名替换前若目标路径已被另一文件占用则拒绝，避免制造同 stem 双图。

索引仍由 `replace_image()` 的 `_rewrite_index_row()` 按旧 md5 原地更新；字幕、
`.caption_bak/`、`.caption_history/` 完全不动。审阅清除使用现有
`reviewed.remove_many()`，失败只返回 `review_error` 不回滚图片。

### 6. 前后端联动与缓存

- 新增普通脚本 `editor/app-convert.js`，顺序放在 `app-images.js` 之后、
  `app-core.js` 之前，并同步 `tests/script_order.js` 与 `index.html`。
- 一个共享转换弹窗按单张/批量模式切换：目标格式初始为空且不持久化；参数只显示
  当前目标相关控件；每次设置改动立即使旧预览/计划失效，必须重新生成。
- 单张入口放在图片操作区；批量入口放在左栏工具栏。现有勾选框文案改为通用批量
  操作语义，批量删除与批量转换共用选择集合。
- 批量执行结果在弹窗内保留汇总（成功、无变化、失败、跳过、取消/未处理、旧/新字节
  与失败原因），完成后原地刷新列表和当前图，不清空编辑区草稿。
- `_pair()` 增加图片 mtime_ns 与字节数；主图 URL 带该版本参数，避免同扩展名重压
  被浏览器 `max-age=3600` 缓存遮住。成功转换后删除该 stem 前缀的缩略图缓存文件，
  不改变 `_thumb_key()` 命名结构，避免一次升级作废全部既有缩略图。

## Risks / Trade-offs

- [批量逐条发请求在千张规模有额外 HTTP 往返] → 每张转换本身需读图、编码与写盘，
  本地回环请求开销远小于编码；换来精确进度、取消与失败隔离。
- [原始 `original/` 归档无自动撤销] → 与现有洗图一致，原图逐字节可恢复；预览、
  签名复核与结果汇总降低误操作概率，后续若需要可基于归档另加批次清单。
- [Pillow 无法打开所有冷门变体] → 每条独立失败并报告原因，不阻断其他图片；
  计划阶段先检查可读性，把明显损坏/不支持的文件提前标出。
- [元数据剥离删掉 ComfyUI 工作流信息] → 原图完整保留在 `original/`，且训练数据
  不需要这些元数据；这是减少体积与隐私泄漏的刻意取舍。
- [WebP/JPEG 有损同格式重压存在代际损失] → 预览/计划显式警告，并保留原图归档。

## Migration Plan

无数据迁移。新增路由在重启 ComfyUI 后生效；现有单张 `replace_image()` 调用
（工作流加工）保持原行为。归档目录复用既有 `original/`。
