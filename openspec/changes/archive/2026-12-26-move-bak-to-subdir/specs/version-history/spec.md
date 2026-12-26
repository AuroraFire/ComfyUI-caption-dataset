# Spec Delta

## MODIFIED Requirements

### Requirement: 每条历史有唯一 uid，sha 只标识内容

系统 SHALL 为读取到的每条历史分配唯一 `uid`。`sha` MUST 只用来判断内容是否相同，MUST NOT 用来定位某条具体记录。

`.bak` 版本 SHALL 作为时间线中最早的一条呈现，其 `uid` 使用固定值且 MUST NOT 与任何历史行的 `uid` 冲突。

`.bak` 的查找 SHALL 先查数据集内的备份子目录，查不到时回退到字幕同目录的旧位置。

所有「选中某条」「对比某条」「回滚到某条」的交互 MUST 以 `uid` 定位。

#### Scenario: 相同内容出现两次仍可区分
- **WHEN** 回滚把旧内容原样再保存一次，同一 `sha` 在时间线上出现两次
- **THEN** 两条 `uid` 不同，选中其中一条不会同时点亮另一条

#### Scenario: 回滚命中指定版本
- **WHEN** 时间线上同一内容出现两次，用户回滚到较晚的那一版
- **THEN** 恢复的是该 `uid` 对应的那一版，确认信息里的时间与该条一致

#### Scenario: .bak 排在最早
- **WHEN** 存在 `.bak` 且内容与某条历史相同
- **THEN** `.bak` 作为最早一条呈现，不与重复内容并列两条

#### Scenario: .bak 在新位置
- **WHEN** `.bak` 位于数据集内的备份子目录
- **THEN** 仍作为时间线最早一条呈现

#### Scenario: .bak 在旧位置
- **WHEN** `.bak` 仅在字幕同目录的旧位置
- **THEN** 仍作为时间线最早一条呈现
