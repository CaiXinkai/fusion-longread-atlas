param(
    [string]$ProjectRoot = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)),
    [string]$OutputDir = ""
)

$ErrorActionPreference = "Stop"

if (-not $OutputDir) {
    $OutputDir = Join-Path $ProjectRoot "analysis\result\01.experiment_retain_all_eligible"
}

$Step01 = Join-Path $ProjectRoot "analysis\script\01.build_standardized_fusion_keys.py"

# Experimental sensitivity analysis. Keep the same CTAT-style local admission,
# artifact screens, coordinate clustering, and strong-hotspot removal as the
# recommended workflow, but bypass subsequent isoform support/recurrence HC gates.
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
    --hotspot-extreme-min-entropy 0.80 `
    --retain-all-eligible-isoforms

if ($LASTEXITCODE -ne 0) {
    throw "Experimental Step 01 failed with exit code $LASTEXITCODE"
}
