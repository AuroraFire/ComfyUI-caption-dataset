# Tasks

## 1. 模型路径推导收敛（`recaption.py`）

- [x] 1.1 新增 `recaption.model_paths() -> tuple[str, str]`，把「环境变量 `RECAPTION_MODEL` / `RECAPTION_MMPROJ` 优先，否则 `_models_dir()` 下 `ToriiGate-0.5_Q5_K_L.gguf` 与 `mmproj_BF16.gguf`」这段推导从 `_caption_local()` 抽出来；`_caption_local()` 改为调用它，行为不变。验证：`tests/test_recaption.py` 新增断言——环境变量齐全时返回它们、全缺时返回 `models/LLM/` 下两个约定名、只设一个时另一个回退默认。
- [x] 1.2 跑 `.venv/Scripts/python.exe -I tests/test_recaption.py`，确认既有 dry-run 与打桩用例全绿（抽取没有改变子进程行为）。

## 2. 检查内核（`envcheck.py`）

- [x] 2.0 **（实施中发现的既有 bug，任务清单外新增）** 修 `comfy_client.resolve_slots()`：它原先用 `except ComfyError: 回退 PreviewImage`，把「多个保存节点」的歧义错误一起吞掉，用户看到「找不到输出节点（期望类型：PreviewImage）」——与事实相反，违反 `openspec/specs/comfy-workflow-invocation/spec.md:57` 的 MUST（同类多个必须拒绝并说明歧义）。改成先数个数再决定回退。验证：`tests/test_comfy_client.py` 新增两条回归断言（两个 SaveImage 报歧义且列出 `#9`/`#18`；只有 PreviewImage 时回退仍有效）。
- [x] 2.1 新建 `envcheck.py`：定义 `run_check(cfg, *, runtime_dir, plugin_dir)` 与内部条目构造函数；返回 `{"groups": [{id,name,items}], "summary": {ok,warn,fail,unused,total,healthy}}`。**每项自带 try/except，异常转成该项 `fail`，函数整体不抛。** 验证：`tests/test_envcheck.py` 里塞一个会抛异常的假检查，断言结果仍完整且该项为 fail。
- [x] 2.2 实现模型检查（本地翻译模型、ToriiGate 权重、mmproj）：存在性 → 可读 → GGUF 魔数（前 4 字节 `GGUF`）→ 体积区间。体积低于阈值只报 `warn`；魔数不符报 `fail`。阈值集中成一个常量字典。验证：临时目录里造 4 种文件（缺失 / 非 GGUF / GGUF 但极小 / 正常），断言四种状态。
- [x] 2.3 实现工作流模板检查：调 `comfy_client.load_template()` 与 `resolve_slots()`，把 `ComfyError` 的 message 放进 `fix`、`detail` 用短结论；配置了路径但文件不存在时必须 `fail`，不许退回内置模板。验证：四种情形各一条断言（内置正常 / 自定义缺失 / 画布存档 / 缺输出节点），画布存档与根因文案要与 `comfy_client` 现有文案一致。
- [x] 2.4 实现 `unused` 判定：读 `cfg.translate_engine` / `cfg.recaption_backend` / `cfg.comfy_wash_template`（经 `routes` 的同一套归一化规则，用 `VALID_ENGINES` 等常量），未启用且文件缺失 → `unused`，且不计入 `summary` 的问题数。验证：同一份磁盘状态在「引擎=baidu」与「引擎=local」下分别得到 `unused` 与 `fail`。
- [x] 2.5 写 `tests/test_envcheck.py` 收口 2.1–2.4（含 2.1 的异常隔离用例），用 `check(name, cond, detail)` 中文断言名；全部路径走 `tempfile` 临时目录，不碰真实 `models/LLM/`。

## 3. HTTP 接口（`routes.py`）

- [x] 3.1 新增 `api_env_check`：`GET /caption-editor/api/env/check`，无参数接收，内部 `_load_config()` 后调 `envcheck.run_check`，路径由 `_localmt_model()` / `_comfy_wash_template()` 推导。验证：`tests/test_routes.py` 断言——请求里附带的 `root` / `path` / `template` 参数被完全忽略（对比带与不带参数的结果相同），且响应 JSON 只含 `groups` / `summary`。
- [x] 3.2 把路由登记进 `ROUTES`（放在配置相关条目附近，注释说明「只读、无参数」）。验证：`curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8188/caption-editor/api/env/check` 返回 200（需重启 ComfyUI 后验；本会话在 5.2 真机验收时一并无头验证）。
- [x] 3.3 `tests/test_routes.py` 补一条「检查失败不影响保存配置」的断言：让检查返回含 `fail` 的结果后调 `api_save_config`，保存仍成功（对应规格里「检查结论不阻断任何既有功能」）。

## 4. 前端面板（`editor/`）

- [x] 4.1 `index.html` 左栏新增 `状态` 分组与 `环境检查` 项（`data-tab="env"`，带 `settings-nav-dot` 角标与 `id="navDotEnv"`）；右栏新增 `data-panel="env"` 面板，含汇总行、条目容器、`重新检查` 按钮（`id="btnEnvRecheck"`）。验证：`node tests/check_globals.js` 不报错，面板可被 `selectSettingsTab('env')` 切到。
- [x] 4.2 新建 `editor/app-env.js`：`renderEnvReport(data)` 按 `groups` 渲染（所有条目都渲染，含 `unused`）、`refreshEnvCheck()` 调 `/env/check` 并在进行中禁用按钮、失败时在面板内显示可读错误而不是抛出。磁盘内容一律 `textContent`。验证：`node --check editor/app-env.js`；`tests/test_editor_frontend.js` 新增用例——给定假 report 断言渲染条目数、状态类名与 `unused` 项存在。
- [x] 4.3 在 `tests/script_order.js` 的 `SCRIPTS` 里登记 `app-env.js`（放 `app-images.js` 之后、`app-core.js` 之前），并在 `index.html` 以相同顺序引入。验证：`node tests/check_globals.js` 与 `node tests/test_editor_frontend.js` 都通过（漏登记会被顺序核对抓到）。
- [x] 4.4 `app-core.js` 接线：`wireSettingsNav()` 后新增 `wireEnvPanel()`，首次切到 `env` 面板时调一次 `refreshEnvCheck()`（不重复执行）；`renderEnvReport` 顺带设 `navDotEnv.hidden = healthy`。验证：前端测试断言首次切入触发一次请求、再次切入不再触发。
- [x] 4.5 在 `style.css` 补面板样式（条目状态色沿用既有 `--bs-success` / `--bs-warning` / `--bs-danger`；`unused` 用 muted，**不染红**），并确认 `.settings-panel[hidden]` 之外的容器没有被 Bootstrap `display` 盖掉（AGENTS.md §6.2.1 的坑）。验证：真浏览器打开设置、切到「环境检查」，用 `getBoundingClientRect()` 确认条目可见且不重叠（在 5.2 真机验收时一并做）。

## 5. 文档与端到端验收

- [x] 5.1 `AGENTS.md`：文件地图加 `envcheck.py` / `editor/app-env.js` 两行（含行数未知时写职责与风险档），并在 §5 末尾加一节「环境检查只读、无参数、未启用项不染红」，把「检查与实际执行共用 `load_template`」「未使用不算失败」两条写成不变量。
- [x] 5.2 重启 ComfyUI 后真机验收：设置 › 环境检查，确认真实环境下的结论与本机磁盘一致（`models/LLM/` 下两个 ToriiGate 文件存在、配置的 `localmt_model` 指向 `D:\llama\Models\HyMT3\...`）；把「重新描述后端」切到 API 后再查，确认 ToriiGate 两项变为 `unused` 且角标转绿。
- [x] 5.3 跑 `.venv/Scripts/python.exe -I tests/run_all.py`，确认全部套件绿（其中 `test_envcheck` 为新套）。

## Workflow follow-up

- 归档：`openspec archive add-environment-check -y`，把 `environment-check` 并入 `openspec/specs/`。
- 若后续要补「Python 依赖包」分组，按 design 的 `group` 结构新增一类即可，不需要改接口形状。
