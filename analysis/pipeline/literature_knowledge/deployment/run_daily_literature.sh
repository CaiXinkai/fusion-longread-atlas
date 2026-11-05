#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="${PC_FRIA_PROJECT_ROOT:-$HOME/fusion-longread-atlas-src}"
EMAIL="${NCBI_CONTACT_EMAIL:?Set NCBI_CONTACT_EMAIL in the service environment file}"
SCREEN_PROVIDER="${LITERATURE_SCREEN_PROVIDER:-rules}"
DATE_TO="${LITERATURE_DATE_TO:-$(date -u +%F)}"
DATE_FROM="${LITERATURE_DATE_FROM:-$(date -u -d '1 day ago' +%F)}"
OUTDIR="$PROJECT_ROOT/results/literature-daily/$DATE_TO"
INDEX_DB="${LITERATURE_DAILY_DATABASE:-$PROJECT_ROOT/results/literature-daily/daily_updates.sqlite}"

mkdir -p "$OUTDIR"
cd "$PROJECT_ROOT"

nextflow run analysis/pipeline/literature_knowledge/main.nf \
  -c analysis/pipeline/literature_knowledge/nextflow.config \
  --daily true \
  --date_from "$DATE_FROM" \
  --date_to "$DATE_TO" \
  --query '("fusion gene"[Title/Abstract] OR "fusion RNA"[Title/Abstract] OR "fusion protein"[Title/Abstract] OR "chimeric RNA"[Title/Abstract] OR "chimeric gene"[Title/Abstract] OR "chimeric protein"[Title/Abstract])' \
  --max_results "${LITERATURE_DAILY_MAX_RESULTS:-0}" \
  --screen_provider "$SCREEN_PROVIDER" \
  --email "$EMAIL" \
  --neo4j_export "${LITERATURE_NEO4J_EXPORT:-true}" \
  --rag_embedding_model "${RAG_EMBEDDING_MODEL:-bge-m3}" \
  --core_database "${FUSION_DATABASE:-}" \
  --outdir "$OUTDIR" \
  -resume

python analysis/pipeline/literature_knowledge/bin/merge_daily_index.py \
  --input "$OUTDIR/daily_updates.sqlite" \
  --database "$INDEX_DB"

