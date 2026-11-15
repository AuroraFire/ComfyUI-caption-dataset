"""Danbooru 词库：把标签、中文解释和热度打包成可搜索的索引。

数据来源是 a1111-sd-webui-tagcomplete 的 danbooru.csv（14 万条）和
Tags-zh-full-pack.csv（1 万条中文对照），直接放在 data/ 下离线使用。

设计取舍：
- 启动时不加载。第一次搜索才读盘（实测 0.15s），避免拖慢 ComfyUI 启动。
- 全量驻留内存。14 万条 ≈ 20MB，比每次搜索都读盘划算得多。
- 中文包只有 1 万条，覆盖不到全部 14 万（热度前 3000 有 91.8%）。
  所以中文是加分项，缺失时仍照常返回英文结果。
"""

from __future__ import annotations

import csv
import os
import threading

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
DANBOORU_CSV = os.path.join(DATA_DIR, "danbooru.csv")
ZH_CSV = os.path.join(DATA_DIR, "Tags-zh-full-pack.csv")

# Danbooru 的类型编号，用来给结果分类着色
CATEGORY_NAMES = {
    0: "general",
    1: "artist",
    3: "copyright",
    4: "character",
    5: "meta",
}


class TagDict:
    """不可变的内存索引。加载一次，之后只读。"""

    def __init__(self) -> None:
        # 主表：name -> {"name", "count", "category", "aliases", "zh"}
        self._by_name: dict[str, dict] = {}
        # 别名 -> 正名。Danbooru 里 /b、boobs 都指向 breasts
        self._alias: dict[str, str] = {}
        self._loaded = False
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ #

    def ensure_loaded(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:      # 另一个线程刚加载完
                return
            self._load()
            self._loaded = True

    def _load(self) -> None:
        zh = self._load_zh()
        try:
            with open(DANBOORU_CSV, encoding="utf-8-sig", newline="") as f:
                for row in csv.reader(f):
                    if len(row) < 3:
                        continue
                    name = row[0].strip()
                    if not name:
                        continue
                    try:
                        count = int(row[2] or 0)
                    except ValueError:
                        count = 0
                    aliases = [a.strip() for a in (row[3] if len(row) > 3 else "").split(",")
                               if a.strip()]
                    self._by_name[name] = {
                        "name": name,
                        "count": count,
                        "category": CATEGORY_NAMES.get(row[1].strip(), "general")
                        if row[1].strip().isdigit() else row[1].strip(),
                        "aliases": aliases,
                        "zh": zh.get(name, ""),
                    }
                    for a in aliases:
                        # 别名可能和正名撞车（同一个词是 A 的别名又是 B 的正名），
                        # 只认第一次出现的，避免来回覆盖
                        self._alias.setdefault(a.casefold(), name)
        except OSError:
            # 词库缺失不该让整个插件挂掉：没有它编辑器照常工作，
            # 只是补全和中文解释为空
            self._by_name = {}
            self._alias = {}

    @staticmethod
    def _load_zh() -> dict[str, str]:
        out: dict[str, str] = {}
        try:
            with open(ZH_CSV, encoding="utf-8-sig", newline="") as f:
                for row in csv.reader(f):
                    if len(row) >= 2 and row[0].strip():
                        out[row[0].strip()] = row[1].strip()
        except OSError:
            pass
        return out

    # ------------------------------------------------------------------ #

    @property
    def size(self) -> int:
        self.ensure_loaded()
        return len(self._by_name)

    def get(self, name: str) -> dict | None:
        """按名字或别名查一条。返回副本，调用方改不到内部状态。"""
        self.ensure_loaded()
        if not name:
            return None
        hit = self._by_name.get(name)
        if hit is None:
            resolved = self._alias.get(name.casefold())
            hit = self._by_name.get(resolved) if resolved else None
        return dict(hit) if hit else None

    def search(self, query: str, limit: int = 20) -> list[dict]:
        """搜索标签。排序规则与 WebUI TagComplete 一致：

        1. 正名前缀匹配（最相关）
        2. 别名前缀匹配
        3. 正名包含
        4. 中文包含
        同档内按 Danbooru 热度降序 —— 用户要的多半是常见词。
        """
        self.ensure_loaded()
        q = (query or "").strip().casefold().replace(" ", "_")
        if not q:
            return []
        try:
            limit = max(1, min(int(limit), 50))
        except (TypeError, ValueError):
            limit = 20

        scored: list[tuple[int, int, dict]] = []
        for item in self._by_name.values():
            name_cf = item["name"].casefold()
            if name_cf.startswith(q):
                rank = 0
            elif any(a.casefold().startswith(q) for a in item["aliases"]):
                rank = 1
            elif q in name_cf:
                rank = 2
            elif item["zh"] and q in item["zh"].casefold():
                rank = 3
            else:
                continue
            scored.append((rank, -item["count"], item))

        scored.sort(key=lambda x: (x[0], x[1], x[2]["name"]))
        return [dict(item) for _, __, item in scored[:limit]]

    def search_chinese(self, text: str, limit: int = 20) -> list[dict]:
        """按中文找英文 tag。

        这是编辑器里「打中文 → 拿英文」的主要入口。中文包里一条记录可能是
        「1个男孩」这种直译，所以用包含匹配而不是前缀。
        """
        self.ensure_loaded()
        q = (text or "").strip()
        if not q:
            return []
        scored: list[tuple[int, int, dict]] = []
        for item in self._by_name.values():
            zh = item["zh"]
            if not zh:
                continue
            if zh.startswith(q):
                rank = 0
            elif q in zh:
                rank = 1
            else:
                continue
            scored.append((rank, -item["count"], item))
        scored.sort(key=lambda x: (x[0], x[1], x[2]["name"]))
        return [dict(item) for _, __, item in scored[:max(1, min(limit, 50))]]


# 单例：整个进程共用一份索引
DICT = TagDict()
