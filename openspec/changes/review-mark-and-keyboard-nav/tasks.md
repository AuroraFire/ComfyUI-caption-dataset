# Tasks

## 1. `reviewed.py` — 审阅状态存取

- [x] 1.1 模块骨架 + `FILENAME = ".caption_reviewed.json"` + `path(root)`
- [x] 1.2 `load(root) -> dict[str, int]`：文件不存在/损坏/非 dict 一律返回 `{}`，绝不抛
- [x] 1.3 `save(root, state)`：临时文件 + `os.replace` 原子写；失败抛 `OSError` 交给路由层
- [x] 1.4 `set_marked(root, stem, marked) -> dict`：读-改-写，返回新状态；`stem` 消毒（basename + 拒空）
- [x] 1.5 `is_marked_map(items)` 形式的辅助不做——`_pair` 直接调 `load()` 一次并查表

## 2. `routes.py` — 字段与接口

- [x] 2.1 `_pair()` 加 `reviewed` 字段：**整个目录只 load 一次**（在循环外），循环内查表
- [x] 2.2 `POST /api/review`：body `{root, stem, marked}`；`_writable_root_of(root)` 白名单；
      成功返回 `{ok, stem, marked, reviewed_count}`
- [x] 2.3 写盘失败返回 500 并带原因（前端不更新本地状态）
- [x] 2.4 ROUTES 表注册

## 3. 前端 — 表头按钮

- [x] 3.1 `index.html`：表头最右（图标组之后）加 `#btnReviewMark`，初始 `disabled`，
      文字两态由 JS 设置
- [x] 3.2 `app.js`：`syncReviewButton(item)`——无选中置灰；有选中按 `item.reviewed` 设文案与样式类
- [x] 3.3 `toggleReview()`：调 `POST /api/review`，成功后更新 `state.items` 里该条的 `reviewed`、
      重渲列表、同步按钮；失败 toast 且不改本地状态
- [x] 3.4 在 `renderImage()` 里调用 `syncReviewButton(item)`（与 `syncImageActionButtons()` 同处）

## 4. 前端 — 列表状态文字

- [x] 4.1 `buildFileRow()` 列表视图：名字后加 `<span class="review-tag">已审阅/未审阅</span>`
- [x] 4.2 `buildFileRow()` 缩略图视图：`thumb-bar` 内加同样的标记（格子窄，用 `✓` + title）
- [x] 4.3 `style.css`：`.review-tag`（已审 success 系 / 未审 muted）、缩略图内的紧凑变体

## 5. 前端 — 上下张快捷键

- [x] 5.1 keydown handler 在 `if (!mod) return` **之前**插入方向键分支；
      判据 `editing`（INPUT/TEXTAREA/SELECT/contentEditable）时不抢
- [x] 5.2 同一判据下加 `j` / `k`
- [x] 5.3 一律调用现有 `step(±1)`，不另写切换逻辑（边界提示文案只有一处）

## 6. 测试

- [x] 6.1 新 `tests/test_reviewed.py`（不依赖 torch，系统 Python 可跑）：
      空目录返回 `{}`、损坏 JSON 返回 `{}`、set/save/load 往返、取消后键消失、
      stem 消毒（`../x`、空串）、原子写（写后原文件仍完整）
- [x] 6.2 `test_routes.py` 追加：`_pair` 带 `reviewed` 字段、`/api/review` 注册、
      白名单外的目录 403
- [x] 6.3 `test_editor_frontend.js` 追加：`syncReviewButton` 两态文案、无选中置灰、
      `editing` 判据不抢方向键
- [x] 6.4 `node --check` 两文件 + 同名检查

## 7. 真机与文档

- [x] 7.1 重启 ComfyUI（改了 `routes.py`），IAB 验证：标记→列表文字变→刷新后仍在→再点取消
- [x] 7.2 IAB 验证方向键：列表/图上按 → ← 切换，输入框内不切换，首尾有提示
- [x] 7.3 验证 `.caption_reviewed.json` 点开头、`*.txt` 扫不到
- [x] 7.4 AGENTS.md：§5.21 快捷键表补方向键与 j/k；§2 文件地图加 `reviewed.py`；
      §9 更新「Tag 批量操作」那条的措辞（现在有审阅状态可依）
- [x] 7.5 中文 commit
