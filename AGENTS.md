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

---

## 2. 文件地图

| 文件 | 行数 | 职责 | 改动风险 |
|---|---|---|---|
| `nodes.py` | 305 | 三个节点 | 低，但改了要跑 `test_nodes.py`（需 `kambo_test` 目录） |
| `routes.py` | 1134 | 全部 HTTP 接口 | **高**：所有路径安全都在这里 |
| `translate.py` | 425 | 百度翻译 + 切句 + 磁盘缓存 | 中：切句影响保存 |
| `history.py` | 205 | 版本历史存取 | 中：uid 语义见 §5 |
| `difftext.py` | 225 | 行级 + 词级 diff | 中：只此一份实现 |
| `tagdict.py` | 182 | Danbooru 词库 | 低 |
| `editor/app.js` | 2723 | 编辑器全部前端逻辑 | 高 |
| `editor/style.css` | 1295 | 样式 | 中：见 §6 的按钮尺寸陷阱 |
| `editor/index.html` | 329 | 编辑器结构 | 中：id 被 app.js 大量引用 |
| `editor/manage.js` | 483 | 译文管理页 | 低 |
| `js/caption_editor_hotkey.js` | — | 画布扩展，**只做导航** | 低 |

`editor/vendor/` 是本地化的 Bootstrap，**不要**移到 `js/`（见 §6.1）。

---

## 3. 铁律

### 3.1 不能碰的

- **`data/*.csv`**：140,782 行词库，CRLF。`.gitattributes` 里已设 `*.csv binary`，
  别改成文本模式——会把 3.9MB 的只读数据在每次 checkout 后显示为整体修改。
- **`baidu_config.json` / `editor_config.json` / `translation_cache.jsonl`**：
  运行时状态，已 gitignore。前者含**明文密钥**，绝不能提交。
- **用户数据集里的文件**：测试时不要留在 `E:\Kiel\Desktop\Comfy\LoRA\train\kambo_v2\`
  之类的地方。造了测试文件必须删干净（`.txt` / `.png` / `.txt.bak` / `.caption_history/`）。

### 3.2 必须遵守的

- **改了 `routes.py` 或任何 `*.py`，必须重启 ComfyUI 才能验证**。
  aiohttp 路由在 import 时注册，改代码不重启不生效。每次改完都提醒用户重启，
  不要假装验证过。ComfyUI Desktop **不会**自己重启后端。
- **前端 `app.js` 改动必须 `node --check editor/app.js`**。它没有模块导出，
  语法错误不会被任何 Python 测试抓到。
- **所有写进 DOM 的磁盘内容必须走 `textContent`**。字幕原文、搜索词、文件名
  都是不可信数据。`innerHTML` 只在写死字面量时用（见 §5.3 的回归测试）。

---

## 4. 测试

```bash
# 在 ComfyUI 根目录（D:\Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI）
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/test_editor.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/test_routes.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/test_tagdict.py
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/test_history.py
node custom_nodes/ComfyUI-caption-dataset/test_editor_frontend.js
```

- **`-I` 是必须的**：隔离模式，避免 `sys.path` 里混进别的东西。
- **必须用 ComfyUI 的 `.venv`**，不是系统 Python。`nodes.py` 依赖 `torch`。
- 五套全绿才算改完。`test_nodes.py` 需要预先存在的 `kambo_test` 目录，
  默认跑不起来是正常的，不用管。
- 前端那套用 `node vm` + DOM 打桩整体加载 `app.js`，不起浏览器、不发请求。
  它守的是「改坏了立刻能发现」，不是覆盖率。

**测试写法约定**：`check(name, cond, detail)`，中文断言名，失败时打印 detail。
每个测试文件自己 `sys.path.insert` + `importlib` 加载模块，不依赖包安装。

---

## 5. 核心不变量（改之前先读）

### 5.1 段落保真：`seps`

英文在界面上是逐句数组，磁盘上是一整段文本。**每句后面原本跟的分隔符必须一起存**。

- `translate.py: split_sentences_with_seps()` 保证
  `"".join(s + sep) == text.strip()` 恒成立
- `state.seps` 与 `state.sentences` 等长，跟着快照 / 删除 / 重切一起动
- 保存走 `joinSentences()`，**不要改回 `sentences.join(' ')`**

为什么重要：多段落 caption 用 `\n\n` 分段，一律空格拼会把段落压平。
kambo_v2 是 0/60 含空行，所以这个 bug 一直没暴露——**训练时才会显形**。

降级规则：中间某句的 sep 缺失时退回一个空格。宁可多空格，也不能把两句粘成一个词。

### 5.2 历史：`sha` 标识内容，`uid` 标识事件

- `history.load()` 每行给一个 `uid`（`sha + 行号`），`.bak` 的 `uid` 固定为 `'bak'`
- **回滚会把旧内容原样再记一遍**，所以同一个 `sha` 在时间线上合法地出现两次
- 所有「点这一条」的交互（选中态、diff 请求、回滚请求）**必须用 `uid`**

踩过的坑：曾经用 `sha` 匹配选中态 → 两个节点同时点亮；回滚按 `sha` 查历史 →
取到较早那行，确认框时间张冠李戴、写进错误的版本内容。

### 5.3 路径安全：三层

| 位置 | 做法 |
|---|---|
| `_safe_join()` | 解析后必须以 root 开头，否则 403 |
| `_resolve_image()` | **不拼路径**，而是 listdir 后比对 stem（allow-list by construction） |
| `history._safe_stem()` | basename + 字符白名单 + Windows 保留名处理 |

`/api/reveal` 额外要求：**只接受配置里的 `root` / `recent_roots`**。
这个接口会在服务端起进程（`explorer`），接受任意路径等于「让 ComfyUI 代你
打开任何目录」。现在只监听 127.0.0.1，但加 `--listen 0.0.0.0` 之后就是漏洞。

### 5.4 diff 只在服务端算

`difftext.py` 是唯一实现。**不要在浏览器里再写一份**——会多出一处没有测试覆盖
的分叉，出问题时不知道该修哪边。

### 5.5 译文不写回 `.txt`

字幕文件只存英文。中文纯粹是校对辅助，存在 `translation_cache.jsonl`（句级哈希）。
`force=true`（「重翻」）跳过缓存并把新结果写回。

---

## 6. 前端陷阱（都实际踩过）

### 6.1 `WEB_DIRECTORY` 必须是 `./js`

ComfyUI 会把 `WEB_DIRECTORY` 下**每个 `*.js`** 注入前端执行。所以：

- `editor/vendor/bootstrap.min.css` 和 `bootstrap.bundle.min.js` 必须留在 `editor/`
- `editor/` 由 `routes.py` 用静态路由提供，**不**经过 `WEB_DIRECTORY`
- 放错位置 → Bootstrap 被注入 ComfyUI 前端，整个画布样式崩

### 6.2 `.btn` 是 inline-block

`.btn-mag` 曾经自己压 `--bs-btn-padding-y/-x` 和 `font-size`，结果 🔍 是 27.4×16.1
而同排 📂 是 36.6×30.3，高矮差近一倍。**不要覆盖 `--bs-btn-*` 变量**，
尺寸交给 `.btn-sm` 统一管。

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

### 6.6 Electron 环境限制

- `window.prompt()` 直接返回 null（表现为「点了没反应」）→ 一律用 Bootstrap 弹窗
- `window.open()` 会开系统浏览器 → 用同页全屏浮层 + iframe
- `beforeunload` 会拦住程序化导航 → 离开前先 `allowLeave = true` 并移除监听

### 6.7 `aiohttp` 静态路由要 `{name:.+}`

`{name}` 只匹配单段，`vendor/bootstrap.min.css` 会 404。

---

## 7. 改动流程

```
1. 读相关文件的现有注释 —— 大部分坑都写在注释里了，别再踩一次
2. 改代码
3. node --check editor/app.js        （改了前端时）
4. 跑五套测试
5. 需要真机验证的，提醒用户重启 ComfyUI，然后自己用 curl / 浏览器验
6. 清理测试产物（数据集里的临时 .txt/.png/.bak/.caption_history）
7. git commit（中文 commit message，说明「为什么」而不只是「改了什么」）
```

**提交信息风格**：先一句结论，然后分段说明根因。踩过的坑要写进 commit body，
因为 `git log` 是这个仓库的第二份文档。

### 7.1 日常开发在 `dev`

```bash
git branch --show-current    # 应该是 dev
```

`main` 只用来标记「已验证的稳定点」。所有改动先在 `dev` 上累积，
包括中间的修 bug 提交——保留历史比 squash 更有用，`git log` 能看出
某个坑是怎么被发现和修掉的。

### 7.2 合并到 `main` 的检查清单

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

# ⑤ 五套测试全绿（在 dev 上跑）
for t in test_editor test_routes test_tagdict test_history; do
  .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/$t.py | tail -1
done
node custom_nodes/ComfyUI-caption-dataset/test_editor_frontend.js | tail -1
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

### 7.3 为什么用 `--ff-only`

这个仓库**没有 remote**，合错了没有「从远端重拉」这条路。
`--ff-only` 保证合并永远只是移动指针，不产生需要手工解的 merge commit。
如果它报错，说明 `main` 上有 `dev` 没有的提交——先搞清楚那条提交是什么，
不要用 `git merge`（非 ff）或 `reset` 硬压。

### 7.4 tag 命名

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

# 当前配置的数据集
.venv/Scripts/python.exe -I -c "import json;print(json.load(open('custom_nodes/ComfyUI-caption-dataset/editor_config.json'))['root'])"
```

浏览器验证走 `browser-use` skill 的 IAB，不要用 curl 猜 DOM 状态。
量尺寸用 `getBoundingClientRect()` + `getComputedStyle()`，别靠截图目测。

---

## 9. 已知未做的事

- **跨文件批量翻译**：`translate()` 只作用于当前文件。60 张要逐张点。
  共享缓存会让重复句子不重复计费，但 UI 上没有批量入口。
- **「只看待标注」筛选**：灯能看出状态，但没有一键过滤。
- **`.bak` 会在数据集目录里堆积**：目前只有单个还原，没有「清理全部」。
- **完整 Tag 分块编辑器**（WebUI 那种按逗号切 + 权重 + 拖拽重排）：
  本机数据集多是完整英文句子，按逗号切会切成半截，所以只做了词库辅助。
  如果将来有 tag 风格数据集（kiel_v2 / ralsei_v2）需要，再单独立项。
- **没有 CI**：测试靠手动跑。改完务必自己跑一遍。
