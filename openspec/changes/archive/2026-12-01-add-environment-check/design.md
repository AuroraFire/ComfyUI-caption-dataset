# Design

## Context

见 `proposal.md - Why`。这里只记当前状态里约束了方案的事实。

三处「本地大文件」依赖，各自的路径知识现状并不一致：

| 依赖 | 路径从哪来 | 现状 |
|---|---|---|
| 本地翻译模型 | `editor_config.json` 的 `localmt_model`，缺省回退 `routes.DEFAULT_LOCALMT_MODEL` | 只有 `routes._localmt_model()` 一处推导 |
| 重新描述 ToriiGate + mmproj | `recaption.py:_caption_local()` 内联：先看 `RECAPTION_MODEL` / `RECAPTION_MMPROJ` 环境变量，否则 `_models_dir()` 下的两个约定文件名 | **路径知识藏在推理函数体里**，没有对外可复用的函数 |
| 工作流模板 | `editor_config.json` 的 `comfy_wash_template`，空串 = `comfy_client.BUILTIN_TEMPLATE` | `routes._comfy_wash_template()` + `comfy_client.load_template()` 已有完整校验 |

`comfy_client.load_template()` 已经把模板的三类错误都判全了（不存在 / 不是 API 格式 / 缺 class_type）、`resolve_slots()` 判了槽位唯一性，错误文案是给人看的。**检查工作流模板不需要新逻辑**，只需要把它的异常接住并翻译成结论结构。

其余两条约束来自 AGENTS.md：

- §5.4 路径安全：新增接口一律只从配置推导路径，不接受请求参数。
- §5.23 ②：`editor_config.json` 被设置弹窗整份读写，敏感值不进去（本能力不涉及凭据）。

## Goals / Non-Goals

**Goals**

- 检查逻辑与 HTTP 层、渲染层分离，能脱离 aiohttp 单测。
- 每一项检查是独立可失败的：一项抛异常不能带倒整份结果。
- 结论结构稳定，前端不需要知道任何检查细节（不判断"这个 id 该不该报错"）。

**Non-Goals**

- 不做自动修复、不做模型下载指引以外的一切副作用。
- 不检查 Python 依赖与外部服务连通（见 proposal 的范围外）。
- 不缓存检查结果：每次请求现算。单次成本是十几次 `stat` 加两次小文件读，没有缓存的价值。

## Decisions

### 1. 新增 `envcheck.py`，而不是把逻辑塞进 `routes.py`

`routes.py` 已经 2240 行，且它的职责是「路径安全 + HTTP 编排」。检查逻辑是纯函数式的（给定配置 → 结论列表），放进去会让它继续膨胀，也让单测必须绕过 aiohttp。

`envcheck.py` 与 `comfy_client.py` 同级放包根（AGENTS.md §2 的既定分层：实现模块留在包根），依赖方向是
`routes → envcheck → {comfy_client, recaption}`，`envcheck` 不 import `routes`。

接口面很小：

```python
def run_check(cfg: dict, *, runtime_dir: str, plugin_dir: str) -> dict
```

返回 `{"groups": [...], "summary": {...}}`。**不抛异常**——每一项自带 try/except，异常变成该项的失败结论。

### 2. 结论结构：条目是数据，不是文案拼接

```python
{
  "id": "localmt_model",           # 稳定标识，前端只用来做 key
  "name": "本地翻译模型",
  "group": "models",               # models | workflows
  "status": "ok" | "warn" | "fail" | "unused",
  "detail": "5.1 GB",              # 一句话结论，已本地化
  "path": "D:\\llama\\...",        # 被检查的实际路径；内置模板也能给
  "fix": "……",                     # 仅 warn/fail 有，怎么修
}
```

配 `summary: {"ok": 3, "warn": 1, "fail": 1, "unused": 2, "total": 7, "healthy": false}`。

**为什么状态分四档而不是三档**：`unused` 是必须的一档。用户当前用百度翻译，本机没装 5 GB 的 GGUF —— 这不是错误，报红会让人以为环境坏了（AGENTS.md §5.22「未审不要染红」是同一个判断）。而一旦把引擎切到本地，同一条检查立刻变成 `fail`，这个转变本身就有信息量。

**为什么 `fix` 与 `detail` 分开**：通过项不该有 "怎么修"，失败项不该只有 "没找到"。混成一个字段会导致要么所有项都啰嗦、要么失败项说不清。

### 3. 复用 `comfy_client.load_template()` 与 `resolve_slots()`，不写第二份模板校验

模板校验有四类错误、每类文案都经过真机验证（AGENTS.md §5.24 ②③）。检查里重写一份必然漂移。

做法：调用现成函数，把 `ComfyError` 的 message 原样放进 `fix`（它本来就是给人看的），`detail` 用一句短结论。**这也是"检查与实际执行走同一条代码路径"的保证**——检查通过但运行时失败会非常难查。

同理，模型文件的 GGUF 魔数判断写成 `envcheck._gguf_ok(path)`，**仅供检查使用**，不试图让 `llama_cpp` 复用它（加载时自然会校验，重复校验没有收益）。

### 4. 把模型路径推导从 `recaption.py` 抽出来

现状 `_caption_local()` 里内联了「环境变量优先，否则 `models/LLM/` 下两个约定名」。检查需要同一份知识，否则会出现「检查说文件在、推理说找不到」。

抽成 `recaption.model_paths() -> tuple[str, str]`（返回 `(model, mmproj)`），`_caption_local()` 改为调它。**行为不变**：环境变量优先的规则原样保留。

考虑过的替代：让 `envcheck` 自己拼这两个路径。否决理由就是上面那句——两份推导迟早不同步，而症状是「检查通过、功能报错」，最难查的一类。

### 5. 检查接口是 `GET`，无参数，返回 JSON

`GET /caption-editor/api/env/check`。

- 不用 `POST`：纯查询，无 body。AGENTS.md §6.2.2 的教训是「GET 不能带 body」，反过来也适用——没有 body 就用 GET。
- 不接受 `root` 参数：本能力与数据集无关。`localmt_model` 与 `comfy_wash_template` 都从配置现读，改了配置再查就跟着变。
- 不做 `_writable_root` 校验：不写盘，也不读数据集。

### 6. 前端独立一个文件 `editor/app-env.js`

面板渲染 + 「重新检查」按钮，约 100 行。放进 `app-core.js`（已 1811 行）不合适。

新文件要同步登记到 `tests/script_order.js` 的 `SCRIPTS`（它是加载顺序的单一真相源，`check_globals.js` 会核对 `index.html`）。位置放在 `app-images.js` 之后、`app-core.js` 之前——它不依赖其它 app-* 的功能函数，只依赖 `core.js` 与 `app-core.js` 里的 `api()`；函数声明有 hoisting，实际调用发生在事件回调里。

设置弹窗打开时的快照机制（`settingsSnapshot`）**不纳入**检查结果：检查不修改任何可保存字段，纳入会让「打开设置立刻关窗」误报有改动。检查属于 `applied` 一类里也不合适——它没有"生效"概念。结论：**完全不参与 `settingsDirtyFields`**。

### 7. 打开面板才检查，不在弹窗打开时无条件跑

`selectSettingsTab('status')` 第一次进入时触发一次检查，之后靠「重新检查」手动刷新。理由：检查涉及十几次磁盘 `stat`，如果数据集在外置盘上、或 `models/` 在机械盘上，每次打开设置都跑一遍会让弹窗有可感知的迟滞（AGENTS.md §5.15「不做启动自动清理」是同一条理由）。

左栏「环境检查」项的角标点沿用既有 `.settings-nav-dot`：有问题时显示（黄色），全绿时隐藏。**不复用 `navDotEngine`**——那是「已生效」的绿点语义，混用会让颜色含义失真。

### 8. 汇总口径：`unused` 不计入 `total` 的问题数，但计入"检查过几项"

`summary.healthy = (fail == 0 and warn == 0)`。`unused` 既不算问题也不算通过——单独一档显示，比如「已跳过 2 项（当前未启用）」。

## Risks / Trade-offs

- **[体积阈值会误报]** 我按「该模型的常见发布体积」取一个宽松下限（例如 MT3 报出 4 GB 以上算正常），不同量化档会落在阈值附近。→ 阈值取得宽松、且体积问题只报 `warn` 不报 `fail`；文件头才是硬判据。阈值集中成一个常量字典，将来按实际遇到的文件调整。
- **[`recaption.py` 的抽取可能影响子进程]** 它是 `python -I` 子进程、且 `_caption_local` 只在真加载模型时走。→ 抽取后行为逐行对照，并在 `test_recaption.py` 里断言 `model_paths()` 在环境变量与默认两种情况下的返回值；子进程路径本身已有 dry-run 测试覆盖。
- **[大文件 `stat` 在外置盘上可能慢]** → 只 `stat` 不读全文件；读文件头只读前 4 字节。若某文件在慢盘上，一次检查多花几十毫秒，可接受。
- **[检查通过 ≠ 一定能跑]** 文件完整、模板合法，仍可能因显存不足或模型不兼容而失败。→ 面板文案只说「文件就位」，不承诺"功能可用"；`detail` 里用「已找到」而不是「可用」。
- **[新 JS 文件漏登记]** → `check_globals.js` 会比对 `index.html` 与 `script_order.js`，漏了立刻失败；这是既有防线，不需要新机制。

## Migration Plan

纯新增，无数据迁移。

1. 后端先行（`envcheck.py` + `recaption.model_paths()` + 路由 + 测试），此时 curl 能验。
2. 前端随后（`app-env.js` + `index.html` + `script_order.js`），`node tests/check_globals.js` 与前端测试必须过。
3. 改了 `routes.py`，需要重启 ComfyUI 才生效（AGENTS.md §3.2）——验收时明确提醒。

回滚：三个文件删掉、两处登记撤掉即可，没有持久化状态。

## Open Questions

- 是否需要把「Python 依赖包」补成第二个检查分组？本次按用户选择不做；接口结构（`group` 字段、逐项独立失败）已经留好位置，加一类只是多一个 group。
