#!/usr/bin/env bash
# User-level entrypoint for systemd and manual daily literature updates.
set -euo pipefail

PROJECT_ROOT="${PC_FRIA_PROJECT_ROOT:-$HOME/fusion-longread-atlas-src}"
LOCK_FILE="${PC_FRIA_DAILY_LOCK_FILE:-$HOME/.config/pc-fria/literature-daily.lock}"
JAVA_HOME="${JAVA_HOME:-$HOME/miniconda3/envs/neo4j-env/lib/jvm}"
NEXTFLOW_BIN="${NEXTFLOW_BIN:-$HOME/bin/nextflow}"

export JAVA_HOME
export PATH="$HOME/fusion-agent-env/bin:$HOME/bin:$JAVA_HOME/bin:$HOME/miniconda3/bin:/usr/local/bin:/usr/bin:/bin"

if [[ ! -x "$NEXTFLOW_BIN" ]]; then
  NEXTFLOW_BIN="$(command -v nextflow || true)"
fi
if [[ -z "$NEXTFLOW_BIN" || ! -x "$NEXTFLOW_BIN" ]]; then
  echo "ERROR: Nextflow was not found. Set NEXTFLOW_BIN or install it at $HOME/bin/nextflow." >&2
  exit 127
fi
export NEXTFLOW_BIN

mkdir -p "$(dirname "$LOCK_FILE")" "$PROJECT_ROOT/results/literature-daily/logs"
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "Another PC-FRIA daily literature update is already running."
  exit 0
fi

NEO4J_BIN="${NEO4J_BIN:-$HOME/neo4j-pc-fria/bin/neo4j}"

# A running Neo4j can be managed by an earlier user-service instance.
# The Bolt listener is the authoritative readiness check for this workflow.
neo4j_bolt_ready() {
  (exec 3<>/dev/tcp/127.0.0.1/7687) >/dev/null 2>&1
}
if [[ -x "$NEO4J_BIN" ]] && ! neo4j_bolt_ready; then
  "$NEO4J_BIN" start
  for _ in $(seq 1 30); do
    sleep 2
    neo4j_bolt_ready && break
  done
fi

if [[ -x "$NEO4J_BIN" ]] && ! neo4j_bolt_ready; then
  echo "ERROR: Neo4j is unavailable; daily import was not started." >&2
  exit 1
fi

cd "$PROJECT_ROOT"
exec /usr/bin/bash analysis/pipeline/literature_knowledge/deployment/run_daily_literature.sh

