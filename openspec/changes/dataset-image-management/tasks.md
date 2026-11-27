# Tasks

## 1. `datasets.py` — 纯函数层

- [x] 1.1 模块骨架 + 常量：`INDEX_FILENAME = "index.tsv"`、临时名前缀 `.renaming-`
- [x] 1.2 `sanitize_stem(name)`：basename、字符白名单、拒绝空/点名、Windows 保留名处理（对齐 `history._safe_stem` 的语义但独立实现，因为历史文件的容错策略与「拒绝」不同——这里失败要返回错误而不是兜底改名）
- [x] 1.3 `next_auto_stem(existing_stems, width)`：扫现存编号后缀取最大值 +1，按宽度补零；撞名继续 +1
- [x] 1.4 `plan_prefix_renumber(stems, *, prefix, start, pad)`：统一前缀 + 序号补齐，按 `(len(stem), stem)` 现有排序编号
- [x] 1.5 `plan_renumber(stems, *, prefix, start, pad)`：按现有顺序重新编号
- [x] 1.6 两个计划函数共用冲突计算：新名与「不参与改名的现存文件」或计划内另一条冲突时打 `conflict` 标记
- [x] 1.7 `index_rows(raw_text)` / `render_index(rows)`：TSV 解析与重写，保留列数与行尾风格；`#` 开头表头行原样保留
- [x] 1.8 `index_diff(rows, md5_to_stem, stem_to_md5)`：按 md5 匹配算出要更新的行；对不上的行不动
- [x] 1.9 `plan_two_phase(plan)`：把改名计划排成两步搬动序列，并算出每个临时名

## 2. `datasets.py` — IO 层

- [x] 2.1 `add_image(root, filename, data, *, auto_name, overwrite) -> dict`：消毒、查重、原子写入；不创建 `.txt`
- [x] 2.2 `delete_stem(root, stem) -> dict`：图片 + `find_bak` + `history_path` + `.txt` 逐项 send2trash；单项失败记明细继续；返回各类结果
- [x] 2.3 `rename_stem(root, old, new) -> dict`：新名消毒 + 查重，按两步法搬图片/`.txt`/备份/历史，内容不变
- [x] 2.4 `apply_rename_plan(root, plan) -> dict`：执行前清点残留 `.renaming-*` 并尝试还原；逐条校验磁盘现状与计划一致，不一致跳过；返回成功/跳过/失败明细
- [x] 2.5 `sync_index_on_add/delete/rename`：存在 `index.tsv` 才动作；md5 关联；整文件原子重写；失败只报不回滚
- [x] 2.6 `rebuild_index(root) -> dict`：扫描现存图片算 md5，与既有行按 md5 匹配保留 `post_id` 等列，补缺失行、去孤儿行；不存在时创建（唯一创建入口）
- [x] 2.7 `image_md5(path)`：流式读取算 md5（不整读进内存）

## 3. `routes.py` — 接口与白名单

- [x] 3.1 `_writable_root(request)`：normcase 归一化后必须 ∈ 配置 `root` + `recent_roots`，否则 403；紧挨 `_dataset_root` 放
- [x] 3.2 `POST /api/images/add`（multipart）：`_writable_root` → 逐文件调 `datasets.add_image` → 索引同步 → 逐文件结果
- [x] 3.3 `POST /api/image/delete`：`_writable_root` → `datasets.delete_stem` → 索引同步；send2trash 缺库时 501 + 明确文案，磁盘不动
- [x] 3.4 `POST /api/image/rename`：`_writable_root` → `datasets.rename_stem` → 索引同步
- [x] 3.5 `GET /api/images/rename-plan`：入参规则 + 作用范围（全部/当前过滤结果），返回预览，不改盘
- [x] 3.6 `POST /api/images/rename-apply`：`_writable_root` → `datasets.apply_rename_plan` → 索引同步；响应含成功/跳过/失败明细与「建议清理缩略图缓存」提示
- [x] 3.7 `POST /api/index/rebuild`：显式重建入口，`_writable_root` 校验
- [x] 3.8 ROUTES 表注册全部新路由
- [x] 3.9 `requirements.txt` 加 `send2trash>=1.5`（注释：可选，缺了删除功能报错不降级）

## 4. 前端

- [x] 4.1 `index.html`：左栏 `file-toolbar` 加「上传」「重命名…」；中栏表头加「✏️」「🗑」；两个新 modal（批量改名、删除确认）骨架
- [x] 4.2 `app.js`：上传流程（file input → multipart POST → 刷新列表 → 冲突/失败逐条提示）
- [x] 4.3 `app.js`：单张改名（prompt 改 Bootstrap modal 输入框）与删除确认 modal（列出将删除的关联文件，textContent 渲染）
- [x] 4.4 `app.js`：批量改名弹窗——参数表单 → 请求预览 → 渲染计划表（冲突标红）→ 应用 → 结果汇总
- [x] 4.5 `app.js`：操作后刷新当前列表与统计；当前打开的图被删/改名后清空中栏或跳到新 stem
- [x] 4.6 `style.css`：计划表格与冲突标记样式；遵守 `.btn-sm` 尺寸约定（不覆盖 `--bs-btn-*`）
- [x] 4.7 所有动态文本走 `textContent`；新函数与 `core.js`/`app.js` 无同名声明（`comm -12` 验证为空）

## 5. 测试（新 `tests/test_datasets.py`，临时文件全写 `tests/`）

- [x] 5.1 消毒：路径分隔符、空名、点名、保留名、非法字符 → 拒绝；正常名不动
- [x] 5.2 自动命名：补零宽度、最大编号 +1、撞名跳号、空洞不复用
- [x] 5.3 计划函数：前缀补齐、顺序重编、冲突标记（撞不参与改名的现存文件 / 计划内互撞）
- [x] 5.4 交换型改名：`a→b` + `b→a` 两步执行后内容互换无丢失
- [x] 5.5 添加：保留原名 / 自动命名 / 冲突拒绝 / 覆盖模式只动同名 / 不建 `.txt` / 非法扩展拒绝
- [x] 5.6 删除：四类文件全进回收站（打桩 send2trash，记录调用）、缺关联文件不阻断、缺库报错磁盘不动
- [x] 5.7 单张改名：配对完整、字幕逐字节不变、新名冲突拒绝、`.txt`/备份/历史全跟随
- [x] 5.8 批量执行：预览不改盘、计划与磁盘不一致跳过、中途失败明细
- [x] 5.9 索引同步：改名更新 number、删除移除行、无索引不创建、md5 不匹配不动行、保留 post_id 与行尾风格
- [x] 5.10 重建：匹配行保留元数据、孤儿行移除、缺失行补上（md5 与实测索引格式一致：LF、`# number` 表头）
- [x] 5.11 `test_routes.py` 追加：新路由注册存在、`_writable_root` 白名单三态（配置内放行 / 配置外拒绝 / 大小写斜杠归一化放行）

## 6. 收尾

- [x] 6.1 九套测试全绿（`test_datasets.py` 用系统 Python 可跑，不依赖 torch）
- [x] 6.2 `node --check editor/core.js editor/app.js`
- [x] 6.3 真机验证（重启 ComfyUI + IAB）：上传一张、删一张（查回收站）、单张改名、批量改名预览+应用、有/无 `index.tsv` 两个数据集各过一遍
- [x] 6.4 清理测试产物（`tests/` 下的临时目录与文件）
- [x] 6.5 AGENTS.md：文件地图加 `datasets.py` 行；§9 已知未做的事更新（批量删除、正则改名未做）
- [x] 6.6 中文 commit：说明「为什么手工做这三件事会漏关联文件」
