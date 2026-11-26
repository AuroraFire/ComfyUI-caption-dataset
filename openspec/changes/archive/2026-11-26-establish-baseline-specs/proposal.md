# Proposal: 补录既有行为基线

## Why

本仓库此前没有行为规格，只有 `AGENTS.md`（改动者须知）和散落的设计文档。`AGENTS.md` 记的是「为什么这样做」「踩过什么坑」，不是「系统对外承诺什么」——想知道编辑器保存时到底会写什么、路径校验拒绝哪些输入，只能读 `routes.py`。

项目是纯 AI 自主开发、由人提供需求。缺一份可审阅的行为契约，需求就无法先落到纸面再动代码，规格也只能靠人肉从实现倒推。

## What Changes

- 建立 `openspec/specs/` 下的能力规格，把**已经存在并已被测试锁定**的行为写成 requirement + scenario。
- 每个 requirement 都指向现有测试或可验证的接口行为，不描述尚未实现的东西。
- `AGENTS.md` 保留「踩过的坑」与文件地图，成为规格之外的补充，而非替代。

这是**补录**，不改变任何运行时行为。代码零改动。

## Capabilities

### New Capabilities

- `dataset-browsing`: 数据集目录的配对、清单、统计、以文搜图、缩略图生成
- `caption-editing`: 字幕的读取、保存、`.bak` 语义、还原、段落分隔符（`seps`）保真
- `version-history`: 版本历史的记录、`uid` 语义、双栏 diff、回滚
- `path-safety`: 所有接受路径的接口的越界防护（横切不变量）
- `baidu-translation`: 百度翻译调用、错误码、磁盘缓存、译文管理
- `tag-dictionary`: Danbooru 词库的检索、热度排序、中文释义
- `vocabulary-favorites`: 跨数据集收藏夹的增删、去重键、中文标注
- `editor-navigation`: 编辑器的入口、快捷键、浮层、打开资源管理器
- `dataset-nodes`: 三个 ComfyUI 节点的输入输出与断点续跑语义

### Modified Capabilities

无。这是首次建立规格。

## Impact

- 新增文件：`openspec/specs/**/spec.md`（由归档本 change 生成）
- 不改动：任何 `.py` / `.js` / `.html` / `.css`
- 不影响运行：不需要重启 ComfyUI
