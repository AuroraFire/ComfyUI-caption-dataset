# local-mt-translation Specification Delta

## MODIFIED Requirements

### Requirement: 显存不足时优雅失败

模型加载因显存不足失败时，系统 SHALL 返回可读提示，引导用户先在 ComfyUI 中卸载模型、选择低显存模型或改用其他引擎，MUST NOT 以未处理异常或堆栈形式呈现。

系统 SHALL 支持按当前所选模型动态计算加载前的最小空闲显存阈值：内置预设使用目录指定阈值；用户自定义 `.gguf` 可按文件大小估算；用户可通过 `localmt_min_free_vram_gb` 显式覆盖（合法范围 `0` 表示跳过预检，或 `1.0`–`24.0` GB）。阈值或模型路径改变时 MUST 先卸载旧 worker 再按新配置启动，状态接口 SHALL 返回当前实际生效的阈值。

#### Scenario: 加载 OOM
- **WHEN** 加载模型时显存不足
- **THEN** 返回结构化可读错误并提示卸载出图模型或换小模型/其他引擎

#### Scenario: 小模型使用低显存阈值
- **WHEN** 选择内置 Hy-MT3-1.8B 预设且当前空闲显存 3.5 GB
- **THEN** 预检阈值按该预设的 3.0 GB 判定，允许加载而不再被 5.8 GB 硬编码拦截

#### Scenario: 用户手动关闭预检
- **WHEN** 配置 `localmt_min_free_vram_gb` 为 `0`
- **THEN** 父子进程跳过空闲显存预检直接尝试加载，若 OOM 仍返回可读错误
