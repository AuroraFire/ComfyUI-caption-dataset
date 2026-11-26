# dataset-browsing Specification

## Purpose

定义编辑器如何把一个数据集目录呈现为「图 + 字幕」的清单，以及在这个清单上做的搜索与缩略图预览。这是用户打开编辑器后看到的第一层，所有后续编辑都建立在它的配对结果上。

## Requirements

### Requirement: 图片与字幕按 stem 配对

系统 SHALL 把数据集目录下每个图片文件的 stem 与其同名 `.txt` 视为一对，配对结果按 `(stem 长度, stem)` 排序，使 `1`、`2`、`10` 按自然序号排列而不是字典序。

系统 SHALL 只把扩展名在允许集合内的文件当作图片；非文件条目（子目录）MUST 被忽略。

#### Scenario: 常规目录
- **WHEN** 目录内含 `001.png` + `001.txt`、`002.jpg` 无字幕
- **THEN** 返回两个条目，`001` 标记已标注，`002` 标记待标注

#### Scenario: 自然排序
- **WHEN** 目录内含 `1.png`、`2.png`、`10.png`
- **THEN** 清单顺序为 `1`、`2`、`10`

#### Scenario: 子目录被忽略
- **WHEN** 目录内含一个名为 `sub` 的子目录
- **THEN** 清单中不出现 `sub` 条目

### Requirement: 「已标注」的判定有实际内容门槛

条目 SHALL 在对应 `.txt` 存在且大小大于 2 字节时标记为已标注。空文件与只有换行/空白的文件 MUST 视为待标注。

#### Scenario: 空文件不算已标注
- **WHEN** `003.txt` 存在但内容为零字节
- **THEN** `003` 被标记为待标注

#### Scenario: 只有空白不算已标注
- **WHEN** `004.txt` 内容为单个换行
- **THEN** `004` 被标记为待标注

### Requirement: 清单附带统计

响应 SHALL 包含总数、已标注数、待标注数三项统计，且三项之和与条目数一致。

#### Scenario: 统计自洽
- **WHEN** 目录内 3 张图、1 张有实内容字幕
- **THEN** 统计返回 total=3、captioned=1、pending=2

### Requirement: 清单区分「被人工改写过」

条目 SHALL 在存在同名 `.txt.bak` 时标记 `backed_up`。该标记表示磁盘上曾发生覆盖，MUST NOT 用来表示当前会话是否有未保存改动。

#### Scenario: 有 .bak 即标记
- **WHEN** `005.txt.bak` 存在
- **THEN** `005` 的 `backed_up` 为 true

#### Scenario: 初次列出不含临时产物
- **WHEN** 目录内只有图片、字幕和 `.bak`
- **THEN** 清单不把 `.bak` 或 `.tmp` 当作独立条目

### Requirement: 以文搜图按词首匹配英文

英文查询 SHALL 按词首匹配字幕正文：查询 `tail` 命中 `tail` / `tails` / `tail_raised`，但 MUST NOT 命中 `retail` / `detail` / `research`。含空格的短语查询 MUST 退化为忽略大小写的子串匹配。

#### Scenario: 词首命中
- **WHEN** 查询 `tail`，字幕含 `her tail curls`
- **THEN** 该图出现在结果中

#### Scenario: 词中不算命中
- **WHEN** 查询 `tail`，字幕仅含 `detail` 与 `retail`
- **THEN** 该图不出现在结果中

#### Scenario: 短语退化为子串
- **WHEN** 查询含空格的英文短语
- **THEN** 按整串忽略大小写子串匹配

### Requirement: 查询同时匹配编号

搜索框 SHALL 同时支持按编号找图：查询串作为子串出现在 stem 中时该图命中，无需字幕内容匹配。

#### Scenario: 编号命中
- **WHEN** 查询 `017`，存在 `017.png`
- **THEN** 该图命中，即使其字幕不含 `017`

### Requirement: 中文查询走缓存反查与机翻两条路取并集

查询含中日韩字符时，系统 SHALL 合并两条来源：① 在译文缓存中反查命中该中文的句子；② 先把查询机翻成英文再按英文规则搜索原文。两者取并集。

凭据不可用或翻译失败时，系统 MUST 只走缓存反查并继续返回结果，MUST NOT 返回 5xx。

#### Scenario: 机翻扩展召回
- **WHEN** 查询中文「尾巴」，凭据可用且机翻得 `tail`，某图字幕含 `tail` 但从未翻译过
- **THEN** 该图仍出现在结果中

#### Scenario: 无凭据不报错
- **WHEN** 查询中文，但未配置翻译凭据
- **THEN** 返回 200，结果仅来自缓存反查，并在响应中说明凭据缺失

### Requirement: 空查询返回空结果

查询串为空或纯空白时，系统 SHALL 返回空结果集，并仍报告扫描的文件总数。

#### Scenario: 空查询
- **WHEN** `q` 为空
- **THEN** 返回空条目列表，`scanned` 为当前文件数

### Requirement: 缩略图按需生成并缓存

缩略图接口 SHALL 接收目标宽度，把宽度限制在 32–512 之间。系统 SHALL 保持原图宽高比，MUST NOT 把小图放大，并把生成结果缓存到磁盘；同一源图 + 同一宽度再次请求时 SHALL 命中缓存而不重新编码。

源图发生变化后，系统 SHALL 生成新的缓存而不是复用旧文件。

#### Scenario: 宽度夹取
- **WHEN** 请求宽度 9999
- **THEN** 实际使用 512

#### Scenario: 小图不放大
- **WHEN** 源图宽度小于请求宽度
- **THEN** 输出保持源图宽度，不放大

#### Scenario: 二次请求命中缓存
- **WHEN** 同一图、同一宽度连续请求两次
- **THEN** 第二次不重新编码，直接返回缓存文件

#### Scenario: 缓存不逃出缓存目录
- **WHEN** stem 含路径分隔符或特殊字符
- **THEN** 缓存文件名被消毒，写入位置仍在缩略图缓存目录内

### Requirement: 缩略图请求的参数校验

缺少 stem 时 MUST 返回 400；图片不存在时 MUST 返回 404。宽度参数无法解析为整数时 SHALL 回退到默认宽度而不是报错。

#### Scenario: 缺 stem
- **WHEN** 请求未带 stem
- **THEN** 返回 400

#### Scenario: 图不存在
- **WHEN** stem 在目录内没有对应图片
- **THEN** 返回 404

#### Scenario: 非法宽度回退
- **WHEN** `w=abc`
- **THEN** 使用默认宽度 96，请求成功
