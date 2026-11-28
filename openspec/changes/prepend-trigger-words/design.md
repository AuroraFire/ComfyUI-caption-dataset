# Design

## Context

- 工具栏（编辑器 card-header）按钮全部绑定在 `app-core.js` 启动区；批量改名弹窗（`app-images.js` 387–545 行）是「弹窗 → 预览 → 确认执行」的现成交互先例，预览接口是 `GET /api/rename/plan`（纯计算），执行接口带 `_writable_root_of`。
- 单文件保存语义：`api_caption_save`（routes.py 1146）= `_ensure_bak`（首次覆盖前备份）→ tmp + `os.replace`（UTF-8、LF、结尾一个换行）→ `hist.append`。批量必须复用同一套，不许再写一份写盘逻辑。
- `_pair(root)` 返回全目录条目（stem / image / has_caption / caption_mtime），批量改名的 scope 枚举与缩略图清理都靠它。
- `_writable_root_of(root)`：写操作白名单，批量改名在用。
- `hist.append` 内容相同不写——「没改动就没有历史噪声」由它内部保证。
- 翻译缓存按句子内容哈希；改句子 = 旧中文命中不了新哈希 = 界面显示未翻译。find-replace 走编辑器保存路径会删旧缓存；批量前置在服务端直写，不经过那条路。

## Goals / Non-Goals

**Goals:**
- 一键 + 预览确认，把「逐张手工前置」变成一次操作
- 与单文件保存完全同构的磁盘语义（备份 / 原子写 / 历史），用户已有的还原手段照常可用

**Non-Goals:**
- 触发词持久化（现填现用，用户已明确）
- 按过滤范围应用（永远整个数据集）
- 翻译缓存清理（孤儿无害，见 D3）
- 从字幕里**移除**触发词（qc 的另一半，不做）

## Decisions

### D1. 纯函数放 routes.py，不新开模块

`_trigger_normalize(raw) -> [str]`（逗号/空白切分、去空、去重、保序）与
`_trigger_prefixed(text, triggers) -> bool`、`_trigger_apply(text, triggers) -> str`
三个小纯函数放 routes.py 模块级，`test_routes.py` 直接 import 测，另经两个接口测集成。
不学 `datasets.py` 给批量改名单开模块——那边的计划函数有查重、补零宽度等复杂度，
这里三个函数不值得一个新文件。

前缀判定的精确定义：取字幕**开头**按 `,` 切块的前 K 块（K = 触发词个数），trim 后
与触发词集合比较，是超集即「已含」。只在开头看（触发改在字幕中部不算，规格写明）、
顺序无关（用户选了「任意顺序」）、大小写敏感（触发词是训练标识符，`Kamonbo` ≠ `kamonbo`）。

### D2. 执行接口逐张走 `_ensure_bak` + tmp/replace + `hist.append`，失败继续

与 `api_caption_save` 完全同构；循环里 try/except 每张，失败记 `{stem, error}` 继续，
最后随响应返回（缩略图清理 / 图片删除的既有先例）。响应带 `{modified, skipped, missing, failed}`。
执行前重算一次分类而不是信任前端传回的预览——两次请求之间文件可能变过。

### D3. 不清理翻译缓存

被改的句子哈希变了，旧中文留在缓存里成为孤儿（无害：命中不了就不会显示）。
find-replace 删旧缓存是因为它在编辑器里有「改了什么」的精确句子清单；批量前置
只知道整段新文本，要精确删就得反推旧句——不值得。孤儿等 `translation_cache.jsonl`
自然滚动。规格不承诺清理。

### D4. 前端复用批量改名的弹窗骨架

`app-images.js` 里批量改名的 modal + plan 渲染 + apply 按钮三段式照搬：
`btnTriggers`（工具栏，放「单词收藏夹」旁）→ 弹窗输入框（逗号分隔）→
`GET /api/triggers/plan` 出三类计数 → 「应用到整个数据集」→ `POST /api/triggers/apply` →
成功后 `loadList()` + 重载当前文件。按钮不进设置弹窗：它是针对当前数据集的高频操作
（AGENTS.md 记忆：常用控件放一级页面）。

**未保存草稿保护**：打开弹窗时不拦，点「应用」时查 `state.unsaved`——非空则 toast
拒绝执行。这样用户可以先看预览再决定去保存，比一进来就拦更顺。

### D5. 空字幕（.txt 存在但内容为空）算「将修改」

前置后内容就是触发词本身，无害且符合「这张图有人管过」的直觉；`_pair` 的
`has_caption` 为 false 才进「无字幕」。

## Risks / Trade-offs

- [整批写坏] 每张有 `.bak` + 版本历史，逐张可还原；执行前预览明示数量。
- [执行中用户关页面] 服务端继续写完（无会话依赖），响应丢失但磁盘一致；历史里可核对。
- [触发词含逗号] 无法表达——逗号就是分隔符。提示文案写明。
- [大小写误判导致重复前置] 判定大小写敏感：`Kamonbo` 与 `kamonbo` 视为不同词，
  用户换大小写重跑会再加一份。文案提示「与上次完全相同的写法才会被跳过」。
- [回滚] 全部是新增接口与按钮：不改既有保存路径，回滚即删除新增代码。
