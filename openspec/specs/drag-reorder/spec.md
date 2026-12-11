# drag-reorder Specification

## Purpose

TBD - created by archiving change add-drag-reorder. Update Purpose after archive.

## Requirements

### Requirement: 三处拖拽共用同一套交互

tag chip、散文整句块、左栏文件条目 SHALL 使用同一套拖拽交互：按下并移动超过一个小阈值才进入拖拽（避免与点击混淆），拖动期间显示插入位置指示，松开后落位。

拖拽 MUST NOT 使用 HTML5 原生 `draggable`，因为原生拖拽在 Electron 中幽灵图不可控、触屏不工作、`dragover` 的取消语义易错。

拖拽进行中 MUST 抑制随后的点击事件，使「拖动后松手」不会同时触发选中或打开文件。

#### Scenario: 轻微移动不算拖拽
- **WHEN** 用户在条目上按下后移动不足阈值即松开
- **THEN** 不进入拖拽，按原有点击语义处理（选中/打开/选词）

#### Scenario: 拖动后不误触发点击
- **WHEN** 用户把条目拖到新位置后松手
- **THEN** 只发生一次重排，不发生该条目的点击动作

### Requirement: 拖拽采用插入语义

把条目从位置 A 拖到位置 B SHALL 理解为「抽出再插入」，MUST NOT 理解为与目标位置交换。这样其余条目的相对顺序保持不变。

落位在自身原位置时 MUST 不产生任何改动、不压撤销栈。

#### Scenario: 插入而非交换
- **WHEN** 把第 1 项拖到第 3 项之后
- **THEN** 原第 2、3 项各前移一位，其余相对顺序不变

#### Scenario: 原地落位无改动
- **WHEN** 拖动后落回原位置
- **THEN** 内容与撤销栈都不变

### Requirement: 文本重排可撤销

tag 重排与整句重排 SHALL 通过既有撤销栈记录，`Ctrl+Z` 可回到拖动前。

#### Scenario: 撤销整句重排
- **WHEN** 拖动句子后按 Ctrl+Z
- **THEN** 句子顺序回到拖动前

### Requirement: 左栏重排以重命名为落点，且必须先预览

左栏拖动只改变「期望顺序」，MUST NOT 直接写盘；落位后 SHALL 打开重命名预览，用户确认后才执行。

预览与执行 SHALL 复用既有的批量改名机制（两步搬动、逐条重校验、交换型计划不撞名、索引同步）。

重命名的编号来源、前缀与补零宽度 SHALL 由当前文件名推导，使「只换顺序」不会顺手改动用户的命名风格。

预览中每条 MUST 显示原名与新名，冲突条目 MUST 标出且不执行。

#### Scenario: 拖完先看预览
- **WHEN** 用户拖动列表条目后松手
- **THEN** 打开重命名预览，磁盘尚未改变

#### Scenario: 取消预览不改盘
- **WHEN** 用户在预览中取消
- **THEN** 文件名、字幕、备份、历史与索引全部不变，仅列表顺序回到服务器顺序

#### Scenario: 确认后换号
- **WHEN** 用户确认预览且无冲突
- **THEN** 文件按新顺序换号，`.txt`/备份/历史随行，`index.tsv` 中对应行的编号同步
