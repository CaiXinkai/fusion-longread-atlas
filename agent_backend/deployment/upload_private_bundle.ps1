param(
    [string]$ProjectRoot = "",
    [string]$Server = "121.192.178.228",
    [string]$User = "cxk",
    [string]$RemoteRoot = "/data4/cxk/PC-FRIA_database",
    [switch]$IncludeDatabase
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

    $deployScript = Join-Path $resolvedProject "agent_backend\deployment\deploy_private_update.sh"
    scp $deployScript "${target}:$RemoteRoot/incoming/deploy_private_update.sh"
    if ($LASTEXITCODE -ne 0) { throw "Could not upload the deployment script" }

    $databaseName = ""
    if ($IncludeDatabase) {
        $databasePath = Join-Path $resolvedProject "analysis\database\fusion_longread_core.sqlite"
        if (-not (Test-Path -LiteralPath $databasePath -PathType Leaf)) {
            throw "Database was not found: $databasePath"
        }
        $databaseName = "fusion_longread_core-$stamp.sqlite"
        scp $databasePath "${target}:$RemoteRoot/incoming/$databaseName"
        if ($LASTEXITCODE -ne 0) { throw "Database upload failed" }
    }

    Write-Host "Upload complete. Archive: $RemoteRoot/incoming/$archiveName"
    if ($IncludeDatabase) {
        Write-Host "Database: $RemoteRoot/incoming/$databaseName"
        Write-Host "Deploy with:"
        Write-Host "ssh $target bash '$RemoteRoot/incoming/deploy_private_update.sh' '$RemoteRoot/incoming/$archiveName' '$RemoteRoot/incoming/$databaseName' '$RemoteRoot'"
    }
    else {
        Write-Host "No database was uploaded. For this gene-label update, rerun with -IncludeDatabase."
    }
}
finally {
    if ((Test-Path -LiteralPath $archivePath) -and
        $archivePath.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $archivePath -Force
    }
}
