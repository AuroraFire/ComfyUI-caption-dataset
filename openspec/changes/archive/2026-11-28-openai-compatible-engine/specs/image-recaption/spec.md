# image-recaption Delta — MODIFIED Requirements

## MODIFIED Requirements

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

### Requirement: 超时有硬上限

本地后端子进程执行与 API 后端请求 SHALL 各自有硬超时。超时后 SHALL 终止执行并返回明确的超时错误。

#### Scenario: 超时终止
- **WHEN** 子进程或 API 请求超过时间上限仍未结束
- **THEN** 执行被终止，请求返回明确的超时错误

## ADDED Requirements

### Requirement: 后端选择可配置

系统 SHALL 允许在设置中选择重新描述使用「本地模型」或「API」后端，选择持久化并在下次重写生效，MUST NOT 要求重启服务。配置缺失或取值非法时 SHALL 回退到本地模型。

#### Scenario: 切到 API
- **WHEN** 用户把重新描述后端切到 API 并发起重写
- **THEN** 请求发往已配置的接口，不加载本地模型

#### Scenario: 非法值回退
- **WHEN** 配置中的后端值无法识别
- **THEN** 使用本地模型执行重写
