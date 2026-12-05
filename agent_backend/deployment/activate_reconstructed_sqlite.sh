#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 4 ]]; then
  echo "Usage: $0 CORE_SQLITE LOCAL_SNAPSHOT SEMANTIC_CACHE HEALTH_URL" >&2
  exit 2
fi
core="$(realpath "$1")"
local_snapshot="$(realpath "$2")"
semantic="$(realpath "$3")"
health_url="$4"
service=pc-fria-data-api.service
dropin="$HOME/.config/systemd/user/$service.d"
config="$dropin/zz-reconstructed-sqlite.conf"
env_file="$dropin/reconstructed-sqlite.env"

[[ -s "$core" && -s "$local_snapshot" && -s "$semantic" ]]
[[ ! -e "$config" && ! -e "$env_file" ]]
umask 077
printf 'FUSION_DATABASE=%s\nFUSION_LOCAL_DATABASE=%s\nFUSION_SEMANTIC_DATABASE=%s\n' \
  "$core" "$local_snapshot" "$semantic" > "$env_file"
printf '[Service]\nEnvironmentFile=%s\n' "$env_file" > "$config"

rollback() {
  trap - ERR
  mv -- "$config" "$config.disabled"
  systemctl --user daemon-reload
  systemctl --user restart "$service"
}
trap rollback ERR
systemctl --user daemon-reload
systemctl --user restart "$service"
for _ in {1..30}; do
  if health="$(curl -fsS --max-time 2 "$health_url")"; then
    python3 -c 'import json,sys
h=json.loads(sys.argv[1])
assert h["local_core_cache"]["status"] == "active"
assert h["semantic_cache"]["status"] == "active"' "$health"
    pid="$(systemctl --user show "$service" -p MainPID --value)"
    tr '\000' '\n' < "/proc/$pid/environ" | grep -Fx "FUSION_DATABASE=$core"
    tr '\000' '\n' < "/proc/$pid/environ" | grep -Fx "FUSION_LOCAL_DATABASE=$local_snapshot"
    tr '\000' '\n' < "/proc/$pid/environ" | grep -Fx "FUSION_SEMANTIC_DATABASE=$semantic"
    trap - ERR
    echo "$health"
    exit 0
  fi
  sleep 1
done
rollback
exit 1
