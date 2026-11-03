param(
    [string]$Python = "python",
    [int]$BreakpointTolerance = 10
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

& $Python (Join-Path $ScriptDir "00.prepare_gtex_normal_reference.py")
& $Python (Join-Path $ScriptDir "01.select_cancer_samples.py")
& $Python (Join-Path $ScriptDir "02.filter_cancer_only_calls.py")
& $Python (Join-Path $ScriptDir "03.annotate_external_normal.py") --breakpoint-tolerance $BreakpointTolerance
& $Python (Join-Path $ScriptDir "04.summarize_pan_cancer.py")

Write-Host "Completed cancer-only analysis with external GTEx normal annotation."
