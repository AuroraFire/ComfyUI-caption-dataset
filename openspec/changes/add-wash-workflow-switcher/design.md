# Design

## 内置工作流注册表放在 `comfy_client.py`

内置模板的路径知识原本就在 `comfy_client.BUILTIN_TEMPLATE`。新增一个
`BUILTIN_WORKFLOWS = {id: {label, template_name, file, desc}}` 注册表，
`BUILTIN_TEMPLATE` 继续指向「去水印」，作为向后兼容的别名。

`routes.py` 的配置读写、`envcheck` 的模板检查都从这里取路径，不另写文件名。

## 选择优先级

工作流选择是配置字段 `comfy_wash_workflow`，取值为 `wash` / `whitebg` / `custom`。

解析顺序：

1. 请求里显式带的 `workflow`（工具栏立即生效，不依赖保存）；
2. 配置里的 `comfy_wash_workflow`；
3. 老配置兼容：有 `comfy_wash_template` 而没有工作流字段 → `custom`；
4. 否则默认 `wash`。

`custom` 只有在模板路径非空时有效；无效选择回默认，不把用户留在一个必然失败的
状态里。这与既有「模板路径填了但文件不存在时报错而不回退」不同：后者是用户明确
指向一个文件，不能假装它在跑；前者是选择本身缺依赖，回默认是唯一可执行的路径。

## 工具栏立即生效，设置页随保存生效

工具栏下拉框的 `change` 直接 `POST /api/config {comfy_wash_workflow}`，与翻译引擎
下拉框同一条先例（只提交一个字段，不碰 root / 凭据）。设置页的下拉框仍按
「保存设置」落盘，并计入 `settingsDirtyFields` 的 pending 列表。

加工请求同时显式携带 `workflow`，避免「切换的落盘请求还没回来就点了加工」的竞态。

## 换白底是提示词变体，不是另一条管线

两个内置工作流共用同一份 Qwen 9 步图结构，只替换 `TextEncodeQwenImage21.prompt`。
新增的 `qwen_whitebg_9step.api.json` 是从 `qwen_wash_9step.api.json` 复制的，
除提示词与 `filename_prefix` 外完全一致。这样模型、采样器、步数与显存占用都不变，
用户也可以用自定义模板覆盖成自己导出的版本。

## 被否决的方案

- **把「换白底」做成设置里的第二个模板路径字段**：两个路径谁生效又需要一条规则，
  而且失去了「运行时切换」的能力。用 id 选择 + 一个可选自定义路径更直接。
- **在工具栏做 Bootstrap 下拉菜单（点击即执行）**：误触会直接启动一次 60–90 秒的
  推理，且现有工具栏已经密集。`select + 按钮` 的误触成本更低。