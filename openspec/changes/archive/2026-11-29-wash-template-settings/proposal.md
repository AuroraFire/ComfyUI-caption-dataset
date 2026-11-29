# Proposal: 工作流加工在设置里可见可选

## Why

`comfy-image-wash` 做完了后端和工具栏按钮，但**漏了设置入口**：`comfy_wash_template`
和 `comfy_base_url` 两个配置项只有接口，界面上没有地方能看、能改。

两个具体后果：

1. **用户不知道当前用的是哪个工作流。** 只有点完按钮、等 60–80 秒、看到预览弹窗顶部
   那个标签，才知道跑的是什么。想事先确认是做不到的。
2. **换工作流没有入口。** 有了新工作流要应用到编辑器，只能手改
   `runtime/editor_config.json`——那是 gitignore 的运行时文件，用户不该被要求去动它。

## What Changes

- 设置弹窗「生成」组下新增「工作流加工」面板（与「重新描述提示词」同组：两者都是
  「调模型帮我改内容」）。
- 面板顶部一块 **「当前使用」**：绿点 = 内置模板（写明文件名与它固定的 9 步），
  蓝点 = 自定义（写明 basename + 完整路径）。这一块的存在理由是
  「模板路径填了但文件不存在时报错而不静默回退」——用户只能靠它确认到底生效了没有。
- 两个输入框：工作流模板路径（留空 = 内置）、ComfyUI 地址（留空 = 默认 8188）。
- **保存时就校验模板路径存在性**，不存在立即返回 400 并带完整路径，
  不让用户带着坏路径离开设置页、等 60 秒后才被告知。
- 校验放在 `api_save_config` 最前面：它后面还有 API Key、百度凭据等字段分支，
  若在中间提前 `return 400`，那些字段会整批丢掉。
- `btnSaveSettings` 的第二个动作（存重新描述提示词）改为看第一个的成败：
  原来无条件连调，配置保存失败时界面会同时出现红「保存失败」和绿「提示词已保存」。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `comfy-workflow-invocation`: 新增「设置里能看见并切换当前模板」与
  「模板路径保存在时校验」两条要求。

## Impact

- 改动：`editor/index.html`（左栏入口 + 面板）、`editor/app-core.js`
  （`applyWashFields` / 读值 / 保存 / 提示词条件化）、`editor/core.js`
  （判脏两个新字段）、`editor/style.css`（状态点）、`routes.py`（保存时校验）、
  `tests/test_routes.py`、`tests/test_editor_frontend.js`
- **改了 `routes.py`，需重启 ComfyUI**
- 用户可见行为：设置里多一组控件；坏模板路径从「点加工才报」提前到「保存就报」
