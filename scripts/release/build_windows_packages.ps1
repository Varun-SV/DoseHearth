param(
  [Parameter(Mandatory = $true)][string]$Version,
  [Parameter(Mandatory = $true)][int]$BuildNumber,
  [Parameter(Mandatory = $true)][ValidateSet('x64', 'arm64')][string]$Architecture,
  [Parameter(Mandatory = $true)][string]$RuntimeDirectory,
  [Parameter(Mandatory = $true)][string]$OutputDirectory
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$RuntimeDirectory = (Resolve-Path $RuntimeDirectory).Path
New-Item -ItemType Directory -Force $OutputDirectory | Out-Null
$OutputDirectory = (Resolve-Path $OutputDirectory).Path
$Stage = Join-Path $OutputDirectory 'windows-stage'
Remove-Item $Stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force (Join-Path $Stage 'runtime') | Out-Null
Copy-Item (Join-Path $RuntimeDirectory '*') (Join-Path $Stage 'runtime') -Recurse

$Rid = "win-$Architecture"

# The service host is a small supervisor so Windows can run DoseHearth as a
# real service that starts at boot, rather than only when someone signs in.
dotnet publish (Join-Path $RepoRoot 'packaging/windows/service-host/DoseHearth.Service.csproj') `
  --configuration Release --runtime $Rid `
  --output (Join-Path $Stage 'service-host')
if ($LASTEXITCODE -ne 0) { throw 'Publishing the Windows service host failed.' }
Copy-Item (Join-Path $Stage 'service-host/DoseHearth.Service.exe') (Join-Path $Stage 'runtime')
Remove-Item (Join-Path $Stage 'service-host') -Recurse -Force

# The controller is intentionally a separate per-user process. A Windows
# service cannot own a notification-area icon in a signed-in user's session.
dotnet publish (Join-Path $RepoRoot 'packaging/windows/controller/DoseHearth.Controller.csproj') `
  --configuration Release --runtime $Rid `
  --output (Join-Path $Stage 'controller')
if ($LASTEXITCODE -ne 0) { throw 'Publishing the Windows tray controller failed.' }
Copy-Item (Join-Path $Stage 'controller/DoseHearth.Controller.exe') (Join-Path $Stage 'runtime')
Remove-Item (Join-Path $Stage 'controller') -Recurse -Force

Copy-Item (Join-Path $RepoRoot 'packaging/windows/Start-DoseHearth.ps1') $Stage
Copy-Item (Join-Path $RepoRoot 'packaging/README-NATIVE.md') $Stage
Copy-Item (Join-Path $RepoRoot 'LICENSE.md') $Stage
Copy-Item (Join-Path $RepoRoot 'packaging/windows/DoseHearth.wxs') $Stage
Copy-Item (Join-Path $RepoRoot 'packaging/windows/DoseHearth.en-us.wxl') $Stage
Copy-Item (Join-Path $RepoRoot 'packaging/windows/license.rtf') $Stage
Copy-Item (Join-Path $RepoRoot 'packaging/branding') $Stage -Recurse

$CertificateBase64 = $env:WINDOWS_SIGNING_CERTIFICATE_BASE64
$CertificatePassword = $env:WINDOWS_SIGNING_CERTIFICATE_PASSWORD
if (($CertificateBase64 -and -not $CertificatePassword) -or
    ($CertificatePassword -and -not $CertificateBase64)) {
  throw 'Both Windows signing secrets must be configured together.'
}
$Signed = [bool]($CertificateBase64 -and $CertificatePassword)
$Label = if ($Signed) { '' } else { '-UNSIGNED' }
if (-not $Signed) {
  Copy-Item (Join-Path $RepoRoot 'packaging/EARLY-RELEASE-NOTICE.md') $Stage
}

if ($Signed) {
  $Pfx = Join-Path $env:RUNNER_TEMP 'dosehearth-signing.pfx'
  [IO.File]::WriteAllBytes($Pfx, [Convert]::FromBase64String($CertificateBase64))
  $SignTool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin" `
    -Filter signtool.exe -Recurse | Sort-Object FullName -Descending | Select-Object -First 1
  if (-not $SignTool) { throw 'signtool.exe was not found.' }
  Get-ChildItem (Join-Path $Stage 'runtime') -Filter '*.exe' | ForEach-Object {
    & $SignTool.FullName sign /fd SHA256 /td SHA256 /tr http://timestamp.digicert.com `
      /f $Pfx /p $CertificatePassword $_.FullName
  }
}

$PortableRoot = Join-Path $OutputDirectory "DoseHearth-Server-$Version-windows-$Architecture$Label"
Remove-Item $PortableRoot -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $PortableRoot | Out-Null
Copy-Item (Join-Path $Stage 'runtime') $PortableRoot -Recurse
# The tray controller manages the installed Windows service and ProgramData
# configuration, so do not put it in the standalone portable archive.
Remove-Item (Join-Path $PortableRoot 'runtime/DoseHearth.Controller.exe') -Force
Copy-Item (Join-Path $Stage 'Start-DoseHearth.ps1') $PortableRoot
Copy-Item (Join-Path $Stage 'README-NATIVE.md') $PortableRoot
Copy-Item (Join-Path $Stage 'LICENSE.md') $PortableRoot
if (-not $Signed) { Copy-Item (Join-Path $Stage 'EARLY-RELEASE-NOTICE.md') $PortableRoot }
$Zip = "$PortableRoot.zip"
Compress-Archive -Path (Join-Path $PortableRoot '*') -DestinationPath $Zip -CompressionLevel Optimal

$MsiVersion = & python (Join-Path $RepoRoot 'scripts/release/versioning.py') emit `
  --version $Version --build-number $BuildNumber |
  Where-Object { $_ -like 'msi_version=*' } |
  ForEach-Object { $_.Substring('msi_version='.Length) }
$WxsPath = Join-Path $Stage 'DoseHearth.wxs'
$Wxs = (Get-Content $WxsPath -Raw).Replace('@@VERSION@@', $MsiVersion)
[IO.File]::WriteAllText($WxsPath, $Wxs, [Text.UTF8Encoding]::new($false))

# WiX v7 requires an explicit OSMF EULA acceptance gesture. DoseHearth does
# not accept legal terms implicitly from CI, so keep the installer builder on
# the latest pre-OSMF major that supports this v4 authoring model.
$WixVersion = '5.0.2'
dotnet tool install --tool-path (Join-Path $Stage '.wix') wix --version $WixVersion
if ($LASTEXITCODE -ne 0) { throw 'Installing the WiX build tool failed.' }
$Wix = Join-Path $Stage '.wix/wix.exe'
$Msi = Join-Path $OutputDirectory "DoseHearth-Server-$Version-windows-$Architecture$Label.msi"
Push-Location $Stage
try {
  # Keep the extension cache local to this staging directory so repeated CI
  # builds do not depend on or mutate per-runner global state.
  & $Wix extension add "WixToolset.UI.wixext/$WixVersion"
  if ($LASTEXITCODE -ne 0) { throw 'Installing the WiX UI extension failed.' }
  & $Wix build -arch $Architecture -ext WixToolset.UI.wixext `
    -loc DoseHearth.en-us.wxl -out $Msi DoseHearth.wxs
  if ($LASTEXITCODE -ne 0) { throw 'Building the Windows MSI failed.' }
} finally {
  Pop-Location
}

if ($Signed) {
  & $SignTool.FullName sign /fd SHA256 /td SHA256 /tr http://timestamp.digicert.com `
    /f $Pfx /p $CertificatePassword $Msi
  Remove-Item $Pfx -Force
}

Remove-Item $PortableRoot -Recurse -Force
Remove-Item $Stage -Recurse -Force
