#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="${PC_FRIA_PROJECT_ROOT:-$HOME/fusion-longread-atlas-src}"
ENV_FILE="${PC_FRIA_LITERATURE_ENV:-$HOME/.config/pc-fria/literature-daily.env}"
START_YEAR="${LITERATURE_FULL_START_YEAR:-1900}"
END_YEAR="${LITERATURE_FULL_END_YEAR:-$(date -u +%Y)}"
TODAY="$(date -u +%F)"
LOCK_FILE="${LITERATURE_FULL_LOCK_FILE:-$HOME/.config/pc-fria/literature-full-history.lock}"

if [[ -f "$ENV_FILE" ]]; then
  set -a
  source "$ENV_FILE"
  set +a
fi

export PATH="$HOME/bin:$HOME/fusion-agent-env/bin:$HOME/miniconda3/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
export LITERATURE_DAILY_MAX_RESULTS=0
export LITERATURE_RESUME=true

mkdir -p "$(dirname "$LOCK_FILE")" "$PROJECT_ROOT/results/literature-full-history/logs"
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "Another full-history literature import is already running." >&2
  exit 0
fi

for year in $(seq "$START_YEAR" "$END_YEAR"); do
  date_from="${year}-01-01"
  date_to="${year}-12-31"
  if [[ "$year" == "$(date -u +%Y)" ]]; then
    date_to="$TODAY"
  fi
  echo "[$(date -u +%FT%TZ)] Importing PubMed EDAT window ${date_from}..${date_to} without a result limit"
  export LITERATURE_DATE_FROM="$date_from"
  export LITERATURE_DATE_TO="$date_to"
  bash "$PROJECT_ROOT/analysis/pipeline/literature_knowledge/deployment/run_daily_literature.sh"
done

echo "[$(date -u +%FT%TZ)] Full-history literature import completed."
