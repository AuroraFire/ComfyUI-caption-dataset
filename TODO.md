# TODO

更新于 2026-12-16。已对照当前代码与 `openspec` 中 change 的勾选状态；已完成的功能不再列在这里。

## 1. 待真机验证 / 待归档的 OpenSpec change

`openspec list` 当前有 4 个已完成任务但仍未归档的 change，可在确认无误后归档（`openspec archive <name> -y`）：

- `add-image-format-conversion`
- `add-image-similarity-filter`
- `add-pane-splitters`
- `fix-translation-error-state`

另有 4 个 change 仍有未完成真机验证项（需重启 ComfyUI 后人工确认）：

- `add-local-region-edit`
  - [ ] 5.4 重启 ComfyUI 后真机跑一次双区域编辑
- `add-wash-workflow-switcher`
  - [ ] 5.4 重启 ComfyUI 后真机验证两种工作流各跑一次
- `coordinate-recaption-vram`
  - [ ] 4.4 加载 MT3 → 点重新描述 → 确认模型被卸载、显存归还、重写成功
  - [ ] 4.5 验证重写后翻译能自动重载
- `move-bak-to-subdir`
  - [ ] 5.2 确认还原、版本时间线仍正常
  - [ ] 5.4 完整测试全绿 + 真机浏览器验证
  - （任务文字里写的“八套测试”是旧数量；现在以 `tests/run_all.py` 实际自动发现为准）

## 2. 已知功能缺口（当前不在范围内或尚未实现）

- **跨文件批量翻译 / 跨文件查找替换**：`translate()` 与查找替换只作用于当前文件；没有跨文件批量入口。例外：触发词批量前置/移除已实现（`/api/triggers/*`），走完整保存语义。
- **图片管理扩展**：
  - 正则改名规则：目前只有「前缀 + 序号补齐」与「顺序重编号」（`plan_prefix_renumber` / `plan_renumber`），以及拖拽后的 `plan_reorder`。
  - 跨数据集移动/复制：不在范围内。
- **Tag 模式**：
  - 权重语法（`:1.2`、`(x)1.2`）与 `[]` / `{}` 嵌套未解析；`splitTags` 是纯逗号切分，真遇到会切坏，需要时再补解析。
  - 批量操作：仍是一张一张审；审阅标记、筛选、拖拽重排已实现。Tag 拖拽已可用，浮条 `←` `→` `置顶` 仍保留。
- **拖拽**：句内单词拖拽、跨数据集拖动条目、触屏长按拖拽未实现（触屏仍可用浮条按钮）。
- **重新描述**：编辑器内一次只处理当前图；批量重标仍需走画布工作流。旧文档提到的 `workflow_caption_character/character.json` 与 `style.json` 未在当前仓库中找到，位置待核实，不要把路径当已确认事实。
- **CI**：仍没有 CI 配置；测试靠手动跑 `tests/run_all.py`，可把其退出码当门禁。

## 3. 待处理的技术债 / 待决策项

- **`tests/run_all.py` 的 `COMFY_ROOT` 层级**：`dirname³(PKG)` 比当前内层 ComfyUI 根高一层，`.venv` 实际在包根上两级；目前用 `.venv` 的 Python 启动可正常工作，建议后续修正路径推导并加自测。
- **写操作白名单范围**：`api_caption_save`、`api_history_rollback`、`api_restore` 目前只做路径包含校验，未使用 `_writable_root_of`；图片管理/批量删除/加工/转换/审阅/索引/触发词等接口已要求配置白名单。是否扩展到字幕保存/回滚需要单独决策与测试，不在纯文档重构中改动行为。
- **README 同步**：`README.md` 里 Tag 模式仍写“不支持拖拽重排”，与当前代码和 `openspec/specs/drag-reorder` 不符；另外 README 引用的旧 `AGENTS.md §4` / `§5.9` 已由新 `AGENTS.md` 的旧编号对照表继续保持可查。README 面向用户，留待单独文档更新。
- **真实设备上的显存共存**：8 GB 卡同时运行画布模型、ToriiGate、Hy-MT3、相似度模型/ComfyUI 队列的实际表现尚未系统验证；已有协调逻辑与部分真机任务见 §1，不要将历史测量数字当作跨硬件保证。
