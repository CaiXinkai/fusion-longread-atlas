param(
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$DatabaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AnalysisDir = Split-Path -Parent $DatabaseDir
$ProjectRoot = Split-Path -Parent $AnalysisDir
$Builder = Join-Path $DatabaseDir "build_fusion_database.py"
$Exporter = Join-Path $DatabaseDir "export_public_site_data.py"
$SequenceImporter = Join-Path $DatabaseDir "import_isoform_sequences.py"

& $Python $Builder $ProjectRoot --force
if ($LASTEXITCODE -ne 0) {
    throw "Database build failed with exit code $LASTEXITCODE."
}

& $Python $SequenceImporter
if ($LASTEXITCODE -ne 0) {
    throw "Isoform sequence import failed with exit code $LASTEXITCODE."
}

& $Python $Exporter
if ($LASTEXITCODE -ne 0) {
    throw "Public-site export failed with exit code $LASTEXITCODE."
}

Write-Host "Rebuilt the cancer-only database and refreshed docs/data/fusion-atlas.json."
