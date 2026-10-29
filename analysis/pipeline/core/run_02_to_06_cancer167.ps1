param(
    [string]$Python = "python",
    [int]$BreakpointTolerance = 10
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $ScriptDir))
$BaseDir = Join-Path $ProjectRoot "analysis_WithoutNormalSample"
$WorkbookDir = Join-Path $ProjectRoot "outputs\sample_alignment_metrics"
$WorkbookCandidates = @(Get-ChildItem -LiteralPath $WorkbookDir -File -Filter "*.xlsx")
if ($WorkbookCandidates.Count -ne 1) {
    throw "Expected exactly one .xlsx workbook in $WorkbookDir; found $($WorkbookCandidates.Count)."
}
$CancerWorkbook = $WorkbookCandidates[0].FullName
$PreviousStep01 = Join-Path $ProjectRoot "analysis\result\01.recommended_ctat_ffpm0_plus_hc3"
$CancerMetadata = Join-Path $BaseDir "result\00.cancer_samples\00_cancer_sample_metadata.tsv"
$CancerStep01 = Join-Path $BaseDir "result\01.cancer167_recommended_ctat_ffpm0_plus_hc3"
$NrMetadataRoot = Join-Path $ProjectRoot "data\metadata"
$Step01Script = Join-Path $ScriptDir "03_build_standardized_fusion_keys.py"

function Invoke-PythonChecked {
    & $Python @args
    if ($LASTEXITCODE -ne 0) {
        throw "Python command failed with exit code $LASTEXITCODE."
    }
}

# Authoritative cancer inventory: 169 type=cancer rows minus the two samples
# that have no upstream calls in the current project = 167 target samples.
Invoke-PythonChecked (Join-Path $ScriptDir "02_select_cancer_samples.py") `
    --sample-workbook $CancerWorkbook `
    --step01-dir $PreviousStep01 `
    --exclude-sample SRR22522007 `
    --exclude-sample SRR22522009

# Rebuild Step 01 from the existing NR metadata for all 167 cancer samples.
# This does not rerun CTAT or BAM alignment.
Invoke-PythonChecked $Step01Script `
    $ProjectRoot `
    $CancerStep01 `
    --sample-metadata $CancerMetadata `
    --nr-metadata-root $NrMetadataRoot `
    --min-isoform-reads 3 `
    --singleton-min-reads 3 `
    --parent-min-reads 3 `
    --recurrent-min-reads 2 `
    --recurrent-cell-lines 2 `
    --technical-libraries 2 `
    --ctat-min-ref-reads 1 `
    --ctat-min-nonref-reads 2 `
    --ctat-min-ffpm 0 `
    --ctat-max-promiscuity 10 `
    --ctat-min-pct-dominant 20 `
    --hotspot-breakpoint-fraction 0.70 `
    --hotspot-extreme-quantile 0.999 `
    --hotspot-extreme-min-entropy 0.80

# Refresh availability against the newly rebuilt cancer-only Step 01 so the
# downstream denominators report 167 rather than the previous 93-sample audit.
Invoke-PythonChecked (Join-Path $ScriptDir "02_select_cancer_samples.py") `
    --sample-workbook $CancerWorkbook `
    --step01-dir $CancerStep01 `
    --exclude-sample SRR22522007 `
    --exclude-sample SRR22522009

Invoke-PythonChecked (Join-Path $ScriptDir "04_filter_cancer_only_calls.py") `
    --step01-dir $CancerStep01
Invoke-PythonChecked (Join-Path $ScriptDir "05_annotate_external_normal.py") `
    --breakpoint-tolerance $BreakpointTolerance
Invoke-PythonChecked (Join-Path $ScriptDir "06_summarize_pan_cancer.py")

Write-Host "Completed Step 01 filtering and cancer-only summarization for 167 cancer samples."
