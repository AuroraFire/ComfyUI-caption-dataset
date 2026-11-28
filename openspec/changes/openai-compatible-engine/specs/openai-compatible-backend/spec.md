# openai-compatible-backend Specification

## Purpose

定义通过 OpenAI Chat Completions 兼容协议使用外部模型服务的能力：一套共用的连接配置如何保存与保护，以及该服务作为翻译引擎、作为重新描述后端时对外承诺的行为。直连 OpenAI 与经兼容网关访问在行为上没有区别。

## ADDED Requirements

### Requirement: 连接配置由用户持久化提供

系统 SHALL 接受三个连接相关设置：接口地址（基础 URL）、API Key、用于翻译的模型名。三者持久化，改动 SHALL 在后续请求生效，MUST NOT 要求重启服务。

接口地址 SHALL 允许带或不带 `/v1` 结尾，两者指向同一服务时行为一致。模型名 MUST 作为原样字符串发给服务端，系统 MUST NOT 维护可选模型清单。

#### Scenario: 保存后立即生效
- **WHEN** 用户保存新的模型名后立即发起翻译
- **THEN** 请求发往新模型

#### Scenario: 接口地址带或不带 /v1
- **WHEN** 接口地址分别填 `https://host/v1` 与 `https://host`
- **THEN** 两种写法都能到达同一个 Chat Completions 端点

### Requirement: API Key 不得回显

读取配置的接口 MUST NOT 返回 API Key 的任何片段，只返回是否已配置与位数。写入时带 `*` 的值 MUST 被当作未填写，保留原值。

#### Scenario: 读取不泄露
- **WHEN** 客户端读取配置
- **THEN** 响应中不含 API Key 的任何子串

#### Scenario: 遮罩值不覆盖
- **WHEN** 提交的 API Key 含 `*`
- **THEN** 磁盘上的原 Key 不变

#### Scenario: 留空表示不改
- **WHEN** 提交时 API Key 为空
- **THEN** 磁盘上的原 Key 不变

### Requirement: 连接未配全时给出可读错误

选中 API 引擎或 API 重新描述后端，但接口地址、API Key 或对应模型名任一缺失时，系统 SHALL 返回指明缺哪一项的错误说明，MUST NOT 发出网络请求。

#### Scenario: 缺接口地址
- **WHEN** 接口地址为空时请求翻译
- **THEN** 每句返回「未配置接口地址」类错误，不发请求

#### Scenario: 重新描述缺视觉模型名
- **WHEN** 重新描述后端为 API 但未填重新描述模型名
- **THEN** 返回指明缺模型名的错误，不发起重写

### Requirement: 服务端错误转为可读说明

服务端返回非成功状态、响应不是合法 JSON、或内容结构不符时，系统 SHALL 返回可读的错误说明（含状态码或原因），MUST NOT 以堆栈或空内容冒充成功。

错误说明 MUST NOT 包含 API Key 或完整请求头。

#### Scenario: 鉴权失败
- **WHEN** 服务端返回 401
- **THEN** 返回提示鉴权失败的说明，译文为空并带错误标记

#### Scenario: 限流
- **WHEN** 服务端返回 429
- **THEN** 返回提示请求过于频繁的说明

#### Scenario: 网络不通
- **WHEN** 连接超时或无法建立
- **THEN** 返回可读的超时 / 连接失败说明

### Requirement: 翻译请求沿用批处理契约并共享缓存

API 引擎 SHALL 接受与其它引擎相同形状的输入（句子数组、语言方向、强制重翻标志），返回相同形状的结果。它 MUST 读写同一份句级缓存，单句失败 MUST NOT 中断整批。

译文 SHALL 只取回复中的纯文本内容，MUST NOT 包裹任何后处理改写。

#### Scenario: 与其它引擎互认缓存
- **WHEN** 某句已由百度或本地引擎译好并缓存，切到 API 引擎后请求翻译该句
- **THEN** 直接返回缓存译文，不发请求

#### Scenario: 回复含思考段
- **WHEN** 模型回复中带有思考段标记
- **THEN** 去掉思考段，只把正文作为译文

### Requirement: 重新描述可选用 API 后端并保持既有契约

重新描述 SHALL 允许在设置中选择「本地模型」或「API」后端，选择持久化、无需重启生效。非法值 SHALL 回退到本地模型。

API 后端 SHALL 把图片按与本地后端相同的长边上限缩放后随所选模式的提示词一起发送，MUST NOT 读取现有字幕，MUST NOT 写盘，结果仍以未保存草稿回填。

API 后端的输出 SHALL 经过与本地后端相同的后处理清洗链。

#### Scenario: 图片缩放一致
- **WHEN** 原图长边超过上限
- **THEN** 送入 API 的图片长边等于上限，与本地后端一致

#### Scenario: 输出仍被清洗
- **WHEN** API 模型输出以固定开场套话开头
- **THEN** 该短语被移除后再回填

#### Scenario: 磁盘不动
- **WHEN** API 重新描述成功返回
- **THEN** 目标字幕文件内容与触发前逐字节相同

#### Scenario: 回复为空
- **WHEN** 模型回复去掉思考段后为空
- **THEN** 返回「返回了空文本」类错误，编辑器内容不变

### Requirement: API 重新描述不占本机显存

使用 API 后端时，系统 MUST NOT 因重新描述而卸载本地翻译模型，MUST NOT 启动本地推理子进程。

#### Scenario: 本地翻译模型保持加载
- **WHEN** 本地翻译模型已加载，用户以 API 后端发起重新描述
- **THEN** 重写完成后本地翻译模型仍处于已加载状态

### Requirement: 界面按所选引擎与后端呈现配置项

界面 SHALL 只在选中 API 引擎时显示连接配置区，只在选中 API 重新描述后端时显示重新描述模型名输入框。未保存的连接配置改动在关闭设置弹窗时 SHALL 触发与其它未保存设置相同的丢失确认。

#### Scenario: 切到 API 显示配置
- **WHEN** 用户把翻译引擎切到 API
- **THEN** 连接配置区显示出来，本地模型状态区隐藏

#### Scenario: 改了模型名直接关窗
- **WHEN** 用户修改了模型名但未点保存，关闭设置弹窗
- **THEN** 弹出未保存改动确认，文案说明关闭后改动会丢失
