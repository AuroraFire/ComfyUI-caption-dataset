# Tasks

## 1. 后端快照与恢复

- [x] 1.1 `datasets.snapshot_batch()`：复制图片/字幕/备份/历史到
      `.caption_trash/<batch_id>/files/`，写 `manifest.json`
- [x] 1.2 清单记录 `index.tsv` 原行、行位置、审阅时间戳
- [x] 1.3 无可快照条目时不创建空批次目录
- [x] 1.4 `datasets.restore_batch()`：搬回文件、插回索引行、返回审阅映射
- [x] 1.5 目标已存在时记 `conflicts` 并保留快照，不覆盖
- [x] 1.6 成功恢复后删除批次目录；只保留最近 3 批，旧批送回收站
- [x] 1.7 `reviewed.restore_many()`：一次原子写回审阅键
- [x] 1.8 `history.find_history()`：只查不建目录，避免快照给无历史的条目
      凭空造 `.caption_history/`

## 2. 路由

- [x] 2.1 `api_delete_apply` 接收可选 `batch_id`，缺省生成
- [x] 2.2 删除前先 `snapshot_batch`；快照失败 → 400/500，磁盘不动
- [x] 2.3 响应带 `batch_id`
- [x] 2.4 新增 `POST /api/images/delete-undo`：校验 root 白名单与批次号格式
- [x] 2.5 非法批次号 400；批次不存在 404；冲突返回 `ok:false` + `conflicts`
- [x] 2.6 审阅键恢复失败只带 `review_error`，不让整次撤销失败

## 3. 前端

- [x] 3.1 一次批量删除生成一个 `batchId`，所有 chunk 共用
- [x] 3.2 成功后压入 `{kind:'delete', batchId, root, stems, label}` 撤销项
- [x] 3.3 `undo()` 支持 delete 项：调用 `/images/delete-undo`、刷新列表
- [x] 3.4 冲突时把撤销项放回栈，提示可重试
- [x] 3.5 删除撤销项不进入重做栈
- [x] 3.6 `selectFile()` 只清文本快照，保留删除撤销项
- [x] 3.7 完成提示带「Ctrl+Z 可撤销」

## 4. 测试

- [x] 4.1 `test_datasets.py`：快照内容、清单、非法/重复批次号、恢复、索引插回、
      无冲突清目录、不可重复撤销、重名冲突不覆盖
- [x] 4.2 `test_routes.py`：`delete-apply` 返回 `batch_id`、快照目录建立、
      `delete-undo` 恢复四类文件与索引/审阅、二次撤销 404、非法批次号 400
- [x] 4.3 `test_editor_frontend.js`：撤销项入栈、chunk 共用一个 id、
      撤销调用接口并刷新、撤销后弹栈、换文件保留删除项
- [x] 4.4 `run_all.py` 16 套全绿 + `check_globals.js`

## 5. 收尾

- [x] 5.1 重启 ComfyUI 后真机验证：删除一批 → 点「撤销」→ 文件/索引/审阅全部回来
      （2026-12-11 临时数据集 21 项 API + 真实页面 10 项交互全过）
- [x] 5.2 合并后更新 README 与 AGENTS §5.27
