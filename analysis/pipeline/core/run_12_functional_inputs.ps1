param(
    [string]$Python = "python",
    [int]$MinSequenceNt = 60,
    [int]$MinArmNt = 30,
    [double]$MaxNFraction = 0.0
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Step12 = Join-Path $ScriptDir "12_prepare_functional_inputs.py"

& $Python $Step12 `
    --min-sequence-nt $MinSequenceNt `
    --min-arm-nt $MinArmNt `
    --max-n-fraction $MaxNFraction

if ($LASTEXITCODE -ne 0) {
    throw "Functional-input preparation failed with exit code $LASTEXITCODE."
}

Write-Host "Prepared structural-QC-passed fusion isoforms for ORF and protein annotation."
