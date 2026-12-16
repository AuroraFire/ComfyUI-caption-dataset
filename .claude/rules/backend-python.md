---
paths:
  - "/*.py"
  - "requirements.txt"
---

# Python 后端规则

适用：包根 Python 与依赖清单。架构背景见 [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md)，运行时契约见 [docs/RUNTIME.md](../../docs/RUNTIME.md)，数据集写法见 [docs/DATASET-STORAGE.md](../../docs/DATASET-STORAGE.md)。

## 边界与依赖

- `routes.py` 是 HTTP 适配与编排层：解析请求、路径/白名单校验、调用领域模块、把领域异常映射成 HTTP。领域逻辑放进 `captionstore.py`、`datasets.py`、`history.py`、`reviewed.py`、`recaption.py`、`translate.py` 等模块。
- 领域模块不 import `aiohttp`，不读 `routes` 全局；需要缓存/配置时作为参数传入（如 `captionstore.caption_envelope(text, cache)`）。
- 实现模块留在包根，不搬进子包。`comfy_client.py` 绝不 import ComfyUI 模块；只通过 HTTP 调本机 ComfyUI。
- 不随意新增依赖。确有必需才改 `requirements.txt`，并说明缺库时的行为。可选能力缺库要返回清楚错误，不静默降级到危险操作（例如缺 `send2trash` 绝不能改成 `os.remove`）。
- 保持 `outputs`/接口形状与调用方契约；不要为单个调用方改动共享方法的返回值形状或加未读参数。

## 配置与 HTTP 契约

- `POST /api/config` 按“字段是否出现”决定是否修改；只提交一个字段时必须不碰其他字段（如单独切 `translate_engine`、`comfy_wash_workflow`）。非法值沿用原值。
- 会提前 `return 400` 的校验（模板路径、工作流选择、回环地址等）放在所有字段写入之前，避免用户填了 Key/凭据却因前面的坏路径整批丢失。`root` 分支现在先于模板校验保存，改动时不要扩大这种半保存风险。
- 凭据永不回显片段：`GET /api/config` 只返回布尔/长度；前端输入框留空表示不改；后端再次拒绝带 `*` 的值。百度凭据在 `runtime/baidu_config.json`，API Key 在 `runtime/openai_config.json`，两者分开。API Key 读写只经 `openai_client.load_api_key/save_api_key`，路径每次从 `RUNTIME_DIR` 现算，不设模块级常量。
- 新增/修改路由必须登记到 `routes.py` 的 `ROUTES` 列表；aiohttp 路由 import 时注册，改完必须重启 ComfyUI 才生效。
- 文件写入用临时文件 + `os.replace` 原子替换；错误转成领域异常/HTTP 文案，不能让批量接口因单条失败中断整批（除非是安全预检，如快照失败）。

## 子进程与模型代码

- 本地推理/相似度的子进程协议细节见 [.claude/rules/model-runtime.md](model-runtime.md) 与 `docs/RUNTIME.md`：不要把协议与日志混在 stdout；Windows 父子管道显式 `encoding="utf-8"`。
- `recaption.py` / `localmt_worker.py` / `similarity_worker.py` 以 `python -I` 启动；需要 import 同目录模块时手动把自身目录加入 `sys.path`。
- 路径知识集中：备份/历史路径只在 `history.py`，内置工作流路径只在 `comfy_client.BUILTIN_WORKFLOWS`，重新描述模型路径只在 `recaption.model_paths()`，运行时目录常量在 `routes.py` 顶部。不要复制裸文件名或路径拼接。

## 风格与验证

- 改动尽量小且直接；优先复用已有辅助函数与模块。匹配所在文件现有中文注释与写法，少写复述代码的注释。
- 模块级 import；可选依赖/延迟 import 沿用现有模式。不要添加无实际失败场景的防御分支。
- 改了任何 Python 文件：跑 `tests/run_all.py`（见 [.claude/rules/testing.md](testing.md)），提醒用户重启 ComfyUI，涉及接口再用真实浏览器/curl 验证。行为契约变了同步更新 `openspec/specs/` 或开 change。
