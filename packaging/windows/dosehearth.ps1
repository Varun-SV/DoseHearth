[CmdletBinding()]
param(
    [ValidateSet("setup", "doctor", "start", "stop", "restart", "status", "logs", "update", "help")]
    [string]$Command = "help",
    [string]$HomePath = $env:DOSEHEARTH_HOME,
    [switch]$NoStart
)

$ErrorActionPreference = "Stop"
$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$PortableCompose = Join-Path $ScriptRoot "compose.yaml"
$Payload = Join-Path $ScriptRoot "dosehearth-payload.zip"

if ([string]::IsNullOrWhiteSpace($HomePath)) {
    if (Test-Path $PortableCompose) {
        $HomePath = $ScriptRoot
    } else {
        $HomePath = Join-Path $env:ProgramData "DoseHearth"
    }
}

function Fail([string]$Message) {
    throw "DoseHearth setup error: $Message"
}

function Invoke-DockerCompose([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments) {
    Push-Location $HomePath
    try {
        & docker compose @Arguments
        if ($LASTEXITCODE -ne 0) {
            Fail "docker compose exited with code $LASTEXITCODE"
        }
    } finally {
        Pop-Location
    }
}

function Assert-Runtime {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Fail "Docker Desktop is not installed or docker.exe is not on PATH."
    }
    & docker compose version *> $null
    if ($LASTEXITCODE -ne 0) {
        Fail "Docker Compose v2 is required."
    }
    & docker info *> $null
    if ($LASTEXITCODE -ne 0) {
        Fail "Docker Desktop is installed but its engine is unavailable."
    }
}

function Assert-Manifest([string]$Directory) {
    $ManifestPath = Join-Path $Directory "SHA256SUMS"
    if (-not (Test-Path $ManifestPath)) {
        Fail "SHA256SUMS is missing from $Directory"
    }
    foreach ($Line in Get-Content -LiteralPath $ManifestPath) {
        if ([string]::IsNullOrWhiteSpace($Line)) {
            continue
        }
        $Parts = $Line -split '  ', 2
        if ($Parts.Count -ne 2) {
            Fail "invalid SHA256SUMS entry: $Line"
        }
        $FilePath = Join-Path $Directory ($Parts[1] -replace '/', '\')
        if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
            Fail "checksummed payload file is missing: $($Parts[1])"
        }
        $Actual = (Get-FileHash -LiteralPath $FilePath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($Actual -ne $Parts[0].ToLowerInvariant()) {
            Fail "payload checksum verification failed for $($Parts[1])"
        }
    }
}

function Expand-Payload([switch]$Force) {
    if (-not $Force -and (Test-Path (Join-Path $HomePath "compose.yaml"))) {
        return
    }
    if (-not (Test-Path $Payload)) {
        Fail "native package payload is missing: $Payload"
    }
    $Temporary = Join-Path ([IO.Path]::GetTempPath()) ("dosehearth-" + [Guid]::NewGuid())
    New-Item -ItemType Directory -Force -Path $Temporary | Out-Null
    try {
        Expand-Archive -LiteralPath $Payload -DestinationPath $Temporary
        $Root = Get-ChildItem -LiteralPath $Temporary -Directory | Select-Object -First 1
        if (-not $Root) {
            Fail "the native package payload is empty"
        }
        Assert-Manifest $Root.FullName
        New-Item -ItemType Directory -Force -Path $HomePath | Out-Null
        Copy-Item -Path (Join-Path $Root.FullName "*") -Destination $HomePath -Recurse -Force
    } finally {
        Remove-Item -LiteralPath $Temporary -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function New-RandomHex {
    $Bytes = New-Object byte[] 32
    $Generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $Generator.GetBytes($Bytes)
    } finally {
        $Generator.Dispose()
    }
    return -join ($Bytes | ForEach-Object { $_.ToString("x2") })
}

function New-RandomBase64 {
    $Bytes = New-Object byte[] 32
    $Generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $Generator.GetBytes($Bytes)
    } finally {
        $Generator.Dispose()
    }
    return [Convert]::ToBase64String($Bytes).Replace('+', '-').Replace('/', '_')
}

function Update-EnvironmentSecrets {
    param([string]$EnvironmentPath)
    $Content = [IO.File]::ReadAllText($EnvironmentPath)
    $Values = [ordered]@{
        DOSEHEARTH_POSTGRES_ADMIN_PASSWORD = New-RandomHex
        DOSEHEARTH_RUNTIME_DATABASE_PASSWORD = New-RandomHex
        DOSEHEARTH_MIGRATION_DATABASE_PASSWORD = New-RandomHex
        DOSEHEARTH_BACKUP_DATABASE_PASSWORD = New-RandomHex
        DOSEHEARTH_RESTORE_DATABASE_PASSWORD = New-RandomHex
        DOSEHEARTH_MASTER_KEY = New-RandomBase64
        DOSEHEARTH_BACKUP_PASSPHRASE = New-RandomHex
        DOSEHEARTH_RELAY_MASTER_KEY = New-RandomBase64
        DOSEHEARTH_RELAY_CLIENT_TOKENS = New-RandomHex
    }
    $Legacy = [regex]::Match($Content, '(?m)^DOSEHEARTH_POSTGRES_PASSWORD=([^\r\n]+)')
    if ($Legacy.Success) { $Values.DOSEHEARTH_POSTGRES_ADMIN_PASSWORD = $Legacy.Groups[1].Value }
    foreach ($Name in $Values.Keys) {
        $Pattern = '(?m)^' + [regex]::Escape($Name) + '=([^\r\n]*)\r?$'
        $Existing = [regex]::Match($Content, $Pattern)
        if ($Existing.Success -and $Existing.Groups[1].Value.Trim().Length -gt 0) { continue }
        $Content = [regex]::Replace($Content, $Pattern, '')
        $Content = $Content.TrimEnd() + "`n" + $Name + '=' + $Values[$Name] + "`n"
    }
    $Temporary = $EnvironmentPath + '.tmp'
    [IO.File]::WriteAllText($Temporary, $Content, [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $Temporary -Destination $EnvironmentPath -Force
}

function Initialize-Environment {
    $EnvironmentPath = Join-Path $HomePath ".env"
    if (Test-Path $EnvironmentPath) {
        Update-EnvironmentSecrets $EnvironmentPath
        return
    }
    $Template = Join-Path $HomePath ".env.example"
    if (-not (Test-Path $Template)) {
        Fail ".env.example is missing from $HomePath"
    }
    $AdminPassword = New-RandomHex
    $RuntimePassword = New-RandomHex
    $MigrationPassword = New-RandomHex
    $BackupDatabasePassword = New-RandomHex
    $RestorePassword = New-RandomHex
    $MasterKey = New-RandomBase64
    $BackupPassphrase = New-RandomHex
    $RelayMasterKey = New-RandomBase64
    $RelayClientToken = New-RandomHex
    $Content = Get-Content -LiteralPath $Template -Raw
    $Content = $Content -replace '(?m)^DOSEHEARTH_ENV=.*$', 'DOSEHEARTH_ENV=production'
    $Content = $Content -replace '(?m)^DOSEHEARTH_POSTGRES_ADMIN_PASSWORD=.*$', "DOSEHEARTH_POSTGRES_ADMIN_PASSWORD=$AdminPassword"
    $Content = $Content -replace '(?m)^DOSEHEARTH_RUNTIME_DATABASE_PASSWORD=.*$', "DOSEHEARTH_RUNTIME_DATABASE_PASSWORD=$RuntimePassword"
    $Content = $Content -replace '(?m)^DOSEHEARTH_MIGRATION_DATABASE_PASSWORD=.*$', "DOSEHEARTH_MIGRATION_DATABASE_PASSWORD=$MigrationPassword"
    $Content = $Content -replace '(?m)^DOSEHEARTH_BACKUP_DATABASE_PASSWORD=.*$', "DOSEHEARTH_BACKUP_DATABASE_PASSWORD=$BackupDatabasePassword"
    $Content = $Content -replace '(?m)^DOSEHEARTH_RESTORE_DATABASE_PASSWORD=.*$', "DOSEHEARTH_RESTORE_DATABASE_PASSWORD=$RestorePassword"
    $Content = $Content -replace '(?m)^DOSEHEARTH_MASTER_KEY=.*$', "DOSEHEARTH_MASTER_KEY=$MasterKey"
    $Content = $Content -replace '(?m)^DOSEHEARTH_BACKUP_PASSPHRASE=.*$', "DOSEHEARTH_BACKUP_PASSPHRASE=$BackupPassphrase"
    $Content = $Content -replace '(?m)^DOSEHEARTH_RELAY_MASTER_KEY=.*$', "DOSEHEARTH_RELAY_MASTER_KEY=$RelayMasterKey"
    $Content = $Content -replace '(?m)^DOSEHEARTH_RELAY_CLIENT_TOKENS=.*$', "DOSEHEARTH_RELAY_CLIENT_TOKENS=$RelayClientToken"
    [IO.File]::WriteAllText($EnvironmentPath, $Content, [Text.UTF8Encoding]::new($false))
    Write-Host "Created $EnvironmentPath with independent random database credentials and recovery secrets."
}

function Invoke-Doctor {
    Assert-Runtime
    foreach ($RelativePath in @("compose.yaml", ".env", "deploy\Caddyfile")) {
        if (-not (Test-Path (Join-Path $HomePath $RelativePath))) {
            Fail "$RelativePath is missing from $HomePath; run setup first"
        }
    }
    Assert-Manifest $HomePath
    Initialize-Environment
    Invoke-DockerCompose config --quiet
    Write-Host "DoseHearth setup checks passed for $HomePath"
}

switch ($Command) {
    "setup" {
        Assert-Runtime
        Expand-Payload
        Initialize-Environment
        Invoke-Doctor
        if (-not $NoStart) {
            Invoke-DockerCompose up --detach --build
            Write-Host "DoseHearth started. This is a synthetic-data-only pre-alpha deployment."
        }
    }
    "doctor" { Invoke-Doctor }
    "start" { Invoke-Doctor; Invoke-DockerCompose up --detach }
    "stop" { Invoke-Doctor; Invoke-DockerCompose stop }
    "restart" { Invoke-Doctor; Invoke-DockerCompose restart }
    "status" { Invoke-Doctor; Invoke-DockerCompose ps }
    "logs" { Invoke-Doctor; Invoke-DockerCompose logs --follow --tail=200 }
    "update" {
        Invoke-Doctor
        if (Test-Path $Payload) {
            Expand-Payload -Force
            Invoke-Doctor
        }
        Invoke-DockerCompose build --pull
        Invoke-DockerCompose up --detach
    }
    default {
        Write-Host "Usage: dosehearth.ps1 {setup|doctor|start|stop|restart|status|logs|update} [-HomePath PATH] [-NoStart]"
    }
}
