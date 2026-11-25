# Tag 审阅模式 — 设计文档

日期：2026-11-25
分支：`dev`
状态：待批准

---

## 1. 为什么做

dagasi 数据集 177 张字幕里 **105 张是 Danbooru tags 堆砌**（平均 51 个 tag，最多 110 个），
71 张是散文，0 张句内混排。现在的编辑器只有「逐句散文」和「整段原文」两种视图，
审阅 tag 文件时：

- 整行 tags 被当成**一整个句子**（无句号可切），中文框里塞一锅粥的机器翻译
- 无法按 tag 粒度删除、查词、替换、重排
- 想补漏只能进整段模式手打逗号

AGENTS.md §9 曾记「完整 Tag 分块编辑器…如果将来有 tag 风格数据集（kiel_v2 / ralsei_v2）
需要，再单独立项」。dagasi 触发了这个条件，现在立项。

### 目标

审阅 tags 文件的四件事都能在编辑器里做：**删除、查词、改写法、补漏**，外加**重排**。

### 非目标

- **不做权重语法**（`:1.2`、`(x)1.2`）。实测 dagasi 177 张里 0 张含权重。
- **不做 `[]` / `{}` 嵌套语法**。同样 0 张。
- **不做跨文件批量操作**。仍是一张一张审。
- **不做拖拽重排**（v1）。用浮条按钮，理由见 §3。

---

## 2. 关键事实（已实测）

| 事实 | 数据 | 影响 |
|---|---|---|
| 分隔符 | 全部 `", "`（5682 次无例外） | 切分/拼回逻辑简单 |
| 权重语法 | 0/177 | v1 不用解析 |
| 转义括号 | 39/177（`shimaidon \(sex\)`） | **切分时不能按括号解析**，纯逗号切 |
| 单行 tag 数 | 平均 51，最多 110 | 布局必须紧凑，chip 流优于表格 |
| 真·句内混排 | 0/177 | 模式可按文件二选一，不处理混排 |
| 切句结果 | tags 文件切出 1 句 | 现有 `state.sentences[0]` 就是整行 |

**最重要的一条**：tags 模式不需要改数据层。整行 tags 已经存在 `state.sentences[i]` 里，
按逗号切开渲染、操作完拼回去即可。保存、撤销、版本历史、`seps` 保真**全部复用现有机制**。

---

## 3. 形态选择

考虑过三种：

| 形态 | 优点 | 缺点 |
|---|---|---|
| A. chip 流 | 紧凑，和 tag 堆砌原貌一致 | 长 tag 让布局不齐 |
| B. 表格行 | 扫读最快，中文列对齐 | 110 个 tag 要滚很久，不像 tag 堆砌 |
| C. chip 流 + 选中精修 | 同 A，且重排不需要拖拽 | — |

**选 C。** 理由：51 个 tag 里真要挪位置的通常就 1–2 个（`dagasi` 该在最前、
`1girl` 该靠前），不需要全局拖拽。拖拽要处理 dragover 视觉反馈、滚动跟随、
触屏，且在密集 chip 布局里目标太小容易点错。浮条上 `←` `→` `置顶` 三个按钮
就够了，而且**复用现有 `selectionBar`**（它已经处理好了定位与边缘翻边）。

拖拽可以作为第二轮加，不影响 C 的骨架。

### 视觉效果

```
┌ 第 1 句 ────────────────────────────────────────────┐
│ [dagasi ×] [2girls ×] [ffm threesome ×]            │
│ [multiple girls ×] [1boy ×] [siblings ×]           │
│ [kiss ×] [threesome ×] [anus ×] [sisters ×]        │
│ [cum in pussy ×] [sex ×] [cum ×] …                 │
│                                          [+ 新增]  │
└─────────────────────────────────────────────────────┘

选中 [threesome] 后浮条：
  [← 前移] [→ 后移] [置顶] [替换为…] [删除] [★] [×]

chip 悬停/选中显示词库中文：
  [threesome]
    三人行 · 热度 123,456
```

---

## 4. 模式切换

### 自动识别 + 手动覆盖

打开文件时按内容判断，写入 `state.tagMode`：

```js
// core.js
function looksLikeTags(text) {
  const blocks = text.split(',').map(b => b.trim()).filter(Boolean);
  if (blocks.length < 5) return false;
  const short = blocks.filter(b => b.split(/\s+/).length <= 4).length;
  return short / blocks.length >= 0.8;
}
```

**规则依据**：tag 块几乎总是 ≤4 个词（`cum in pussy` 是 3 词），散文块普遍更长。
按「短块占比 ≥ 80%」判断。

**实测 177 张全对。** 最初按「无句号 + 逗号多」判断，有 3 张误判——tags 里含
`?`、`^ ^^`、`@ @` 这类表情 tag，被当成句号了。按逗号块长度判断就不会碰到这个问题。

手动覆盖：工具栏按钮「Tag 模式」，切换后 `state.tagManual = true` 并记住，
直到用户再切或在 rawMode 里重置。自动识别只在 `tagManual === false` 时生效。

### 与 rawMode 的关系

`rawMode`（整段编辑）优先级更高：在 rawMode 里 tag 切分不生效，因为用户明确要
看原文。`renderEditor()` 的分支顺序：

```js
if (state.rawMode) return renderRawMode(pane);
if (state.tagMode) return renderTagMode(pane);
// 逐句对照
```

---

## 5. 数据流

### 切分与拼回（放 core.js）

```js
/** 整行 tags → 块数组。纯逗号切，不解析括号。 */
function splitTags(text) {
  return text.split(',').map(t => t.trim()).filter(Boolean);
}

/** 块数组 → 整行。统一用 ", " 连接。 */
function joinTags(tags) {
  return tags.join(', ');
}
```

**为什么不用 `splitTagsWithSeps`**：实测分隔符 100% 是 `", "`，没有
`,,` 或空格变体。过度设计会引入没有测试覆盖的分支。若将来出现异常输入，
`splitTags` + `joinTags` 会把 `,` 全部规整成 `", "`——这是可接受的副作用，
因为 tags 格式本身就要求这个形态。

**括号不参与解析**：`shimaidon \(sex\)` 是单个 tag，按逗号切自然就对了。
如果按括号解析，会把它拆坏。

### 状态

tags 模式下**不新增状态字段**。当前编辑的 tag 数组通过
`splitTags(state.sentences[i])` 即时计算，编辑走现有路径：

```js
// 删除一个 tag
const tags = splitTags(state.sentences[i]).filter((_, k) => k !== idx);
applyTagList(i, tags, '删除 tag「xxx」');

// 重排
const tags = splitTags(state.sentences[i]);
[tags[from], tags[to]] = [tags[to], tags[from]];
applyTagList(i, tags, '移动 tag');
```

```js
function applyTagList(index, tags, label) {
  pushHistory(label);                        // 复用现有撤销
  state.sentences[index] = joinTags(tags);
  state.translations[index] = null;           // 散文译文失效
  markDirty();
  renderEditor();
}
```

**关键**：`state.sentences` 始终存整行文本，tags 数组是渲染时的临时视图。
这样保存路径（`bodyText()` → `joinSentences`）完全不用改，`seps` 保真也不受影响。

---

## 6. 交互明细

### 6.1 渲染

```js
function renderTagPairs(pane) {
  state.sentences.forEach((text, i) => {
    const tags = splitTags(text);
    // 顶部一栏：`第 N 句` + 词数 + [+ 新增]
    // chip 流：每个 tag 一个 .tag-chip，带 × 按钮
  });
}
```

- chip 用 `textContent` 写 tag 原文（不可信数据，见 AGENTS.md §3.2）
- `×` 按钮直接删除
- 点 chip 本体 = 选中（复用 `selectionBar` 的定位逻辑）
- 悬停显示词库中文（`lookupTag`，和收藏夹同一套，离线免费、有缓存）

### 6.2 选中后的浮条

复用 `showSelectionBar()` 的定位与翻边，但按钮集不同（tags 模式）：

| 按钮 | 动作 |
|---|---|
| `← 前移` | 与前一个 tag 交换位置 |
| `→ 后移` | 与后一个 tag 交换位置 |
| `置顶` | 移到第 1 位（`dagasi` 这类作者 tag 常在中间） |
| `替换为…` | 打开现有替换弹窗，`picked` 为该 tag |
| `删除` | 删除该 tag |
| `★` | 收藏（现有 `toggleFavorite`） |
| `×` | 取消选中 |

**首尾禁用**：第 1 个 tag 的「前移」「置顶」置灰，最后一个的「后移」置灰。

### 6.3 补漏（新增 tag）

行尾 `[+ 新增]` → 弹出一个输入框（复用现有替换弹窗的输入辅助：打中文给英文候选）。
确认后追加到行尾。

**为什么放行尾而不是插在选中处**：你能选的入口越少越好。追加到行尾之后，
用浮条 `←` 前移两步就到了常见位置（`dagasi` 在最前，新 tag 通常跟在主体 tag 附近）。
插在选中处需要额外维护"新增目标位置"状态，而 `selectionBar` 是全局单例，
多一个模式容易和选中态打架。

### 6.4 中文

**不整行翻译**。51 个 tag 翻出来是糊的，而且百度按字数计费。

改成每个 chip 挂词库中文：
- 命中 Danbooru 词库 → 显示人工译名 + 热度
- 未命中 → 不显示（不强求机翻，避免 51 次请求）

这是「查生词」需求的解，且完全离线、免费。

---

## 7. 改动清单

| 文件 | 改动 | 风险 |
|---|---|---|
| `editor/core.js` | 加 `splitTags` / `joinTags` / `looksLikeTags` | 低：纯函数 |
| `editor/app.js` | 加 `renderTagPairs` / `showTagBar` / `applyTagList`；`renderEditor` 加分支 | 中 |
| `editor/index.html` | 工具栏加「Tag 模式」按钮；可能加新增输入弹窗 | 低 |
| `editor/style.css` | `.tag-chip` 系列样式 | 低 |
| `test_editor_frontend.js` | 加切分/拼回/识别规则/重排的测试 | 低 |
| `AGENTS.md` | §5 加一条「tags 模式不改数据层」不变量；§9 划掉对应项 | 低 |
| `README.md` | 补一节说明 |

**不动**：`routes.py`、`translate.py`、`history.py`、所有 `.py`。
所以**不需要重启 ComfyUI**。

---

## 8. 测试计划

### 单元（`test_editor_frontend.js`）

- `splitTags`：`"a, b, c"` → `['a','b','c']`；空块被丢弃；`"a,,b"` 不产生空 tag
- `joinTags`：`['a','b']` → `"a, b"`
- 往返：`joinTags(splitTags(real)) === 规整后的 real`（用 0003 的真实内容）
- `looksLikeTags`：tags 样例 → true；散文样例 → false；含 `?`/`^ ^^` 的 tags → true
- `looksLikeTags` 边界：`"a, b"`（块太少）→ false
- 重排：`moveTag(list, from, to)` 的各种边界

### 浏览器验证（IAB）

1. 打开 dagasi/0003（105 tags 那批）→ 确认 chip 流渲染、无报错
2. 打开 kambo_v2/001（散文）→ 确认**没有**进 tag 模式
3. 删一个 tag → 保存 → `git diff` 数据文件确认格式是 `", "` 连接
4. 撤销 → 确认回到原状
5. 某个 chip 悬停 → 确认显示词库中文
6. `+ 新增` → 打中文 → 选候选 → 确认追加到行尾

### 回归

六套现有测试全绿。

---

## 9. 已知取舍

1. **不解析括号结构**。`\(` 转义的 tag 按逗号切自然正确；但如果将来出现
   真正的嵌套 `(a, b)`，会被切坏。实测 0/177，等真出现再说。
2. **拼回会规整分隔符**。若原文件有 `,,` 或 `,` 后无空格，保存后变成 `", "`。
   实测 5682 次分隔符 100% 是 `", "`，所以不影响 dagasi。这个副作用可接受，
   因为 tags 格式本身就要求 `, ` 形态。
3. **无拖拽**。用浮条按钮重排。理由是密集布局里拖拽目标太小、成本高。
   如果实际用下来觉得别扭，第二轮再加。
4. **中文只有词库覆盖的部分**。1 万条中文对照覆盖热度前 3000 的 91.8%。
   生僻 tag 不显示中文，也不自动机翻（51 个 tag 逐个翻太贵）。
