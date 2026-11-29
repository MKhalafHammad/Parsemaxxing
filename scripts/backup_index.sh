#!/usr/bin/env bash
# Mirror backups/ as empty marker files in backups/index/ (0755, files 0644), which the engine
# mounts read-only at /app/backups for the Security health backup age. The engine (uid 10001)
# cannot list backups/ (0700, the host user's) and needs nothing from it but the timestamp in
# each name, so the markers carry only that: no content, no checksum, no ledger head.
# Run by scripts/backup.sh after each backup and by scripts/up.sh before the engine starts.
#   scripts/backup_index.sh [BACKUP_DIR]   (default: $PMX_BACKUP_DIR or backups)
set -euo pipefail
cd "$(dirname "$0")/.."
dir=${1:-${PMX_BACKUP_DIR:-backups}}
index="$dir/index"
umask 077
mkdir -p "$dir"
chmod 700 "$dir"
mkdir -p "$index"
chmod 755 "$index"
shopt -s nullglob
for marker in "$index"/*; do # drop markers whose backup was pruned or removed
  [ -f "$dir/${marker##*/}" ] && [ ! -L "$dir/${marker##*/}" ] || rm -f -- "$marker"
done
for file in "$dir"/pmx-*.dump.age; do
  name=${file##*/}
  [[ $name =~ ^pmx-[0-9]{8}T[0-9]{6}Z\.dump\.age$ ]] && [ -f "$file" ] && [ ! -L "$file" ] || continue
  [ -e "$index/$name" ] || { : > "$index/$name"; chmod 644 "$index/$name"; }
done
