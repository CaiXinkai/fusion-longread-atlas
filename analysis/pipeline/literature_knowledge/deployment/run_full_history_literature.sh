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

USER_JAVA_HOME="${PC_FRIA_JAVA_HOME:-$HOME/miniconda3/envs/neo4j-env/lib/jvm}"
if [[ -x "$USER_JAVA_HOME/bin/java" ]]; then
  export JAVA_HOME="$USER_JAVA_HOME"
  export JAVA_CMD="$USER_JAVA_HOME/bin/java"
elif command -v java >/dev/null 2>&1; then
  export JAVA_CMD="$(command -v java)"
  export JAVA_HOME="$(cd "$(dirname "$JAVA_CMD")/.." && pwd)"
else
  echo "ERROR: Java 17 or later is required; set PC_FRIA_JAVA_HOME in $ENV_FILE" >&2
  exit 1
fi

export PATH="$HOME/bin:$HOME/fusion-agent-env/bin:$JAVA_HOME/bin:$HOME/miniconda3/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
export LITERATURE_DAILY_MAX_RESULTS=0
export LITERATURE_RESUME=true
export RAG_EMBEDDING_BATCH_SIZE="${RAG_EMBEDDING_BATCH_SIZE:-8}"
export RAG_EMBEDDING_TIMEOUT="${RAG_EMBEDDING_TIMEOUT:-600}"
export RAG_EMBEDDING_RETRIES="${RAG_EMBEDDING_RETRIES:-3}"
export RAG_EMBEDDING_RETRY_BACKOFF="${RAG_EMBEDDING_RETRY_BACKOFF:-5}"

java_major="$($JAVA_CMD -version 2>&1 | awk -F'[\".]' '/version/ {print $2; exit}')"
if [[ ! "$java_major" =~ ^[0-9]+$ ]] || (( java_major < 17 || java_major > 26 )); then
  echo "ERROR: Java 17 through 26 is required; selected $JAVA_CMD reports major version ${java_major:-unknown}" >&2
  exit 1
fi
echo "Using Java $java_major from $JAVA_CMD"
echo "Embedding settings: batch=$RAG_EMBEDDING_BATCH_SIZE timeout=${RAG_EMBEDDING_TIMEOUT}s retries=$RAG_EMBEDDING_RETRIES"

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

