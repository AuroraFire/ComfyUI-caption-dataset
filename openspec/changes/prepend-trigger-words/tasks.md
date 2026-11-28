# Tasks

## 1. 后端

- [x] 1.1 `routes.py` 新增三个纯函数：`_trigger_normalize`（逗号/空白切分、去空、去重、保序）、`_trigger_prefixed`（开头前 K 块超集判定，大小写敏感、顺序无关）、`_trigger_apply`（`", ".join(triggers) + ", " + text`）。`test_routes.py` 直接断言：切分去重、K 块判定（中部不算 / 顺序无关 / 大小写敏感）、拼接格式、多段落保真
- [x] 1.2 `GET /api/triggers/plan`：`_dataset_root` + 现算分类（modified / skipped / missing 计数与 stems）。`test_routes.py` 断言：预览后磁盘逐字节不变、三类计数正确、空触发词 400
- [x] 1.3 `POST /api/triggers/apply`：`_writable_root_of` + 重算分类 + 逐张 `_ensure_bak` / tmp+replace / `hist.append`，失败继续。`test_routes.py` 断言：白名单外 403；执行后备份存在、历史多一条、文件以单个换行结尾；幂等（第二次执行 modified=0）；无字幕不造文件；单张失败（打桩 os.replace 抛 OSError）其余照常且 failed 明细带 stem；响应计数与实际改写一致

## 2. 前端

- [x] 2.1 `editor/index.html`：工具栏加「触发词」按钮（`btnTriggers`，放「单词收藏夹」旁）+ 批量前置弹窗（输入框、预览计数区、执行按钮、提示文案含「逗号是分隔符 / 与上次写法完全相同才跳过」）。`node tests/check_globals.js` 通过
- [x] 2.2 `editor/app-images.js`：弹窗逻辑（打开清空输入框 → 输入变化或打开时拉 plan → 渲染三类计数 → 执行时先查 `state.unsaved` 非空则 toast 拒绝 → 确认执行 → 成功后 `loadList()` + 重载当前文件）。`for f in editor/*.js; do node --check "$f"; done` 全过
- [x] 2.3 `editor/app-core.js`：绑定 `btnTriggers` 与弹窗按钮。`node tests/test_editor_frontend.js` 全过（含既有断言不回归）

## 3. 批量移除（撤销路径）

- [x] 3.1 `routes.py` 新增 `_trigger_strip` 纯函数与 `POST /api/triggers/remove`（白名单、执行前重算、备份/原子写/历史、失败明细）；`GET /api/triggers/plan` 改为一次返回前置与移除两类分类。`test_routes.py`：移除后与前置前逐字节一致、只填错词可单独收回、不匹配跳过、备份与历史齐全、白名单 403、列表形状照收
- [ ] 3.2 前端：弹窗预览区显示两类计数，「前置到开头」与「从开头移除」两个执行按钮（各自确认文案），成功后同样重载列表与当前文件。`node --check` + `test_editor_frontend.js` + `check_globals.js` 通过
- [ ] 3.3 README 触发词一节补移除说明（撤销路径）；提醒用户重启 ComfyUI 真机验证「移除后恢复原文」

## 4. 收尾

- [x] 4.1 文档：README「重新描述」一节「触发词不自动前置，保存后仍按 qc.py --trigger 那套自己加」改为指向编辑器按钮；AGENTS.md §9「跨文件批量」段落补一句「触发词批量前置已做（2026-11-28）」；§2 文件地图无新文件则不动
- [ ] 4.2 提醒用户重启 ComfyUI，真机验证：预览三类计数与数据集实况一致、磁盘在预览后不变、执行后 031 开头出现触发词且有 `.bak` / 历史、第二次执行全跳过、编辑器当前图重载后可见触发词
- [x] 4.3 `tests/run_all.py` 全绿；`openspec validate prepend-trigger-words` 通过；清理测试产物（临时数据集目录里的改动不留真实数据集）
- [x] 4.4 真机验证通过后 `openspec archive prepend-trigger-words -y`，核对合并后的 `caption-editing` 规格

## Workflow follow-up

- 归档后按 AGENTS.md §7.3 决定是否并入下一次收敛。
