---
paths:
  - "tests/**"
  - "/*.py"
  - "editor/**"
  - "src/editor/**"
  - "js/**"
  - "scripts/**"
  - "package.json"
  - "tsconfig.json"
---

# 测试与验证规则

完整测试体系、合并/发布清单与已知环境细节见 [docs/TESTING-RELEASE.md](../../docs/TESTING-RELEASE.md)。

## 必跑命令

在 ComfyUI 根目录执行，Python 必须用 ComfyUI 的 `.venv`（`routes.py` / `nodes.py` 依赖 torch，测试进程加 `-I`）：

```bash
.venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/run_all.py
python custom_nodes/ComfyUI-caption-dataset/tests/run_all.py --fast
node custom_nodes/ComfyUI-caption-dataset/tests/check_globals.js
node custom_nodes/ComfyUI-caption-dataset/tests/test_editor_frontend.js
```

- `run_all.py` 自动发现 `tests/test_*.py`、`test_editor_frontend.js`、`check_globals.js`；失败时打印末尾 25 行，退出码 0/1；跑完清理 `tests/cd_*` 临时目录。`audit_captions.py` 不是测试。
- `--fast` 的跳过判据窄到只认 `ModuleNotFoundError: No module named 'torch'`；不要用宽泛 import 失败当跳过。最终交付以完整测试全绿为准。
- 改 `editor/*.js` 还要逐文件 `node --check`；页面/HTTP 行为改动必须重启 ComfyUI，再用真实浏览器验收（`ego-browser` skill）；`TestClient` 不检查“GET 不能带 body”等浏览器约束。
- 改 `src/editor/*.ts`：`npm run build` 更新 `editor/core.js` 后跑全套；`test_editor_ts.py` 需要本地 `node_modules/typescript`，缺失会失败并提示 `npm ci`（不跳过）。
- 当前 `tests/run_all.py` 的 `COMFY_ROOT` 比实际内层 ComfyUI 根高一层，脚本依赖用 `.venv` 的 Python 启动（或修复该代码问题）；详见 `docs/TESTING-RELEASE.md`。

## 打桩与隔离

- 涉及外部服务的路径必须打桩，并断言假函数调用次数：百度翻译、OpenAI 兼容接口（`openai_client.chat`）、ComfyUI HTTP、语义 Ollama、`send2trash` 等。测试绝不能发真实计费请求。
- `test_routes.py` 把 `routes._favorite_zh` 换成假函数，防止收藏测试真的查词库并调用百度翻译；测试自己的临时配置/缓存要替换 `RUNTIME_DIR`、`CONFIG_FILE` 等模块常量（只换 `RUNTIME_DIR` 不够，`CONFIG_FILE` 是模块级常量）。
- 测试不读真实 `runtime/` 凭据、不写真实用户数据集；临时目录放 `tests/` 下并清理，或使用系统临时目录；`HERE` 是 `tests/`，`PKG` 是包根，源码路径不要写成 `HERE/xxx.py`。
- 写法复用 `check(name, cond, detail)`、中文断言名；每个测试自己 `sys.path.insert` + `importlib` 加载模块，并统一 UTF-8 输出；结束打印 `全部通过` / `all passed` / `检查通过`（`run_all.py` 依赖通过标志）。

## 前端与不变式测试

- 前端测试用 `node:vm` + DOM 打桩按 `tests/script_order.js` 加载全部脚本；`check_globals.js` 检查重复全局声明、加载即报错、`index.html` 顺序与 `script_order.js` 一致。移动/新增函数后至少跑这两个。
- `test_invariants.py` 守：`WEB_DIRECTORY == "./js"`、`js/` 无 bootstrap 且 `editor/vendor/` 有、两份 CSV 为 CRLF 且 `.gitattributes` 含 `*.csv binary`、前端 `w=` 与 `routes.THUMB_WIDTHS_IN_USE` 同步、`PANE_FIXED_WIDTH` 与 CSS 计算值一致、`innerHTML` 赋值全是字面量。
- `test_editor_frontend.js` 用 vm 沙箱，桩 `setTimeout` 默认不执行回调；测 Tag 模式 500ms 防抖等需临时换成立即执行版本，测完恢复。JS 模板字符串里的正则不要写 `\b`/`\s`（会被转义成退格符/字面 s）。设置弹窗 `confirm` 在 IAB 可用，但 Electron 真机仍建议复测。
- 涉及真实信号/前端测试时，失败标记要落在 `run_all.py` 能识别的输出中；新增测试须自动被 `test_*.py` 发现，不维护硬编码清单。
