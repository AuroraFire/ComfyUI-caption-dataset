"""诊断工具：扫描一个数据集里所有字幕的结构完整性。

**不是测试**（没有断言、不参与九套全绿）。它回答的是「我现在这批数据
有多少句是残的」，用来决定是否要重新描述、或者验证一次清洗链改动
是否真的改善了真实数据。

    .venv/Scripts/python.exe -I tests/audit_captions.py [数据集目录]

不给目录时用 editor_config 里的 root。判据和清洗链共用 `_looks_broken`，
所以「审计说残」和「闸门会丢」永远一致——两处各写一份判据的话，
会出现"审计显示干净、实际输出有残句"这种自相矛盾。
"""
import glob
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))   # tests/
PKG = os.path.dirname(HERE)                          # 包根

spec = importlib.util.spec_from_file_location(
    "rec_audit", os.path.join(PKG, "recaption.py"))
rec = importlib.util.module_from_spec(spec)
sys.modules["rec_audit"] = rec
spec.loader.exec_module(rec)


def _dataset_root(argv):
    if len(argv) > 1 and argv[1]:
        return os.path.abspath(argv[1])
    cfg_path = os.path.join(PKG, "runtime", "editor_config.json")
    try:
        with open(cfg_path, encoding="utf-8") as fh:
            root = (json.load(fh) or {}).get("root")
    except (OSError, json.JSONDecodeError):
        root = None
    if not root:
        sys.exit("没有数据集目录：给个参数，或先配置 root")
    return os.path.abspath(root)


def main(argv):
    root = _dataset_root(argv)
    files = sorted(glob.glob(os.path.join(root, "*.txt")))
    if not files:
        sys.exit(f"{root} 里没有 .txt")

    total = 0
    broken = []
    for path in files:
        stem = os.path.splitext(os.path.basename(path))[0]
        text = open(path, encoding="utf-8").read().strip()
        for i, s in enumerate(x for x in re.split(r"(?<=[.!?])\s+", text) if x.strip()):
            total += 1
            if rec._looks_broken(s):
                broken.append((stem, i, s))

    print(f"目录: {root}")
    print(f"文件 {len(files)}   句子 {total}   残句 {len(broken)}"
          f"  ({len(broken) / max(1, total) * 100:.2f}%)")
    if broken:
        by_file = {}
        for stem, i, s in broken:
            by_file.setdefault(stem, []).append((i, s))
        print(f"\n涉及 {len(by_file)} 个文件：")
        for stem, items in by_file.items():
            print(f"\n  {stem}.txt  ({len(items)} 句)")
            for i, s in items:
                print(f"    第{i + 1}句: {s}")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
