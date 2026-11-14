#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "Usage: $0 INCOMING_DATABASE CANONICAL_DATABASE PRIVATE_ENV" >&2
  exit 2
fi

incoming="$1"
canonical="$2"
private_env="$3"

[[ -f "$incoming" && ! -L "$incoming" ]] || { echo "Incoming database is missing or is a symlink" >&2; exit 2; }
[[ -f "$private_env" && ! -L "$private_env" ]] || { echo "Private environment file is missing or is a symlink" >&2; exit 2; }

set -a
# shellcheck disable=SC1090
source "$private_env"
set +a

: "${PYTHON_BIN:?PYTHON_BIN must be set in private.env}"
: "${FUSION_DATABASE:?FUSION_DATABASE must be set in private.env}"

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
agent_dir="$(cd -- "$script_dir/.." && pwd -P)"

"$PYTHON_BIN" - "$incoming" <<'PY'
import sqlite3
import sys

path = sys.argv[1]
uri = f"file:{path}?mode=ro&immutable=1"
with sqlite3.connect(uri, uri=True) as db:
    integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
    version = db.execute(
        "SELECT schema_version FROM pipeline_run ORDER BY created_at DESC LIMIT 1"
    ).fetchone()[0]
    objects = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')"
    )}
required = {
    "annotation_source", "entity_annotation", "v_evidence_graph_node",
    "v_evidence_graph_edge", "v_gene_pair_evidence_summary",
    "gene_function_annotation",
}
if integrity != "ok" or tuple(map(int, version.split("."))) < (1, 4, 0) or required - objects:
    raise SystemExit("Incoming database failed schema 1.4 integrity validation")
print(f"Validated incoming database schema {version}.")
PY

canonical_dir="$(cd -- "$(dirname -- "$canonical")" && pwd -P)"
incoming_abs="$(cd -- "$(dirname -- "$incoming")" && pwd -P)/$(basename -- "$incoming")"
canonical_abs="$canonical_dir/$(basename -- "$canonical")"
live_dir="$(cd -- "$(dirname -- "$FUSION_DATABASE")" && pwd -P)"
live_abs="$live_dir/$(basename -- "$FUSION_DATABASE")"

stamp="$(date +%Y%m%d-%H%M%S)"
backup="${canonical_abs}.pre-1.4.0-${stamp}.bak"
canonical_tmp="${canonical_abs}.incoming-${stamp}.tmp"
live_tmp="${live_abs}.incoming-${stamp}.tmp"

restart_services() {
  systemctl --user restart pc-fria-data-api pc-fria-agent >/dev/null 2>&1 || true
}
trap restart_services EXIT

systemctl --user stop pc-fria-agent pc-fria-data-api

if [[ -f "$canonical_abs" ]]; then
  cp -p -- "$canonical_abs" "$backup"
fi
cp -- "$incoming_abs" "$canonical_tmp"
chmod 600 "$canonical_tmp"
mv -- "$canonical_tmp" "$canonical_abs"

if [[ "$live_abs" != "$canonical_abs" ]]; then
  cp -- "$canonical_abs" "$live_tmp"
  chmod 600 "$live_tmp"
  mv -- "$live_tmp" "$live_abs"
fi

systemctl --user restart pc-fria-data-api
sleep 10
systemctl --user restart pc-fria-agent
sleep 20
trap - EXIT

"$PYTHON_BIN" "$agent_dir/check_data_api_ready.py"
"$PYTHON_BIN" "$agent_dir/deployment/check_private_stack.py"

# The old cache is intentionally rejected by release identity until this
# non-blocking rebuild completes.  Do not delay a database deployment for a
# potentially slow read from the incoming core volume.
systemctl --user start --no-block pc-fria-semantic-cache.service >/dev/null 2>&1 || true

echo "Database update complete."
echo "Canonical: $canonical_abs"
echo "Live: $live_abs"
[[ -f "$backup" ]] && echo "Recoverable backup: $backup"
echo "Semantic cache refresh was requested in the background."
