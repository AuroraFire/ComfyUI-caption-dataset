<#
.SYNOPSIS
  创建「图像相似度」功能的独立 Python 环境（默认 <ComfyUI>/.venv_similarity）。

.DESCRIPTION
  WeMM-Embedding-Omni-0.9B 的处理器在加载时硬校验 transformers==5.11.0，
  不能装进 ComfyUI 的共享 .venv。本脚本只创建独立环境并安装推理依赖，
  **不下载模型权重**（模型体积约 1.9 GB，见 README「图像相似度筛选」一节）。

  为什么默认建在 ComfyUI 根目录而不是插件 runtime/：部分 Windows 安装给
  custom_nodes 目录设了 Low 完整性标签，其下任何 exe 都会以低完整性运行，
  读不到自己旁边的 pyvenv.cfg，venv 直接起不来。放在根目录与 .venv 并列即可。

  用法：
    pwsh -File scripts/setup_similarity_env.ps1
    pwsh -File scripts/setup_similarity_env.ps1 -BasePython "C:\Python312\python.exe"
    pwsh -File scripts/setup_similarity_env.ps1 -VenvDir "D:\somewhere\similarity_venv"
    pwsh -File scripts/setup_similarity_env.ps1 -TorchIndexUrl https://download.pytorch.org/whl/cu128
    pwsh -File scripts/setup_similarity_env.ps1 -Recreate
#>
param(
    [string]$BasePython = "",
    [string]$VenvDir = "",
    [string]$TorchIndexUrl = "https://download.pytorch.org/whl/cu130",
    [switch]$Recreate
)

$ErrorActionPreference = "Stop"

$pluginDir = Split-Path -Parent $PSScriptRoot
# 向上找 ComfyUI 根（含 custom_nodes 的那一层）。插件也可能在
# .claude/worktrees/<name> 下运行，不能简单按相对层级数推。
$comfyRoot = $null
$probe = $pluginDir
for ($i = 0; $i -lt 8 -and $probe; $i++) {
    if (Test-Path (Join-Path $probe "custom_nodes")) { $comfyRoot = $probe; break }
    $probe = Split-Path -Parent $probe
}
if (-not $comfyRoot) {
    $comfyRoot = Split-Path -Parent (Split-Path -Parent $pluginDir)
}
if (-not $VenvDir) { $VenvDir = Join-Path $comfyRoot ".venv_similarity" }

if (-not $BasePython) {
    $comfyPython = Join-Path $comfyRoot ".venv\Scripts\python.exe"
    if (Test-Path $comfyPython) { $BasePython = $comfyPython }
    else { $BasePython = "python" }
}

if (Test-Path $VenvDir) {
    if ($Recreate) {
        Write-Host "删除旧环境：$VenvDir"
        Remove-Item -Recurse -Force $VenvDir
    } else {
        Write-Host "环境已存在：$VenvDir（要重建请加 -Recreate）"
    }
}

$venvPy = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "用 $BasePython 创建 venv：$VenvDir"
    & $BasePython -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) {
        throw "venv 创建失败。请用 -BasePython 指定一个可用的 Python 3.10+ 解释器。"
    }
}

Write-Host "升级 pip…"
& $venvPy -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "pip 升级失败" }

Write-Host "安装 CUDA 版 torch / torchvision / torchaudio（来源：$TorchIndexUrl）…"
& $venvPy -m pip install "torch==2.10.0" torchvision torchaudio --index-url $TorchIndexUrl
if ($LASTEXITCODE -ne 0) {
    Write-Host "torch 安装失败。若本机 CUDA 与 cu130 不匹配，可改用其它索引重试：" -ForegroundColor Red
    Write-Host "  pwsh -File scripts/setup_similarity_env.ps1 -TorchIndexUrl https://download.pytorch.org/whl/cu128"
    exit 1
}

Write-Host "安装 transformers==5.11.0 与模型推理依赖…"
& $venvPy -m pip install `
    "transformers==5.11.0" `
    "qwen-vl-utils==0.0.14" `
    "soundfile==0.13.1" `
    "av==13.1.0" `
    "torchcodec==0.10.0" `
    "pillow"
if ($LASTEXITCODE -ne 0) { throw "推理依赖安装失败" }

Write-Host "自检…"
& $venvPy -c "import torch, torchvision, torchaudio, transformers; print('torch', torch.__version__, '| cuda', torch.cuda.is_available(), '| vision', torchvision.__version__, '| audio', torchaudio.__version__); print('transformers', transformers.__version__)"
if ($LASTEXITCODE -ne 0) { throw "自检失败：解释器无法导入 torch / torchvision / torchaudio / transformers" }

$modelDir = Join-Path $comfyRoot "models\LLM\WeMM-Embedding-Omni-0.9B"
Write-Host ""
Write-Host "环境就绪。下一步：下载模型权重到 $modelDir"
Write-Host "（Hugging Face 直连不通时可用镜像；也可用 ModelScope 的 WeChat-Vision/WeMM-Embedding-Omni-0.9B）"
Write-Host '  $env:HF_ENDPOINT = "https://hf-mirror.com"'
Write-Host "  hf download tencent/WeMM-Embedding-Omni-0.9B --local-dir `"$modelDir`""
Write-Host "下载后可在编辑器的「设置 › 状态 › 环境检查」里确认解释器与模型都正常。"
