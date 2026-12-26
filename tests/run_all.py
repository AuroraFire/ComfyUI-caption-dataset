"""跑齐 tests/ 下所有测试，汇总结果。

为什么要有这个脚本：AGENTS.md §4 要求手敲 10 行命令，§7.3 的合并清单里那串
for 循环还漏过套（漏了 test_datasets / test_reviewed，实测踩过）。**清单硬编码
在文档里就会腐烂**，这里改成自动发现 tests/test_*.py 与 test_editor_frontend.js。

    # 全部（需要 ComfyUI 的 .venv，nodes.py/routes.py 依赖 torch）
    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/run_all.py

    # 只跑不依赖 torch 的（系统 Python 也能跑，给 CI 用）
    python custom_nodes/ComfyUI-caption-dataset/tests/run_all.py --fast

`--fast` 不是靠名单排除，而是真的跑一遍、把「ModuleNotFoundError: torch」
判为「跳过（需要 torch）」。名单会腐烂，实际导入不会。

退出码：全部通过 = 0，否则 = 1（可直接给 CI 当门禁）。
"""

import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))       # tests/
PKG = os.path.dirname(HERE)                              # 包根


def _find_comfy_root(pkg: str) -> str:
    """向上查找含 custom_nodes 的 ComfyUI 根目录（兼容 Desktop 多层嵌套目录）。"""
    cur = pkg
    for _ in range(8):
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
        if os.path.isdir(os.path.join(cur, "custom_nodes")):
            return cur
    return os.path.dirname(os.path.dirname(os.path.dirname(pkg)))


COMFY_ROOT = _find_comfy_root(PKG)                       # ComfyUI 根


def _python() -> str:
    """优先用 ComfyUI 的 .venv，没有就用当前解释器。

    必须用 venv 的理由（AGENTS.md §4）：nodes.py / routes.py 依赖 torch，
    系统 Python 通常没有。
    """
    venv = os.path.join(COMFY_ROOT, ".venv", "Scripts", "python.exe")
    if os.path.isfile(venv):
        return venv
    return sys.executable


def _discover() -> list[tuple[str, list[str]]]:
    """返回 [(名字, 命令)]。自动发现，不维护名单。"""
    jobs: list[tuple[str, list[str]]] = []
    py = _python()
    for name in sorted(os.listdir(HERE)):
        # 只收 test_*.py；run_all.py 自己不是测试，audit_captions.py 明确写着
        # 「不是测试」（没有断言，是诊断工具）。
        if name.startswith("test_") and name.endswith(".py"):
            jobs.append((name[:-3], [py, "-X", "utf8", "-I", os.path.join(HERE, name)]))
    if os.path.isfile(os.path.join(HERE, "test_editor_frontend.js")):
        jobs.append(("test_editor_frontend", ["node", os.path.join(HERE, "test_editor_frontend.js")]))
    # 跨文件全局符号检查：拆成多个普通 <script> 之后，函数调用是隐式的，
    # 写错名字或漏搬只有运行时才 undefined。这个脚本用 vm 真跑一遍各文件，
    # 抓「同名重复声明」与「加载即报错」。
    if os.path.isfile(os.path.join(HERE, "check_globals.js")):
        jobs.append(("check_globals", ["node", os.path.join(HERE, "check_globals.js")]))
    return jobs


# 测试自己的通过标志。test_editor / test_routes 等打「全部通过」，
# test_datasets / test_reviewed 打「all passed」，check_globals 打「检查通过」。
_PASS = re.compile(r"全部通过|all passed|检查通过")
_FAIL_LINE = re.compile(r"FAIL |失败 \d+|FAILED \d+|Traceback|Error:", re.M)


def _run(cmd: list[str]) -> tuple[str, str, float]:
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", cwd=COMFY_ROOT)
        out = (p.stdout or "") + (p.stderr or "")
        return out, ("ok" if p.returncode == 0 else "exit%d" % p.returncode), time.time() - t0
    except OSError as e:
        return f"启动失败: {e}", "oserr", time.time() - t0


def main(argv: list[str]) -> int:
    # 自己的 stdout 也要 utf-8：Windows 下重定向到管道时 Python 按 locale（GBK）
    # 编码，汇总行的 ✓ / ✗ 会抛 UnicodeEncodeError，整个门禁变成 exit 1。
    # 子进程加 -X utf8 管不到这里。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    fast = "--fast" in argv
    jobs = _discover()
    if not jobs:
        print("没找到任何测试文件")
        return 1

    print(f"Python: {_python()}")
    print(f"共 {len(jobs)} 套{'（--fast：需要 torch 的会跳过）' if fast else ''}")
    print("=" * 70)

    results = []
    for name, cmd in jobs:
        out, state, secs = _run(cmd)
        # 「跳过」的判据必须窄：只有**确实缺 torch** 才算。
        # 用宽泛的 import 失败判据会把「自己写的 import 打错了」也当跳过，
        # 那种错应当报失败。
        torch_missing = re.search(
            r"ModuleNotFoundError: No module named 'torch'"
            r"|ModuleNotFoundError: No module named \"torch\"", out)
        if fast and torch_missing:
            verdict = "skip"
        elif _PASS.search(out):
            verdict = "pass"
        else:
            verdict = "fail"
        results.append((name, verdict, secs, out))

        icon = {"pass": "✓", "fail": "✗", "skip": "–"}[verdict]
        print(f"{icon} {name:24s} {secs:5.1f}s  {state}")

    # 失败的要给出行文，否则只看到一个 ✗ 不知道错在哪
    for name, verdict, _secs, out in results:
        if verdict != "fail":
            continue
        print("\n" + "-" * 70)
        print(f"[{name}] 失败详情（末尾 25 行）")
        for line in out.strip().splitlines()[-25:]:
            print("  " + line)

    passed = sum(1 for r in results if r[1] == "pass")
    failed = sum(1 for r in results if r[1] == "fail")
    skipped = sum(1 for r in results if r[1] == "skip")
    print("=" * 70)
    print(f"通过 {passed}   失败 {failed}   跳过 {skipped}   总计 {len(results)}")

    # 清掉测试在 tests/ 下留下的临时目录。各测试文件自己有 atexit 清理，
    # 但脚本中途被打断时不会触发，这里兜一次。
    for name in os.listdir(HERE):
        if name.startswith("cd_") and os.path.isdir(os.path.join(HERE, name)):
            shutil.rmtree(os.path.join(HERE, name), ignore_errors=True)

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
