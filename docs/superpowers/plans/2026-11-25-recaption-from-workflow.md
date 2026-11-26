# 重新描述图像（Recaption）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在编辑器里一键让 ToriiGate 按「人物/画风」两种提示词把当前图重写成散文 caption 草稿，跑完自动释放显存。

**Architecture:** 前端按钮 POST 到 `/caption-editor/api/recaption`；后端校验路径后，在线程执行器里用 ComfyUI venv Python 起一个一次性子进程（`recaption.py`），子进程加载 ToriiGate gguf + mmproj、按 mode 选提示词跑一次、把散文写进 `--out` 临时文件，进程退出即释放显存；后端读回文本返回；前端拆句回填成未保存草稿。

**Tech Stack:** Python（aiohttp 路由、subprocess、PIL 缩放）、llama-cpp-python 0.3.46（Qwen35ChatHandler）、vanilla JS（现有 editor/app.js，无框架）。

**Spec:** [docs/superpowers/specs/2026-11-25-recaption-from-workflow-design.md](../specs/2026-11-25-recaption-from-workflow-design.md)

## Global Constraints

- 子进程必须用 `sys.executable -I`（隔离模式），跑在 ComfyUI venv 里。
- 结果走 `--out` 临时文件；stdout/stderr 只当日志，绝不把 stdout 当结果读（`import llama_cpp` 会把 4 行加载横幅打到 stdout）。
- 图片路径复用 `_safe_join` + `_pair`，不接任意路径。
- 每次都是全新子进程，不缓存模型，天然满足「跑完释放显存」。
- 超时硬上限 300s，超时 `kill`；子进程必须跑在线程执行器里，不得阻塞 aiohttp 事件循环。
- 同一时刻只允许一次重写，再来返回 409。
- 写 DOM 的模型输出必须 `textContent`（见 AGENTS.md §3.2）。
- 拆句复用 `splitSentencesClientWithSeps`，不得写第二份切句。
- 重写成功后强制退出 tag 模式：`tagMode=false` 且 `tagManual=false`。
- 改了 `routes.py` 必须提醒用户重启 ComfyUI。

## Review Focus

这五类输入/失败模式最可能咬人，每个都有一条测试钉在对应任务里：

1. **子进程 stdout 混入加载横幅** —— 有人可能图省事直接 `subprocess.run(...).stdout` 当结果。测试：假进程向 stdout 写日志、向 `--out` 写正文，断言返回正文不含日志。
2. **散文回填后仍留在 tag 模式** —— `renderEditor` 会对散文跑 `splitTags` 切碎。测试：`applyRecaptionResult` 后 `tagMode===false && tagManual===false`。
3. **OOM / 非零退出 / 超时把 aiohttp 拖成 500** —— 测试：假进程非零退出、超时，断言返回带 error 的 4xx/5xx JSON 且进程被 kill。
4. **并发重写同时开跑抢显存** —— 测试：锁占用时第二个请求返回 409。
5. **越界 stem 被用来拼图片路径** —— 测试：`stem="..\\secret"` 走 `_pair` 查不到即 404，不落到磁盘任意文件。

---

### Task 1: `recaption.py` 子进程脚本（纯函数可测部分 + 主入口）

**Files:**
- Create: `recaption.py`
- Test: `test_recaption.py`

**Interfaces:**
- Produces:
  - `CHARACTER_PROMPT: str` / `STYLE_PROMPT: str` —— 两段 `custom_prompt` 原文（从两份 workflow 抄）。
  - `SYSTEM_PROMPT: str` —— `"You are image captioning expert. Describe user's picture according to requested format and instructions."`
  - `MODE_PROMPTS: dict[str, str]` —— `{"character": CHARACTER_PROMPT, "style": STYLE_PROMPT}`。
  - `build_messages(prompt: str, image_path: str) -> list[dict]` —— 返回 llama-cpp 的 chat 消息列表（system + 含文本和 `image_url` 的用户消息）。
  - `load_and_resize(image_path: str, max_side: int = 1536) -> bytes` —— 用 PIL 读图、EXIF 转正、RGB、长边压到 max_side、编码为 JPEG bytes。**不 import torch**（子进程要轻）。
  - `run_recaption(image_path: str, mode: str, out_path: str, dry_run: bool = False) -> None` —— 主入口：dry_run 时把固定文本写 `out_path` 直接返回；否则加载 llama_cpp + Qwen35ChatHandler、`create_chat_completion`、结果写 `out_path`。

**Steps:**

- [ ] **Step 1: 写失败测试**

`test_recaption.py`（沿用仓库测试风格：`sys.path.insert` + `importlib` 加载模块、`check(name, cond, detail)` 断言、不 import torch）：

```python
# 断言 MODE_PROMPTS 有两个键，各自非空、含标志性短语
check("人物版提示词禁止点名物种", "never name" in routes_mod.MODE_PROMPTS["character"].lower() or "species" in routes_mod.MODE_PROMPTS["character"].lower())
check("画风版提示词要求点名物种", "name the species" in routes_mod.MODE_PROMPTS["style"].lower())

# build_messages 结构
msg = routes_mod.build_messages(routes_mod.MODE_PROMPTS["style"], "/x.png")
check("消息含 system", msg[0]["role"] == "system")
check("用户消息含文本", any(i.get("type") == "text" for i in msg[-1]["content"]))
check("用户消息含 image_url", any(i.get("type") == "image_url" for i in msg[-1]["content"]))

# load_and_resize：造一张 2000x1000 的图，长边压到 1536
from PIL import Image
Image.new("RGB", (2000, 1000), "red").save("/tmp/big.png")
jpeg = routes_mod.load_and_resize("/tmp/big.png", 1536)
check("产出 JPEG", jpeg[:3] == b"\xff\xd8\xff")
img = Image.open(io.BytesIO(jpeg))
check("长边压到 1536", max(img.size) == 1536, str(img.size))
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/test_recaption.py`
Expected: FAIL（模块未创建，`importlib` 加载抛异常）。

- [ ] **Step 3: 实现 `recaption.py`**

提示词两段从 `workflow_caption_character.json` / `workflow_caption_style.json` 的 ③ 号节点 `custom_prompt` 原样复制（含换行）。`build_messages` 构造：

```python
[
  {"role": "system", "content": SYSTEM_PROMPT},
  {"role": "user", "content": [
      {"type": "text", "text": prompt},
      {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}},
  ]},
]
```

`run_recaption` 主入口按 §8.6 定案：`Qwen35ChatHandler(clip_model_path=mmproj, verbose=False, enable_thinking=False)`、`Llama(model_path=..., chat_handler=..., n_gpu_layers=-1, n_ctx=4096, verbose=False)`、`create_chat_completion(messages=..., seed=1234, max_tokens=1536)`。模型/投影路径解析走 `models/LLM/`（`ToriiGate-0.5_Q5_K_L.gguf` + `mmproj_BF16.gguf`，作为默认，可用环境变量 `RECAPTION_MODEL` / `RECAPTION_MMPROJ` 覆盖，便于测试与换模型）。结果写 `out_path`（UTF-8）。`dry_run` 走 `RECAPTION_DRY_RUN=1` 环境变量。

- [ ] **Step 4: 运行测试确认通过**

Run: 同上
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add recaption.py test_recaption.py
git commit -m "feat(recaption): 子进程推理入口，提示词与消息构造纯函数化"
```

---

### Task 2: `routes.py` 加 `POST /api/recaption`

**Files:**
- Modify: `routes.py`（在 `api_reveal` 之后加 handler + 常量；`ROUTES` 加一行）
- Test: `test_routes.py`

**Interfaces:**
- Consumes: Task 1 的 `run_recaption` 契约（通过 argv 调子进程，不 import）。
- Produces:
  - `RECAPTION_TIMEOUT: int = 300`
  - `_recaption_lock`（模块级 `asyncio.Lock`，或 `threading.Lock` 视实现）
  - `async def api_recaption(request) -> web.json_response`
  - 请求体 `{"root": str, "stem": str, "mode": "character"|"style"}`；成功响应 `{"ok": True, "text": str}`；拒绝 `{"ok": False, "error": ...}`。

**Steps:**

- [ ] **Step 1: 写失败测试**

在 `test_routes.py` 现有 `try/finally` 块内、`routes.py` 已加载的前提下加一组。用 `unittest.mock.patch`（或替换 `routes.subprocess`）打桩子进程：假进程读 argv 里的 `--out`，向 stdout 写日志行、向 `--out` 写正文 `"A goat woman stands...\n\nShe wears a cloak."`，退出码 0。断言：

```python
st, body, err = call(routes.api_recaption, FakeRequest(body={"root": dataset, "stem": "001", "mode": "style"}))
check("recaption 成功 200", st == 200 and body.get("ok"), f"{st} {err}")
check("返回散文正文", body.get("text", "").startswith("A goat woman"))
check("不含子进程日志", "[llama-cpp-python]" not in body.get("text", ""))

# mode 非法
st, body, err = call(routes.api_recaption, FakeRequest(body={"root": dataset, "stem": "001", "mode": "bogus"}))
check("mode 非法 400", st == 400)

# stem 越界 / 不存在
st, body, err = call(routes.api_recaption, FakeRequest(body={"root": dataset, "stem": "..\\secret", "mode": "style"}))
check("越界 stem 404", st == 404)

# 子进程非零退出
#   （打桩为退出码 1 + stderr 一行）→ 断言 st == 500 且 body 含 error、不含 ok

# 并发拒绝：先占锁，再调一次 → 409
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/test_routes.py`
Expected: FAIL（`api_recaption` 不存在）。

- [ ] **Step 3: 实现 handler**

`api_recaption`：读 body → `root = os.path.abspath(body.root)`，`os.path.isdir` 校验 → `stem = os.path.basename(body.stem)` → `mode` 白名单校验 → 用 `_pair(root)` 查 `stem` 对应的 `image` 文件名（查不到 404）→ 拼绝对路径走 `_safe_join` → 抢锁（已占用 409）→ `asyncio.to_thread(_run_recaption_subprocess, image_path, mode)` → 读 `--out` 临时文件 → 返回 `{ok, text}`。`_run_recaption_subprocess` 是同步函数：`tempfile.mkstemp` 拿 out 路径，`subprocess.run([sys.executable, "-I", recaption_script, "--image", image, "--mode", mode, "--out", out], capture_output=True, text=True, timeout=RECAPTION_TIMEOUT)`，非零退出或超时抛带 stderr 尾部的异常，最终 `finally` 删临时文件。

- [ ] **Step 4: 在 `ROUTES` 注册 `("POST", "/caption-editor/api/recaption", api_recaption)`**

- [ ] **Step 5: 运行测试确认通过**

Run: 同上
Expected: PASS（全文件）。

- [ ] **Step 6: Commit**

```bash
git add routes.py test_routes.py
git commit -m "feat(recaption): 加 /api/recaption 端点，线程执行器起子进程 + 串行锁"
```

---

### Task 3: 前端按钮 + 回填逻辑

**Files:**
- Modify: `editor/index.html`（工具栏加按钮 + 模式切换）
- Modify: `editor/app.js`（`recaptionCurrent`、`applyRecaptionResult`、按钮态、事件绑定）
- Modify: `editor/style.css`（如需转圈样式）
- Test: `test_editor_frontend.js`

**Interfaces:**
- Consumes: Task 2 的 `POST /api/recaption` → `{ok, text}`；现有 `splitSentencesClientWithSeps(text)`、`pushHistory(label)`、`markDirty()`、`renderEditor()`、`syncTagModeButton()`、`setSaveState()`、`toast()`。
- Produces:
  - `function applyRecaptionResult(text, label)` —— 拆句 + 三件套替换 + 退出 tag 模式 + pushHistory + markDirty + renderEditor。
  - `async function recaptionCurrent()` —— 校验 `state.currentStem`、置按钮 loading、POST、成功调 `applyRecaptionResult`、失败 toast、finally 恢复按钮。

**Steps:**

- [ ] **Step 1: 写失败测试**

在 `test_editor_frontend.js` 末尾加（复用沙箱，`state` 已通过 `setState` 可写）：

```js
// 造 state：tagMode=true, tagManual=true，sentences=['artist_name, 2girls, long hair'], seps=['']
setState(`state.tagMode = true; state.tagManual = true;
          state.sentences = ['artist_name, 2girls, long hair']; state.seps = [''];
          state.translations = [null]; state.savedText = 'artist_name, 2girls, long hair';`);
get('applyRecaptionResult')('A goat woman stands.\n\nShe wears a cloak.', '重新描述（画风）');
check('回填后拆成两句', get('state.sentences.length') === 2, String(get('state.sentences.length')));
check('退出 tag 模式', get('state.tagMode') === false && get('state.tagManual') === false);
check('seps 与句子等长', get('state.seps.length') === 2);
```

- [ ] **Step 2: 运行测试确认失败**

Run: `node custom_nodes/ComfyUI-caption-dataset/test_editor_frontend.js`
Expected: FAIL（`applyRecaptionResult` undefined）。

- [ ] **Step 3: 实现前端逻辑**

`applyRecaptionResult(text, label)`：`const { sentences, seps } = splitSentencesClientWithSeps(text);` → 空结果 toast 并 return → `pushHistory(label)` → `state.sentences = sentences; state.seps = seps; syncSeps();` → `state.translations = sentences.map(() => null);` → `state.tagMode = false; state.tagManual = false;` → `syncTagModeButton()` → `markDirty()` → `renderEditor()`。

`recaptionCurrent()`：无 `currentStem` 时 toast「先选一个文件」return → 按钮 `disabled=true` + 文案「重新描述中…」→ `api('/recaption', {method:'POST', body: JSON.stringify({root: state.root, stem: state.currentStem, mode: recaptionMode})})` → 成功 `applyRecaptionResult(data.text, '重新描述（' + (mode==='character'?'人物':'画风') + '）')` + toast → 失败 toast(`重新描述失败：${e.message}`, 'danger') → finally 恢复按钮。模式取一个模块级变量 `let recaptionMode = 'style'`，由按钮组切换。

- [ ] **Step 4: 加按钮与事件**

`index.html` 工具栏「翻译本图」之后加：一个 btn-group（`btnRecaptionCharacter` / `btnRecaptionStyle`，`style` 默认 active）+ 一个 `btnRecaption`（`btn-outline-primary`，文案「重新描述」）。`app.js` 里绑定：两个模式按钮切换 `recaptionMode` 并互斥 active；`btnRecaption.onclick = recaptionCurrent`。所有生成文本走 `textContent`。

- [ ] **Step 5: 运行前端测试 + node --check**

Run: `node --check editor/app.js && node --check editor/core.js && node custom_nodes/ComfyUI-caption-dataset/test_editor_frontend.js`
Expected: 全 PASS。

- [ ] **Step 6: Commit**

```bash
git add editor/index.html editor/app.js editor/style.css test_editor_frontend.js
git commit -m "feat(recaption): 前端按钮 + 草稿回填，强制退出 tag 模式"
```

---

### Task 4: 文档与 AGENTS/README

**Files:**
- Modify: `AGENTS.md`（§2 文件地图加 `recaption.py`；§9 记「未做批量」）
- Modify: `README.md`（补「重新描述」一节）
- Create: `docs/superpowers/plans/` 下的本计划已提交（Task 起手时随 Task 1 一起 `git add`）

**Steps:**

- [ ] **Step 1: 更新 AGENTS.md**

§2 文件地图表加一行：`recaption.py | ~120 | 子进程：ToriiGate 重新描述单张图 | 中：唯一新推理代码，改提示词要同步测试`。§9「已知未做的事」补一条：**重新描述的批量版仍是那两个 workflow**，编辑器里一次一张。

- [ ] **Step 2: 更新 README.md**

「Tag 审阅模式」之后加一节「重新描述」，照抄设计文档 §1/§5 的要点：按钮 + 人物/画风切换、每次重载模型 20–40s、跑完释放显存、结果是草稿不写盘、触发词前置不自动做。

- [ ] **Step 3: 回归六套测试**

Run: 五个 Python 套 + 前端套（见 README「测试」节）
Expected: 全绿。

- [ ] **Step 4: Commit**

```bash
git add AGENTS.md README.md docs/superpowers/specs/2026-11-25-recaption-from-workflow-design.md docs/superpowers/plans/2026-11-25-recaption-from-workflow.md
git commit -m "docs(recaption): AGENTS 文件地图 + README 重新描述一节"
```

---

### Task 5: 真机验证（IAB）

**Files:** 无（只跑浏览器 + 一次真推理）

**Steps:**

- [ ] **Step 1: 提醒重启 ComfyUI**（routes.py 改了，必须重启）

- [ ] **Step 2: 打开一张 tags 图 → 点「重新描述（画风）」**

- [ ] **Step 3: 等返回 → 确认退出 tag 模式、散文草稿、橙灯、撤销可用**

- [ ] **Step 4: 撤销 → 回 tags 原文；再点 → 出散文 → 保存 → 磁盘 `.txt` 变散文、`.bak` 保留、历史多一条**

- [ ] **Step 5: 换「人物」再跑 → 输出不含物种名**

- [ ] **Step 6: 清理测试产物**（数据集里临时 .txt/.bak/.caption_history，若真机验证落在用户数据集）

- [ ] **Step 7: Commit 任何真机验证引出的小修**

---

## Self-Review

**Spec coverage：** §1 目标（Task 1+2+3）；§4 提示词（Task 1 `MODE_PROMPTS`）；§5 数据流（Task 2 handler + Task 3 回填）；§6 改动清单（Task 1–4 全覆盖）；§7 约束（Global Constraints + 各 Task 步骤）；§8 六条取舍（Task 1 §8.6 采样、Task 2 §8.2 串行锁/§8.4 临时文件/§8.5 缩放、Task 3 §8.3 tag 交接、§8.1 OOM 在 Task 2 错误路径）。无缺口。

**Step scan：** 每个 step 要么是「写测试（带断言）」、要么是「实现（带签名/精确值）」、要么是「运行（带命令与预期）」。`run_recaption` 的推理体由 spec §8.6 钉死参数，签名+参数即足够，未抄写整段代码。

**Type consistency：** `applyRecaptionResult` 在 Task 3 定义并被其测试调用；`MODE_PROMPTS`/`build_messages` 在 Task 1 定义、Task 2 通过 argv 间接消费（无跨模块 import）；路由路径 `/caption-editor/api/recaption` 三处（Task 2 handler、ROUTES、Task 3 fetch）一致。

**Review Focus：** 5 条逐一落进 Task 1/2/3 的测试步骤（横幅隔离在 Task 2 测试；tag 交接在 Task 3 测试；OOM/非零/超时与并发在 Task 2 测试；越界 stem 在 Task 2 测试）。

**Proportion：** 计划长度与 spec 相当，代码块只出现在测试断言与关键签名处，未转录实现体。
