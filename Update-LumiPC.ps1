param(
    [Parameter(Mandatory=$true)][string]$ExpectedCommit,
    [string]$Model = "qwen2.5-coder:7b",
    [switch]$Update,
    [switch]$InstallDependencies
)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$arguments = @("update_lumi_pc.py", "--expected-commit", $ExpectedCommit, "--model", $Model)
if ($Update) { $arguments += "--update" }
if ($InstallDependencies) { $arguments += "--install-dependencies" }
python @arguments
exit $LASTEXITCODE
