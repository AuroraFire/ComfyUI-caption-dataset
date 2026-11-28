# Proposal: 人工审阅标记 + 上下张快捷键

## Why

灯的三态（`unsaved` / `done` / `pending`）里的 `done` 只表示「磁盘上有实内容」。
它回答不了真正的问题：**这张我审过了吗**。

后果很具体：

- 用 ToriiGate 批量重写过一遍的图，和逐句精修过的图，灯长得**完全一样**
- 隔一天重开数据集，不知道从哪继续，只能靠记忆翻
- `AGENTS.md §9` 记的「Tag 模式批量操作：仍是一张一张审」卡在这里——
  不是缺批量按钮，是缺「这张审完了」这个状态可依

另一个日常摩擦：`step(±1)`（上一张/下一张）早就实现了，按钮也接了，
但键盘没绑。审图最高频的动作每次都要把鼠标移到右下角。

## What Changes

- **人工审阅标记**：表头最右侧加一个按钮，用户主动确认「这张审完了」；
  再点一次取消。标记与解除都立刻落盘，切换文件不丢。
- **状态存 `<dataset>/.caption_reviewed.json`**：点开头，训练脚本扫不到；
  跟着数据集走，换机器/拷数据集仍有效。与 `.caption_bak/`、`.caption_history/` 同一套思路。
- **左栏列表显示状态文字**：条目名字右边标「已审核」/「未审核」，一眼能扫出还剩哪些。
- **上下张快捷键**：`ArrowLeft` / `ArrowRight`（并在输入框外时补 `j` / `k`）。

**灯不改**。灯继续表示「磁盘内容状态」（未保存 / 已保存 / 待标注），
审阅状态是另一条正交的轴，用独立位置表达——把两者混进同一个灯会让
「待标注但已审过」这种合法状态无处表示。

## Capabilities

### New Capabilities

- `review-marking`: 人工审阅状态的标记、取消、持久化与展示

### Modified Capabilities

- `dataset-browsing`: 清单条目增加审阅状态字段与列表展示；
  新增上下张键盘导航

## Impact

- 新增：`reviewed.py`（读写 `.caption_reviewed.json`，纯 IO + 原子写）
- 改动：`routes.py`（`_pair` 加 `reviewed` 字段；新增 `POST /api/review`）、
  `editor/index.html`（表头按钮、列表状态位）、`editor/app.js`（切换/渲染/快捷键）、
  `editor/style.css`
- 不动：灯的三态判据（`dotStyle`）、字幕读写、`.caption_history` 格式
- **改了 `routes.py`，需重启 ComfyUI**
- 风险低：新文件、新接口，不改既有数据
