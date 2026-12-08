#!/usr/bin/env bash
# Encrypted database backup (`make backup`): pg_dump (custom format) inside the postgres
# container, piped straight into `age` in a throwaway engine-image container with no network,
# written to backups/pmx-<timestamp>.dump.age (directory 0700, file 0600). The plaintext dump
# only ever exists in the pipe.
#
# Recipients: age public keys, one per line, in secrets/backup_recipients.txt (or the file named
# by PMX_BACKUP_RECIPIENTS). Create the key pair away from this server and keep the private key
# there: `age-keygen -o pmx-backup.key` prints the public key to copy here. Without the private
# key a backup cannot be restored. Backups older than 30 days in the backup directory are
# deleted after each new one (design 7.19); only this tool's pmx-*.dump.age files and sidecars.
# Sidecar <file>.sha256 (0600), the engine's format (ledger/backup.py): "<sha256>  <file name>"
# of the encrypted file, then "ledger-head <id>:<hash>", the newest ledger row at backup time
# ("-1:<64 zeros>" if empty). scripts/restore.sh refuses a file that does not match it.
# The add-on package store (volume ta-store) goes to pmx-<timestamp>.store.tar.age, taken after
# the dump so it holds every package the dump refers to, with its own one-line sidecar. Its
# files are content-addressed and immutable, so a tar of them while the engine runs is consistent.
# Set DOCKER="sudo docker" if your user cannot reach the Docker socket.
set -euo pipefail
cd "$(dirname "$0")/.."
DOCKER=${DOCKER:-docker}
IMAGE=parsemaxxing-engine:local # built by `make up`; has age and the PostgreSQL 17 client
recipients_file=${PMX_BACKUP_RECIPIENTS:-secrets/backup_recipients.txt}
out_dir=${PMX_BACKUP_DIR-$(grep -sE '^PMX_BACKUP_DIR=' .env | tail -n1 | cut -d= -f2- | tr -d "\"'" || true)}  # shell, then .env (as compose)
out_dir=${out_dir:-backups}

[ -f "$recipients_file" ] || {
  echo "no backup recipients: put an age public key (age1...) in $recipients_file" >&2
  echo "  (make the key pair elsewhere with: age-keygen -o pmx-backup.key)" >&2
  exit 1
}
args=()
while IFS= read -r line || [ -n "$line" ]; do
  line=${line%%#*}
  line=${line//[[:space:]]/}
  [ -n "$line" ] || continue
  [[ $line =~ ^age1[02-9ac-hj-np-z]{58}$ ]] || { echo "not an age public key in $recipients_file" >&2; exit 1; }
  args+=(-r "$line")
done < "$recipients_file"
[ ${#args[@]} -gt 0 ] || { echo "$recipients_file holds no age public key" >&2; exit 1; }

umask 077
mkdir -p "$out_dir"
chmod 700 "$out_dir"
out="$out_dir/pmx-$(date -u +%Y%m%dT%H%M%SZ).dump.age"
tmp="$out.partial"
store_out="${out%.dump.age}.store.tar.age"
trap 'rm -f "$tmp" "$out.sha256.partial" "$store_out.partial" "$store_out.sha256.partial"' EXIT
# Every package key the database refers to: add-on versions, and CIM library packages once
# migration 013 has made cim_packages (an older database has no such table). \gexec runs the
# query built from what exists.
KEYS_SQL="SELECT 'SELECT DISTINCT sha256 FROM ta_artifacts' || CASE WHEN to_regclass('cim_packages') IS NOT NULL THEN ' UNION SELECT sha256 FROM cim_packages' ELSE '' END \\gexec"
db_keys() { printf '%s\n' "$KEYS_SQL" | $DOCKER compose exec -T postgres sh -c 'exec psql -qtAX -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'; }
age_encrypt() {
  $DOCKER run --rm -i --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges "$IMAGE" age "${args[@]}"
}

# Read before the dump, so the dump holds at least this row.
head_row=$($DOCKER compose exec -T postgres sh -c 'exec psql -qtAX -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -F : -c "SELECT id, hash FROM ledger ORDER BY id DESC LIMIT 1"')
head_row=${head_row:--1:$(printf '0%.0s' {1..64})}
[[ $head_row =~ ^(-1|[0-9]{1,19}):[0-9a-f]{64}$ ]] || { echo "unexpected ledger head" >&2; exit 1; }
# The container's own POSTGRES_USER / POSTGRES_DB, over its local socket: no password needed.
$DOCKER compose exec -T postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  | age_encrypt > "$tmp"
[ "$(head -c 21 "$tmp")" = "age-encryption.org/v1" ] || { echo "backup output is not age-encrypted" >&2; exit 1; }
# Every package the database refers to must be in the store and match its hash before the store
# is copied: otherwise fail, write nothing and prune nothing, so an older good backup survives
# (P17b-L2). Through the migrate service, which mounts the store; --no-deps: nothing else starts.
db_keys \
  | $DOCKER compose run --rm --no-deps -T --entrypoint python migrate -I -c "$(cat scripts/ta_store_tool.py)" verify \
  || { echo "backup refused: the add-on store is missing or has changed packages (above); nothing pruned" >&2; exit 1; }
# Only stored packages (<sha256>.tgz, bare names as scripts/ta_store_tool.py restore expects),
# never an in-progress temporary file.
$DOCKER compose run --rm --no-deps -T --entrypoint sh migrate -c \
    'cd "$PARSEMAXXING_TA_STORE" && find . -maxdepth 1 -type f -regextype posix-extended -regex "\./[0-9a-f]{64}\.tgz" -printf "%P\0" | tar --null -T - -cf -' \
  | age_encrypt > "$store_out.partial"
[ "$(head -c 21 "$store_out.partial")" = "age-encryption.org/v1" ] || { echo "store backup is not age-encrypted" >&2; exit 1; }
printf '%s  %s\n' "$(sha256sum "$store_out.partial" | cut -d' ' -f1)" "${store_out##*/}" > "$store_out.sha256.partial"
printf '%s  %s\nledger-head %s\n' "$(sha256sum "$tmp" | cut -d' ' -f1)" "${out##*/}" "$head_row" > "$out.sha256.partial"
mv "$store_out.sha256.partial" "$store_out.sha256"
mv "$store_out.partial" "$store_out"
mv "$out.sha256.partial" "$out.sha256"
mv "$tmp" "$out"
trap - EXIT
echo "backup written to $out and $store_out (checksums and ledger head in the .sha256 files)"
find "$out_dir" -maxdepth 1 -type f \( -name 'pmx-*.dump.age' -o -name 'pmx-*.dump.age.sha256' \
    -o -name 'pmx-*.store.tar.age' -o -name 'pmx-*.store.tar.age.sha256' \) \
  -mtime +30 -print -delete | sed 's/^/pruned (older than 30 days): /'
scripts/backup_index.sh "$out_dir" # the engine's read-only view: names only (backups/index)
