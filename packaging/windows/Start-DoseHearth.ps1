$ErrorActionPreference = 'Stop'

$RuntimeDirectory = Join-Path $PSScriptRoot 'runtime'
$DataDirectory = Join-Path $env:LOCALAPPDATA 'DoseHearth'
$Server = Join-Path $RuntimeDirectory 'dosehearth-server.exe'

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

$AdminUrl = (& $Server network url --data-dir $DataDirectory).Trim()
if (-not $AdminUrl) {
  $AdminUrl = 'http://127.0.0.1:8765'
}
Start-Process $AdminUrl
