#!/usr/bin/env bash
set -euo pipefail

# Build a local immutable full-core snapshot without making startup depend on
# it.  The API safely falls back to FUSION_DATABASE while this runs.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${1:-${SCRIPT_DIR}/private.env}"

[[ -f "${ENV_FILE}" ]] || { echo "Missing environment file: ${ENV_FILE}" >&2; exit 2; }
set -a
# shellcheck disable=SC1090
source "${ENV_FILE}"
set +a

: "${PYTHON_BIN:?PYTHON_BIN is required}"
: "${FUSION_DATABASE:?FUSION_DATABASE is required}"
[[ -x "${PYTHON_BIN}" ]] || { echo "Python is not executable: ${PYTHON_BIN}" >&2; exit 2; }
[[ -r "${FUSION_DATABASE}" ]] || { echo "Core database is not readable: ${FUSION_DATABASE}" >&2; exit 2; }

SNAPSHOT_DATABASE="${LOCAL_CORE_SNAPSHOT_PATH:-${FUSION_LOCAL_DATABASE:-/dev/shm/pc-fria/fusion-longread-core.sqlite}}"
mkdir -p -- "$(dirname -- "${SNAPSHOT_DATABASE}")"
LOCK_FILE="${SNAPSHOT_DATABASE}.lock"
exec 9>"${LOCK_FILE}"
if ! flock -n 9; then
  echo "Local core snapshot build is already running: ${SNAPSHOT_DATABASE}" >&2
  exit 0
fi

"${PYTHON_BIN}" "${BACKEND_DIR}/data_api/build_local_core_snapshot.py" \
  --source "${FUSION_DATABASE}" --output "${SNAPSHOT_DATABASE}" --if-stale
chmod 600 "${SNAPSHOT_DATABASE}"

# Adopt it only after its release identity was verified by the builder.
systemctl --user try-restart pc-fria-data-api.service
echo "Local core snapshot lifecycle completed: ${SNAPSHOT_DATABASE}"
