# 数据集存储、字幕与文件操作

面向改动者。规则摘要见 [../.claude/rules/dataset-safety.md](../.claude/rules/dataset-safety.md)，路径安全与实现位置在本文。用户使用说明见 [../README.md](../README.md)。

## 1. 数据集目录布局

```text
<dataset>/
  <stem>.<ext>                  图片（IMAGE_EXTS：png/jpg/jpeg/webp/bmp/tif/tiff/gif）
  <stem>.txt                    英文字幕（UTF-8，单行或保留段落）
  .caption_bak/<stem>.txt.bak   首次覆盖前的原文备份（点开头，隐藏）
  .caption_history/<stem>.jsonl 版本历史（点开头，隐藏，最多 50 条）
  .caption_reviewed.json        人工审阅标记 {stem: unix秒}
  .caption_trash/<batch_id>/    批量删除的撤销快照（manifest.json + files/）
  .renaming-*                   两步批量改名临时名（点开头）
  original/                     替换图片（工作流加工、格式转换）时的原图归档
  index.tsv                     可选；存在才维护，内容 md5 ↔ 行
```

- 点开头文件与目录让训练脚本按 `*.txt` / `*.png` 扫描时看不到；数据集根目录不应散落 `.bak`。`index.tsv` 列约定为 `# number\tpost_id\tmd5\text\tuploaded`（LF、UTF-8）；`md5` 是图片**文件内容**的 md5，`number` 等于 stem（见 `datasets.py` 模块头与 `test_datasets.py` 的解析/同步用例）。
- 保存的字幕只存英文；中文译文只在 `runtime/translation_cache.jsonl`（见 [RUNTIME.md](RUNTIME.md)），不写回 `.txt`。测试中不得在真实数据集留任何临时产物。

## 2. 路径安全

| 防线 | 实现位置 | 说明与失败场景 |
|---|---|---|
| 路径包含 | `captionstore.contained_path(root, *parts)`（`realpath`） | 解析符号链接与 `..` 后必须仍在 root（或等于 root）内；`routes._safe_join` 将 `CaptionPathError` 映射 403。所有经 HTTP 的字幕/图片/静态文件路径最终走它。 |
| 图片枚举匹配 | `routes._resolve_image`、`datasets.image_paths_for_stem` / `_resolve_image_path` | 不把请求 stem 拼进路径：`listdir` 后比较 stem + 扩展名。`../secret` 匹配不到直接 404。`_resolve_image` 末尾仍调 `_safe_join` 作保险断言。 |
| 文件名消毒 | `datasets.sanitize_stem`、`history._safe_stem`、`history.is_reserved_name` | 新建/改名拒绝点开头名、空名、非法字符清理后为空、Windows 保留名；历史路径对不能消毒的名字兜底 `caption`（避免历史被静默挤进同一个文件）。保留名只认精确 `CON / PRN / AUX / NUL / COM / LPT` 与 `COM1-9 / LPT1-9`，**不能用 `startswith("COM")`**：`ComfyUI_temp_*` 会被整批误判（实测导致上传失败、历史挤进 `caption.jsonl`）。 |
| 只读打开白名单 | `routes.api_reveal` | 会在服务端起 `explorer` 等进程；只接受配置 `root` / `recent_roots`（`normcase` 归一化），否则 403。带 stem 也只取 `basename` 并验证文件在目录内。 |
| 环境检查 | `routes.api_env_check` / `_env_paths` / `api_env_reveal` | `GET /api/env/check` 忽略一切请求参数，路径只由服务端配置推导；`POST /api/env/reveal` 只收固定 item id，路径服务端重算；未知 400、缺失 404、打开失败 500。不能接受任意路径。 |
| 写操作白名单 | `routes._writable_root` / `_writable_root_of` / `_writable_body_root` | 判据与 `api_reveal` 相同（`normcase`）；当前用于图片上传、单删、改名、批量改名/删除/撤销、工作流加工 run/apply、格式转换、审阅、索引重建、触发词 apply/remove。读接口不收紧（临时看新目录不必先设置）。**注意**：字幕保存 `api_caption_save`、历史回滚 `api_history_rollback`、备份还原 `api_restore` 目前只走路径包含校验、不要求配置白名单；这是当前实现事实，是否补齐见 [../TODO.md](../TODO.md)。 |

## 3. 字幕保存、备份与历史

### 3.1 `seps` 段落保真

- 约束：切句同时记录每句之后的原始分隔符；`"".join(s + sep)` 等于 `text.strip()`；`seps` 与 `sentences` 等长；中间缺失分隔符退回一个空格，不能把两句粘成一个词；新末句分隔符为空。
- 为什么/违反后果：数据集字幕可含 `\n\n` 分段；用空格拼接会静默压平段落，逐句视图看不出来，直到训练才显形。前端 `state.seps` 跟着快照、删除、重切、重排同步维护；整句重排时 `seps` 是位置槽留在原位（不跟句子移动），避免凭空补分隔符；`moveInArray` 同步搬 `translations`，否则中文串句。
- 实现：`translate.split_sentences_with_seps()` / `split_sentences()`（处理 `e.g.`、`Dr.` 等缩写和单字母首字母）、`captionstore.caption_envelope(text, cache)`、`editor/core.js: joinSentences` / `splitSentencesClientWithSeps` / `reorderSentences`、`app-core.js: bodyText()`。
- 回归：`tests/test_captionstore.py`（切句/`seps`/译文信封）、`tests/test_editor.py`（切句与分隔符保真）、`tests/test_editor_frontend.js`（`reorderSentences`、`joinSentences`）。

### 3.2 统一存储入口 `captionstore.py`

- 约束：四条写路径（正常保存 `api_caption_save`、历史回滚 `api_history_rollback`、触发词 apply/remove）和五条读路径（取字幕 `api_caption_get`、搜索、历史时间线/diff、触发词分类等）都走 `captionstore` 或对应只读视图；`save_caption()` 内部固定顺序：路径包含 → 首次覆盖备份 → 临时文件 `\n` 写 + `os.replace` → `history.append()`。`caption_envelope(text, cache)` 接受 cache 参数（不读 routes 全局）；模块不 import aiohttp，领域异常由 routes 映射。
- 为什么/违反后果：过去序列散在各路由，错误策略不一（有的丢备份、有的吞写失败）。集中后单条失败可在批量里记 `failed` 不中断。
- 备份：`_ensure_bak()` 只在字幕已存在且 `.caption_bak/<stem>.txt.bak` 尚不存在时复制（`copy2`），后续保存不刷新——“最初原文”要一直可还原；迁移旧根目录 `.txt.bak` 的 `history.migrate_baks()` 在首次触碰备份时惰性调用，幂等、目标存在不覆盖、失败不抛（不阻断保存）。
- 路径知识只在 `history.py`：`bak_dir(create=False)` 默认不建目录；`bak_path` / `legacy_bak_path` / `find_bak`（新位置优先回退旧位置）/ `migrate_baks` / `history_path` / `find_history`。读取备份一律 `find_bak()`，因为迁移未必已跑。
- 写失败：临时写或 `os.replace` 失败清理由调用方看到 `CaptionError("写入失败...")`；历史追加目录创建失败也转 `CaptionError` 以便批量记录。`api_restore` 不走 `save_caption`：从 `.bak` 复制回字幕，保持“不产生新备份、不记历史”的既有语义，只调 `caption_envelope`。
- 回归：`tests/test_captionstore.py`（越界、首次备份、备份不刷新、同内容不重复记历史、atomic/异常、信封）、`tests/test_history.py`、`tests/test_routes.py`。

### 3.3 版本历史与总览

- 历史 JSONL 每条 `{t, sha, n, text}`，全量文本而非 diff（容量小、避免 delta 链损坏；diff 在展示时按需计算）。`MAX_ENTRIES = 50`；`append()` 与最新条相同或文本空则不写；超限才重写文件。坏行跳过不拖累其他行。
- `sha` 标识内容，`uid` 标识事件：`load()` 给每行 `uid = f"{sha}-{line_no}"`；`.bak` 节点 `uid="bak"`、`kind="bak"`。回滚会把旧内容原样再追加，同一 `sha` 合法出现两次；所有选中态、diff 请求、回滚请求必须用 `uid`（`api_history_rollback` 优先按 uid 查找，再兼容 sha）。旧代码按 sha 匹配会同时点亮两个节点、确认框显示错日期、写错内容。
- 回滚是一次保存：`api_history_rollback` 取目标文本后调 `cs.save_caption`（生成备份/原子写/追加历史），时间线保持只追加，不丢中间过程。
- `scan_overview()` 供改动记录总览：只留 `{stem, last_t, count}`，逐行解析 O(1) 内存，不调用 `load()`（后者带完整正文与 uid，500 文件×50 条浪费内存），绝不调用 `history_dir()`/`history_path()`（会 `makedirs`，只读查询不能凭空造 `.caption_history/`）。`find_history()` 只 stat。前端 `shortAgo(ts, now)` 的 `ts` 是秒、`now` 毫秒（唯一换算点；传错会让所有时间显示“刚刚”）。
- diff 只在服务端 `difftext.py` 算（行级 + 词级），浏览器只渲染（`app-history.js`），不要在前端再写一份分叉实现。长行截断由 `MAX_LINE_CHARS` 等常量控制。
- 回归：`tests/test_history.py`、`tests/test_routes.py`、`tests/test_editor_frontend.js`（`shortAgo` 等）。

## 4. 人工审阅与审阅筛选

- 文件 `<dataset>/.caption_reviewed.json`，值 `{stem: unix秒}`。为什么独立于 `.caption_history`：历史是内容变更事件流，50 条上限会被审阅挤占、时间线出现无关节点；审阅是当前状态，取消应删键而不是追加反向记录。放数据集而非 runtime，拷走数据集时状态跟着走。
- 约束：**读失败降级为空 dict，写失败必须抛**（读坏 JSON 不该让编辑器打不开；写不进却显示已审会在重开丢失，是静默失败，比报错难查）。取消是 `pop` 删键，不写 false；文件里只出现已审条目。`save()` 用临时文件 + `os.replace`，不做文件锁（单用户本地工具，前端串行请求）。`remove_many()` 无可删键时不写盘（不凭空建空文件），供批量删除清键；`restore_many()` 供撤销写回时间戳。`_pair()` 每目录只 `load()` 一次，不在循环里重复读同一几 KB JSON。
- 审阅状态与磁盘灯正交：灯看“未保存/已保存/待标注”（`has_caption` 等），审阅看 `.caption_reviewed.json`；“待标注但已审”“有字幕但未审”都是合法组合，不合并。未审不染红（不是错误）。前端筛选 `reviewMatches()`/`normalizeReviewFilter()`/`visibleItems()` 与空态规则见 [ARCHITECTURE.md](ARCHITECTURE.md) §4.6；筛选是纯客户端视图，不新增接口，进度从 `state.items` 算。切筛选清批量勾选；筛选隐藏当前图只 toast 不自动跳走；定位到列表清筛选。
- 回归：`tests/test_reviewed.py`、`tests/test_routes.py`、`tests/test_editor_frontend.js`。

## 5. 图片管理（`datasets.py` + `/api/images/*`）

原则见实现模块头与 `openspec/specs/dataset-image-management/`：

- **删除只进回收站**：`delete_stem()` 逐类调用 `send2trash`（图片、`.txt`、备份、历史各自 try，失败不阻断其余，结果逐类报告）；缺 `send2trash` 由 `require_trash()`/`_send2trash()` 抛 `DatasetError`，路由在动任何文件前返回 501，绝不降级 `os.remove`。单张删除 `/api/image/delete` 不删审阅键（数据集级文件由批量接口处理）。
- **`index.tsv` 存在才维护，md5 关联，绝不自动创建**：`sync_index(root, stems)` 在文件不存在时返回 None；对每个现存图现算 md5 找行，找到改 `number`（rename），命中新图追加一行（`post_id` 留空、列数对齐既有行），图片已不在的 stem 按行删除；读/写失败返回错误不抛回滚文件操作。`rebuild_index()` 是唯一创建入口（显式确认），旧索引按 md5 映射保留 `post_id` 等列元数据、同名重复 md5 只留一次。用户手工调行序/加列不应被抹平。
- **写操作目录白名单**：见 §2（`_writable_root` 等），与 `api_reveal` 同判据。
- **批量改名两步搬动**：`plan_prefix_renumber` / `plan_renumber` / `plan_reorder` 纯计算并标冲突；`apply_rename_plan()` 先全部 `old → .renaming-<time>-<i>-<old>`（伴生文件一起）再 `临时名 → new`。不能逐条 `rename_stem`：交换型 a↔b 逐条会在第一步撞上还没让位的对方（实测 0 条成功）。执行前 `_cleanup_renamings()` 尽力还原上次崩溃残留；`_resolve_image_path(..., allow_hidden=True)` 专供第二步；`_move_stem` 搬图片/`.txt`/备份/历史时调 `history.py` 路径函数。拖拽重排只改顺序并走同一预览/执行流程；`datasets.plan_reorder` 沿用现有数字号段（不从 1 重排），无数字后缀的 stem 不参与换号。
- **替换图片 `replace_image()`**：先算旧 md5 → 原图移入 `original/`（同名加时间戳防覆盖）→ 新内容写 `.tmp` 再 `os.replace`（写失败回滚原图）→ `_rewrite_index_row(root, old_md5, new_md5, new_ext)` 按旧 md5 定位原地改 md5/ext，**找不到就跳过、绝不追加**（否则同编号两行，原 `post_id` 变孤儿）。支持 `expected_old_md5` 防止预览后被替换；同 stem 多扩展名或跨扩展名目标已存在时拒绝/记冲突，不猜。工作流加工 apply 与格式转换复用此函数；成功后清审阅/缩略图（缩略图在路由层做）。
- `add_image()` 上传：文件名消毒；自动编号 `next_auto_stem()` 取现有最大编号 +1 不复用空号（避免新图顶旧编号让 `index.tsv` post_id 错配）；`_existing_pad()` 取数字后缀字面宽度（有前缀 `dog_01` 宽度 2，不是整个 stem 长度）；覆盖需显式参数。`replace_image` / `add_image` / `delete_stem` 路由层统一 `_sync_or_500` 同步索引一次。
- **批量删除可撤销**：`snapshot_batch(root, stems, batch_id)` 在任何 `delete_stem` 前复制选中的图片/`.txt`/备份/历史到 `.caption_trash/<batch_id>/files/`，记录 `manifest.json`：每项 stem/files/reviewed 时间戳 + 命中的 `index.tsv` 原行及位置；空列表不落盘；已有同批次目录拒绝；`purge_old_batches` 只保留最近 3 批并用 `send2trash` 清旧（缺库不清）。`restore_batch()` 目标已存在则跳过并记 `conflicts`、保留快照；无冲突删除快照目录；`_insert_index_rows` 按原位置插回不重复。前端生成 `b<时间>-<随机>` 多 chunk 共用，服务端只验证正则并当目录名（不参与路径解析）；删除撤销不依赖回收站（Python 无跨版本可靠取回接口）。
- 回归：`tests/test_datasets.py`（消毒/保留名/自动命名/改名计划/索引/增删替换/快照恢复）、`tests/test_routes.py`（白名单、批量删除计划只读、501 不动盘、`review_error`、撤销、改名双向）、`tests/test_editor_frontend.js`。

## 6. 图片格式转换

实现 `imageconvert.py`，路由编排 `routes.py`（`/api/image/convert/*`、`/api/images/convert-*`），弹窗 `editor/app-convert.js`。规格见 `openspec/changes/add-image-format-conversion/`（归档后并入 `openspec/specs/dataset-image-management/`）。

- **原地替换，字幕零改动**：目标只允许 PNG / JPEG / WebP，输出扩展名统一 `.png` / `.jpg` / `.webp`（`.jpeg` 转 JPEG 也规范成 `.jpg`）；写盘复用 `datasets.replace_image()`：原图进 `original/`，字幕/备份/历史不动，`index.tsv` 按替换前 md5 原地改 md5/ext。转换成功清审阅（清失败带 `review_error` 不报 500）；第一版没有一键撤销，`original/` 是恢复手段。
- **每次打开必须重新选目标格式，不预选、不持久化**：质量默认 90；WebP 有损/无损开关只在无损时忽略质量；JPEG 透明背景色默认纯白。设置一变旧预览/计划作废。
- **单张暂存，批量只读计划**：单张编码到 `runtime/convert_staging/<token>`（token 32 位十六进制），返回真实前后图/字节数/警告；`apply` 前校验原图 md5 仍是预览时那份；`no_change`（逐字节相同）禁止应用且不清审阅；`discard` 清暂存；旧暂存 24h 清理。批量 `convert-plan` 只读，不改盘不建隐藏目录；批量执行走前端一次一条发 `/images/convert-apply`（便于精确取消与单条失败隔离），每条按文件大小/mtime 签名重校验，变化/缺失/冲突跳过，单条失败不阻断其余。**`mtime_ns` 必须以十进制字符串跨 JSON 传输并原样回传**：当前纳秒时间戳约 1.8e18，超过 JS `Number.MAX_SAFE_INTEGER`（9e15）；用 JSON 数字会被浏览器舍入末尾几十纳秒，后台把未变动的图片误判成 `changed` 跳过。
- **Pillow 政策只在 `imageconvert.py`**：多帧/多页默认拦截，显式 `allow_first_frame` 才取首帧；EXIF 方向固化进像素并剥离其他 EXIF/GPS/文本块，只保留 ICC；CMYK 带 ICC 优先转 sRGB；16 位灰度按比例降到 8 位（不要直接 `convert("L")` 截断）；PNG/WebP 保留透明，JPEG 用背景色铺底。同 stem 多图标记 `duplicate_ext` 冲突不猜。
- 回归：`tests/test_imageconvert.py`（格式/动图/位深/EXIF/透明/无损）、`tests/test_routes.py`（暂存/auth、no_change、只读计划、混合结果、review_error、white list）、`tests/test_editor_frontend.js`。

## 7. 触发词批量前置/移除

- 接口 `/api/triggers/plan`（只读分类）、`/api/triggers/apply`、`/api/triggers/remove`；规格并入 `openspec/specs/caption-editing/`。
- 预览纯计算不改盘；执行前重算分类不信任前端回传；每张走与正常保存相同的 `captionstore.read_caption`/`save_caption` 语义（首次备份、原子写、历史），单张失败收集进 `failed` 不中断整批；写接口要求配置白名单。触发词大小写敏感、只匹配开头块/连续块，不碰字幕中部内容；执行前对每个 stem 读分类，空字幕按文件存在与否判 missing，不使用 `_pair` 的 `has_caption`（size>2）。
- 回归：`tests/test_routes.py` 的触发词相关节、`tests/test_captionstore.py`。

## 8. 其他存储规则

- Windows 保留名/非法字符：见 §2 与 `test_datasets.py` 的 `sanitize_stem` / `is_reserved_name` / `history._safe_stem` 用例；测试名包含 `ComfyUI_temp_*` 前缀保证不会再被前缀匹配误杀。
- `nodes.py` 节点读写字幕与图片的规则由 `tests/test_nodes.py` 自造小图验证（首次取批、保存覆盖不追加、跳过已标注、全部完成短路、字幕目录留空=同目录、列表一致）；它也属于数据集读写模块，规则同样适用。
- 任何测试/调试结束清理 `tests/` 下临时目录与数据集隐藏产物；`tests/run_all.py` 只兜底清理 `tests/cd_*`，不替真实数据集兜底。
- 相关 openspec：`openspec/specs/dataset-browsing/`、`caption-editing/`、`version-history/`、`path-safety/`、`review-marking/`、`dataset-image-management/`、`dataset-nodes/`、`tag-review/`。
