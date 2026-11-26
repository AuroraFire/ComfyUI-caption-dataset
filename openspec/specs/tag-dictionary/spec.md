# tag-dictionary Specification

## Purpose

定义离线 Danbooru 词库的检索能力：按英文检索按热度排序、按中文检索命中英文条目、以及单条查询的中文释义与别名归并。词库用于替代逐 tag 机翻，因此必须离线可用且响应即时。

## Requirements

### Requirement: 词库从本地数据加载

系统 SHALL 从包内数据文件加载词库与中文对照，MUST NOT 依赖网络。加载失败时 SHALL 提供可用的空词库而不是让编辑器整体不可用。

#### Scenario: 正常加载
- **WHEN** 服务启动且数据文件在位
- **THEN** 词库可用，规模可查

#### Scenario: 数据文件缺失
- **WHEN** 数据文件缺失
- **THEN** 词库为空且不抛异常，界面仍可打开

### Requirement: 英文检索按热度降序

英文查询 SHALL 返回匹配条目且按热度从高到低排列，使最常见的词排在首位。

大小写 MUST NOT 影响命中。

#### Scenario: 高频词排第一
- **WHEN** 查询 `breast` 相关词
- **THEN** 结果首位是热度最高的匹配项

#### Scenario: 结果按热度降序
- **WHEN** 查询得到多个匹配
- **THEN** 列表严格按热度降序

#### Scenario: 大小写不敏感
- **WHEN** 查询词使用不同大小写
- **THEN** 返回相同结果

### Requirement: 中文检索命中英文条目

中文查询 SHALL 在中文对照中匹配，返回对应英文条目及其中文释义，并按热度排序。

#### Scenario: 中文命中
- **WHEN** 查询「乳房」
- **THEN** 首位结果为 `breasts`

#### Scenario: 另一个中文词
- **WHEN** 查询「尾巴」
- **THEN** 首位结果为 `tail`

### Requirement: 空查询返回空列表

查询串为空或纯空白时 SHALL 返回空列表，不得返回全量词库。

#### Scenario: 空串
- **WHEN** 查询为空串
- **THEN** 返回空列表

#### Scenario: 纯空白
- **WHEN** 查询为若干空格
- **THEN** 返回空列表

### Requirement: 结果条数有上限

单次检索请求的条数 SHALL 被限制在允许范围内，超出上限的请求按上限截断。

#### Scenario: 超上限被夹取
- **WHEN** 请求条数超过上限
- **THEN** 实际返回不超过上限条

### Requirement: 单条查询支持别名归并

按名称查询单条信息时，系统 SHALL 解析别名到同一个主条目，使同义写法返回相同结果。查询不存在的词 SHALL 明确返回未找到而不是报错。

#### Scenario: 别名归并
- **WHEN** 分别查询两个同义英文写法
- **THEN** 返回同一个主条目的信息

#### Scenario: 不存在的词
- **WHEN** 查询词库中不存在的词
- **THEN** 返回未找到标记，请求成功

#### Scenario: 空查询
- **WHEN** 名称为空
- **THEN** 返回未找到，不报错

### Requirement: 高频词大多有中文释义

系统 SHALL 让热度靠前的绝大多数词具备中文释义，使编辑器能在不联网的情况下显示常见 tag 的中文。

#### Scenario: 高频词覆盖
- **WHEN** 检查一组高频词的释义
- **THEN** 其中绝大多数具备中文

### Requirement: 词库规模可查询

系统 SHALL 提供词库条目总数，供界面显示加载规模。

#### Scenario: 查询规模
- **WHEN** 请求词库规模
- **THEN** 返回非零的条目数
