# Tasks

## 1. 文档与脚手架

- [x] 1.1 创建 openspec change（proposal / design / specs / tasks）并通过校验
- [x] 1.2 新增 `scripts/setup_similarity_env.ps1` 与 README 安装/模型下载说明
- [x] 1.3 更新 `config.example.json` 新字段示例

## 2. 后端：相似度模块与 worker

- [x] 2.1 新增 `similarity.py`：扫描图片、索引读写/状态/增量计划/保存、余弦分数、单链接分组
- [x] 2.2 新增 `similarity.py:ImageSimilarity`：子进程生命周期、路径校验、协议读写、空闲状态
- [x] 2.3 新增 `similarity_worker.py`：协议隔离、模型加载、图像嵌入、空闲看门狗

## 3. 后端：路由、配置与环境检查

- [x] 3.1 `routes.py` 配置字段、`_similarity_public`、`api_save_config` 保存
- [x] 3.2 `routes.py` 四个接口与后台构建任务、锁/任务名、索引缓存
- [x] 3.3 `envcheck.py` 相似度环境与模型检查项；`routes.py` 快照与 reveal 目录支持
- [x] 3.4 `tests/test_similarity.py`、`tests/test_routes.py`、`tests/test_envcheck.py` 覆盖

## 4. 前端：相似度筛选与重复组

- [x] 4.1 `core.js` 纯函数：模式/排序归一、阈值预设、过滤排序、重复组排序、每组留首张、空列表文案
- [x] 4.2 `app-similarity.js`：控件绑定、状态轮询、构建触发、分数/分组拉取、图卡按钮
- [x] 4.3 `index.html` / `style.css`：左栏控件行、图卡「找相似」、每组留首张、设置面板、脚本加载
- [x] 4.4 `app-core.js` / `app-images.js` 集成：visibleItems、renderFileList、buildFileRow、拖拽禁用、step、emptyFileListState、locateCurrentInList、设置字段
- [x] 4.5 `tests/script_order.js` 与 `tests/test_editor_frontend.js` 断言

## 5. 验证

- [x] 5.1 `node --check` 全部改动的 JS 文件
- [x] 5.2 `node tests/check_globals.js`
- [x] 5.3 `tests/run_all.py` 全绿
- [x] 5.4 真实模型冒烟（若环境允许）或给出手动验证步骤；整理原型交付
