#!/usr/bin/env bash
# Install or refresh the user-level daily literature timer without sudo.
set -euo pipefail

PROJECT_ROOT="${PC_FRIA_PROJECT_ROOT:-$HOME/fusion-longread-atlas-src}"
UNIT_DIR="$HOME/.config/systemd/user"
DEPLOYMENT_DIR="$PROJECT_ROOT/analysis/pipeline/literature_knowledge/deployment"
ENV_FILE="$HOME/.config/pc-fria/literature-daily.env"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "ERROR: missing required environment file: $ENV_FILE" >&2
  exit 2
fi

mkdir -p "$UNIT_DIR"
install -m 644 "$DEPLOYMENT_DIR/pc-fria-literature-daily.service" "$UNIT_DIR/pc-fria-literature-daily.service"
install -m 644 "$DEPLOYMENT_DIR/pc-fria-literature-daily.timer" "$UNIT_DIR/pc-fria-literature-daily.timer"
rm -rf "$UNIT_DIR/pc-fria-literature-daily.service.d"

systemctl --user daemon-reload
systemctl --user reset-failed pc-fria-literature-daily.service || true
systemctl --user enable --now pc-fria-literature-daily.timer
systemctl --user list-timers pc-fria-literature-daily.timer --all

