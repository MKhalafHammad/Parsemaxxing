"""Add-on store backup helper, run inside the engine image by scripts/backup.sh and restore.sh
(passed with `python -I -c`; the store is PARSEMAXXING_TA_STORE).

  verify   every stored package against its hash, and every key read from stdin (the
           database's ta_artifacts and cim_packages) must be present; exit 1 on any mismatch or
           missing key.
  restore  read a store backup (tar) from stdin and add each package through PackageStore.put,
           which checks the hash against the name and never overwrites. Any member that is not
           a regular file named <sha256>.tgz within the size cap refuses the restore (P17b-L1):
           nothing but verified packages is ever written to the store.
"""

import os
import re
import sys
import tarfile
from pathlib import Path

from parsemaxxing.ta_store import IntegrityError, PackageStore
from parsemaxxing.ta_store.store import MAX_PACKAGE

MEMBER = re.compile(r"[0-9a-f]{64}\.tgz")


def verify(store: PackageStore, wanted: set[str]) -> int:
    result = store.verify_all()
    bad = sorted(k for k, v in result.items() if v != "ok")
    missing = sorted(wanted - set(result))
    for k in bad:
        print(f"store: {k} does not match its hash", file=sys.stderr)
    for k in missing:
        print(f"store: {k} is referenced by the database but missing", file=sys.stderr)
    print(
        f"store: {len(result)} packages, {len(bad)} mismatched, {len(missing)} missing"
    )
    return 1 if bad or missing else 0


def restore(store: PackageStore, stream) -> int:
    added = 0
    # Streamed, one member in memory at a time; members put before a refusal are verified
    # packages (content-addressed), so a refused restore leaves nothing foreign behind.
    with tarfile.open(fileobj=stream, mode="r|") as tar:
        for m in tar:
            if not (m.isreg() and MEMBER.fullmatch(m.name) and m.size <= MAX_PACKAGE):
                print(
                    "refused: the store backup holds a member that is not a package",
                    file=sys.stderr,
                )
                return 1
            f = tar.extractfile(m)
            data = f.read() if f else b""
            if store.put(data) != m.name.removesuffix(".tgz"):
                print(f"refused: {m.name} does not match its hash", file=sys.stderr)
                return 1
            added += 1
    print(f"store: {added} packages read from the backup")
    return 0


def main(argv: list[str]) -> int:
    store = PackageStore(Path(os.environ["PARSEMAXXING_TA_STORE"]))
    if argv == ["verify"]:
        return verify(store, set(sys.stdin.read().split()))
    if argv == ["restore"]:
        try:
            return restore(store, sys.stdin.buffer)
        except IntegrityError as e:
            print(f"refused: {e}", file=sys.stderr)  # names the key, never the bytes
            return 1
        except (tarfile.TarError, ValueError, OSError) as e:
            print(
                f"refused: unreadable store backup ({type(e).__name__})",
                file=sys.stderr,
            )
            return 1
    print("usage: ta_store_tool.py verify|restore", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
