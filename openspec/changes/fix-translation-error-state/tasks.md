# Tasks

## 1. 译文条目三态

- [x] 1.1 `core.js` 新增 `hasTranslation(entry)`：要求 `text` 是非空字符串
- [x] 1.2 `translateRange` 改用 `hasTranslation` 判断待翻译集合
- [x] 1.3 强制重翻时先清空这批的旧条目

## 2. 引擎选择立即生效

- [x] 2.1 新增 `persistEngine(engine)`，只提交 `translate_engine` 一个字段
- [x] 2.2 `engineSelect.onchange` 调用它，失败时回读配置纠正界面

## 3. tag 释义缓存三态

- [x] 3.1 `resolveTagGloss` 改为返回 中文 / `''` / `null`
- [x] 3.2 `resolveTagGlossAndCache` 与 `hydrateTagGlosses` 不缓存 `null`
- [x] 3.3 `translateTagGlosses` 单独统计失败数并给出可重试提示

## 4. 测试

- [x] 4.1 前端：`hasTranslation` 六种取值 + 过滤队列行为（9 条断言）
- [x] 4.2 后端：单独提交 `translate_engine` 只改引擎、不动其它字段（7 条断言）
- [x] 4.3 注入式验证：故意改坏 `routes.py` 确认新断言能抓到
- [x] 4.4 九套测试全绿

## 5. 真机验证（真浏览器，不用 TestClient）

- [x] 5.1 刷新页面确认 `hasTranslation` / `persistEngine` 已加载
- [x] 5.2 复现旧行为：`oldWay` 只重排第 3 句，新逻辑三句全排
- [x] 5.3 端到端：三句带错误的状态下点「翻译本图」，请求真的发出、红字清除
- [x] 5.4 确认 `persistEngine` 请求体只有 `translate_engine`
- [x] 5.5 确认 tag 查询失败返回 `null` 且不写缓存，重试能拿到译文

## 6. 文档

- [x] 6.1 AGENTS.md 新增 §5.16（译文三态）、§5.17（单字段配置契约）
- [x] 6.2 规格 delta 写入 `openspec/changes/fix-translation-error-state/`
