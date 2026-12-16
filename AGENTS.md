# AGENTS.md — ComfyUI-caption-dataset

给在这个仓库里干活的 AI / 协作者看的。**README 面向用户**（功能怎么用），
这份面向改动者（改之前必须知道什么）。

---

## 1. 这是什么

ComfyUI 自定义节点包，两件事：

1. `nodes.py` — 三个节点，给批量生图做字幕断点续跑
2. `editor/` — 挂在 ComfyUI 自己 8188 端口上的字幕校对网页

**当前分支状态**：`dev` 比 `main` 领先 8 个提交，**没有配置 remote**（纯本地仓库）。
提交前先确认在哪个分支：`git branch --show-current`。

**规格驱动**：行为契约在 `openspec/specs/`，新功能走 `openspec/changes/`。见 §7.0。

---

## 2. 文件地图

**目录分层**（源码 / 测试 / 运行时状态 / 文档分开，别再把任何一类混进别的层）：

```
ComfyUI-caption-dataset/
├── __init__.py          # ComfyUI 入口：导出节点 + 挂路由。WEB_DIRECTORY 必须 "./js"
├── nodes.py             # 三个节点（ComfyUI 只从包根加载它）
├── routes.py  recaption.py  translate.py  localmt.py  localmt_worker.py
├── history.py  difftext.py  tagdict.py  favorites.py  datasets.py  reviewed.py
├── editor/              # 编辑器网页（由 routes.py 静态提供，不进 WEB_DIRECTORY）
├── js/                  # 画布扩展（WEB_DIRECTORY 指向这里）
├── data/                # 只读词库 CSV
├── tests/               # 全部测试；HERE=tests/，PKG=包根
├── runtime/             # 运行时状态，整个目录 gitignore（只留 .gitkeep）
├── docs/  openspec/     # 文档与规格
├── AGENTS.md  README.md  LICENSE  requirements.txt  config.example.json
```

**为什么实现模块不塞进子包**：ComfyUI 只在启动时 import 包根的
`__init__.py`，`WEB_DIRECTORY`、`routes.py` 的运行时状态、`recaption.py` /
`localmt_worker.py` 的子进程路径全靠 `__file__` 推导。把它们搬进
`caption_dataset/` 子包要同时改 20+ 处路径与全部测试的导入，收益只是好看，
风险是弄坏用户已装好的凭据与缓存。分层用「tests / runtime / docs 三类分出去」
已经足够，剩下的实现模块留在包根是有意的取舍。

| 文件 | 职责 | 改动风险 |
|---|---|---|
| `nodes.py` | 三个节点 | 低，但改了要跑 `test_nodes.py`（自己生成测试图，无外部依赖） |
| `routes.py` | 全部 HTTP 接口 + 缩略图缓存清理 | **高**：路由与 HTTP 适配；路径包含委托 `captionstore.contained_path` |
| `recaption.py` | 子进程：ToriiGate 重新描述单张图 + CaptionClean 清洗链 + 提示词覆盖 | 中：唯一新推理代码，改提示词/清洗要同步测试 |
| `translate.py` | 百度翻译 + 切句 + 磁盘缓存 + 本地引擎批处理入口 | 中：切句影响保存 |
| `localmt.py` | 本地翻译引擎生命周期：惰性启动、空闲卸载、显存测量 | 中：子进程管理 + Windows PDH |
| `openai_client.py` | OpenAI Chat Completions 兼容客户端：`chat()` 是唯一出口（翻译引擎「API」与重新描述后端「API」共用）+ API Key 存取 | 中：**真实计费**，测试必须整段打桩；见 §5.23 |
| `comfy_client.py` | 调用本机 ComfyUI 的 API 格式工作流：模板校验/依赖裁剪/槽位解析/上传/提交/轮询/取图 | 中：**不 import 任何 ComfyUI 模块**；见 §5.24 |
| `localedit.py` | 局部编辑：区域校验、mask/标记图渲染、prompt 组装、区域外合成 | 中：坐标来自前端，校验与合成必须单测；见 §5.24 ⑮ |
| `imageconvert.py` | 图片格式转换：选项校验、只读检查、Pillow 编码、EXIF/ICC/透明/动图/位深策略 | 中：格式语义集中在此；见 §5.19.1 |
| `localmt_worker.py` | 子进程：llama.cpp 加载 GGUF，stdin/stdout 行协议 | 中：**协议通道隔离见 §5.10** |
| `history.py` | 版本历史存取 + 跨文件改动总览扫描 | 中：uid 语义见 §5.3；`scan_overview` 只读勿建目录 |
| `captionstore.py` | 单字幕存储：路径包含校验、读取、保存（备份+原子写+历史）、信封（切句+译文） | 中：四条写路径共用，领域异常映射在 routes；见 §5.30 |
| `difftext.py` | 行级 + 词级 diff | 中：只此一份实现 |
| `tagdict.py` | Danbooru 词库 | 低 |
| `semantic.py` | 语义检索：Ollama 嵌入 + 增量向量索引 + 后台构建 + 混合检索 | 中：可选增强，**语料必须含中文**；见 §5.26 |
| `similarity.py` | 图像相似度：嵌入索引缓存、余弦分数、单链接重复组、模型子进程生命周期 | 中：**venv 不能放 custom_nodes 下**；见 §5.31 |
| `similarity_worker.py` | 子进程：加载 `WeMM-Embedding-Omni-0.9B`（transformers 5.11.0），行 JSON 协议 | 中：协议通道隔离同 §5.10；空闲自退出同 §5.11 |
| `favorites.py` | 跨数据集收藏夹存取（含中文释义） | 低：文本快照，不碰数据集路径 |
| `datasets.py` | 图片增删改名/替换 + `index.tsv` 同步 | **高**：会搬动用户文件；见 §5.19、§5.19.1 |
| `reviewed.py` | 人工审阅标记存取（`.caption_reviewed.json`） | 低：新文件，不碰字幕与图片；见 §5.22 |
| `envcheck.py` | 环境检查：模型文件、模板、配置启用与运行状态的**只读**报告 | 低：只 stat + 读 4 字节 + 解析 JSON + 读运行快照；见 §5.25 |
| `editor/core.js` | **纯逻辑**：切句/拼接、tag 切分、词区间、替换、查找匹配、路径压缩、收藏键、设置改动判据、重排纯函数（`moveInArray`/`reorderSentences`） | 低：无 DOM、不读 state |
| `editor/drag-reorder.js` | **拖拽内核**：pointer 阈值、插入指示、边缘滚动、点击抑制。三处拖拽（tag chip / 整句 / 左栏列表）共用 | 中：见 §5.28 |
| `editor/splitter.js` | **三栏分隔条**：拖动 / 键盘调整左右栏宽、双击复位、localStorage 记忆 | 低：只碰 DOM 与 localStorage；见 §5.29 |
| `editor/app-core.js` | 基础设施（`API`/`state`/`toast`/撤销/配置/文件列表/选文件）+ **事件绑定** + **启动** | 高：所有功能都挂在它上面 |
| `editor/app-editor.js` | 逐句编辑：渲染、悬浮放大镜、选词、替换弹窗、原文模式、翻译、保存、查找替换 | 高 |
| `editor/app-tag.js` | Tag 审阅模式（tag 分块渲染 / 词库释义 / 权重浮条） | 中 |
| `editor/app-fav.js` | 词汇收藏夹（双语释义、两处列表共用渲染） | 低 |
| `editor/app-history.js` | 版本历史时间线 + 跨文件改动总览 | 中 |
| `editor/app-images.js` | 图片管理（上传/删/改名）、重新描述、资源管理器、目录浏览、定位到列表、审阅标记 | 中 |
| `editor/app-similarity.js` | 图像相似度筛选：控件绑定、状态轮询、构建触发、分数/分组拉取 | 中：见 §5.31 |
| `editor/app-convert.js` | 图片格式转换：单张预览、批量计划/逐条执行/取消、转换弹窗 | 中：目标不预选；见 §5.19.1 |
| `editor/app-local-edit.js` | 局部编辑绘制弹窗：画笔/矩形、区域指令、颜色分配、生成请求 | 中：画布坐标与 mask 语义见 §5.24 ⑮ |
| `editor/app-env.js` | 环境检查面板渲染与目录定位（只画，不判定） | 低：状态全由服务端给 |
| `editor/style.css` | 样式 | 中：见 §6 的按钮尺寸陷阱 |
| `editor/index.html` | 编辑器结构 | 中：id 被 app-*.js 大量引用 |
| `editor/manage.js` | 译文管理页 | 低 |
| `js/caption_editor_hotkey.js` | 画布扩展，**只做导航** | 低 |
| `tests/run_all.py` | 跑齐全部测试（自动发现，`--fast` 跳过需要 torch 的） | 低 |
| `tests/check_globals.js` | 跨文件全局符号检查（vm 真跑，抓重复声明 / 加载即报错 / html 顺序） | 低 |
| `tests/script_order.js` | **加载顺序的单一真相源**（index.html 与两个 js 测试都对齐它） | 低 |

行数用 `wc -l` 现查，别在表里维护——这份表已经和实际行数漂移过。

**`core.js` 与其余文件的分界**：`core.js` 只放**不碰 DOM、不读 `state`、不异步**的纯函数。
给定入参就返回结果，同样入参永远同样返回。`joinSentences` 因为原本有读 `state` 的默认参数，
搬过去时去掉了默认值，改由 `app-core.js` 里的 `bodyText()` 负责绑定当前状态。

**前端为何拆成多个文件**：原来 `app.js` 5176 行，改一处不知道影响范围。2026-11-28
按功能块拆开（用一次性脚本按行区间原样切，**逐行比对确认 3770 行有效代码一字未改**）。
脚本数量以 `tests/script_order.js` 为准。
单文件最大 `app-core.js`——基础设施 + 事件绑定 + 启动确实堆在一处，
要再拆应先把「事件绑定」独立出去。

**加载顺序是硬约束**（`tests/script_order.js` 定义，`index.html` 与它由
`check_globals.js` 核对）：全部是普通 `<script>`，共享全局作用域。
`core.js` 最前（纯函数），`drag-reorder.js`、`splitter.js` 紧跟其后（只碰 DOM、不读 state），
`app-core.js` 最后（含 `DOMContentLoaded` 启动）。

**跨文件函数调用是隐式的**：函数声明挂在全局对象上，写错名字或漏搬只有运行时才
`undefined`。两道网：

```bash
node tests/check_globals.js     # 同名重复声明 / 加载即报错 / html 顺序不一致
node tests/test_editor_frontend.js   # 真加载全部脚本跑交互断言
```

新增/移动函数后至少跑这两个。**不要再用 `comm -12` 手工比对同名**——它只看得到
两个文件，多文件要组合爆炸，手工比对不可靠。

`editor/vendor/` 是本地化的 Bootstrap，**不要**移到 `js/`（见 §6.1）。

**文档树**（四份，各管一件事，别写串）：

| 位置 | 是什么 | 什么时候改 |
|---|---|---|
| `openspec/specs/` | **行为契约**：系统对外承诺什么 | 行为变更时，通过归档 change 改 |
| `openspec/changes/` | 进行中的改动计划 | 新功能开工时新建 |
| `AGENTS.md`（本文件） | **改动者须知**：不变量、踩过的坑、文件地图 | 踩到新坑时补 |

曾有一个 `docs/superpowers/` 收录规格驱动之前的设计文档（2026-11-28 删除）：
行为契约已由 `openspec/specs/` 覆盖，实测数据与备选方案的取舍在 AGENTS.md §5 各节，
实施计划是过程产物（git log 比它详细）。**新的设计写进 `openspec/changes/<id>/design.md`**，
不再另设历史文档目录。

---

## 3. 铁律

### 3.1 不能碰的

- **`data/*.csv`**：只读词库，CRLF。`test_invariants.py` 守 `.gitattributes` 的 `*.csv binary` 与两份 CSV 的 CRLF。
- **`runtime/` 整个目录**：配置、凭据、翻译缓存、收藏夹、缩略图全在里面，
  整个目录 gitignore（只留 `.gitkeep`）。`baidu_config.json` 含**明文密钥**，
  绝不能提交，也**不要**把文件挪回包根绕过 gitignore。
  - 路径常量只在 `routes.py` 顶部一处（`RUNTIME_DIR` / `CONFIG_FILE` / ...），
    **别处不要写 `"editor_config.json"` 这类裸文件名**——升级后会指向错误位置。
  - `recaption.py` 是 `-I` 子进程，不能用 routes 的常量，它自己拼
    `runtime/recaption_prompts.json`；两处必须指向同一文件。
  - 老安装自动迁移：`routes._migrate_runtime_files()` 在 `register()` 里把包根
    旧状态文件搬进 `runtime/`，幂等、不覆盖。幂等的关键是「目标不存在才搬」。
- **用户数据集里的文件**：测试时不要留在真实数据集目录里。
  造了测试文件必须删干净（`.txt` / `.png` / `.txt.bak` / `.caption_history/`）；`run_all.py` 自动清 `tests/` 下临时目录。

### 3.2 必须遵守的

- **改了 `routes.py` 或任何 `*.py`，必须重启 ComfyUI 才能验证**。
  aiohttp 路由在 import 时注册，改代码不重启不生效。每次改完都提醒用户重启，
  不要假装验证过。ComfyUI Desktop **不会**自己重启后端。
- **所有写进 DOM 的磁盘内容必须走 `textContent`**。`test_invariants.py` 检查所有 `innerHTML` 赋值都是字面量拼接；`test_editor_frontend.js` 第 8 节有 XSS 回归。

---

## 4. 测试

**一条命令跑齐**（推荐，自动发现 `tests/test_*.py` 与前端那套）：

```bash
# 在 ComfyUI 根目录（D:\Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI）
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/run_all.py
# 只跑不依赖 torch 的（系统 Python 也能跑，给 CI 用）
python custom_nodes/ComfyUI-caption-dataset/tests/run_all.py --fast
```

`run_all.py` 自动发现测试文件、统一加 `-X utf8`、汇总各套耗时、失败时打印
末尾 25 行、退出码 0/1 可当 CI 门禁、跑完清理 `tests/` 下的临时目录。

**为什么不用硬编码清单**：§7.3 的合并清单里那串 `for` 循环曾经漏过两套
（`test_datasets` / `test_reviewed` 是新加的，文档没同步）。清单写在文档里就会
腐烂，自动发现不会。

`--fast` 的跳过判据窄到只认 `ModuleNotFoundError: No module named 'torch'`——
用宽泛的 import 失败判据会把「自己 import 写错了」也当跳过，那种错应当报失败。

单独跑某一套（调 bug 时用）：

```bash
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_routes.py
node custom_nodes/ComfyUI-caption-dataset/tests/test_editor_frontend.js
```

- **`-I` 是必须的**：隔离模式，避免 `sys.path` 里混进别的东西。
- **必须用 ComfyUI 的 `.venv`**，不是系统 Python。`nodes.py` / `routes.py` 依赖 `torch`。
- **全部测试全绿才算改完**：以 `run_all.py` 的汇总为准（自动发现，别在文档里维护清单）。
  `--fast` 只跳过 `ModuleNotFoundError: No module named 'torch'` 那几套；CI 数量以实际输出为准，
  示例见 `docs/RELEASING.md`。
- 每个测试里 `HERE` 是 `tests/`（临时文件写这里），`PKG` 是包根（源码在这里）。
  新增测试要照抄这两行，别把源码路径写成 `HERE/xxx.py`。
- `test_nodes.py` 自己生成测试图片，无外部依赖。
- `tests/audit_captions.py` **不是测试**（没有断言，是诊断工具），`run_all.py` 不收它。

- 前端那套用 `node vm` + DOM 打桩整体加载全部脚本（`script_order.js`），不起浏览器、不发请求。
  它守的是「改坏了立刻能发现」，不是覆盖率。
  加载顺序取自 `tests/script_order.js`（与 `index.html` 由 check_globals 核对），
  所以「core.js 里的函数在浏览器里拿不到」这类错误它也能抓到。

**测试写法约定**：`check(name, cond, detail)`，中文断言名，失败时打印 detail。
每个测试文件自己 `sys.path.insert` + `importlib` 加载模块，不依赖包安装。
**涉及外部服务的路径必须打桩**：`test_routes.py` 把 `routes._favorite_zh`
换成假函数，否则收藏测试会真的查词库并可能调用百度翻译——本机
`baidu_config.json` 里有真密钥，一次误调用就是真实计费。

---

## 5. 核心不变量（改之前先读）

### 5.1 段落保真：`seps`

英文在界面上是逐句数组，磁盘上是一整段文本。**每句后面原本跟的分隔符必须一起存**。

- `translate.py: split_sentences_with_seps()` 保证
  `"".join(s + sep) == text.strip()` 恒成立
- `state.seps` 与 `state.sentences` 等长，跟着快照 / 删除 / 重切一起动
- 保存走 `joinSentences()`，**不要改回 `sentences.join(' ')`**

为什么重要：多段落 caption 用 `\n\n` 分段，一律空格拼会把段落压平。
样本数据是 0/60 含空行，所以这个 bug 一直没暴露——**训练时才会显形**。

降级规则：中间某句的 sep 缺失时退回一个空格。宁可多空格，也不能把两句粘成一个词。

### 5.2 凭据：遮罩值绝不能进输入框，更不能落盘

`GET /api/config` **不返回 APP ID 的任何片段**，连 `"2026***"` 都不给。
只给 `baidu_has_app_id`（布尔）和 `baidu_app_id_len`（长度）。

踩过的坑：曾经返回 `app_id[:4] + "***"`，前端把它填进 `#appIdInput`。
用户打开设置页点「保存设置」，`saveSettings()` 把输入框的值原样提交，
那串 7 位的 `2026***` 就写进了 `baidu_config.json`——**真实凭据被静默覆盖**。

现在的规矩：

- APP ID 输入框**永远不填值**，和密钥框一致：留空 = 不改
- 用 placeholder 说明已配置多少位（`已配置 17 位（留空 = 不改）`）
- 后端 `api_save_config` 再挡一次：**带 `*` 的值一律当成"没填"**，
  保留磁盘上的原值。宁可让用户重新贴一次，也不能把凭据写坏
- `POST /api/config` 的返回也要带这组状态字段，否则保存后 placeholder
  和「位数不足」提示刷新不了

界面上只需要知道「有没有存、存了几位」，不需要看到任何明文片段。

### 5.3 历史：`sha` 标识内容，`uid` 标识事件

- `history.load()` 每行给一个 `uid`（`sha + 行号`），`.bak` 的 `uid` 固定为 `'bak'`
- **回滚会把旧内容原样再记一遍**，所以同一个 `sha` 在时间线上合法地出现两次
- 所有「点这一条」的交互（选中态、diff 请求、回滚请求）**必须用 `uid`**

踩过的坑：曾经用 `sha` 匹配选中态 → 两个节点同时点亮；回滚按 `sha` 查历史 →
取到较早那行，确认框时间张冠李戴、写进错误的版本内容。

### 5.3.1 跨文件总览是只读的，且不能复用 `load()`

`history.scan_overview()` 服务「改动记录」总览：跑出每文件 `{stem, last_t, count}`。

**不复用 `load()`**：它把每条记录的完整 `text` 都塞进返回列表、还计算 `uid`。
总览只要时间戳和条数，500 文件 × 50 条 × 数百字符的正文全是白搬的内存。
`scan_overview` 逐行解析但只留两个标量，内存 O(1)。

**绝不调 `history_dir()`**：那个函数会 `makedirs`。一个只读查询不该在用户数据集里
凭空造出 `.caption_history/`。目录不存在就返回空列表。

**只读**：不提供跨文件回滚。回滚只有 `api_history_rollback` 一处实现，
多一处就多一处要维护的分叉。「版本历史」（单文件，含差异）与「改动记录」
（跨文件，仅导航）是两件事，文案和位置都刻意分开。

**时间单位不同是有意的**：`shortAgo(ts, now)` 里 `ts` 是**秒**（跟历史记录的 `t`
一致），`now` 是**毫秒**（跟 `Date.now()` 一致）。函数内只有一处换算点。
实测踩过：`now` 传秒会让所有时间都显示「刚刚」——记住这个契约。

### 5.4 路径安全：三层

| 位置 | 做法 |
|---|---|
| `_safe_join()` | 解析后必须以 root 开头，否则 403 |
| `_resolve_image()` | **不拼路径**，而是 listdir 后比对 stem（allow-list by construction） |
| `history._safe_stem()` | basename + 字符白名单 + Windows 保留名处理 |

`/api/reveal` 额外要求：**只接受配置里的 `root` / `recent_roots`**。
这个接口会在服务端起进程（`explorer`），接受任意路径等于「让 ComfyUI 代你
打开任何目录」。现在只监听 127.0.0.1，但加 `--listen 0.0.0.0` 之后就是漏洞。

### 5.5 diff 只在服务端算

`difftext.py` 是唯一实现。**不要在浏览器里再写一份**——会多出一处没有测试覆盖
的分叉，出问题时不知道该修哪边。

### 5.6 译文不写回 `.txt`

字幕文件只存英文。中文纯粹是校对辅助，存在 `translation_cache.jsonl`（句级哈希）。
`force=true`（「重翻」）跳过缓存并把新结果写回。

### 5.7 收藏词：英文是内容，中文是标注

`favorites.json` 每条是 `{text, zh, created, last_used, uses}`：

- **`text` 是要插进字幕的内容，`zh` 只是给人看的**。点收藏词时只把 `text`
  填进替换框——把 `zh` 拼进按钮文本（或塞进 `item.text`）会让中文写进字幕
- 中文按「词库优先、机翻兜底」解析一次就存下来，之后显示不再查
- **`fill_gloss()` 只补空缺，绝不覆盖已有 `zh`**：用户可能已经看过并接受了
  那条释义，后台自动补全不能把它改掉
- 老文件没有 `zh` 字段是正常状态（`_load` 补空串），不是损坏
- **两处列表必须共用 `renderFavoriteList()`**（替换弹窗 / 工具栏面板），
  两者只差「点一下做什么」：弹窗填替换框，独立面板复制英文。各写一份的话，
  下次加字段或改样式必定漏掉一处。收藏文本来自字幕文件，一律 `textContent`

### 5.8 选词高亮是全局单例

`.word.picked` / `.tag-chip.picked` / `selectionBar` / `wordPick` 描述的是**同一处**选中。
所以任何「清空选中」都必须扫**全文档**，两个选择器都要带上：

```js
document.querySelectorAll('.word.picked, .tag-chip.picked')  // 对
```

踩过的坑：`applyWordRange` 只清了 `enText` 内的词，点第二句时第一句还亮着，
界面上像两句同时选中。撤销的地方是 `clearWordSelection()`（无参数），
浮动条的 ×、点空白、点别处都走它。

### 5.9 Tag 模式不改数据层

`state.sentences[i]` **始终存整行原文**（`"artist_name, 2girls, long hair, ..."`）。
tag 数组是渲染时的临时视图，用 `splitTags()` 现算、`joinTags()` 拼回。

- 保存走原来的 `bodyText()` → `joinSentences()`，`seps` 保真不受影响
- 撤销/版本历史直接复用——`state.sentences` 里存的就是完整文本
- **不要为 tag 模式新增状态字段**。一旦把 tags 数组也存进 state，
  两处真相就会不同步（改了一处忘另一处）

**自动识别的判据是逗号块长度，不是句号**：

```js
// core.js:looksLikeTags —— 短块(≤4词)占比 ≥80%
```

第一版按「无句号 + 逗号多」判断，177 张里误判 3 张——tags 含 `?`、`^ ^^`、
`@ @` 这类表情 tag，被当成句子结尾了。按块长度判断 177 张全对。

**手动切换优先**：`state.tagManual` 一旦为 true，自动识别不再覆盖。
否则用户切了模式，打开下一个文件又被改回去。

**拼回会规整分隔符**：`joinTags` 统一用 `", "`。实测 5682 次分隔符
100% 是 `", "`，所以不改内容；但若原文件有 `,,` 会被规整掉。这是可接受的，
tags 格式本身要求 `", "`。

**tag 的中文查询要试多个键**：词库的键是**小写下划线**（`long_hair`），字幕里是
**空格**且可能大写（`Long Hair`）。直接拿原文查几乎必然落空——实测 5859 个
tag 实例，只查原文命中 0%，试 `tagLookupKeys()` 给的几种写法才到 84%。
转义括号（如 `word \(note\)`）还要额外去掉反斜杠。

**中文挂在 chip 的独立 span 上，不能拼进 `.tag-chip-label`**：那个 button 的
`textContent` 是 tag 原文，`selectTag` / `applyTagGloss` 都靠它做定位校验，
混进中文就对不上了。同义译名（`|` 分隔）只显示第一个，完整列表放 tooltip。

**机翻结果等于原文时不算译文**（如 `word → word`）。专有名词机翻会原样返回，
当成中文显示比留空更让人困惑。见 `isSameAsSource()`。

### 5.10 本地引擎：stdout 必须先隔离才能当协议通道

`localmt_worker.py` 用 stdin/stdout 的行 JSON 与父进程通信。但
**`import llama_cpp` 会把加载横幅打到 stdout**，`verbose=False` 管不住——那是
C 扩展在导入期直接写 fd 1。实测第一行 `readline()` 拿到的就是
`[llama-cpp-python] loaded bundled OpenMP runtime: ...`。

所以子进程启动时立刻做三件事（顺序不能换）：

```python
_PROTO_RAW = os.fdopen(os.dup(1), "wb", buffering=0)  # 1. 复制出私有协议通道
os.dup2(2, 1)                                          # 2. fd 1 改指 stderr
sys.stdout = sys.stderr                                # 3. print 也走 stderr
sys.stdin.reconfigure(encoding="utf-8", errors="replace")   # 4. Windows 默认 GBK
```

**为什么不是「父进程跳过非 JSON 行」**：那是被动兜底，日志里一旦出现半行 JSON
就会和真结果错配。主动隔离后 stdout 上只可能有协议行。父进程仍然按 `id` 校验
结果归属（`_read_line` 里比对 req_id），两道保险。

**Windows 编码**：父进程 `Popen(..., text=True)` 默认用 locale 编码（GBK）解码，
中文译文会抛 `UnicodeDecodeError`。父子两端都必须显式 `encoding="utf-8"`。

### 5.11 空闲卸载必须由子进程自己计时

`for line in sys.stdin` 在空闲时**永久阻塞**，循环体不执行，写在循环里的超时
判断永远不会触发。所以看门狗是独立 daemon 线程（`start_idle_watchdog`）。

线程里必须用 `os._exit(0)` 而不是 `sys.exit()`：后者只终止当前线程，主线程
仍阻塞在 stdin，模型继续占着 5.6 GB 显存。

**为什么不由父进程计时**：ComfyUI 重启会丢掉父进程里的定时器，而子进程作为
独立进程还活着 → 变成永久占显存的孤儿。让子进程自己死，最坏只多活一个空闲周期。

### 5.12 显存读数宁可报 N/A，不要报 0

Windows/WDDM 下 `nvidia-smi --query-compute-apps` 的 per-process 是 `[N/A]`，
`pynvml` 本机也没装。`localmt._proc_memory_mb` 的 `vram_mb` 读不到时返回
`None`，前端改显示整机已用（`vram_used_gb`）。

**不要为了「好看」把 None 变成 0.0**：那看起来像「模型不占显存」，比说不知道
更误导。实测数据（8 GB 卡）：加载前整机已用 1.74 GB → 加载后 7.33 GB →
卸载后 1.68 GB，差值 5.59 GB 才是模型的真实占用。

**PDH 的状态码是无符号 32 位**：`wintypes.LONG` 是有符号的，`PDH_MORE_DATA`
(0x800007D2) 会返回负数，和正数常量比较永远 False。判据必须 `& 0xFFFFFFFF`。

### 5.13 两个推理模型在 8 GB 卡上互斥

| 模型 | 权重 | 用途 |
|---|---|---|
| ToriiGate-0.5-Q5_K_L + mmproj | 约 4.6 GB | 重新描述 |
| Hy-MT3-7B-Q4_K_M | 约 5.6 GB | 本地翻译 |

合计 10.2 GB > 7.96 GB 上限。所以 `api_recaption` 在起子进程**之前**会主动
卸载本地翻译引擎（`_release_localmt_for_recaption`），卸载失败只记日志、不阻断重写。

**实测过什么都不做的后果**（2026-11-26）：MT3 已加载时点重新描述——
峰值显存只到 7.39 GB（不是 10.2），重写成功，之后 MT3 也还能用。
原因是 **Windows WDDM 把 MT3 的一部分权重换页到系统内存**，用完再换回
（MT3 占用 6.87 → 2.66 → 6.85 GB）。

**这个「没崩」是环境善意，不是契约**：独占显存模式会直接 OOM，而
`recaption.py` 的 `except Exception` 会把它吞成一句看不出原因的
`recaption failed: <堆栈>`。所以不能依赖换页，必须显式腾地方。

**不要加对称的显存预检**：`localmt` 有 5.8 GB 预检（不够就拒绝加载），因为翻译
能降级到百度；重写没有替代路径，预检失败等于功能不可用。两者不对称是有意的。

**卸载是单向的**：重写后不自动装回 MT3。它有 120 s 空闲自卸载，设计前提本就是
「不必常驻」，按需重建即可。重写后首次翻译多等 7–10 s，可接受。

### 5.14 备份文件在 `.caption_bak/`，不在数据集根目录

数据集是要**直接拿去训练**的，根目录里混着 `.bak` 不干净。备份现在放
`<dataset>/.caption_bak/<stem>.txt.bak`。点开头 → 训练脚本按 `*.txt` 扫不到
（和 `.caption_history/` 同一个道理）。

**路径知识只在 `history.py` 一处**：`bak_path` / `legacy_bak_path` / `find_bak` /
`migrate_baks`。`routes.py` 里**不要**再出现 `stem + ".txt.bak"` 这种拼接——
曾经散在四处（`_pair`、两处保存、`api_restore`、`bak_version`），改一处漏一处的风险极高。
现在保存路径统一走 `captionstore.save_caption()`（内部调 `_ensure_bak`，见 §5.30）。

**读写一律走 `find_bak()`**：新位置优先、回退旧位置。迁移未必已经跑过，
不回退会让用户看到「没有备份可还原」而以为备份丢了。

**迁移是惰性的**，不扫启动：在 `captionstore._ensure_bak()` / `api_restore` 里顺手触发。
不扫启动的理由是用户配置里可能有很多数据集，其中一些可能在外置盘上。
`migrate_baks()` 幂等、目标存在不覆盖、失败只记日志不抛——清理不能阻断用户真正做的操作。

**实测**：20 个根目录 `.bak` 迁移后 md5 全部一致，根目录变成
177 个 `.txt` + 177 个 `.png` + 0 个 `.bak`。

### 5.15 缩略图缓存按「可达集合」清理，不按时间淘汰

缓存键是 `sha256(root + stem + mtime + size + width)`，所以**源图一变旧缩略图就永久留下**。
实测曾累积 86/343 个孤儿（25%）。清理判据是「可达」：扫 `root` + `recent_roots`
下每张现存图，按 `THUMB_WIDTHS_IN_USE`（160/200）重算键，磁盘上有而这里没有的才删。

- **`_thumb_key()` 是唯一的键算法**，生成与清理共用。在别处复制哈希逻辑会造成
  「清理时算一批、生成时算另一批」，表现为缩略图反复重新生成。
  同理 `_safe_stem_name()` 也共用——前缀保护靠它认文件名。
- **失败方向必须偏向保留**。目录 `listdir` 失败（外置盘掉线）→ 整目录跳过；
  图片 `stat` 失败 → 把该 stem 的所有缓存前缀保护起来。否则用户插回硬盘后
  会发现缩略图全没了。
- **不改缓存文件名结构**。加数据集前缀会作废全部既有缓存，且测试里 5 处
  `startswith("001-96-")` 断言要重写，收益只是"能手删"。
- **不做启动自动清理**：数据集可能在外置机械盘上，启动扫几千张 `stat` 会让
  ComfyUI 启动变慢且用户不知道原因。只在设置页手动触发。
- **`GET /api/thumb/cache` 只读**（规格里写明），要删用 `POST /api/thumb/cache/clean`。
  单文件删除失败要 `failed += 1` 继续——Windows 上文件被杀毒软件/浏览器占用很常见。
- **改前端 `w=` 时要同步改 `THUMB_WIDTHS_IN_USE`**（`test_invariants.py` 守）。

### 5.16 译文条目的三态：`null` / `{text}` / `{error}` 不能混

`state.translations[i]` 有三种取值，**第三种绝不能被当成"已翻译"**：

| 值 | 含义 |
|---|---|
| `null` | 没翻过 |
| `{text: "中文"}` | 有译文 |
| `{error: "显存不足…"}` | 翻失败 |

判据统一走 `core.js: hasTranslation(entry)`（要求 `text` 是非空字符串）。

**踩过的坑（2026-11-27，用户实测）**：过滤器原来写的是 `!state.translations[i]`，
而 `{error}` 是**非空对象**。于是——

1. 引擎选 local、显存不够，点「翻译本图」→ 每句写下 `{error: 显存不足}`
2. 用户切回百度（下拉框显示百度），再点「翻译本图」
3. 这些句子被判成"已经有译文了"**全部跳过**，红字原样留在屏幕上，
   只弹一句「这些句子已经翻译过了」
4. 点「重翻这句」（`force=true` 绕过过滤器）却能正常翻 —— 差异正来自这里

用户看到的是"已经切回百度了，为什么还报显存不足"，而真相是**那次请求根本没发出去**，
红字是上一轮的残留。同一个坑还有两个变体：

- **引擎下拉只改 `state.engine`，不落盘**，要等「保存设置」才生效。用户切完直接点翻译，
  后端仍在用本地引擎 → 报「请改用百度引擎」，而那个框明明写着百度。现在
  `engineSelect.onchange` 直接调 `persistEngine()` 落盘（只提交 `translate_engine` 一个字段，
  不碰 root/凭据）。
- **tag 补全把"查询失败"缓存成了"查过了没有"**。`tagGlossCache` 的值 `''` 表示
  "词库确实没有"，被机翻失败污染后就永远不再查。`resolveTagGloss` 现在返回三态：
  中文 / `''`（确实没有，可缓存）/ `null`（这次没查成，**不缓存**）。

### 5.17 单独提交一个配置字段必须能独立生效

`POST /api/config` 按「**字段是否出现**」判断要不要改（`if "translate_engine" in body`），
不是按值是否非空。这条设计是刻意的：切回 `baidu` 时值非空、切走 `local` 也非空，
但**必须能保存**；若按非空判断就永远切不回去。

契约的另一半是：只出现一个字段时，**不许碰其它字段**。`test_routes.py` 里
「单独提交引擎不动 root / recent_roots / 其它配置项」三条断言守的就是这个 ——
用 `CONFIG_FILE` 一并替换到临时目录的方式验证（只换 `RUNTIME_DIR` 不够，
`CONFIG_FILE` 是模块级常量，仍会指向用户真实配置）。

### 5.18 设置弹窗的未保存改动必须拦，引擎也要拦但不能说"会丢"

设置弹窗里能改七样东西：数据集目录、APP ID、密钥、三个重新描述提示词、
翻译引擎。前六样**只在点「保存设置」时才落盘**；引擎在 `onchange` 时立刻落盘。
点 X、点窗口外遮罩、按 ESC 这三条关闭路径都要拦。

三条路径都触发同一个 Bootstrap 事件 `hide.bs.modal`，所以挂在那一处就全覆盖。
拦法是 `ev.preventDefault()`：Bootstrap 5 的 `Modal.hide()` 正是检查
`defaultPrevented` 决定要不要继续关。**不要 `stopImmediatePropagation()`**——
那会顺手废掉同元素上的其它监听器，属于过分的副作用。

**踩过的坑（2026-11-27，我判断错了一次）**：第一版把翻译引擎排除在判据之外，
理由是"它已经落盘了，再提示没意义"。技术上没错，但用户实际感受是：切了下拉框、
点 X、**什么都没有发生**，于是以为改动丢了——报回来就是这个 bug。
「不需要保存」和「不需要任何反馈」是两件事，我把它们混成了一件。

修正做法是**分两类，而不是排除引擎**：

```js
settingsDirtyFields() → { pending: [...], applied: [...] }
```

- `pending` 关窗会丢（目录/凭据/提示词）→ 文案说"关闭后这些改动会丢失"
- `applied` 已经生效（翻译引擎）→ 文案说"已生效，可以直接关窗"

提示文案由 `core.js: settingsDiscardMessage()` 拼，**绝不能笼统说"改动会丢失"**——
对已经生效的引擎那是说谎。测试里有三条断言专门守这个文案：
`只有引擎改 → 不说会丢失`、`只有待保存 → 说会丢失`、`两者都有 → 分开写`。

底部状态栏也要跟着变色：只有 `pending` 才用黄色警告，纯 `applied` 用绿色
"引擎切换已生效"。全染成黄色会让人以为引擎切换出了问题。

其余三条硬约束（都各有多条断言守着）：

- **凭据按"有没有填"判断，不和旧值比**。界面从来拿不到已存的 APP ID / 密钥
  （后端只给布尔和长度），没法比。填了 = 有待保存的新值；留空 = 不改。
  所以"打了字又删掉"不会误报。
- **路径要归一化**。`E:\data`、`E:/data`、`E:\data\`、大小写不同，都是同一个目录。
  提示词比较先 trim。
- **引擎只在值真变了时才算**。快照里记 `translate_engine`，没动过不报——
  否则每次打开设置什么都没改，关窗都弹一次。

**快照必须在异步加载之后拍**。`loadRecaptionPrompts()` 是异步的，拍早了会把
"还没加载完的空白"当成用户改动，一关窗就误报。`btnSettings` 的 onclick
是 `async`，`await` 完才赋值 `settingsSnapshot`。

**保存成功后要更新快照**，否则刚保存完关窗仍会弹。保存时凭据框被清空，
`readSettingsFields` 读到 `''`，而空串判据是"没填"，所以不误报。

**`persistEngine` 成功后不要更新快照**。这是有意的：让关窗时能提示一次
"引擎切换已生效"，用户才知道切换算数了。更新了反而回到"关窗毫无反馈"的老问题。

验证时注意：`confirm` 在本机 IAB 环境**可用**（实测 `getJsDialog()` 拿到
`type: "confirm"`）。AGENTS.md §6.6 记的 `window.prompt()` 返回 null 是 prompt 的问题，
不能推广到 confirm。但真实 Electron 客户端仍建议复测一次。

**遮罩点击的验证方式**：Bootstrap 5 用 `mousedown` 判断遮罩点击，合成
`MouseEvent` 常常触发不到（实测 `hideFired: 0`）。要用 `tab.cua.click()` 点
modal 元素上**dialog 之外的空白区**（实测 1280 视口里 dialog 只占中间 800px，
左右各 232px 是空白）。判据不能只看 `confirmCalls`，要同时看 `hideFired`——
0 次 confirm 可能意味着"根本没触发关闭"，那是假通过。

### 5.19 图片增删改名：四条不能松的约束

实现在 `datasets.py`，接口在 `routes.py` 的 `/api/images/*`、`/api/image/*`。
行为契约见 `openspec/specs/dataset-image-management/`。

**① 删除只进回收站，缺 `send2trash` 硬失败。** `pip install send2trash` 已写进
`requirements.txt`。缺库时返回 501 并说明怎么装，**绝不降级成 `os.remove`**——
一次误点不能变成不可恢复。每类伴生文件独立调用，单个失败不阻断其余，
失败明细随响应返回（沿用缩略图清理的先例）。

**② `index.tsv` 存在才维护，md5 关联，绝不自动创建。** 实测验证 `md5` 列就是
**图片文件内容的 md5**（`md5sum 0001.jpg` 与行内值一致），`number` 列等于 stem。
关联一律现算 md5，**不按行序**——用户手工调过行序或加过列的索引不能被我们抹平。
md5 对不上任何现存图的行，宁可不动也不猜。创建索引只有「重建」一个入口且要显式确认。
能做的三件事：改名更新 `number`、删除移除行、**新图补行**（`added`）。
第三件事曾经漏了，表现为「上传成功但索引里没有它」。

**③ 写操作目录必须在配置白名单（`_writable_root`）。** 判据与 `api_reveal` 相同
（`os.path.normcase` 归一化，大小写与斜杠方向不误判）。**读接口不收紧**是有意的：
临时看一个新目录不该先去设置页加配置；而往磁盘写东西必须先声明过这个目录归你管。

**④ 批量改名走两步搬动（`apply_rename_plan`）。** 先全部 `old → .renaming-*`
临时名，再全部 `临时名 → new`。**不要改成逐条 `rename_stem`**：交换型计划
（`a→b` 且 `b→a`）逐条执行时第一步就撞上还没让位的对方，被查重拒掉，实测
「交换型改名成功 0 条」。临时名点开头，`_pair()` 与训练脚本天然看不见；
执行前 `_cleanup_renamings()` 会尝试还原上次崩溃留下的残留。
`_resolve_image_path(..., allow_hidden=True)` 专供第二步找临时文件，对外部请求仍拒绝隐藏名。

**⑤ 路径知识仍只在 `history.py`。** `_move_stem` 搬 `.txt` / 备份 / 历史时调的是
`hist.find_bak` / `hist.bak_dir` / `hist.history_path`，不复制路径拼接（§5.14）。

### 5.19.1 图片格式转换：只换编码，不动配对

实现在 `imageconvert.py`，路由编排在 `routes.py`，弹窗在 `editor/app-convert.js`。
行为契约见 `openspec/changes/add-image-format-conversion/specs/dataset-image-management/`
（归档后并入 `openspec/specs/dataset-image-management/`）。

- **原地替换，字幕零改动。** 目标只允许 PNG / JPEG / WebP，输出扩展名统一为
  `.png` / `.jpg` / `.webp`；`.jpeg` 转 JPEG 也规范成 `.jpg`。写盘复用
  `datasets.replace_image()`：原图进 `original/`、字幕/备份/历史不动、
  `index.tsv` 按替换前 md5 原地改 md5/ext。转换成功要清审阅标记；第一版没有
  一键撤销，`original/` 就是恢复手段。
- **每次打开都必须重新选目标格式，不预选、不持久化。** JPEG / WebP 质量默认 90；
  WebP 有损/无损开关只在无损时忽略质量；JPEG 透明背景色默认纯白。设置一变，
  旧预览/计划立即作废，必须重新生成。
- **单张暂存，批量只读计划。** 单张先编码到 `runtime/convert_staging/<token>`，
  返回真实前后图和字节数，`apply` 前校验原图 md5 仍是预览时那份；逐字节相同
  （`no_change`）禁止应用且不清审阅。批量计划只读、不改盘也不建隐藏目录；
  执行按“前端一次一条”发请求，才能在当前图片写完后精确取消；单条失败/变化/
  缺失不阻断其余。
- **Pillow 政策只在 `imageconvert.py`。** 多帧/多页图默认拦截，显式
  `allow_first_frame` 才取首帧；EXIF 方向固化进像素并剥离其他 EXIF/GPS/文本块，
  只保留 ICC；CMYK 带 ICC 优先转 sRGB；16 位灰度按比例降到 8 位（不要用
  `convert("L")` 直接截断）；PNG/WebP 保留透明，JPEG 用背景色铺底。
- **同 stem 多图片是冲突，不许猜。** 用 `datasets.image_paths_for_stem()` 枚举，
  两个以上扩展名时计划标 `duplicate_ext`、执行跳过；`replace_image()` 也拒绝
  跨扩展名覆盖已存在目标，并支持 `expected_old_md5` 防预览后变化。
- **缓存失效不能靠“等自然过期”。** `_pair()` 返回 `image_mtime_ns` 与
  `image_size`，`renderImage` 的 URL 带 `v=` 让同扩展名重压立刻换主图；成功后
  `_invalidate_thumbs_for_stem()` 按 `_safe_stem_name(stem)+"-"` 前缀删缩略图。
  不要为了这个改 `_thumb_key()` 的命名结构——那会一次作废用户全部缓存。

### 5.20 Windows 保留名不能写成前缀匹配

`startswith("COM")` 把 **所有** `ComfyUI_temp_*` 判成保留名——那是 ComfyUI 的
临时导出名格式，于是整批上传功能失效，用户看到「文件名是系统保留名」。

正确判据是 `history.is_reserved_name()`：精确集合 `{CON, PRN, AUX, NUL, COM, LPT}`
加正则 `^(COM|LPT)[1-9]$`。判据放在 `history.py`（低层、不依赖别的模块），
`datasets.py` 反过来引用，避免环形导入。

同一个 bug 在 `history._safe_stem()` 里更坏：那边不报错，而是把 stem **静默改名成
`caption`**，所有 ComfyUI 临时图的版本历史会全挤进同一个 `caption.jsonl`。
修好后核对过真实数据集的 `.caption_history/`，均无该文件，无既有数据受损。

**测试用名要有前缀型**：单测原来只用 `0001`/`0008` 这类纯数字 stem，
既漏了这个 bug，也漏了「补零宽度取了整个 stem 长度」那个——有前缀的数据集会生成
`000002` 这种 6 位号。`_existing_pad()` 现在取 `(\d+)` 段的字面宽度。

**上传文件名的来源要记住**：从编辑器上传的多半是 ComfyUI 生成的临时名，
所以「自动编号」是常驻控件（`index.html` 里的 `#uploadAutoName`）而不是每次问一句，
勾选状态存 `localStorage`。

### 5.21 全局快捷键已占用的组合（加新键前先看这里）

单一入口是 `app-core.js` 里 `document.addEventListener('keydown')` 的那个 handler。
**带 mod 的新键**加在 `if (!mod) return` 之后、与现有分支同级；
**不带 mod 的新键**必须加在它**之前**，且自己判输入上下文（见下）。

| 组合 | 动作 |
|---|---|
| `Ctrl+S` | 保存 |
| `Ctrl+Z` | 撤销 |
| `Ctrl+Shift+Z` / `Ctrl+Y` | 重做 |
| `Ctrl+H` | 当前文件内查找替换 |
| `Ctrl+L` | 定位到列表（把左栏滚到当前图那一条） |
| `Ctrl+Alt+D` | 切换深色/浅色 |
| `→` / `j` | 下一张 |
| `←` / `k` | 上一张 |
| `Esc` | 嵌在浮层里时关闭浮层 |

`Ctrl+L` 在浏览器里是聚焦地址栏，但这是 Electron 全屏浮层、没有地址栏，
且页面内输入框不抢这个组合（handler 挂 `document` 且 `preventDefault()`）。

**不带 mod 的键必须判输入上下文**，否则在搜索框里按 `→` 会切图而不是移动光标。
判据：`INPUT` / `TEXTAREA` / `SELECT` 与 `isContentEditable` 都算「正在输入」：

```js
const t = ev.target;
const editing = /^(INPUT|TEXTAREA|SELECT)$/.test((t && t.tagName) || '')
             || !!(t && t.isContentEditable);
```

上下张一律调现有的 `step(±1)`，**不要另写切换逻辑**——边界提示文案只该有一处。

### 5.22 审阅标记与「灯」是两条正交的轴

`reviewed.py` 维护 `<dataset>/.caption_reviewed.json`（`{stem: unix秒}`）。
它回答「人工确认过了吗」；灯（`dotStyle`）回答「磁盘内容是什么状态」
（未保存 / 已保存 / 待标注）。**不要把它们合并**——「待标注但已审」
「有字幕但未审」都是合法组合，合并后无处表示。

四条硬约束：

- **读失败降级为空，写失败必须抛。** 辅助 JSON 坏了不能让编辑器打不开
  （与 `history.scan_overview` 同一条理由）；但写不进磁盘却让界面显示已审，
  重开就丢——那是静默失败，比报错难查。
- **取消是删键，不是写 false。** 文件里只出现已审条目，手里有 JSON 的人一眼能看出来。
- **`_pair()` 里整个目录只 `load()` 一次**，循环内查表。写在循环里会把同一个
  几 KB 文件读 N 遍。
- **文件名点开头**，训练脚本按 `*.txt`/`*.png` 扫不到（同 `.caption_bak/` 的道理）。

**「未审」不要染红**：没轮到不是错误，整屏红色会让用户以为数据出了问题。

---

### 5.23 API 引擎与 API 重新描述：协议调用只有一个出口

实现在 `openai_client.py`，行为契约见 `openspec/specs/openai-compatible-backend/`。
直连 OpenAI 与兼容网关是同一件事，只差接口地址。

**① 真实请求是真实计费，`openai_client.chat()` 是唯一的出口。** 翻译（`translate()`
→ `chat()`）、重新描述（`vision_message()` + `chat()`）都经过它。测试一律把它换成
假函数，并**断言假函数的调用次数**——只断言「返回值对」抓不到某条路径绕过打桩
真的发了请求。`test_openai_client.py` 用本地假 HTTP 服务测协议本身，不打外网。

**② API Key 与百度凭据同等对待（§5.2），但存在另一个文件。** `runtime/openai_config.json`
只有 `api_key` 一个键；`editor_config.json` 里只放非敏感的接口地址与两个模型名。
理由：`editor_config.json` 被设置弹窗整份读写、被测试用临时文件替换，Key 混进去
后任何一处 `json.dump(cfg)` 都可能把它带进日志或测试产物。读写只有
`openai_client.load_api_key` / `save_api_key` 两个函数。

**Key 的路径不要设模块级常量。** `routes` 里每次从 `RUNTIME_DIR` 现算
（`oa.load_api_key(RUNTIME_DIR)`）：测试会把 `RUNTIME_DIR` 换到临时目录，
模块级常量会继续指向真实目录（`CONFIG_FILE` 就得靠测试手工替换才不出事）。

**③ 给重新描述子进程传连接走环境变量，不走命令行参数。** 命令行在任务管理器 /
`ps` 里对同用户可见，Key 不该出现在那里；也不让子进程自己读 `runtime/` 下的文件
——路径知识留在 `routes` 一处。变量名定义在 `openai_client`（`ENV_API_*`），
`recaption.py` 是 `python -I` 子进程，靠把自身目录加进 `sys.path` 来 import 它。

**④ 错误文本绝不能带 Key。** `httpx` 的异常字符串可能含请求头，所以 `chat()`
捕获后只输出「类型名 + 归一化后的 URL」，**不输出异常原文**；响应体截断前先把
Key 替换成 `***`。超时提示不用 `int()`——小于 1 秒会显示成「超过 0 秒」。

**⑤ 接口地址不自动补 `/v1`。** 只做「去尾斜杠 + `/chat/completions`」。有的网关
自己把 `/chat/completions` 路由在根下，补了会 404；填错时错误说明带最终 URL，一眼能看出。

**⑥ 翻译逐句一个请求，不整批发。** 与本地引擎同构（`translate._translate_batch`
两者共用）：缓存查询在整批开头做，**同批里的重复句仍各发一次**——三个引擎一直
如此，不是 bug。整批发会让一句出错整批重来，守不住「单句失败不中断整批」。

**⑦ 清洗链只作用于重新描述，不作用于翻译。** `recaption.process()` 是为「描述图像
的散文」写的（去开场套话、改写角色名、补主语），用在逐句译文上会把正常中文改坏。
API 重新描述过完整清洗链，保证三个来源的描述风格一致。

**⑧ API 后端不卸载本地翻译模型。** `_release_localmt_for_recaption()` 只在
`recaption_backend == "local"` 时调用：API 推理在服务端，没有理由腾本机显存（§5.13
的互斥只针对两个本地模型）。

**⑨ 前端引擎是三态，别写「非 local 即 baidu」。** `wireEngineSeg` / `applyEngineFields`
/ `engineSelect.onchange` / `persistEngine` 原来各有一处 `=== 'local' ? 'local' : 'baidu'`，
加第三个值时四处都要改，漏一处就是「选了 API 却被存成百度」。现在统一走
`core.js: normalizeEngine()`，非法值由它和后端 `VALID_ENGINES` 两头兜底。

**⑩ 就绪徽标按当前引擎判断。** `translateReadiness()`（core.js）：百度看凭据、
本地不看、API 看接口地址 / Key / 模型名。原来只看百度凭据，选了 API 且已配好的
用户会看到「翻译未配置，请填写百度凭据」。

**范围外的两条，是有意的**：流式输出、自动重试、「测试连接」按钮都没做；
**tag 释义与收藏词补全的机翻兜底仍走百度**（`routes._favorite_zh`）——那是词级别的
短文本，选了 API 引擎又没配百度凭据时这两处拿不到中文。

### 5.24 调用本机 ComfyUI 工作流：把 ComfyUI 当服务，不当宿主

实现在 `comfy_client.py`，规格见 `openspec/specs/comfy-workflow-invocation/`。

**① 只用 HTTP 接口，绝不 import ComfyUI 模块。** `folder_paths.get_input_directory()`
就在手边、能直接拿到 input 目录，但用了它就把客户端绑死在「同一进程里的 ComfyUI」
上，将来编辑器搬去独立宿主时整段要重写。走 HTTP 的话，编辑器与"别人写的客户端"
走完全一样的路径，出问题能拿 curl 复现。**`comfy_client.py` 里连
`from .nodes import IMAGE_EXTS` 都不该有。**

**② 只认 API 格式，不做 UI→API 转换。** `POST /prompt` 吃的是节点 id 为键、
每项含 `class_type` 的 json；画布存档是另一种结构（含 `nodes`/`links`/`groups`）。
不自己实现 `graphToPrompt`：它要处理 links/reroute/bypass/primitive/subgraph
和 widget→input 映射，ComfyUI 前端自己都在反复改那块。用户在前端
`Workflow → Export (API)` 导一次即可，检测到 UI 格式时报错并告诉用户点哪个菜单。

**③ 槽位按 `class_type` 找，不写死 node id。** 用户重存一次工作流，node id 就会跳
（删一个再加回来 = `last_node_id+1`）。**同一类型出现多个时拒绝执行并列出候选**，
不静默取第一个——在别人的工作流上，静默选错节点表现为"跑出来完全不是想要的东西"。

**④ 提交前按依赖裁剪。** 从保存节点 BFS 扫每个节点 `inputs` 里所有形如
`["id", slot]` 的值，只保留闭包。`Image Comparer (rgthree)` 来自第三方插件，
目标机器不一定装，留着会让提交因"节点类型不存在"失败，而它对结果零贡献。
**误判防护**：加进集合前要求该 id 在节点表里存在——用户自己填的两元素列表
长得也像连接。裁剪只改内存副本，不回写模板文件。

**⑤ 中间文件只能落 temp 目录——因为 ComfyUI 没有删除接口。**
实测（2026-11-29）：`DELETE /api/assets/{id}` 返回 204 **但文件仍在磁盘上**
（只删数据库引用，见 `app/assets/services/asset_management.py` 的
`delete_asset_reference`）；`/userdata/{file}` 删的是 `user/` 目录。全仓库的
`@ROUTES.delete` 只有这两个。所以「用完就删」做不到，只能放到由 ComfyUI 自己
回收的位置：

- 输入图 `POST /upload/image` 带 `type=temp`，提交时 `image` 写
  `"<name> [temp]"`（`folder_paths.annotated_filepath` 认这个后缀，实测通过校验）
- 产物把保存节点换成 `PreviewImage`——它写 temp，且 `outputs.<id>.images[0]` 的
  形状与保存节点一致，取回逻辑不用分叉
- temp 目录在启动时被 `shutil.rmtree` 清空（`app/assets/lifecycle.py`）

**绝不改用 output 目录**（没有任何回收机制），也**绝不去 `os.remove`**
（要 `folder_paths` 拿路径，破坏 ①）。

**⑥ 产物有效性不按字节数判。** PNG 是无损压缩，一张 256×256 纯色图合法地只有
761 字节。判据是"能解析出尺寸且不小于 16px"，字节数只挡空响应。
（第一版写的 `MIN_OUTPUT_BYTES = 1024` 是错的，测试里当场抓到。）

**⑦ `replace_image()` 与 `sync_index()` 的索引语义故意不同。**
`sync_index` 是「现算 md5，找不到就追加一行」——对"内容变了、文件名没变"这个
场景是错的，旧 md5 的行永远匹配不上，新 md5 会追加 → 同编号两行。
`replace_image` 按**替换前的 md5** 定位那一行，原地改 md5 与 ext 两列，
**找不到就跳过、绝不追加**（那一行带着用户的 `post_id`）。

**⑧ 队列忙就拒绝，不等。** `wash_batch.py` 的 `wait_idle()` 会等 600 s；
编辑器里不能这样——用户可能在画布上跑整批，界面表现为「点了没反应」。

**⑨ 复用 `_recaption_lock`。** 去水印（ComfyUI 里跑）与 ToriiGate（子进程）争的是
同一块显卡，放进同一把锁，顺带让并发变明确的 409。

**⑩ 结果暂存两段式，确认后才动磁盘。** `run` 写 `runtime/wash_staging/<token>.png`
并返回预览 URL（服务端从暂存读流，**不暴露 ComfyUI 的 `/view`**——那个产物可能已被
清掉）。`apply` 才替换，`discard` 删暂存。暂存 token 只接受 `^[0-9a-f]{32}$`。

**内置模板不与 `wash_api.json` 共用**：后者是 8 步 + `int8_convrot` + `default`，
与用户实测结论（9 步锐度 +7~12%）相反。内置的是
`data/workflows/qwen_wash_9step.api.json` 与同目录的换白底变体
`qwen_whitebg_9step.api.json`（见 ⑭）。

**⑪ 设置里必须能看见「当前在用哪个模板」。** 规格写明模板路径填了但文件不存在时
**报错而不静默回退**——这带来一个界面义务：用户看到自己填的路径在输入框里，
很容易以为它在生效。所以设置 › 工作流加工面板有一块「当前使用」（绿点 = 内置、
蓝点 = 自定义，加 basename 与完整路径），它不是装饰，是唯一能自证「到底生效了没有」
的地方。

**⑫ 模板路径保存在时就校验存在性，且校验必须在所有字段之前。**
`api_save_config` 每个字段分支各自 `_save_config`，如果把校验写在
`comfy_wash_template` 那一段里，它**后面**的字段（API Key、百度凭据）会因为提前
`return 400` 而整批丢掉——用户填了 Key 又填了坏路径，Key 就白填了。
与既有 `root` 目录校验同一模式：提到函数开头一次性挡掉。
运行时（`run_image`）也会报错，但那时用户已经离开设置页、正等着出图，
早说省一次 60 秒的往返。

**⑬ `btnSaveSettings` 的第二个动作要看第一个的成败。**
原来是无条件 `await saveSettings(); await saveRecaptionPrompts();`，
于是配置保存失败时界面同时弹红「保存失败：模板文件不存在」和绿「提示词已保存」，
用户没法判断到底成没成。现在 `saveSettings()` 返回布尔，失败就不存提示词。

**⑭ 多个内置工作流：注册表在 `comfy_client`，选择有优先级。**
内置模板不再只有一份，`comfy_client.BUILTIN_WORKFLOWS` 是 id → 文件名 /
显示名 / 说明的唯一注册表，`BUILTIN_TEMPLATE` 只作为「默认去水印」的兼容别名。
`routes` 的配置回显、模板解析、`envcheck` 的路径推导都从这里取，**不要再出现
`"qwen_*.api.json"` 字面量**（同 §5.14 的路径知识集中原则）。

选择优先级：**请求体显式 `workflow` → 配置 `comfy_wash_workflow` → 老配置
（只有 `comfy_wash_template` 时视为 `custom`）→ 默认 `wash`**。`custom` 只在
模板路径非空时有效；清空路径时保存逻辑会把选择降回默认，不能留下一个必然失败的
选中项。

**自定义路径不再无条件覆盖内置**：升级前只要填了 `comfy_wash_template` 就会用它；
现在必须显式选中「自定义」。老配置靠上面的兼容规则保持原行为。
界面上填模板路径会自动把选择切到 `custom`（用户填路径就是想用它），
但保存后仍以选择字段为准。

**工具栏切换是「立即落盘」字段**（`POST /api/config` 只提交
`comfy_wash_workflow`），与翻译引擎同一条先例；设置页里的同名选择仍随
「保存设置」走，所以它同时是 `settingsDirtyFields` 的 pending 项。
加工请求还**显式带 `workflow`**：切换的落盘请求可能还没回来，不能靠配置先更新。

**换白底是提示词变体，不是另一条管线。** `qwen_whitebg_9step.api.json` 由
`qwen_wash_9step.api.json` 复制而来，只改 `TextEncodeQwenImage21.prompt` 与
`filename_prefix`。节点 id、槽位类型（`LoadImage` / `SaveImageAdvanced` /
`RandomNoise`）必须保持一致——`resolve_slots` 按 class_type 找，结构一漂就会
走到「找不到节点」的报错。想给用户新的处理方式时，先确认它是否只是提示词差异；
是的话复制模板比新增一套执行逻辑可靠得多。

**⑮ 局部编辑：标记是位置提示，不是硬边界。** Qwen-Image-2.1 的圈/涂抹/mask
只告诉模型「大概改这里」，官方也说明编辑可能溢出标记区域。所以「区域外严格保留」
不能只靠标记图，必须两步都做：

1. 区域并集作为 `noise_mask`（模板里的 `SetLatentNoiseMask`）；
2. 生成后用原图在 mask 外做像素合成（`localedit.composite_result`）。

只做第 1 步仍可能在 mask 边缘出现模型重绘的痕迹；只做第 2 步则模型会整图重画，
区域外虽然被盖回去，但接缝更明显。两步一起才是当前规格。

**前端只传矢量数据，不传大图。** 区域坐标是原图像素；后端 `localedit.render()`
用 PIL 画 mask 与彩色标记图。这样请求体小、渲染可单测，也避免 base64 大图
触发 aiohttp 的请求体上限。标记图与 mask 写在临时目录，请求结束就删；数据集里
永远不该出现 `marked.png` / `mask.png`。

**局部编辑模板的槽位靠 `_meta.title`。** 三个输入节点标题固定为
`source` / `marked` / `mask`，`resolve_local_edit_slots()` 按标题找，不按
「第几个 LoadImage」。同一张图出现两个同类节点时 `resolve_slots` 会拒绝，而
局部编辑本来就需要两个 `LoadImage`，所以它走独立的解析函数。

**局部编辑固定用内置模板。** 设置里的「自定义模板」只服务去水印/换白底；
局部编辑的三图槽位与合成步骤是写死的，换一份结构不同的 json 会直接报错。
要支持自定义局部编辑模板，得先定义一套槽位约定，而不是把路径接进去就行。

**颜色不是随便选的。** 前端从 8 个高饱和色里，按图片实际像素挑出现最少的 4 个，
避免标记和画面主色混在一起。后端只接受这 8 个颜色名；prompt 里用颜色称呼区域
（"In the red marked area: ..."），因为 Qwen 的提示词格式不支持坐标。

---

### 5.25 环境检查：文件、配置、运行三条轴分开

实现在 `envcheck.py`，接口 `GET /caption-editor/api/env/check`，面板在设置 › 状态 › 环境检查。
行为契约见 `openspec/specs/environment-check/`。

**① 只读：不加载模型、不联网、不写盘、不占显存。** 检查只做五件事：`stat` 拿体积、
读前 4 字节判 GGUF 魔数、解析模板 JSON、比对配置里的启用状态、读取已有子进程与
执行锁的快照。因此它可以被点任意多次，也不产生费用。**不要为了"更准"加一次试加载**
——那是 5 GB 的显存与十几秒等待，换来的信息（能不能真跑起来）静态检查本来也给不出。
运行状态由所有者提供：翻译直接读已有 `_localmt.quick_status()`，**不能调
`_get_localmt()`**——配置变化时它会卸载旧子进程，检查不能因此产生副作用。

**② 路径只从服务端配置推导，接口不接受任何参数。** 三条路径分别来自
`routes._localmt_model()`、`recaption.model_paths()`、`routes._comfy_wash_template()`。
`test_routes.py` 有一条断言专门对比「带 path 参数」与「不带」的响应必须完全相同——
这是防「接口被用来探测任意路径」，与 `api_reveal` 的白名单是同一条思路（§5.4）。

**③ 模型路径知识只在 `recaption.model_paths()` 一处。** 它原来是 `_caption_local()`
里的内联代码，抽出来是为了让检查与推理看到同一份推导。两处各写一份的典型症状是
「检查说有文件、跑起来说找不到」——最难查的一类，因为两边各自看起来都对。
`TORIIGATE_MODEL_NAME` / `TORIIGATE_MMPROJ_NAME` 两个常量也在这里，改名字要一起改。

**④ 模板校验必须复用 `comfy_client.load_template()` 与 `resolve_slots()`。**
四类错误（不存在 / 不是 JSON / 画布存档 / 缺 class_type）的文案都经过真机验证（§5.24 ②③）。
在 `envcheck` 里重写一份必然漂移，更糟的是会出现「检查通过但运行时失败」。
`ComfyError` 的 message 直接放进 `fix`，`detail` 只写一句短结论。

**⑤ 不再有 `unused`：文件状态与配置启用是两条轴。** `status` 只用
`ok` / `warn` / `fail` 描述磁盘事实，`enabled` 单独表达当前配置是否启用。
停用项仍如实显示「文件正常」或「文件缺失」，但**不计入 `summary.fail` / `warn`，
也不影响 `healthy`**。绝不能把「配置停用」「按需未加载」「已经成功用过」都写成
「未使用」——本地翻译有 120 秒空闲卸载，重新描述是一次性子进程，它们不常驻是正常语义。

**⑥ 运行状态只由对象所有者提供。** 翻译的 `loaded` 与 `unload_in_seconds` 来自
`LocalMT.quick_status()`：它用非阻塞 `acquire(False)`，锁忙就返回「加载或翻译中」，
绝不等待完整推理，也不做任何显存探测。重新描述与工作流虽然共用 `_recaption_lock`，
但必须由 `_inference_task` 区分持锁任务；**锁忙不等于两项都在运行**，API 重新描述
也不能点亮本地模型或工作流。重新描述在选定本次执行后端后写入 `recaption_local` /
`recaption_api`，**运行中切换配置不改变这次任务的归属**。运行状态不影响文件检测与汇总。
配置停用后仍存活的翻译
进程必须继续显示已加载与倒计时，不能把它藏成按需运行。检查不创建实例、不启动或
卸载模型；配置路径已变但尚未发起翻译时，旧实例的驻留状态不属于新配置。

**⑦ 每项独立失败，`run_check` 从不抛异常。** 检查是报告不是断言：一项意外出错
（路径里有非法字符、字段类型不对）只让那一项变 `fail`，其余项的结论仍有价值。
整份面板显示「读取失败」等于把已知信息也一起丢了。

**⑧ 检查结论不阻断任何既有功能。** 有 `fail` 时保存配置照样成功、引擎照样能切、
编辑器照样能打开。它也不参与 `settingsDirtyFields`——不修改任何可保存字段，
纳入会让「打开设置立刻关窗」误报有改动。

**⑨ 体积只报 `warn`，文件头才报 `fail`。** 阈值是宽松下限（抓残文件与占位文件），
不同量化档会落在阈值附近，所以不能当硬判据。`MIN_BYTES` 集中成一个字典。

**⑩ 目录定位是固定 ID 白名单，不是通用 reveal。** `POST /api/env/reveal` 只收
条目 `id`，由服务端重算路径并打开父目录；浏览器带的 `path` 一律忽略。
未知 ID 400、目录缺失 404、打开失败 500。不能接受任意路径，也不能复用数据集
`api_reveal` 的白名单——这里打开的是模型目录，不是数据集目录。

**⑪ 顺带修掉的一个 bug（2026-11-29）**：`comfy_client.resolve_slots()` 原来写的是

```python
try:
    out_id, _ = _pick_one(data, OUTPUT_CLASSES, "保存")
except ComfyError:
    out_id, _ = _pick_one(data, OUTPUT_FALLBACK_CLASSES, "输出")
```

`except` 把「有多个保存节点」的歧义错误一起吞掉了，转去查 PreviewImage，于是用户
看到「找不到输出节点（期望类型：PreviewImage）」——与事实相反（他有两个保存节点）。
违反 `openspec/specs/comfy-workflow-invocation/spec.md` 的「同类多个 MUST 拒绝并说明歧义」。
改成先 `any(find_nodes(...))` 数个数再决定回退。**教训**：用 `except` 做「没有就试下一个」
时，要确认被吞掉的只有「没有」这一种，不是「没有 + 有多个」。

---

### 5.26 语义检索：语料必须含中文，且是可选增强

实现在 `semantic.py`，接口在 `routes.api_tags_search`（混合模式）与
`api_env_check`（依赖检查）。规格见 `openspec/specs/semantic-tag-retrieval/`。

**① 被嵌入的文本必须同时含中文释义与英文名。** 这是功能成立与否的分界，不是偏好。
实测（`qwen3-embedding:0.6b`）：只用英文名做语料时，中文查询「银发」返回
`age_regression`（0.592，完全无关）；改成「中文 + 英文名」后同一查询返回
`silver_hair`（0.771）。原因：中文查英文名是跨语言检索，单语语料必然失配。
`semantic._corpus_text()` 是唯一构造点，改它要同步 `test_semantic.py`。

**② 只索引有中文释义的条目（≈1.06 万条），不是全量 14 万。** 没有中文桥的条目
在语义层没有增量价值（问中文答英文名）；扩到 14 万只让索引与建索引耗时放大 13 倍。
冷门 tag 仍靠字面检索——那本来就是它们唯一可用的路径。

**③ 混合检索：字面优先、语义补足、去重按正名。** `api_tags_search` 先跑字面；
`len(literal) >= limit` 时不发 embed（常见前缀 `whi`/`bre` 永远走快路径）。
语义项用 `td.DICT.get()` 补齐 count/中文后**按归一后的正名去重**——索引里存的是
字幕写法（`older`），tagdict 把它解析成正名（`aged_up`），若按原始名去重，
`older` 和 `aged_up` 会被当成两条分别放进结果（实测「银发」查询里 `aged_up` 重复
出现两次，2026-12-07 修）。

**③b 语义层能捞回字面层的结构性盲区——这是它最强的理由，不是「锦上添花」。**
tagdict 主表 `_by_name` 只收录 `danbooru.csv`（14 万条英文）里存在的条目；中文包
`Tags-zh-full-pack.csv`（2.1 万行）里有些条目**在 danbooru.csv 里一条都没有**，
它们永远进不了 `_by_name`，字面检索也永远查不到。实测（2026-12-07）：

- 中文包第 4253 行有 `bunny_girl,兔娘|兔女郎`，但 `grep '^bunny_girl,' danbooru.csv`
  **命中 0** → `bunny_girl` 不在 `_by_name` 里
- 所以 `search_chinese('兔女郎')` 只返回 3 条（`playboy_bunny` / `reverse_bunnysuit`
  / `translucent_bunnysuit`），**漏掉释义字面完全吻合的 `bunny_girl`**
- 语义索引的语料直接读中文包（不 join danbooru.csv），因此包含 `bunny_girl`，
  开启后以 0.6815 把它补进结果

**这是「语料必须含中文」（①）之外的另一条硬要求**：索引语料要**独立从中文包构建**，
不能为了「只索引 danbooru 里有的」而 join——那会主动丢掉这类只有中文包才有的条目。

**③c 搜索结果缓存必须随「保存设置」作废。** `app-editor.js` 的 `tagSearchCache`
键里含 `searchEpoch`，`invalidateTagSearchCache()`（每次保存设置调用）自增它并清空
缓存。原因：同一个词在语义开关两侧返回的条数不同（关闭只有字面、开启补足到 limit），
若键里不含版本号，**切换开关后仍命中切换前的旧结果**，表现为「开关切了搜索没变」。
只认「已保存」的状态，不读 DOM 当前值——服务端行为只在保存时变。

**③d 「没开语义也有 10 个词」正常，不是缓存泄漏。** 实测最常见的查询字面本来就满
10 条：`女仆`/`girl`/`花`/`猫`/`裙子`/`笑`/`whi`/`bre`/`long`/`hair`/`blue`/`dress`/
`smile` 全是 10。字面满数时语义层**根本不发请求**（③ 的快路径）。只有字面不足 limit
的查询（`兔女郎` 3、`白发` 1、`银发` 0、`背景虚化` 0、`手的纹身` 0）才会看到语义补足。

**④ 默认关闭、不可用即降级。** `embedding_enabled` 缺省 `false`。关闭时不发请求、
不建索引、不读索引。开启后 Ollama 没装/没起/模型没拉/超时——`sem.search` 一律返回
空列表，检索走字面结果，**绝不抛异常**。环境检查的语义条目在停用时不显示，也就
不会去探测服务（保持「能力没开就不碰 Ollama」的边界）。

**⑤ 所有 embed 调用走 `asyncio.to_thread`。** `routes.py` 是 aiohttp 协程；同步等
Ollama 会卡死整个事件循环（表现为「查个词整页转圈」）。`semantic.py` 自身同步、
无事件循环依赖，由调用方包线程池。

**⑥ 索引持久化 + 指纹，** 绝不每次启动重建。`runtime/tag_embeddings.npz` 内嵌
`model` / `dim` / `csv_mtime` / `csv_size` / **`hashes`**；任一不符或文件损坏 → 重建。
文件损坏视为 missing，不让检索报错。

**⑥b 重建是增量的，按条目内容哈希，不是整份重嵌。** 每条的身份是
`sha1(f"{name}\x00{zh}")`：旧索引里同哈希的向量直接复用，只嵌入新增/改过的条目。
实测（2026-12-07，真实 10633 条）：改 1 行 + 加 1 条，全量重建 155s（GPU）→
**增量 4.3s**，条目 10633→10634。判据必须是**内容**，不能用行号/行序——用户中间
插一行、删一行、调换顺序，行号全错位就退化成全量。中文释义也必须进哈希：它是被
嵌入文本的一部分，改了释义就必须重嵌。

旧版本产生的索引**没有 `hashes` 列** → `index_status` 判为 `missing`，走一次全量
重建，之后恢复增量。用户不需要手工删索引（实测这条路径在真实词库上跑通了）。

**⑥c 重建在后台线程，检索绝不等它。** `search()` 遇到 stale：非阻塞拿
`_BUILD_LOCK`，拿到就起 `start_rebuild()` 后台线程，**立刻用旧索引返回结果**；
拿不到（已有构建在跑）直接用旧索引。索引 missing/损坏时才返回空列表并起后台构建。
绝不能在调用线程里同步重建——实测会卡 13s（真实规模约 6 分钟），违反规格
「构建期间可用」。用旧索引而不是直接降级为纯字面：旧候选仍相关，只是可能缺最新
条目，丢掉整层语义能力是浪费。

**⑥d 构建状态用模块级标量快照，读取不加锁。** `semantic.build_status()` 返回
`{running, started_at, last_error, last_count}`。GIL 保证标量读取不会撕裂到崩溃，
最坏读到「刚结束但标志未更新」，下次查询就对；加锁只会让状态查询偶发等待。

**⑥e 词库更新后，字面层也要感知（tagdict 热重载）。** 光修语义索引不够：
`TagDict` 原来是进程内一次性单例，`_loaded` 一为真就再不读盘，改完 CSV 后
`search("silver")` 仍是 `[]`、`_by_name` 里没有新词——不重启完全不可用。现在
`ensure_loaded()` 每次都比对 `DANBOORU_CSV` 与 `ZH_CSV` 的 `(mtime_ns, size)`，
变了就重读。代价是每次检索多 2 次 `stat`（微秒级），收益是「改完立刻查」能生效。
刻意**不做 N 秒缓存**：那会让刚改完的查询在 N 秒内看不到变化，正好破坏本意。

重载必须**先建好新表再整体替换**，读失败时保留旧表——用户保存 CSV 的瞬间撞上
一次检索是真实场景，不能因此把词库清空。首次加载就失败则不记指纹，让下次重试。

**⑦ 默认跑 CPU（`embedding_num_gpu=0`），不做自动切换。** GPU 只快约 20ms
（19 vs 41ms），却占 1.6 GB 显存（实测 `/api/ps` 里 `size_vram` 与 `size` 相等，
即全部权重进显存），会和 ToriiGate(4.6GB)/Hy-MT3(5.6GB) 抢 8 GB 卡
（§5.13）。自动切换需要探测显存，那是副作用（§5.25）。要 GPU 在设置里显式开。

**`num_gpu` 的取值是 `0` 或 `-1`，负数绝不能夹成 0。** Ollama 的语义是「层数」：
未指定或负数 = 尽可能多加载到 GPU，`0` = 不进 GPU。前端下拉选 GPU 时发的就是
`-1`。`routes._normalize_num_gpu()` 是唯一归一化点（读写共用），**曾经**在保存与
读取两处都写 `max(0, n)`，把 `-1` 静默改成 `0` → 用户选了 GPU、磁盘存成 CPU、
重新打开设置又显示「CPU（推荐）」，看着像显示 bug，实际是值被写坏。
`test_routes.py` 里原先那条「num_gpu 负数夹到 0」断言把错误行为固化成了契约，
已改成「`-1` 原样落盘、原样读回」。**修完必须重启 ComfyUI** 才生效
（aiohttp 路由 import 时注册，§3.2）——用户「刚重启过 8188」仍看到 CPU，
正是因为那次重启发生在修复之前。

**⑧ `ollama_base_url` 只接受回环地址。** 这个地址会被服务端拿去发请求，接受任意
主机等于开 SSRF 面（与 `api_reveal` 白名单同一思路）。`_is_loopback_url()` 用
`urllib.parse` 解析而非字符串前缀——`http://127.0.0.1.evil.com` 前缀像回环、实际不是。
校验放在所有配置字段之前（§5.24 ⑫ 的教训：提前 return 会丢掉后面的字段）。

### 5.27 批量删除与审阅筛选：预览只读、逐条执行、只清真正删掉的那张

实现在 `datasets.py` / `reviewed.py` / `routes.py` 的 `/api/images/delete-*`
与前端 `app-images.js` / `app-core.js`。规格见
`openspec/changes/batch-delete-images/`、`openspec/changes/review-filter/`（均待归档）。

**① 预览接口必须只读。** `delete-plan` 只调 `_pair()` 和读审阅映射，不写
`.caption_bak/`、不建 `.caption_history/`、不碰 `index.tsv`。预览顺手写盘会让
「点开确认框又取消」也留下副作用。

**② 执行逐条重校验，复用 `delete_stem`。** 计划之后磁盘可能变了：每条先
`image_exists()`，再走同一套图片枚举 + 伴生文件回收站逻辑。单条失败只记该条，
不能中断整批。缺 `send2trash` 时必须在第一条之前 501，整批磁盘不动——删除没有
硬删兜底，绝不退化成 `os.remove`。

**③ 路径与数量。** root 必须过 `_writable_root_of`；stem 必须
`os.path.basename(stem) == stem`，带 `..\\`、`/`、绝对路径一律 400，不静默归一化；
最多 1000 条，去重保序。删除是破坏性操作，猜用户想删哪个比拒绝更危险。

**④ 审阅键在数据集级文件里。** 单张 `delete_stem` 不会也没法删 `.caption_reviewed.json`
里的键；批量接口必须对成功删除的 stem 调 `reviewed.remove_many()`。它只写一次，
没有可删键时完全不写盘。清理失败不能让接口报 500——文件已经进回收站了，
返回 `review_error` 让前端警告，别让用户以为没删。

**⑤ 索引同步一次。** `sync_index(root, deleted)` 已实现「图片不在 → 移除行」，
批量执行完统一调一次，不要逐条写 `index.tsv`，也不要重写 md5 逻辑。

**⑥ 只清「真正被删掉的那张」当前图。** `clearEditorForDeleted(state.currentStem)`
看着像条件判断，实际恒真（参数就是当前值）。批量删别的图时必须先判断
`deleted.includes(state.currentStem)`，否则用户正在编辑的图会被无故清空。
这是 2026-12-08 合并两个并行改动时实际踩到的坑。

**⑦ 审阅筛选是纯客户端视图。** `reviewMatches()` / `normalizeReviewFilter()` 在
`core.js`；`visibleItems()` 先筛选再审阅，搜索不能把筛选外的条目带回来。进度
「已审 X / Y」从 `state.items` 算，不新增接口。筛选值存
`captionEditor.reviewFilter`，非法值回退 `all`。

**⑧ 可见集合变了，所有「序号型」操作都要跟着变。** `step()` 必须在
`visibleItems()` 里移动；当前图被筛掉时前进从第一条、后退从最后一条开始。
「定位到列表」要同时清搜索和审阅筛选，否则当前图根本不在 DOM 里。
切换筛选还要清空批量勾选——勾选只对眼前可见集合有意义，留着隐藏项等于给
「删除看不见的文件」留后门。

**⑨ 筛选把当前图藏起来要解释。** 在「未审」视图标记已审（或反过来），行消失是
对的，但当前图不能自动跳走，且要 toast 说明「列表已按筛选隐藏」。否则用户会
以为文件被删了。自动跳下一张也不做——会抢走回看刚标记那张的机会。

**⑩ 删除撤销建立在「删除前复制快照」上，不建立在回收站上。**
Python 没有跨版本可靠的「从回收站取回指定文件」接口，所以
`datasets.snapshot_batch()` 在 `send2trash` 之前把文件与清单复制到
`<dataset>/.caption_trash/<batch_id>/`。删除语义没变（仍进回收站），
但撤销走的是这份副本。**快照失败必须中止整批删除**——承诺可撤销却拿不到
副本，就不该开始删。

清单里必须同时存 `index.tsv` 原行（含位置）与审阅时间戳：只搬文件会让
「图片回来了但索引没有它、审阅状态丢了」。恢复时目标已存在就跳过并记
`conflicts`、保留快照，绝不能拿旧内容盖新内容。

**⑪ 批次号由前端生成，多 chunk 共用一个。** 一次批量删除会按 10 条切成多个
`delete-apply`；若服务端逐请求生成批次号，撤销就得记一串 id。前端生成
`b<时间>-<随机>`，服务端只校验 `^[A-Za-z0-9_-]{1,64}$` 并把它当目录名，
不参与任何路径解析。

**⑫ 删除撤销项与文本快照不是一回事。** 文本快照属于当前文件，
`selectFile()` 换文件必须清掉；删除项属于数据集，必须保留：

```js
state.undoStack = state.undoStack.filter((s) => s.kind === 'delete');
```

只清文本项，别再把整个栈清空。`undo()` 对 `kind === 'delete'` 走
`/images/delete-undo` 并刷新列表，不往重做栈里放——「重做删除」需要重新
快照并再次删除，没有安全的实现。

**⑬ 只查不建的路径函数要用 `find_history()`。** `history_path()` 会
`makedirs`；快照/删除这类「先看看有没有」的流程用它，会给一个没有历史的
条目凭空造出 `.caption_history/`，破坏「预览只读」。`_adjacent_history()`
已改走 `hist.find_history()`。

**⑨ 测试里 `\b` `\s` 别写进 JS 模板字符串。** `test_editor_frontend.js` 用
`` vm.runInContext(`...`) `` 跑断言；正则里的 `\b` 会被转义成退格符 `\x08`、`\s`
变成字面 `s`，导致匹配恒假。用 `String(x).split(' ').includes(c)` 这类不含反斜杠的写法。

**⑩ `≈` 标记有三个渲染点，必须同时标。** 语义结果要让人能区分「词库确定命中」与
「向量猜的」（`source: "exact" | "semantic"`）。渲染候选的地方是三处副本：
`app-editor.js` 的 `renderSuggest`（「还能怎么说」）、`showInputChips`（替换框输入
候选）、`app-tag.js` 的 `loadAddTagHelp`（Tag 模式新增 tag）。漏一处就出现
「一个弹窗标了、另一个没标」。样式同为 `.suggest-semantic` 虚框 + `.chip-sem` 的 `≈`。
`test_editor_frontend.js` §28.9/28.10 三处都有断言。

**⑪ 测试里要让沙箱的 `setTimeout` 立即执行。** 沙箱桩的 `setTimeout` 是空实现
（不执行回调），Tag 模式的 500ms 防抖永远不触发。测 `loadAddTagHelp` 时必须临时把
`sandbox.setTimeout` 换成立即执行的版本，测完再换回。

**⑫ 索引状态行是纯函数 `semanticStatusText()`，文案只写在一处。** 后端给的是
`state`（ready/missing/stale）+ `reason`（dictionary_changed/model_changed）两个
维度，外加 `build.running` / `build.last_error`。文案若散在渲染处，加一个 reason
就漏一处。`app-core.js` 的 `refreshSemanticStatus()` 只负责取数与写 DOM，
`rebuildSemanticIndex()` 负责 POST + 轮询（2 秒一次，构建结束或离开面板就
`stopSemanticPoll()`）——不留后台定时器空转。`selectSettingsTab()` 切到
`semantic` 才拉状态，切走就停轮询。

**为什么状态行不能省**（§5.24 ⑪ 同一条理由）：用户改完词库，索引会 stale，
重建是后台的分钟级动作。没有状态行，用户只能靠「搜不到」猜，而分不清是
「还没建」还是「建失败了」。

### 5.28 拖拽排序：一个内核、三处落地、左栏只改顺序

实现在 `editor/drag-reorder.js`（内核）+ `core.js`（纯函数）+ `app-tag.js` /
`app-editor.js` / `app-core.js`（三处接入）。规格见
`openspec/changes/add-drag-reorder/`。纯函数在后端还有个孪生实现：
`datasets.plan_reorder`。

**① 一律用 pointer 事件，不用 HTML5 原生 `draggable`。** 原生方案在 Electron
里拖拽幽灵图不可控、触屏根本不触发、`dragover` 漏一处 `preventDefault` 就整个
静默失效。内核里 `pointerdown` → 移动 5px 才进入拖拽 → `pointermove` 算落点 →
`pointerup` 提交。5px 阈值是「点击 vs 拖拽」的唯一分界，**不要调小**（手抖会
把点击变成拖拽）。

**② 拖完必须吞掉一次 click。** 拖动结束时浏览器仍会派发一次 click，落点如果
恰好是另一个条目就会顺手打开/选中它。内核用一次性捕获监听吞掉，并且加
`setTimeout(...)` 兜底清掉——拖到容器外松手时 click 可能不来，监听器会一直
挂着，之后吞掉用户真正的点击。

**③ 指示线用 `box-shadow` 类，不插 DOM 节点、不加 border。** 插入真实节点或
改 `border` 都会改变布局，被拖元素与目标同行抖动，指示线会来回闪。缩略图网格
是两列，所以 `orientation` 支持传**函数**（`state.thumbMode ? 'flow' : 'vertical'`）。

**④ tag 与整句重排共用 `moveInArray`，且都是插入语义。** 交换语义在密集布局里
看起来像「换了个位」，而用户要的是「挪过去、别的顺延」。`moveTag` 已改为委托
`moveInArray`，**不要再各写一份 splice**。

**⑤ 整句重排时 `seps` 是位置属性，不跟句子走。** 这是实测撞出来的方向：
直觉做法是「sep 属于句子、跟着搬」，但它有一条退化路径——原末句的 sep 是空串，
被拖到中间就必须凭空补一个空格，那是在改用户没让改的东西。位置属性没有退化：
`A⏎⏎B C` 把 C 拖到最前得 `C⏎⏎A B`，空行仍在 1↔2 之间。项目实测 177 张字幕
**0 张**含空行（§5.1），纯理论场景取「最少意外」。两个必须做的规整：中间槽为空
补空格（否则两句粘连）、新末句的 sep 一律清空。

**⑥ 整句重排要同步搬 `state.translations`。** 译文数组按 index 对应句子，
只搬句子不搬译文 → 中文串句。`moveInArray(state.translations, from, to)`。

**⑦ 整句只从 `⠿` 手柄发起。** 句子正文几乎全是 `.word`，整块可拖会与点词选中、
双击原生选字抢鼠标；阈值只能挡手抖，挡不住「想选词结果拖了一句」。

**⑧ 左栏拖动只改内存顺序，重命名必须过预览。** 一次拖动可能意味着几十个文件
同时换号，训练脚本按编号读数据，换号是不可逆的语义变动。所以拖动只重排
`state.items`，松手 `openReorderPreview()` 弹出**同一个** `#renameModal`
（隐藏规则行），取消则 `loadList()` 回滚，确认才走既有的 `/images/rename-apply`。

**⑨ 编号沿用现有号段，不从 1 重排。** 「只换顺序」不该顺手改命名风格。号段 =
这些 stem 现有的号码集合（升序），前缀取多数派，补零宽度取数字段中位。
所以删过图的（现存 1、3、4…）拖动后还是这些号，不会凭空补 2。无数字后缀的
条目（`reference`）不参与换号。实现只有后端一份（`datasets.plan_reorder`），
前端预览现取 `/images/rename-plan`；旧的前端孪生 `reorderStemPlan` 已删除（无调用方且已漂移）。

**⑩ 搜索/审阅筛选/批量勾选时禁止拖左栏。** 可见集合只是全体的一部分，而换号
是对整个数据集做的——拖一个子集再重排，用户看到的顺序和实际写入的编号对不上。
`canDrag` 一并挡住这三种状态，宁可禁用。

**⑪ 重复挂载前先销毁旧内核。** 每次 `renderFileList` 都重建条目，但内核挂在
同一个容器上（事件委托）。不 `destroy()` 就再建一个，一次拖动会触发多次提交。
`wireFileListDrag` 用模块级 `fileListDragHandle` 记住上一次的实例。

### 5.29 三栏分隔条：只在宽屏接管栅格，宽度存「比例」不存像素

实现在 `editor/splitter.js` + `style.css` 的「三栏分隔条」一节。`#mainRow`
在 `≥992px` 从 Bootstrap flex 栅格改成 5 列 CSS Grid：
`左栏 | 分隔条 | 图片栏 | 分隔条 | minmax(0, 1fr)`；`<992px` 仍走原来的
`col-12` 堆叠，两条 `.pane-splitter` 由 CSS `display:none`。**不要删列上的
`col-12 col-lg-*` 类**——窄屏布局还靠它们，Grid 只在宽屏覆盖。

- **宽度存比例，不存像素**：`captionEditor.paneWidths` 是 `{left, image}`
  两个 0–1 的小数。窗口变宽时三栏同比伸展；存像素会让右栏独自吃掉所有增量。
- **`PANE_FIXED_WIDTH` 必须与 CSS 对齐**（`test_invariants.py` 守）：改 `--ce-splitter-w` 或 `column-gap` 时同步改 JS。
- **拖动只改相邻一栏，编辑栏吃剩余空间**：左分隔条固定图片栏，右分隔条固定
  左栏。两栏同时按 delta 缩放会让鼠标下的分隔条自己跑。
- **窗口变窄时按比例夹紧，但不要回写 localStorage**：`applyPaneWidths` 只在
  本次渲染里压缩，用户保存的比例要在宽窗口恢复。
- **双击 / `Enter` 复位**：移除行内 CSS 变量并删掉存储键，回到 CSS 默认比例
  （`≥1200px` 是 2/4/6，`992–1199px` 是 2/3/7）。不要写死一套 2/4/6。

### 5.30 字幕存储：一个 `captionstore` 模块统管读、写、备份、历史、信封

实现在 `captionstore.py`。**一个字幕有四条写路径**（正常保存、历史回滚、触发词前置、
触发词移除）和**五条读路径**（取字幕、搜索、历史时间线、历史 diff、触发词分类），
它们都要过同一条序列：路径包含校验 → 首次覆盖备份 `.caption_bak/` → tmp+replace
原子写 → `hist.append` → 切句 + 查译文缓存。所以这一序列只在 module 里有一份。

- **`routes.py` 只做 HTTP 适配**：`cs.CaptionPathError` → 403、`CaptionNotFound` → 404/空、
  `CaptionError` → 500 或批量循环里的 `failed` 条目。module 不 import aiohttp，
  测试直接断言领域异常。路径包含只有一份实现（`captionstore.contained_path`，`realpath` 解析符号链接），`_safe_join` 委托它；`_read_caption_or_empty` 只吞「缺失/读不了」，`CaptionPathError` 照常 403。
- **`save_caption` 内部做备份 + 原子写 + 记历史**，返回 `.txt` 路径；`api_restore`
  不走它——从 `.bak` 复制回来保持「不产生新备份、不记历史」的既有语义，只调
  `caption_envelope`。
- **`caption_envelope(text, cache)` 接受 cache 作参数**，不读 routes 的 `_get_cache()`
  （`codebase-design` 的「接受依赖，不要创建依赖」）。
- **只读视图用 `_read_caption_or_empty`**（`routes.py` 的唯一薄封装）：搜图、历史
  时间线/diff 把「没有/读不了」都当空串；`api_caption_get` 则必须区分 `exists:false`
  与读取失败 500，走原始的 `cs.read_caption` 异常分支。
- 旧的 `_caption_stem`（死代码）、`_read_caption`、`_ensure_bak` 都随重构删除；
  AGENTS §5.14 的路径知识「只在 `history.py`」不变，`captionstore` 调 `hist.bak_path`。

### 5.31 图像相似度：独立 venv 不能放 custom_nodes 下，索引只写 runtime/

实现在 `similarity.py` / `similarity_worker.py` / `editor/app-similarity.js`，规格见
`openspec/changes/add-image-similarity-filter/`。

**① 独立 venv 默认在 `<ComfyUI>/.venv_similarity`，不在插件 `runtime/` 下。**
模型要求精确 `transformers==5.11.0`，不能动 ComfyUI 共享 `.venv`。实测本机
`custom_nodes` 目录带 `Low Mandatory Level` 标签（还带一条 `DENY DELETE_CHILD`），
**从其中启动的任何 exe 都会以低完整性运行，且读不了自己旁边的 `pyvenv.cfg`**
（venv 启动直接报 `failed to locate pyvenv.cfg`，拷贝到普通目录也会带着 Low 标签继续失败，
只有放到 `custom_nodes` 外的正常目录里才以 Medium 完整性运行）。所以脚本与
`routes._similarity_python` 的默认值都指向 ComfyUI 根目录与 `.venv` 并列；
配置 `similarity_python` 可覆盖。模型默认 `<ComfyUI>/models/LLM/<模型名>`，
同样不可放 `custom_nodes` 下。

**② 推理只在子进程里做。** `similarity_worker.py` 沿用 §5.10 的协议通道隔离与
§5.11 的空闲看门狗（`os._exit(0)`）。`routes` 用 `_recaption_lock` +
`_inference_task="similarity"` 串行化；构建真正要嵌入前先
`_release_localmt_for_recaption()` 腾显存（仅 todo 非空时，仅删图不启动模型/不卸载）。
**不调用 ComfyUI `/free`**，不碰画布模型；API 不自动装依赖、不自动下载模型。

**③ 索引文件名与增量判据。** `runtime/image_embeddings/<sha1(normcase(abspath(root)))>.npz`，
内嵌 `model/dim/preprocess` 与每张图的 `(mtime_ns, size)`；嵌前 L2 归一化、存 float32。
按指纹增量复用，删除自动剔除；不能只凭条数或行号判断新鲜度。索引过期时 scores/groups
一律 409，不做静默重算。写索引走临时文件 + `os.replace`；失败保留旧索引。
**绝不往数据集目录写任何相似度文件。**

**④ 相似度视图只改变 `visibleItems()` 的结果。** 「与当前图相似」的参照在进入模式时锁定，
点别的图只换当前图、不改参照；参照始终置顶 100%。「重复组」是单链接聚类（链式传递），
只显示 ≥2 的组，组内按 stem 顺序、编号最小者为代表；「每组留首张」只勾选当前可见的
非代表成员。模式/阈值/排序变化清空批量勾选，相似度筛选生效时禁用左栏拖拽。
阈值和排序存 localStorage（`captionEditor.simThreshold/simSort`），模式与参照不持久化。
「定位到列表」也会先退出相似度筛选。

**⑤ 空列表文案要区分原因，且不自动跳走。** 当前图被筛选隐藏时只 toast 提示、不换图；
`emptyFileListState` 返回 `{text, clearFilter, clearSimilarity}`，空态按钮按原因给
「查看全部」。显示用 `textContent`（沿用 §3.2）。
---

## 6. 前端陷阱（都实际踩过）

### 6.1 `WEB_DIRECTORY` 必须是 `./js`

`test_invariants.py` 守：`__init__.py` 的 `WEB_DIRECTORY == "./js"`、`js/` 无 bootstrap、`editor/vendor/` 有 bootstrap。ComfyUI 会把 `WEB_DIRECTORY` 下每个 `*.js` 注入前端；Bootstrap 放进去会炸整个画布样式。

### 6.2 `.btn` 是 inline-block

`.btn-mag` 曾经自己压 `--bs-btn-padding-y/-x` 和 `font-size`，结果 🔍 是 27.4×16.1
而同排 📂 是 36.6×30.3，高矮差近一倍。**不要覆盖 `--bs-btn-*` 变量**，
尺寸交给 `.btn-sm` 统一管。

### 6.2.1 Bootstrap 的 `display` 会盖掉 `[hidden]`

`.btn-group { display: inline-flex }` 的优先级高于 `[hidden]` 的 UA 样式，
所以 `el.hidden = true` 对这些元素**不起作用**——实测 `bar.hidden` 读出来是
`false`（属性设上了），但 `getComputedStyle().display` 仍是 `flex`，元素照常可见。

凡是给 `.btn-group` / `.d-flex` / `.row` 这类自带 `display` 的容器做显隐，
必须补一条自己的规则：

```css
.localmt-bar[hidden] { display: none !important; }
```

排查时别只看 `hidden` 属性，要同时看 `getComputedStyle().display` 和 `offsetWidth`。

### 6.2.2 浏览器 fetch 禁止 GET/HEAD 带 body

`fetch(url, {method: 'GET', body: ...})` 直接抛
`Request with GET/HEAD method cannot have body`。

**踩过的坑**：改动总览原本用「GET + body」把前端的 `unsaved` 传给后端再传回来。
我用 aiohttp 的 `TestClient` 验证——它**不检查这条规范**，测试全绿，
真浏览器一打开就报错。用户看到的是一行红字，不是功能。

规矩：

- GET 只带 query；要 body 就用 POST
- **纯前端状态不要绕服务器**：`state.unsaved` 本来就在浏览器手里，
  渲染时自己合并即可，没必要传上去再传下来
- **HTTP 接口不能只靠 `TestClient` 验收**，必须用真浏览器跑一遍
  （`ego-browser` skill）。`TestClient` 会放过一些浏览器层面的硬约束。

### 6.3 `animation-fill-mode: forwards` 优先级高于主题覆盖

深色主题下想改命中高亮的 `background`，只写普通声明会被动画终态帧盖回去
（实测变成浅灰字压浅橙底，对比度约 1.0，完全看不见）。正确做法是
**换一个 `animation-name`**（见 `word-hit-blink-dark`）。

### 6.4 悬浮面板必须 `pointer-events: none`

放大镜面板有 `z-index`，如果接受鼠标事件会偷走下面元素的 `mousemove`/`mouseleave`，
表现为「悬浮跟随卡死」。所有控件放在**固定表头**里，不放悬浮面板——面板会随光标
翻边，按钮会跑，点不中。

### 6.5 缩略图网格必须写死行高

`.list-group` 继承 `display:flex; flex-direction:column`，改成 `display:grid` 后
`grid-auto-rows: auto` 算不对（实测行间距 25px 而内容 99px，相邻行重叠）。
`grid-auto-rows: 140px` 是实测拐点。

### 6.5.1 给 `overflow:auto` 的 flex 子项加 `min-height: 0`

图片卡片为了让底部操作区（「定位到列表」）贴下缘，改成了 `d-flex flex-column`，
`#imagePane` 给 `flex: 1 1 auto` 吃剩余高度。**只写 flex 不够**：flex 子项的
`min-height` 默认是 `auto`（内容高度），小视口下它会拒绝收缩、把 footer 顶出容器。
必须补 `min-height: 0`，`overflow: auto` 才真的在容器内滚动。

验证方式不是看截图：`getBoundingClientRect()` 比 `pane.bottom` 与 `actions.top`，
大图时还要看 `scrollHeight > clientHeight` 确认真的在滚而不是撑开了卡片。

**放按钮不要放进 `overflow:auto` 的容器内部**：会随内容一起滚走，大图时点不到。
正确做法是放在 `.card-body` 之后的独立 footer，`flex: 0 0 auto`。

### 6.6 Electron 环境限制

- `window.prompt()` 直接返回 null（表现为「点了没反应」）→ 一律用 Bootstrap 弹窗
- `window.open()` 会开系统浏览器 → 用同页全屏浮层 + iframe
- `beforeunload` 会拦住程序化导航 → 离开前先 `allowLeave = true` 并移除监听

### 6.7 `aiohttp` 静态路由要 `{name:.+}`

`{name}` 只匹配单段，`vendor/bootstrap.min.css` 会 404（`test_routes.py` 守）。

---

## 7. 改动流程

### 7.0 先判断要不要开 change

这个项目是**人提需求、AI 实现**。规格不是流程负担，而是让人能在写代码前审到方案。

| 改动类型 | 怎么做 |
|---|---|
| 新行为、新接口、行为契约变更 | **开 change**：`/openspec-propose <名字>` |
| 修 bug、改注释、调样式、测试补充 | **直接改**，不开 change |
| 纯重构（外部行为不变） | 可开 change 并标 `skip_specs: true`，也可直接改 |

判据是「**外部可观察行为变了吗**」。变了就要有规格，没变就别走流程。

**change 的生命周期**：

```bash
openspec new change <kebab-case-名字>     # 或 /openspec-propose
# 依次写 proposal.md → specs/<capability>/spec.md → design.md → tasks.md
openspec validate <名字>                   # 必须通过
# …实现，逐条勾 tasks.md…
openspec archive <名字> -y                 # 归档，spec delta 合并进 openspec/specs/
```

四个文件各管什么：

| 文件 | 内容 | 不写什么 |
|---|---|---|
| `proposal.md` | 为什么做、改什么、涉及哪些能力 | 实现细节 |
| `specs/*/spec.md` | 可验证的行为契约（WHEN/THEN） | 函数名、库选择 |
| `design.md` | 技术选型与取舍、备选方案为何被否决 | 重复 proposal 的动机 |
| `tasks.md` | 可勾选的实施清单 | 大段说明 |

**`design.md` 是可选的**：纯文档补录、纯配置调整这类没有技术决策的改动不用写。

**capability 怎么命名**：按「一组相关的外部承诺」切，不按文件、不按提交历史。
拿不准时先 `openspec list --specs` 看现有边界，`openspec show <id> --type spec`
读全文，**复用已有路径而不是造近义名字**。

**改完行为要顺手核对规格**：如果实现和 `openspec/specs/` 里的描述不一致，
要么改实现，要么开一个 change 改规格——**不要让两者漂移**。

### 7.0.1 OpenSpec 本体

- 装机：`npm install -g @fission-ai/openspec@latest`（需 Node ≥ 22.20）
- 本项目已 `openspec init --tools zcode,agents --scope project`
- **`.agents/` 与 `.zcode/skills/` 是生成产物，已 gitignore**。丢了跑 `openspec update` 重建。
  `openspec/specs/` 与 `openspec/changes/` 是真源，必须入库。
- 界面语言在 `openspec/config.yaml` 的 `context` 里锁成 zh-CN；结构标题保留英文。
- telemetry 已关（`openspec config set telemetry.enabled false`）

### 7.1 通用步骤

```
1. 读相关文件的现有注释 —— 大部分坑都写在注释里了，别再踩一次
2. 读 openspec/specs/ 里对应能力的规格，确认你要改的行为是怎么被承诺的
3. 改代码
4. for f in editor/*.js; do node --check "$f"; done   （改了前端时）
5. 跑 tests/run_all.py（自动发现全部测试）
6. 需要真机验证的，提醒用户重启 ComfyUI，然后自己用 curl / 浏览器验
7. 清理测试产物（数据集里的临时 .txt/.png/.bak/.caption_history）
8. 行为变了就改规格（见 §7.0），然后一起提交
9. git commit（中文 commit message，说明「为什么」而不只是「改了什么」）
```

**提交信息风格**：先一句结论，然后分段说明根因。踩过的坑要写进 commit body，
因为 `git log` 是这个仓库的第二份文档。

### 7.2 日常开发在 `dev`

```bash
git branch --show-current    # 应该是 dev
```

`main` 只用来标记「已验证的稳定点」。所有改动先在 `dev` 上累积，
包括中间的修 bug 提交——保留历史比 squash 更有用，`git log` 能看出
某个坑是怎么被发现和修掉的。

### 7.3 合并到 `main` 的检查清单

合并前**逐条**跑，不要只看「测试绿了」：

```bash
# ① 工作区必须干净
git status --short                     # 空

# ② main 必须是 dev 的严格祖先（否则有分叉，不能快进）
git log --oneline dev..main            # 空
git merge-base --is-ancestor main dev && echo ok

# ③ 没有敏感文件被跟踪
git ls-files | grep -Ei 'baidu_config|editor_config|translation_cache|thumb_cache|\.bak$|\.tmp$'
# 必须为空。baidu_config.json 里有明文密钥。

# ④ 密钥从未进过历史
git log --all --oneline -- baidu_config.json    # 空

# ⑤ 全部测试全绿（一条命令，自动发现）
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/run_all.py
```

全部通过后：

```bash
git checkout main
git merge --ff-only dev      # --ff-only 是保险：有分叉就报错而不是造 merge commit
git tag -a v1.1 -m "..."     # 打 tag，注释里写清楚这一版包含什么、还差什么
git checkout dev             # 切回 dev 继续开发
```

**最后那步不能省**。实测踩过：合并完停在 `main` 上直接改了文档并提交，
结果 `main` 领先 `dev` 一个提交——正好违反这条流程本身。
如果真发生了，在 `dev` 上 `git merge --ff-only main` 追平即可，别 `reset`。

打 tag 时注释要包含**已知未做的事**，否则过几个月看到 tag 会以为功能齐了。

### 7.4 为什么用 `--ff-only`

这个仓库**没有 remote**，合错了没有「从远端重拉」这条路。
`--ff-only` 保证合并永远只是移动指针，不产生需要手工解的 merge commit。
如果它报错，说明 `main` 上有 `dev` 没有的提交——先搞清楚那条提交是什么，
不要用 `git merge`（非 ff）或 `reset` 硬压。

### 7.5 tag 命名

| tag | 含义 |
|---|---|
| `v1.0` | 一次功能收敛后的稳定点，注释里列全功能清单 |
| `working-v1` | 历史遗留的可用基线，保留不动 |

新 tag 用 `vX.Y`，Y 在功能收敛时递增。不要复用旧名字。

---

## 8. 常用验证命令

```bash
# 服务活着吗
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8188/caption-editor/api/config

# 新路由挂上了吗（404 = 没重启）
curl -s -o /dev/null -w "%{http_code}\n" \
  "http://127.0.0.1:8188/caption-editor/api/history?root=<dir>&stem=001"

# 词库规模
curl -s http://127.0.0.1:8188/caption-editor/api/tags/info

# 当前配置的数据集（配置已迁到 runtime/）
.venv/Scripts/python.exe -I -c "import json;print(json.load(open('custom_nodes/ComfyUI-caption-dataset/runtime/editor_config.json'))['root'])"
```

浏览器验证走 `ego-browser` skill，不要用 curl 猜 DOM 状态。
量尺寸用 `getBoundingClientRect()` + `getComputedStyle()`，别靠截图目测。

---

## 9. 已知未做的事

- **跨文件批量翻译**：`translate()` 只作用于当前文件。60 张要逐张点。
  同理**查找替换也只做当前文件**，跨文件批量替换（写 N 个 `.txt`、.bak 每文件只留首次、
  历史上限 50 条，误换难整体回退）暂不做。
  共享缓存会让重复句子不重复计费，但 UI 上没有批量入口。
  例外：**触发词批量前置已做**（2026-11-28，`/api/triggers/*`，规格并入
  `openspec/specs/caption-editing/`）——它每张走完整保存语义（备份/原子写/历史），
  且只做「开头加词」这一种低风险改写，与通用批量替换的不可回退不同。
- **图片管理还没做的**（2026-11-27 实现，2026-11-28 归档：`datasets.py` +
  `/api/images/*`、`/api/image/*`，规格在 `openspec/specs/dataset-image-management/`；
  批量删除已于 2026-12-08 实现，见 §5.27）：
  - **正则改名规则**：只有「前缀+序号补齐」与「顺序重编号」。规则是纯函数
    （`plan_prefix_renumber` / `plan_renumber`），加一条解析分支即可。
  - **跨数据集移动/复制**：不在范围内。
  - 关键约束见 §5.19 与 §5.20——那两节是这套功能的踩坑记录，改之前先读。
- ~~**`.bak` 会在数据集目录里堆积**~~ 已解决（2026-11-26）：备份改到
  `<dataset>/.caption_bak/`，点开头，训练脚本的 `*.txt` 扫不到；旧文件在首次保存/
  列表/还原时自动迁移过去。仍需注意：**没有「清理全部备份」入口**，只能逐个还原。
- **Tag 模式还没做的**（行为契约见 `openspec/specs/tag-review/`）：
  - ~~**拖拽重排**~~ 已做（2026-12-11，见 §5.28）：chip 可拖，浮条的 `←` `→` `置顶`
    保留——精确挪一格仍比拖拽稳，拖拽补的是「整体重排」。
  - **权重语法**（`:1.2`、`(x)1.2`）和 **`[]`/`{}` 嵌套**：实测 177 张里 0 张用到，
    没实现。真出现时 `splitTags` 纯逗号切会切坏，届时再补解析。
  - **批量操作**：仍是一张一张审。但**有审阅标记了**（§5.22）——每张审完点
    「✓ 标记已审」，左栏显示「已审阅/未审阅」，重开数据集能直接看出还剩哪些没轮上。
- **拖拽还没做的**（§5.28）：句内单词拖拽、跨数据集拖动条目、触屏长按拖拽。
  触屏仍用浮条按钮（它们本来就在）。
- **没有 CI**：测试靠手动跑。改完务必自己跑一遍。
- **重新描述的批量版仍是那两个 workflow**（`workflow_caption_character/character.json` 和 `style.json`）。
  编辑器里的「重新描述」一次只处理当前图，起一次性子进程跑 ToriiGate；批量重标请回画布。
