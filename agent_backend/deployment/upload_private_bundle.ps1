param(
    [string]$ProjectRoot = "",
    [string]$Server = "121.192.178.228",
    [string]$User = "cxk",
    [string]$RemoteRoot = "/data4/cxk/PC-FRIA_database"
)

$ErrorActionPreference = "Stop"
$scriptDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
    $ProjectRoot = Join-Path $scriptDirectory "..\.."
}
$resolvedProject = (Resolve-Path -LiteralPath $ProjectRoot).Path
if (-not (Test-Path -LiteralPath (Join-Path $resolvedProject "agent_backend"))) {
    throw "agent_backend was not found under $resolvedProject"
}
if (-not (Test-Path -LiteralPath (Join-Path $resolvedProject "docs"))) {
    throw "docs was not found under $resolvedProject"
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$archiveName = "pc-fria-agent-$stamp.tar.gz"
$tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
$archivePath = [IO.Path]::GetFullPath((Join-Path $tempRoot $archiveName))
if (-not $archivePath.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to create an archive outside the temporary directory"
}

try {
    Push-Location $resolvedProject
    try {
        tar -czf $archivePath `
            --exclude="agent_backend/.venv" `
            --exclude="agent_backend/deployment/private.env" `
            --exclude="agent_backend/__pycache__" `
            --exclude="*/__pycache__" `
            --exclude="*.pyc" `
            --exclude="*.sqlite" `
            --exclude="*.db" `
            agent_backend docs
        if ($LASTEXITCODE -ne 0) { throw "tar failed" }
    }
    finally {
        Pop-Location
    }

    $target = "$User@$Server"
    ssh $target "mkdir -p '$RemoteRoot/incoming' '$RemoteRoot/releases' '$RemoteRoot/config'"
    if ($LASTEXITCODE -ne 0) { throw "Could not prepare the remote upload directory" }
    scp $archivePath "${target}:$RemoteRoot/incoming/$archiveName"
    if ($LASTEXITCODE -ne 0) { throw "scp failed" }

    Write-Host "Upload complete. Archive: $RemoteRoot/incoming/$archiveName"
    Write-Host "Next, log in with: ssh $target"
}
finally {
    if ((Test-Path -LiteralPath $archivePath) -and
        $archivePath.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $archivePath -Force
    }
}
