#!/usr/bin/env bash
# One-time deployment of the locally audited, SHA256-verified immutable SQLite.
set -euo pipefail

root=/data4/cxk/PC-FRIA_database
source_db="$root/incoming/fusion_longread_core.sqlite"
canonical="$root/fusion_longread_core.sqlite"
live="$root/incoming/fusion_longread_core-1.4.0.literature-auto-filtered-20261103-075113.sqlite"
release=releases/20261130-isoform-evidence
expected=16cdd57722800a61e3106509f495db87fe8738c18f029bb56c347324b5fd80ef

cd "$root"
test -f "$source_db" && test ! -L "$source_db"
test -f "$canonical" && test ! -L "$canonical"
test -f "$live" && test ! -L "$live"
test -d "$release"
test "$(stat -c %d "$source_db")" = "$(stat -c %d "$canonical")"
test "$(stat -c %d "$source_db")" = "$(stat -c %d "$live")"
printf '%s  %s\n' "$expected" "$source_db" | sha256sum -c -

stamp=$(date +%Y%m%d-%H%M%S)
old_release=$(readlink current)
canonical_backup="$canonical.pre-isoform-$stamp.bak"
live_backup="$live.pre-isoform-$stamp.bak"
test ! -e "$canonical_backup"
test ! -e "$live_backup"

rollback() {
  echo 'Deployment failed; restoring previous database and release.' >&2
  systemctl --user stop pc-fria-data-api pc-fria-agent || true
  test ! -e "$canonical_backup" || { rm -f -- "$canonical"; mv -- "$canonical_backup" "$canonical"; }
  test ! -e "$live_backup" || { rm -f -- "$live"; mv -- "$live_backup" "$live"; }
  ln -s "$old_release" current.rollback
  mv -Tf current.rollback current
  systemctl --user restart pc-fria-data-api pc-fria-agent || true
}
trap rollback ERR

systemctl --user stop pc-fria-data-api pc-fria-agent
mv -- "$canonical" "$canonical_backup"
mv -- "$live" "$live_backup"
# Both services open the database immutable/read-only. Hard links preserve the
# verified bytes without another multi-hour copy on the overloaded disk.
ln -- "$source_db" "$canonical"
ln -- "$source_db" "$live"
chmod 600 "$canonical"
ln -s "$release" current.next
mv -Tf current.next current
systemctl --user restart pc-fria-data-api pc-fria-agent
sleep 10
systemctl --user is-active --quiet pc-fria-data-api
systemctl --user is-active --quiet pc-fria-agent
set -a
# shellcheck disable=SC1091
source "$root/config/private.env"
set +a
/home/cxk/fusion-agent-env/bin/python current/agent_backend/check_data_api_ready.py
trap - ERR
echo "Deployment complete: $(readlink -f current)"
echo "Recoverable database backups: $canonical_backup $live_backup"
