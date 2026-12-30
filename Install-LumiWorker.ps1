param(
    [switch]$Remote,
    [switch]$Remove
)
$ErrorActionPreference = "Stop"
$TaskName = "Lumi Local Worker"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    exit
}
$Python = (Get-Command python.exe -ErrorAction Stop).Source
$Script = Join-Path $PSScriptRoot "lumi_runtime.py"
if (!(Test-Path -LiteralPath $Script)) { throw "Lumi runtime not found" }
& $Python $Script init
if ($LASTEXITCODE -ne 0) { throw "Lumi initialization failed" }
$Arguments = '"' + $Script + '" worker'
if ($Remote) { $Arguments += " --remote" }
$Action = New-ScheduledTaskAction -Execute $Python -Argument $Arguments -WorkingDirectory $PSScriptRoot
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
$Principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Principal $Principal -Settings $Settings -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Output "Lumi worker registered under the current user."
