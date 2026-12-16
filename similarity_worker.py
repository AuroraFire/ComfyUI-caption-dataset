"""图像相似度嵌入子进程：加载 WeMM-Embedding-Omni-0.9B，按行 JSON 协议响应嵌入请求。

跑在独立的 `<ComfyUI>/.venv_similarity` 里（那个 venv 固定 `transformers==5.11.0`），
不碰 ComfyUI 共享环境。

    -> {"id": 1, "op": "embed", "path": "E:\\dataset\\001.png"}
    <- {"id": 1, "ok": true, "vector": [0.0123, ...]}

    -> {"id": 2, "op": "exit"}
    <- {"id": 2, "ok": true}

空闲超时由子进程自己的看门狗计时并 `os._exit(0)`：ComfyUI 重启会丢掉父进程的
定时器，子进程自死才不会变成常驻占显存的孤儿（与 localmt_worker 同一套理由）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

EXPECTED_DIM = 1024


class Worker:
    def __init__(self, model_dir: str):
        self.model_dir = model_dir
        self.processor = None
        self.model = None
        self.device = None
        self.last_active = time.time()

    def load(self) -> None:
        import torch
        from transformers import AutoModel, AutoProcessor

        if not torch.cuda.is_available():
            raise RuntimeError("PyTorch 未检测到可用的 CUDA 显卡；图像相似度需要 GPU 运行")
        self._torch = torch
        self.processor = AutoProcessor.from_pretrained(
            self.model_dir, trust_remote_code=True)
        self.model = AutoModel.from_pretrained(
            self.model_dir, trust_remote_code=True,
            dtype=torch.bfloat16, attn_implementation="sdpa",
        ).eval().to("cuda")
        self.device = next(self.model.parameters()).device

    def embed(self, image_path: str) -> list[float]:
        if self.model is None:
            raise RuntimeError("model not loaded")
        if not os.path.isfile(image_path):
            raise FileNotFoundError(f"图片不存在: {image_path}")
        with self._torch.inference_mode():
            inputs = self.processor(image=image_path)
            inputs = _to_device(inputs, self.device)
            out = self.model(**inputs)
            emb = out
            if hasattr(out, "embeddings"):
                emb = out.embeddings
            elif isinstance(out, dict) and "embeddings" in out:
                emb = out["embeddings"]
            elif isinstance(out, (tuple, list)):
                emb = out[0]
            if not isinstance(emb, self._torch.Tensor):
                raise RuntimeError(f"模型输出不是张量：{type(emb).__name__}")
            if emb.dim() == 1:
                emb = emb.unsqueeze(0)
            vec = emb[0].float()
            vec = vec / vec.norm().clamp_min(1e-12)
        return vec.detach().cpu().tolist()


def _to_device(obj, device):
    """递归把 BatchFeature / dict / list 里的张量搬到 GPU。"""
    if hasattr(obj, "to"):
        try:
            return obj.to(device)
        except (TypeError, ValueError):
            pass
        if hasattr(obj, "items"):
            return {k: _to_device(v, device) for k, v in obj.items()}
    if isinstance(obj, dict):
        return {k: _to_device(v, device) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(_to_device(v, device) for v in obj)
    return obj


def emit(obj: dict) -> None:
    """Protocol line, written to the private duplicate of the original stdout."""
    line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    _proto_out.write(line)
    _proto_out.flush()


def log(msg: str) -> None:
    sys.stderr.write(msg + "\n")
    sys.stderr.flush()


# 协议通道隔离：与 localmt_worker 相同。模型侧加载横幅/警告可能写 fd 1，
# 复制出私有协议通道后把 fd 1 指到 stderr，stdout 上就只剩 JSON 行。
_PROTO_RAW = os.fdopen(os.dup(1), "wb", buffering=0)
_proto_out = _PROTO_RAW
os.dup2(2, 1)
sys.stdout = sys.stderr
sys.stdin.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def start_idle_watchdog(worker: "Worker", timeout: float) -> None:
    import threading

    def loop() -> None:
        while True:
            time.sleep(min(5.0, max(0.5, timeout / 4.0)))
            idle = time.time() - worker.last_active
            if idle >= timeout:
                log(f"[similarity] idle for {idle:.0f}s >= {timeout:.0f}s, exiting")
                try:
                    _proto_out.flush()
                except Exception:  # noqa: BLE001
                    pass
                os._exit(0)

    t = threading.Thread(target=loop, name="similarity-idle", daemon=True)
    t.start()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--idle-timeout", type=float, default=120.0)
    args = ap.parse_args()

    if not os.path.isdir(args.model):
        emit({"id": 0, "ok": False, "ready": False, "fatal": True,
              "error": f"模型目录不存在: {args.model}"})
        return 2

    worker = Worker(args.model)
    try:
        worker.load()
    except Exception as e:  # noqa: BLE001
        name = type(e).__name__
        detail = str(e)
        is_oom = "out of memory" in detail.lower() or "OutOfMemory" in name
        msg = ("显存不足，相似度模型加载失败。请先在 ComfyUI 中卸载画布模型后重试。"
               if is_oom else f"相似度模型加载失败：{name}: {detail}")
        emit({"id": 0, "ok": False, "ready": False, "fatal": True,
              "code": "oom" if is_oom else "load_failed", "error": msg})
        return 4

    emit({"id": 0, "ok": True, "ready": True, "model": args.model,
          "dim": EXPECTED_DIM})
    log(f"[similarity] ready: {args.model}")

    # last_active 在 __init__ 里就设了；模型加载可能比 idle_timeout 还长（例如
    # 用户把空闲秒数设成 10），不重置的话看门狗一启动就会判定空闲并退出。
    worker.last_active = time.time()
    start_idle_watchdog(worker, args.idle_timeout)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            log(f"[similarity] bad request line: {line[:200]}")
            continue

        req_id = req.get("id")
        op = req.get("op") or "embed"

        if op == "exit":
            emit({"id": req_id, "ok": True})
            return 0

        if op == "ping":
            emit({"id": req_id, "ok": True, "alive": True})
            continue

        if op != "embed":
            emit({"id": req_id, "ok": False, "error": f"未知操作: {op}"})
            continue

        path = str(req.get("path") or "")
        if not path:
            emit({"id": req_id, "ok": False, "error": "缺少图片路径"})
            continue

        try:
            vector = worker.embed(path)
        except Exception as e:  # noqa: BLE001 - 一条失败不该终止进程
            emit({"id": req_id, "ok": False,
                  "error": f"{type(e).__name__}: {e}"})
        else:
            emit({"id": req_id, "ok": True, "vector": vector})
        worker.last_active = time.time()

    return 0


if __name__ == "__main__":
    sys.exit(main())
