# add-model-setup 设计

## 模块边界

- `model_catalog.py`：纯数据 + 纯函数。持有 5 个预设条目（含文件相对名、字节数、sha256、repo、commit revision、估算/实测显存阈值、说明与许可），按条目 ID 查表返回不可变结构副本。下载目标根目录统一由 `models/LLM` 推导（`model_setup.models_root()`），不读请求路径。
- `model_setup.py`：领域逻辑，不 import `aiohttp`。`DownloadManager` 管一把全局状态锁（同时只跑一个下载任务）、`threading.Event` 取消信号、进度快照与哈希结果缓存（`runtime/model_downloads.json` 记录 `path/size/mtime_ns/sha256/verified_at`）。下载通过 `httpx.Client(follow_redirects=True)` 流式读，写到 `目标.part`；完成校验 size+SHA256 后用 `os.replace` 原子落盘。相似度条目把所有文件先下到 `models/LLM/.WeMM-Embedding-Omni-0.9B.staging-<token>/` 并逐个校验通过，再整体移入 `WeMM-Embedding-Omni-0.9B/`（目录已存在时逐文件原子替换已校验文件），避免半套目录被当成可用。
- 显存安全：下载本身不占显存，因此**不**拿 `_recaption_lock` 当下载锁（下载期间仍可改字幕与 API 翻译）；但若用户勾选「覆盖」替换本地正在加载的 `localmt_model` 文件、或覆盖任务与推理冲突时，路由在启动前检查 `_recaption_lock.locked()` 并先卸载 `_localmt`（只读卸载，不启动新 worker）。
- 相似度独立环境：`similarity_env` 接口用固定参数 `["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", <包内脚本绝对路径>]`（优先 `pwsh` 若存在）起后台子进程，脚本本身已不带 `-Recreate` 就不会删已有环境；stdout/stderr 合并读取仅保留尾部 ≤4 KB 到内存快照供轮询。

## 动态显存预检

- `LocalMT(..., min_free_vram_gb=None)`：显式传入值优先（含 `0` 表示跳过预检），否则回退 `MIN_FREE_VRAM_GB = 5.8`。
- `routes._localmt_min_vram(cfg)`：若 `localmt_min_free_vram_gb` 是合法数值则原样用（0 表示跳过）；否则按当前 `localmt_model` 命中预设返回预设阈值（1.8B → 3.0，7B → 5.8），未命中预设的自定义文件按 `max(2.0, round(size_GiB * 1.25 + 0.8, 1))` 估算，文件不存在时回退 5.8。
- `api_localmt_status` 回传实例实际的 `min_free_vram_gb`（0 归一展示为 `0`，前端显示「已关闭预检」）。

## 重描述路径与 Handler

- `recaption.model_paths(cfg=None)`：逐个优先 `os.environ["RECAPTION_MODEL"] / ["RECAPTION_MMPROJ"]` → `(cfg or {})` 的 `recaption_model_path` / `recaption_mmproj_path` → `models/LLM` 默认文件名。
- `routes._run_recaption_subprocess` 在本地后端通过环境变量 `CAPTION_RECAPTION_MODEL`、`CAPTION_RECAPTION_MMPROJ`、`CAPTION_RECAPTION_CHAT_HANDLER` 把配置传给 `recaption.py -I` 子进程（`recaption.py` 的 `model_paths(cfg=None)` 也读取这组环境变量作为 config 的等价位，不读 `runtime/` 文件）。`recaption_chat_handler="mtmd"` 时实例化 `llama_cpp.llama_chat_format.MTMDChatHandler(clip_model_path=mmproj, verbose=False)`（若该属性不存在则打印明确升级提示并退出 1），默认 `"qwen35"` 沿用 `Qwen35ChatHandler(..., enable_thinking=False)`。

## 前端

- 模型准备面板放在设置左栏「状态」区、环境检查按钮上方，`data-tab="setup"` / `data-panel="setup"`。渲染与交互函数全部写在 `src/editor/app-env.ts`（与 env 面板同一模块，复用 `api()` / `toast()` / DOM `textContent` 原则）。
- 下载进行中每 1.5s 轮询 `GET /setup/status`（仅面板可见且存在活动任务时），离开设置弹窗或任务结束后停止轮询。设置项（自定义路径、阈值、handler、下载源）通过「应用」按钮调 `POST /config` 立即生效，不纳入 `settingsDirtyFields`（面板内明确提示「此处设置点各自按钮后立即保存生效」）。
