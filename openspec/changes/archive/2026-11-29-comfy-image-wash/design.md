# Design: 调用本机 ComfyUI 工作流加工当前图

## Context

动机见 `proposal.md` — Why。这里只记实现前需要知道的现状与约束。

**本机已有的两件现成资产，直接决定方案写法：**

1. `user/default/workflows/Qwen/Qwen洗图9步.json` —— 用户实测选定的洗图工作流
   （**UI 格式**，需要一次 `Export (API)`）。实测结论写在它自己的 MarkdownNote 里：
   相比 8 步多一档 `0.150000` 低噪精修，3 个 seed 上锐度一致提升 7–12%，耗时只多 4 s。
2. `D:\Comfy-Desktop\scripts\lora-dataset\wash_batch.py`（22 KB）—— 2026-11 写的批量驱动。
   **本次不沿用它、也不维护它**，只当作踩坑记录来读：它踩过的协议细节（改名避让、
   轮询、探活、显存清理、产物校验）都是这次要面对的同一批问题，读它比重新踩便宜。

**`wash_api.json` 为什么不用。** 同目录下那份现成的 API 格式文件是**8 步版**，
且文本编码器（`qwen3vl_8b_int8_convrot`）与注意力缓存 dtype（`default`）都是
9 步版之前的状态。用它等于绕过用户的实测结论，锐度反而低 7–12%。
两个文本编码器在 `ComfyUI-Shared/models/text_encoders/Qwen/` 下都装着，
切哪个都不缺文件，所以这不是可行性问题，是选哪个的问题——结论是 9 步。

**编辑器与服务端的关系**：`routes.py` 跑在 ComfyUI 自己的 aiohttp 上，与 ComfyUI
属于同一进程。这带来一个陷阱——**不能用 `folder_paths` 直接拿 ComfyUI 的
input/output 目录**（`folder_paths.get_input_directory()` 就在手边），
因为那会让 `comfy_client.py` 依赖 ComfyUI 模块，将来搬去独立宿主时整段要重写。
**一律通过 HTTP 接口访问**，与外部客户端走完全一样的路径。

**已确认的实测约束**（来自 `wash_batch.py` 的注释，2026-11 用户实测）：

| 事实 | 数值/说明 |
|---|---|
| 单张去水印耗时 | 60–70 s（8 GB 卡，resolution=1024，9 步，输出约 1 MP） |
| 跨任务显存泄漏 | 每 2 张调一次 `/free` 才安全 |
| 输入图大小不影响耗时 | 节点内部总会把参考图缩到 resolution²，先降采样纯属浪费 |
| `resolution=0` | 输出 = 原图尺寸，8 GB 必爆 |

## Goals / Non-Goals

**Goals:**

- 协议逻辑集中在一个模块里，不用 ComfyUI 的任何 Python 符号。
- 失败的每一种形态都有能让人自己动手的说明（连不上 / 格式错 / 槽位歧义 /
  队列忙 / 超时 / 服务崩了 / 没产物 / 产物坏）。
- 编辑器的既有不变量一条不破：路径三层防线、写操作白名单、`index.tsv` 不自动创建、
  审阅标记不染红、`.txt` 不受影响。
- 测试全程打桩，一次真实推理都不发。

**Non-Goals:**

- 不做 UI→API 转换（`Export (API)` 是用户的一次性手工动作，见 Decisions ①）。
- 不做批量、不做作业队列、不做进度百分比（第一版是「点一次等一张」）。
  批量**不是延后的路线图项**：本机 8 GB 卡单张 60–70 s，连跑必爆显存，
  这条需求在硬件上不成立，不预留作业队列的位置。
- 不做工作流可视化编辑或参数面板（模板是用户自己维护的 json 文件）。
- 不引入新的 Python 依赖。
- 不在这一版解耦 ComfyUI 宿主（`IMAGE_EXTS` / `register()` 保持原样）。

## Decisions

### ① 只认 API 格式，转换交给用户手工做一次

`POST /prompt` 要的是 API 格式；`user/default/workflows/` 下 26 个工作流**全部**
是 UI 格式（实测 `UI=26 API=0`）。

**否决自己实现 `graphToPrompt`**：它要处理 links / reroute / bypass / mute /
primitive 节点 / widget→input 映射 / subgraph 展开，且需要先拉 `/object_info`
拿到每个节点的输入定义。ComfyUI 前端自己都在反复改这块，跟着实现等于把
「ComfyUI 升级不连坐」这条设计目标主动放弃。

**代价**：每个要用的工作流用户得在前端 `Workflow → Export (API)` 存一份。
这是一次性、可见、不会腐烂的成本，且导出的 json 是纯数据，能进版本库。

### ② 槽位按 `class_type` 定位，不写死 node id
沿用 `wash_batch.find_node()` 的做法。理由不是「更优雅」，而是**用户重存一次工作流
就会让 node id 变**（UI 删一个节点再加回来，id 就跳到 `last_node_id+1`）。
写死 id 的 manifest 会在用户下次编辑工作流时静默指错节点。

槽位定义（第一版，硬编码在 `comfy_client.py` 里，不做成配置）：

| 槽位 | 找什么 |
|---|---|
| 输入图 | `class_type == "LoadImage"` |
| 输出 | 依次试 `SaveImageAdvanced` / `SaveImage`，取第一个找到的 |
| 种子（可选） | `RandomNoise`，找到才设 |

**同一类型出现多个 → 拒绝执行**，错误里列出候选 id。`wash_batch` 的做法是
「取第一个找到的」（`find_node` 遇到就 return），本机会直接错；但静默选错节点
在别人的工作流上表现为「跑出来完全不是想要的东西」，比报错难查得多。

### ③ 提交前按依赖裁剪，只留保存链

用户 `Export (API)` 出来的 json 会带上画布上的一切：`Image Comparer (rgthree)`、
`MarkdownNote`、`PreviewAny` 等。实测 `Qwen洗图9步.json` 里就有对比器与便签两个。

**剔除，不是提交全部**，理由是两条叠加：

1. `Image Comparer (rgthree)` 来自 rgthree 插件。本机装了，别人的机器不一定装。
   带着它提交会在 `validate_prompt` 阶段报「节点类型不存在」——而它对结果零贡献。
2. 用户的模板是画布存档导出的，天然会攒下调试用的便签和预览节点。要求用户
   「导出前先把画布清干净」是把我们的实现约束转嫁成使用约束。

算法按依赖求闭包，不按类型名单：

```
1. 找保存节点（SaveImageAdvanced / SaveImage）→ 根集合
2. BFS：对每个节点，扫 inputs 里所有形如 [ "id", slot ] 的值，
   把 id 加进集合继续展开
3. 得到的就是「保存链闭包」；不在其中的节点丢弃
```

**必须扫 `inputs` 的全部值，不能只看已知字段名**——连接值的形式是
`["2", 0]`，出现在 `clip`、`model`、`positive`、`samples`、`images.image_1`、
`format`(否) 等任何字段上，字段名随节点实现变化。判据是「值是长度 2 的列表、
第 0 项是字符串且能在节点表里找到」，这一条同时覆盖条件判断与误判防护。

**裁剪不碰输入图节点**：`LoadImage` 在保存链上游（`images.image_1` 指向它），
闭包天然包含它。规格里那条「裁剪 MUST NOT 删掉输入图节点」是防回归断言，
不是需要额外逻辑。

**只裁内存副本**，不回写模板文件——用户下次在画布上改这份视图时，不该发现
自己的工作流被编辑器偷偷改瘦了。

### ④ 内置 9 步模板，不与 `wash_api.json` 共用

内置模板放在 `data/workflows/qwen_wash_9step.api.json`（`data/` 已是只读资源目录，
`*.csv` 有 gitattributes 保护，加 json 不影响）。

内容 = 用户在 `Qwen洗图9步.json` 上 `Export (API)` 的产物，保留：

| 参数 | 值 | 为什么是这个 |
|---|---|---|
| Sigma | 10 个数（9 步） | 用户实测：锐度 +7–12%，耗时 +4 s |
| CLIPLoader | `qwen3vl_8b_nvfp4` | 9 步版的选择 |
| QwenImage21Cache dtype | `int8` | 省一半显存，精度基本无损（9 步版的选择） |
| resolution | `1024` | 8 GB 卡的安全档位 |

**不复制 `wash_api.json`**：它是 8 步 + `int8_convrot` + `default`，与实测结论相反。
那个文件与 `scripts/lora-dataset/wash_batch.py` 属于**批量那条路**，本能力既不引用
也不改动它——两条路互不干扰。

配置项 `comfy_wash_template` 为空 = 用内置模板；非空 = 用用户指定的，
**文件缺失时报错而不是静默回退**（见规格）。

### ⑤ 不走本地路径共享，走 `/upload/image`

三条路可选：

| 做法 | 为什么弃/取 |
|---|---|
| 把图 `copy2` 到 ComfyUI 的 `input/` 目录 | 需要知道那个目录在哪 → 要 `folder_paths` → 破坏解耦目标 |
| 用 `WAS_Load_Image_Batch`（接受任意绝对路径 `STRING`） | 本机装了 WAS，但不在 stock 里。作为分发默认会让别人装了就报「节点不存在」 |
| **`POST /upload/image` + `/view`** | ✅ 只用公开接口，与外部客户端同一条路，将来换宿主不用改 |

`upload/image` 在 `overwrite` 缺省时**会**改名避让同名（`name (1).jpg`），
所以用带前缀的 `_caption_wash_<stem><ext>`、显式传 `overwrite=true` 使同名覆盖，
并解析响应里的 `name` 字段拿实际文件名，不假设原名。

### ⑥ 输入图与产物都走 ComfyUI 的 temp 目录

**实现时才发现的硬事实（2026-11-29 实测）：ComfyUI 没有删除 input/output 文件的
公开接口。**

| 探到的端点 | 实际行为 |
|---|---|
| `DELETE /api/assets/{id}` | 返回 204，但**文件仍在磁盘上**——只删数据库引用（`app/assets/services/asset_management.py:199` 的 `delete_asset_reference`） |
| `DELETE /userdata/{file}` | 删的是 `user/` 目录里的文件，不是 input/output |
| 其他 | 全仓库 `@ROUTES.delete` 只有上面两个 |

所以「本次结束就删临时文件」这条按字面做不到。绕开它的办法有两个坑：
直接 `os.remove` 需要 `folder_paths` 的目录路径 → 破坏「客户端不依赖 ComfyUI 模块」；
留着不管则 input/output 会越积越多。

**采用的解：全部走 temp 目录，让 ComfyUI 自己在启动时回收。**

两条实测验证过的事实支撑它：

1. `folder_paths.annotated_filepath()` 认 `"<name> [temp]"` 后缀，`LoadImage` 会去
   temp 目录找文件。实测上传到 `type=temp` + 提交 `image: "_x.png [temp]"` →
   校验通过、执行成功。
2. `app/assets/lifecycle.py:86` 的 `cleanup_temp_filesystem()` 在启动时
   `shutil.rmtree` 整个 temp 目录。

具体做法：

- **输入图**：`POST /upload/image` 带 `type=temp`，提交时 `image` 写成
  `"<name> [temp]"`。
- **产物**：提交前把模板里的 `SaveImageAdvanced` 换成 `PreviewImage`。
  实测 `PreviewImage` 的输出是 `type: "temp"`、文件名 `ComfyUI_temp_xxx`，
  形状与保存节点一致（`outputs.<id>.images[0]`），`fetch_output` 不用改。
  **这一步仍然不需要知道目录在哪**——只是换个节点类型。

**代价**：中间文件在本次操作结束后**仍然存在**，要等 ComfyUI 重新启动才被清掉。
所以规格里那条写成了「落在临时目录、由服务回收」，而不是「本次结束就删」。
在这台机器上重启是常事，残留量也可控（每次一两张）；换成每天只开一次的用法会
攒到十几张，但仍在 temp 里，不影响数据集、不影响训练。

**为什么不保留 `SaveImageAdvanced`**：它会写 `output/`，而 output 没有任何回收机制
（除了用户手动清），比 input 更糟。

### ⑦ 结果暂存到 `runtime/`，确认后才落盘

推理要 60–70 s，用户看完预览才决定要不要换图。所以分两步：

```
POST /api/wash/run   → 跑推理，产物写 runtime/wash_staging/<token>.png，返回 token + 预览
POST /api/wash/apply → 拿 token 落盘（替换 + 归档 + 改索引 + 清审阅）
POST /api/wash/discard → 删暂存
```

**为什么不复用 ComfyUI 的 output 目录**：用户随时可能在画布上清空输出或删文件；
暂存在自己的 `runtime/` 下，生命周期可自己管（下次 run / 显式清理时清空）。

**为什么不用内存暂存**：一张 1 MP PNG 约 1–3 MB，本身不大，但 ComfyUI 重启会清空
内存、浏览器也可能跨请求不连续；落盘最省心，且预览接口可以直接从文件读流。

`token` 用 `secrets.token_hex(16)`，接口只接受匹配 `^[0-9a-f]{32}$` 的，
避免任何路径成分。

### ⑧ 队列忙就拒绝，不等

`wash_batch` 的 `wait_idle()` 会等到 600 s。**编辑器里不能这样**：用户可能在画布上
跑着整批生成，界面会显示「点了没反应」，而正确的反馈是「ComfyUI 正忙」。

判据用 `GET /queue`：`queue_running` 与 `queue_pending` 都为空才提交。

### ⑨ 复用 `_recaption_lock` 而不新建一把锁

`_recaption_lock` 管的是「同一时刻只有一个吃满显存的本地推理」。去水印在
ComfyUI 里跑、ToriiGate 在自己的子进程里跑，两者争的是**同一块显卡**（8 GB）。
把它们放进同一把锁是正确语义，也顺带让「并发重写 + 并发洗图」变成明确的 409。

代价：`/api/recaption` 与 `/api/wash/run` 互相阻塞。这是有意的——它们本来就不能同时跑。

### ⑩ 超时后要探活，区分「慢」与「崩了」

沿用 `wash_batch` 的 `server_alive()` + `vram_info()`（`GET /system_stats`）。
两者给出的提示完全不同：

- 服务还活着 → 「超过 300 s，去画布看看是不是卡在某个节点」
- 服务不响应 → 「ComfyUI 可能已崩溃（常见原因是显存不足），需重启」

### ⑪ `replace_image()` 放在 `datasets.py`，索引按旧 md5 改写

**这是本次唯一会改既有契约的地方。** 现成的 `sync_index()` 语义是
「现算 md5 → 找不到就追加一行」，对「内容变了但文件名没变」这个场景是错的：
旧 md5 的行永远匹配不上，新 md5 追加 → 同编号两行。

新函数 `replace_image(root, stem, new_bytes, new_ext=None)`：

```
1. 现算旧 md5（在替换前）
2. 旧图 shutil.move → <root>/original/<原文件名>
3. 新内容写 <root>/<stem>.<ext>.tmp → os.replace 到位
4. 索引：按旧 md5 找行；找到就原地改 md5 列 + ext 列；
   找不到就跳过（不追加，不猜）
5. 返回 {old_md5, new_md5, archived, index}
```

第 4 步与 `sync_index()` 有意不同：**宁可少改索引，也不追加**。已经存在的那一行
带着用户的 `post_id`，追加等于把它变成孤儿。

`original/` 下的归档若已同名，按 `<stem>_<时间戳>.<ext>` 避让，不覆盖上次的归档。

### ⑫ 预览图由服务端从暂存读出，不经 ComfyUI

`POST /api/wash/run` 的响应里带 `preview_url: /api/wash/preview?token=...`，
该接口读 `runtime/wash_staging/<token>.png` 直接流回。**不返回 ComfyUI 的
`/view?...` 地址**——那个地址的产物可能已经被清掉，而且它指向的是「另一个服务」，
前端不该知道第二个服务的存在。

### ⑬ 前端形态：一个按钮 + 一个结果弹窗

工具栏放 `工作流加工`（下拉两档：`去水印（Qwen）` 和将来的槽位），点一下开始，
按钮变「加工中…」并禁用。完成后弹 Bootstrap 模态：左原图右结果，两个按钮
`替换原图` / `放弃`。

**不用 `window.prompt` / `window.open`**（§6.6）。**确认框用模态而非 `confirm`**：
这是唯一需要给人看清楚画面的操作，浏览器 `confirm` 看不到图。

## Risks / Trade-offs

- **60–70 s 的单请求会占住 aiohttp worker** → 用 `asyncio.to_thread` 跑阻塞的
  httpx 调用（与 `api_recaption` 同法）。前端不会超时，但用户看到的是「加工中…」
  没有百分比。第一版接受：加进度需要 WebSocket 订阅 ComfyUI 的 `ws` 通道，
  那条路的复杂度远超收益。
- **`resolution=1024` 意味着输出的尺寸与原图不同**（约 1 MP）→ 数据集里混入
  不同尺寸的图。这是 Qwen 洗图的固有行为，不是这次引入的。结果弹窗里显示
  「原图 WxH → 结果 WxH」，尺寸变了就标一行提示，让人自己决定。
- **`index.tsv` 的 `ext` 列会从 `jpg` 变 `png`** → 下游 `index.py` 之类的脚本
  若按 ext 过滤会漏。已在规格里写明要同步改，但无法保证用户的其他脚本。
- **归档目录 `original/` 在数据集根下** → `_pair()` 用 `os.listdir` 只看文件、
  不进子目录（`routes.py:281`），所以清单不会多出条目。但训练脚本若用
  `**/*.jpg` 递归扫就会扫到原图。第一版接受：`wash_batch` 一直如此，
  用户已习惯；写进 README 提示。
- **同一类型多节点时报错** → 用户手上的复杂工作流可能真有两个 `LoadImage`
  （参考图 + 蒙版）。这是**有意的拒绝**：此时没有可靠办法知道哪个是「要加工的那张」，
  报错让人自己删掉或另存一份专用模板。
- **改 `routes.py` 必须重启 ComfyUI 才能验证**（§3.2）。
- **首次使用必须手工 `Export (API)`** → 体验上有个坎。用错误文案补：检测到 UI
  格式时直接告诉用户点哪个菜单。**内置模板让去水印这条免掉这个坎**，只有用户
  想换自己的工作流时才需要导一次。
- **裁剪按「值是 `[id, slot]` 列表」判断连接** → 如果某个节点的输入是用户自己填的
  两元素列表（字符串 + 数字），会被误判成连接、把不存在的 id 拉进集合。防护：
  加进集合前要求该 id 在节点表里存在，不存在就当普通值忽略。回归测试里放一个
  这样的字段。
- **裁剪掉展示节点后，ComfyUI 端不再产出对比器结果** → 有意为之：编辑器的弹窗
  已经承担了对比（左原图右结果），ComfyUI 那份产物只在画布上才有意义。

## Migration Plan

无需迁移。新配置项 `comfy_base_url`（默认 `http://127.0.0.1:8188`）与
`comfy_wash_template`（默认空）都是**可选**的。

`comfy_wash_template` 为空时使用**内置的 9 步模板**，所以去水印开箱可用；
其余功能完全不受影响。

回滚：删掉 `comfy_client.py` 与三个路由即可，`datasets.py` 的
`replace_image()` 是新增函数，不影响既有路径。

## Open Questions

- 第二个 job（比如「放大」`2倍高清修复_v1`）出现时，槽位定义要不要从硬编码
  变成读同目录的 `.manifest.json`？等真有第二个再定，现在定了也是猜。
- 是否要在设置页给 `comfy_base_url` 一个「测试连接」按钮？第一版不做，
  错误文案里带最终用到的 URL 已经够排查。
