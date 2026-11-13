#!/usr/bin/env bash
set -euo pipefail

UNIT_DIR="${HOME}/.config/systemd/user"
systemctl --user disable --now pc-fria-agent.service pc-fria-data-api.service pc-fria-semantic-cache.service 2>/dev/null || true
rm -f -- "${UNIT_DIR}/pc-fria-agent.service" "${UNIT_DIR}/pc-fria-data-api.service" "${UNIT_DIR}/pc-fria-semantic-cache.service"
systemctl --user daemon-reload
echo "Removed PC-FRIA user services. The environment file and database were not deleted."
