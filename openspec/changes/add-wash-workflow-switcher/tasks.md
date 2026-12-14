# Tasks

## 1. 内置工作流

- [x] 1.1 `comfy_client.py` 增加 `BUILTIN_WORKFLOWS` 注册表（`wash` / `whitebg`），保留 `BUILTIN_TEMPLATE` 兼容别名
- [x] 1.2 新增 `data/workflows/qwen_whitebg_9step.api.json`（与洗图同管线，换提示词）
- [x] 1.3 注册表提供目录信息（id / 名称 / 文件名 / 说明）供接口回显

## 2. 后端

- [x] 2.1 配置字段 `comfy_wash_workflow`，默认 `wash`；老配置仅有模板路径时视为 `custom`
- [x] 2.2 `GET /api/config` 返回当前工作流与可选工作流目录
- [x] 2.3 `POST /api/config` 单独提交工作流字段即可切换，不碰其它字段
- [x] 2.4 选中 `custom` 但模板路径为空 → 明确拒绝；清空路径时选中项回默认
- [x] 2.5 `/api/wash/run` 接受可选 `workflow`，返回 `workflow` / `workflow_label`
- [x] 2.6 环境检查按当前选中的模板路径推导

## 3. 前端

- [x] 3.1 工具栏新增工作流下拉框，切换立即落盘并更新「当前使用」
- [x] 3.2 `washCurrent()` 显式携带当前工作流；预览标签显示对应名称
- [x] 3.3 设置 › 工作流加工新增「加工工作流」选择，随保存生效
- [x] 3.4 输入自定义模板路径时自动选中「自定义」
- [x] 3.5 `settingsDirtyFields` 把工作流选择算作待保存改动

## 4. 测试

- [x] 4.1 后端：目录含两个内置项、默认 `wash`、白底模板文件可加载
- [x] 4.2 后端：`workflow=whitebg` 的请求使用白底模板并回显名称
- [x] 4.3 后端：单独保存工作流字段生效且不动其它字段；清空自定义回默认
- [x] 4.4 前端：两个选择控件存在、回填与判脏、请求携带工作流

## 5. 文档与验证

- [x] 5.1 README 工作流加工一节补充「换白底」与工具栏切换
- [x] 5.2 AGENTS.md §5.24 补充多工作流选择与兼容规则
- [x] 5.3 `node --check` + 全部测试
- [ ] 5.4 重启 ComfyUI 后真机验证两种工作流各跑一次