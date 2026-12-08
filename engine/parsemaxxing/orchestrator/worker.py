"""Worker: claims jobs from PostgreSQL and runs them with the shared orchestrator.

- Claims with FOR UPDATE SKIP LOCKED; a heartbeat renews the ~2 min lease; a worker that loses
  its lease stops before its next Splunk write.
- Checkpoints after the profile, each attempt and each passed stage, so another worker can resume
  a crashed job from the last saved state.
- A job waiting for profile review is released; the worker takes the next one.
- A parser update job (form "update_of") runs the update flow against the TA registry.
- Splunk writes run under one cluster-wide lock; model calls share a fixed number of slots;
  the daily token budget and the kill switch stop new work and new model calls. Slots, budget
  and attempts come from the `run` settings group (through `config.Settings`).
- Model providers (Phase 16): the client is built from the provider registry (the v1 provider
  when it is empty); each provider also has its own `concurrency` slots. A job whose data policy
  forbids its providers ends at claim (fail closed). Every model call is a ledger `llm_call`
  event (no prompt, no reply) and its cost is added to the job and the day; the daily cost cap
  stops claims and model calls like the daily token budget.
"""

import threading
from collections.abc import Callable
from contextlib import contextmanager
from functools import cache
from pathlib import Path

from parsemaxxing import config
from parsemaxxing.agents.llm import LLMClient
from parsemaxxing.agents.profiler import LogProfile, clean_name
from parsemaxxing.config import Settings
from parsemaxxing.environments import store as env_store
from parsemaxxing.ledger import store as db
from parsemaxxing.llm import (
    Call,
    CostCeilingExceeded,
    EgressRefused,
    InfraError,
    Provider,
    ProviderError,
    TokenCeilingExceeded,
)
from parsemaxxing.orchestrator import cim_library, events, promote, providers
from parsemaxxing.orchestrator.caps import IngestCaps
from parsemaxxing.orchestrator.run import STAGES, RunAborted, run
from parsemaxxing.orchestrator.update import load_production, run_update
from parsemaxxing.secrets import Kek
from parsemaxxing.tools.splunk_client import SplunkClient

# Not a setting: the heartbeat must stay well inside store.LEASE_S.
HEARTBEAT_S = 30
# Model errors that end a job, with the message the job shows (their text names the agent,
# provider, error class or HTTP status only, never a key or a reply).
LLM_FAILURES: tuple[tuple[type[Exception], str], ...] = (
    (EgressRefused, "data policy refused the model call"),
    (CostCeilingExceeded, "run cost cap reached"),
    (TokenCeilingExceeded, "run token ceiling reached"),
    (ProviderError, "the model provider refused the request; an admin must fix the provider"),
    (InfraError, "the model provider is unavailable (fallback included)"),
)


class Worker:
    def __init__(
        self,
        settings: Settings,
        worker_id: str,
        out: Callable[[str], None] = print,
        splunk: SplunkClient | None = None,
        llm_factory: Callable[[], LLMClient] | None = None,
    ):
        self.settings, self.id, self.out = settings, worker_id, out
        self.conn = db.connect(settings.dsn)
        self.store = db.Store(self.conn)
        self.splunk = splunk or SplunkClient(settings)
        self.environ = config.environ()
        self.kek = cache(lambda: Kek.load(config.kek_path()))
        self.llm_factory = llm_factory
        self.daily_tokens = settings.daily_tokens
        self.daily_cost = settings.daily_cost_cap_usd
        self.stages = STAGES
        # Separate connections: the heartbeat thread and model-call slots must not share the
        # main connection's transactions.
        self.side = db.Store(db.connect(settings.dsn))

    # --- loop --------------------------------------------------------------------------

    def run_forever(self, stop: threading.Event, idle: float = 2.0) -> None:
        while not stop.is_set():
            if not self.once():
                stop.wait(idle)

    def once(self, only: str | None = None) -> bool:
        """Claim and process one job. False if there was nothing to do (or work is stopped)."""
        if self.store.kill_switch():
            return False
        if self.store.tokens_today() >= self.daily_tokens:
            return False
        if self.store.cost_today() >= self.daily_cost:
            return False
        job = self.store.claim(self.id, only=only)
        if job is None:
            return False
        if job["status"] == "running" and (reason := self.refusal(job)):
            self.fail(job["id"], f"cannot start: {reason}")
            return True
        with self.heartbeat(job["id"]) as lost:
            try:
                if job["status"] == "promoting":
                    self.promote(job)
                else:
                    self.build(job, lost)
            except RunAborted as e:
                self.out(f"[{self.id}] {job['id']}: stopped ({e})")
            except tuple(t for t, _ in LLM_FAILURES) as e:
                what = next(m for t, m in LLM_FAILURES if isinstance(e, t))
                budget = isinstance(e, TokenCeilingExceeded)
                self.fail(job["id"], f"{what}: {e}", budget=budget)
            except Exception as e:  # noqa: BLE001 - any crash ends this job, never the worker
                self.store.event(job["id"], "error", {"error": type(e).__name__})
                self.store.transition(job["id"], db.WORKING, "error", worker=self.id)
                self.out(f"[{self.id}] {job['id']}: error {type(e).__name__}: {e}")
        return True

    def refusal(self, job: dict) -> str | None:
        """Why the claimed job may not start; fail closed when the registry cannot be read."""
        sandbox, customer = job.get("sandbox_id", config.V1_ENVIRONMENT), job.get("customer_id")
        if sandbox != config.V1_ENVIRONMENT:
            return env_store.SANDBOX_ONLY
        try:
            return providers.start_refusal(
                self.conn, self.settings, self.environ, sandbox, customer
            )
        except Exception as e:  # noqa: BLE001 - an unreadable policy refuses the job
            return f"the model providers or data policy could not be read ({type(e).__name__})"

    def llm_for(self, job: dict) -> LLMClient:
        """The model client for this job, its egress decided by the job's own scopes."""
        if self.llm_factory is not None:
            return self.llm_factory()
        return providers.client(
            self.conn,
            self.settings,
            self.environ,
            self.kek,
            job.get("sandbox_id", config.V1_ENVIRONMENT),
            job.get("customer_id"),
        )

    def fail(self, job: str, message: str, budget: bool = False) -> None:
        """End a running job with a clear message (in the ledger and the job's record)."""
        kind = "budget" if budget else "info"
        self.log(job, message, events.meta(kind, "orchestrator", detail={"reason": message}))
        self.store.event(job, "error", {"error": "llm", "message": message})
        row = self.store.get(job) or {}
        record = {**(row.get("record") or {}), "error": message}
        self.store.transition(job, db.WORKING, "error", worker=self.id, record=record)

    def hooks(self, llm: LLMClient, row: dict) -> None:
        """Wire the budgets and records; a resumed job keeps the spend of its earlier claims,
        so the run token and cost ceilings hold across crashes and reviews."""
        job = row["id"]
        llm.used, llm.cost = int(row.get("tokens") or 0), float(row.get("cost_usd") or 0)
        llm.guard = self.model_call_guard
        llm.on_usage = lambda n: self.side.add_tokens(job, n)
        llm.on_call = lambda c: self.record_call(job, c)

    def record_call(self, job: str, c: Call) -> None:
        data = {
            "agent": c.agent,
            "provider": c.provider,
            "model": c.model,
            "mode": c.mode,
            "input_tokens": c.usage.input_tokens,
            "output_tokens": c.usage.output_tokens,
            "cost_usd": c.usage.cost_usd,
            "latency_ms": c.latency_ms,
            "outcome": c.outcome,
        }
        self.side.event(job, "llm_call", data)
        self.side.add_cost(job, c.usage.cost_usd)

    @contextmanager
    def heartbeat(self, job: str):
        lost: dict[str, str] = {}
        done = threading.Event()

        conn = db.connect(self.settings.dsn)  # the thread's own connection

        def beat() -> None:
            beats = db.Store(conn)
            while not done.wait(HEARTBEAT_S):
                try:
                    beats.heartbeat(job, self.id)
                except db.LostLease as e:
                    lost["reason"] = str(e)
                    return
                except Exception as e:  # noqa: BLE001 - a dead heartbeat must stop the work
                    lost["reason"] = f"heartbeat failed: {type(e).__name__}"
                    return

        thread = threading.Thread(target=beat, daemon=True)
        thread.start()
        try:
            yield lost
        finally:
            done.set()
            thread.join(timeout=5)
            conn.close()

    # --- building a TA -------------------------------------------------------------------

    def build(self, job: dict, lost: dict) -> None:
        if job["form"].get("update_of"):
            return self.update(job, lost)
        jid, form, state = job["id"], job["form"], job["state"] or {}
        llm = self.llm_for(job)
        self.hooks(llm, job)
        sandbox = job.get("sandbox_id", config.V1_ENVIRONMENT)
        cim = cim_library.run_context(self.conn, self.environ, sandbox, self.splunk)
        records = promote.PgRecords(
            self.conn, self.settings.runs_dir, worker=self.id, store_root=self.settings.store_root
        )
        result = run(
            Path(job["sample_path"]),
            llm,
            self.splunk,
            self.settings.test_index,
            self.settings.packages_dir,
            out=self.logger(jid),
            timezone=form.get("tz"),
            vendor=form.get("vendor"),
            product=form.get("product"),
            caps=IngestCaps(
                self.settings.runs_dir, self.settings.job_ingest_mb, self.settings.daily_ingest_mb
            ),
            job=jid,
            state=state,
            checkpoint=lambda s: self.store.checkpoint(jid, self.id, s),
            review=not form.get("auto_approve") and not state.get("profile_confirmed"),
            lock=lambda: self.store.advisory(db.SPLUNK_WRITE_LOCK),
            abort=lambda: (
                lost.get("reason") or ("kill switch on" if self.side.kill_switch() else None)
            ),
            record=lambda j, pkg, **kw: promote.record_passed_run(records, j, pkg, **kw),
            stages=self.stages,
            max_attempts=self.settings.max_attempts,
            cim=cim,
            sandbox=sandbox,
        )
        if result.cim_definitions or result.cim_version:
            self.store.set_cim(jid, self.id, result.cim_version, result.cim_definitions)
        if result.status == "profile_review":
            self.store.transition(jid, "running", "profile_review", worker=self.id, worker_id=None)
        elif result.status != "passed" or self.stages != STAGES:
            # A full passing run already moved to awaiting_approval with its record.
            final = "stage_failed" if result.status != "passed" else "done"
            self.store.transition(jid, "running", final, worker=self.id)
        self.out(f"[{self.id}] {jid}: {result.status}")

    def update(self, job: dict, lost: dict) -> None:
        jid, form = job["id"], job["form"]
        llm = self.llm_for(job)
        self.hooks(llm, job)
        sandbox = job.get("sandbox_id", config.V1_ENVIRONMENT)
        cim = cim_library.run_context(self.conn, self.environ, sandbox, self.splunk)
        records = promote.PgRecords(
            self.conn, self.settings.runs_dir, worker=self.id, store_root=self.settings.store_root
        )
        prod = load_production(
            self.store, self.settings.runs_dir, form["update_of"], self.settings.store_root
        )
        result = run_update(
            Path(job["sample_path"]),
            prod,
            llm,
            self.splunk,
            self.settings.test_index,
            self.settings.packages_dir,
            jid,
            out=self.logger(jid),
            caps=IngestCaps(
                self.settings.runs_dir, self.settings.job_ingest_mb, self.settings.daily_ingest_mb
            ),
            state=job["state"] or {},
            checkpoint=lambda s: self.store.checkpoint(jid, self.id, s),
            lock=lambda: self.store.advisory(db.SPLUNK_WRITE_LOCK),
            abort=lambda: (
                lost.get("reason") or ("kill switch on" if self.side.kill_switch() else None)
            ),
            record=lambda j, pkg, **kw: promote.record_passed_run(records, j, pkg, **kw),
            max_attempts=self.settings.max_attempts,
            cim=cim,
        )
        if result.status == "profile_review":  # the new samples need a stated timezone
            self.store.transition(jid, "running", "profile_review", worker=self.id, worker_id=None)
        elif result.status == "no_change":  # ended at Diagnose: nothing to approve or install
            outcome = {"kind": "update", "update_of": prod.app, "result": "no change needed"}
            self.store.transition(jid, "running", "done", worker=self.id, record=outcome)
        elif result.status != "passed":
            self.store.transition(jid, "running", "stage_failed", worker=self.id)
        self.out(f"[{self.id}] {jid}: update {result.status}")

    @contextmanager
    def model_call_guard(self, provider: Provider | None = None):
        if self.side.kill_switch():
            raise RunAborted("kill switch on")
        if self.side.tokens_today() >= self.daily_tokens:
            raise RunAborted("daily token budget reached")
        if self.side.cost_today() >= self.daily_cost:
            raise RunAborted("daily cost cap reached")
        pid, slots = (provider.id, provider.concurrency) if provider else (None, 1)
        with self.side.llm_slot(self.settings.llm_slots, pid, slots):
            if self.side.kill_switch():  # switched on while this call waited for a slot (L6)
                raise RunAborted("kill switch on")
            yield

    # --- promotion -----------------------------------------------------------------------

    def promote(self, job: dict) -> None:
        records = promote.PgRecords(
            self.conn, self.settings.runs_dir, worker=self.id, store_root=self.settings.store_root
        )
        record = promote.promote(
            records,
            job["id"],
            self.splunk,
            self.settings.packages_dir,
            self.settings.test_index,
            caps=IngestCaps(
                self.settings.runs_dir, self.settings.job_ingest_mb, self.settings.daily_ingest_mb
            ),
            out=self.logger(job["id"]),
            start=promote.PROMOTING,
        )
        self.out(f"[{self.id}] {job['id']}: {record['status']}")

    def logger(self, job: str) -> events.Structured:
        return events.Structured(lambda line, meta=None: self.log(job, line, meta))

    def log(self, job: str, line: str, meta: dict | None = None) -> None:
        """A ledger "log" event: the line plus stage, attempt, visit, actor, kind and detail
        (defaults for a line without metadata), so the UI never parses the text."""
        self.store.event(job, "log", events.record(line, meta))
        self.out(f"[{self.id}] {job}: {line}")


def apply_corrections(profile: dict, corrections: dict) -> dict:
    """A human's profile-review corrections: data, validated like every other input."""
    from parsemaxxing.guardrails.index_time import ALLOWED

    out = dict(profile)
    for field in ("vendor", "product", "sourcetype"):
        if corrections.get(field):
            out[field] = clean_name(str(corrections[field]))
    if corrections.get("tz"):
        ALLOWED["TZ"](str(corrections["tz"]))
        out["timezone_hint"] = str(corrections["tz"])
    # Resolving a format disagreement (design 7.17): only values of the profile's own types.
    for field in ("format", "payload_format", "time_source"):
        if corrections.get(field):
            out[field] = corrections[field]
    if corrections.get("header_lines") is not None:
        out["header_lines"] = int(corrections["header_lines"])
    if any(corrections.get(f) is not None for f in ("format", "header_lines")):
        LogProfile.model_validate(out)  # a value the profile does not accept is refused
    return out
