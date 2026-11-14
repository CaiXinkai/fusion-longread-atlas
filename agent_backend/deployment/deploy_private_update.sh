#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "Usage: $0 CODE_ARCHIVE INCOMING_DATABASE REMOTE_ROOT" >&2
  exit 2
fi

archive="$1"
incoming_database="$2"
remote_root="$3"
[[ -f "$archive" && ! -L "$archive" ]] || { echo "Code archive is missing or is a symlink" >&2; exit 2; }
[[ -f "$incoming_database" && ! -L "$incoming_database" ]] || { echo "Database is missing or is a symlink" >&2; exit 2; }
[[ -d "$remote_root" && ! -L "$remote_root" ]] || { echo "Remote root is invalid" >&2; exit 2; }

remote_root="$(cd -- "$remote_root" && pwd -P)"
incoming_root="$remote_root/incoming"
archive_abs="$(cd -- "$(dirname -- "$archive")" && pwd -P)/$(basename -- "$archive")"
database_abs="$(cd -- "$(dirname -- "$incoming_database")" && pwd -P)/$(basename -- "$incoming_database")"
case "$archive_abs" in "$incoming_root"/*) ;; *) echo "Archive must be under $incoming_root" >&2; exit 2;; esac
case "$database_abs" in "$incoming_root"/*) ;; *) echo "Database must be under $incoming_root" >&2; exit 2;; esac

env_file="$remote_root/agent_backend/deployment/private.env"
[[ -f "$env_file" && ! -L "$env_file" ]] || { echo "Missing private.env: $env_file" >&2; exit 2; }
set -a
# shellcheck disable=SC1090
source "$env_file"
set +a
: "${PYTHON_BIN:?PYTHON_BIN must be set in private.env}"
: "${FUSION_DATABASE:?FUSION_DATABASE must be set in private.env}"

stamp="$(date +%Y%m%d-%H%M%S)"
stage="$remote_root/releases/stage-$stamp"
backup="$remote_root/releases/backup-$stamp"
mkdir -p "$stage" "$backup" "$remote_root/config"
tar -xzf "$archive_abs" -C "$stage"
[[ -f "$stage/agent_backend/data_api/app.py" ]] || { echo "Invalid archive: data API missing" >&2; exit 2; }
[[ -f "$stage/docs/data/fusion-atlas.json" ]] || { echo "Invalid archive: public data missing" >&2; exit 2; }
[[ -f "$stage/agent_backend/deployment/update_database_snapshot.sh" ]] || { echo "Invalid archive: database updater missing" >&2; exit 2; }

"$PYTHON_BIN" -m py_compile "$stage/agent_backend/data_api/app.py" "$stage/agent_backend/data_api/repository.py"
"$PYTHON_BIN" - "$database_abs" <<'PY'
import sqlite3
import sys
uri = f"file:{sys.argv[1]}?mode=ro&immutable=1"
with sqlite3.connect(uri, uri=True) as db:
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise SystemExit("Incoming database failed integrity_check")
    objects = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')"
    )}
    missing = {"gene_function_annotation", "annotation_source", "gene_pair"} - objects
    if missing:
        raise SystemExit(f"Incoming database is missing: {sorted(missing)}")
    count = db.execute("SELECT COUNT(*) FROM gene_function_annotation").fetchone()[0]
    if count == 0:
        raise SystemExit("Incoming database contains no gene function annotations")
    print(f"Validated {count} gene function annotations.")
PY

cp -p -- "$env_file" "$remote_root/config/private.env-$stamp"
systemctl --user stop pc-fria-agent pc-fria-data-api

rollback() {
  echo "Deployment failed; restoring previous code." >&2
  rm -rf -- "$remote_root/agent_backend" "$remote_root/docs"
  [[ -d "$backup/agent_backend" ]] && mv -- "$backup/agent_backend" "$remote_root/agent_backend"
  [[ -d "$backup/docs" ]] && mv -- "$backup/docs" "$remote_root/docs"
  systemctl --user daemon-reload || true
  systemctl --user restart pc-fria-data-api pc-fria-agent || true
}
trap rollback ERR

[[ ! -e "$remote_root/agent_backend" || -d "$remote_root/agent_backend" ]] || { echo "agent_backend target is invalid" >&2; exit 2; }
[[ ! -e "$remote_root/docs" || -d "$remote_root/docs" ]] || { echo "docs target is invalid" >&2; exit 2; }
[[ -d "$remote_root/agent_backend" ]] && mv -- "$remote_root/agent_backend" "$backup/agent_backend"
[[ -d "$remote_root/docs" ]] && mv -- "$remote_root/docs" "$backup/docs"
mv -- "$stage/agent_backend" "$remote_root/agent_backend"
mv -- "$stage/docs" "$remote_root/docs"
cp -p -- "$remote_root/config/private.env-$stamp" "$remote_root/agent_backend/deployment/private.env"
chmod 600 "$remote_root/agent_backend/deployment/private.env"

bash "$remote_root/agent_backend/deployment/update_database_snapshot.sh" \
  "$database_abs" \
  "$remote_root/fusion_longread_core.sqlite" \
  "$remote_root/agent_backend/deployment/private.env"

trap - ERR
rm -rf -- "$stage"
echo "Private update completed. Recoverable code backup: $backup"
