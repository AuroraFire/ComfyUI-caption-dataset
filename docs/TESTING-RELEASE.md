# 测试、验证与发布

面向改动者。规则摘要见 [../.claude/rules/testing.md](../.claude/rules/testing.md)。旧版 `docs/RELEASING.md`（写于 2026-11-27、含已过期的测试数量/分支建议/历史重写操作）已由本文档取代。

## 1. 一条命令跑齐

在 ComfyUI 根目录（包含 `custom_nodes` 的那层）执行；必须用 ComfyUI 的 `.venv` Python（`nodes.py` / `routes.py` 依赖 torch），测试进程加 `-I`：

```bash
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/run_all.py
python custom_nodes/ComfyUI-caption-dataset/tests/run_all.py --fast
```

- `run_all.py` 自动发现 `tests/test_*.py`、`test_editor_frontend.js` 和 `check_globals.js`，不维护硬编码清单（文档清单曾漏掉新测试）。统一加 `-X utf8`，汇总耗时，失败打印末尾 25 行，退出码 0/1 可当 CI 门禁，结束清理 `tests/cd_*` 临时目录。
- `--fast` 只把输出中出现 `ModuleNotFoundError: No module named 'torch'` 的测试判为跳过；宽泛 import 失败不会当跳过，写错 import 必须报失败。最终交付仍以完整测试全绿为准。
- 单跑一套：
  ```bash
  .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_routes.py
  node custom_nodes/ComfyUI-caption-dataset/tests/test_editor_frontend.js
  ```
- `tests/audit_captions.py` 没有断言、是诊断工具，`run_all.py` 不收它。
- 已知环境细节：当前 `tests/run_all.py` 的 `COMFY_ROOT = dirname³(PKG)` 比实际内层 ComfyUI 根高一层，`.venv` 实际在包根上两级；`_python()` 找不到 `.venv` 时回退当前 `sys.executable`。所以用 `.venv` 的 Python 启动即可正常工作；若用系统 Python 跑 `--fast`，是否具备非 torch 依赖取决于环境。修复 `COMFY_ROOT` 已记入 [../TODO.md](../TODO.md)，本次文档重构未改源码。

## 2. 测试目录与职责

| 测试 | 覆盖 |
|---|---|
| `test_nodes.py` | 三个节点：自造临时图片，断点续取、保存覆盖不追加、跳过已标注、全部完成短路、字幕目录留空 |
| `test_captionstore.py` | 单字幕存储：路径越界、读写异常分类、首次备份不刷新、历史、`seps` 信封、写失败异常 |
| `test_history.py` | 历史 JSONL、`uid`、备份迁移/新旧位置、损坏行、`scan_overview` 只读 |
| `test_datasets.py` | 文件名消毒/保留名、自动编号、改名计划、`index.tsv` 解析同步重建、增删替换、快照与恢复 |
| `test_reviewed.py` | 审阅标记读写、坏文件降级、写失败抛、删键、`remove_many` |
| `test_imageconvert.py` | Pillow 转换策略：格式、质量、透明、EXIF、ICC、16 位、多帧、无损 |
| `test_editor.py` | 翻译纯逻辑：切句/`seps`、长句切块、缓存、百度签名/错误表、假 client HTTP、译文管理（文件名虽叫 editor，测的是 `translate.py`） |
| `test_localmt.py` | 本地 MT：清洗提示词、缺模型报错、假 worker 协议、空闲/生命周期、缓存共享、显存状态 |
| `test_openai_client.py` | OpenAI 兼容客户端：本地假 HTTP 服务，不走外网；错误不带 Key、URL 归一、超时、响应解析 |
| `test_recaption.py` | 重新描述：清洗链、提示词覆盖、模型路径、API 后端打桩与零请求、`dry-run` |
| `test_comfy_client.py` | 模板校验、槽位歧义、裁剪、上传 temp、PreviewImage、轮询/错误/超时、产物校验、工作流注册表 |
| `test_localedit.py` | 区域校验、mask/标记图渲染、prompt、区域外合成 |
| `test_semantic.py` | 语料文本、中英覆盖、索引指纹/增量/损坏、后台构建/降级、Ollama 打桩 |
| `test_similarity.py` | 索引指纹/增量、分数、单链接分组、venv/模型检查、子进程协议打桩 |
| `test_envcheck.py` | 模型/模板/相似度/语义检查、状态轴与汇总、单检查失败隔离、只读 |
| `test_tagdict.py` | 词库加载、英文/中文检索、别名、热重载 |
| `test_favorites.py` | 收藏夹增删、去重、中文补齐不覆盖 |
| `test_routes.py` | 全部 HTTP 路由契约、路径安全、配置、凭据、翻译/重描述/加工/图片管理/转换/删除/审阅/触发词/语义/相似度/环境检查；外部服务全部打桩 |
| `test_invariants.py` | `WEB_DIRECTORY`/vendor、CSV CRLF+gitattributes、缩略图宽度同步、分隔条常量与 CSS 同步、`innerHTML` 字面量限制 |
| `test_editor_frontend.js` | Node `vm` + DOM 打桩加载全部前端脚本：纯逻辑、交互断言、设置脏检查、拖拽/分隔条、对比/审阅/相似度/语义 UI、XSS 回归 |
| `test_editor_ts.py` | TypeScript 门禁：`tsc --noEmit`、编译到临时目录与 `editor/*.js` 产物字节级比对（正向 + 反向新鲜度）、vm 导出面基线（core 42 函数 + 8 const；app-editor 46 函数 + 12 词法绑定）、产物 `node --check` 与无 import/export 痕迹；缺本地 `node_modules/typescript` 直接失败并提示 `npm ci` |
| `check_globals.js` | 跨文件全局符号：重复声明、加载即报错、`index.html` 与 `script_order.js` 顺序一致 |
| `script_order.js` | 编辑器脚本加载顺序唯一真相源（前端两个测试与 HTML 检查共用） |
| `run_all.py` | 自动发现并跑齐上述测试（自身不是测试） |
| `audit_captions.py` | 字幕诊断工具，无断言，不纳入测试门禁 |

## 3. 测试写法约定

- 每个测试自己 `sys.path.insert` / `importlib` 加载模块，不依赖包安装；`HERE = tests/`，`PKG` = 包根；新增测试照抄这两行，不要把源码路径写成 `HERE/xxx.py`。
- 使用 `check(name, cond, detail)`，中文断言名，失败打印 detail；测试结束打印 `全部通过`、`all passed` 或 `检查通过`（`run_all.py` 依赖通过标记）。
- 临时文件写 `tests/` 下或系统临时目录，结束清理；测试产物（`.txt`/图片/`.caption_bak/`/`.caption_history/`/`.caption_reviewed.json`/`.caption_trash/`/`original/`/`index.tsv` 等）不能留在真实数据集。需要改配置/运行时路径时同时替换 `RUNTIME_DIR`、`CONFIG_FILE` 等模块级常量到临时目录。
- **外部服务与真实计费必须打桩**：`openai_client.chat`、百度翻译、ComfyUI HTTP、Ollama、`send2trash`、文件/进程服务等；假函数要断言调用次数（只断言返回值抓不到绕过打桩真的发了请求）。`test_routes.py` 把 `routes._favorite_zh` 换假函数，防止收藏测试误调用百度翻译；本机 `runtime/baidu_config.json` 有真实密钥，一次误调就是真实计费。
- 测试不读真实 `runtime/` 文件；需要检查环境检查/配置回显时用临时文件替换模块常量，不读真实用户配置/密钥。
- 输出统一 UTF-8（`sys.stdout.reconfigure`），否则 Windows 管道/GBK 下 ✓ 等符号会吞掉结果。

### 前端测试注意

- `test_editor_frontend.js` 用 `node:vm` + 最小 DOM 打桩按 `script_order.js` 加载脚本；顶层只注册监听器，不派发 `DOMContentLoaded`，不起浏览器不发请求。守“改坏立刻发现”，不是覆盖率工具。
- 桩 `setTimeout` 默认不执行回调：测 Tag 模式 500ms 防抖等处要临时替换成立即执行，测完换回。
- 用 `` vm.runInContext(`...`) `` 跑断言时，JS 模板字符串里的正则不要写 `\b`/`\s`（会变成退格/字面 s），用 `String(x).split(' ').includes(c)` 等不含反斜杠的写法。
- 设置弹窗 `confirm` 在 IAB 环境可用（拿到 `type: "confirm"`），但 Electron 真机建议复测；遮罩点击要用真实点击测试并同时看 `hideFired`，不能只看 confirm 次数。
- 改前端：逐文件 `node --check editor/*.js`，再跑 `check_globals.js` 与 `test_editor_frontend.js`。
- 改 `src/editor/*.ts`：在包根 `npm ci`（首次）→ `npm run build` 更新 `editor/*.js` 产物（入库）→ `npm run typecheck` → 跑全套（`test_editor_ts.py` 会比对源与产物）。缺本地 `node_modules/typescript` 时该测试失败并提示 `npm ci`，不静默跳过。
- 已知环境坑：若项目位于 Windows 的 Low 完整性标签目录（如某些安装的 `custom_nodes`），从该目录启动的 `tsc.exe` 会被降为 Low 进程、读不到同目录 `lib.d.ts` 而 panic（`bundled: ... does not exist`）。解决：把 `node_modules` 装到普通目录，在项目根 `mklink /J node_modules <外部目录>`；这种环境下不要在项目根重跑 `npm ci`（npm 会把 junction 换成真实目录，重新踩坑），升级依赖时在外部目录装好后保持 junction 指向它。`node_modules` 本身 gitignore。

## 4. 真实浏览器与环境验证

- `TestClient` 不检查浏览器层面的硬约束（例如 GET/HEAD 不能带 body），HTTP 接口不能只靠它验收；用真实浏览器（`ego-browser` skill）走 UI 流程。已踩过的坑：GET+body 的接口测试全绿、浏览器一打开就报 `Request with GET/HEAD method cannot have body`。
- 改任何 Python/路由后必须重启 ComfyUI（aiohttp 路由 import 时注册，ComfyUI Desktop 不自动重启后端）；没重启/没真机验证就如实说明，不假装验证过。
- 尺寸/布局验证用 `getBoundingClientRect()` + `getComputedStyle()`，不看截图目测；检查 `hidden` 时同时看 computed display 与 `offsetWidth`。
- 服务存活检查：
  ```bash
  curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8188/caption-editor/api/config
  ```
  新路由 404 通常意味着没重启；词库规模 `GET /caption-editor/api/tags/info`。不要再让主文档打印 `runtime/editor_config.json` 的本机路径。
- 不要在本机测试中修改真实用户数据集；造测试文件必须清理。`run_all.py` 只自动清理 `tests/cd_*`，其他临时目录由测试自建自清。

## 5. 开发与提交步骤

1. 读相关源码注释与 `openspec/specs/` 对应能力规格。
2. 行为变化先走 OpenSpec change（见 `AGENTS.md §6`）：`proposal.md` → `specs/<capability>/spec.md` → `design.md` → `tasks.md`，`openspec validate <名字>`，`openspec archive <名字> -y` 归档。修 bug/注释/样式/补测试直接改。
3. 改代码；前端逐文件 `node --check`；改 `src/editor/*.ts` 后 `npm run build` 更新 `editor/*.js`；新增/移动函数检查 `script_order.js`、`index.html`、两个前端测试。
4. 跑 `tests/run_all.py` 完整套件；需要真机验证的提醒用户重启 ComfyUI 并自己用浏览器/curl 验证；清理测试产物。
5. 行为变了同步规格；提交信息中文，先一句结论，再分段写根因与验证；踩过的坑写进 body（`git log` 是第二份文档）。不要提交 `runtime/`、凭据、缓存、`.bak`、`.tmp`。

## 6. 合并到 `main` 检查清单

合并前逐条跑，不要只看“测试绿了”：

```bash
# ① 工作区必须干净
git status --short                     # 空

# ② main 必须是 dev 的严格祖先（否则不能快进）
git log --oneline dev..main            # 空
git merge-base --is-ancestor main dev && echo ok

# ③ 没有敏感/运行时文件被跟踪
git ls-files | grep -Ei 'baidu_config|editor_config|openai_config|translation_cache|thumb_cache|\.bak$|\.tmp$'
# 必须为空

# ④ 密钥文件从未进过历史
git log --all --oneline -- baidu_config.json openai_config.json   # 空

# ⑤ 全部测试全绿
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/run_all.py
```

全部通过后：

```bash
git checkout main
git merge --ff-only dev      # 有分叉会报错，不产生 merge commit
git tag -a vX.Y -m "说明本版包含什么、已知未做项"
git checkout dev             # 最后一步不能省，别停在 main 上继续改
```

- 仓库没有 remote（纯本地）；`--ff-only` 保证合并只是移动指针。若报错，先查清 `main` 上 `dev` 没有的提交，不要用非 fast-forward merge 或 `reset` 硬压。若不小心停在 `main` 提交了新改动，在 `dev` 上 `git merge --ff-only main` 追平，别 reset。
- 打 tag 的注释必须包含**已知未做项**，否则过几个月会误以为功能齐全。新 tag 用 `vX.Y`，Y 在功能收敛时递增，不复用旧名。
- 当前已存在 tag（供 `CHANGELOG.md` 对照）：`working-v1`、`v1.0`、`v1.0.1`、`v1.1`、`v1.2`、`v1.3`。详细里程碑见 [../CHANGELOG.md](../CHANGELOG.md)。
- 本次重构后没有 CI 配置；`run_all.py` 退出码可直接给未来 CI 用。旧 `docs/RELEASING.md` 中关于重写 git 历史、仅用 main 分支、旧测试数量的说明已废弃，不再作为当前流程依据。
- 发布前若要新增 README 截图/AI 参与说明等面向用户内容，属于发布任务单独处理，不混进内部规则文档。
