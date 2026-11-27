# Design

## Context

数据集是「`<stem>.<ext>` + `<stem>.txt`」平铺目录，配对只靠 listdir（`routes._pair()`），
没有任何数据库。围绕 stem 已有四类伴生文件：

| 伴生物 | 位置 | 写入方 |
|---|---|---|
| 字幕 | `<stem>.txt` | `api_caption_save` |
| 备份 | `.caption_bak/<stem>.txt.bak` | `history._ensure_bak`（路径知识只在 history.py） |
| 版本历史 | `.caption_history/<stem>.jsonl` | `history.py` |
| 缩略图缓存 | `runtime/thumb_cache/`，键 = `sha256(root+stem+mtime+size+width)` | `api_thumb` |

另有用户自维护的 `index.tsv`（TSV、LF、UTF-8，列：`# number post_id md5 ext uploaded`）。
实测验证：`md5` 列就是**图片文件内容的 md5**（`0001.jpg` 的 `md5sum` 与行内值一致），
`number` 列与文件 stem 一致。当前活动数据集 `train/dagasi` **没有**这个文件，
所以索引同步必须是「存在才维护」。

读接口的路径防线是三层（`_safe_join` / `_resolve_image` 枚举匹配 / 字符白名单）；
`/api/reveal` 额外要求目标目录在配置白名单（`root` + `recent_roots`，`os.path.normcase` 归一化）。
但现有**写**接口（`api_caption_save`）只校验目录存在，不查白名单——本 change 给写操作
补上这道更严的闸门。

回收站删除需要 `send2trash`，当前 ComfyUI venv 未安装（已实测）。

## Goals / Non-Goals

**Goals:**

- 增、删、改名三类操作各自保证「图片 + 字幕 + 备份 + 历史 + 索引」作为一个整体被搬动
- 删除永远可恢复（回收站），失败方向偏向「不动磁盘」
- 批量改名可预览、可安全处理交换型改名
- 所有逻辑放在可单测的纯函数层（新 `datasets.py`），路由层只做校验与 IO 编排

**Non-Goals:**

- 跨数据集的图片移动 / 复制
- 图片内容编辑（裁剪、转格式）
- 批量删除（一次一张；批量需求出现时再说）
- 正则改名规则（用户没选；规则体系留了扩展位，加一条解析分支即可）
- 缩略图孤儿缓存的即时清理（现有「可达集合」清理入口已覆盖，见 Risks）

## Decisions

### D1: 新增 `datasets.py` 承载全部文件操作逻辑

照搬 `history.py` / `translate.py` 的分层先例：路由层（`routes.py`）只剩参数校验、
白名单检查、调 `datasets.py` 的函数、拼 JSON 响应。`datasets.py` 内分两块：

- **纯函数**（可脱离磁盘测）：文件名消毒、序号分配计算、批量改名计划计算（含
  两步改名排序）、`index.tsv` 的行解析与 diff 计算
- **IO 函数**（吃 root + 计划，做真实搬动）：`add_image`、`delete_stem`、
  `rename_stem`、`apply_rename_plan`、`rebuild_index`

为什么独立成模块而不是塞进 `routes.py`：`routes.py` 已 1878 行且是改动风险最高
的文件；而这套逻辑的关键部分（改名计划、索引 diff）恰恰是最需要表驱动单测的。
测试可以像 `test_history.py` 一样直接 import，不依赖 aiohttp。

### D2: 关联文件搬动以「枚举 + 前缀匹配」实现，路径知识收敛一处

改名/删除时对 `.txt`、`.caption_bak/`、`.caption_history/` 的操作全部走
`history.py` 现有函数（`bak_path` / `find_bak` / `history_path`），**不复制路径拼接**。
`datasets.py` 只需要知道「哪些类别要搬」，不需要知道「每类住在哪里」——
这沿用 §5.14「路径知识只在 history.py 一处」的既有铁律。

删除时的伴生文件集合固定为三类：`.txt`、`find_bak()` 的结果、`history_path()` 的结果。
备份目录用 `find_bak`（新旧两位置兼容）而不是只查新位置——迁移未必跑过。

### D3: 删除走 send2trash，缺库硬失败

`requirements.txt` 加 `send2trash>=1.5`。删除接口在 import 失败时返回明确错误
（「回收站组件未安装，请 pip install send2trash 后重启 ComfyUI」），
**不做任何硬删回退**——宁可让用户装个包，也不能让一次误点变成不可恢复。
每类伴生文件独立调用 `send2trash`，单个失败不阻断其余，失败明细随响应返回
（沿用缩略图清理「单文件失败继续、报失败数」的先例）。

被否决的替代：前端「输入 stem 确认 + os.remove」。确认框挡不住误删已确认的后悔，
而且回收站是 Windows 用户的默认心智。

### D4: 批量改名 = 预览（纯函数计划）+ 执行（两步搬动）

计划是 `[{old_stem, new_stem, kind, conflict}]` 列表，由纯函数算出，前端原样展示。
执行采用**两步改名**：先全部 `old → 临时名`（带运行时唯一前缀，落在数据集内，
如 `.renaming-<n>-<old>`），再全部 `临时名 → new`。临时名以点开头，训练脚本
与 `_pair()` 都不会把它当条目；执行开始前先检查所有临时名可用，中途失败时把
已搬的搬回去（尽力回滚）并报告。

冲突处理：计划内冲突（新名与不参与改名的现存文件撞）在预览标记，执行时跳过；
执行前还会重算一次「计划是否仍与磁盘一致」（预览到执行之间用户可能又动了文件），
不一致的条目跳过并报告，宁可少改也不错改。

被否决的替代：拓扑排序单步改名。两步法不需要图论，逻辑一眼可验证，
且临时文件进不了任何清单，代价只是执行瞬间多一次 rename（本地 SSD 可忽略）。

### D5: `index.tsv` 按 md5 关联，存在才写

同步逻辑不记「0003 对应哪一行」的会话状态——而是操作后**按文件现算**：
对涉及图片算内容 md5，在索引里找 md5 匹配的行。这样：

- 用户手工改过索引（行序、追加列）不会被我们的写法破坏（整文件按原列数重写，
  未涉及行原样保留）
- md5 对不上（图片被外部替换过）时宁可不动那一行，也不猜

写入策略：整文件重写（读全量 → 改涉及行 → 原子写 `.tmp` + `os.replace`），
与 `_save_config` 同一套路。保留文件现有的行尾风格与列数。
「重建索引」是唯一的创建入口，需要显式确认参数（前端二次确认）。

被否决的替代：只更新涉及行的 in-place 改写。TSV 不是定宽的，in-place 改写
要么用临时文件拼回（等价于整文件重写），要么冒截断行的风险。

### D6: 上传用 multipart，逐文件处理

`POST /api/images/add`（multipart/form-data），前端 `<input type="file" multiple>`。
单文件上限交给 aiohttp 的 `client_max_size`（ComfyUI 默认 100 MB / `--max-upload-size`，
单张图远够）；`mimetype` 不作为判据（Windows 浏览器对某些格式给空），**扩展名**
按 `IMAGE_EXTS` 判。多文件时逐个处理、逐个报结果，一个失败不影响其余——
用户挑 10 张总有 1 张重名的场景，全部回滚反而烦人。

自动命名「跳过空洞」用「现算下一个可用序号」而不是维护计数器：扫描现存 stem
的编号后缀取最大值 +1，再与现存文件名查重，撞了就继续 +1。这样连续上传
不会因为中途删过号而踩到已占用的名字。

### D7: 写操作白名单复用 `/api/reveal` 的判据

新增 `_writable_root(request)`：取请求里的 `root`，`os.path.normcase(os.path.abspath())`
后必须落在 `_load_config()` 的 `root` + `recent_roots` 集合内（同一套 normcase 判据），
否则 403。放在 `routes.py`，紧挨 `_dataset_root`。**不**改现有 `api_caption_save` 的
白名单要求（那是行为契约变更，超出本 change 范围；字幕保存仍只要求目录存在）。

为什么读接口不跟着收紧：读已经有三层路径防线，而白名单会让「临时看一个
新目录」变成「先去设置页加配置」，伤害现有工作流。写操作是新的攻击面
（上传、删文件、批量移动），才需要这道闸。

### D8: 前端入口——左栏工具栏两个按钮 + 两个弹窗

- 左栏 `file-toolbar` 加「上传」按钮（触发 file input）与「重命名…」按钮（开批量改名弹窗）
- 单张操作放中栏图片表头：`btnRevealImage` 旁加「✏️ 改名」与「🗑 删除」，
  作用于当前打开的这张——和 `btnRevealImage` 同一作用域心智
- 批量改名弹窗（Bootstrap modal）：规则选择（前缀+补零 / 顺序重编）、参数输入、
  「计算预览」→ 计划表格（旧名→新名、冲突标红）→「应用」
- 删除确认用 Bootstrap modal（Electron 下 `window.prompt` 返回 null，见 §6.6；
  本机 IAB 的 confirm 可用但仍走 modal，统一）显示将删除的文件清单

所有磁盘内容（stem、文件清单）一律 `textContent`，沿用 XSS 约定。

## Risks / Trade-offs

- **[改名/删除留缩略图孤儿]** 缓存键含 stem，旧键永远留盘 → 有意接受：
  现有「可达集合」手动清理已覆盖，AGENTS.md §5.15 明确不做自动清理。
  批量改名完成后的响应里带提示文案，引导用户去设置页清理一次。
- **[上传覆盖冲突时的半覆盖]** 覆盖模式替换图片但旧 `.txt` 仍在 → 有意：
  覆盖同名图常见于「重新导出同编号图」，字幕应保留。冲突信息里说明
  「已有字幕保留」。
- **[两步改名中途崩溃留临时文件]** 执行中 ComfyUI 被杀 → 临时名以 `.renaming-`
  开头，`_pair()` 天然忽略点开头文件；下次执行前先清点本数据集内残留的
  `.renaming-*` 并尝试还原。
- **[index.tsv 被外部程序同时打开]** 整文件重写用 `os.replace`，Windows 上
  目标被占用会抛 → 失败返回明确错误，索引同步失败不回滚文件操作本身
  （文件操作已成功，只报「索引更新失败」让用户重试）。
- **[md5 计算大图慢]** 上传/删除/改名每个涉及图都要读全文算 md5（~1MB/张）→
  只对**涉及操作的那几张**算，不整库扫；批量改名只算参与改名的图。
- **[send2trash 进依赖树]** 新增可选依赖 → `requirements.txt` 注释标明可选性
  与缺库表现，与 `psutil` 的写法一致。

## Migration Plan

纯新增功能 + 一个新依赖，无数据迁移。`index.tsv` 只在已存在时被改写，
且重写前不破坏未涉及行。回滚 = 不用新功能即可，无不可逆状态
（回收站删除本身可恢复）。

## Open Questions

无。索引格式、删除方式、改名规则、上传来源均已与用户确认。
