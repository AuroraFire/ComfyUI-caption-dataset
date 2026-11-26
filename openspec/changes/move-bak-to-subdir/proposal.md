# Proposal: 备份文件移入独立子目录

## Why

`.bak` 现在跟字幕文件并排放在数据集根目录。实测 dagasi 已有 20 个 `*.txt.bak` 混在
`0001.png` / `0001.txt` 之间。

数据集处理好之后要直接拿去训练。虽然训练脚本按 `*.txt` 扫不会误读 `.bak`，但：

- 上传/打包时这些文件一起被打进去，数据集目录不干净
- 人工检查时满屏 `.bak` 干扰
- AGENTS.md §9 早就记着「`.bak` 会在数据集目录里堆积」这个已知问题

## What Changes

- 备份文件改写到 `<dataset>/.caption_bak/<stem>.txt.bak`。
- 点开头的目录不会被 `*.txt` 通配符匹配，训练脚本天然扫不到。
- 首次访问某数据集时，把根目录里遗留的 `*.txt.bak` 自动迁移进新目录（幂等、可重跑）。
- 读取路径兼容两处：新目录优先，找不到再退回根目录旧位置（迁移未跑时的兜底）。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `caption-editing`: 备份文件的位置从「与字幕同目录」改为「数据集内独立子目录」
- `version-history`: `.bak` 作为时间线最早一条的来源路径随之改变

## Impact

- 改动：`routes.py`（保存/还原/列表三处读写）、`history.py`（`bak_version` 路径）
- 新增：迁移逻辑（幂等，只在发现旧文件时动作）
- 不动：`.caption_history/`（那是版本历史，不是备份）、字幕文件本身
- **改了 `routes.py` 与 `history.py`，需重启 ComfyUI**
- 迁移会移动用户磁盘上的文件，但只在数据集目录内，不改内容
