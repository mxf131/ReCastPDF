$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$CacheDir = Join-Path $Root ".cache"
$Py = Join-Path $Root ".venv\Scripts\python.exe"

New-Item -ItemType Directory -Force -Path `
    "$CacheDir\hf", "$CacheDir\modelscope", "$CacheDir\torch", "$CacheDir\typst", "$Root\vendor\typst" | Out-Null

$env:HF_HOME = "$CacheDir\hf"
$env:MODELSCOPE_CACHE = "$CacheDir\modelscope"
$env:TORCH_HOME = "$CacheDir\torch"
$env:MINERU_HOME = "$CacheDir\mineru"
$env:MINERU_MODEL_SOURCE = "modelscope"
$env:MINERU_MODEL__SOURCE = "modelscope"
$env:TYPST_PACKAGE_CACHE_PATH = "$CacheDir\typst"

Write-Host "[ReCastPDF] Pre-caching MiTeX Typst package into $Root\vendor\typst ..."
& $Py -c @"
import pathlib, typst
vendor = pathlib.Path(r'$Root\vendor\typst')
vendor.mkdir(parents=True, exist_ok=True)
src = '#import "@preview/mitex:0.2.7": *\n#mitex("E = mc^2")\n'
tmp = vendor / '_warmup.typ'
tmp.write_text(src, encoding='utf-8')
typst.compile(str(tmp), package_cache_path=str(vendor))
tmp.unlink(missing_ok=True)
print('MiTeX cached successfully at:', vendor)
"@

Write-Host "[ReCastPDF] Downloading MinerU models from ModelScope into $CacheDir\modelscope ..."
$MineruDownload = Join-Path $Root ".venv\Scripts\mineru-models-download.exe"
if (Test-Path $MineruDownload) {
    & $MineruDownload -s modelscope -m all
} else {
    Write-Host "[ReCastPDF] mineru-models-download CLI not found; models will auto-download on first MinerU run via ModelScope."
}

Write-Host "[ReCastPDF] Model & package pre-cache complete!"
