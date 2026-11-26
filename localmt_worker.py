"""Local neural MT worker: one long-lived process holding a GGUF translation model.

Speaks a line-delimited JSON protocol on stdin/stdout so the parent can keep the model
warm across many requests. Everything that is not a protocol line goes to stderr —
`import llama_cpp` prints loading banners, and a caption must never come back with a
banner glued to it.

    -> {"id": 1, "op": "translate", "text": "hello", "from": "en", "to": "zh"}
    <- {"id": 1, "ok": true, "translated": "你好"}

    -> {"id": 2, "op": "exit"}
    <- {"id": 2, "ok": true}

The process also dies on its own after `--idle-timeout` seconds without a request. That
timer lives here rather than in the parent on purpose: if ComfyUI restarts, a parent-side
timer would be lost while this process kept holding several GB of VRAM. Self-expiry means
the worst case is one extra idle period, never a permanent leak.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

# 采样参数取实测值：temperature 0.2 抑制 paraphrase（翻译要忠实，不要发挥），
# top_p 0.6 / top_k 20 收窄候选，repeat_penalty 1.05 防止同一短语复读。
SAMPLE_PARAMS = {
    "max_tokens": 1024,
    "temperature": 0.2,
    "top_p": 0.6,
    "top_k": 20,
    "repeat_penalty": 1.05,
}

LANG_NAMES = {"zh": "Chinese", "en": "English", "ja": "Japanese", "ko": "Korean"}


def build_messages(text: str, to_lang: str) -> list[dict]:
    """System + user pair. The model ships its own chat template; let llama.cpp apply it."""
    lang = LANG_NAMES.get(to_lang, to_lang)
    return [
        {"role": "system",
         "content": "You are a professional translator. Translate the following "
                    "segment into " + lang + ", without additional explanation."},
        {"role": "user", "content": text},
    ]


def clean_output(raw: str) -> str:
    """Strip wrappers some runs add back: quotes, an echoed language label, stray tags."""
    out = (raw or "").strip()
    if not out:
        return ""
    # 模型偶尔把 prompt 里的指令原样吐回来
    for prefix in ("Translation:", "翻译：", "译文：", "Chinese:"):
        if out.startswith(prefix):
            out = out[len(prefix):].strip()
    # 整体被引号包住时只去外层，中间引号是内容。
    # 中文引号是一对不同的字符（“ ”），不能拿首尾相等来判断。
    _PAIRS = {'"': '"', "'": "'", "\u201c": "\u201d", "\u300c": "\u300d"}
    if len(out) >= 2 and out[0] in _PAIRS and out[-1] == _PAIRS[out[0]]:
        out = out[1:-1].strip()
    # 思考块（若模板意外开启了 thinking）
    if "<｜end▁of▁thinking｜>" in out:
        out = out.split("<｜end▁of▁thinking｜>", 1)[1].strip()
    return out


def probe_free_vram_gb() -> float | None:
    """Free VRAM in GB, or None when it cannot be determined.

    Pre-flight check only. Returning None must not block loading: a machine without
    NVML (or with an unusual driver) should still be able to try.
    """
    try:
        import pynvml  # type: ignore

        pynvml.nvmlInit()
        try:
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
            return mem.free / (1024 ** 3)
        finally:
            pynvml.nvmlShutdown()
    except Exception:  # noqa: BLE001 - absence of NVML is not an error
        pass
    try:
        import subprocess

        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        )
        if out.returncode == 0 and out.stdout.strip():
            return float(out.stdout.strip().splitlines()[0]) / 1024.0
    except Exception:  # noqa: BLE001
        pass
    return None


class Worker:
    def __init__(self, model_path: str, n_ctx: int, n_gpu_layers: int):
        self.model_path = model_path
        self.n_ctx = n_ctx
        self.n_gpu_layers = n_gpu_layers
        self.llm = None
        self.last_active = time.time()

    def load(self) -> None:
        from llama_cpp import Llama

        self.llm = Llama(
            model_path=self.model_path,
            n_ctx=self.n_ctx,
            n_gpu_layers=self.n_gpu_layers,
            verbose=False,
        )

    def translate(self, text: str, to_lang: str) -> str:
        if self.llm is None:
            raise RuntimeError("model not loaded")
        messages = build_messages(text, to_lang)
        out = self.llm.create_chat_completion(messages=messages, **SAMPLE_PARAMS)
        raw = out["choices"][0]["message"]["content"]
        return clean_output(raw)


def emit(obj: dict) -> None:
    """Protocol line, written to the private duplicate of the original stdout."""
    line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    _proto_out.write(line)
    _proto_out.flush()


def log(msg: str) -> None:
    sys.stderr.write(msg + "\n")
    sys.stderr.flush()


# --------------------------------------------------------------------------- #
# 协议通道隔离
#
# `import llama_cpp` 会把 "[llama-cpp-python] loaded bundled OpenMP runtime: ..." 之类
# 的横幅打到 **stdout**，`verbose=False` 管不住——那是导入期 C 扩展直接写的 fd 1。
# 实测：第一行 readline() 拿到的就是这串横幅，json.loads 直接炸。
#
# 所以不能靠「父进程跳过非 JSON 行」这种被动兜底（日志里出现半行 JSON 就会错配），
# 而是在子进程启动时就把通道分开：
#   1. 复制当前 stdout 为一个私有文件对象（协议专用）
#   2. 把 fd 1 重定向到 stderr，此后任何 print / C 扩展输出都进 stderr
# 这样 stdout 上只会有协议行，父进程可以严格解析。
# --------------------------------------------------------------------------- #

_PROTO_RAW = os.fdopen(os.dup(1), "wb", buffering=0)
_proto_out = _PROTO_RAW
os.dup2(2, 1)
sys.stdout = sys.stderr
# 父进程按 UTF-8 读。Windows 上 Python 默认用 locale 编码（GBK）打开子进程管道，
# 中文译文会被 gbk 解码炸掉。stdin 也一样：请求里有中文（中译英时）。
sys.stdin.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def start_idle_watchdog(worker: "Worker", timeout: float) -> None:
    """Kill the process once no request has arrived for `timeout` seconds.

    A plain check inside the read loop cannot work: `for line in sys.stdin` blocks
    indefinitely while idle, so the loop body never runs and the timer never fires.
    A daemon thread is the only way to expire while blocked.

    `os._exit` rather than `sys.exit`: an exit raised inside a thread only terminates
    that thread, leaving the main loop blocked on stdin and the model still resident.
    """
    import threading

    def loop() -> None:
        while True:
            time.sleep(min(5.0, max(0.5, timeout / 4.0)))
            idle = time.time() - worker.last_active
            if idle >= timeout:
                log(f"[localmt] idle for {idle:.0f}s >= {timeout:.0f}s, exiting")
                # 让协议行先落地再硬退出；此时没有半条结果
                try:
                    _proto_out.flush()
                except Exception:  # noqa: BLE001
                    pass
                os._exit(0)

    t = threading.Thread(target=loop, name="localmt-idle", daemon=True)
    t.start()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--n-ctx", type=int, default=4096)
    ap.add_argument("--n-gpu-layers", type=int, default=-1)
    ap.add_argument("--idle-timeout", type=float, default=120.0)
    ap.add_argument("--min-free-vram-gb", type=float, default=0.0)
    args = ap.parse_args()

    if not os.path.isfile(args.model):
        emit({"id": 0, "ok": False, "fatal": True,
              "error": f"模型文件不存在: {args.model}"})
        return 2

    # 预检：显存明显不够时直接结构化报错，不尝试加载。
    # 加载到一半失败会留下难以回收的碎片，而且报错信息是底层堆栈而非可读提示。
    if args.min_free_vram_gb > 0:
        free = probe_free_vram_gb()
        if free is not None and free < args.min_free_vram_gb:
            emit({"id": 0, "ok": False, "fatal": True, "code": "oom",
                  "error": f"显存不足：当前空闲 {free:.1f} GB，模型需要约 "
                           f"{args.min_free_vram_gb:.1f} GB。请先在 ComfyUI 中卸载"
                           f"出图模型，或改用百度引擎。"})
            return 3

    worker = Worker(args.model, args.n_ctx, args.n_gpu_layers)
    try:
        worker.load()
    except Exception as e:  # noqa: BLE001
        name = type(e).__name__
        detail = str(e)
        is_oom = "out of memory" in detail.lower() or "OutOfMemory" in name
        msg = (f"显存不足，模型加载失败。请先在 ComfyUI 中卸载出图模型，或改用百度引擎。"
               if is_oom else f"模型加载失败: {name}: {detail}")
        emit({"id": 0, "ok": False, "fatal": True,
              "code": "oom" if is_oom else "load_failed", "error": msg})
        return 4

    # 就绪信号：父进程收到它才认为模型可用
    emit({"id": 0, "ok": True, "ready": True, "model": args.model})
    log(f"[localmt] ready: {args.model}")

    start_idle_watchdog(worker, args.idle_timeout)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            log(f"[localmt] bad request line: {line[:200]}")
            continue

        req_id = req.get("id")
        op = req.get("op") or "translate"

        if op == "exit":
            emit({"id": req_id, "ok": True})
            return 0

        if op == "ping":
            emit({"id": req_id, "ok": True, "alive": True})
            continue

        if op != "translate":
            emit({"id": req_id, "ok": False, "error": f"未知操作: {op}"})
            continue

        text = str(req.get("text") or "")
        if not text.strip():
            emit({"id": req_id, "ok": False, "error": "空文本"})
            continue

        try:
            translated = worker.translate(text, str(req.get("to") or "zh"))
        except Exception as e:  # noqa: BLE001 - 一条失败不该终止进程
            emit({"id": req_id, "ok": False,
                  "error": f"{type(e).__name__}: {e}"})
        else:
            emit({"id": req_id, "ok": True, "translated": translated})
        # 看门狗线程按这个时间戳判定空闲，任何请求（含失败）都算活跃
        worker.last_active = time.time()

    return 0


if __name__ == "__main__":
    sys.exit(main())
