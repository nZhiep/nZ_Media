<#
.SYNOPSIS
    Tao moi truong Python 3.12 (.venv) cho bo nZ_Media.
    Mac dinh dung che do `nzm` (0% PyTorch, 0% CUDA, da hang GPU qua DirectML + CPU).
    Chi cai PyTorch/CUDA khi truyen ro `-Mode legacy-cuda` hoac `-Mode legacy-cpu`.
.EXAMPLE
    .\setup_env.ps1
    .\setup_env.ps1 -Mode nzm
    .\setup_env.ps1 -Mode legacy-cuda
    .\setup_env.ps1 -Mode legacy-cpu
#>
param(
    [ValidateSet("nzm", "legacy-cuda", "legacy-cpu", "cuda", "cpu")]
    [string]$Mode = "nzm",
    [string]$VenvDir = "$PSScriptRoot\.venv",
    [switch]$SkipSharedRuntime
)

$ErrorActionPreference = "Stop"
$packs = Get-Content -LiteralPath "$PSScriptRoot\runtime_packs.json" -Raw -Encoding UTF8 | ConvertFrom-Json

# Chuan hoa bi danh cu
if ($Mode -eq "cuda") { $Mode = "legacy-cuda" }
if ($Mode -eq "cpu") { $Mode = "legacy-cpu" }

$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not (Test-Path -LiteralPath $VenvDir)) {
    if ($uv) {
        Write-Host "Tao venv Python 3.12 bang uv: $VenvDir"
        & uv venv --python 3.12 $VenvDir
    } else {
        Write-Host "Tao venv Python 3.12 bang py -3.12: $VenvDir"
        & py -3.12 -m venv $VenvDir
    }
    if ($LASTEXITCODE -ne 0) { throw "Tao venv that bai." }
}

$py = Join-Path $VenvDir "Scripts\python.exe"

function Install-Pkgs {
    param([string[]]$Packages, [string]$IndexUrl = "")
    if (-not $Packages -or $Packages.Count -eq 0) { return }
    if ($uv) {
        $argsList = @("pip", "install", "--python", $py)
        if ($IndexUrl) { $argsList += @("--index-url", $IndexUrl) }
        $argsList += $Packages
        & uv @argsList
    } else {
        $argsList = @("-m", "pip", "install")
        if ($IndexUrl) { $argsList += @("--index-url", $IndexUrl) }
        $argsList += $Packages
        & $py @argsList
    }
    if ($LASTEXITCODE -ne 0) { throw "Cai goi that bai: $($Packages -join ', ')" }
}

if ($Mode -eq "nzm") {
    Write-Host "=== Che do mac dinh: nzm (0% PyTorch, 0% CUDA) ==="
    foreach ($pidName in @("nzm-ai-core", "media-kit", "ui-pyside6", "mcp-sdk")) {
        $p = $packs.packs.$pidName
        Write-Host "=== Cai $pidName ==="
        Install-Pkgs -Packages $p.packages
    }
} else {
    if ($Mode -eq "legacy-cuda") {
        $gpuPack = $packs.packs."ai-torch-cu128"
        Write-Host "=== [LEGACY] Cai PyTorch CUDA 12.8 ==="
        Install-Pkgs -Packages $gpuPack.packages -IndexUrl $gpuPack.index_url
        Install-Pkgs -Packages $gpuPack.extra_pypi_packages
    } else {
        $cpuPack = $packs.packs."ai-torch-cpu"
        Write-Host "=== [LEGACY] Cai PyTorch CPU ==="
        Install-Pkgs -Packages $cpuPack.packages -IndexUrl $cpuPack.index_url
    }
    foreach ($pidName in @("nzm-ai-core", "ai-nlp", "media-kit", "ui-pyside6", "mcp-sdk")) {
        $p = $packs.packs.$pidName
        Write-Host "=== Cai $pidName ==="
        Install-Pkgs -Packages $p.packages
    }
}

# Goi app mac dinh (khong torch/cuda)
$allAppPkgs = @()
foreach ($prop in $packs.app_packages.PSObject.Properties) {
    $allAppPkgs += $prop.Value
}
if ($Mode -ne "nzm" -and $packs.legacy_app_packages) {
    foreach ($prop in $packs.legacy_app_packages.PSObject.Properties) {
        $allAppPkgs += $prop.Value
    }
}
$uniqueAppPkgs = $allAppPkgs | Select-Object -Unique
Write-Host "=== Cai goi cho cac app trong nZ_Media ==="
Install-Pkgs -Packages $uniqueAppPkgs

if (-not $SkipSharedRuntime) {
    Write-Host "=== Cai runtime AI khong-CUDA dung chung (shared\ort_dml & shared\tts_deps) ==="
    & $py "$PSScriptRoot\tools\install_ai_runtime.py"
    if ($LASTEXITCODE -ne 0) { throw "Cai shared\ort_dml / shared\tts_deps that bai." }
}

Write-Host ""
Write-Host "Hoan tat! Python: $py (mode=$Mode)"
Write-Host "Cac buoc tai model AI tuy chon tren may moi:"
Write-Host "  - ASR / VAD:            .\dist\nzm.exe models download whisper-runtime silero-vad small-q5"
Write-Host "  - Tach giong DirectML:  `"$py`" tools\separate_dml.py --download-model"
Write-Host "  - Phan loai DirectML:   `"$py`" tools\classify_dml.py --download-model"
Write-Host "  - VieNeu-TTS ONNX:      `"$py`" tools\install_ai_runtime.py --download-tts-models"
Write-Host "  - Kiem tra suc khoe:    .\bin\nzm-sys.bat doctor"
Write-Host "  - Neu can quay lai nhanh cu, dat env tuong ung =legacy (vd NZ_CAPTION_ASR=legacy, NZ_TTS_BACKEND=legacy)."
