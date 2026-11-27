# Tasks: 缩略图缓存清理

## 1. 抽出取键函数（不改命名结构）

- [x] 1.1 `routes.py`：把 `_thumb_path` 里算哈希 + 消毒 stem 的部分抽成
      `_thumb_key(root, stem, src, width) -> str`（返回文件名，不含目录）
- [x] 1.2 `_thumb_path` 改为 `os.path.join(_thumb_dir(), _thumb_key(...))`
- [x] 1.3 确认 `_thumb_path` 生成的文件名与改动前**逐字节一致**
      （既有 343 个缓存在改动后仍全部命中）
- [x] 1.4 加常量 `THUMB_WIDTHS_IN_USE = (160, 200)` 并注释「前端改 w= 时同步改这里」

## 2. 可达集合计算

- [x] 2.1 新增 `_reachable_thumbs() -> set[str] | None`：返回可达文件名集合
- [x] 2.2 从 `editor_config.json` 读 `root` + `recent_roots`（复用 `_load_config`）
- [x] 2.3 每个目录：`listdir` 失败 → 整体跳过（不把该目录的缓存判孤儿）
- [x] 2.4 每张图：`stat` 失败 → 把该图所有在用宽度的键都加进集合（保守）
- [x] 2.5 对每张图 × `THUMB_WIDTHS_IN_USE` 调 `_thumb_key` 加入集合

## 3. 两个接口

- [x] 3.1 `GET /api/thumb/cache`：扫描缓存目录，对每个文件判断是否在可达集合里，
      返回 `{files, bytes, reclaimable_files, reclaimable_bytes}`
- [x] 3.2 `POST /api/thumb/cache/clean`：删不可达文件，返回
      `{deleted, freed_bytes, failed}`
- [x] 3.3 单文件 `os.remove` 失败 → `failed += 1` 继续，不中止
- [x] 3.4 两个接口都注册进 `ROUTES`

## 4. 前端

- [x] 4.1 `editor/index.html` 设置弹窗加「缩略图缓存」一行：占用文本 + 清理按钮
- [x] 4.2 `editor/app.js`：打开设置时拉 `GET /api/thumb/cache` 填文本
- [x] 4.3 点清理 → `POST`，显示「已清理 N 个文件，释放 X」并刷新占用
- [x] 4.4 可回收为 0 时按钮禁用或提示「没有可清理的内容」
- [x] 4.5 清理按钮点击后期间禁用，防止连点

## 5. 测试

- [x] 5.1 `test_routes.py`：造「一张图 + 它的缩略图」，再删掉图，
      跑 clean → 该缩略图被删
- [x] 5.2 可达的缩略图不被删
- [x] 5.3 重复 clean 幂等（第二次 deleted == 0）
- [x] 5.4 `GET` 只读不删（调用后文件数不变）
- [x] 5.5 目录不存在时该目录的缓存计入可回收
- [x] 5.6 `_thumb_key` 对同一入参返回与改动前 `_thumb_path` 相同的文件名

## 6. 收尾

- [x] 6.1 `node --check editor/app.js`
- [x] 6.2 九套测试全绿
- [x] 6.3 **重启 ComfyUI** 后真机验证：设置页显示占用 → 点清理 → 数字下降
- [x] 6.4 清理后重新打开数据集，确认缩略图正常显示（可达的没被误删）
- [x] 6.5 `openspec validate add-thumb-cache-gc`
- [x] 6.6 归档 change，spec delta 合并进 `openspec/specs/dataset-browsing/`
- [x] 6.7 AGENTS.md §9「已知未做的事」里，如提到缓存无上限则更新
