#!/usr/bin/env bash
# Encrypted backup and restore round trip (CI job "restore-test"; locally: make restore-test).
# Uses its own compose project (pmx-restore-test), so your stack and its volumes are untouched:
#   migrate a fresh database, add a marker row, put a package in the add-on store, back up with
#   a throwaway age key, check a missing sidecar and tampered database and store backups are
#   refused, forged store backups (a symlink member, a non-package name) are refused and leave
#   nothing in the store, delete the volumes (this test project's only), migrate a new empty
#   database, restore, compare the marker and the schema, check the package is back with its
#   hash, check a restore over a tampered package fails, and check a backup refuses a store
#   whose referenced package is changed or missing.
# Needs .env and secrets/ (make setup) and the engine image (built here if missing).
set -euo pipefail
cd "$(dirname "$0")/.."
DOCKER=${DOCKER:-docker}
export COMPOSE_PROJECT_NAME=pmx-restore-test
compose() { $DOCKER compose "$@"; }
# Python against the add-on store, through the migrate service (it mounts the ta-store volume).
store_py() { compose run --rm --no-deps -T --entrypoint python migrate -I -c "
import os, sys
from pathlib import Path
from parsemaxxing.ta_store import PackageStore
store = PackageStore(Path(os.environ['PARSEMAXXING_TA_STORE']))
$1" "${@:2}"; }
psql_c() { compose exec -T postgres sh -c 'psql -qtAX -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'; }

work=$(mktemp -d)
cleanup() { compose down -v --remove-orphans >/dev/null 2>&1 || true; rm -rf "$work"; }
trap cleanup EXIT

compose build migrate
compose up -d --wait postgres
compose run --rm migrate
marker=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
printf 'CREATE TABLE restore_probe (v text); INSERT INTO restore_probe VALUES (%s);\n' "'$marker'" | psql_c
schema_query="SELECT string_agg(table_name, ',' ORDER BY table_name) FROM information_schema.tables WHERE table_schema = 'public';"
before=$(echo "$schema_query" | psql_c)
key=$(head -c 4096 /dev/urandom | store_py 'print(store.put(sys.stdin.buffer.read()))')
[[ $key =~ ^[0-9a-f]{64}$ ]] || { echo "store put returned no key" >&2; exit 1; }

$DOCKER run --rm --network none parsemaxxing-engine:local age-keygen 2>/dev/null > "$work/key"
$DOCKER run --rm -i --network none parsemaxxing-engine:local age-keygen -y < "$work/key" > "$work/recipients"
PMX_BACKUP_RECIPIENTS="$work/recipients" PMX_BACKUP_DIR="$work/out" scripts/backup.sh
backup=$(ls "$work"/out/*.dump.age)
[ "$(stat -c %a "$work/out")" = 700 ] && [ "$(stat -c %a "$backup")" = 600 ] || { echo "backup permissions are wrong" >&2; exit 1; }
if grep -qa "$marker" "$backup" || grep -qa PGDMP "$backup"; then
  echo "backup is not encrypted" >&2; exit 1
fi

[ "$(stat -c %a "$backup.sha256")" = 600 ] && grep -qE '^ledger-head (-1|[0-9]+):[0-9a-f]{64}$' "$backup.sha256" \
  || { echo "backup sidecar is wrong" >&2; exit 1; }
store_backup="${backup%.dump.age}.store.tar.age"
[ "$(stat -c %a "$store_backup")" = 600 ] && [ "$(stat -c %a "$store_backup.sha256")" = 600 ] \
  && [ "$(head -c 21 "$store_backup")" = "age-encryption.org/v1" ] || { echo "store backup is wrong" >&2; exit 1; }

# Refused before anything is touched: a missing sidecar, then a tampered backup.
mv "$backup.sha256" "$work/sidecar"
if PMX_RESTORE_YES=1 scripts/restore.sh "$backup" "$work/key"; then echo "restore ran without a sidecar" >&2; exit 1; fi
mv "$work/sidecar" "$backup.sha256"
cp "$backup" "$work/original"
printf 'x' >> "$backup"
if PMX_RESTORE_YES=1 scripts/restore.sh "$backup" "$work/key"; then echo "tampered backup restored" >&2; exit 1; fi
mv "$work/original" "$backup"
cp "$store_backup" "$work/original"
printf 'x' >> "$store_backup"
if PMX_RESTORE_YES=1 scripts/restore.sh "$backup" "$work/key"; then echo "tampered store backup restored" >&2; exit 1; fi
mv "$work/original" "$store_backup"

# Forged store backups: encrypted to the public recipient with a matching sidecar, as anyone
# holding the public key could make. Each must be refused and plant nothing (P17b-L1).
cp "$store_backup" "$work/store.orig"; cp "$store_backup.sha256" "$work/store.sha256.orig"
forge() {
  $DOCKER run --rm -i --network none parsemaxxing-engine:local age -r "$(cat "$work/recipients")" < "$1" > "$store_backup"
  printf '%s  %s\n' "$(sha256sum "$store_backup" | cut -d' ' -f1)" "${store_backup##*/}" > "$store_backup.sha256"
}
fake=$(printf 'a%.0s' {1..64})
mkdir "$work/link" "$work/name"
ln -s /etc/passwd "$work/link/$fake.tgz"
tar -C "$work/link" -cf "$work/link.tar" "$fake.tgz"
printf 'echo planted\n' > "$work/name/planted.sh"
tar -C "$work/name" -cf "$work/name.tar" planted.sh
for forged in link name; do
  forge "$work/$forged.tar"
  if PMX_RESTORE_YES=1 scripts/restore.sh "$backup" "$work/key"; then echo "forged store backup ($forged) restored" >&2; exit 1; fi
done
store_py 'sys.exit(0 if sorted(os.listdir(store.root)) == [sys.argv[1] + ".tgz"] else 1)' "$key" \
  || { echo "a forged store backup left something in the store" >&2; exit 1; }
mv "$work/store.orig" "$store_backup"; mv "$work/store.sha256.orig" "$store_backup.sha256"

compose down -v
compose up -d --wait postgres
compose run --rm migrate
PMX_RESTORE_YES=1 scripts/restore.sh "$backup" "$work/key"
[ "$(echo 'SELECT v FROM restore_probe;' | psql_c)" = "$marker" ] || { echo "marker row lost" >&2; exit 1; }
[ "$(echo "$schema_query" | psql_c)" = "$before" ] || { echo "schema differs after restore" >&2; exit 1; }
store_py 'sys.exit(0 if store.verify_all().get(sys.argv[1]) == "ok" else 1)' "$key" \
  || { echo "stored package lost or changed by the restore" >&2; exit 1; }

# A package changed in place in the store: restore must not overwrite it and must fail.
compose run --rm --no-deps -T --entrypoint sh migrate -c \
  'f="$PARSEMAXXING_TA_STORE/$1.tgz"; chmod u+w "$f" && printf x >> "$f"' sh "$key"
if PMX_RESTORE_YES=1 scripts/restore.sh "$backup" "$work/key"; then echo "restore passed over a tampered package" >&2; exit 1; fi

# A backup refuses a store whose referenced package changed or is gone, and prunes nothing
# (P17b-L2). The row bypasses the foreign keys (replica role); it exists only in this database.
printf "SET session_replication_role = replica; INSERT INTO ta_artifacts (app, version, kind, sha256, size) VALUES ('TA-parsemaxxing-acme-probe', '1.0.0', 'promoted', '%s', 4096);\n" "$key" | psql_c
count=$(ls "$work"/out | wc -l)
if PMX_BACKUP_RECIPIENTS="$work/recipients" PMX_BACKUP_DIR="$work/out" scripts/backup.sh; then
  echo "backup passed with a changed package" >&2; exit 1
fi
compose run --rm --no-deps -T --entrypoint sh migrate -c 'rm -f -- "$PARSEMAXXING_TA_STORE/$1.tgz"' sh "$key"
if PMX_BACKUP_RECIPIENTS="$work/recipients" PMX_BACKUP_DIR="$work/out" scripts/backup.sh; then
  echo "backup passed with a missing package" >&2; exit 1
fi
[ "$(ls "$work"/out | wc -l)" = "$count" ] || { echo "a refused backup wrote or pruned files" >&2; exit 1; }
echo "restore test passed: encrypted backup and add-on store restored into a fresh database"
