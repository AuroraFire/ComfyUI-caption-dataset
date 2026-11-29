# Tasks

## 1. 内置模板

- [x] 1.1 在 ComfyUI 前端打开 `user/default/workflows/Qwen/Qwen洗图9步.json`，`Workflow → Export (API)` 存到 `data/workflows/qwen_wash_9step.api.json`。验证：json 顶层每个节点含 `class_type`、顶层无 `nodes` 数组；Sigma 那串是 **10 个数**（9 步，含 `0.150000`）、CLIPLoader 是 `qwen3vl_8b_nvfp4`、QwenImage21Cache dtype 是 `int8`
- [x] 1.2 确认内置模板含 `LoadImage` 与 `SaveImageAdvanced` 各一个，且 `RandomNoise` 存在。验证：一次性脚本打印 `class_type` 清单核对（脚本用完即删，不留在 workflows 目录）
- [x] 1.3 内置模板作为只读资源，不进 `runtime/`、不参与用户配置覆盖。验证：`comfy_wash_template` 为空时加载到的是内置那份（按内容哈希比对）

## 2. 协议客户端（`comfy_client.py`）

- [x] 2.1 新建 `comfy_client.py`：`base_url` 归一化（去尾斜杠）、`GET /system_stats` 探活、`GET /queue` 判忙。验证：模块可被 import 且不引入任何 ComfyUI 模块（`python -I -c "import comfy_client"` 不抛 ModuleNotFoundError）
- [x] 2.2 实现模板加载与校验：解析 json、判 API 格式（节点项含 `class_type`、顶层无 `nodes` 数组）、缺文件/坏 json/UI 格式各自给出带路径的明确错误。验证：`test_comfy_client.py` 里三种坏模板各一条断言
- [x] 2.3 实现**依赖裁剪**：从保存节点 BFS 扫 `inputs` 里所有形如 `[id, slot]` 且 id 存在于节点表的值，只留闭包。验证：用含 `Image Comparer (rgthree)` 与 `MarkdownNote` 的模板，断言两者被剔除、`LoadImage` 与全部上游仍在、每个保留节点的输入连接 id 都存在于结果里
- [x] 2.4 裁剪的误判防护：某个节点的输入是用户填的两元素列表（如 `["1", 0]` 但节点表里没有 `"1"`）。验证：断言该值被当普通值忽略、节点表不受影响
- [x] 2.5 断言裁剪只改内存副本。验证：执行一次后比对模板文件 md5 与执行前一致
- [x] 2.6 实现 `find_nodes(data, class_type)` 返回全部匹配 id，槽位解析按 `LoadImage` / `SaveImageAdvanced|SaveImage` / `RandomNoise` 定位；零匹配与多匹配各自报错并列出候选。验证：单测覆盖 0/1/2 三个数量
- [x] 2.7 实现 `upload_image()`：multipart 到 `/upload/image`，用 `_wash_` 前缀，解析响应 `name` 取实际文件名（不假设原名）。验证：本地假 HTTP 服务断言请求体含文件与 `overwrite`，返回值取自响应而非入参
- [x] 2.8 实现 `submit()` 与 `wait()`：`POST /prompt`、`GET /history/{id}` 轮询、超时上限、超时后调 `system_stats` 区分「慢」与「崩」。验证：假服务分别返回 进行中→完成 / 一直进行中 / 连接断开 三种，断言三类错误文案
- [x] 2.9 实现 `fetch_output()`：从 `outputs` 里取图片条目、`GET /view` 取二进制、用 PIL 校验可解析且宽高 > 0。验证：假服务返回 正常 PNG / 空字节 / 非图片 三种，第三种返回错误
- [x] 2.10 实现 `free_cache()` 与临时输入图清理（`finally` 里删，成功失败都删）。验证：单测断言失败路径同样发出删除调用

## 3. 落盘与索引（`datasets.py`）

- [x] 3.1 新增 `replace_image(root, stem, new_bytes, new_ext=None)`：替换前算旧 md5 → 旧图移入 `<root>/original/`（同名时按 `_<时间戳>` 避让）→ 新内容写 `.tmp` 再 `os.replace`。验证：`test_datasets.py` 断言成功后 `original/` 有原图、根目录只剩一个图片文件
- [x] 3.2 索引改写按**旧 md5** 定位该行，原地改 md5 列与 ext 列；找不到就跳过、绝不追加。验证：构造含 `post_id` 的 `index.tsv`，断言替换后行数不变、该行 `post_id` 不变、md5 与 ext 已更新
- [x] 3.3 扩展名变化时把旧扩展名文件一并移出根目录（不留 `.jpg` + `.png` 两份）。验证：jpg 换 png 后 `os.listdir(root)` 里该 stem 只出现一次
- [x] 3.4 无 `index.tsv` 时不创建。验证：断言替换后目录内无 `index.tsv`
- [x] 3.5 写新内容失败时保持原图可用、不留半截临时文件。验证：打桩让写临时文件抛错，断言原图 md5 未变、目录无 `.tmp` 残留

## 4. 后端接口（`routes.py`）

- [x] 4.1 配置项 `comfy_base_url`（默认 `http://127.0.0.1:8188`）与 `comfy_wash_template`（默认空）纳入 `GET/POST /api/config`，按「字段出现才改」的既有语义。验证：`test_routes.py` 断言单独提交该字段不动 root 与其他项
- [x] 4.2 `POST /api/wash/run`：`_writable_root` 校验 → 未保存草稿检查 → 队列忙拒 409 → `_recaption_lock` 串行 → 卸载本地翻译 → 起线程跑客户端 → 产物写 `runtime/wash_staging/<token>.png` → 返回 token、预览 URL、原图与结果宽高。验证：打桩客户端，断言返回体字段齐全且暂存文件存在
- [x] 4.3 `GET /api/wash/preview?token=`：只接受 `^[0-9a-f]{32}$`，从暂存读流返回图片。验证：合法 token 返回 image/*，非法 token 返回 400 且不触碰磁盘
- [x] 4.4 `POST /api/wash/apply`：token → 校验存在 → 调 `datasets.replace_image()` → `reviewed.set_marked(root, stem, False)` → 返回 `{old_md5,new_md5,archived,index}`；成功后删暂存。验证：断言审阅标记被清除、暂存消失、索引结果透传给前端
- [x] 4.5 `POST /api/wash/discard`：删暂存，幂等。验证：连续两次调用都返回成功，第二次不报文件不存在
- [x] 4.6 暂存清理：`run` 开始时清掉上一批残留；`GET /api/wash/staging`（只读）报告占用。验证：造 3 个残留文件再 run，断言只剩本次一个
- [x] 4.7 三条新路由注册进 `ROUTES` 表。验证：`curl -o /dev/null -w "%{http_code}"` 对 `/caption-editor/api/wash/preview` 返回 400 而非 404（需重启 ComfyUI）

## 5. 前端

- [x] 5.1 工具栏加「工作流加工」按钮与 job 下拉（第一版只有 `去水印（Qwen）`），未配置模板时按钮禁用并给 tooltip。验证：`node --check editor/app-images.js` + 前端测试断言按钮在 `comfy_wash_template` 为空时 `disabled`
- [x] 5.2 触发后按钮禁用并显示「加工中…」，失败按错误类型 toast（连不上 / 队列忙 / 超时 / 服务崩 / 产物坏）。验证：前端测试注入假 `api()` 返回值，断言文案分支
- [x] 5.3 结果弹窗：左原图右结果（用预览 URL），显示两侧尺寸，尺寸变化时标提示；`替换原图` / `放弃` 两个按钮。验证：前端测试断言弹窗 DOM 结构含两个 img 与两个按钮；图片 URL 用 `textContent`/`src` 赋值均非 innerHTML 拼接
- [x] 5.4 「替换原图」后刷新当前图与清单、同步审阅状态、把 `index` 结果在状态栏提示；「放弃」调 discard。验证：前端测试断言调用了 `/wash/apply` 与 `/wash/discard` 各自的接口路径
- [x] 5.5 未保存草稿时点加工：先按既有未保存保护语义拦一次，不静默丢弃。验证：前端测试断言 `state.unsaved` 为真时不发请求

## 6. 测试与文档

- [x] 6.1 新增 `tests/test_comfy_client.py`：本地假 HTTP 服务（`aiohttp.web` 或 `http.server`）覆盖上传/提交/轮询/取图全链路，不发外网、不起真 ComfyUI。验证：单测全绿且未产生任何真实模型调用
- [x] 6.2 `tests/test_routes.py` 补洗图接口：客户端整段打桩，断言各错误分支的状态码与文案；确认 `_recaption_lock` 冲突返回 409
- [x] 6.3 `tests/test_editor_frontend.js` 补洗图弹窗渲染与按钮状态
- [x] 6.4 `AGENTS.md` 补一节「调用本机 ComfyUI 工作流」：只认 API 格式及原因、槽位按 class_type、暂存与确认两段式、`replace_image` 与 `sync_index` 的语义差异、`original/` 目录、改 `routes.py` 需重启
- [x] 6.5 `README.md` 用户侧补一段：怎么 `Export (API)`、模板放哪、8 GB 卡上单张约 60–70 s、原图归档在 `original/`
- [x] 6.6 全部测试绿：`.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/run_all.py` + `node tests/check_globals.js` + `for f in editor/*.js; do node --check "$f"; done`

## 7. 真机验证（需重启 ComfyUI）

- [x] 7.1 重启后 `curl` 三条新路由不是 404
- [x] 7.2 在真实数据集上对一张图跑完整流程：预览尺寸正确、确认后根目录只剩一个图片文件、`original/` 有原图、`index.tsv` 该行 md5 与 ext 已更新且 `post_id` 未变、审阅标记被清除
- [x] 7.3 队列忙时在画布上跑一个任务再点加工 → 返回 409 且界面提示队列正忙
- [ ] 7.4 本地翻译已加载时点加工 → 先卸载、加工完成、界面提示已卸载；随后翻译能自动重载
- [x] 7.5 清理验证过程中在真实数据集里产生的所有临时产物（`.png` / `.txt.bak` / `.caption_history/` / 暂存）

## Workflow follow-up

- 归档：`openspec archive comfy-image-wash -y`，确认 3 个能力的 delta 已并入 `openspec/specs/`
- 归档后 `dev` 上提交并跑一遍 `git status --short` 确认干净
