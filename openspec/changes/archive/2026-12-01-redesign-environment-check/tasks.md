# Tasks

## 1. 状态模型与运行快照

- [x] 1.1 `envcheck.py` 删除 `unused`，每条输出 `status`、`enabled`、`runtime`；汇总只统计启用项。
- [x] 1.2 `LocalMT.quick_status()` 提供非阻塞、不探测显存的轻量状态，完整 `status()` 行为不变。
- [x] 1.3 `routes.api_env_check` 传入翻译子进程状态与执行锁快照，不启动模型。
- [x] 1.4 `tests/test_envcheck.py` 覆盖文件状态与启用状态独立组合、三种运行状态、汇总口径。

## 2. 目录定位

- [x] 2.1 从 `api_reveal` 抽出平台打开逻辑，新增 `POST /api/env/reveal`，只接受固定条目 ID。
- [x] 2.2 `tests/test_routes.py` 覆盖固定 ID 打开父目录、忽略附带路径、未知 ID 400、目录缺失 404、打开失败 500。

## 3. 前端重设计

- [x] 3.1 `app-env.js` 每条分行呈现文件检测、配置启用、运行状态与目录按钮；磁盘内容仍用 `textContent`。
- [x] 3.2 目录按钮调用 `/env/reveal`，进行中禁用、失败就地提示；不轮询。
- [x] 3.3 `index.html` 更新说明与汇总容器，`style.css` 增加配置/运行行样式并保持状态色克制。
- [x] 3.4 `tests/test_editor_frontend.js` 覆盖启用/停用与运行状态文案、目录按钮请求与失败、XSS 回归。

## 4. 文档与验证

- [x] 4.1 更新 `AGENTS.md` §5.25 与文件地图，删除 `unused` 旧不变量。
- [x] 4.2 全部前端文件 `node --check`，跑 `tests/run_all.py` 全量回归。
- [x] 4.3 `openspec validate redesign-environment-check --strict`。
- [x] 4.4 用隔离 Edge CDP 与本机 API 真机验证面板渲染、目录打开、失败清屏、重复进入刷新，以及翻译模型加载与空闲卸载。
- [x] 4.5 最终 Python 改动重启后，验证本地/API 重新描述与工作流的实际任务归属。

## 5. 最终验收记录（2026-12-01）

- [x] 5.1 重启后的 `GET /api/env/check` 返回新契约，四项均为文件正常，无 `unused`；配置为本地翻译/本地重新描述停用，工作流模板启用。
- [x] 5.2 真浏览器验证 4 行渲染、目录打开 HTTP 200、重复进入两次检查、失败清空旧结果、XSS 文本渲染；无编辑器异常，目录按钮为 102×31。
- [x] 5.3 临时数据集 + 本机假 API/假 ComfyUI 完成 12/12 任务归属断言：本地重写、运行中切配置、API 重写、工作流加工、共享锁 409、结束清空；没有外部计费请求，也没有真实数据集写入。
- [x] 5.4 重启后翻译模型加载成功（`enabled=false` + `已加载，120 秒后卸载`），显式卸载后回到 `按需运行`；未模拟 120 秒自然超时，自然卸载此前已真机验证。
- [x] 5.5 全量回归 15/15、前端语法、OpenSpec 严格校验与 `git diff --check` 通过；配置恢复，临时产物清理。

## 6. 额外检查

- [x] 6.1 重启后的只读接口忽略任意 `path` 参数，未知目录条目 ID 返回 400。
- [x] 6.2 真实数据集未新增验收文件，配置字节恢复，验收浏览器与临时工作区已清理。
- [x] 6.3 `openspec validate --all --strict` 仍有一个**与本次无关**的既存失败：`fix-translation-error-state` 的两个 MODIFIED requirement 缺少基线场景。该 change 不在本次工作区改动中，未代为修改；本 change 与基线 `environment-check` 单独严格校验均通过。
