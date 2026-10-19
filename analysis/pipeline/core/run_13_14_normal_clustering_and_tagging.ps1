param(
    [string]$Python = "python",
    [int]$CoordinateTolerance = 5
)
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "../../..")).Path
$Core = Join-Path $Root "analysis/pipeline/core"
$Out = Join-Path $Root "analysis_WithoutNormalSample/result/04.normal_longread_annotation"
$NormalCluster = Join-Path $Out "01.normal_standardized_fusion_keys"
$TagOut = Join-Path $Out "02.cancer_isoform_normal_tags"
$NormalManifest = Join-Path $Out "00_normal_sample_metadata.tsv"
$CancerIsoforms = Join-Path $Root "analysis_WithoutNormalSample/result/01.cancer167_recommended_ctat_ffpm0_plus_hc3/01_high_confidence_isoforms.tsv.gz"

New-Item -ItemType Directory -Force -Path $Out,$NormalCluster,$TagOut | Out-Null

& $Python (Join-Path $Core "13_prepare_normal_sample_metadata.py") `
  --normal-tags (Join-Path $Root "data_normal/sample_cell_line_tag.csv") `
  --canonical-metadata (Join-Path $Root "analysis/result/00.sample_metadata/00_sample_metadata.tsv") `
  --output $NormalManifest
if ($LASTEXITCODE -ne 0) { throw "Normal manifest preparation failed" }

# Same step-03 filtering and representative-constrained clustering used for
# cancer samples. FFPM=0 matches the current cancer167 recommended build.
& $Python (Join-Path $Core "03_build_standardized_fusion_keys.py") `
  $Root $NormalCluster `
  --sample-metadata $NormalManifest `
  --nr-metadata-root (Join-Path $Root "data/metadata") `
  --nr-metadata-root (Join-Path $Root "data_normal/metadata") `
  --coordinate-tolerance $CoordinateTolerance `
  --ctat-min-ffpm 0
if ($LASTEXITCODE -ne 0) { throw "Normal clustering failed" }

& $Python (Join-Path $Core "14_tag_cancer_isoforms_with_normal.py") `
  --cancer-isoforms $CancerIsoforms `
  --normal-isoforms (Join-Path $NormalCluster "01_high_confidence_isoforms.tsv.gz") `
  --core-script (Join-Path $Core "03_build_standardized_fusion_keys.py") `
  --output-dir $TagOut `
  --coordinate-tolerance $CoordinateTolerance
if ($LASTEXITCODE -ne 0) { throw "Cancer/normal matching failed" }

Write-Host "Completed normal clustering and cancer isoform tagging: $Out"
