"""Phase 17c through the worker (real PostgreSQL, fake Splunk and model): the job's CIM context
comes from the library and settings (cim_library.run_context), jobs.cim_version is set from the
library version the run judged with, a missing package with library_required=true blocks only
the CIM stage with the exact message while parsing stages still run, the bundled fallback is
warned with library_required=false, and the spec key table from a stored bundle blocks a key the
sandbox's Splunk version does not have."""

import dataclasses
import random
import shutil

import pytest
from cim_helpers import cim_package, spec_bundle
from conftest import FIXTURES, PROFILE, FakeSplunk, fake_llm, proposal, settings, vpn_events

from parsemaxxing.orchestrator import cim_library, specs
from parsemaxxing.orchestrator import worker as worker_mod
from parsemaxxing.settings import PLATFORM, CimSettings, SettingsService
from parsemaxxing.ta_store import PackageStore

RNG = random.SystemRandom()


def fresh() -> str:
    return f"8.{RNG.randint(100, 9999)}.{RNG.randint(0, 9999)}"


@pytest.fixture
def env(pg, pg_dsn, tmp_path):
    work = tmp_path / "in"
    work.mkdir()
    for n in ("acme_vpn.json", "acme_vpn.manifest.json"):
        shutil.copy(FIXTURES / n, work / n)
    pkgs = tmp_path / "packages"
    pkgs.mkdir(mode=0o755)
    s = dataclasses.replace(
        settings(tmp_path), packages_dir=pkgs, runs_dir=tmp_path / "runs", dsn=pg_dsn
    )
    pg.conn.execute(
        "UPDATE environments SET cim_version = NULL, splunk_version = NULL WHERE id = 'lab'"
    )
    yield pg, s, work / "acme_vpn.json"
    pg.conn.execute("DELETE FROM settings_groups WHERE grp = 'cim'")
    pg.conn.execute(
        "UPDATE environments SET cim_version = NULL, splunk_version = NULL WHERE id = 'lab'"
    )


def worker(s, splunk, llm, stages):
    w = worker_mod.Worker(s, "wq", out=lambda _: None, splunk=splunk, llm_factory=lambda: llm)
    w.stages = stages
    return w


def lines(pg, job: str) -> list[str]:
    return [e["data"]["line"] for e in pg.events(job) if e["event"] == "log"]


def library_required(pg, value: bool) -> None:
    SettingsService(pg.conn, {}).set(CimSettings, PLATFORM, {"library_required": value}, "t")


def test_the_job_records_the_library_version_it_judged_with(env, tmp_path, manifest):
    pg, s, sample = env
    v = fresh()
    cim_library.upload(pg.conn, PackageStore(tmp_path / "store"), cim_package(v), "t")
    cim_library.set_installed(pg.conn, "lab", v, "t")
    pg.enqueue("cimv0001", "acme:vpn", "a" * 64, str(sample), {"auto_approve": True})
    w = worker(
        s,
        FakeSplunk([vpn_events(manifest)]),
        fake_llm(tmp_path, [PROFILE, proposal()]),
        ("index-time",),
    )
    assert w.once()
    row = pg.get("cimv0001")
    assert row["status"] == "done" and row["cim_version"] == v
    assert not any("bundled test catalog" in ln for ln in lines(pg, "cimv0001"))


def test_library_required_blocks_only_the_cim_stage(env, tmp_path, manifest):
    pg, s, sample = env
    v = fresh()  # installed, never uploaded
    cim_library.set_installed(pg.conn, "lab", v, "t")
    library_required(pg, True)
    pg.enqueue("cimb0001", "acme:vpn", "b" * 64, str(sample), {"auto_approve": True})
    splunk = FakeSplunk([vpn_events(manifest)])
    llm = fake_llm(tmp_path, [PROFILE, proposal()])
    w = worker(s, splunk, llm, ("index-time", "cim"))
    assert w.once()
    row = pg.get("cimb0001")
    assert row["status"] == "done"  # the parsing stage passed; CIM built nothing
    assert splunk.ingested and len(llm._client.requests) == 2
    log = lines(pg, "cimb0001")
    msg = f"Upload Splunk_SA_CIM {v}, the version installed in lab"
    assert any(ln.startswith("index-time: PASS") for ln in log)
    assert any(msg in ln and "without CIM mapping" in ln for ln in log)
    assert row["cim_version"] is None and not row["cim_definitions"]


def test_the_bundled_fallback_is_warned_when_the_library_is_optional(env, tmp_path, manifest):
    pg, s, sample = env
    v = fresh()
    cim_library.set_installed(pg.conn, "lab", v, "t")
    library_required(pg, False)
    pg.enqueue("cimf0001", "acme:vpn", "c" * 64, str(sample), {"auto_approve": True})
    w = worker(
        s,
        FakeSplunk([vpn_events(manifest)]),
        fake_llm(tmp_path, [PROFILE, proposal()]),
        ("index-time",),
    )
    assert w.once()
    log = lines(pg, "cimf0001")
    warned = [ln for ln in log if "bundled test catalog" in ln]
    assert len(warned) == 1 and f"Upload Splunk_SA_CIM {v}" in warned[0]
    assert pg.get("cimf0001")["cim_version"] is None  # bundled is never a library version


def test_an_unknown_cim_version_is_blocked_with_a_refresh_hint(env):
    pg = env[0]
    library_required(pg, True)
    ctx = cim_library.run_context(pg.conn, {}, "lab")
    assert ctx.catalog is None and "unknown" in ctx.blocked and "refresh" in ctx.blocked


def test_the_stored_spec_bundle_blocks_a_key_the_sandbox_does_not_have(env, tmp_path, manifest):
    pg, s, sample = env
    sv = f"10.6.{RNG.randint(100, 9999)}"
    specs.upload_bundle(pg.conn, spec_bundle(sv, drop=("TIME_PREFIX",)), "t")
    pg.conn.execute("UPDATE environments SET splunk_version = %s WHERE id = 'lab'", (sv,))
    pg.enqueue("cimk0001", "acme:vpn", "d" * 64, str(sample), {"auto_approve": True})
    splunk = FakeSplunk([vpn_events(manifest)] * 3)
    llm = fake_llm(tmp_path, [PROFILE, proposal(), proposal(), proposal()])
    w = worker(dataclasses.replace(s, max_attempts=2), splunk, llm, ("index-time",))
    assert w.once()
    assert pg.get("cimk0001")["status"] == "stage_failed"
    assert splunk.installed == []  # never deployed with an unknown key
    log = lines(pg, "cimk0001")
    assert any(f"TIME_PREFIX does not exist in Splunk {sv}" in ln for ln in log)
    assert not any("key check skipped" in ln for ln in log)


def test_without_a_bundle_the_skipped_key_check_is_said(env, tmp_path, manifest):
    pg, s, sample = env
    pg.conn.execute("UPDATE environments SET splunk_version = '10.6.99' WHERE id = 'lab'")
    pg.enqueue("cims0001", "acme:vpn", "e" * 64, str(sample), {"auto_approve": True})
    w = worker(
        s,
        FakeSplunk([vpn_events(manifest)]),
        fake_llm(tmp_path, [PROFILE, proposal()]),
        ("index-time",),
    )
    assert w.once()
    log = lines(pg, "cims0001")
    assert sum("key check skipped: no spec bundle for Splunk 10.6.99" in ln for ln in log) == 1
