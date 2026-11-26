# Tasks

## 1. 子进程推理入口（recaption.py）

- [x] 1.1 `MODE_PROMPTS` 两个键：`character` / `style`，提示词从工作流原样抄入
- [x] 1.2 `SYSTEM_PROMPT` 与工作流一致
- [x] 1.3 消息构造：system 在前、user 含文本块与 JPEG data URL 图片块
- [x] 1.4 图片长边压到 1536，输出 JPEG
- [x] 1.5 固定采样参数（seed=1234、enable_thinking=False、max_tokens=1536）
- [x] 1.6 结果写入 `--out` 临时文件
- [x] 1.7 非法模式抛 `ValueError`
- [x] 1.8 `RECAPTION_DRY_RUN` 短路，测试不加载模型

## 2. 后端路由（routes.py）

- [x] 2.1 `POST /api/recaption`：校验 root / stem / mode
- [x] 2.2 用 `_pair` 查回真实图片文件名，再 `_safe_join` 拼路径
- [x] 2.3 进程内串行锁，占用时返回 409
- [x] 2.4 `asyncio.to_thread` 起子进程，不阻塞事件循环
- [x] 2.5 子进程用 `sys.executable -I`，脚本路径用 `__file__` 定位
- [x] 2.6 结果只从 `--out` 文件读，stdout/stderr 只当日志
- [x] 2.7 超时 300s 终止并报错；非零退出取 stderr 尾部
- [x] 2.8 空文本报错
- [x] 2.9 `finally` 中删除临时文件
- [x] 2.10 `GET/POST /api/recaption/prompts`：读取合并后的生效提示词 / 保存覆盖

## 3. 前端

- [x] 3.1 工具栏「重新描述」按钮 + 人物/画风切换
- [x] 3.2 `recaptionCurrent()`：POST → 拆句 → 替换三件套 → 退出 tag 模式 → `pushHistory` + `markDirty` + `renderEditor`
- [x] 3.3 请求期间按钮禁用 + 进行中状态
- [x] 3.4 失败 toast，编辑器状态不变
- [x] 3.5 结果文本回填走纯文本写入

## 4. 提示词个性化

- [x] 4.1 设置弹窗可编辑三段提示词，留空 = 用默认
- [x] 4.2 覆盖文件空串一律删键；三键全空则删文件
- [x] 4.3 子进程每次启动重读覆盖文件，改完不需重启
- [x] 4.4「保存设置」同时保存提示词（避免改了忘存）

## 5. 后处理清洗

- [x] 5.1 去掉固定开场套话
- [x] 5.2 命名泄漏改写为外观描述
- [x] 5.3 无主语系动词句补主语；疑问句不补

## 6. 文档

- [x] 6.1 `AGENTS.md` 文件地图加 `recaption.py`；§9 记「未做批量」
- [x] 6.2 `README.md` 补「重新描述」与「个性化提示词」两节
- [x] 6.3 设计文档 `docs/superpowers/specs/2026-11-25-recaption-from-workflow-design.md`
- [x] 6.4 实施计划 `docs/superpowers/plans/2026-11-25-recaption-from-workflow.md`

## 7. 验证

- [x] 7.1 `test_recaption.py`：提示词键集合、消息结构、JPEG 编码与缩放、dry-run 短路、非法模式、清洗规则、提示词覆盖回退
- [x] 7.2 `test_routes.py`：打桩子进程，断言校验、mode 映射、成功回填、并发 409、失败与超时路径
- [x] 7.3 浏览器验证：tag 图重写后退出 tag 模式、撤销恢复、保存落盘、换模式
- [x] 7.4 六套测试全绿
