#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="${PC_FRIA_PROJECT_ROOT:-$HOME/fusion-longread-atlas-src}"
EMAIL="${NCBI_CONTACT_EMAIL:?Set NCBI_CONTACT_EMAIL in the service environment file}"
SCREEN_PROVIDER="${LITERATURE_SCREEN_PROVIDER:-rules}"
CLAIM_EXTRACTOR="${LITERATURE_CLAIM_EXTRACTOR:-rules}"
NEUROSYMBOLIC_PROVIDER="${NEUROSYMBOLIC_PROVIDER:-deepseek}"
NEUROSYMBOLIC_MAX_PASSAGES_PER_ARTICLE="${NEUROSYMBOLIC_MAX_PASSAGES_PER_ARTICLE:-3}"
NEUROSYMBOLIC_DISCOVERY_MAX_PASSAGES_PER_ARTICLE="${NEUROSYMBOLIC_DISCOVERY_MAX_PASSAGES_PER_ARTICLE:-3}"
DATE_TO="${LITERATURE_DATE_TO:-$(date -u +%F)}"
DATE_FROM="${LITERATURE_DATE_FROM:-$(date -u -d '1 day ago' +%F)}"
OUTDIR="$PROJECT_ROOT/results/literature-daily/$DATE_TO"
INDEX_DB="${LITERATURE_DAILY_DATABASE:-$PROJECT_ROOT/results/literature-daily/daily_updates.sqlite}"
GENE_DICTIONARY="${LITERATURE_GENE_DICTIONARY:-$PROJECT_ROOT/analysis/pipeline/literature_knowledge/resources/gene_dictionary.tsv}"

if [[ ! -f "$GENE_DICTIONARY" ]]; then
  echo "ERROR: gene dictionary not found: $GENE_DICTIONARY" >&2
  echo "Set LITERATURE_GENE_DICTIONARY to the versioned HGNC TSV." >&2
  exit 2
fi

if [[ "$CLAIM_EXTRACTOR" != "rules" && "$CLAIM_EXTRACTOR" != "neurosymbolic" ]]; then
  echo "ERROR: LITERATURE_CLAIM_EXTRACTOR must be rules or neurosymbolic." >&2
  exit 2
fi
if ! [[ "$NEUROSYMBOLIC_MAX_PASSAGES_PER_ARTICLE" =~ ^[1-9][0-9]*$ ]]; then
  echo "ERROR: NEUROSYMBOLIC_MAX_PASSAGES_PER_ARTICLE must be a positive integer." >&2
  exit 2
fi
if ! [[ "$NEUROSYMBOLIC_DISCOVERY_MAX_PASSAGES_PER_ARTICLE" =~ ^[1-9][0-9]*$ ]]; then
  echo "ERROR: NEUROSYMBOLIC_DISCOVERY_MAX_PASSAGES_PER_ARTICLE must be a positive integer." >&2
  exit 2
fi

mkdir -p "$OUTDIR"
cd "$PROJECT_ROOT"

RESUME_ARGS=()
if [[ "${LITERATURE_RESUME:-true}" == "true" ]]; then
  RESUME_ARGS=(-resume)
fi

NEXTFLOW_BIN="${NEXTFLOW_BIN:-$(command -v nextflow || true)}"
if [[ -z "$NEXTFLOW_BIN" || ! -x "$NEXTFLOW_BIN" ]]; then
  echo "ERROR: nextflow was not found; set NEXTFLOW_BIN or add it to PATH." >&2
  exit 127
fi

"$NEXTFLOW_BIN" run analysis/pipeline/literature_knowledge/main.nf \
  -c analysis/pipeline/literature_knowledge/nextflow.config \
  --daily true \
  --date_from "$DATE_FROM" \
  --date_to "$DATE_TO" \
  --query '(cancer[Title/Abstract] OR tumor*[Title/Abstract] OR tumour*[Title/Abstract] OR neoplasm*[Title/Abstract]) AND ("fusion gene*"[Title/Abstract] OR "fusion RNA*"[Title/Abstract] OR "fusion transcript*"[Title/Abstract] OR "chimeric gene*"[Title/Abstract] OR "chimeric RNA*"[Title/Abstract] OR "chimeric transcript*"[Title/Abstract])' \
  --max_results "${LITERATURE_DAILY_MAX_RESULTS:-0}" \
  --screen_provider "$SCREEN_PROVIDER" \
  --claim_extractor "$CLAIM_EXTRACTOR" \
  --neurosymbolic_provider "$NEUROSYMBOLIC_PROVIDER" \
  --neurosymbolic_max_passages_per_article "$NEUROSYMBOLIC_MAX_PASSAGES_PER_ARTICLE" \
  --neurosymbolic_discovery_max_passages_per_article "$NEUROSYMBOLIC_DISCOVERY_MAX_PASSAGES_PER_ARTICLE" \
  --email "$EMAIL" \
  --gene_dictionary "$GENE_DICTIONARY" \
  --neo4j_export "${LITERATURE_NEO4J_EXPORT:-true}" \
  --rag_embedding_model "${RAG_EMBEDDING_MODEL:-bge-m3}" \
  --core_database "${FUSION_DATABASE:-}" \
  --outdir "$OUTDIR" \
  "${RESUME_ARGS[@]}"

python analysis/pipeline/literature_knowledge/bin/merge_daily_index.py \
  --input "$OUTDIR/daily_updates.sqlite" \
  --database "$INDEX_DB"


