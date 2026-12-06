# ta_store rules

Root [CLAUDE.md](../../../CLAUDE.md) and [engine/CLAUDE.md](../../CLAUDE.md) apply. Design 7.15.

- Write once, content-addressed: the key is always the SHA-256 of the bytes, validated `^[0-9a-f]{64}$`, never a caller
  path. Never add a delete, overwrite, rename or chmod-writable path for a stored key; the only `unlink` is of the
  temp file inside `put`.
- Every read verifies the hash. On a mismatch raise `IntegrityError`; never fall back to another copy.
- Package files are read in memory only (never extracted to disk), under the package allowlist, caps and
  duplicate refusal in `package_view.py`. A requested path must equal a listed entry; never join or normalise it.
- Comparison output is structured rows, never unified-diff text. `.conf` files use the gate's parser
  (`promote.parse_conf`); do not add a second conf parser.
- Every rule change here needs an adversarial test in `engine/tests/ta_store/`.
