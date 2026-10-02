param(
  [Parameter(Mandatory = $true)][string]$MsiPath,
  [Parameter(Mandatory = $true)][ValidateSet('x64', 'arm64')][string]$Architecture
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Data = Join-Path $env:ProgramData 'DoseHearth'

function Invoke-Msi([string]$Action, [string]$Path, [string]$Log) {
  Write-Host "MSI $Action $Path"
  $Process = Start-Process msiexec.exe -PassThru -ArgumentList @(
    $Action, "`"$Path`"", '/qn', '/norestart', '/l*v', "`"$Log`""
  )
  if (-not $Process.WaitForExit(180000)) {
    Get-Content $Log -Tail 80 -ErrorAction SilentlyContinue
    Stop-Process -Id $Process.Id -Force
    throw "MSI $Action did not finish within three minutes"
  }
  if ($Process.ExitCode -notin @(0, 3010)) {
    Get-Content $Log -Tail 80
    throw "MSI $Action failed with $($Process.ExitCode)"
  }
}

function Assert-Healthy([string]$Version) {
  for ($Attempt = 0; $Attempt -lt 45; $Attempt++) {
    try {
      $Response = Invoke-RestMethod http://127.0.0.1:8765/healthz -TimeoutSec 2
      if ($Response.status -eq 'ok' -and $Response.version -eq $Version) { return }
    } catch { }
    Start-Sleep -Seconds 2
  }
  Get-Content (Join-Path $Data 'logs/server.log') -Tail 80 -ErrorAction SilentlyContinue
  throw "Installed server $Version did not become healthy"
}

# The preceding clean-install test retained its state on uninstall. Move only
# this disposable CI fixture aside so the real 0.1.5 MSI starts from clean state.
if (Test-Path $Data) {
  Move-Item $Data (Join-Path $env:RUNNER_TEMP 'dosehearth-clean-install-state')
}
$Headers = @{ Authorization = "Bearer $env:GITHUB_TOKEN"; Accept = 'application/vnd.github+json' }
$Release = Invoke-RestMethod 'https://api.github.com/repos/Varun-SV/DoseHearth/releases/tags/v0.1.5' -Headers $Headers
$Assets = @($Release.assets | Where-Object { $_.name -match "windows-$Architecture.*\.msi$" })
if ($Assets.Count -ne 1) { throw 'Expected one published 0.1.5 MSI for this architecture' }
$OldMsi = Join-Path $env:RUNNER_TEMP 'dosehearth-0.1.5.msi'
$Headers.Accept = 'application/octet-stream'
Write-Host "Downloading published 0.1.5 $Architecture installer"
& curl.exe --fail --location --max-time 120 --silent --show-error `
  -H "Authorization: Bearer $env:GITHUB_TOKEN" -H 'Accept: application/octet-stream' `
  --output $OldMsi $Assets[0].url
if ($LASTEXITCODE -ne 0) { throw 'Could not download the published 0.1.5 MSI' }
Invoke-Msi '/i' $OldMsi (Join-Path $env:RUNNER_TEMP 'dosehearth-old-install.log')
# An older package may itself have broken runtime dependencies; its successful
# installation still exercises the actual MSI upgrade registration. Seed its
# historical database with the source fixture after stopping any running child.
if ((Get-Service DoseHearth).Status -eq 'Running') { Stop-Service DoseHearth }
$env:PYTHONPATH = Join-Path (Get-Location) 'server/src'
Write-Host 'Seeding the populated 0.1.5 household'
python server/tests/test_native_upgrade.py $Data
if ($LASTEXITCODE -ne 0) { throw 'Could not seed populated 0.1.5 state' }
New-Item -ItemType File (Join-Path $Data 'upgrade-retention-probe') | Out-Null

Invoke-Msi '/i' $MsiPath (Join-Path $env:RUNNER_TEMP 'dosehearth-upgrade.log')
$Version = (Get-Content VERSION -Raw).Trim()
Assert-Healthy $Version
$Status = Invoke-RestMethod http://127.0.0.1:8765/api/v1/setup/status
if (-not $Status.configured) { throw 'Upgrade lost the configured household' }
$Login = Invoke-RestMethod http://127.0.0.1:8765/api/v1/auth/login -Method Post `
  -ContentType 'application/json' -Body '{"login_name":"upgrade-probe","password":"disposable-upgrade-probe-password"}'
$Auth = @{ Authorization = "Bearer $($Login.access_token)" }
# Invoke-RestMethod emits a JSON array as one pipeline object. Wrapping the
# command in @() nests that array and makes its Count incorrectly equal one.
$Profiles = Invoke-RestMethod http://127.0.0.1:8765/api/v1/profiles -Headers $Auth
if ($Profiles.Count -ne 1 -or $Profiles[0].display_name -ne 'Retained profile') {
  throw 'Upgrade lost the retained profile'
}
# Today intentionally includes a rolling 36-hour window. Use the fixture's
# fixed historical day to verify exact dose times and the retained outcome.
$Schedule = Invoke-RestMethod `
  'http://127.0.0.1:8765/api/v1/schedule?window_start=2026-08-02T00:00:00Z&window_end=2026-08-03T00:00:00Z' `
  -Headers $Auth
if ($Schedule.Count -ne 2 -or $Schedule[0].timezone -ne 'Asia/Kolkata' `
    -or [DateTimeOffset]$Schedule[0].scheduled_at -ne [DateTimeOffset]'2026-08-02T02:30:00Z' `
    -or [DateTimeOffset]$Schedule[1].scheduled_at -ne [DateTimeOffset]'2026-08-02T14:30:00Z' `
    -or $Schedule[0].recorded_action -ne 'skipped') {
  Write-Host ($Schedule | ConvertTo-Json -Depth 5)
  throw 'Upgrade did not retain the non-UTC schedule'
}
$Backups = @(Get-ChildItem (Join-Path $Data 'backups/pre-upgrade/*.dhbackup'))
if ($Backups.Count -ne 1) { throw 'Upgrade did not produce its recovery snapshot' }
Restart-Service DoseHearth
Assert-Healthy $Version
if (-not (Test-Path (Join-Path $Data 'upgrade-retention-probe'))) { throw 'Upgrade removed retained state' }
$Run = Get-ItemProperty 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run' -Name DoseHearth
if ($Run.DoseHearth -notmatch 'DoseHearth.Controller.exe') { throw 'Tray sign-in registration is missing' }
$TrayPath = Join-Path $env:ProgramFiles 'DoseHearth Server/DoseHearth.Controller.exe'
$Tray = Start-Process $TrayPath -ArgumentList '--background' -PassThru
try {
  Start-Sleep -Seconds 3
  if ($Tray.HasExited) { throw 'Tray controller exited on startup' }
} finally {
  if (-not $Tray.HasExited) { Stop-Process -Id $Tray.Id }
}
Invoke-Msi '/x' $MsiPath (Join-Path $env:RUNNER_TEMP 'dosehearth-new-uninstall.log')
if (-not (Test-Path (Join-Path $Data 'upgrade-retention-probe'))) { throw 'Uninstall removed retained state' }
