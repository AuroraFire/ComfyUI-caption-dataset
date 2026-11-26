# Tasks

## 1. 纯函数层（core.js）

- [x] 1.1 `splitTags(text)`：纯逗号切、trim、丢弃空块
- [x] 1.2 `joinTags(tags)`：统一 `", "` 连接、忽略空项
- [x] 1.3 `looksLikeTags(text)`：短块占比 ≥ 80% 且块数 ≥ 5
- [x] 1.4 `moveTag(tags, from, to)`：插入语义、越界原样返回、不改入参
- [x] 1.5 `tagLookupKeys(tag)`：原文/小写/空格转下划线/去转义反斜杠
- [x] 1.6 `firstSynonym(zh)`：`|` 分隔只取第一个

## 2. 渲染与交互（app.js / index.html / style.css）

- [x] 2.1 `renderEditor` 加 tag 模式分支，rawMode 优先
- [x] 2.2 chip 流渲染，tag 原文走 textContent
- [x] 2.3 chip 上 `×` 删除；点 chip 选中
- [x] 2.4 选中浮条：前移/后移/置顶/替换/删除/收藏/取消，首尾按钮禁用
- [x] 2.5 行尾「新增」入口，追加到行尾
- [x] 2.6 chip 挂词库中文，中文在独立子元素，多译名只显示第一个
- [x] 2.7 工具栏「Tag 模式」按钮，`tagManual` 记住手动选择
- [x] 2.8 `.tag-chip` 系列样式

## 3. 与既有机制的对齐

- [x] 3.1 tag 编辑写回 `state.sentences[i]` 并重渲染，不新增 state 字段
- [x] 3.2 保存走原 `bodyText()` → `joinSentences`，`seps` 保真不受影响
- [x] 3.3 tag 编辑复用 `pushHistory` / `markDirty` / 撤销
- [x] 3.4 清空选中扫全文档（`.word.picked` 与 `.tag-chip.picked`）

## 4. 文档

- [x] 4.1 `README.md` 补 Tag 审阅模式一节
- [x] 4.2 `AGENTS.md` §5 加「tag 模式不改数据层」不变量
- [x] 4.3 设计文档落盘 `docs/superpowers/specs/2026-11-25-tag-review-mode-design.md`

## 5. 验证

- [x] 5.1 前端单元：切分/拼回/识别规则/重排边界
- [x] 5.2 浏览器验证：dagasi 大 tag 文件渲染、散文文件不进 tag 模式、删除后保存格式、撤销、悬停中文、新增
- [x] 5.3 六套测试全绿
