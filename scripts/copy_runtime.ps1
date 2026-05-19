param(
    [string]$Source = "D:\MLCCSapps\Whisper-MLCCS\dist\bin",
    [switch]$Overwrite
)

$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $PSScriptRoot
$argsList = @("-m", "whisper_mlccs_remote.server.cli", "runtime-copy", $Source)
if ($Overwrite) {
    $argsList += "--overwrite"
}
python @argsList

