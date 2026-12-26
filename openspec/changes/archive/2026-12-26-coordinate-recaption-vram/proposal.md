# Proposal: 重新描述与本地翻译引擎的显存协调

## Why

重新描述（ToriiGate，约 4.6 GB）和本地翻译（Hy-MT3，约 5.6 GB）在 8 GB 卡上装不进显存。实测 MT3 已加载时点重新描述：

- 两者合计需求 10.2 GB，卡上限 7.96 GB
- 本次没崩，靠的是 Windows WDDM 把 MT3 的一部分权重换页到系统内存
- 代价：MT3 的显存被挤走 4.2 GB（6.87 → 2.66），之后再翻译走 CPU 混合推理

WDDM 换页是环境善意，不是设计保证。换独占模式的驱动会直接 OOM，而 `recaption.py`
的 `except Exception` 会把 OOM 吞成一句看不出原因的 `recaption failed: ...`。

## What Changes

- 重写开始前检测本地翻译引擎是否已加载；已加载则先卸载它，再启动推理子进程。
- 卸载是**单向**的：不自动装回。用户下次翻译时 MT3 惰性重载（实测 7–10 s）。
- 卸载动作在界面/日志中可见，因为它是真实发生的资源变化，用户需要知道。
- 本地引擎未加载时行为完全不变（不产生额外开销、不改任何提示）。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `image-recaption`: 新增「重写前释放其他推理引擎占用」的要求
- `local-mt-translation`: 新增「被其他功能请求卸载时可被外部释放」的要求

## Impact

- 改动：`routes.py`（`api_recaption` 前置卸载）、`localmt.py`（对外释放接口，已有 `unload()` 可复用）
- 不动：`recaption.py`（子进程本身无需知道这件事）、超时保持 300 s（用户 2026-11-26 确认）
- **改了 `routes.py`，需重启 ComfyUI**
