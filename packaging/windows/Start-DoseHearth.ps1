$ErrorActionPreference = 'Stop'

$RuntimeDirectory = Join-Path $PSScriptRoot 'runtime'
$DataDirectory = Join-Path $env:LOCALAPPDATA 'DoseHearth'
$Server = Join-Path $RuntimeDirectory 'dosehearth-server.exe'
$Tray = Join-Path $RuntimeDirectory 'dosehearth-tray.exe'

if (-not (Test-Path $Server -PathType Leaf)) {
  throw "DoseHearth runtime is incomplete: $Server is missing."
}

New-Item -ItemType Directory -Force $DataDirectory | Out-Null
& $Server doctor --data-dir $DataDirectory
$Existing = Get-Process -Name 'dosehearth-server' -ErrorAction SilentlyContinue
if (-not $Existing) {
  Start-Process -FilePath $Server -ArgumentList @('serve', '--data-dir', $DataDirectory) `
    -WorkingDirectory $RuntimeDirectory -WindowStyle Hidden
}
if (Test-Path $Tray -PathType Leaf) {
  Start-Process -FilePath $Tray -WorkingDirectory $RuntimeDirectory
}
Start-Process 'http://127.0.0.1:8765'
