---
paths:
  - "nodes.py"
  - "routes.py"
  - "datasets.py"
  - "history.py"
  - "captionstore.py"
  - "reviewed.py"
  - "imageconvert.py"
  - "similarity.py"
  - "similarity_worker.py"
  - "recaption.py"
  - "comfy_client.py"
  - "localedit.py"
  - "editor/app-core.js"
  - "editor/app-editor.js"
  - "editor/app-images.js"
  - "editor/app-convert.js"
  - "editor/app-local-edit.js"
  - "editor/app-history.js"
---

# 数据集安全规则

这些模块会读写用户数据集或直接触发这些操作。原理、数据格式与完整踩坑记录见 [docs/DATASET-STORAGE.md](../../docs/DATASET-STORAGE.md)。

## 不能碰的东西

- 测试绝不能把临时文件写进真实数据集；一律用临时目录，测试结束删除 `.txt`、图片、备份/历史/审阅/回收站/归档等产物。也不要读取真实 `runtime/` 里的凭据；测试会把 `RUNTIME_DIR` / `CONFIG_FILE` 等换到临时目录。
- `data/*.csv` 只读（CRLF、`.gitattributes` 标 binary），不要修改或重新编码。
- 运行时状态全部在 `runtime/`，目录整体 gitignore。凭据、缓存、收藏、缩略图、索引不要挪回包根。
- `.caption_bak/`、`.caption_history/`、`.caption_reviewed.json`、`.caption_trash/`、`original/`、`.renaming-*` 都是点开头或独立目录的隐藏产物，训练脚本按 `*.txt`/`*.png` 扫；不要往数据集根目录散落 `.bak` 或临时文件。

## 路径与访问边界

- 路径包含检查统一用 `captionstore.contained_path(root, *parts)`（`realpath` 解析符号链接）；`routes._safe_join` 只是映射为 403 的薄封装。
- 图片定位用目录枚举比对 stem：`routes._resolve_image` / `datasets.image_paths_for_stem` / `datasets._resolve_image_path`。不要用请求里的 stem 拼文件路径。`sanitize_stem()` 拒绝点开头、非法字符与 Windows 保留名（保留名判据只在 `history.is_reserved_name`，精确匹配，禁止前缀匹配 `COM`）。
- `POST /api/reveal` 只接受配置里 `root` / `recent_roots`；`POST /api/env/reveal` 只收固定 id，服务端按配置重算路径；`GET /api/env/check` 忽略任何请求参数，不能用来探测任意路径。
- 图片上传/单删/改名/批量删除/批量改名/工作流加工/格式转换/审阅/索引重建/触发词批量操作都要求目录在配置写白名单（`_writable_root` / `_writable_root_of` / `_writable_body_root`）。字幕保存、历史回滚、备份还原目前只经过路径包含校验，改这些入口前先看 [TODO.md](../../TODO.md) 的白名单决定。
- 读取型只查函数用 `history.find_history()` / `reviewed.load()`，不要调用会 `makedirs` 的 `history_path()` / `history_dir()`，否则只读预览会在数据集里凭空造目录。

## 字幕写入、备份与历史

- 字幕写入唯一入口 `captionstore.save_caption()`：路径包含 → 首次覆盖才写 `.caption_bak/<stem>.txt.bak`（`history.bak_path`，不刷新旧备份）→ 写 `.tmp` 后 `os.replace` → `history.append()`（同样内容不重复记、空文本不记、最多 50 条）。四条写路径（正常保存、历史回滚、触发词前置/移除）都必须走它。
- 备份/历史路径知识只在 `history.py`：`bak_path` / `legacy_bak_path` / `find_bak` / `migrate_baks` / `find_history` / `history_path`。`migrate_baks()` 惰性触发、幂等、目标存在不覆盖、失败只记日志；读取备份一律 `find_bak()` 兼容新旧位置。
- 还原 `api_restore` 从 `.bak` 复制回来，保持“不生成新备份、不记历史”的既有语义；回滚 `api_history_rollback` 是一次新保存（走 `save_caption` 追加历史），时间线定位用 `uid` 不用 `sha`。
- 历史记录 `uid` 唯一（`sha-行号`，`.bak` 固定 `uid="bak"`）；`sha` 只标识内容，回滚会让同一 `sha` 合法出现两次。坏行跳过不拖累整份历史。

## 删除、改名、替换与索引

- 删除只调用 `send2trash`；缺库时 `require_trash` / `delete_stem` 抛 `DatasetError`，路由返回 501，磁盘完全不动。单条伴生文件失败不阻断其余，但不要降级 `os.remove`。
- 批量删除顺序不可换：`require_trash` 预检 → 校验 `batch_id`（`^[A-Za-z0-9_-]{1,64}$`）→ `snapshot_batch()` 复制文件/清单到 `.caption_trash/<batch_id>/`（含 `index.tsv` 原行与审阅时间戳）→ 逐条重校验并 `delete_stem` → `sync_index` 一次 → `reviewed.remove_many()` 清除成功删除项的审阅键（失败返回 `review_error` 不报 500）。快照失败必须中止整批。撤销 `restore_batch()` 目标已存在则跳过记 `conflicts` 并保留快照；恢复索引行只插不覆盖；旧批次用 `send2trash` 清理（缺库不删）。
- 批量改名先预览；执行走 `apply_rename_plan()` 的两步搬动（全部 `old → .renaming-*`，再 `临时名 → new`），不要改回逐条 `rename_stem`（交换型会撞名）。执行前 `_cleanup_renamings()` 尽力还原上次残留；`_move_stem` 搬图片/`.txt`/备份/历史必须走 `history.py` 路径函数。
- 替换图片 `replace_image()` 先算旧 md5，原图移入 `original/`（重名加时间戳），新内容 `.tmp`+`os.replace`，失败回滚原图；支持 `expected_old_md5`；跨扩展名目标已存在拒绝；同 stem 多图片（`image_paths_for_stem` 返回 >1）按冲突跳过不猜。
- `index.tsv` 只在已存在时维护，绝不自动创建（唯一创建入口是显式 `rebuild_index`）；`md5` 是图片文件内容 md5，`number` 等于 stem；关联永远现算 md5，不按行序，不能抹平行序/额外列。`replace_image` 按旧 md5 原地改 md5/ext，找不到就跳过绝不追加；`sync_index` 负责新增补行、删除移除行、改名更新 `number`。
- 格式转换只在 `imageconvert.py` 处理 Pillow 政策；单张先编码到 `runtime/convert_staging/<token>` 并返回真实预览，apply 前校验原图 md5 仍相同；逐字节相同 `no_change` 禁止应用且不清审阅；批量计划只读，执行逐条重校验；成功后 `replace_image` + 清审阅（清标记失败带 `review_error` 不报 500）+ 清缩略图前缀；第一版没有一键撤销，`original/` 是恢复手段。每次打开转换弹窗必须重新选目标格式，不预选不持久化。

## 审阅与格式细节

- `.caption_reviewed.json` 存 `{stem: unix秒}`；**读失败降级为空，写失败必须抛**；取消是删键不是写 false；`remove_many` 没有可删键时不写盘。审阅状态与磁盘灯（未保存/已保存/待标注）正交，不要合并。
- 多帧/多页图默认拦截，显式 `allow_first_frame` 才取首帧；EXIF 方向固化进像素并剥离其他 EXIF/GPS/文本块、保留 ICC；CMYK 带 ICC 优先转 sRGB；16 位灰度按比例到 8 位（不要直接 `convert("L")` 截断）；PNG/WebP 保留透明，JPEG 用背景色铺底；目标扩展名统一 `.png`/`.jpg`/`.webp`（`.jpeg` 规范成 `.jpg`）。

## 回归测试

`tests/test_captionstore.py`、`test_history.py`、`test_datasets.py`、`test_reviewed.py`、`test_imageconvert.py`、`test_routes.py`、`test_invariants.py`、`test_editor_frontend.js`。改动这些模块后必须跑全套测试；涉及删除/还原/页面交互的还要按 [testing.md](testing.md) 做真机验证。
