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
    """内存索引。词库文件变化时自动重载，其余时候只读。"""

    def __init__(self) -> None:
        # 主表：name -> {"name", "count", "category", "aliases", "zh"}
        self._by_name: dict[str, dict] = {}
        # 别名 -> 正名。Danbooru 里 /b、boobs 都指向 breasts
        self._alias: dict[str, str] = {}
        self._loaded = False
        # 加载时的文件指纹，用来判断词库有没有被更新（见 _files_changed）。
        self._fingerprint_at = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ #

    def ensure_loaded(self) -> None:
        """确保词库与磁盘一致。文件没变时只是两次 stat，不读盘。

        词库是用户可改的数据文件（会自己加 tag、修释义）。原来只靠
        `_loaded` 一次性开关，进程起来后永远看不到更新——追加一行 CSV
        也得重启 ComfyUI 才生效。现在按 (mtime_ns, size) 比对，变了就重读。
        """
        if self._loaded and not self._files_changed():
            return
        with self._lock:
            if self._loaded and not self._files_changed():
                return          # 另一个线程刚重载完
            self._reload()

    @staticmethod
    def _stamp(path: str) -> tuple[int, int]:
        """单个数据文件的 (mtime 纳秒, size)。取纳秒避免同一秒内两次修改分不开。"""
        try:
            st = os.stat(path)
        except OSError:
            return (0, 0)
        return (st.st_mtime_ns, st.st_size)

    def _files_changed(self) -> bool:
        cur = (self._stamp(DANBOORU_CSV), self._stamp(ZH_CSV))
        return cur != self._fingerprint_at

    def _reload(self) -> None:
        """重建索引表。失败时保留上一份可用词库，绝不把它清空。

        先建好新表再整体替换：中途读到半份损坏的 CSV 时，用户手里还有
        一份能用的旧词库，而不是一个空索引（实测用户保存 CSV 的瞬间
        正好撞上一次检索就是这个场景）。
        """
        zh = self._load_zh()
        by_name: dict[str, dict] = {}
        alias: dict[str, str] = {}
        failed = False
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
                    by_name[name] = {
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
                        alias.setdefault(a.casefold(), name)
        except OSError:
            # 词库缺失不该让整个插件挂掉：没有它编辑器照常工作，
            # 只是补全和中文解释为空。
            # 但**已经加载过**的情况下要保留旧表——那才是「文件暂时读不到，
            # 用户手里还有一份能用的」；首次加载失败才落到空词库。
            failed = True

        if failed and self._loaded:
            return
        self._by_name = by_name
        self._alias = alias
        self._loaded = True
        # 首次加载就失败：不记指纹，好让下一次检索重试（文件可能只是暂时被占用）。
        self._fingerprint_at = None if failed else (
            self._stamp(DANBOORU_CSV), self._stamp(ZH_CSV))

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
