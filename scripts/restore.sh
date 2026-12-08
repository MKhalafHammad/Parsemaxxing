#!/usr/bin/env bash
# Restore an encrypted backup from scripts/backup.sh (`make restore FILE=... IDENTITY=...`).
# REPLACES the current database content. The engine and the web UI are stopped first; run
# `make up` afterwards. On a fresh database volume, start PostgreSQL and run the migrations
# first (`docker compose run --rm migrate`) so the app role exists for the dump's grants.
#
#   scripts/restore.sh backups/pmx-<timestamp>.dump.age /path/to/pmx-backup.key
#
# The age private key is read by a throwaway container with no network, running as your user;
# the decrypted dump only ever exists in the pipe to pg_restore. PMX_RESTORE_YES=1 skips the
# confirmation (CI). Set DOCKER="sudo docker" if your user cannot reach the Docker socket.
#
# The add-on package store backup next to it (pmx-<timestamp>.store.tar.age, same checksum rule)
# is added to the store first: existing packages are never overwritten (same key, same bytes),
# then every stored package is checked against its hash, and after the database restore every
# package the database refers to (ta_artifacts, cim_packages) must be in the store. Any mismatch
# fails the restore. A backup made before add-on version control has no store file: the store is left as
# it is and only the reference check runs.
set -euo pipefail
cd "$(dirname "$0")/.."
DOCKER=${DOCKER:-docker}
IMAGE=parsemaxxing-engine:local
[ $# -eq 2 ] || { echo "usage: $0 BACKUP_FILE AGE_IDENTITY_FILE" >&2; exit 2; }
file=$(realpath -- "$1")
identity=$(realpath -- "$2")
[ -f "$file" ] && [ -f "$identity" ] || { echo "backup or identity file not found" >&2; exit 1; }
[ "$(head -c 21 "$file")" = "age-encryption.org/v1" ] || { echo "$1 is not an age-encrypted backup" >&2; exit 1; }
# The sidecar from backup.sh: a missing or different checksum means a damaged or swapped file.
[ -f "$file.sha256" ] || { echo "refused: no checksum file $1.sha256 next to the backup" >&2; exit 1; }
# Same format as the engine's (ledger/backup.py): "<sha256>  <file name>", "ledger-head <id>:<hash>".
mapfile -t side < "$file.sha256"
[ ${#side[@]} -eq 2 ] && [[ ${side[0]} =~ ^([0-9a-f]{64})\ \ (.+)$ ]] && [ "${BASH_REMATCH[2]}" = "${file##*/}" ] \
  && [[ ${side[1]} =~ ^ledger-head\ (-1|[0-9]{1,19}):[0-9a-f]{64}$ ]] \
  || { echo "refused: the checksum file $1.sha256 is malformed" >&2; exit 1; }
[[ ${side[0]} =~ ^([0-9a-f]{64}) ]] && [ "$(sha256sum "$file" | cut -d' ' -f1)" = "${BASH_REMATCH[1]}" ] \
  || { echo "refused: $1 does not match its checksum in $1.sha256" >&2; exit 1; }
echo "checksum ok; ${side[1]}"
store_file="${file%.dump.age}.store.tar.age"
if [ -e "$store_file" ]; then
  [ -f "$store_file.sha256" ] || { echo "refused: no checksum file ${store_file##*/}.sha256" >&2; exit 1; }
  mapfile -t sside < "$store_file.sha256"
  [ ${#sside[@]} -eq 1 ] && [[ ${sside[0]} =~ ^([0-9a-f]{64})\ \ (.+)$ ]] && [ "${BASH_REMATCH[2]}" = "${store_file##*/}" ] \
    && [ "$(sha256sum "$store_file" | cut -d' ' -f1)" = "${BASH_REMATCH[1]}" ] \
    || { echo "refused: ${store_file##*/} does not match its checksum file" >&2; exit 1; }
  echo "store checksum ok"
else
  echo "note: no add-on store backup next to $1 (made before add-on version control); the store is left as it is"
fi

if [ "${PMX_RESTORE_YES:-}" != 1 ]; then
  read -r -p "This replaces every row in the Parsemaxxing database. Type RESTORE to go on: " answer
  [ "$answer" = RESTORE ] || { echo "cancelled"; exit 1; }
fi

# scripts/ta_store_tool.py in the engine image, through the migrate service (it mounts the store).
store_tool() { $DOCKER compose run --rm --no-deps -T --entrypoint python migrate -I -c "$(cat scripts/ta_store_tool.py)" "$@"; }
verify_store() { store_tool verify; }
# Every package key the database refers to: add-on versions, and CIM library packages once
# migration 013 has made cim_packages (an older database has no such table). \gexec runs the
# query built from what exists.
KEYS_SQL="SELECT 'SELECT DISTINCT sha256 FROM ta_artifacts' || CASE WHEN to_regclass('cim_packages') IS NOT NULL THEN ' UNION SELECT sha256 FROM cim_packages' ELSE '' END \\gexec"
db_keys() { printf '%s\n' "$KEYS_SQL" | $DOCKER compose exec -T postgres sh -c 'exec psql -qtAX -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'; }

$DOCKER compose stop engine web >/dev/null 2>&1 || true
if [ -e "$store_file" ]; then
  # Each package goes through PackageStore.put (hash checked against the name, never overwrites);
  # any member that is not a <sha256>.tgz regular file refuses the restore (P17b-L1).
  $DOCKER run --rm -i --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
      --user "$(id -u):$(id -g)" --mount "type=bind,src=$identity,dst=/run/identity,readonly" \
      "$IMAGE" age -d -i /run/identity < "$store_file" \
    | store_tool restore \
    || { echo "refused: the add-on store backup was not restored; the database was not touched" >&2; exit 1; }
fi
verify_store < /dev/null || { echo "refused: the add-on store fails verification; the database was not touched" >&2; exit 1; }
$DOCKER run --rm -i --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
    --user "$(id -u):$(id -g)" --mount "type=bind,src=$identity,dst=/run/identity,readonly" \
    "$IMAGE" age -d -i /run/identity < "$file" \
  | $DOCKER compose exec -T postgres sh -c \
      'exec pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --exit-on-error --single-transaction'
keys=$(db_keys)
printf '%s\n' "$keys" | verify_store || { echo "restored $1, but the add-on store is incomplete (see above)" >&2; exit 1; }
echo "restored $1; start the stack again with: make up"
