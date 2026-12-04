# ta_store

Add-on package store, in-memory package viewer and version comparison (design 7.15, Phase 17b).

- `store.py`: `PackageStore(root)`, content-addressed and write once: `root/<sha256>.tgz`. `put(data) -> key`
  (temp file, fsync, re-read and verify, hard link into place, 0444; an existing key is verified, never rewritten),
  `get(key) -> bytes` (hash verified on every read; `IntegrityError` or `MissingPackage`), `has`, `keys`,
  `verify_all` (backup and restore). Packages over 50 MB are refused. There is no delete or overwrite method.
- `package_view.py`: `package_bytes`, `package_files`, `file_list`, `read_file`. Reads the tar in memory only (never
  extracted), every member a regular file of the app on `ta_builder.package.ALLOWED_FILES`, at most 64 members, 1 MiB
  per file and 8 MiB in total, duplicates refused; a path is accepted only if it equals a listed entry. Errors are `PackageRefused`.
- `diff.py`: `compare(from_files, to_files)` -> structured rows (files, per-`.conf` stanza/key rows parsed by
  `promote.parse_conf`, side-by-side text rows from `difflib` opcodes). Either order; binary files have no text rows.
  Bounded: a file with more than `MAX_LINES` (20,000) lines on either side, or one that would push the comparison
  past `MAX_ROWS` (50,000) text rows, gets `truncated: true` in its `files` entry and no text rows, and the result's
  top-level `truncated` is true.

Store root: bootstrap path `PARSEMAXXING_TA_STORE` (read in `config.py`). Not built here: "Compare with installed"
(planned).
