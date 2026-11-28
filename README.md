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

三种引擎可选（百度 / 本地模型 / API），设置页切换，**共用同一份句级缓存**。

### 百度翻译

- 百度翻译 API，签名 `MD5(appid + q + salt + secret)`
- 免费额度约 1 QPS，`guard()` 串行化请求
- **句级磁盘缓存在 `translation_cache.jsonl`**，key 是 `sha256("en\x00zh\x00" + 句子)[:32]`
  - 同一句出现在多张图里只花一次钱
  - 改了英文词，哈希变了，旧中文自动失效（不会误配）
  - `force=true`（「重翻」）跳过缓存并把新结果写回
- 译文**不写回 `.txt`**，字幕文件只存英文，中文纯粹是校对辅助

### API（OpenAI 兼容接口）

走 OpenAI **Chat Completions** 兼容协议：直连 OpenAI，或任何兼容的中转网关，
两者只差接口地址。

- 设置 → 「翻译」组选 **API**，填**接口地址**、**API Key**、**翻译模型名**
  - 接口地址填到 `/v1` 为止（`https://api.openai.com/v1`），不带 `/v1` 的网关也可以
  - 翻译是逐句一个请求，单句失败不中断整批，失败原因直接显示在该句下面
- API Key 只存在服务端 `runtime/openai_config.json`（已 gitignore），界面**永远看不到明文**——
  只显示「存了没有、几位」。留空 = 不改
- 与另两个引擎共用缓存、**不自动互切**：连接没配全时报错并指明缺哪一项，不会偷偷改用百度
- 译文只取回复正文，不做任何后处理

这一套连接**翻译与重新描述共用**，两个用途各填各的模型名（重新描述需要能看图的模型）。

### 本地模型（Hy-MT3-7B）

离线翻译，不联网、不计费。实测（RTX 5060 Laptop 8 GB）：

| 项 | 实测 |
|---|---|
| 模型 | `Hy-MT3-7B-Q4_K_M.gguf`，4.8 GB，纯文本 |
| 加载 | 约 7–10 s（首句含加载） |
| 推理 | 约 1 s/句（进程复用后） |
| 显存 | **约 5.6 GB**（整机已用从 1.7 GB 涨到 7.3 GB） |
| 卸载 | 进程退出后显存完全归还 |

**8 GB 卡上这是硬约束**：ComfyUI 一旦加载了出图模型，本地翻译就装不下。所以：

- **空闲 2 分钟后自动卸载**，显存自动归还（`localmt_idle_timeout` 可改）
- **工具栏就有一对「加载 / 卸载」按钮**，不用开设置：重新描述和翻译都要吃显存，
  两个模型来回切换很频繁。按钮旁的格子显示实时倒计时（`已加载 111s 后卸载`），
  已加载时整条变绿，鼠标停留能看到完整占用数字
- 设置页里也有同一对按钮，两处状态同步
- 加载前预检空闲显存，不够直接报错，不会加载到一半 OOM
- **出图前建议先卸载**，否则会和出图抢显存

**点「重新描述」会自动卸载本地翻译模型**：那两个模型在 8 GB 卡上装不下
（ToriiGate 约 4.6 GB + Hy-MT3 约 5.6 GB > 7.96 GB 上限）。重写开始前会先卸载
本地模型腾出显存，界面上会提示一声。卸载是单向的——重写后不会自动装回，
你下次翻译时模型会自动重新加载（7–10 秒）。

**两个引擎不自动互切**：选了本地而模型不可用时报错并提示可切换引擎，不会
偷偷改用百度——两者输出风格不同（本地更自然、百度更直译），隐式切换会让人
分不清译文来自哪里。

设置页显示模型当前占用的显存。注意 Windows/WDDM 下 `nvidia-smi` 读不到单进程
显存，此时改显示**整机已用**，不会编造一个 0。

### 凭据

凭据存在 `baidu_config.json`（已 gitignore），API **只返回「有没有存、存了几位」**，
不返回 APP ID 或密钥的任何片段。

设置页的两个凭据输入框都遵循同一条规矩：**留空 = 不改**。输入框里显示的
是「已配置 17 位（留空 = 不改）」这样的提示，不是真实值——把真实值或部分
打码的值填进输入框，一旦点保存就会当成新凭据写回文件。后端也会拒绝
任何带 `*` 的值（当成没填），双保险。

### 缩略图缓存

文件列表的缩略图缓存在 `runtime/thumb_cache/`。缓存键包含源图的
mtime 和大小，所以**源图一变（哪怕只改元数据）就会生成新缩略图，旧的留着**。
删图、换数据集目录同理。这些残留不会自动消失。

设置页底部显示当前占用，并有一个「清理可回收项」按钮。清理按**可达集合**判断：

> 扫描当前配置的 `root` + `recent_roots` 下所有仍存在的目录，对每张现存图片
> 按界面实际使用的宽度（160 / 200）重算一遍缓存键。磁盘上有、算不出来的才是残留。

所以**正在用的缩略图一个都不会被删**，多数据集切换也不会互相清掉对方的缓存。
不做自动清理（数据集可能在外置盘上，启动扫盘会让 ComfyUI 启动变慢）。

实测：一个 177 张的数据集约 2 MB。上面那台机器清理前 343 个文件里
有 86 个（25%）是残留，一次清掉 525 KB。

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

**散文数据集用词库辅助；tag 堆砌数据集用下面的 Tag 模式。**

## Tag 审阅模式

这类数据集是整行逗号分隔的 tag（`artist_name, 2girls, long hair, ...`，平均 51 个）。
散文视图会把整行当成一句话、译成一锅粥，所以有专门的审阅模式。

工具栏中间那个 **「Tag 模式」** 按钮切换。**打开文件时按内容自动判断**：
逗号块里短块（≤4 词）占 80% 以上就是 tag 堆砌，自动进 tag 模式；否则保持逐句对照。
手动切过之后就以手动为准，自动识别不再覆盖——否则你切了模式，换个文件又被改回去。

进入后每个 tag 是一个 chip：

```
┌ 1      78 个 tag                          [+ 新增] ┐
│ [artist_name ×] [2girls ×] [long hair ×] [blush ×] │
│ [animal ears ×] [blue eyes ×] [tail ×] …           │
└────────────────────────────────────────────────────┘
```

- **点 chip** 选中，浮条给出 `☆ 收藏` / `←` `→` `置顶` 重排 / `替换为…` / `删除`
- **点 × 直接删**，不用先选中
- **`+ 新增`** 在行尾追加一个 tag，可以打中文查英文候选
- 首尾的 `←` / `顶` / `→` 会置灰，不会点了没反应
- 重排、删除、新增全部可撤销

### 中文释义

每个 chip 里英文右边直接显示中文（`[breasts 乳房 ×]`），**进 tag 模式就自动补**，
不用点任何按钮。

来源是本地 Danbooru 词库，覆盖常见 tag 的 **95%**（78 个 tag 里 74 个）。
词库一个词条可能有多个同义译名（`spread legs` → 张开腿|M字张腿|桃色蹲姿|V字张腿），
chip 上只显示第一个，鼠标悬停能看到完整的。

词库查不到的（画师名、生僻组合词）默认空着。工具栏的
**「机翻补全」** 打开后会用百度翻译补上——注意这是按字数计费的，一行几十个 tag
会攒出真金白银的调用，所以默认关闭。机翻把专有名词原样吐回来时（如 `word → word`）
不当成译文，仍然留空。

tag 模式下工具栏的「翻译本图 / 重翻」会变成 **「补中文 / 重查」**——它们做的是
查 tag 中文，不是整行机翻（65 个 tag 翻成一段是糊的，没意义）。

**磁盘格式一个字符都不变。** 整行原文始终存在 `state.sentences` 里，tag 数组只是
渲染时的临时视图，保存时按原样拼回。所以 `seps` 保真、版本历史、撤销全部照旧。

已知限制：不解析权重语法（`:1.2`）和 `[]`/`{}` 嵌套——实测 177 张里 0 张用到。
不支持拖拽重排，靠浮条按钮移动。

行为契约见 [行为规格](openspec/specs/tag-review/spec.md)；设计取舍记录在 `AGENTS.md` §5.9。

## 重新描述（ToriiGate 重写）

tag 堆砌的 caption 不符合 Krea 练 LoRA 的散文式要求。编辑器工具栏的
**「重新描述」** 按钮会把当前图交给 ToriiGate 多模态模型，按提示词重写成
散文，结果作为**未保存草稿**回填——你润色后点「保存」才落盘，磁盘全程不动。

按钮旁有 **「人物 / 画风」** 切换，对应两份工作流的提示词：

- **人物**：禁止点名物种/角色，只描述特征（让触发词去学身份）
- **画风**：必须点名物种/生物类型（把画风从题材里剥出来，保留内容词）

**生成后端**在 设置 → 「生成」组里选（改完点「保存设置」生效）：

- **本地模型**（默认）：本机加载 ToriiGate，占约 4.6 GB 显存
- **API**：请求发往 OpenAI 兼容接口，本机不占显存，也不会卸载本地翻译模型；
  模型名填在同一个组里，接口地址与 API Key 用「翻译」组里 API 连接那一套

两种后端用同一套提示词、同一套图片缩放、同一条输出清洗链，只是谁来生成不同。

本地后端每次点击都起一个**一次性子进程**：加载 ToriiGate（约 20–40s）+ 推理，跑完
进程退出、显存全部归还——所以「跑完释放显存」是天然的，代价是每张都要重新
加载。加载期间按钮会转圈、同一时刻只允许一次重写。

重写是**纯视觉**的：不读旧 caption，旧 tags 里的作者名不会自动
保留，物种/角色名遵守所选提示词的规则。批量重标请回画布用那两个 workflow。

### 触发词批量前置

工具栏的 **「触发词」** 按钮把触发词一次前置到**整个数据集**所有字幕的开头：
填词（逗号分隔，不持久化）→ 预览三类计数（将修改 / 开头已含跳过 / 无字幕跳过）→
确认执行。开头已含这批词（任意顺序）的自动跳过，重复执行不会出现两份；
每张先做首次备份（`.caption_bak/`）并记一条版本历史，误操作可逐张还原。
触发词是训练标识符，不会被翻译。当前图有未保存改动时会拒绝执行，防止草稿被覆盖。
填好的词也可以**从开头移除**（前置的逆操作）：只动开头连续匹配的块——打错触发词时
只填错词即可单独收回，正确词不动；字幕中部碰巧同名的词不会受伤。

### 个性化提示词

设置弹窗里的「重新描述提示词」可以改**系统 / 人物 / 画风**三段提示词。
默认值在代码里（和 workflow 对齐、被测试锁定），你改的内容存进
`recaption_prompts.json`（已 gitignore），作为**覆盖**：留空 = 用默认、
删键或点「恢复默认」= 回退默认。改完下次点「重新描述」即生效，**无需重启**。

注意：提示词管不住模型（ToriiGate 会以 "The image features..." 开头、点名物种、
塞评价句）。真正的兜底是后端那条 `CaptionClean` 清洗链，它**不随提示词改动**——
个性化只影响模型「往哪写」，不影响最终清洗结果。

行为契约见 [行为规格](openspec/specs/image-recaption/spec.md)；清洗链的不变量记录在 `AGENTS.md`。

## 查找替换（当前文件）

工具栏 **「查找替换」**（或 `Ctrl+H`）在**当前这一张**的英文里查找替换，
不跨文件——跨文件的批量替换是写 N 个 `.txt` 的危险操作，暂不做。

```
查找: [long hair     ]   [ ] 区分大小写        3 处
替换为: [fur         ]
全部替换会改动 3 处：
  #1  long hair
  #2  long hair
  #3  long hair
[上一处] [下一处] [替换] [全部替换]
```

- **子串匹配**：输入什么就换什么（`hair` 能命中 `long hair` 里的 `hair`），
  不像左侧搜索框那样按词首匹配——搜索是找图，替换是精确改字。
- **上一处 / 下一处** 在当前句上描橙边并滚进视野，回车 = 下一处。
- **全部替换先预览**：列出前 8 处，确认才改。
- 替换会改动英文，所以**被改句子原来那条中文会清空**（界面 + 磁盘缓存一起清），
  避免留着作废的旧译误导人。整次替换是一次撤销，`Ctrl+Z` 可整体退回。

## 词汇收藏夹
有两处入口，共用同一份数据：

- **工具栏「单词收藏夹」**：独立面板，只浏览/检索。点词**复制英文**，× 移除
- **替换弹窗里那块**：选词后点浮动条的 ☆ 打开，点收藏词**填入替换框**

共同的规则：

- 选中词/短语后点浮动条的 ☆；弹窗里的原词、候选词和输入框英文也能收藏
- **候选词和英文原词支持右键直接收藏**；左键仍是填入替换框/选中
- 短语保留中间标点和原始空格，不包含最后一个词后面的标点
- **每条收藏都带中文释义**：列表里英文下面显示一行中文，搜索也能用中文
  （记得「那个词是『头发』」但拼不出来时，直接搜「头发」）
- 中文来源：Danbooru 词库命中就用它的人工译名，查不到再走机器翻译
- 收藏按最近使用排序；两处都支持搜索，× 可以移除单条
- 收藏存在 `favorites.json`（已 gitignore），不随数据集目录移动

`favorites.json` 里每条形如 `{"text": "long hair", "zh": "长头发", ...}`。
老版本存的收藏没有 `zh` 字段，加载收藏夹时会在后台分批补上（每次最多 8 条，
补不到中文的保持为空，不会反复重试）。

## 以文搜图（`/api/search`）

文件列表那个搜索框现在同时搜**编号**和**字幕正文**，就地过滤列表（结果仍按编号排序）。

- **词首匹配**：`tail` 命中 tail / tails / tail_raised，不命中 retail / detail；
  `search` 不命中 research。靠前面那个 `(?<![a-z0-9])` lookbehind——
  没有它，搜什么都能出一堆无关图，比搜不到更糟。
- **中文查询走两条路取并集**：
  ① 用 `translation_cache.jsonl` 反查（只覆盖已翻译过的句子）；
  ② 先把这个中文词翻成英文，再去搜英文原文 —— 没翻译过的图也能命中。
  提示行会写清楚这次走了哪条路，别让人以为「只有 2 张」就是全部。
- **不提索引**：一个几十张的数据集只有 60 个 `.txt`、21 KB，每次现读全文只要几毫秒。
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

## 改动记录（跨文件）

顶栏「改动记录」列出**整个数据集里改过哪些图**，按最近改动时间倒序。

审 177 张时真正想知道的是「我今天改了哪几张」「刚才改的是哪个」——以前只能逐个文件
点开看。这个清单就是回答那两个问题的。

- 每条显示：编号、相对时间（`5 分钟前`）、改动条数
- **未保存**徽章 = 本次会话改过但还没落盘（黄色，比「已备份」更需要注意）
- **已备份**徽章 = 磁盘上有备份。注意这只说明历史上保存过，**不代表现在有没有改动**
- 点一条直接跳到那张图
- 文件被外部删掉时显示「文件已不存在」，不可点

**它只读**：不回滚、不预览差异。要看某一版具体改了什么、要回滚，用编辑区页脚的
「版本历史」——那里有双栏差异对比。两个入口分工不同，别混。

```
GET /caption-editor/api/history/overview?root=<dir>   body: {unsaved: ["001", ...]}
→ {ok, items:[{stem, last_t, count, backed_up, unsaved, missing}], files, total}
```

只扫 `.caption_history/` 下的记录，**不读字幕正文**（总览只要时间戳和条数）。
历史目录不存在时返回空列表，且**不会**替你创建那个目录。

## 编辑器状态语义

| 灯 | 含义 |
|---|---|
| 🟠 橙 | 有未保存的改动（英文与磁盘不一致） |
| 🟢 绿 | 已保存 |
| ⚪ 灰 | 还没有字幕 |

橙色是瞬时状态。撤销回原状会自动变绿（比对 `savedText`）。

**段落保真**：编辑器把英文存成句子数组，但磁盘上是一整段文本。每句后面原本跟的
分隔符（空格 / `\n` / `\n\n`）会一起保存成 `seps`，保存时拼回去 —— 写死
`" ".join` 会把多段落 caption 的空行压平。样本是 0/60 含空行，所以这个洞
一直没暴露；但压平后的段落是训练时才会显形的损坏，看不出、但会影响结果。
`split_sentences_with_seps()` 保证 `"".join(s + sep) == text.strip()` 恒成立。

**还原初始版本 → 版本历史**：状态栏的「版本历史」打开时间线弹窗（左边竖排圆点，
右边双栏差异）。版本存在数据集内的 `.caption_history/<stem>.jsonl`，跟着数据集走。

- 每次保存追加一条，**内容相同不记**（保存但没改动不会制造噪声）
- 每个文件最多保留 `MAX_ENTRIES = 50` 条，超了丢最旧的；只有真的裁剪时才重写文件
- 备份（首次覆盖前的快照）作为**最早的一条**挂在时间线上，不用另找入口
- 回滚本身也是一次保存记录，所以回滚后仍能再退回刚才的状态
- 差异在服务端算（`difftext.py`），前端只渲染 —— 浏览器里再写一份 diff
  就会多出一处没有测试覆盖的实现
- 行级 LCS，删+增会合并成一行 `replace`，并附**词级标注**：改一个词就只高亮那个词，
  而不是整行标红

每句的三个操作：

- **清中文** — 只清译文，英文保留；同时调 `/api/translations/forget` 让缓存失效
- **删整句** — 英文+中文一起删，有确认框
- **重翻这句** — 强制忽略缓存

## 备份文件在哪

首次覆盖一个字幕时，原文件会被复制一份。备份**不在数据集根目录**，而在：

```
<dataset>/.caption_bak/<stem>.txt.bak
```

数据集处理好之后可以直接打包训练——根目录只有 `*.png` 和 `*.txt`。
`.caption_bak/` 和 `.caption_history/` 都以点开头，按 `*.txt` 扫训练数据的脚本
不会误入（shell glob 本来就不匹配点开头的目录）。

老版本留下的根目录 `.bak` 会自动迁进去：下次保存、打开列表或还原时触发。
迁移幂等、不覆盖已有备份、不删任何内容，可以放心重跑。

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
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_editor.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_routes.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_tagdict.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_history.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_favorites.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_nodes.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_recaption.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_localmt.py

# 前端纯逻辑（node vm + DOM 打桩，不起 ComfyUI、不用真浏览器）
node custom_nodes/ComfyUI-caption-dataset/tests/test_editor_frontend.js
```

其中 editor / tagdict / history / favorites / recaption / localmt / openai_client
这 7 套不依赖 torch，系统 Python 加 `pip install pillow httpx` 就能跑，适合在 CI 上用。

`test_editor.py` 覆盖切句、**分隔符保真**、缓存、百度签名、HTTP 错误路径、缓存管理；
`test_routes.py` 覆盖路径越界防护、字幕读写、`seps` 往返、`.bak` 语义与还原、
译文管理接口、导出格式、以文搜图、`/reveal` 路径白名单、**版本历史三接口**、
**收藏夹接口与中文补全**；
`test_tagdict.py` 覆盖词库加载、前缀搜索、中文搜索、别名解析、中文覆盖率、边界；
`test_history.py` 覆盖历史写入去重、容量裁剪、stem 越界防护、`.bak` 视图、
行级/词级 diff、CRLF 归一；
`test_favorites.py` 覆盖收藏去重、首次文本保留、中文释义（含老数据补全不覆盖已有）、
使用排序、删除、损坏文件降级；
`test_nodes.py` 覆盖断点续跑取批、整文件覆写不追加、全部完成时的短路、字幕目录缺省；
`test_recaption.py` 覆盖提示词覆盖回退、泄露名改写、清洗链与 caption-clean 逐字一致；
`test_localmt.py` 覆盖模型缺失报错、假 worker 的生命周期协议、空闲/崩溃自愈、
两引擎共用缓存；
`test_openai_client.py` 起本地假 HTTP 服务，覆盖 Chat Completions 协议路径、
各类状态码的可读说明、错误文本不含 Key、超时/连不上、API Key 存取；
`test_routes.py` / `test_recaption.py` 另有 API 引擎与 API 重新描述后端各一节（全部打桩，不发真实请求）；
`test_editor_frontend.js` 覆盖词干归一、搜索过滤、状态灯、XSS 回归、`joinSentences`、
跨句选词清理、收藏列表的中文显示与中文搜索、独立收藏夹面板、
Tag 切分与拼回（含转义括号）、tag 模式自动识别、tag 重排边界。

前端代码分两个文件，测试按 `index.html` 的同样顺序加载，共享一个沙箱：

| 文件 | 内容 | 特点 |
|---|---|---|
| `editor/core.js` | 切句/拼接、词区间、替换、路径压缩、收藏键 | 纯函数：无 DOM、不读 `state`、不异步 |
| `editor/app.js` | 其余全部前端逻辑 | 状态、渲染、事件、网络 |

Python 各套用假 client，不联网、不消耗百度额度；`test_tagdict.py` 只读本地 CSV。

`test_nodes.py` 现在自己生成测试图片，不再依赖任何本机目录。

## 目录结构

```
ComfyUI-caption-dataset/
├── __init__.py          # ComfyUI 入口：导出三个节点 + 挂载路由
├── nodes.py             # 三个节点
├── routes.py            # 全部 HTTP 接口
├── recaption.py         # 子进程：ToriiGate 重新描述
├── translate.py         # 百度翻译 + 切句 + 缓存 + 三个引擎共用的批处理
├── openai_client.py     # OpenAI 兼容接口客户端（翻译引擎「API」+ 重新描述后端「API」）
├── localmt.py           # 本地翻译引擎生命周期
├── localmt_worker.py    # 子进程：加载 GGUF
├── history.py  difftext.py  tagdict.py  favorites.py
├── editor/              # 编辑器网页（含本地化的 Bootstrap）
├── js/                  # 画布扩展（WEB_DIRECTORY）
├── data/                # 只读词库 CSV
├── tests/               # 9 套测试
├── runtime/             # 运行时状态，不入库（见下）
├── docs/                # 设计与发布文档
├── openspec/            # 行为规格
├── config.example.json  # 配置示例
└── requirements.txt
```

**`runtime/` 里放什么**：`editor_config.json`（你选的数据集目录）、
`baidu_config.json`（百度凭据，**明文**）、`translation_cache.jsonl`、
`favorites.json`、`thumb_cache/`。整个目录已 gitignore，**升级或迁移时不要
把里面的文件挪回包根**——那会绕开忽略规则。老版本升级后，第一次启动会自动
把包根下的旧状态文件搬进 `runtime/`。

---

## 关于 AI 参与

这个项目的代码和文档主要由 AI 编程助手生成，我负责提需求、审查、测试和
最终决策。如实写在这里，因为：

- **每一样都跑过测试。** 9 套测试约 3700 行，覆盖切句、分隔符保真、路径安全、
  版本历史、前端纯逻辑。`AGENTS.md` 记录了每个踩过的坑和为什么那样修。
- **边界是写明的。** `AGENTS.md` 第 9 节列了所有还没做的事，没有假装做完了。
- **有人回应。** 我不能保证一次写对，但能保证 issue 有人看。

发现明显是 AI 幻觉产出的错误代码，欢迎直接指出——这是最有价值的 issue。
