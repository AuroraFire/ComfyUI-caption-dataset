# Tasks

## 1. 模型目录与下载引擎
- [x] 1.1 新建 `model_catalog.py`（5 个预设、固定 commit、文件 size+sha256 与元数据）
- [x] 1.2 新建 `model_setup.py`（断点续传、SHA256、磁盘/冲突保护、进度状态、相似度暂存目录就位、独立环境脚本运行器）

## 2. 动态显存阈值与自定义模型支持
- [x] 2.1 `localmt.py` 支持 `min_free_vram_gb` 参数并在父子进程预检与状态接口中一致生效
- [x] 2.2 `recaption.py` 支持 `model_paths(cfg)`、`MTMDChatHandler` 与本地子进程环境变量传参
- [x] 2.3 `envcheck.py` 支持按传入模型路径检查与可调最小体积阈值，修复指引随当前模型显示

## 3. 配置与 HTTP 路由
- [x] 3.1 `POST /api/config` 增加 `download_source`、`localmt_min_free_vram_gb`、`recaption_model_path`、`recaption_mmproj_path`、`recaption_chat_handler` 的前置校验与保存，`GET /api/config` 回传公开值
- [x] 3.2 新增 `/api/setup/status`、`/api/setup/download`、`/api/setup/cancel`、`/api/setup/probe-source`、`/api/setup/similarity-env` 并登记 `ROUTES`
- [x] 3.3 `_get_localmt()`、`_env_paths()`、`api_env_check`、`_run_recaption_subprocess` 接入新模型配置

## 4. 前端模型准备面板
- [x] 4.1 `editor/index.html` 增加「模型准备」导航与面板容器、自定义路径与引导区骨架
- [x] 4.2 `src/editor/app-env.ts` 实现预设卡片、进度/取消、源切换、自定义路径应用、相似度环境与 Ollama/llama-cpp 引导，更新导出面基线并 `npm run build`
- [x] 4.3 本地模型缺失/显存不足错误提示处给「去准备模型」入口

## 5. 测试、文档与归档
- [x] 5.1 新增 `tests/test_model_setup.py` 覆盖目录、阈值、路径优先级、续传/哈希/冲突/取消/注入拒绝、只读状态零外网
- [x] 5.2 补充 `tests/test_editor_frontend.js`、`config.example.json`、`README.md`、`docs/RUNTIME.md` 与模型规则
- [x] 5.3 `openspec validate add-model-setup` 通过、全套测试全绿后归档并推送到 GitHub
