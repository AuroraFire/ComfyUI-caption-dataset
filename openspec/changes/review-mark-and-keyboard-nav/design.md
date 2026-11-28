# design.md

## Context

- `_pair(root)` 是清单的唯一来源，每条返回 `{stem, image, has_caption, caption_mtime, caption_size, backed_up}`
- 灯 `dotStyle(item, stem)` 判三态：`state.unsaved` 命中 → `unsaved`；`item.has_caption` → `done`；否则 `pending`
- `step(±1)` + `btnPrev`/`btnNext` 已实现，keydown handler 里只绑了 Ctrl 组合
- 数据集内已有两个点开头的伴生目录：`.caption_bak/`（备份）、`.caption_history/`（历史），
  都是「跟着数据集走、训练脚本扫不到」的既有模式（AGENTS.md §5.14）

见图 spec：`specs/review-marking/spec.md`。动机见 proposal.md。

## Goals / Non-Goals

**Goals:**

- 审阅状态独立持久化、可切换、随数据集搬走
- 失败方向偏向「当作未审」——文件坏了不能让清单打不开
- 键盘导航与按钮行为完全一致，不另写一套切换逻辑

**Non-Goals:**

- 不改灯的判据（用户明确要求「灯就不用改了」）
- 不做批量标记（一次一张；批量需求出现时按 §9 的既有约定再加）
- 不做审阅时间线 / 审阅人（单人本地工具，没有这个信息）
- 不把审阅状态写进 `.txt`（那会进训练数据）

## Decisions

### D1: 独立文件 `.caption_reviewed.json`，不塞进 history

格式：`{"<stem>": <unix 秒>}`。选它而不是复用 `.caption_history/<stem>.jsonl`：

- history 有 50 条上限，审阅记录会挤掉真正的内容历史
- history 是「内容变更时间线」，回滚、diff、版本对比都读它；
  塞一条 `kind:"reviewed"` 进去会让时间线出现与内容无关的节点
- 审阅是「当前状态」而非「事件流」：取消就该消失，不是追加一条反向记录

被否决：放 `runtime/`。那样拷走数据集就丢状态，而审阅状态是数据集属性。

### D2: 读写失败一律降级为「全部未审」，不抛

`reviewed.load()` 捕获所有 IO/解析异常返回 `{}`。理由与
`history.scan_overview` 同一条：一个只读查询不该因为辅助文件损坏而阻断主流程。
用户的字幕和图片都好好的，凭什么因为一个 JSON 打不开就用不了编辑器。

**但写入失败必须报错**：`POST /api/review` 写盘失败返回 500，
前端不更新本地状态。否则界面显示已审、磁盘上没有，重开就丢——那是静默失败。

### D3: 写用临时文件 + `os.replace`，与 `_save_config` 同套路

整个对象重写（不是追加）：状态是小 map（几百条 × 短字符串），全量写更简单且天然去重。
`os.replace` 在 Windows 上是原子的，不会留下半个文件。

**不设文件锁**：单用户本地工具，同一时刻只有一个请求在写（前端串行）。
真出现并发写，最坏是后写覆盖先写——审阅状态丢一个标记，不值得引入锁的复杂度。

### D4: 表头按钮放最右，独立于图标组

用户要求在 `📂 ✏️ 🗑 🔍 − 2× +` 那一排的右边。实现上：

- 图标组（`btns`）在 `me-auto` 的标题之后，按钮排布不变
- 新按钮放在整排**末尾**，用 `ms-1` 与图标组分开，视觉上是一条分隔
- 用文字而非图标：审阅是「确认动作」，文字比图标更难误点，也更容易读懂
- 两态同一按钮：未审 → `✓ 标记已审`（outline）；已审 → `✓ 已审`（实心 success）

否决：图标组内再塞一个图标。那一排已经有 6 个图标，再加一个会挤掉文件名。

### D5: 列表状态文字用「已审阅/未审阅」而不是图标

用户要求文字。实现：`buildFileRow` 在名字后追加 `<span class="review-tag">`。

- **缩略图视图也加**：那里格子只有 140px 高，状态文字放 `thumb-bar` 里与编号同行
- 颜色：已审用 success 系，未审用 muted；不做红绿对比（未审不是错误，只是没轮到）
- 一律 `textContent`（状态文字虽是常量，仍守 §3.2 的规矩，将来若加计数也不会破）

### D6: 方向键绑在现有 keydown handler，但先排除输入上下文

现有 handler 的结构是「先处理 Escape → 再 `if (!mod) return`」。
方向键**不带 mod**，所以要插在 `if (!mod) return` **之前**：

```js
const tag = (ev.target && ev.target.tagName) || '';
const editing = /^(INPUT|TEXTAREA|SELECT)$/.test(tag) || (ev.target && ev.target.isContentEditable);
if (!mod && !ev.altKey && (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight')) {
  if (!editing) { ev.preventDefault(); step(ev.key === 'ArrowRight' ? 1 : -1); }
  return;
}
```

`j`/`k` 也按同一判据（`editing` 时不抢）。选方向键而不是 `j/k` 作为主键：
方向键在图片浏览语境里是通用预期；`j/k` 是 vim 习惯，作为可选补充。

**不动 `step()` 本身**：快捷键与按钮必须落到同一函数，否则边界提示文案会分叉。

## Risks / Trade-offs

- **[几百条状态全量重写]** → 每次标记重写整个文件（几百条 × ~15 字节 ≈ 几 KB）。
  本地 SSD 上可忽略；若将来上万条，改成只追加再定期压缩即可。
- **[方向键与放大镜/滚动冲突]** → 放大镜面板是 `pointer-events:none`，不接键；
  图片 pane 的滚动靠滚轮，方向键在非输入态本来就没有默认行为（页面不滚，
  因为 `body` 不产生滚动上下文）。真冲突了用户会立刻报，代价小。
- **[`.caption_reviewed.json` 用户手工删掉]** → 等于全部重置为未审。可接受，
  文件本身就是可读 JSON，用户有权这么做。

## Migration Plan

纯新增，无迁移。旧数据集没有该文件 = 全部未审，首次标记时创建。回滚 = revert 提交，
残留的 `.caption_reviewed.json` 无副作用（旧代码不读它）。
