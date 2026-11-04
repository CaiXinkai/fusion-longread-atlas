#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="${PC_FRIA_PROJECT_ROOT:-$HOME/fusion-longread-atlas-src}"
EMAIL="${NCBI_CONTACT_EMAIL:?Set NCBI_CONTACT_EMAIL in the service environment file}"
SCREEN_PROVIDER="${LITERATURE_SCREEN_PROVIDER:-rules}"
DATE_TO="$(date -u +%F)"
DATE_FROM="$(date -u -d '1 day ago' +%F)"
OUTDIR="$PROJECT_ROOT/results/literature-daily/$DATE_TO"

mkdir -p "$OUTDIR"
cd "$PROJECT_ROOT"

nextflow run analysis/pipeline/literature_knowledge/main.nf \
  -c analysis/pipeline/literature_knowledge/nextflow.config \
  --daily true \
  --date_from "$DATE_FROM" \
  --date_to "$DATE_TO" \
  --query '("fusion gene"[Title/Abstract] OR "fusion RNA"[Title/Abstract] OR "fusion protein"[Title/Abstract] OR "chimeric RNA"[Title/Abstract] OR "chimeric gene"[Title/Abstract] OR "chimeric protein"[Title/Abstract])' \
  --max_results "${LITERATURE_DAILY_MAX_RESULTS:-1000}" \
  --screen_provider "$SCREEN_PROVIDER" \
  --email "$EMAIL" \
  --outdir "$OUTDIR" \
  -resume

