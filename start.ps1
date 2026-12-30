$ErrorActionPreference = "Stop"

$Root = $PSScriptRoot
$CacheDir = Join-Path $Root ".cache"
$Py = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $Py)) {
    throw "Virtual environment not found at $Py. Run .\scripts\setup_env.ps1 first."
}

# Pin all runtime caches to E: drive
New-Item -ItemType Directory -Force -Path "$CacheDir\tmp","$CacheDir\mineru" | Out-Null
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
$env:PYTHONPATH = "$Root\backend"

$Port = 8765
$Url = "http://127.0.0.1:$Port"

# Build frontend automatically if dist is missing
$DistIndex = Join-Path $Root "frontend\dist\index.html"
if (-not (Test-Path $DistIndex) -and (Test-Path "$Root\frontend\package.json")) {
    Write-Host "[ReCastPDF] Building frontend bundle..."
    Push-Location "$Root\frontend"
    npm run build
    Pop-Location
}

Write-Host "[ReCastPDF] Starting ReCastPDF Workbench at $Url ..."
Start-Job -ScriptBlock {
    param($u)
    Start-Sleep -Seconds 2
    Start-Process $u
} -ArgumentList $Url | Out-Null

Push-Location "$Root\backend"
& $Py -m uvicorn app.main:app --host 127.0.0.1 --port $Port
Pop-Location
