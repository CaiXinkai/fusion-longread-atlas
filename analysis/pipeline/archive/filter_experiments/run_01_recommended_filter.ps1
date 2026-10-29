param(
    [string]$ProjectRoot = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)),
    [string]$OutputDir = ""
)

$ErrorActionPreference = "Stop"

if (-not $OutputDir) {
    $OutputDir = Join-Path $ProjectRoot "analysis\result\01.recommended_ctat_ffpm0_plus_hc3"
}

$Step01 = Join-Path $ProjectRoot "analysis\script\01.build_standardized_fusion_keys.py"

# Evidence is deliberately split into two levels:
#   1. CTAT-style sample-local admission: reference-splice >=1 read,
#      non-reference-splice >=2 reads, FFPM disabled, and promiscuity 10/20%.
#   2. Main-analysis HC: singleton >=3 reads or recurrence with >=2 local reads.
# Reconstructed FFPM is disabled because NR-support/BAM-mapped-reads is not
# CTAT's original LR_FFPM and creates a depth-dependent read threshold.
& python $Step01 `
    $ProjectRoot `
    $OutputDir `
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

if ($LASTEXITCODE -ne 0) {
    throw "Step 01 failed with exit code $LASTEXITCODE"
}
