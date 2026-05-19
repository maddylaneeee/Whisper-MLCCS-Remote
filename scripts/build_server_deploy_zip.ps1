param(
    [string]$Output = "deploy\Whisper-MLCCS-Remote-Server-Deploy.zip"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Stage = Join-Path $Root "deploy\server-package"
$OutPath = Join-Path $Root $Output

if (Test-Path -LiteralPath $Stage) {
    Remove-Item -LiteralPath $Stage -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $Stage | Out-Null

Copy-Item -LiteralPath (Join-Path $Root "dist\Whisper-MLCCS-Remote-Server.exe") -Destination $Stage -Force
Copy-Item -LiteralPath (Join-Path $Root "scripts\install_server_task.ps1") -Destination $Stage -Force
Copy-Item -LiteralPath (Join-Path $Root "LICENSE") -Destination $Stage -Force
Copy-Item -LiteralPath (Join-Path $Root "README.md") -Destination $Stage -Force

New-Item -ItemType Directory -Force -Path (Join-Path $Stage "server\runtime") | Out-Null
Copy-Item -LiteralPath (Join-Path $Root "server\runtime\bin") -Destination (Join-Path $Stage "server\runtime") -Recurse -Force
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "server\config"), (Join-Path $Stage "server\cert"), (Join-Path $Stage "server\data\jobs") | Out-Null

if (Test-Path -LiteralPath $OutPath) {
    Remove-Item -LiteralPath $OutPath -Force
}
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $OutPath) | Out-Null
$Tar = Get-Command tar.exe -ErrorAction SilentlyContinue
if ($Tar) {
    Push-Location -LiteralPath $Stage
    try {
        & $Tar.Source -a -cf $OutPath *
    }
    finally {
        Pop-Location
    }
}
else {
    Compress-Archive -Path (Join-Path $Stage "*") -DestinationPath $OutPath -CompressionLevel Optimal
}
Write-Host "Created $OutPath"
