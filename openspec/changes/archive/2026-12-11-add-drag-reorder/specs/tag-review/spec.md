# Spec Delta

## ADDED Requirements

### Requirement: tag 可拖拽重排

tag 模式 SHALL 允许直接拖拽 chip 到目标位置。拖拽 MUST 与既有按钮移动产生同一种
结果形状（整行重新拼接、可撤销），且同样采用插入语义。

拖拽 MUST NOT 改变数据层：仍是整行文本的重新拼接，`state.sentences[i]` 存整行。

#### Scenario: 拖拽换位
- **WHEN** 把第 40 个 tag 拖到第 5 个位置
- **THEN** 它成为第 5 个，其余 tag 相对顺序不变，可 Ctrl+Z 撤销

#### Scenario: 拖回原位不改
- **WHEN** 拖动 tag 后落回原位置
- **THEN** 整行内容不变，不产生撤销记录
