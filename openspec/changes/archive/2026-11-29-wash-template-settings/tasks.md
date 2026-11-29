# Tasks

## 1. 后端：保存时校验

- [x] 1.1 `api_save_config` 在处理任何字段之前校验 `comfy_wash_template` 存在性，不存在返回 400 带完整路径。验证：`test_routes.py` 断言 400 且错误含路径
- [x] 1.2 路径归一成绝对路径后落盘（相对路径按 ComfyUI 的 cwd 解析，与用户心里的位置未必一致）。验证：断言回显值是 `os.path.isabs`
- [x] 1.3 坏路径 + 其它字段同时提交时整批拒绝。验证：断言 API 模型名没落盘
- [x] 1.4 清空路径 = 回内置。验证：断言回显空串

## 2. 前端：设置面板

- [x] 2.1 左栏「生成」组加「工作流加工」入口（与「重新描述提示词」同组）。验证：前端测试断言 `index.html` 里有 `data-tab="wash"` 与 `data-panel="wash"`
- [x] 2.2 面板含「当前使用」区块（状态点 + 名称 + 路径/hint）。验证：断言内置文案含「9 步」、自定义只显示 basename 且完整路径在 hint
- [x] 2.3 两个输入框：模板路径、ComfyUI 地址。验证：断言元素存在与回填
- [x] 2.4 `applyWashFields()` 回填并在 `loadConfig` / `saveSettings` 后调用。验证：前端测试调用两次不同入参断言两种状态
- [x] 2.5 `readSettingsFields` 读两个新字段并进快照。验证：判脏测试
- [x] 2.6 `settingsDirtyFields` 加两条 pending 判据，路径归一化、地址去尾斜杠。验证：断言同路径不同斜杠不算改动、换值算改动、清空算改动
- [x] 2.7 CSS：状态点（内置绿 / 自定义蓝，带淡光晕），`align-items: center`。验证：浏览器实测 computed `backgroundColor` 为 rgb(13,110,253)

## 3. 顺带修的既有问题

- [x] 3.1 `btnSaveSettings` 的第二动作看第一动作成败：主保存失败时不再存提示词、不再弹绿 toast。验证：浏览器实测坏路径保存后只有一条红 toast

## 4. 文档

- [x] 4.1 `AGENTS.md` §5.24 补三条（⑪ 设置里必须能看见当前模板、⑫ 校验必须在所有字段之前、⑬ 两个保存动作要有先后依赖）。验证：人工核对
- [x] 4.2 全部测试绿 + `node --check` + `check_globals.js`。验证：14 套全绿

## 5. 真机验证（需重启 ComfyUI）

- [x] 5.1 8199 实例上验保存存在模板 / 不存在模板 / 清空回内置 三条接口
- [x] 5.2 浏览器里打开设置 › 工作流加工，确认面板、状态点、两个输入框
- [x] 5.3 填坏路径保存 → 红 toast 带完整路径、弹窗不关、配置未变
- [x] 5.4 填真模板保存 → 蓝点、basename、完整路径、输入框保留

## Workflow follow-up

- 归档：`openspec archive wash-template-settings -y`
- 提醒用户重启 8188 上的 ComfyUI（`routes.py` 改了）
