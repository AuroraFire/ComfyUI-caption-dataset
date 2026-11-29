# Proposal: 调用本机 ComfyUI 工作流加工当前图

## Why

编辑器现在能校对字幕、能重新描述，但对**图片本身**只能增删改名。去水印这类
「改图」需求目前只有画布那条路：`Qwen批量洗图` 工作流按目录批量跑，产出到别处，
再手工搬回来。而校对字幕时发现的往往正是**单张图**问题（水印压住主体、角标挡脸），
这时候切到画布、改目录参数、等整批、再搬文件，成本远高于收益。

顺带解决一件一直没解决的账：洗图会改图片内容的 md5，而 `index.tsv` 是按 md5
关联文件的（见 `dataset-image-management` 的「索引文件存在才维护」）。手工跑
`wash_batch.py` 时用的是按 number 列改写，编辑器侧的 `datasets.sync_index()`
则会把新旧 md5 对不上的条目当成**新增**——同一编号出现两行。这条路必须先有
正确实现，才敢把它接到界面上。

## What Changes

- 编辑器工具栏新增「工作流加工」（第一版只有一个 job：`去水印`），作用于**当前图**。
- 内置模板为 **Qwen 洗图 9 步版**（`Qwen洗图9步.json` 的 API 导出）。用户实测结论是
  「先去干净、再要锐度」选 9 步：锐度在 3 个 seed 上一致提升 7–12%，耗时只多 4 s。
  仓库里现成的 `wash_api.json` 是 8 步版、且文本编码器与缓存 dtype 都是旧的，
  **不采用**。
- 后端新增一个 HTTP 客户端模块，按**节点类型**定位槽位（不写死节点 id），
  把当前图送到本机 ComfyUI，轮询执行结果，取回产物。
- 模板加载时**自动剔除与本流程无关的节点**：只保留「输出节点及其全部上游」，
  丢弃 Image Comparer、MarkdownNote 这类展示节点。这样用户的导出文件不必手工清理，
  也不会因为某个展示节点所属的插件没装而提交失败。
- 结果**原地替换**数据集里的图片文件；原图移到 `<dataset>/original/`。
- `index.tsv` 存在时，按**替换前的 md5** 定位那一行，原地改写 `md5` 与 `ext` 两列。
- 被替换的图**清除人工审阅标记**——审的是旧图，新图没人看过。
- 处理前后的显存协调：开始前卸载本地翻译模型，结束时请求 ComfyUI 释放缓存。

不做（本版明确排除）：

- **批量**。本机不适合跑批量（单张 60–70 s，8 GB 卡连跑必爆显存），整个数据集
  的批量加工不在本能力的计划内，也**不是**「暂时不做、以后补」——它不在这条路上。
- **独立桌面端解耦**（`IMAGE_EXTS` 提到 `common.py`、`register()` 拆 `add_routes`）。
  等要发布到 GitHub 时再动，现在留在插件形态里直接调 ComfyUI 的 HTTP API。
- **UI→API 工作流转换**。只认用户手工 `Export (API)` 出来的 json。
- **通用工作流选择器**。第一版只有一个内置模板，抽象留到第二个用例出现时。
## Capabilities

### New Capabilities

- `comfy-workflow-invocation`: 把本机 ComfyUI 当作 HTTP 服务调用一次 API 格式
  工作流——连接配置、模板槽位绑定、输入图投递、提交与轮询、产物取回、失败与
  超时的报错语义。不含「结果写去哪」（那是 `dataset-image-management` 的事）。

### Modified Capabilities

- `dataset-image-management`: 新增「单张图片内容可被原地替换」的要求——
  归档原图到 `original/`、按旧 md5 改写索引行而非追加、替换失败保持磁盘原状。
- `review-marking`: 新增「图片内容被替换后审阅标记失效」的要求。

## Impact

- 新增：`comfy_client.py`（协议客户端，httpx，无 ComfyUI import）
- 改动：`routes.py`（`/api/wash/*` 三个接口、显存协调、串行锁）、
  `datasets.py`（`replace_image()`：归档 + 原子替换 + 索引改写）、
  `reviewed.py`（清标记，复用既有 `set_marked(root, stem, False)`）、
  `editor/`（工具栏按钮、模式选择、结果确认弹窗）、`tests/`
- 配置：`editor_config.json` 新增 `comfy_base_url`、`comfy_wash_template`
- 依赖：无新依赖（`httpx` 已是 `openai_client.py` 的依赖）
- **改了 `routes.py`，需重启 ComfyUI**
- 真实计费/真实推理：一次去水印在本机 8 GB 卡上约 60–70 s，测试必须整体打桩
