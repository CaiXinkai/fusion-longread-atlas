param(
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $ScriptDir))
$Builder = Join-Path $ScriptDir "09_build_fusion_database.py"
$MetricSync = Join-Path $ScriptDir "00c_sync_alignment_metrics.py"
$Exporter = Join-Path $ScriptDir "11_export_public_site_data.py"
$SequenceImporter = Join-Path $ScriptDir "10_import_isoform_sequences.py"
$NormalImporter = Join-Path $ScriptDir "15_import_normal_isoform_tags.py"
$ExternalAnnotationImporter = Join-Path $ScriptDir "16_import_external_annotations.py"
$ExternalAnnotations = Join-Path $ProjectRoot "analysis/database/external_annotations.tsv"
$Reporter = Join-Path $ProjectRoot "analysis/database/generate_database_report.py"
$ReportDirectory = Join-Path $ProjectRoot "outputs/database-report"
$Database = Join-Path $ProjectRoot "analysis/database/fusion_longread_core.sqlite"
$NormalTagDirectory = Join-Path $ProjectRoot "analysis/result/04.normal_longread_annotation/02.cancer_isoform_normal_tags"
$NormalAnnotations = Join-Path $NormalTagDirectory "cancer_isoforms.normal_tagged.tsv.gz"
$NormalEvidence = Join-Path $NormalTagDirectory "cancer_normal_isoform_match_evidence.tsv.gz"

& $Python $MetricSync
if ($LASTEXITCODE -ne 0) {
    throw "Alignment-metric synchronization failed with exit code $LASTEXITCODE."
}

if (Test-Path -LiteralPath $Database) {
    $Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $Backup = Join-Path (Split-Path -Parent $Database) "fusion_longread_core.pre-schema-upgrade-$Stamp.sqlite"
    Copy-Item -LiteralPath $Database -Destination $Backup
    Write-Host "Recoverable database backup: $Backup"
}

& $Python $Builder $ProjectRoot --force
if ($LASTEXITCODE -ne 0) {
    throw "Database build failed with exit code $LASTEXITCODE."
}

& $Python $SequenceImporter
if ($LASTEXITCODE -ne 0) {
    throw "Isoform sequence import failed with exit code $LASTEXITCODE."
}

if ((Test-Path -LiteralPath $NormalAnnotations) -and (Test-Path -LiteralPath $NormalEvidence)) {
    & $Python $NormalImporter --database $Database --annotations $NormalAnnotations `
        --evidence $NormalEvidence --no-backup
    if ($LASTEXITCODE -ne 0) {
        throw "Normal-evidence import failed with exit code $LASTEXITCODE."
    }
} else {
    throw "Normal-evidence outputs are missing; refusing to publish a database with silently lost normal tags."
}

if (Test-Path -LiteralPath $ExternalAnnotations) {
    & $Python $ExternalAnnotationImporter --database $Database --input $ExternalAnnotations `
        --source-id "project-curated" --source-name "PC-FRIA project-curated annotations" `
        --source-version "1" --source-license "project-internal"
    if ($LASTEXITCODE -ne 0) {
        throw "External-annotation import failed with exit code $LASTEXITCODE."
    }
} else {
    Write-Host "No external_annotations.tsv found; annotation coverage remains explicitly zero."
}

New-Item -ItemType Directory -Force -Path $ReportDirectory | Out-Null
& $Python $Reporter $Database `
    --json (Join-Path $ReportDirectory "database-report.json") `
    --markdown (Join-Path $ReportDirectory "database-report.md") `
    --fail-on-quality-error
if ($LASTEXITCODE -ne 0) {
    throw "Database quality report failed with exit code $LASTEXITCODE."
}

& $Python $Exporter
if ($LASTEXITCODE -ne 0) {
    throw "Public-site export failed with exit code $LASTEXITCODE."
}

Write-Host "Rebuilt the cancer-only database and refreshed docs/data/fusion-atlas.json."
