#!/usr/bin/env bash
# Disposable synthetic PostgreSQL 16 experiment; never accepts a database DSN.
set -euo pipefail
id="agent-pitr-$(cat /proc/sys/kernel/random/uuid)"
src="$id-source"
dst="$id-recovery"
data="$id-source-data"
base="$id-base"
archive="$id-archive"
image=postgres:16
cleanup() {
  local rc=$?
  if (( rc != 0 )); then
    docker logs "$src" --tail 60 >&2 || true
    docker logs "$dst" --tail 60 >&2 || true
  fi
  docker rm -fv "$src" "$dst" >/dev/null 2>&1 || true
  docker volume rm "$data" "$base" "$archive" >/dev/null 2>&1 || true
}
trap cleanup EXIT
docker pull "$image"
# Both servers use the same actual image, even if the tag changes.
image=$(docker image inspect --format '{{.Id}}' "$image")
echo "image=$image"
for vol in "$data" "$base" "$archive"; do docker volume create "$vol" >/dev/null; done
docker run --rm --network none -v "$base:/backup" -v "$archive:/archive" "$image" \
  sh -ec 'chown postgres:postgres /backup /archive; chmod 0700 /backup /archive'
docker run -d --name "$src" --network none \
  -e POSTGRES_HOST_AUTH_METHOD=trust \
  -v "$data:/var/lib/postgresql/data" -v "$base:/backup" -v "$archive:/archive" "$image" \
  postgres -c listen_addresses='' -c wal_level=replica -c archive_mode=on \
  -c archive_command='test ! -f /archive/%f && cp %p /archive/%f.tmp && mv /archive/%f.tmp /archive/%f' \
  -c archive_timeout=0 >/dev/null
query() { docker exec "$1" psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres -Atqc "$2"; }
wait_db() {
  local container=$1
  for attempt in $(seq 1 90); do
    if query "$container" "SELECT 1" >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  return 1
}
# An initdb temporary postmaster may answer before the real server starts.
for attempt in $(seq 1 90); do
  if docker exec "$src" sh -c 'test "$(cat /proc/1/comm)" = postgres' 2>/dev/null && wait_db "$src"; then break; fi
  sleep 1
done
docker exec "$src" sh -c 'test "$(cat /proc/1/comm)" = postgres'
query "$src" "CREATE TABLE operation_ledger (id text PRIMARY KEY, state text NOT NULL); INSERT INTO operation_ledger VALUES ('o1','dispatching');"
docker exec -u postgres "$src" pg_basebackup -U postgres -D /backup -X stream --checkpoint=fast
docker exec -u postgres "$src" pg_verifybackup /backup
query "$src" "UPDATE operation_ledger SET state='completed' WHERE id='o1'; INSERT INTO operation_ledger VALUES ('o2','dispatching');"
expected=$(query "$src" "SELECT id || ':' || state FROM operation_ledger ORDER BY id")
point=$(query "$src" "SELECT pg_create_restore_point('agent_lab_cut')")
segment=$(query "$src" "SELECT pg_walfile_name('$point'::pg_lsn)")
[[ "$segment" =~ ^[0-9A-F]{24}$ ]]
# This committed change must NOT appear after replay to the named point.
query "$src" "UPDATE operation_ledger SET state='completed' WHERE id='o2'; INSERT INTO operation_ledger VALUES ('o3','completed');"
test "$(query "$src" "SELECT count(*) FROM operation_ledger")" = 3
query "$src" "SELECT pg_switch_wal()"
for attempt in $(seq 1 90); do
  if docker exec "$src" test -s "/archive/$segment"; then break; fi
  sleep 1
done
docker exec "$src" test -s "/archive/$segment"
docker stop "$src" >/dev/null
# Separate physical data volume; archive is mounted READ ONLY, no upstream network.
docker run --rm --network none -v "$base:/backup" "$image" \
  sh -ec 'touch /backup/recovery.signal; chown postgres:postgres /backup/recovery.signal'
docker run -d --name "$dst" --network none \
  -v "$base:/var/lib/postgresql/data" -v "$archive:/archive:ro" "$image" \
  postgres -c listen_addresses='' -c archive_mode=off -c hot_standby=on \
  -c restore_command='cp /archive/%f %p' -c recovery_target_name=agent_lab_cut \
  -c recovery_target_action=pause -c recovery_target_timeline=current >/dev/null
wait_db "$dst"
for attempt in $(seq 1 90); do
  state=$(query "$dst" "SELECT pg_is_in_recovery() AND pg_get_wal_replay_pause_state()='paused'" 2>/dev/null || true)
  if [[ "$state" = t ]]; then break; fi
  sleep 1
done
test "$state" = t
actual=$(query "$dst" "SELECT id || ':' || state FROM operation_ledger ORDER BY id")
test "$actual" = "$expected"
test "$actual" = $'o1:completed\no2:dispatching'
# A real write attempt must fail with read-only recovery, not just a missing table.
if query "$dst" "INSERT INTO operation_ledger VALUES ('forbidden','completed')" > /dev/null 2>&1; then
  echo "unexpected writable target" >&2; exit 1
fi
test "$(query "$dst" "SELECT current_setting('transaction_read_only')")" = on
echo "PITR target=$point archived_segment=$segment recovery=paused automatic_resume_authorized=false"
printf '%s\n' "$actual"
