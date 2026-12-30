param(
    [string]$Model = "qwen2.5-coder:7b",
    [switch]$InstallDependencies
)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
if ($InstallDependencies) {
    python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
python lumi_runtime.py init
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
python verify_lumi_pc.py --model $Model
exit $LASTEXITCODE
