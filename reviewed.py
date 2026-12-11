"""人工审阅标记的存取。

为什么是独立文件而不是塞进 history：`.caption_history/<stem>.jsonl` 是**内容变更的
事件流**，有 50 条上限、被回滚/diff/版本对比读取。往里塞一条 `kind:"reviewed"`
会挤掉真正的内容历史，还会让时间线出现与内容无关的节点。审阅是**当前状态**，
取消就该消失，而不是追加一条反向记录。

为什么要落盘在数据集里而不是 runtime/：审阅状态是**数据集的属性**。拷走数据集
（或换台机器）时状态应当跟着走；放 runtime/ 就丢了。

    <dataset>/.caption_reviewed.json      {"<stem>": <unix 秒>, ...}

点开头：训练脚本按 `*.txt` / `*.png` 扫不到，数据集根目录交出去也是干净的
（与 `.caption_bak/`、`.caption_history/` 同一个道理，见 AGENTS.md §5.14）。

读写策略有意不对称：
- **读**失败（文件不存在、损坏、不是 dict）一律降级成「全部未审」并返回 `{}`。
  用户的字幕和图片都好好的，凭什么因为一个辅助 JSON 打不开就用不了编辑器。
- **写**失败抛出去。界面显示已审、磁盘上没有，重开就丢——那是静默失败，
  比报错难查得多。
"""

from __future__ import annotations

import json
import os
import tempfile
import time

FILENAME = ".caption_reviewed.json"


def path(root: str) -> str:
    return os.path.join(os.path.abspath(root), FILENAME)


def _safe_stem(stem: str) -> str:
    """只做 basename + 去首尾空白。保留名/非法字符交给调用方的目录枚举兜住——
    这里拿到的 stem 来自 `_pair()` 的 listdir 结果，本来就不会有路径成分。
    """
    return os.path.basename(str(stem or "")).strip()


def load(root: str) -> dict[str, int]:
    """读出全部审阅标记。任何异常都返回空 dict，绝不抛。

    返回值是 stem → unix 秒。时间戳目前只用于「将来可能显示审阅时间」，
    界面还没用到，但存下来比以后补更省事（重写一次文件就能补）。
    """
    p = path(root)
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, int] = {}
    for k, v in data.items():
        if isinstance(k, str) and k:
            try:
                out[k] = int(v)
            except (TypeError, ValueError):
                # 值坏了但键是好的：当成「已审但时间未知」，别把整条丢掉。
                out[k] = 0
    return out


def save(root: str, state: dict[str, int]) -> None:
    """整文件原子重写。失败抛 OSError 给路由层。

    不做文件锁：单用户本地工具，前端串行发请求。真并发最坏是后写覆盖先写，
    丢一个标记，不值得为它引入锁。
    """
    p = path(root)
    root_abs = os.path.abspath(root)
    fd, tmp = tempfile.mkstemp(dir=root_abs, suffix=".reviewed-tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)
        os.replace(tmp, p)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def set_marked(root: str, stem: str, marked: bool) -> dict[str, int]:
    """标记或取消一个条目，返回写入后的完整状态。

    取消时**删掉键**而不是写 false：文件里只出现已审的条目，
    手里有 JSON 的人一眼能看出哪些审过。
    """
    safe = _safe_stem(stem)
    if not safe:
        raise ValueError("缺少 stem")
    state = load(root)
    if marked:
        state[safe] = int(time.time())
    else:
        state.pop(safe, None)
    save(root, state)
    return state


def remove_many(root: str, stems) -> dict[str, int]:
    """一次原子写入清除一批 stem 的审阅键。批量删除用。

    没有任何键可删时不写盘：既避免在数据集里凭空创建一份空 JSON，
    也让重复调用保持幂等（第二次不再触碰文件）。
    """
    state = load(root)
    changed = False
    for stem in stems:
        safe = _safe_stem(stem)
        if safe and state.pop(safe, None) is not None:
            changed = True
    if changed:
        save(root, state)
    return state


def restore_many(root: str, mapping) -> dict[str, int]:
    """撤销删除时把审阅时间戳写回去（键不存在就补上）。一次原子写入。"""
    state = load(root)
    changed = False
    for stem, ts in (mapping or {}).items():
        safe = _safe_stem(stem)
        if not safe:
            continue
        try:
            value = int(ts)
        except (TypeError, ValueError):
            continue
        if state.get(safe) != value:
            state[safe] = value
            changed = True
    if changed:
        save(root, state)
    return state
