#!/usr/bin/env bash
set -euo pipefail

# Install private services under the current Linux account without administrator privileges.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${1:-${SCRIPT_DIR}/private.env}"
UNIT_DIR="${HOME}/.config/systemd/user"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "Missing environment file: ${ENV_FILE}" >&2
  exit 1
fi
ENV_FILE="$(cd -- "$(dirname -- "${ENV_FILE}")" && pwd)/$(basename -- "${ENV_FILE}")"
mode="$(stat -c '%a' "${ENV_FILE}")"
if (( (8#${mode} & 8#077) != 0 )); then
  echo "Environment file must not be readable by group/others: chmod 600 ${ENV_FILE}" >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "${ENV_FILE}"
set +a
: "${PYTHON_BIN:?PYTHON_BIN is required}"
: "${FUSION_DATABASE:?FUSION_DATABASE is required}"
: "${DATA_API_TOKEN:?DATA_API_TOKEN is required}"
[[ -x "${PYTHON_BIN}" ]] || { echo "Python is not executable" >&2; exit 1; }
[[ -r "${FUSION_DATABASE}" ]] || { echo "Database is not readable" >&2; exit 1; }
[[ "${AGENT_HOST:-127.0.0.1}" == "127.0.0.1" ]] || { echo "AGENT_HOST must be 127.0.0.1" >&2; exit 1; }

mkdir -p "${UNIT_DIR}"
cat > "${UNIT_DIR}/pc-fria-data-api.service" <<EOF
[Unit]
Description=PC-FRIA read-only data API

[Service]
Type=simple
WorkingDirectory=${BACKEND_DIR}
EnvironmentFile=${ENV_FILE}
Environment=FUSION_LOCAL_DATABASE=/dev/shm/pc-fria/fusion-longread-core.sqlite
Environment=FUSION_SEMANTIC_DATABASE=/dev/shm/pc-fria/semantic-aggregate.sqlite
ExecStart=${PYTHON_BIN} ${BACKEND_DIR}/run_data_api.py
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
EOF

cat > "${UNIT_DIR}/pc-fria-semantic-cache.service" <<EOF
[Unit]
Description=PC-FRIA local semantic aggregate cache

[Service]
Type=oneshot
WorkingDirectory=${BACKEND_DIR}
EnvironmentFile=${ENV_FILE}
Environment=SEMANTIC_CACHE_PATH=/dev/shm/pc-fria/semantic-aggregate.sqlite
ExecStart=${BACKEND_DIR}/deployment/rebuild_semantic_cache.sh ${ENV_FILE}
Nice=10
TimeoutStartSec=infinity
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
EOF

cat > "${UNIT_DIR}/pc-fria-local-core-cache.service" <<EOF
[Unit]
Description=PC-FRIA local immutable core database snapshot

[Service]
Type=oneshot
WorkingDirectory=${BACKEND_DIR}
EnvironmentFile=${ENV_FILE}
Environment=LOCAL_CORE_SNAPSHOT_PATH=/dev/shm/pc-fria/fusion-longread-core.sqlite
ExecStart=${BACKEND_DIR}/deployment/rebuild_local_core_snapshot.sh ${ENV_FILE}
Nice=10
TimeoutStartSec=infinity
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
EOF

cat > "${UNIT_DIR}/pc-fria-agent.service" <<EOF
[Unit]
Description=PC-FRIA private Skill Agent
After=pc-fria-data-api.service
Requires=pc-fria-data-api.service

[Service]
Type=simple
WorkingDirectory=${BACKEND_DIR}
EnvironmentFile=${ENV_FILE}
ExecStart=${BACKEND_DIR}/run_private_qwen.sh
Restart=on-failure
RestartSec=10
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
EOF

chmod 600 "${UNIT_DIR}/pc-fria-data-api.service" "${UNIT_DIR}/pc-fria-agent.service" "${UNIT_DIR}/pc-fria-semantic-cache.service" "${UNIT_DIR}/pc-fria-local-core-cache.service"
systemctl --user daemon-reload
systemctl --user enable --now pc-fria-data-api.service pc-fria-agent.service
systemctl --user enable pc-fria-semantic-cache.service
systemctl --user enable pc-fria-local-core-cache.service
# Building a fresh cache can take much longer than service installation.  Keep
# the API available on its core-database fallback while this background job
# builds (or validates) the cache.
systemctl --user start --no-block pc-fria-semantic-cache.service
systemctl --user start --no-block pc-fria-local-core-cache.service
echo "Installed user services. Check with: systemctl --user status pc-fria-data-api pc-fria-agent pc-fria-semantic-cache pc-fria-local-core-cache"
