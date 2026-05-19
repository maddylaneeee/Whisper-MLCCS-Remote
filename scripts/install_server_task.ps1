param(
    [string]$TaskName = "Whisper-MLCCS-Remote",
    [int]$Port = 8765,
    [switch]$ResetKeys
)

$ErrorActionPreference = "Stop"

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Please run this script as Administrator."
}

$Root = $PSScriptRoot
$Exe = Join-Path $Root "Whisper-MLCCS-Remote-Server.exe"
if (-not (Test-Path -LiteralPath $Exe)) {
    throw "Server executable not found: $Exe"
}
Set-Location -LiteralPath $Root

$ConfigDir = Join-Path $Root "server\config"
$KeysFile = Join-Path $ConfigDir "keys.txt"
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null

& $Exe init

if ($ResetKeys -and (Test-Path -LiteralPath $KeysFile)) {
    Remove-Item -LiteralPath $KeysFile -Force
}

$existingCount = 0
if (Test-Path -LiteralPath $KeysFile) {
    $existingCount = (Get-Content -LiteralPath $KeysFile | Where-Object { $_.Trim() }).Count
}

for ($i = $existingCount; $i -lt 10; $i++) {
    & $Exe key generate | Out-Null
}

$Action = New-ScheduledTaskAction -Execute $Exe -Argument "serve" -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Whisper-MLCCS-Remote host service" -Force | Out-Null

Get-Process | Where-Object { $_.Path -eq $Exe } | Stop-Process -Force -ErrorAction SilentlyContinue
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 4

Write-Host "Whisper-MLCCS-Remote server installed and started."
Write-Host "Listen URL: https://<server-ip>:$Port"
Write-Host "Keys file: $KeysFile"
Write-Host "Generated/available keys:"
Get-Content -LiteralPath $KeysFile
