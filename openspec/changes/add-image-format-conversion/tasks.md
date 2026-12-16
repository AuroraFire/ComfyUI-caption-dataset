# Tasks

## 1. 图片编码引擎

- [x] 1.1 新增 `imageconvert.py`：目标/参数校验、只读图片检查、单张编码与警告报告；用 `tests/test_imageconvert.py` 覆盖 PNG/JPEG/WebP、质量/无损与背景色
- [x] 1.2 实现 EXIF 方向固化、非 ICC 元数据剥离、ICC 保留与 CMYK/16 位/灰度规范化；测试验证朝向、尺寸、像素与 ICC
- [x] 1.3 实现透明铺底、动图/多页默认拦截与显式首帧、同格式有损警告、逐字节无变化与变大警告；测试覆盖各分支
- [x] 1.4 运行 `test_imageconvert.py`，确认全部通过

## 2. 数据集与接口

- [x] 2.1 `datasets.py` 新增 stem 多图片路径检测；`replace_image()` 支持替换前 md5 校验并拒绝跨扩展名覆盖已有文件；扩展 `tests/test_datasets.py` 并验证
- [x] 2.2 `routes.py` 新增单张转换暂存/预览/应用/放弃接口、批量只读计划与逐条执行接口，接入 `_writable_root` 白名单与参数校验；扩展 `tests/test_routes.py` 路由注册测试
- [x] 2.3 单张应用复用替换/归档/索引逻辑，校验预览后原图未变，成功后清审阅、清缩略图并删除暂存；测试验证磁盘一致性与暂存生命周期
- [x] 2.4 批量执行逐条复核文件签名、失败隔离、初审阅/索引同步与结果汇总；测试覆盖冲突、缺失、变化、动图、只读预览与部分失败
- [x] 2.5 `_pair()` 暴露图片版本签名，主图 URL 可失效；测试验证同扩展名重压后签名变化与缩略图删除
- [x] 2.6 运行 `test_datasets.py` 与 `test_routes.py`，确认全部通过

## 3. 前端转换界面

- [x] 3.1 新增 `editor/app-convert.js` 并更新 `tests/script_order.js`、`editor/index.html`；`node tests/check_globals.js` 通过
- [x] 3.2 新增单张/批量转换弹窗、格式与质量/无损/背景/首帧控件、入口按钮和通用批量选择文案；`test_invariants.py` 检查 innerHTML 与脚本顺序
- [x] 3.3 实现单张真实前后预览、警告/无需转换禁用、应用/放弃与暂存清理；扩展 `tests/test_editor_frontend.js` 验证请求与刷新
- [x] 3.4 实现批量默认范围、只读计划展示、逐条进度、中途取消、结果汇总与当前编辑区草稿保留；前端测试覆盖计划、执行与取消
- [x] 3.5 运行 `node --check editor/app-convert.js`、`node tests/test_editor_frontend.js` 与 `node tests/check_globals.js`

## 4. 文档与整体验证

- [x] 4.1 更新 `README.md` 与 `AGENTS.md`，记录转换入口、格式政策、归档/索引/缓存/审阅语义和新增模块
- [x] 4.2 运行 `openspec validate add-image-format-conversion --strict`，修正规格告警
- [x] 4.3 使用 ComfyUI 的 `.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/run_all.py` 跑齐全部测试
- [x] 4.4 检查 `git diff` 与测试产物，确认未触碰 `data/*.csv`、`runtime/` 或真实数据集文件

## Workflow follow-up

- 重启 ComfyUI 后真机验证单张与批量转换接口（新增 `routes.py` 路由必须重启才生效）。
- 按项目流程审阅后再归档本 change。
