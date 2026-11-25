param([string]$OutputDirectory = "")
$ErrorActionPreference = "Stop"
$moduleRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $moduleRoot ".fixture-output" }
$resolvedOutput = [System.IO.Path]::GetFullPath($OutputDirectory)
$resolvedModule = [System.IO.Path]::GetFullPath($moduleRoot)
if (-not $resolvedOutput.StartsWith($resolvedModule, [System.StringComparison]::OrdinalIgnoreCase)) { throw "Fixture output must remain inside $resolvedModule" }
if (Test-Path -LiteralPath $resolvedOutput) { Remove-Item -LiteralPath $resolvedOutput -Recurse -Force }
New-Item -ItemType Directory -Path $resolvedOutput | Out-Null
$bin = Join-Path $moduleRoot "bin"; $fixtures = Join-Path $moduleRoot "fixtures"; $resources = Join-Path $moduleRoot "resources"; $documents = Join-Path $resolvedOutput "documents"
python (Join-Path $bin "discover.py") --query "EML4-ALK fusion RNA" --max-results 10 --fixture-dir $fixtures --articles (Join-Path $resolvedOutput "articles.jsonl") --events (Join-Path $resolvedOutput "discovery_events.jsonl")
python (Join-Path $bin "acquire.py") --articles (Join-Path $resolvedOutput "articles.jsonl") --fixture-dir $fixtures --documents $documents --manifest (Join-Path $resolvedOutput "acquisition_manifest.jsonl")
python (Join-Path $bin "parse_documents.py") --articles (Join-Path $resolvedOutput "articles.jsonl") --manifest (Join-Path $resolvedOutput "acquisition_manifest.jsonl") --documents $documents --output (Join-Path $resolvedOutput "parsed_articles.jsonl")
python (Join-Path $bin "extract_passages.py") --parsed (Join-Path $resolvedOutput "parsed_articles.jsonl") --output (Join-Path $resolvedOutput "passages.jsonl")
python (Join-Path $bin "extract_knowledge.py") --parsed (Join-Path $resolvedOutput "parsed_articles.jsonl") --gene-dictionary (Join-Path $resources "gene_dictionary.tsv") --entities (Join-Path $resolvedOutput "entities.jsonl") --mentions (Join-Path $resolvedOutput "mentions.jsonl") --relations (Join-Path $resolvedOutput "relations.jsonl")
python (Join-Path $bin "extract_claims.py") --entities (Join-Path $resolvedOutput "entities.jsonl") --mentions (Join-Path $resolvedOutput "mentions.jsonl") --passages (Join-Path $resolvedOutput "passages.jsonl") --output (Join-Path $resolvedOutput "claims.jsonl")
python (Join-Path $bin "extract_case_image_evidence.py") --articles (Join-Path $resolvedOutput "articles.jsonl") --manifest (Join-Path $resolvedOutput "acquisition_manifest.jsonl") --documents $documents --entities (Join-Path $resolvedOutput "entities.jsonl") --mentions (Join-Path $resolvedOutput "mentions.jsonl") --output (Join-Path $resolvedOutput "case_image_evidence.jsonl")
python (Join-Path $bin "build_knowledge_base.py") --articles (Join-Path $resolvedOutput "articles.jsonl") --events (Join-Path $resolvedOutput "discovery_events.jsonl") --manifest (Join-Path $resolvedOutput "acquisition_manifest.jsonl") --parsed (Join-Path $resolvedOutput "parsed_articles.jsonl") --passages (Join-Path $resolvedOutput "passages.jsonl") --entities (Join-Path $resolvedOutput "entities.jsonl") --mentions (Join-Path $resolvedOutput "mentions.jsonl") --relations (Join-Path $resolvedOutput "relations.jsonl") --claims (Join-Path $resolvedOutput "claims.jsonl") --case-images (Join-Path $resolvedOutput "case_image_evidence.jsonl") --query "EML4-ALK fusion RNA" --database (Join-Path $resolvedOutput "literature_knowledge.sqlite") --annotations (Join-Path $resolvedOutput "fusion_annotations.tsv") --provenance (Join-Path $resolvedOutput "provenance.json")
python (Join-Path $bin "validate_knowledge_base.py") --database (Join-Path $resolvedOutput "literature_knowledge.sqlite") --output (Join-Path $resolvedOutput "validation_report.json") --fail-on-error
if ($LASTEXITCODE -ne 0) { throw "Fixture pipeline validation failed with exit code $LASTEXITCODE" }
Write-Host "Fixture pipeline passed: $resolvedOutput"
