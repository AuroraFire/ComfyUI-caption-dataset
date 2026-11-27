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

## 4. 设置弹窗未保存拦截

- [x] 4.1 `core.js` 新增 `settingsDirtyFields(current, saved)`
- [x] 4.2 打开弹窗时在提示词异步加载**之后**拍快照
- [x] 4.3 `installSettingsDiscardGuard()` 挂 `hide.bs.modal`，覆盖 X / 遮罩 / ESC
- [x] 4.4 保存成功后更新快照，避免保存完关窗仍报警
- [x] 4.5 **修正**：引擎不再排除在判据外，改为归入 `applied` 一类
- [x] 4.6 `settingsDiscardMessage()` 按两类分开写文案，不说"会丢失"已是生效项
- [x] 4.7 底部状态栏按类别变色：只有 pending 用黄色警告
- [x] 4.8 `persistEngine` 成功后**不**更新快照，让关窗能提示一次

## 5. 测试

- [x] 5.1 前端：`hasTranslation` 六种取值 + 过滤队列行为（9 条断言）
- [x] 5.2 前端：`settingsDirtyFields` + `settingsDiscardMessage`（30 条断言）
- [x] 5.3 后端：单独提交 `translate_engine` 只改引擎、不动其它字段（7 条断言）
- [x] 5.4 注入式验证：改坏路径归一化 → 3 条 FAIL
- [x] 5.5 注入式验证：把引擎排除掉 → 5 条 FAIL（正好守住第 4.5 条的错误）
- [x] 5.6 九套测试全绿

## 6. 真机验证（真浏览器，不用 TestClient）

- [x] 6.1 刷新页面确认 `hasTranslation` / `persistEngine` 已加载
- [x] 6.2 复现旧行为：`oldWay` 只重排第 3 句，新逻辑三句全排
- [x] 6.3 端到端：三句带错误的状态下点「翻译本图」，请求真的发出、红字清除
- [x] 6.4 确认 `persistEngine` 请求体只有 `translate_engine`
- [x] 6.5 确认 tag 查询失败返回 `null` 且不写缓存，重试能拿到译文
- [x] 6.6 点 X 被拦住：弹窗保持打开、点名具体字段
- [x] 6.7 按 ESC 被拦住（`hideFired: 1` 证明走到关闭流程）
- [x] 6.8 点窗口外空白区被拦住（`cua.click` 到 dialog 外，`hideFired: 2`）
- [x] 6.9 答"取消"拦住、答"放弃"放行
- [x] 6.10 切换引擎后点 X → 提示"已生效：翻译引擎"，不说会丢失
- [x] 6.11 无改动时零误报；凭据打了又删不误报
- [x] 6.12 实测原生 `confirm` 可用（`getJsDialog()` 返回 `type: confirm`）

## 7. 文档

- [x] 7.1 AGENTS.md §5.16（译文三态）、§5.17（单字段配置）、§5.18（关窗拦截）
- [x] 7.2 规格 delta：`local-mt-translation` / `tag-review` / `editor-navigation`
