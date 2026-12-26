# add-model-setup 提案

## Why

编辑器开源后，使用者的显卡显存、模型偏好各不相同：默认的 Hy-MT3-7B 需要约 5.8 GB 空闲显存，4–6 GB 显存的用户用不上；即使换小模型，现有代码仍写死 5.8 GB 预检与 1 GiB 最小体积检查。本地重描述还不能在设置里改本地 GGUF 路径，模型权重也全靠手动下载。需要在不破坏显存安全的前提下提供低显存档预设、自定义本地 GGUF、一键断点续传下载与环境引导。

## What Changes

- 新增固定白名单模型目录 `model_catalog.py`：本地翻译（Hy-MT3-1.8B Q4_K_M 低显存档、Hy-MT3-7B Q4_K_M 质量档）、本地重描述（ToriiGate Q4_K_L+Q8 mmproj、Q5_K_L+BF16 mmproj）、相似度（WeMM-Embedding-Omni-0.9B 23 个必需文件），全部 pin commit revision 与 SHA256。
- 本地翻译 `LocalMT` 支持动态显存预检阈值（预设阈值 / 自定义文件大小估算 / `localmt_min_free_vram_gb` 手动覆盖或置 `0` 关闭），状态接口如实返回生效阈值；保存 `localmt_model` 校验为已存在的 `.gguf`。
- 本地重描述 `recaption.model_paths(cfg)` 支持配置 `recaption_model_path` / `recaption_mmproj_path`（环境变量仍最高优先），支持 `recaption_chat_handler`（`qwen35` 默认 / `mtmd` 实验性通用多模态 handler）；`envcheck` 与 `routes` 共用同一推导并适配小模型体积下限。
- 新增 `model_setup.py` 与 5 个 HTTP 接口：只读状态、后台下载（断点续传 + SHA256 校验 + 磁盘/锁预检）、取消、源连通性探测、相似度独立环境一键脚本；下载源支持 HuggingFace 与 hf-mirror 切换。
- 设置弹窗新增「模型准备」面板（位于「环境检查」上方）：多档预设下载与「设为当前」、自定义 GGUF 路径与显存阈值、相似度环境与 Ollama / `llama-cpp-python` 引导。

## Impact

- 新增 `model_catalog.py`、`model_setup.py`、`tests/test_model_setup.py`。
- 修改 `localmt.py`、`recaption.py`、`routes.py`、`envcheck.py`、`config.example.json`。
- 修改 `editor/index.html`、`editor/app-core.js`（挂载模型准备面板与设置回填）与 `src/editor/app-env.ts`（`npm run build` 生成 `editor/app-env.js`）。
- 不往 ComfyUI 主 `.venv` 自动 pip 安装；模型权重仍不入库；下载接口只认白名单条目，不接收任意 URL 或目标路径。
