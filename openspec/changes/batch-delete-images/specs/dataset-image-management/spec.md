# Spec Delta

## ADDED Requirements

### Requirement: 批量删除先预览后执行

系统 SHALL 提供批量删除预览接口，接收数据集目录与 stem 列表，返回每个 stem 的
图片文件名、是否有字幕、是否有备份、是否已审阅、是否存在。不存在的 stem SHALL
单独放入 `missing` 列表。

预览 MUST 只读：MUST NOT 移动或删除任何文件，MUST NOT 创建 `.caption_bak/`、
`.caption_history/`、`.caption_reviewed.json` 或其他隐藏文件。

执行 MUST 以请求中的 stem 重新校验磁盘现状，MUST NOT 直接信任预览结果。

#### Scenario: 预览列出待删条目
- **WHEN** 请求预览 `001`、`002`，两者都存在
- **THEN** 返回两条预览，包含图片名、字幕/备份/审阅状态与 `exists: true`

#### Scenario: 不存在的条目
- **WHEN** 请求预览 `ghost`，磁盘上没有对应图片
- **THEN** `ghost` 出现在 `missing` 列表中，预览项 `exists` 为 false

#### Scenario: 预览不写盘
- **WHEN** 对一个没有隐藏目录的数据集请求预览
- **THEN** 目录内容逐项不变，且不出现 `.caption_bak/`、`.caption_history/`、
  `.caption_reviewed.json`

### Requirement: 批量删除逐条执行且单条失败不中断

执行接口 SHALL 对每个 stem 先确认图片仍存在，再复用单张删除逻辑，把图片、
`.txt`、`.caption_bak/` 备份与 `.caption_history/` 历史一起移入回收站。

每个 stem 的结果 SHALL 标明状态：`deleted`、`partial`、`failed` 或 `missing`。
一个 stem 抛错 MUST NOT 阻止其余 stem 继续执行；失败条目 SHALL 出现在 `failed`
列表中并带错误信息。

#### Scenario: 单条异常不影响其余
- **WHEN** 批量删除 `001`、`002`、`003`，其中 `002` 抛错
- **THEN** `001` 与 `003` 照常删除，`002` 标记为 `failed`，`failed` 列表包含它

#### Scenario: 伴生文件部分失败
- **WHEN** 图片成功进入回收站，但同名的 `.txt` 被占用无法移动
- **THEN** 该条状态为 `partial`，图片已不在目录中，失败明细随结果返回

#### Scenario: 预览后文件已消失
- **WHEN** 预览时存在、执行前图片已被外部删除
- **THEN** 该条状态为 `missing`，不产生删除动作

### Requirement: 批量删除只走回收站

批量删除 MUST 复用回收站语义，MUST NOT 提供永久删除路径。回收站能力不可用时，
执行接口 MUST 在任何删除动作之前返回明确错误，磁盘 MUST 保持原状。

#### Scenario: 缺回收站能力
- **WHEN** 环境缺少 `send2trash` 且用户请求批量删除
- **THEN** 返回 501 与安装提示，所有目标文件保持原状

#### Scenario: 可恢复
- **WHEN** 批量删除成功
- **THEN** 图片、字幕、备份与历史都出现在系统回收站中

### Requirement: 批量删除同步索引与审阅键

数据集存在 `index.tsv` 时，批量删除 SHALL 在批次结束后按已删除的 stem 同步一次，
移除对应索引行。索引不存在时 MUST NOT 创建。

系统 SHALL 一次原子写入清除已删除 stem 的审阅键。清除失败 MUST NOT 让删除结果
返回失败：响应 SHALL 正常返回删除结果，并通过 `review_error` 告知前端。

#### Scenario: 索引行随图片移除
- **WHEN** 数据集有 `index.tsv`，批量删除 `001` 与 `002`
- **THEN** 这两行从索引中移除，其余行不动

#### Scenario: 审阅键清除
- **WHEN** `001` 已标记审阅，批量删除成功
- **THEN** `.caption_reviewed.json` 中不再有 `001` 的键

#### Scenario: 审阅清除失败不掩盖删除
- **WHEN** 删除成功但审阅键写入失败
- **THEN** 响应仍返回 `deleted` 结果，同时带 `review_error`

### Requirement: 批量删除的路径与数量限制

执行与预览接口 SHALL 要求目标目录在配置的写操作白名单内。

`stems` MUST 是列表；空列表 MUST 被拒绝；一次请求 MUST NOT 超过 1000 条。
每个 stem MUST 是单个文件名：含路径分隔符、绝对路径、`.` 或 `..` 的值 MUST
被拒绝，MUST NOT 静默归一化或 basename 后继续。重复 stem SHALL 去重并保持
首次出现的顺序。

#### Scenario: 配置外目录
- **WHEN** 请求的目录不在配置的 root / 最近目录列表中
- **THEN** 返回 403，磁盘不动

#### Scenario: 非法 stem
- **WHEN** stem 为 `..\001`、`a/b`、`.`、`..` 或绝对路径
- **THEN** 返回 400，不删除任何文件

#### Scenario: 数量限制
- **WHEN** `stems` 为空或超过 1000 条
- **THEN** 返回 400，不执行任何删除