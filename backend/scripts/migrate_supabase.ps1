$ErrorActionPreference = "Stop"

$backendRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $backendRoot ".venv\Scripts\python.exe"
$alembicPath = Join-Path $backendRoot ".venv\Scripts\alembic.exe"

if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw "Backend virtual-environment Python was not found."
}
if (-not (Test-Path -LiteralPath $alembicPath)) {
    throw "Alembic was not found in the backend virtual environment."
}

$dbHost = "aws-0-ap-southeast-1.pooler.supabase.com"
$dbUser = "postgres.fofhpcruwquapdfqhmee"
$dbName = "postgres"
$dbPort = 5432
$securePassword = $null
$passwordBuffer = [IntPtr]::Zero
$plainPassword = $null
$connectionDetails = $null
$databaseUrl = $null
$originalDatabaseUrl = [Environment]::GetEnvironmentVariable(
    "DATABASE_URL",
    "Process"
)
$originalLocation = Get-Location

try {
    $securePassword = Read-Host "Supabase database password" -AsSecureString
    if ($securePassword.Length -eq 0) {
        throw "The database password cannot be empty."
    }

    $passwordBuffer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR(
        $securePassword
    )
    $plainPassword = [Runtime.InteropServices.Marshal]::PtrToStringBSTR(
        $passwordBuffer
    )

    $connectionDetails = @{
        username = $dbUser
        password = $plainPassword
        host = $dbHost
        port = $dbPort
        database = $dbName
    } | ConvertTo-Json -Compress

    $pythonCode = @'
import json
import sys

from sqlalchemy.engine import URL

parts = json.load(sys.stdin)
url = URL.create(
    drivername='postgresql+psycopg',
    username=parts['username'],
    password=parts['password'],
    host=parts['host'],
    port=parts['port'],
    database=parts['database'],
)
sys.stdout.write(url.render_as_string(hide_password=False))
'@

    $databaseUrl = $connectionDetails | & $pythonPath -c $pythonCode
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($databaseUrl)) {
        throw "Could not safely build the Supabase database URL."
    }

    $atSignCount = ([regex]::Matches([string]$databaseUrl, "@")).Count
    if ($atSignCount -ne 1) {
        throw "The generated database URL does not have exactly one @ separator."
    }

    Write-Host "DATABASE_URL (masked): postgresql+psycopg://$($dbUser):****@$($dbHost):$($dbPort)/$($dbName)"
    [Environment]::SetEnvironmentVariable(
        "DATABASE_URL",
        [string]$databaseUrl,
        "Process"
    )

    Push-Location $backendRoot
    try {
        & $alembicPath upgrade head
        if ($LASTEXITCODE -ne 0) {
            throw "alembic upgrade head failed with exit code $LASTEXITCODE."
        }
    }
    finally {
        Pop-Location
    }
}
finally {
    [Environment]::SetEnvironmentVariable(
        "DATABASE_URL",
        $originalDatabaseUrl,
        "Process"
    )

    if ($passwordBuffer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordBuffer)
    }
    if ($null -ne $securePassword) {
        $securePassword.Dispose()
    }

    $plainPassword = $null
    $connectionDetails = $null
    $databaseUrl = $null
    $pythonCode = $null
    Set-Location $originalLocation
}
