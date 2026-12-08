# Proposal: 图片批量删除

## Why

数据集动辄几十上百张。清理废图目前只能一张一张点：选中 → 点删除 → 确认 →
等列表刷新。删 20 张就是 20 轮，中途还容易点错。

编辑器已经有批量改名，但没有批量删除。用户实际报的需求是「勾选一批，
一次移进回收站」，而不是再写一个外部脚本——脚本会绕过字幕、备份、历史与
`index.tsv` 的同步，删完数据就不一致了。

## What Changes

- 新增只读预览接口 `POST /caption-editor/api/images/delete-plan`：返回每个
  stem 的图片、字幕、备份、审阅状态；不存在的 stem 单独列出。
- 新增执行接口 `POST /caption-editor/api/images/delete-apply`：逐条重校验后
  复用 `datasets.delete_stem`，单条失败不中断整批；删除只进回收站。
- 新增 `reviewed.remove_many()`：一次原子写入清除一批审阅键。
- 左栏列表 / 缩略图视图增加行内复选框、全选可见、批量删除按钮与确认弹窗；
  前端按每批 10 条顺序调用执行接口并显示进度。
- 删除成功后同步 `index.tsv`（索引存在才维护）与 `.caption_reviewed.json`。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `dataset-image-management`: 删除能力从「单张」扩展到「批量」，新增预览、
  分批执行、审阅键清理与数量/路径限制。

## Impact

- 改动：`routes.py`（两个接口 + 注册）、`datasets.py`（回收站预检 / 图片存在性
  小助手）、`reviewed.py`（`remove_many`）、`editor/app-core.js`（选择状态、
  列表复选框、搜索清空）、`editor/app-images.js`（批量删除流程）、
  `editor/index.html` / `editor/style.css`（工具条与确认弹窗）。
- 测试：`tests/test_routes.py`、`tests/test_reviewed.py`、
  `tests/test_editor_frontend.js`。
- 不改变单张删除、上传、改名、重新描述的现有行为。
- **改了 `routes.py` 与 `reviewed.py`，需重启 ComfyUI 才能验证。**
- 不做：批量重命名（已有）、跨数据集移动/复制、硬删除、全局 Delete 快捷键。