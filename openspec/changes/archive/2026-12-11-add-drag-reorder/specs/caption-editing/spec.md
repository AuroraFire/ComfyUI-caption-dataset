# Spec Delta

## ADDED Requirements

### Requirement: 整句可拖拽重排且分隔符随行

散文视图 SHALL 允许通过拖拽手柄把整句块移动到新位置。重排 SHALL 是插入语义。

重排后 `state.seps` MUST 与 `state.sentences` 保持等长且语义同步：每句后面原本跟随的分隔符 SHALL 跟着该句一起搬（段落空行不能串到别的句子上）。保存仍走 `joinSentences`，段落结构 MUST 保持一致。

句内单词 MUST NOT 参与拖拽（与点词选中、查找替换冲突）。

#### Scenario: 拖动句子换位
- **WHEN** 把第 3 句拖到第 1 句之前
- **THEN** 它成为第 1 句，其余句子相对顺序不变，可 Ctrl+Z 撤销

#### Scenario: 段落空行不串位
- **WHEN** 拖动一段落末句到别处后保存
- **THEN** 落盘文本的空行仍属于原来那两句之间的边界，不出现凭空多出的空行

#### Scenario: 原位落位不改
- **WHEN** 句子拖回原位
- **THEN** 句子与分隔符都不变
