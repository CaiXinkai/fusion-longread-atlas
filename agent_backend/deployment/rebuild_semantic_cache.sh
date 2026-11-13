#!/usr/bin/env bash
set -euo pipefail

# Build the optional semantic aggregate cache without making it a prerequisite
# for the data API.  /dev/shm is deliberately used by default: it is volatile,
# but avoids slow random reads during aggregate queries.  The API falls back to
# the core SQLite release while this job is running or after a reboot.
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

CACHE_DATABASE="${SEMANTIC_CACHE_PATH:-${FUSION_SEMANTIC_DATABASE:-/dev/shm/pc-fria/semantic-aggregate.sqlite}}"
mkdir -p -- "$(dirname -- "${CACHE_DATABASE}")"
LOCK_FILE="${CACHE_DATABASE}.lock"

exec 9>"${LOCK_FILE}"
if ! flock -n 9; then
  echo "Semantic cache build is already running: ${CACHE_DATABASE}" >&2
  exit 0
fi

"${PYTHON_BIN}" "${BACKEND_DIR}/data_api/build_semantic_cache.py" \
  --source "${FUSION_DATABASE}" \
  --output "${CACHE_DATABASE}" \
  --if-stale
chmod 600 "${CACHE_DATABASE}"

# The cache is atomically replaced.  Restart only after it is ready so a
# running API switches from core fallback to the matching local cache.
systemctl --user try-restart pc-fria-data-api.service
echo "Semantic cache lifecycle completed: ${CACHE_DATABASE}"
