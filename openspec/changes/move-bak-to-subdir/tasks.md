# Tasks

## 1. 路径知识集中到 history.py

- [x] 1.1 常量 `BAK_DIRNAME = ".caption_bak"`
- [x] 1.2 `bak_path(root, stem)`：新位置
- [x] 1.3 `legacy_bak_path(root, stem)`：旧位置（根目录）
- [x] 1.4 `find_bak(root, stem)`：新位置优先，回退旧位置
- [x] 1.5 `bak_version()` 改用 `find_bak`，不再硬拼路径

## 2. 迁移

- [x] 2.1 `migrate_baks(root)`：把根目录 `*.txt.bak` 移入 `.caption_bak/`
- [x] 2.2 幂等：目标存在则跳过，不覆盖
- [x] 2.3 无遗留文件时不创建空目录
- [x] 2.4 失败捕获，记日志，不抛
- [x] 2.5 返回迁移条数供日志/接口使用

## 3. 接线

- [x] 3.1 `api_caption_save`：写备份走 `bak_path`；写入前先触发迁移
- [x] 3.2 另一处保存路径同样处理
- [x] 3.3 `api_restore`：用 `find_bak`
- [x] 3.4 `_pair()`：`backed_up` 判断用 `find_bak`
- [x] 3.5 总览接口沿用 `_pair()` 的结果，无需改动

## 4. 测试

- [x] 4.1 保存后备份落在 `.caption_bak/`，根目录无新增 `.bak`
- [x] 4.2 迁移：遗留文件被移走，内容不变
- [x] 4.3 迁移幂等：跑两次结果一致
- [x] 4.4 目标已存在时不覆盖
- [x] 4.5 无遗留文件时不创建目录
- [x] 4.6 还原：新位置可还原、旧位置也可还原
- [x] 4.7 `_pair` 的 `backed_up` 两处都能识别
- [x] 4.8 `bak_version` 两处都能取到

## 5. 真机与文档

- [x] 5.1 在 dagasi 上跑迁移，确认 20 个 `.bak` 移走、根目录干净
- [ ] 5.2 确认还原、版本时间线仍正常（需重启 ComfyUI）
- [x] 5.3 `README.md` 与 `AGENTS.md` 更新（含 §9 划掉「.bak 堆积」）
- [ ] 5.4 八套测试全绿 + 真机浏览器验证（需重启 ComfyUI）
