# Proposal: 批量删除可撤销

## Why

批量删除已经能一次清掉几十张废图，但删完就只剩系统回收站这一条路：
用户得离开编辑器、打开回收站、按文件名找回一批文件，索引与审阅状态还得手工补。
实际使用时「手滑多勾了两张」的代价太高。

编辑器顶部本来就有「撤销 / 重做」（Ctrl+Z），文本编辑可以回退；批量删除作为
同一次会话里的操作，也应该能从那里撤回。

## What Changes

- 批量删除执行前，把目标条目的图片、字幕、备份、历史**复制**到
  `<dataset>/.caption_trash/<batch_id>/`，并记录 `index.tsv` 原行与审阅时间戳。
- 删除本身仍走系统回收站（不改变原有安全网）。
- 新增 `POST /api/images/delete-undo`：按 `batch_id` 把副本搬回数据集，
  插回索引行、恢复审阅键。
- 前端把删除批次压入同一个撤销栈；顶部「撤销」与 Ctrl+Z 都能撤回整批。
- 删除撤销项作用于数据集而非某个文件，切换图片时**不**被清空。
- 只保留最近 3 个批次快照；更旧的批次送回收站，避免无限占盘。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `dataset-image-management`: 批量删除增加可撤销语义（快照、批次号、恢复接口、
  冲突处理、保留上限）。

## Impact

- 改动：`datasets.py`、`reviewed.py`、`routes.py`、`editor/app-core.js`、
  `editor/app-images.js`、`tests/test_datasets.py`、`tests/test_routes.py`、
  `tests/test_editor_frontend.js`
- 新增磁盘目录：`<dataset>/.caption_trash/`（点开头，训练脚本扫不到；
  成功撤销后该批次目录被删除）
- **改了 `routes.py`，需重启 ComfyUI**
