# 发布到 GitHub 前的评估与操作手册

> 面向：这个项目的第一作者（代码基础薄弱、第一次长期维护开源项目）。
> 结论先行，然后是可以照着敲的步骤。
> 写于 2026-11-27，对应提交 `4ebfef7`。

---

## 一、现在能推吗？

**不能直接推 `dev`。** 有三个必须先解决的问题，前两个是硬阻塞。

| # | 问题 | 严重度 | 能否绕过 |
|---|---|---|---|
| 1 | git 历史里有真实百度 APP ID + 数据集名 + 个人路径 | **高** | 不能，必须重写历史 |
| 2 | 只有一个分支长期开发，`dev` 领先 `main` | 中 | 能，推 `dev` 也行 |
| 3 | 没写 LICENSE 之外的「AI 参与说明」，仓库缺截图 | 低 | 能，推完再补 |

### 问题 1 的细节（这是最重要的）

工作区已经干净了（`f171f8f` 那次提交清掉了所有数据集名、个人路径、NSFW 原文）。
**但 git 历史里还留着**，任何人 clone 之后 `git log -S"你的画师名"` 就能翻出来：

```
$ git log --all --oneline -S"<画师名>"        → 10 个提交
$ git log --all --oneline -S"<百度 APP ID>"   → 2 个提交（d78be43 与 f171f8f 的 diff）
$ git log --all --oneline -S"<你的用户名>"    → 6 个提交
```

（`<...>` 处请填你自己的实际值。这三个值现在都在 `runtime/editor_config.json` 和
百度控制台里，本文件不抄写它们——凡是写进文档的敏感值，迟早会跟着文档一起公开。）

其中 `d78be43` 那一条把**真实 APP ID 明文**写进了 `test_routes.py`。
推上去 = 公开你的百度翻译账号 ID。虽然密钥没进过历史（`baidu_config.json`
一直在 gitignore 里，`git log -- baidu_config.json` 为空），但 APP ID 泄漏
已足够让人拿去撞库或做定向攻击，百度侧也可能判定异常调用。

**两个选项，建议选 A：**

**A. 重写历史（推荐）**
把全部提交压成 1 个「初始提交」，历史里的脏东西一次性消失。代价是丢掉
这些提交记录（数量用 `git rev-list --count HEAD` 现查）。对这个项目来说代价很小——`git log` 的价值主要体现在
**将来的**提交上，而且 README/AGENTS.md 已经把踩过的坑写下来了，
比 commit message 更完整。

**B. 保留历史 + 用 filter-repo 精确删除敏感字符串**
能保住历史，但要装 `git-filter-repo`（当前没装），对新手是不小的风险：
改坏了没有备份就回不去。而且即使删干净，**这个 APP ID 已经在你本机的
明文文件里存在过**，最稳的做法仍然是去百度控制台换一个新的。

**无论选 A 还是 B，都建议顺手去百度翻译开放平台重置一次密钥** —— 这是
唯一能真正止损的动作，比任何 git 操作都可靠。

---

## 二、开推之前：一次性准备

### 2.1 建一个干净的新仓库（对应选项 A）

不要在原目录里硬改历史，直接复制一份干净的工作区出来。这样原来那个
仓库完全不动，出问题还有退路。

```bash
# 1) 在别处建一个全新目录，只拷贝受版本控制的文件（不含 .git 与 runtime/）
cd /d/Comfy-Desktop/ComfyUI-Installs/ComfyUI/ComfyUI/custom_nodes
git -C ComfyUI-caption-dataset archive --format=tar HEAD | (mkdir -p caption-dataset-clean && tar -x -C caption-dataset-clean)

# 2) 在干净目录里重新 init，一条初始提交
cd caption-dataset-clean
git init -b main
git add -A
git commit -m "Initial public release"
```

`git archive HEAD` 只导出**已提交**的内容，`runtime/`（含凭据）和
`__pycache__` 天然不会进来。导出后务必自己再确认一次：

```bash
ls -a                       # 应该看不到 runtime/ 里任何 .json
git ls-files | grep -Ei 'baidu_config|editor_config|translation_cache|thumb_cache'
# 必须为空
find . -name "*.json" -not -path "./.git/*"   # 只该有 config.example.json 和 favorites 相关测试产物
```

### 2.2 补两样东西（十分钟）

**① `.gitignore` 已经有了**，但请再确认这三条在：
`runtime/*`、`baidu_config.json`、`*.bak`。

**② 加一份 AI 参与说明。** 见下面第四节，模板可以直接抄。

---

## 三、新手版 GitHub 流程（一步一步）

### 3.1 第一天：把仓库推上去

```bash
# 在 GitHub 网页上先建一个空仓库（不要勾 README / .gitignore / license，
# 否则会和本地冲突）。假设名字叫 ComfyUI-caption-dataset。

git remote add origin https://github.com/<你的用户名>/ComfyUI-caption-dataset.git
git push -u origin main
```

`-u` 的作用：以后在这个分支上直接 `git push` 就行，不用再写 `origin main`。

### 3.2 日常开发：只需要记住四个命令

```bash
git status              # 我现在改了哪些文件？（随时可敲，只读，安全）
git add -A              # 把改动放进"待提交"区
git commit -m "说明"    # 存一个存档点
git push                # 推给 GitHub
```

**写 commit message 的笨办法但有效**：第一行写「做了什么」，空一行，
再写「为什么」和「怎么验证的」。你现有的提交信息就是这个风格，继续照做。

```bash
git commit -m "fix: 缩略图在中文路径下 404

Windows 中文路径传给 aiohttp 静态路由时没做 URL 编码，
浏览器请求成了乱码路径。改成请求前 encodeURIComponent。

验证：在 我的数据集/中文目录 下打开编辑器，缩略图正常显示。
浏览器控制台无 404。"
```

### 3.3 分支：什么时候才需要

你现在只有 `main` 一个分支就够了。**新手最常犯的错是过早引入分支**，
结果忘了自己在哪个分支上。

什么时候开始用分支：

- 要做的改动**超过一天**，且中途可能有别的急事要处理 → 开分支
- 想让人**先看过再合并** → 开分支 + PR

```bash
git switch -c feat/tag-batch-ops   # 开一个新分支并切过去
# ...改代码、commit...
git push -u origin feat/tag-batch-ops   # 推分支
# 然后在 GitHub 网页上点 "Compare & pull request"
```

**PR（Pull Request）是什么**：不是必须的东西，就是「请看一下我这个分支，
没问题就合进 main」的一张申请单。只有你自己的仓库时，PR 的价值是：
① 有个地方看完整的 diff；② 有个地方写「这次改了什么」；③ CI（如果配了）
会跑一遍。

### 3.4 五条保命规则

1. **`git status` 是你最好的朋友**。任何不确定的时候先敲它。
2. **commit 之前先跑测试**。`tests/run_all.py` 全绿再提交。
3. **不要在 `main` 上直接改**（等你有分支之后）。理想流程是分支开发 → PR → 合并。
   个人项目在 `main` 上直接改也能活，但一旦有人提 PR 就会乱。
4. **推送前看一眼 `git status` 里有没有 `runtime/` 或 `.json`**。有就说明
   gitignore 漏了，停下来先修。
5. **出错了不要 `reset --hard` / `push --force`**，先 `git log` 和 `git reflog`
   看清楚。这两个命令能救回绝大多数"我以为丢了"的东西。

---

## 四、怎么说明「这个项目有 AI 参与」

核心原则：**说清楚，不遮掩，也不把它当成卖点或免罪符。**
社区反感的不是 AI 写的代码，是「AI 生成的、没人负责的垃圾」。
你有明显优势——3696 行测试、13 个规格文档、AGENTS.md 里记着每个坑怎么踩的。
把这些摆出来，AI 参与就只是个中性的生产工具说明。

在 README 末尾加一节（模板）：

```markdown
## 关于 AI 参与

这个项目的代码和文档主要由 AI 编程助手（Claude / ZCode）生成，我负责
提需求、审查、测试和最终决策。我把它如实写在这里，因为：

- **每一行代码我都跑过测试。** 测试覆盖切句、路径安全、
  版本历史、前端逻辑。`AGENTS.md` 记录了每个踩过的坑和为什么这样修。
- **我知道它的边界在哪。** `AGENTS.md` 第 9 节列了所有还没做的事。
- **出问题我会修。** 我不能保证一次写对，但能保证有人回应 issue。

如果你发现明显是 AI 幻觉产出的错误代码，欢迎直接指出，这是最有价值的
issue。
```

**另外两条实践：**

- **commit message 不要写 "AI generated"**。每条提交写清楚改了什么、为什么，
  这是对人类读者有用的信息；署名方式用上面那一节说明就够了。
- **不要用 AI 生成一堆没人看过的 PR 去"贡献"别人的项目**。那是社区真正
  反感的"污染"。自己的仓库随便怎么写。
- 如果将来有人提 PR，**先自己读懂再合并**。看不懂就问，别直接合。

### 附：`.github` 目录该有什么

新手阶段只需要两样（都可以后补）：

```
.github/
├── ISSUE_TEMPLATE/bug_report.md    # 让别人提 issue 时有格式可循
└── workflows/tests.yml             # 每次 push 自动跑测试
```

`tests.yml` 对你这个项目要特别小心：一半的测试需要 ComfyUI 的 venv
（`nodes.py` 与 `routes.py` 都 import torch），CI 上装 torch 很慢（几个 GB）。
建议先只跑**不依赖 torch / aiohttp** 的那几套：

```yaml
name: tests
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: '3.11' }
      - run: pip install httpx pillow
      # 这几套只依赖标准库 + Pillow
      - run: python tests/test_editor.py
      - run: python tests/test_tagdict.py
      - run: python tests/test_history.py
      - run: python tests/test_favorites.py
      - run: python tests/test_recaption.py
      - run: python tests/test_localmt.py
```

需要 torch / aiohttp 的两套（`test_routes.py`、`test_nodes.py`）先手动跑，
等 CI 跑顺了再考虑加一个装 torch 的 job。


---

## 五、发布前最后一张检查表

按顺序打勾，全部打完再 `git push`：

- [ ] 百度控制台**重置了 APP ID / 密钥**（最重要，唯一真正止损的动作）
- [ ] 在干净目录里 `git init` 重建了仓库（选项 A）
- [ ] `git ls-files | grep -Ei 'baidu_config|editor_config|translation_cache|thumb_cache|\.bak$'` 为空
- [ ] `git log --all --oneline -S"<你的画师名>"` 为空
- [ ] `git log --all --oneline -S"<你的 APP ID>"` 为空
- [ ] `tests/run_all.py` 全绿
- [ ] README 里有「关于 AI 参与」一节
- [ ] README 里有一张截图（仓库没有截图会显得像半成品）
- [ ] 重启 ComfyUI 后浏览器里把编辑器点一遍（真机验收，见 AGENTS.md §6.2.2）
- [ ] 想好了仓库要不要接受 issue（个人项目可以只开 issue 不开 PR）

---

## 六、发布之后

**第一周**：把仓库链接发到你本来就会发的地方（对应的 Discord / 论坛）。
不要群发推广，找真正有「散文 caption 校对」需求的人。

**别人提 issue 时**：先复现，再回复。修不了就直说「目前不做，原因是 X」，
比不回复好得多。

**不要承诺 roadmap**。`AGENTS.md` §9 那份「已知未做的事」就是你诚实的
边界说明，别在 README 里写「即将支持 XXX」然后做不到。
