# image-recaption Specification Delta

## ADDED Requirements

### Requirement: 本地重描述支持自定义模型路径与多模态 handler

本地重描述 SHALL 支持在配置中指定 `recaption_model_path` 与 `recaption_mmproj_path`（非空时必须是已存在的 `.gguf` 绝对路径，否则返回 400 且不半保存其他字段）。路径优先级为环境变量 `RECAPTION_MODEL` / `RECAPTION_MMPROJ` 高于配置高于默认 `models/LLM/` 约定名；环境检查与推理子进程 MUST 使用同一路径推导。

`recaption_chat_handler` SHALL 支持 `qwen35`（默认，ToriiGate 原路径）与 `mtmd`（实验性通用 `MTMDChatHandler`）。当前 `llama-cpp-python` 无 `MTMDChatHandler` 时 SHALL 给出明确错误，MUST NOT 回退到不匹配架构的 handler。

#### Scenario: 自定义重描述路径生效
- **WHEN** 保存已存在的自定义 `.gguf` 模型与 mmproj 路径后触发本地重描述
- **THEN** 推理子进程与环境检查均使用这两个路径

#### Scenario: 非 ToriiGate 模型提示实验性
- **WHEN** 用户在模型准备面板选择 `mtmd` handler
- **THEN** 界面提示非 ToriiGate 模型为实验性支持，清洗链仍为 ToriiGate 调校
