# Proposal: 左栏审阅筛选与进度

## Why

审阅标记已经落盘并在每行显示「已审阅 / 未审阅」，但缺一个把未审条目收拢起来的入口。
177 张的数据集里审到一半，用户只能一行行扫，无法回答「还剩多少、下一张在哪」。

`AGENTS.md` §9 把「只看待标注」列为已知未做项。现在审阅状态已经在
`GET /api/list` 的每条 `item.reviewed` 里返回，不需要新接口，纯前端即可补齐。

## What Changes

- 左栏增加「全部 / 未审 / 已审」三态筛选，选择跨会话记住。
- 左栏常驻显示「已审 X / Y（Z%）」，并标明当前筛选范围。
- 筛选与既有搜索是 AND 关系；搜索提示的分母改为审阅筛选后的集合。
- 上下张导航只在当前可见集合内移动；当前图被筛掉时从首/尾进入。
- 「定位到列表」同时清除搜索与审阅筛选，否则被筛掉的当前图找不到。
- 在「未审」视图里把当前图标成已审时，行会消失但当前图保持打开，并说明原因。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `review-marking`: 新增「按审阅状态筛选清单」「显示审阅进度」「筛选与标记的反馈」。
- `dataset-browsing`: 「定位到列表」的清理范围从搜索扩展到审阅筛选。

## Impact

- 改动：`editor/core.js`、`editor/app-core.js`、`editor/app-images.js`、
  `editor/index.html`、`editor/style.css`、`tests/test_editor_frontend.js`
- 不动：`routes.py`、`reviewed.py`、`.caption_reviewed.json` 格式、字幕与图片
- 纯前端，刷新页面即生效；**不需要重启 ComfyUI**
