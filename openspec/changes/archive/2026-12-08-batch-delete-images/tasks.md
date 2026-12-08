# Tasks

## 1. 后端

- [x] 1.1 `reviewed.remove_many(root, stems)`：一次原子写入清除多个审阅键
- [x] 1.2 `datasets.require_trash()`：删除前预检回收站能力
- [x] 1.3 `datasets.image_exists(root, stem)`：按目录枚举判断图片是否还在
- [x] 1.4 `routes.api_delete_plan`：只读预览，不建任何目录/文件
- [x] 1.5 `routes.api_delete_apply`：逐条重校验、复用 `delete_stem`、单条失败不中断
- [x] 1.6 索引同步一次：`sync_index(root, deleted)`（含 `partial`）
- [x] 1.7 审阅键清理一次；失败返回 `review_error` 而不是 500
- [x] 1.8 路由表注册 `delete-plan` / `delete-apply`
- [x] 1.9 入参校验：root 白名单、stem 必须单段、去重保序、空列表 400、>1000 400

## 2. 前端

- [x] 2.1 `state.selected`（Set）与行内复选框（列表 / 缩略图两种视图）
- [x] 2.2 勾选框 `stopPropagation()`，不触发行点击 `selectFile`
- [x] 2.3 工具条：全选可见（支持 indeterminate）+「批量删除 (N)」
- [x] 2.4 全选只作用于 `visibleItems()`；搜索词/审阅筛选/数据集变化清空选择
- [x] 2.5 `delete-plan` 预览 → 确认弹窗（总数、前 10、missing 提示）
- [x] 2.6 确认后每批 10 条顺序执行，按钮显示「删除中 x/y…」
- [x] 2.7 汇总成功/失败/跳过；`index` / `review_error` 各自 toast
- [x] 2.8 删除收尾清空选择、刷新列表；只有当前图真被删时才清空编辑区
- [x] 2.9 单张删除复用 `clearEditorForDeleted()`，行为不变

## 3. 测试

- [x] 3.1 `test_reviewed.py`：`remove_many` 一次写入、幂等、无键不建文件
- [x] 3.2 `test_routes.py`：预览只读 / 不建隐藏文件
- [x] 3.3 `test_routes.py`：403 / 非法 stem 400 / 空列表 400 / >1000 400 / 去重
- [x] 3.4 `test_routes.py`：单条抛异常其余继续；缺 send2trash 时 501 且磁盘不动
- [x] 3.5 `test_routes.py`：索引行移除、审阅键清除、清除失败带 `review_error`
- [x] 3.6 `test_editor_frontend.js`：全选只选可见、indeterminate、搜索清空
- [x] 3.7 `test_editor_frontend.js`：请求体去重、missing 不提交、分批 10 条
- [x] 3.8 `test_editor_frontend.js`：当前图被删后清空编辑区并刷新列表
- [x] 3.9 `test_editor_frontend.js`：批量删别的图时当前图保持打开

## 4. 验证与文档

- [x] 4.1 `node --check` 改过的每个 js
- [x] 4.2 `node tests/check_globals.js`
- [x] 4.3 `tests/run_all.py` 全部通过
- [x] 4.4 新增 OpenSpec change 与 delta，不归档、不改主规格
- [x] 4.5 真机重启 ComfyUI 后验证两个接口与批量删除交互
      （2026-12-08 临时数据集 22 项 API 全过 + 无头 Chrome 确认预览弹窗）
