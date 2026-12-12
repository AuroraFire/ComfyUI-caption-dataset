# Spec Delta

## ADDED Requirements

### Requirement: 清单为待标注条目显示「无字幕」徽标

清单 SHALL 为 `has_caption=false` 的条目显示可见的「无字幕」文字徽标，使用户不必悬停状态灯即可扫出哪些图还没字幕。

#### Scenario: 列表视图可见
- **WHEN** 某条目 `has_caption=false`，清单处于列表视图
- **THEN** 文件名之后、审阅标记之前出现「无字幕」

#### Scenario: 缩略图视图可见
- **WHEN** 某条目 `has_caption=false`，清单处于缩略图视图
- **THEN** 缩略图右上角出现「无字幕」，左上角批量勾选框仍可用

#### Scenario: 有字幕不显示
- **WHEN** 某条目 `has_caption=true`
- **THEN** 两种视图都不出现「无字幕」

### Requirement: 无字幕徽标使用中性视觉且不抢审阅标记

「无字幕」徽标 MUST 使用中性灰，MUST NOT 使用红色或橙色；橙色已专用于「有未保存改动」。徽标 SHALL 与「已审阅 / 未审阅」并列显示，两条轴 MUST NOT 互相覆盖或互相禁止。

#### Scenario: 与已审阅并存
- **WHEN** 条目同时 `has_caption=false` 且已标记审阅
- **THEN** 「无字幕」与「已审阅」同时显示，互不覆盖

#### Scenario: 中性色
- **WHEN** 渲染无字幕徽标
- **THEN** 使用中性灰，不出现红色或橙色

### Requirement: 无字幕徽标只随磁盘字幕状态变化

徽标的显隐 SHALL 只跟随磁盘上的 `has_caption`。打字但未保存 MUST NOT 改变徽标；保存后列表重新拉取时 SHALL 自然消失。

#### Scenario: 未保存不改徽标
- **WHEN** 用户打开无字幕文件并输入内容但尚未保存
- **THEN** 左栏该条目仍显示「无字幕」

#### Scenario: 保存后消失
- **WHEN** 用户保存第一版字幕，列表重新拉取
- **THEN** 该条目的「无字幕」消失
