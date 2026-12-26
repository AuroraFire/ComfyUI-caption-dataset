# image-recaption Specification

## Purpose

定义在编辑器内对当前图触发一次散文重新描述、把结果作为未保存草稿回填、以及保证每次调用后推理资源完全释放。这个能力的核心约束是「只读当前图、不写盘」，任何情况下都不能因为一次重写覆盖真实字幕。

## Requirements

### Requirement: 重写只读当前图，不写盘

重写请求 SHALL 只使用当前图的视觉内容生成新文本，MUST NOT 读取或依赖现有字幕，MUST NOT 直接写入任何字幕文件。

结果 SHALL 以未保存草稿的形式返回给编辑器，磁盘内容在用户主动保存前保持不变。

#### Scenario: 磁盘不动
- **WHEN** 触发重写并成功返回
- **THEN** 目标 `.txt` 内容与触发前逐字节相同

#### Scenario: 不参考旧字幕
- **WHEN** 对一张有 tag 字幕的图触发重写
- **THEN** 输出仅由视觉内容与所选提示词决定，旧 tag 不参与

#### Scenario: 保存才落盘
- **WHEN** 用户在草稿上点保存
- **THEN** 走既有保存路径写盘，`.bak` 与历史行为不变

### Requirement: 两种提示词模式

系统 SHALL 支持「人物」与「画风」两种提示词模式，由请求指定。非法模式值 MUST 返回 400。

人物模式 SHALL 要求只描述外观特征、不点名物种或角色；画风模式 SHALL 要求点名物种或生物类型。

#### Scenario: 人物模式
- **WHEN** 以人物模式重写
- **THEN** 输出不含具体物种名或角色名

#### Scenario: 画风模式
- **WHEN** 以画风模式重写
- **THEN** 输出包含物种或生物类型描述

#### Scenario: 非法模式
- **WHEN** 请求中的模式值不在允许集合内
- **THEN** 返回 400，不启动推理

### Requirement: 图片按目录枚举定位

重写 SHALL 先枚举数据集目录、按 stem 找回真实图片文件名，再拼出绝对路径，MUST NOT 直接使用请求中提供的文件名。

stem 在目录中没有对应图片时 MUST 返回未找到。

#### Scenario: 正常定位
- **WHEN** stem 在目录中存在对应图片
- **THEN** 对该图片执行重写

#### Scenario: 图片不存在
- **WHEN** stem 在目录中没有对应图片
- **THEN** 返回未找到，不启动子进程

### Requirement: 重写串行执行，同时只允许一次

同一时刻 SHALL 只允许一次重写在进行。已有一次在运行时，新的请求 MUST 立即返回冲突状态并提示稍候，MUST NOT 排队等待或并发启动第二个。

#### Scenario: 并发被拒
- **WHEN** 一次重写尚未结束，又发起一次
- **THEN** 第二个请求返回冲突，提示已有一次在运行

#### Scenario: 结束后可再次发起
- **WHEN** 前一次重写已结束
- **THEN** 新的请求可正常开始

### Requirement: 推理在工作线程中执行，不阻塞服务

重写 SHALL 在事件循环之外的工作线程中执行，使服务在推理期间仍能响应其他请求。

#### Scenario: 推理期间服务可响应
- **WHEN** 一次重写正在运行
- **THEN** 其他接口仍能正常返回

### Requirement: 每次调用都是全新子进程，结束后资源归还

使用本地模型后端时，每次重写 SHALL 使用独立的一次性子进程，MUST NOT 跨请求复用进程或缓存模型权重。子进程退出时 SHALL 已归还推理占用的内存与显存。

使用 API 后端时系统 MUST NOT 启动本地推理子进程，也 MUST NOT 为重写卸载本地翻译模型。

#### Scenario: 跑完即释放
- **WHEN** 一次本地后端重写结束
- **THEN** 推理进程已退出，其占用的资源已归还

#### Scenario: 不跨请求复用
- **WHEN** 连续两次本地后端重写
- **THEN** 使用两个不同的子进程

#### Scenario: API 后端不动本地模型
- **WHEN** 本地翻译模型已加载时以 API 后端重写
- **THEN** 重写结束后本地翻译模型仍在加载状态

### Requirement: 结果通过临时文件传递，不解析标准输出

子进程 SHALL 把生成的文本写入指定的临时输出文件，标准输出与标准错误 SHALL 只作为日志捕获。

系统 MUST NOT 把子进程的标准输出当作结果读取。

#### Scenario: 日志混入不影响结果
- **WHEN** 子进程向标准输出写入了加载日志，同时向临时文件写入正文
- **THEN** 返回给编辑器的文本是临时文件内容，不含日志

#### Scenario: 临时文件被清理
- **WHEN** 一次重写完成
- **THEN** 临时输出文件被删除

### Requirement: 超时有硬上限

本地后端子进程执行与 API 后端请求 SHALL 各自有硬超时。超时后 SHALL 终止执行并返回明确的超时错误。

#### Scenario: 超时终止
- **WHEN** 子进程或 API 请求超过时间上限仍未结束
- **THEN** 执行被终止，请求返回明确的超时错误

### Requirement: 失败返回错误而非崩溃

子进程非零退出、输出为空、服务端报错或抛出异常时，系统 SHALL 返回带说明的错误信息，MUST NOT 返回 5xx 崩溃或空内容冒充成功。

本地后端显存不足时 SHALL 返回一句可读提示，引导用户先在 ComfyUI 中卸载模型或改用 API 后端。

#### Scenario: 子进程失败
- **WHEN** 子进程以非零状态退出
- **THEN** 返回错误信息，编辑器状态不变

#### Scenario: 显存不足
- **WHEN** 本地后端推理因显存不足失败
- **THEN** 返回可读的显存不足提示，而不是原始堆栈

#### Scenario: API 请求失败
- **WHEN** API 后端请求返回错误状态或超时
- **THEN** 返回带原因的错误信息，编辑器状态不变

### Requirement: 图片按长边缩放后再送入模型

重写 SHALL 先把图片长边压到与画布工作流一致的像素数，再编码送入模型，使单张交互版与批量版输出端到端一致。

#### Scenario: 大图被压到上限
- **WHEN** 原图长边超过上限
- **THEN** 送入模型的图长边等于上限

#### Scenario: 小图保持原尺寸
- **WHEN** 原图长边未超过上限
- **THEN** 不放大

### Requirement: 输出经过后处理清洗

模型输出 SHALL 经过确定性后处理：去掉固定的开场套话、把泄漏的物种名或角色名改写为外观描述、为缺少主语的判断句补上主语。

后处理 MUST NOT 作用于疑问句的补主语规则。

#### Scenario: 开场套话被去掉
- **WHEN** 输出以固定开场短语开头
- **THEN** 该短语被移除

#### Scenario: 命名泄漏被改写
- **WHEN** 输出中出现具体角色或物种名
- **THEN** 被改写为对应的外观描述

#### Scenario: 补主语
- **WHEN** 某句为无主语的系动词句
- **THEN** 补上主语

#### Scenario: 疑问句不补
- **WHEN** 某句是疑问句
- **THEN** 不做补主语改写

### Requirement: 草稿回填为散文视图

回填时系统 SHALL 用与读取路径相同的切句逻辑拆分结果，保留分隔符，替换句子、分隔符与译文三个集合，使撤销、脏标记与保存全部复用既有机制。

回填后 MUST 强制退出 tag 模式并清除手动模式标记，因为散文不是 tags。

#### Scenario: 回填后可撤销
- **WHEN** 重写结果回填成功
- **THEN** 编辑器显示为散文草稿、脏标记亮起、撤销可用

#### Scenario: 撤销恢复原状
- **WHEN** 回填后立即撤销
- **THEN** 回到重写前的 tag 原文

#### Scenario: 段落结构保真
- **WHEN** 结果为多段散文
- **THEN** 分隔符按切句结果保存，保存后可逐字节还原

### Requirement: 提示词可个性化覆盖

系统 SHALL 允许用户覆盖默认提示词，覆盖内容与默认值分开存放，缺键或空串时 SHALL 回退到默认。

覆盖改动 SHALL 在下一次重写时生效，MUST NOT 要求重启服务。

#### Scenario: 未覆盖时用默认
- **WHEN** 没有覆盖文件
- **THEN** 使用默认提示词

#### Scenario: 覆盖生效
- **WHEN** 用户修改某段提示词并重写
- **THEN** 使用覆盖后的内容

#### Scenario: 清空即恢复默认
- **WHEN** 用户把某段覆盖内容清空并保存
- **THEN** 该段恢复使用默认提示词

#### Scenario: 损坏文件回退默认
- **WHEN** 覆盖文件不可解析
- **THEN** 全部回退默认，重写仍可执行

#### Scenario: 改完不需重启
- **WHEN** 用户保存新的提示词覆盖后立即发起重写
- **THEN** 新提示词已生效

### Requirement: 写入页面的模型输出按纯文本处理

模型输出属于不可信数据，写入页面前 SHALL 转义为纯文本。

#### Scenario: 含标记的输出
- **WHEN** 模型输出中含标记字符
- **THEN** 页面显示为字面文本

### Requirement: 界面在推理期间给出进行中状态

界面 SHALL 在请求进行期间禁用触发按钮并显示进行中指示，结束后恢复。

#### Scenario: 进行中禁用
- **WHEN** 重写请求进行中
- **THEN** 按钮不可再次点击，界面显示进行中

#### Scenario: 结束后恢复
- **WHEN** 请求结束（成功或失败）
- **THEN** 按钮恢复可用

### Requirement: 后端选择可配置

系统 SHALL 允许在设置中选择重新描述使用「本地模型」或「API」后端，选择持久化并在下次重写生效，MUST NOT 要求重启服务。配置缺失或取值非法时 SHALL 回退到本地模型。

#### Scenario: 切到 API
- **WHEN** 用户把重新描述后端切到 API 并发起重写
- **THEN** 请求发往已配置的接口，不加载本地模型

#### Scenario: 非法值回退
- **WHEN** 配置中的后端值无法识别
- **THEN** 使用本地模型执行重写

### Requirement: 本地重描述支持自定义模型路径与多模态 handler

本地重描述 SHALL 支持在配置中指定 `recaption_model_path` 与 `recaption_mmproj_path`（非空时必须是已存在的 `.gguf` 绝对路径，否则返回 400 且不半保存其他字段）。路径优先级为环境变量 `RECAPTION_MODEL` / `RECAPTION_MMPROJ` 高于配置高于默认 `models/LLM/` 约定名；环境检查与推理子进程 MUST 使用同一路径推导。

`recaption_chat_handler` SHALL 支持 `qwen35`（默认，ToriiGate 原路径）与 `mtmd`（实验性通用 `MTMDChatHandler`）。当前 `llama-cpp-python` 无 `MTMDChatHandler` 时 SHALL 给出明确错误，MUST NOT 回退到不匹配架构的 handler。

#### Scenario: 自定义重描述路径生效
- **WHEN** 保存已存在的自定义 `.gguf` 模型与 mmproj 路径后触发本地重描述
- **THEN** 推理子进程与环境检查均使用这两个路径

#### Scenario: 非 ToriiGate 模型提示实验性
- **WHEN** 用户在模型准备面板选择 `mtmd` handler
- **THEN** 界面提示非 ToriiGate 模型为实验性支持，清洗链仍为 ToriiGate 调校
