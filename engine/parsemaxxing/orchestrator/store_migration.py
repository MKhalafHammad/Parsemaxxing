"""Move v1 packages into the add-on package store (design 7.15, Phase 17b).

For every registered version without a stored `promoted` package: read `<runs>/<job>/
promoted.tgz` (and `test.tgz`, as `tested`, when it has the job's recorded test hash), check it
against the registry, put it in the write-once store and record the artifact. Every version
handled gets a `store_migration` registry event with its result (stored, missing or mismatch):
nothing is skipped silently. Idempotent: a version already stored is left alone. Version rows
are never updated (the store keys go in the insert-only `ta_artifacts`).
"""

import hashlib
from pathlib import Path

from parsemaxxing.ledger import store as db
from parsemaxxing.orchestrator import promote
from parsemaxxing.orchestrator.update import _read_nofollow
from parsemaxxing.ta_builder.naming import require_job

RESULTS = ("stored", "missing", "mismatch")


def migrate_store(conn, runs_dir: Path, store_root: Path) -> dict:
    """Returns {"counts": {stored, missing, mismatch, already}, "versions": [...]}."""
    from parsemaxxing.ta_store import PackageStore

    store, pkgs = db.Store(conn), PackageStore(store_root)
    counts = dict.fromkeys((*RESULTS, "already"), 0)
    rows = []
    for ta in store.tas():
        app = ta["app"]
        for v in store.ta_versions(app):
            if store.artifact(app, v["version"], "promoted") is not None:
                counts["already"] += 1
                continue
            folder = promote.runs_root(runs_dir) / require_job(v["job_id"])
            result = _one(store, pkgs, app, v, folder / "promoted.tgz", "promoted", v["sha256"])
            if result == "stored" and v.get("job_sha256_test"):
                _one(store, pkgs, app, v, folder / "test.tgz", "tested", v["job_sha256_test"])
            counts[result] += 1
            rows.append({"app": app, "version": v["version"], "result": result})
    return {"counts": counts, "versions": rows}


def _one(store, pkgs, app: str, v: dict, path: Path, kind: str, expected: str) -> str:
    try:
        data = _read_nofollow(path)
    except OSError:  # gone, or a link: never followed
        result = "missing"
    else:
        result = "stored" if hashlib.sha256(data).hexdigest() == expected else "mismatch"
    if result == "stored":
        if store.artifact(app, v["version"], kind) is None:
            key = pkgs.put(data)
            store.add_artifact(app, v["version"], kind, key, len(data))
    store.ta_event(
        app, "store_migration", {"version": v["version"], "kind": kind, "result": result}
    )
    return result


def report(conn) -> dict:
    """The migration's state, from the registry: each version's stored state now, or its last
    `store_migration` result (pending: never migrated)."""
    store = db.Store(conn)
    counts = dict.fromkeys((*RESULTS, "pending"), 0)
    rows, last = [], None
    for ta in store.tas():
        app = ta["app"]
        latest: dict[str, dict] = {}
        for e in store.ta_events(app, ("store_migration",), limit=100_000):
            if e["data"].get("kind") == "promoted":
                latest.setdefault(e["data"].get("version"), e)
        for v in store.ta_versions(app):
            e = latest.get(v["version"])
            if store.artifact(app, v["version"], "promoted") is not None:
                result = "stored"
            else:
                result = e["data"].get("result", "pending") if e else "pending"
            if e is not None:
                last = max(last, e["at"]) if last else e["at"]
            counts[result] = counts.get(result, 0) + 1
            rows.append(
                {
                    "app": app,
                    "version": v["version"],
                    "result": result,
                    "at": e["at"].isoformat() if e else None,
                }
            )
    return {"counts": counts, "versions": rows, "last_run": last.isoformat() if last else None}


def print_report(out: dict, write=print) -> None:
    c = out["counts"]
    write(
        f"add-on store: {c['stored']} stored, {c['missing']} missing, {c['mismatch']} mismatch, "
        f"{c.get('already', 0)} already stored"
    )
    for r in out["versions"]:
        if r["result"] != "stored":
            write(f"  {r['app']} {r['version']}: {r['result']}")
