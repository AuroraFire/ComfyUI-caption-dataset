# ComfyUI-caption-dataset

批量生图字幕（数据集 caption）工具：断点续跑 + 散文式提示词的翻译对照编辑器。

> 改代码之前先读 [AGENTS.md](AGENTS.md)：文件地图、核心不变量、前端陷阱、改动流程。
> 这份 README 面向使用者，那份面向改动者。

## 组成

### 节点（`nodes.py`）

| 节点 | 作用 |
|---|---|
| `CaptionDatasetLoader` | 按文件系统状态断点续跑：非空 `.txt` 视为已完成，跳过 |
| `SaveCaptionText` | 整文件覆盖（上游 `SaveStringToTextNode` 是 append，会越跑越长） |
| `CaptionProgressReport` | 输出已标注 / 待标注数量 |

进度不存游标文件，**以磁盘为准**。删掉某个 `.txt` 就重新排队那一张。

### 字幕编辑器（`editor/`，挂在 ComfyUI 自己的 8188 端口）

- `/caption-editor` — 三栏编辑器：文件列表 / 图片 / 英文-中文逐句对照
- `/caption-editor/manage` — 译文管理：搜索、编辑、删除、导出台账

入口：画布上可拖拽的「字幕编辑器」浮动按钮，或 `Ctrl+Alt+E`。
编辑器以全屏浮层 iframe 嵌在 ComfyUI 内，**不会打开外部浏览器**
（Desktop 是 Electron，`window.open` 会被交给系统浏览器，所以弃用）。

画布扩展只有 `js/caption_editor_hotkey.js` 一个文件。`WEB_DIRECTORY` 必须指向
`./js`，否则 `editor/vendor/` 里的 Bootstrap 会被注入到 ComfyUI 前端执行。

## 翻译

- 百度翻译 API，签名 `MD5(appid + q + salt + secret)`
- 免费额度约 1 QPS，`guard()` 串行化请求
- **句级磁盘缓存在 `translation_cache.jsonl`**，key 是 `sha256("en\x00zh\x00" + 句子)[:32]`
  - 同一句出现在多张图里只花一次钱
  - 改了英文词，哈希变了，旧中文自动失效（不会误配）
  - `force=true`（「重翻」）跳过缓存并把新结果写回
- 译文**不写回 `.txt`**，字幕文件只存英文，中文纯粹是校对辅助

凭据存在 `baidu_config.json`（已 gitignore），API 只返回是否已配置，不返回密钥。

## 词库（`tagdict.py` + `data/`）

替换弹窗里「这个词还能怎么说」和「打中文查英文」走本地 Danbooru 词库，离线可用。

| 文件 | 内容 |
|---|---|
| `data/danbooru.csv` | 140,782 条 tag、类型、热度、别名（3.5MB） |
| `data/Tags-zh-full-pack.csv` | 10,633 条中文对照（324KB） |

- 来源：`a1111-sd-webui-tagcomplete` 的 tags 目录（从本机 `.disabled/ComfyUI-WebUI-Prompt-Bridge` 复制）
- **首次搜索才加载**（实测 0.21s），不拖慢 ComfyUI 启动；之后全量驻留内存
- 搜索 5ms；排序 = 正名前缀 → 别名前缀 → 正名包含 → 中文包含，同档按热度降序
- 别名解析：`boobs` / `tits` / `breast` 都指向 `breasts`
- 中文覆盖：**热度前 3000 的 tag 有 91.8% 带中文**，缺的是 `striped_clothes`、`^_^` 这类

接口：

```
GET /caption-editor/api/tags/search?q=乳房&limit=12   # 中英文都行，自动判断
GET /caption-editor/api/tags/lookup?name=boobs        # 单条精确 + 别名解析
GET /caption-editor/api/tags/info                     # 词库规模
```

**只用于散文式字幕的用词辅助**，不是 WebUI 那种按逗号切 tag 的分块编辑器：
本机数据集多数是完整英文句子（kambo_v2 60/60 全是散文），按逗号切会切成半截句子。

## 以文搜图（`/api/search`）

文件列表那个搜索框现在同时搜**编号**和**字幕正文**，就地过滤列表（结果仍按编号排序）。

- **词首匹配**：`tail` 命中 tail / tails / tail_raised，不命中 retail / detail；
  `search` 不命中 research。靠前面那个 `(?<![a-z0-9])` lookbehind——
  没有它，搜什么都能出一堆无关图，比搜不到更糟。
- **中文查询走两条路取并集**：
  ① 用 `translation_cache.jsonl` 反查（只覆盖已翻译过的句子）；
  ② 先把这个中文词翻成英文，再去搜英文原文 —— 没翻译过的图也能命中。
  提示行会写清楚这次走了哪条路，别让人以为「只有 2 张」就是全部。
- **不提索引**：kambo_v2 只有 60 个 `.txt`、21 KB，每次现读全文只要几毫秒。
  上到几千张再考虑按 mtime 缓存。
- 列表视图显示命中片段（单行省略），缩略图视图塞不下就给左侧色条 + tooltip。
- **搜完右侧逐句对照同步高亮**：命中的英文词闪 3 下橙色（1.8s）后停在浅橙底上；
  中文在 `textarea` 里没法只给几个字上色，改成整句描边 + 行首 tooltip。
  闪完必须留在终态，否则用户滚到这句时会以为没命中。
  深色主题用单独的 `word-hit-blink-dark` —— `animation-fill-mode: forwards`
  的终态帧优先级高于普通声明，只写 `background` 会被盖回去（会变成浅灰字压浅橙底）。

```
GET /caption-editor/api/search?root=<dir>&q=tongue
→ {stem, snippet, field: en|zh|name, hits, en_query, en_source, stems: [...]}
```

## 打开资源管理器（`/api/reveal`）

设置弹窗里数据集目录旁的 📂 打开整个目录；图片卡片表头的 📂 在资源管理器里
直接选中当前这张图（改文件名、对比同名字幕都用得上）。

**安全约束**：这个接口会在服务端机器上启动进程，所以路径只认配置里的
`root` 和 `recent_roots`，不接受请求带来的新路径 —— 否则就等于给了
「让 ComfyUI 代你打开任意目录」的能力。虽然现在只监听 127.0.0.1，
但哪天有人加 `--listen 0.0.0.0` 这条就成了漏洞。`stem` 也要过 `basename`，
拼不出目录外的路径。

```
POST /caption-editor/api/reveal  {path: "<已在配置里>", stem?: "001.png"}
→ {ok: true, path, selected}      配置外 → 403；路径不存在 → 404
```

## 编辑器状态语义

| 灯 | 含义 |
|---|---|
| 🟠 橙 | 有未保存的改动（英文与磁盘不一致） |
| 🟢 绿 | 已保存 |
| ⚪ 灰 | 还没有字幕 |

橙色是瞬时状态。撤销回原状会自动变绿（比对 `savedText`）。

**段落保真**：编辑器把英文存成句子数组，但磁盘上是一整段文本。每句后面原本跟的
分隔符（空格 / `\n` / `\n\n`）会一起保存成 `seps`，保存时拼回去 —— 写死
`" ".join` 会把多段落 caption 的空行压平。kambo_v2 是 0/60 含空行，所以这个洞
一直没暴露；但压平后的段落是训练时才会显形的损坏，看不出、但会影响结果。
`split_sentences_with_seps()` 保证 `"".join(s + sep) == text.strip()` 恒成立。

**还原初始版本 → 版本历史**：状态栏的「版本历史」打开时间线弹窗（左边竖排圆点，
右边双栏差异）。版本存在数据集内的 `.caption_history/<stem>.jsonl`，跟着数据集走。

- 每次保存追加一条，**内容相同不记**（保存但没改动不会制造噪声）
- 每个文件最多保留 `MAX_ENTRIES = 50` 条，超了丢最旧的；只有真的裁剪时才重写文件
- `.bak`（首次覆盖前的快照）作为**最早的一条**挂在时间线上，不用另找入口
- 回滚本身也是一次保存记录，所以回滚后仍能再退回刚才的状态
- 差异在服务端算（`difftext.py`），前端只渲染 —— 浏览器里再写一份 diff
  就会多出一处没有测试覆盖的实现
- 行级 LCS，删+增会合并成一行 `replace`，并附**词级标注**：改一个词就只高亮那个词，
  而不是整行标红

每句的三个操作：

- **清中文** — 只清译文，英文保留；同时调 `/api/translations/forget` 让缓存失效
- **删整句** — 英文+中文一起删，有确认框
- **重翻这句** — 强制忽略缓存

## 踩过的坑

1. **`RouteTableDef.route()` 是装饰器工厂**：`table.route(m, p)(handler)`。
   传三个参数报 `TypeError`，`add_route` 根本不存在。
2. **静态资源要用 `{name:.+}`**：`{name}` 只匹配单段，`vendor/bootstrap.min.css` 会 404。
3. **httpx 用 `status_code` 不是 `status`**；`Response.json()` 不接受 `content_type`
   （那是 requests 的参数）。
4. **Electron 不支持 `window.prompt()`**：调用直接返回 null，表现为「点了没反应」。
   一律用 Bootstrap 弹窗。
5. **`window.open()` 会开系统浏览器**：改用同页全屏浮层 + iframe。
6. **`beforeunload` 会拦住程序化导航**：离开前必须先 `allowLeave = true` 并移除监听，
   否则导航永远挂着（IAB 里表现为 `ERR_ABORTED`）。
7. **file list 的橙灯语义**：曾经用「磁盘上有 `.bak`」表示橙，结果点保存反而变橙。
   `.bak` 只说明历史上保存过，与「当前有没有未保存改动」是两件事。
8. **`-webkit-line-clamp` 不能直接用在 `<td>` 上**：配 `max-width:0` 会让 table-cell
   宽度塌缩，整句竖排成一个字母一行。要套一层 div。
9. **正则没有 `.split` 方法**：`en.split(WORD_SPLIT)`，不是 `WORD_SPLIT.split(en)`。
10. **`custom_nodes/` 被 ComfyUI 主仓 gitignore**：本仓库是独立 git 仓库，
    必须在插件目录里 `git init` 才有版本控制。

## 测试

```bash
# 用 ComfyUI 的 venv
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/test_editor.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/test_routes.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/test_tagdict.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/test_history.py

# 前端纯逻辑（node vm + DOM 打桩，不起 ComfyUI、不用真浏览器）
node custom_nodes/ComfyUI-caption-dataset/test_editor_frontend.js
```

`test_editor.py` 覆盖切句、**分隔符保真**、缓存、百度签名、HTTP 错误路径、缓存管理；
`test_routes.py` 覆盖路径越界防护、字幕读写、`seps` 往返、`.bak` 语义与还原、
译文管理接口、导出格式、以文搜图、`/reveal` 路径白名单、**版本历史三接口**；
`test_tagdict.py` 覆盖词库加载、前缀搜索、中文搜索、别名解析、中文覆盖率、边界；
`test_history.py` 覆盖历史写入去重、容量裁剪、stem 越界防护、`.bak` 视图、
行级/词级 diff、CRLF 归一；
`test_editor_frontend.js` 覆盖词干归一、搜索过滤、状态灯、XSS 回归、`joinSentences`。

Python 各套用假 client，不联网、不消耗百度额度；`test_tagdict.py` 只读本地 CSV。

`test_nodes.py` 需要一个已存在的测试目录 `kambo_test`，默认跑不起来是正常的。
