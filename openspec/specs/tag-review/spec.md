# tag-review Specification

## Purpose

定义以 Danbooru tags 堆砌为形态的字幕如何被识别、分块呈现，以及如何在单个 tag 粒度上编辑。这类字幕在数据集中占比过半，整行当作一句话处理会让所有校对操作失去粒度。

## Requirements

### Requirement: 按逗号块长度自动识别 tags 形态

系统 SHALL 在打开文件时自动判断是否为 tag 堆砌：按逗号切块后，若块数达到最少块数、且短块（不超过若干词）占比达到阈值，则判定为 tags。

判定 MUST NOT 依据句末标点，因为 tag 中可能含 `?`、`^ ^^`、`@ @` 等表情标记。

#### Scenario: tags 样例被识别
- **WHEN** 打开含 50 个短 tag 的文件
- **THEN** 判定为 tags 形态

#### Scenario: 散文样例不被识别
- **WHEN** 打开多段散文
- **THEN** 判定为非 tags 形态

#### Scenario: 含表情标记的 tags 仍被识别
- **WHEN** 文件中含 `?`、`^ ^^`、`@ @` 等标记的 tag
- **THEN** 仍判定为 tags

#### Scenario: 块数过少不识别
- **WHEN** 文件只有两三个逗号块
- **THEN** 判定为非 tags

### Requirement: 手动切换优先于自动识别

用户手动切换模式后，系统 SHALL 记住该选择，后续打开文件 MUST NOT 被自动识别覆盖。

在整段原文编辑模式下 SHALL 不进行 tag 分块，因为用户明确要看原文。

#### Scenario: 手动切换被保留
- **WHEN** 用户手动切到 tags 模式，随后打开下一个散文文件
- **THEN** 仍保持 tags 模式，不被自动改回

#### Scenario: 整段模式优先
- **WHEN** 用户进入整段原文编辑
- **THEN** 不做 tag 分块

### Requirement: 分块只按逗号切，不解析括号

tag 分块 SHALL 仅按逗号切分并去除两侧空白、丢弃空块。MUST NOT 按括号或权重语法解析，因为转义括号（如 `word \(note\)`）是单个 tag 的一部分，按括号解析会拆坏。

#### Scenario: 常规切分
- **WHEN** 文本为 `a, b, c`
- **THEN** 得到三个 tag

#### Scenario: 转义括号不被拆开
- **WHEN** 文本含 `word \(note\)`
- **THEN** 该串作为一个 tag 保留

#### Scenario: 连续逗号不产生空 tag
- **WHEN** 文本为 `a,,b`
- **THEN** 得到两个 tag，不含空项

### Requirement: 拼回使用统一分隔符

把 tag 数组拼回整行时 SHALL 统一使用逗号加单个空格连接，并忽略空项。

因此若原文件使用其他分隔样式（如逗号后无空格、连续逗号），保存后会被规整为统一形态。

#### Scenario: 标准拼回
- **WHEN** 数组为 `['a','b']`
- **THEN** 结果为 `a, b`

#### Scenario: 往返不改变标准输入
- **WHEN** 原文件分隔符已是标准形态
- **THEN** 分块后拼回与原内容一致

### Requirement: tag 形态不改变数据层

编辑 tag 时，系统 SHALL 把整行文本作为唯一数据，tag 数组 MUST 只是渲染时的视图。保存、撤销、版本历史、段落分隔符保真 MUST 复用既有的散文编辑路径。

#### Scenario: 保存走同一路径
- **WHEN** 在 tag 模式下删除一个 tag 并保存
- **THEN** 落盘内容为拼回后的整行文本，`.bak` 与历史行为与非 tag 模式一致

#### Scenario: 撤销可回到原状
- **WHEN** 在 tag 模式下做一次修改后撤销
- **THEN** 回到修改前的整行内容

### Requirement: 每个 tag 可独立删除

系统 SHALL 允许删除单个 tag，删除后其余 tag 顺序保持不变。

#### Scenario: 删除中间项
- **WHEN** 删除第 3 个 tag
- **THEN** 该 tag 消失，其余顺序不变

### Requirement: 选中后可前移、后移、置顶

系统 SHALL 支持把选中的 tag 移动到任意合法位置：前移一位、后移一位、移到首位。越界请求 MUST 不改变顺序；首项的「前移」与「置顶」、末项的「后移」SHALL 不可用。

移动 SHALL 是插入语义而非与相邻项交换，以便置顶后其余项相对顺序保持。

#### Scenario: 置顶
- **WHEN** 把第 5 个 tag 置顶
- **THEN** 它成为第 1 个，其余相对顺序不变

#### Scenario: 越界不变
- **WHEN** 试图把 tag 移到超出范围的索引
- **THEN** 顺序不变，不报错

#### Scenario: 边界按钮禁用
- **WHEN** 选中第一个 tag
- **THEN** 前移与置顶不可用

### Requirement: 追加新增 tag 到行尾

系统 SHALL 提供新增入口，把新 tag 追加到该行末尾。新增输入 SHALL 允许用中文查询英文候选。

#### Scenario: 追加到行尾
- **WHEN** 新增一个 tag
- **THEN** 它出现在该行最后一个位置

### Requirement: chip 挂词库中文释义，不做整行机翻

每个 tag SHALL 尝试从本地词库解析中文释义，命中则显示，未命中 SHALL 留空而非机翻。同义译名以分隔符并列时 SHALL 只显示第一个，完整列表放入悬浮提示。

#### Scenario: 命中显示中文
- **WHEN** tag 在词库中有中文
- **THEN** chip 显示中文释义

#### Scenario: 未命中原样留空
- **WHEN** tag 不在词库中
- **THEN** 不显示中文，不发起机翻请求

#### Scenario: 多译名只显示第一个
- **WHEN** 词库中文为多个同义译名并列
- **THEN** chip 只显示第一个，悬浮提示含完整列表

### Requirement: 中文查询要试多种键写法

查词库时 SHALL 依次尝试原文、小写、空格转下划线、去转义反斜杠等写法，取第一个命中。MUST NOT 只查原文，因为词库键为小写下划线而字幕用空格且可能大写。

#### Scenario: 空格转下划线命中
- **WHEN** tag 为 `Long Hair`，词库键为 `long_hair`
- **THEN** 命中并显示中文

#### Scenario: 转义括号去反斜杠命中
- **WHEN** tag 含 `\(` `\)` 转义
- **THEN** 去反斜杠后能命中词库

### Requirement: 机翻结果等于原文不算译文

若某 tag 的机翻结果与原文相同（专有名词原样返回），系统 MUST NOT 把它当中文释义显示。

#### Scenario: 专有名词不显示伪中文
- **WHEN** 机翻返回与原 tag 完全相同的字符串
- **THEN** 该 tag 不显示中文

### Requirement: 中文文本不写入用于定位的按钮文本

chip 的按钮文本 SHALL 保持为 tag 原文，中文 MUST 挂在独立的子元素上。因为定位与校验逻辑依赖按钮文本与 tag 原文一致。

#### Scenario: 定位校验不受中文影响
- **WHEN** chip 显示中文释义
- **THEN** 该按钮的文本内容仍为 tag 原文，替换与定位操作正常

### Requirement: 写入 DOM 的 tag 文本按纯文本处理

tag 原文来自字幕文件，属于不可信数据，写进页面时 MUST 以纯文本方式写入。

#### Scenario: 含标记的 tag 不被解析
- **WHEN** tag 中含尖括号等标记字符
- **THEN** 页面显示为字面文本，不被当作标记解析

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

### Requirement: tag 释义缓存不得缓存查询失败

tag 的机器翻译释义在会话内缓存，避免重复请求。缓存 MUST 区分两种“没有结果”：引擎正常工作且词库确实没有该 tag 时可以缓存；引擎不可用（显存不足、未配置凭据、网络失败）时 MUST NOT 缓存。

#### Scenario: 引擎失败后重试
- **WHEN** 某 tag 因引擎不可用没查到中文，用户改用另一引擎后再次补全
- **THEN** 该 tag 会被重新查询并得到释义

#### Scenario: 词库确实没有
- **WHEN** 引擎正常但词库未收录该 tag，且未开启机翻补全
- **THEN** 本次会话内不再重复查询该 tag
