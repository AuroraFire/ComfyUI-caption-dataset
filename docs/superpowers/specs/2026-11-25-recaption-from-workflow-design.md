# 基于工作流重新描述图像 — 设计文档

日期：2026-11-25
分支：`dev`
状态：待批准

---

## 1. 为什么做

审阅 dagasi 这类数据集时，caption 大量是 Danbooru tags 堆砌（`dagasi, 2girls, pussy, …`）。
**Krea 练 LoRA 要散文式提示词**，tags 堆砌不符合要求。现在的编辑器只能手动把 tags
改写成散文，或者回到 ComfyUI 画布重新排队——来回切很烦。

要的是一键：在编辑器里点一下，**当前这张图由 ToriiGate 多模态模型按散文提示词重新描述**，
结果回到编辑器当**未保存草稿**，用户润色后再保存。

两份已有工作流（`workflow_caption_character.json` / `workflow_caption_style.json`）就是
这件事的「批量版」。本功能是它们的**单张交互版**，共用同一套模型和提示词。

### 目标

- 编辑器里一个按钮，对当前图跑 ToriiGate，产出散文 caption 草稿
- 「人物 / 画风」两种提示词可切换（两种 LoRA 都会练）
- 每次跑完**自动释放显存**（用户明确：可以等加载，但跑完必须干净）

### 非目标 / 反目标

- **不做批量**。仍是一张一张点。批量的批量版就是那两个 workflow 本身。
- **不做进度条/取消**。单张推理，用户明确「我可以等加载」，按钮转圈 + 一行状态即可。
- **不写盘**。重写结果是草稿，只有用户点「保存」才落盘，走现有保存路径。
- **不动 `nodes.py` / 那两个 workflow 文件**。workflow 是画布上的批量工具，保持不变。
- **反目标**：绝不能因为一次重写就把真实 caption 覆盖掉。草稿未保存前磁盘原样。

---

## 2. 关键事实（已实测）

| 事实 | 数据 / 证据 | 影响 |
|---|---|---|
| 推理引擎 | `ComfyUI-llama-cpp_vlm` 节点，底层 `llama_cpp 0.3.46` | 可直接 `import llama_cpp`，不依赖节点图 |
| 模型文件 | `models/LLM/ToriiGate-0.5_Q5_K_L.gguf` + `mmproj_BF16.gguf` | 子进程可独立加载 |
| chat_handler | `Qwen3.5`（`Qwen35ChatHandler`） | 调用姿势固定 |
| 模型只吃图、不吃现有 caption | `llama_cpp_instruct_adv.process` 的输入是 `images`，提示词写死 | 「重写」本质是纯视觉重新描述，与当前 tag 无关 |
| 显存释放时机 | 节点里 `LLAMA_CPP_STORAGE.clean()` 卸载；子进程退出时更彻底 | 子进程退出 = 权重+mmproj 全归还 |
| **llama_cpp 启动横幅打在 stdout** | `import llama_cpp` 打印 4 行 `[llama-cpp-python]` 加载日志到 **stdout** | 不能把 stdout 当结果读，见 §5 |
| 编辑器已有接缝 | `state.root` / `state.currentStem` / `state.items[].image`；`bodyText()` → `joinSentences`；`pushHistory` + `markDirty` + `renderEditor` | 回填草稿全走现有机制 |
| 客户端切句 | `splitSentencesClientWithSeps(text)` 返回 `{sentences, seps}` | 回填用同一函数，`seps` 保真 |

**最重要的一条**：重写是**只读当前图 + 生成新文本**，不读旧 caption、不写盘。
草稿回填 = `state.sentences/seps/translations` 三件套替换，复用撤销、橙灯、保存。

---

## 3. 形态选择

| 形态 | 优点 | 缺点 |
|---|---|---|
| A. 编辑器按钮 → 后端拉**独立子进程**跑 ToriiGate | 进程退出即释放显存；不进 ComfyUI 队列；不污染节点图全局状态 | 每次点都重新加载模型（~30s），要写推理代码 |
| B. 编辑器按钮 → 后端拼隐藏 workflow 提交进 ComfyUI 队列 | 复用现成节点，不重写推理 | 模型留在 ComfyUI 进程、释放时机不可控；图片要拷进 `input/`；与正常出图抢队列；进度/错误难做 |

**选 A。** 用户的硬要求「每次跑完释放显存、可以等加载」几乎就是在描述 A：
子进程退出 = 显存、权重、mmproj 全部归还，不依赖任何「卸载节点」的时机。
B 唯一优点是少写推理代码，代价是释放不可靠 + 动 ComfyUI 队列，与本需求相悖。

**A 的代价（明说）**：每次点按钮要重新加载 gguf。实测 0.5 Q5_K_L 模型加载约
20–40s，之后推理约 10–30s/张。用户已确认接受。

---

## 4. 提示词从哪来

两份 workflow 唯一实质差别在 ③ 号节点（`llama_cpp_instruct_adv`）的 `custom_prompt`：

- **人物版**：禁止点名物种/角色，只描述特征（让触发词去学身份）
- **画风版**：必须点名物种/生物类型（把画风从题材里剥出来，保留内容词）

把这两段 `custom_prompt` **原样抄进 `recaption.py`**，作为唯一真相源。画布 workflow
里的那份以后只是「批量跑」用的副本。两段都配套同一个 `system_prompt`：

> You are image captioning expert. Describe user's picture according to requested format and instructions.

**为什么不反过来让子进程去读 workflow json**：工作流 json 是 ComfyUI 的持久化格式，
字段会随 ComfyUI 版本漂移，解析它等于又养一份脆弱依赖；而提示词是稳定的文本，
抄进包内一份即可，测试也能直接断言。

---

## 5. 数据流

```
工具栏按钮「重新描述」 ──POST /api/recaption──▶ 后端
   {root, stem, mode: "character"|"style"}       │ 校验 root/stem（复用 _safe_join / _pair）
                                                 │ 找 image 文件
                                                 │ 串行锁：已有一次在跑就 409「已在运行」
                                                 │ 用 venv Python 起子进程（线程执行器，不阻塞事件循环）：
                                                 │   recaption.py --image <abs> --mode <mode> --out <tmp>
                                                 │   （子进程加载 gguf+mmproj，跑一次，
                                                 │     散文写进 --out 临时文件；stdout/stderr 只当日志）
                                                 │ 读 <tmp> 文件 → 文本（失败读 stderr 尾部报错）
                                                 ◀── {ok, text}
前端拿到 text ──▶ 拆句 splitSentencesClientWithSeps
               ──▶ state.sentences/seps/translations 替换
               ──▶ 强制退出 tag 模式（tagMode=false，tagManual=false，散文不是 tags）
               ──▶ pushHistory('重新描述（人物/画风）') + markDirty() + renderEditor()
               ──▶ 橙灯亮起 = 未保存草稿，等用户润色后点「保存」
```

- 磁盘全程不动。只有用户点「保存」才写盘，走现有 `api_caption_save`（带 `.bak` 与历史）。
- 子进程失败（模型缺、显存爆、超时）→ 后端返回错误文本，前端 toast，状态不变。
- **传输契约（builder 审阅后修正）**：`llama_cpp` 的加载横幅打在 stdout，不能当结果读。
  结果走**临时输出文件**（路径由 `--out` 传入），stdout/stderr 由后端捕获进日志。
  临时文件用 `tempfile`，读后删除。

---

## 6. 改动清单

| 文件 | 改动 | 风险 |
|---|---|---|
| `recaption.py`（新建） | 子进程入口：加载 llama_cpp + Qwen35ChatHandler + mmproj，读图、按 mode 选提示词、`create_chat_completion`、散文写 `--out` | 中：唯一新推理代码 |
| `routes.py` | 加 `POST /api/recaption`：校验 root/stem、定位图、串行锁、`asyncio.to_thread` 起子进程（`sys.executable -I`）、读临时文件、超时 kill、错误包装 | 中：路径安全 + 子进程管理 |
| `editor/index.html` | 工具栏加「重新描述」按钮 + 一个 `人物/画风` 小切换（btn-group） | 低 |
| `editor/app.js` | `recaptionCurrent()`：读 `state.currentStem`、POST、拆句、三件套替换、退出 tag 模式、`pushHistory` + `markDirty` + `renderEditor`；按钮态（加载中 disabled + 转圈） | 中 |
| `test_routes.py` | 打桩子进程（不真烧显存），断言：校验、mode 映射、成功回填、并发拒绝、失败路径 | 低 |
| `test_editor_frontend.js` | 前端拆句回填 / 退出 tag 模式的纯逻辑 | 低 |
| `AGENTS.md` | §2 文件地图加 `recaption.py`；§9 记「未做批量」 | 低 |
| `README.md` | 补一节「重新描述」 | 低 |

**不动**：`nodes.py`、`translate.py`、`history.py`、`favorites.py`、两个 workflow 文件。

---

## 7. 关键实现约束

1. **子进程必须用 `sys.executable -I`**，跑在 ComfyUI 的 venv 里（llama_cpp 只在那里）。
   传参走 argv（绝对路径、mode、临时输出文件路径），不 import 本包，
   避免把 aiohttp 那套拖进子进程。
2. **图片路径复用 `_safe_join` + `_pair`**：不接任意路径，stem 从 `_pair` 里查回真实文件名。
3. **模式映射**：`character` → 人物版提示词，`style` → 画风版。非法值 400。
4. **线程执行器 + 串行**：`asyncio.to_thread(...)` 起子进程，绝不 `await` 一个阻塞的
   `subprocess.run`（否则卡死 ComfyUI 整个事件循环 20–300s）。进程内一把锁，
   同一时刻只允许一次重写；再来返回 409。
5. **超时**：子进程硬超时 300s（覆盖模型加载 + 推理），超时 `kill` 并返回错误。
6. **每次都是全新子进程**：不缓存模型、不跨请求复用，天然满足「跑完释放显存」。
7. **写 DOM 的生成文本必须 `textContent`**（模型输出不可信，见 AGENTS.md §3.2）。
8. **拆句复用 `splitSentencesClientWithSeps`**，`seps` 保真，别写第二份切句。

---

## 8. 设计者决定（builder 审阅后拍板）

以下六点是审阅子代理提出的「猜错会返工」的问题，逐一定为设计决定（都是实现取舍，
不涉及产品方向）：

1. **显存与 ComfyUI 抢显存**：**不**主动卸载 ComfyUI 自己的模型（侵入性强，会打断用户
   正在跑的队列）。默认用户审数据集时 ComfyUI 出图是空闲的。子进程 OOM 时捕获异常，
   返回一句干净的「显存不足，请先在 ComfyUI 里卸载模型」错误，不 500 崩溃。
2. **并发语义**：串行，同一时刻只允许一次重写。第二次点击返回 409，前端 toast「已在运行」。
3. **tag 模式交接**：重写成功后**强制退出 tag 模式**——`tagMode=false` 且 `tagManual=false`。
   散文不是 tags，留在 tag 模式会让 `splitTags` 把散文切碎。重置 `tagManual` 是对的：
   结果已经是散文，之后的文件恢复自动识别。
4. **传输契约**：结果走临时输出文件（`--out`），stdout/stderr 只当日志。见 §5。
5. **图片缩放**：镜像工作流**整条管线**——`CaptionDatasetLoader` 加载时就把长边压到
   1536（`nodes.py:_load_image` 的 `max_side=1536`），所以 recaption 读原图后同样压到
   长边 1536，再整帧 JPEG（instruct 节点的单图路径不再二次缩放）。这样输出与 workflow
   端到端一致，且避免原图过大拖慢编码。
6. **采样参数**：`seed=1234`（固定，同图同输出便于复现）、`enable_thinking=False`
   （否则 Qwen3.5 handler 默认开 thinking，会吐 `<think>` 块）、`max_tokens=1536`
   （兜底防跑飞；n_ctx=4096 容得下，3–5 段散文通常 500–1000 token）。其余镜像节点：
   `n_ctx=4096`、`n_gpu_layers=-1`（vram_limit=-1）、`load_mtp=False`、
   `image_min_tokens=0`、`image_max_tokens=0`。

---

## 9. 测试计划

### 单元（打桩，不烧显存）

- `test_routes.py`：把子进程调用替换成假函数，断言——
  - 校验：root 无效 / stem 越界 → 403/400/404
  - mode 非法 → 400
  - 成功路径：假进程向 `--out` 写 `"A goat woman stands...\n\nShe wears..."` → 响应 `{ok, text}`
  - 并发拒绝：锁占用时第二个请求 → 409
  - 子进程非零退出 / 超时 → 响应带 error，不 500 崩溃
- `recaption.py` 若拆出「选提示词」「消息构造」这类纯函数，单独测；推理主路径用
  环境变量短路（`RECAPTION_DRY_RUN=1` 直接把固定文本写 `--out`），CI 里不加载模型。

### 浏览器验证（IAB，真跑一次）

1. 打开 dagasi 一张 tags 图（tag 模式）→ 点「重新描述（画风）」→ 按钮转圈、状态行更新
2. 等返回 → 编辑器**退出 tag 模式**、变散文草稿、橙灯亮、撤销可用
3. 点撤销 → 回到 tags 原文（且恢复 tag 模式）
4. 再点一次 → 出散文 → 点保存 → 磁盘 `.txt` 变散文、`.bak` 保留、历史多一条
5. 换成「人物」再跑 → 输出不含物种名（走人物版提示词路径）

### 回归

六套现有测试全绿。`recaption` 相关测试打桩，不在普通测试里真加载 gguf。

---

## 10. 已知取舍

1. **每张都要重新加载模型**（20–40s）。换取「跑完必释放显存」+「不进 ComfyUI 队列」。
   用户已确认接受。若将来要连续重写多张，可再议「子进程常驻 + 显式 unload」的加速版。
2. **纯视觉重写，不参考旧 caption**。旧 tags 里的作者名（`dagasi`）不会自动保留，
   重写产物里物种/角色名遵守提示词规则（人物版不含、画风版含物种词）。这是设计目标，
   不是缺陷——重写的目的是喂 Krea，不是保留 tags。
3. **触发词前置不自动做**。和那两个 workflow 一致，重写产物不自动加触发词。
   保存后仍需按 README 里 `qc.py --trigger` 那套前置。
4. **一次只重写当前图**。批量仍是那两个 workflow 的职责。
5. **不卸载 ComfyUI 模型**。若用户刚出完图、显存被占着，重写可能 OOM，界面给干净提示，
   由用户自己去卸载。这是「不碰用户队列」的代价，见 §8.1。

---

## 11. 待批准问题

无。方案已在对话中确认：路线 A + 人物/画风切换 + 每次释放显存。
builder 审阅后的六条实现取舍已定为设计者决定（§8），一并请你过目。
