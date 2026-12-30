$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$VenvDir = Join-Path $Root ".venv"
$CacheDir = Join-Path $Root ".cache"
$AnacondaPy = "D:\software\anaconda\python.exe"

# Force all caches to E: drive to protect C: drive free space
New-Item -ItemType Directory -Force -Path `
    "$CacheDir\tmp", "$CacheDir\pip", "$CacheDir\hf", "$CacheDir\modelscope", `
    "$CacheDir\torch", "$CacheDir\typst", "$CacheDir\npm", `
    "$Root\data\projects", "$Root\vendor\typst" | Out-Null

$env:TEMP = "$CacheDir\tmp"
$env:TMP = "$CacheDir\tmp"
$env:PIP_CACHE_DIR = "$CacheDir\pip"
$env:HF_HOME = "$CacheDir\hf"
$env:MODELSCOPE_CACHE = "$CacheDir\modelscope"
$env:TORCH_HOME = "$CacheDir\torch"
$env:MINERU_HOME = "$CacheDir\mineru"
$env:MINERU_MODEL_SOURCE = "modelscope"
$env:MINERU_MODEL__SOURCE = "modelscope"
$env:TYPST_PACKAGE_CACHE_PATH = "$CacheDir\typst"
$env:NPM_CONFIG_CACHE = "$CacheDir\npm"

if (-not (Test-Path "$VenvDir\Scripts\python.exe")) {
    if (-not (Test-Path $AnacondaPy)) {
        throw "Python 3.12 not found at $AnacondaPy. Please set path to a Python 3.12 executable."
    }
    Write-Host "[ReCastPDF] Creating Python 3.12 venv at $VenvDir ..."
    & $AnacondaPy -m venv $VenvDir
}

$Py = "$VenvDir\Scripts\python.exe"
$Pip = "$VenvDir\Scripts\pip.exe"

Write-Host "[ReCastPDF] Upgrading pip..."
& $Py -m pip install --upgrade pip

Write-Host "[ReCastPDF] Installing core backend dependencies..."
& $Pip install -e "$Root\backend[dev]"

Write-Host "[ReCastPDF] Installing PyTorch CUDA 12.8+ for RTX 5070 (sm_120)..."
& $Pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128

Write-Host "[ReCastPDF] Installing MinerU 2.5 (with transformers VLM utils)..."
& $Pip install -U "mineru[core]" "mineru-vl-utils[transformers]"

if (Test-Path "$Root\frontend\package.json") {
    Write-Host "[ReCastPDF] Installing frontend dependencies..."
    Push-Location "$Root\frontend"
    npm install
    Pop-Location
}

Write-Host "[ReCastPDF] Environment setup complete!"
