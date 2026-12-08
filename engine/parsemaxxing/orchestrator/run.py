"""Orchestrator: Profile -> profile review -> Index-time -> Extraction -> CIM mapping.

Agents propose, code acts, Splunk judges: only this module deploys and ingests, and only the
Validator's reports move the run forward. Index-time attempts each ingest under a new
sourcetype; the search-time stages reuse the indexed events and only reinstall the add-on.
The run's state is checkpointed to PostgreSQL by the worker (worker.py), so a crashed run resumes.
"""

import dataclasses
import gzip
import hashlib
import io
import json
import secrets
import tarfile
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from parsemaxxing.agents import cim_mapper, extraction, index_time, profiler
from parsemaxxing.agents.llm import BadOutput, LLMClient
from parsemaxxing.agents.profiler import LogProfile
from parsemaxxing.cim_spec import fit
from parsemaxxing.cim_spec.catalog import Catalog, bundled
from parsemaxxing.formats.detect import detect, encoding_of
from parsemaxxing.guardrails import conf_gate, search_time
from parsemaxxing.guardrails.index_time import GuardrailBlock, gate
from parsemaxxing.guardrails.spec_keys import check_keys
from parsemaxxing.orchestrator import events, promote
from parsemaxxing.orchestrator import report as report_mod
from parsemaxxing.orchestrator.caps import IngestCapExceeded, IngestCaps
from parsemaxxing.orchestrator.cim_library import CimContext
from parsemaxxing.ta_builder import package
from parsemaxxing.ta_builder.naming import require_pmx_index, test_app, test_sourcetype
from parsemaxxing.tools.splunk_client import SplunkClient, ingest_source
from parsemaxxing.validator import cim as cim_validator
from parsemaxxing.validator import extraction as extraction_validator
from parsemaxxing.validator import index_time as index_validator
from parsemaxxing.validator import mechanical
from parsemaxxing.validator.index_time import Report

MAX_ATTEMPTS = 5
WALL_CLOCK_S = 15 * 60
SAMPLE_LINES = 200
STAGES = ("index-time", "extraction", "cim")
AGENT = {"index-time": "index_time", "extraction": "extraction", "cim": "cim_mapper"}
DEFAULT_FIELDS = {
    "host",
    "source",
    "sourcetype",
    "index",
    "linecount",
    "punct",
    "splunk_server",
    "timestamp",
    "eventtype",
    "tag",
    "t",
    "timeendpos",
    "timestartpos",
    "splunk_server_group",
}


class BudgetExhausted(Exception):
    pass


class TimezoneUnconfirmed(Exception):
    """The timestamps carry no zone and no human has said which one they are in: the run waits
    in profile review (a log without a truth manifest has no other source for it)."""


class RunAborted(Exception):
    """The worker lost its lease or the kill switch is on: stop without touching anything."""


@dataclass
class RunResult:
    job: str
    status: str  # "passed" | "stage_failed"
    attempts: int
    tokens: int
    app: str = ""
    sourcetype: str = ""
    failed_stage: str = ""
    backtracked: bool = False
    history: dict = field(default_factory=dict)
    scores: list = field(default_factory=list)
    cim_version: str | None = None  # the library version the CIM stage judged with
    cim_definitions: dict = field(default_factory=dict)  # model -> definition hash


@dataclass
class SampleSet:
    """One sample file with its truth manifest and profile. A parser update validates several
    (the registry's old samples and the new ones) under one test sourcetype, told apart by
    their source."""

    label: str
    path: Path
    text: str
    manifest: dict
    profile: LogProfile
    source: str
    baseline: dict | None = None  # production's own output, for a set without a manifest
    raw: bytes | None = None  # the bytes as kept (a non-UTF-8 sample is ingested as these)

    @property
    def body(self) -> str | bytes:
        return ingest_body(self.text, self.raw)

    @property
    def lines(self) -> list[str]:
        return [line for line in self.text.splitlines() if line.strip()]


def decode_sample(raw: bytes) -> str:
    """The text of a sample kept as uploaded (UTF-8, UTF-16 with a BOM, Latin-1; design 7.17):
    decoded by its detected encoding, BOM dropped, line ends as newlines. The bytes on disk are
    never rewritten."""
    encoding, bom = encoding_of(raw)
    try:
        text = raw[bom:].decode(encoding)
    except UnicodeDecodeError:  # only the start was scanned; intake accepted Latin-1 bytes
        text = raw[bom:].decode("latin-1")
    return text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def selection_counts(selection: dict) -> dict:
    """The selection for the ledger: models, datasets and counts, never a field value (the
    ledger is not purged; values stay in the run's purgeable record, design 7.19)."""
    return {
        "catalog": selection.get("catalog"),
        "chosen": selection.get("chosen"),
        "reason_cites_unseen": selection.get("reason_cites_unseen"),
        "flagged": len(selection.get("flagged") or []),
        "warnings": len(selection.get("warnings") or []),
        "categories": [
            {
                "models": [
                    {
                        "model": m["model"],
                        "dataset": m["dataset"],
                        "fit": m["fit"],
                        "fields": len(m["fields"]),
                        "enums": len(m["enums"]),
                    }
                    for m in c["models"]
                ],
                "rejected": [r["model"] for r in c["rejected"]],
                "unmapped": len(c["unmapped"]),
                "no_fit": not c["models"],
            }
            for c in selection.get("categories") or []
        ],
    }


def ingest_body(text: str, raw: bytes | None) -> str | bytes:
    """What Splunk receives: a non-UTF-8 sample's bytes unchanged (its CHARSET decodes them,
    design 7.17), else the text."""
    if raw is not None and encoding_of(raw)[0] != "utf-8":
        return raw
    return text


def body_size(body: str | bytes) -> int:
    return len(body) if isinstance(body, bytes) else len(body.encode("utf-8"))


# Python codecs for the encodings a sample may declare; the byte order mark of each.
CODECS = {
    "utf-16le": "utf-16-le",
    "utf-16-le": "utf-16-le",
    "utf-16be": "utf-16-be",
    "utf-16-be": "utf-16-be",
    "utf-16": "utf-16-le",
    "latin-1": "latin-1",
    "latin1": "latin-1",
    "iso-8859-1": "latin-1",
    "windows-1252": "cp1252",
    "cp1252": "cp1252",
}
BOMS = {"utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}


def encode_like(text: str, encoding: str | None, bom: bool = False) -> str | bytes:
    """Masked UTF-8 text back in the sample's own encoding (BOM as the original had it), so the
    version's CHARSET reads it as it read the original; UTF-8 or unknown stays text. A
    character the encoding cannot hold raises (the masked set is then not kept)."""
    codec = CODECS.get((encoding or "utf-8").strip().lower().replace("_", "-"))
    if codec is None:
        return text
    return (BOMS.get(codec, b"") if bom else b"") + text.encode(codec)


def read_sample(path: Path) -> str:
    return decode_sample(path.read_bytes())


def load_manifest(path: Path) -> dict:
    """The truth manifest beside the sample (generator samples), or for any other log the
    mechanical stand-in: then the Validator checks only what the file and Splunk can prove."""
    beside = path.with_suffix(".manifest.json")
    if not beside.exists():
        text = read_sample(path)
        return {**mechanical.manifest_for(text, path.name), "_text": text}
    manifest = json.loads(beside.read_text(encoding="utf-8"))
    if manifest["event_count"] != len(manifest["epochs"]):
        raise ValueError("manifest event_count does not match its epochs")
    return manifest


def _regressed(check, stage: str):
    check.name = f"regression {stage}: {check.name}"
    return check


class Run:
    def __init__(self, path, llm, splunk, index, packages_dir, out, max_attempts, caps):
        self.path, self.llm, self.splunk = path, llm, splunk
        self.out = events.sink(out)  # (line, meta); a plain line callable gets the line
        self.index, self.packages_dir, self.max_attempts = index, packages_dir, max_attempts
        self.raw = path.read_bytes()
        self.text = decode_sample(self.raw)
        self.manifest = load_manifest(path)
        self.samples = [line for line in self.text.splitlines() if line.strip()][:SAMPLE_LINES]
        self.job = uuid.uuid4().hex[:8]
        self.started = time.monotonic()
        self.built: list[Path] = []
        self.version = 0
        self.attempts = 0
        self.history: dict[str, list[dict]] = {s: [] for s in STAGES}
        self.st = ""
        self.confs: dict[str, dict] = {"index": {}, "extraction": {}, "cim": {}}
        self.scores: list = []
        self.prof: LogProfile
        self.app = ""
        self.caps: IngestCaps = caps
        self.checked_transforms: set[str] = set()
        self.last_pkg: package.Package | None = None
        self.lock: Callable[[], AbstractContextManager] = nullcontext  # Splunk writes
        self.checkpoint: Callable[[dict], None] = lambda state: None
        self.abort: Callable[[], str | None] = lambda: None
        self.stage_index = 0
        # Where the run is, for the structured log events (metadata only, never a decision).
        self.ctx: dict = {"stage": None, "attempt": None, "visit": None}
        self.pre_cim: list[dict] = []
        self.tz_confirmed: str | None = None
        self.visits: dict[str, int] = {}  # entries into each stage loop
        # The CIM definitions and key table of the run's sandbox (worker: cim_library); without
        # one, the bundled test catalog and no key table (key check skipped, and said so).
        self.cim = CimContext(bundled())
        self.format_hint: dict | None = None
        self.format_disagreement: str | None = None
        self.format_confirmed = False  # a human picked the format in profile review
        self.selection: dict | None = None  # the data model selection, for the report
        self.reselected = False  # one return to selection per run (design 7.16 step 5)
        self._key_warnings: set[str] = set()
        self.sandbox: str | None = None

    @property
    def catalog(self) -> Catalog:
        return self.cim.catalog or bundled()

    def state(self) -> dict:
        """Everything needed to resume after a crash (design "Operation never stops")."""
        return {
            "profile": self.prof.model_dump(),
            "stage_index": self.stage_index,
            "attempts": self.attempts,  # persisted, so a resumed run never reuses a sourcetype
            "st": self.st,
            "confs": self.confs,
            "history": self.history,
            "version": self.version,
            "visits": self.visits,  # a resumed stage loop is a new visit in the log
            "tz_confirmed": self.tz_confirmed,  # a zone a human stated survives a resume
            "format_hint": self.format_hint,
            "format_disagreement": self.format_disagreement,
            "format_confirmed": self.format_confirmed,
            "selection": self.selection,
            "reselected": self.reselected,
        }

    def restore(self, state: dict) -> None:
        self.prof = LogProfile.model_validate(state["profile"])
        self.stage_index = state.get("stage_index", 0)
        self.attempts = state.get("attempts", 0)
        self.st = state.get("st", "")
        self.confs = state.get("confs", self.confs)
        self.history = {s: state.get("history", {}).get(s, []) for s in STAGES}
        self.version = state.get("version", 0)
        self.visits = dict(state.get("visits", {}))
        self.format_hint = state.get("format_hint")
        self.format_disagreement = state.get("format_disagreement")
        self.format_confirmed = bool(state.get("format_confirmed"))
        self.selection = state.get("selection")
        self.reselected = bool(state.get("reselected"))

    # --- structured log events -----------------------------------------------------------

    def emit(self, kind: str, actor: str, line: str, detail: dict | None = None, **where) -> None:
        """One log line with its metadata; `where` overrides the current stage/attempt/visit."""
        self.out(line, events.meta(kind, actor, detail=detail, **{**self.ctx, **where}))

    def emit_run(self, kind: str, actor: str, line: str, detail: dict | None = None) -> None:
        """A run-level event: no stage, attempt or visit."""
        self.emit(kind, actor, line, detail, stage=None, attempt=None, visit=None)

    def enter(self, stage: str) -> None:
        """Start of a stage loop. Only the build stages have visits (2 after the backtrack)."""
        visit = None
        if stage in STAGES:
            self.visits[stage] = visit = self.visits.get(stage, 0) + 1
        self.ctx = {"stage": stage, "attempt": None, "visit": visit}

    def add_evidence(self, to: str, settings, outcome: str, **where) -> None:
        """Record an outcome for the next attempt of stage `to`, and log what it will see."""
        self.history[to].append({"settings": settings, "outcome": outcome})
        self.emit(
            "evidence",
            "orchestrator",
            "  evidence for the next attempt",
            {"to": to, "text": outcome},
            **where,
        )

    def emit_proposal(self, stage: str, proposal, settings: dict, suffix: str = "") -> None:
        self.emit(
            "proposal",
            AGENT[stage],
            f"  proposal: {settings}{suffix}",
            {"settings": settings, "rationale": getattr(proposal, "rationale", None)},
        )

    def show_report(
        self, report: Report, sample_set: str | None = None, head=(), shown=None, **extra
    ) -> None:
        """One Validator event per report: the text lines as before, the checks as data."""
        lines = [*head, *report_lines(report if shown is None else shown)]
        if lines:
            self.emit(
                "check_pass" if report.passed else "check_fail",
                "validator",
                "\n".join(lines),
                {**report_detail(report, sample_set), **extra},
            )

    # --- shared ------------------------------------------------------------------------

    def tick(self) -> None:
        if reason := self.abort():
            raise RunAborted(reason)
        if time.monotonic() - self.started > WALL_CLOCK_S:
            raise BudgetExhausted("15-minute wall clock reached")
        self.attempts += 1
        self.checkpoint(self.state())  # before any Splunk write of this attempt

    def deploy(self, sourcetype: str, index_settings: dict, ext: dict, cim: dict) -> None:
        """Build and install the complete add-on: every stage's stanzas so far (Q6)."""
        props = {**index_settings, **ext.get("props", {}), **cim.get("props", {})}
        confs = {"props": {sourcetype: props}}
        for conf, stanzas in (
            ("transforms", ext.get("transforms")),
            ("eventtypes", cim.get("eventtypes")),
            ("tags", cim.get("tags")),
        ):
            if stanzas:
                confs[conf] = stanzas
        # final gate on exactly what is written, with the tags of the run's CIM definitions
        conf_gate.check(confs, self.job, sourcetype, catalog=self.catalog)
        new = sorted(set(confs.get("transforms", {})) - self.checked_transforms)
        if new and (taken := self.splunk.transforms_exist(new)):  # collision check (Q7)
            raise GuardrailBlock(f"transform names already exist in Splunk: {', '.join(taken)}")
        self.checked_transforms |= set(new)
        self.version += 1
        pkg = package.build(self.packages_dir, self.app, f"0.0.{self.version}", confs)
        self.built.append(pkg.path)
        with self.lock():  # one Splunk write at a time across all workers
            self.splunk.install(pkg)
        self.last_pkg = pkg
        version = f"0.0.{self.version}"
        self.emit(
            "deploy",
            "orchestrator",
            f"deploy: {self.app} {version}, sourcetype {sourcetype}",
            {"app": self.app, "version": version, "sourcetype": sourcetype, "sha256": pkg.sha256},
        )

    def propose(self, stage: str, make: Callable, check: Callable):
        """One proposal through the gate, or (None, None), recorded in history, if refused."""
        proposal = None
        try:
            proposal = make()
            settings = check(proposal)
            self.check_keys(settings)
            return proposal, settings
        except BadOutput as e:
            self.emit(
                "guardrail_block",
                "gate",
                f"  bad output after retries: {e}",
                {"reason": str(e), "type": "bad_output"},
            )
            self.add_evidence(stage, {}, f"bad output: {e}")
        except GuardrailBlock as e:
            settings = proposal.model_dump(mode="json") if proposal is not None else {}
            self.emit(
                "guardrail_block",
                "gate",
                f"  guardrail block: {e}",
                {"reason": str(e), "settings": settings},
            )
            self.add_evidence(stage, settings, f"blocked: {e}")
        return None, None

    def check_keys(self, settings: dict) -> None:
        """The spec key table (design 7.12) on one stage's settings before they are deployed:
        a key the sandbox's Splunk version does not have is a block; deprecated keys and a
        skipped check are warnings, recorded once per run (never a silent pass)."""
        if not isinstance(settings, dict) or not settings:
            return
        if any(k in settings for k in ("props", "transforms", "eventtypes", "tags")):
            confs = {k: v for k, v in settings.items() if v}
            confs["props"] = {"stanza": settings.get("props", {})}
        else:
            confs = {"props": {"stanza": settings}}
        blocked, warnings = check_keys(confs, self.cim.key_table, self.cim.splunk_version or "")
        if blocked:
            raise GuardrailBlock("; ".join(blocked[:10]))
        for w in warnings:
            if w not in self._key_warnings and w != self.skipped_line():  # said at the start
                self._key_warnings.add(w)
                self.emit("info", "gate", f"  {w}", {"key_check": w})

    def skipped_line(self) -> str:
        return (
            f"key check skipped: no spec bundle for Splunk {self.cim.splunk_version or 'unknown'}"
        )

    def announce_key_check(self) -> None:
        """Say once, at the start, that the key check is skipped (the report says it too)."""
        if self.cim.key_table is None:
            self.emit_run("info", "gate", self.skipped_line(), {"key_check": "skipped"})

    def key_check(self) -> dict:
        """The settings key check of the final package, for the report (design 7.12)."""
        props = {**self.confs["index"], **self.confs["extraction"].get("props", {})}
        props.update(self.confs["cim"].get("props", {}))
        confs = {"props": {self.st or "stanza": props}}
        for conf, stage in (("transforms", "extraction"), ("eventtypes", "cim"), ("tags", "cim")):
            if self.confs[stage].get(conf):
                confs[conf] = self.confs[stage][conf]
        table = self.cim.key_table
        blocked, warnings = check_keys(confs, table, self.cim.splunk_version or "")
        return {
            "checked": table is not None,
            "skipped": table is None,
            "splunk_version": self.cim.splunk_version,
            "unknown": blocked,
            "deprecated": [w for w in warnings if "deprecated" in w],
        }

    # --- stages ------------------------------------------------------------------------

    def index_stage(self) -> bool:
        self.enter("index-time")
        for attempt in range(1, self.max_attempts + 1):
            self.ctx["attempt"] = attempt
            self.tick()
            st = test_sourcetype(self.prof.sourcetype, self.job, self.attempts)
            self.emit(
                "start",
                "index_time",
                f"index-time attempt {attempt}: sourcetype {st}",
                {"max_attempts": self.max_attempts},
            )
            proposal, settings = self.propose(
                "index-time",
                lambda: index_time.propose(
                    self.llm, self.prof, self.samples, self.history["index-time"]
                ),
                lambda p: gate(p.settings(), self.samples),
            )
            if settings is None:
                continue
            self.emit_proposal("index-time", proposal, settings)
            self.deploy(st, settings, {}, {})
            if self.splunk.count(self.index, st):  # never reuse a sourcetype (T4.5)
                raise RuntimeError(f"sourcetype {st} already has events in {self.index}")
            since = time.time() - 60  # sourcetype is unique per attempt: a wide window is safe
            body = ingest_body(self.text, self.raw)
            self.caps.reserve(body_size(body))  # per-job and daily caps (T5.2)
            source = ingest_source(self.path)
            with self.lock():
                self.splunk.ingest(self.index, st, body, source)
            self.emit_ingest(st, [(source, self.text)])
            report = index_validator.validate(
                self.splunk, self.index, st, self.manifest, since, self.app, settings=settings
            )
            self.show_report(report)
            if mechanical.zone_unconfirmed(report):  # no zone, none stated: ask a human
                raise TimezoneUnconfirmed(f"{st}: timestamps carry no zone")
            if report.passed:
                self.st, self.confs["index"] = st, settings
                n = self.manifest["event_count"]
                self.emit(
                    "check_pass",
                    "validator",
                    f"index-time: PASS (event count {n}/{n}, attempt {attempt})",
                )
                return True
            self.add_evidence("index-time", settings, report.evidence())
        return False

    def settle(self, confirmed_tz: str | None) -> None:
        """Facts a log without a manifest gets from its confirmed profile: header and directive
        lines are never events (design 7.17)."""
        if mechanical.is_mechanical(self.manifest):
            fmt, headers = self.prof.format, self.prof.header_lines
            self.manifest.update(mechanical.manifest_for(self.text, self.path.name, fmt, headers))
            self.manifest["multiline"] = self.prof.multiline
            self.manifest["confirmed_tz"] = confirmed_tz

    def needs_format(self) -> bool:
        """Code's format hint and the Profiler disagree and no human has picked one."""
        return bool(self.format_disagreement) and not self.format_confirmed

    def needs_timezone(self, stated: str | None) -> bool:
        """Pause for a human before building: no manifest, no zone in the timestamps (decided
        by code from the example), and nobody has stated the timezone."""
        return (
            mechanical.is_mechanical(self.manifest)
            and not stated
            and not mechanical.example_has_zone(
                self.prof.timestamp_example, self.text, self.prof.timezone_in_timestamp
            )
        )

    def emit_ingest(self, st: str, sets: list[tuple[str, str]]) -> None:
        counts = [(src, len([ln for ln in text.splitlines() if ln.strip()])) for src, text in sets]
        total = sum(n for _, n in counts)
        more = f" from {len(sets)} sample sets" if len(sets) > 1 else ""
        self.emit(
            "ingest",
            "orchestrator",
            f"ingest: {total} events into {st}{more}",
            {"sourcetype": st, "sets": [{"source": src, "events": n} for src, n in counts]},
        )

    def extraction_stage(self) -> bool:
        self.enter("extraction")
        for attempt in range(1, self.max_attempts + 1):
            self.ctx["attempt"] = attempt
            self.tick()
            self.emit(
                "start",
                "extraction",
                f"extraction attempt {attempt}",
                {"max_attempts": self.max_attempts},
            )
            proposal, ext = self.propose(
                "extraction",
                lambda: extraction.propose(
                    self.llm, self.prof, self.samples, self.history["extraction"]
                ),
                lambda p: search_time.extraction(p, self.st, self.job, self.samples),
            )
            if ext is None:
                continue
            self.emit_proposal("extraction", proposal, ext)
            self.deploy(self.st, self.confs["index"], ext, {})
            report = self.check_search_time(lambda: self.extraction_report(skip=set()))
            if report.passed:
                self.confs["extraction"] = ext
                self.selection = None  # new fields: the CIM stage selects again
                self.emit("check_pass", "validator", f"extraction: PASS (attempt {attempt})")
                return True
            self.add_evidence("extraction", ext, report.evidence())
        return False

    def cim_stage(self) -> bool:
        """Design 7.16: fit score (code) -> selection (CIM mapper) -> bounds (code, one retry)
        -> mapping of only the chosen models -> Splunk's checks. A poor choice shown by the
        checks goes back to selection once per run; "no CIM model fits" builds without CIM."""
        if self.cim.catalog is None:  # no library package for the sandbox's CIM version
            self.selection = {**self.catalog_info(), "blocked": self.cim.blocked, "categories": []}
            self.emit_run(
                "info",
                "orchestrator",
                f"cim: blocked: {self.cim.blocked}. Parsing stages passed; the add-on is built "
                "without CIM mapping",
                {"reason": self.cim.blocked},
            )
            self.confs["cim"] = {}
            return True
        fields = self.field_values()
        # Provenance uses the field names Splunk actually extracted, not the model's profile
        # (a profile could declare a field named "if" and make a constant look sourced).
        extracted = {line.split(" (", 1)[0] for line in fields.splitlines()}
        # Each event's fields before the CIM layer, for the report's value pairs (an EVAL may
        # overwrite its own source field: action=accept becomes action=allowed).
        self.pre_cim = self.splunk.field_rows(self.index, self.st)
        self.enter("cim")
        evidence = ""
        while True:
            chosen = self.select_models(evidence)
            if chosen is None:
                return False  # refused twice: the stage failed (backtrack may follow)
            if not chosen:
                self.confs["cim"] = {}
                self.emit("check_pass", "validator", "cim: no CIM model fits; built without CIM")
                return True
            if self.map_models(chosen, fields, extracted):
                return True
            if self.reselected:
                return False
            self.reselected = True
            last = self.history["cim"][-1]["outcome"] if self.history["cim"] else ""
            evidence = last
            self.selection = None
            self.emit(
                "backtrack",
                "orchestrator",
                "cim: the CIM checks failed on the chosen models; back to selection once",
                {"from": "cim", "to": "selection", "because": last},
            )

    def map_models(self, chosen: list[tuple[str, str]], fields: str, extracted: set[str]) -> bool:
        cat = self.catalog
        models = [m for m, _ in chosen]
        summaries = "\n\n".join(cat.summary(m, ds) for m, ds in chosen)
        for attempt in range(1, self.max_attempts + 1):
            self.ctx["attempt"] = attempt
            self.tick()
            self.emit(
                "start",
                "cim_mapper",
                f"cim attempt {attempt}: models {', '.join(models)}",
                {"max_attempts": self.max_attempts},
            )
            proposal, cim = self.propose(
                "cim",
                lambda: cim_mapper.propose(
                    self.llm, self.prof, fields, summaries, self.history["cim"]
                ),
                lambda p: self.only_chosen(
                    p, models, search_time.cim(p, self.st, self.job, extracted, catalog=cat)
                ),
            )
            if cim is None:
                continue
            self.emit_proposal("cim", proposal, cim)
            self.deploy(self.st, self.confs["index"], self.confs["extraction"], cim)
            targets = {
                k.split("-", 1)[1] for k in cim["props"] if k.startswith(("EVAL-", "FIELDALIAS-"))
            }
            report = self.check_search_time(
                lambda targets=targets, cim=cim: self.cim_report(targets, cim=cim)
            )
            if report.passed:
                self.confs["cim"] = cim
                self.emit("check_pass", "validator", f"cim: PASS (attempt {attempt})")
                return True
            self.add_evidence("cim", cim, report.evidence())
        return False

    @staticmethod
    def only_chosen(proposal, models: list[str], cim: dict) -> dict:
        """The mapper may use only the models code accepted in the selection."""
        other = sorted({e.model for e in proposal.eventtypes} - set(models))
        if other:
            raise GuardrailBlock(f"eventtypes for models that were not selected: {other}")
        return cim

    def catalog_info(self) -> dict:
        cat = self.cim.catalog
        return {
            "catalog": {
                "source": cat.source if cat else None,
                "version": cat.version if cat else None,
                "environment": getattr(self, "sandbox", None),
            },
            "warning": self.cim.warning,
        }

    def select_models(self, evidence: str = "") -> list[tuple[str, str]] | None:
        """(model, dataset) chosen within code's bounds; [] when no CIM model fits; None when
        the selection was refused twice. Reuses a selection kept in the checkpoint."""
        if self.selection and self.selection.get("chosen") is not None:
            return [tuple(c) for c in self.selection["chosen"]]
        cat = self.catalog
        total = len(self.samples)
        rows = self.splunk.field_summary(self.index, self.st, total, maxvals=20)
        profiles = [
            p
            for p in fit.profiles_from_fieldsummary(rows, total)
            if p.name not in DEFAULT_FIELDS and not p.name.startswith("date_")
        ]
        candidates = fit.score(profiles, self.prof.event_categories, cat)
        shown = candidates[:SHOWN_CANDIDATES]
        cand_text = "\n".join(
            f"{c.model} / {c.dataset}: fit {c.fit:.2f}; " + "; ".join(c.evidence[:10])
            for c in shown
        )
        prof_text = "\n".join(
            f"{p.name}: coverage {p.coverage:.0%}, distinct {p.distinct}, shape {p.shape}, "
            "top " + ", ".join(f"{v} ({n})" for v, n in p.top[:8])
            for p in profiles
        )
        summaries = "\n\n".join(cat.summary(m) for m in dict.fromkeys(c.model for c in shown))
        history: list[dict] = []
        if evidence:
            history.append({"previous_choice_failed_the_cim_checks": evidence})
        refused: list[str] = []
        for _ in range(2):  # one retry with code's problems as evidence
            if reason := self.abort():
                raise RunAborted(reason)
            if time.monotonic() - self.started > WALL_CLOCK_S:
                raise BudgetExhausted("15-minute wall clock reached")
            try:
                sel = cim_mapper.select(
                    self.llm, self.prof, cand_text, prof_text, summaries, history
                )
            except BadOutput as e:
                refused = [f"bad output: {e}"]
                history.append({"problems": refused})
                continue
            check = fit.check_selection(sel, profiles, candidates, cat, self.cim.min_fit)
            if not check:
                self.selection = self.selection_record(sel, check, profiles, candidates, refused)
                self.selection["reselected"] = {"evidence": evidence[:4000]} if evidence else None
                self.emit(
                    "proposal",
                    "cim_mapper",
                    "  selection: "
                    + (", ".join(f"{m}.{d}" for m, d in self.selection["chosen"]) or "no fit"),
                    {"selection": selection_counts(self.selection)},
                )
                self.checkpoint(self.state())
                return [tuple(c) for c in self.selection["chosen"]]
            refused = list(check)
            self.emit(
                "guardrail_block",
                "gate",
                "  selection refused: " + "; ".join(refused[:5]),
                {"reason": refused[:20], "type": "selection"},
            )
            history.append({"selection": sel.model_dump(mode="json"), "problems": refused})
        self.add_evidence("cim", {}, "selection refused: " + "; ".join(refused[:10]))
        return None

    def selection_record(self, sel, check, profiles, candidates, refused: list[str]) -> dict:
        """The selection as the report shows it (design 7.16 step 6, UX C7)."""
        cat = self.catalog
        by_name = {p.name: p for p in profiles}
        by_key = {(c.model, c.dataset): c for c in candidates}
        best = {}
        for c in candidates:
            best.setdefault(c.model, c)
        chosen: list[list[str]] = []
        categories = []
        for cc in sel.categories:
            entries, unmapped = [], []
            for mc in cc.models:
                ds = mc.dataset or cat.root(mc.model)
                cand = by_key.get((mc.model, ds))
                required = cat.required(mc.model, ds)
                if [mc.model, ds] not in chosen:
                    chosen.append([mc.model, ds])
                plan = []
                for fp in mc.fields:
                    p = by_name.get(fp.source_field) if fp.source_field else None
                    counts = dict(p.top) if p else {}
                    plan.append(
                        {
                            "cim_field": fp.cim_field,
                            "source_field": fp.source_field,
                            "values": [{"value": v, "count": counts.get(v)} for v in fp.values],
                            "shape": p.shape if p else None,
                            "required": fp.cim_field in required,
                        }
                    )
                planned = {fp.cim_field: fp.source_field for fp in mc.fields}
                enums = []
                for e in mc.enums:
                    src = by_name.get(planned.get(e.cim_field) or "")
                    counts = dict(src.top) if src else {}
                    events = sum(counts.get(v, 0) for v in e.source_values)
                    enums.append({**e.model_dump(mode="json"), "events": events})
                for f, allowed in cat.expected_values(mc.model, ds).items():
                    src = by_name.get(planned.get(f) or "")
                    if src is None:
                        continue
                    covered = set(allowed)
                    covered |= {v for e in mc.enums if e.cim_field == f for v in e.source_values}
                    unmapped += [
                        {"model": mc.model, "cim_field": f, "value": v, "events": n}
                        for v, n in src.top
                        if v not in covered
                    ]
                entries.append(
                    {
                        "model": mc.model,
                        "dataset": ds,
                        "fit": cand.fit if cand else 0.0,
                        "required_matched": len(cand.required_matched) if cand else 0,
                        "required_total": len(required),
                        "reason": mc.reason,
                        "fields": plan,
                        "enums": enums,
                        "evidence": cand.evidence[:30] if cand else [],
                        "definition_sha256": cat.definition_hash(mc.model),
                        "splunk": None,
                    }
                )
            categories.append(
                {
                    "category": cc.category,
                    "models": entries,
                    "no_fit_reason": cc.no_fit_reason if not cc.models else None,
                    "rejected": [
                        {
                            "model": r.model,
                            "reason": r.reason,
                            "fit": best[r.model].fit if r.model in best else None,
                        }
                        for r in cc.rejected
                    ],
                    "unmapped": unmapped,
                }
            )
        return {
            **self.catalog_info(),
            "blocked": None,
            "categories": categories,
            "chosen": chosen,
            "reason_cites_unseen": sel.reason_cites_unseen,
            "flagged": list(check.flagged),
            "warnings": list(check.warnings),
            "refused_first": refused,
            "min_fit": self.cim.min_fit,
        }

    def selection_report(self) -> dict | None:
        """The selection with each model's Splunk result and the definitions used."""
        if self.selection is None:
            return None
        out = json.loads(json.dumps(self.selection))
        scores = {s.model: s for s in self.scores}
        for cat in out.get("categories", []):
            for m in cat["models"]:
                s = scores.get(m["model"])
                if s is not None:
                    m["splunk"] = {
                        "passed": s.passed,
                        "in_source": s.in_source,
                        "mapped": s.mapped,
                        "not_in_source": list(s.not_in_source),
                    }
        out["cim_definitions"] = self.cim_definitions()
        return out

    def cim_definitions(self) -> dict[str, str]:
        """Model -> definition hash of every model this run's CIM stage judged with."""
        if self.cim.catalog is None or not self.selection:
            return {}
        return self.cim.definitions([m for m, _ in self.selection.get("chosen") or []])

    # --- masked regression set (design 7.15, 7.19) ---------------------------------------

    def masked_regression(self, profile: LogProfile) -> tuple[dict, bytes | None]:
        """Mask this run's samples (fresh random key, held only here and discarded: no masking
        map exists), require a clean secret scan, ingest them under the test identity (same
        pmx_ index and sourcetype, their own source) and run the final checks on the installed
        package. Pass and clean: ({"status": "ready", "sha256"}, regression .tgz bytes);
        otherwise ({"status": "not_stored", "reason"}, None). Never fails the run."""
        try:
            from parsemaxxing.masking import mask_lines, secret_scan, survivors

            original = [ln for ln in self.text.splitlines() if ln.strip()]
            lines = mask_lines(original, secrets.token_bytes(32))
            text = "\n".join(lines) + "\n"
            if secret_scan(text):
                return {"status": "not_stored", "reason": "secret scan"}, None
            # An independent check: no real token may survive, except the package's own names
            # and values (appsec P17b-H1); fail closed.
            if survivors(original, lines, self.package_words(profile)):
                return {"status": "not_stored", "reason": "unmasked tokens"}, None
            manifest = {
                **mechanical.manifest_for(text, MASKED_NAME),
                "_text": text,
                "multiline": profile.multiline,
                "confirmed_tz": self.confs["index"].get("TZ"),
            }
            s = SampleSet(
                "masked regression set", Path(MASKED_NAME), text, manifest, profile, MASKED
            )
            encoding, bom = encoding_of(self.raw)
            if encoding == "utf-8":
                encoding = profile.encoding
            body = encode_like(text, encoding, bom > 0)
            self.caps.reserve(body_size(body))
            if reason := self.abort():  # a lost lease stops before the next Splunk write
                raise RunAborted(reason)
            since = time.time() - 60
            with self.lock():
                self.splunk.ingest(self.index, self.st, body, MASKED)
            self.splunk.wait_stable(self.index, self.st, source=MASKED)
            index = index_validator.validate(
                self.splunk,
                self.index,
                self.st,
                manifest,
                since,
                self.app,
                MASKED,
                self.confs["index"],
            )
            cim = self.confs["cim"]
            targets = {
                k.split("-", 1)[1] for k in cim.get("props", {}) if k.startswith(CIM_PREFIXES)
            }
            scores = self.scores
            final = self.cim_report(targets, s, cim=cim)
            self.scores = scores  # the run's own scores stay the reported ones
            report = Report(index.checks + final.checks)
            self.show_report(report, "masked regression set")
            if not report.passed:
                return {"status": "not_stored", "reason": "checks failed"}, None
            tgz = regression_tgz(text, self.job, len(lines))
            return {"status": "ready", "sha256": hashlib.sha256(tgz).hexdigest()}, tgz
        except (RunAborted, BudgetExhausted, IngestCapExceeded):
            raise
        except Exception as e:  # noqa: BLE001 - no masked set is a note, never a failed run
            self.emit(
                "info", "orchestrator", f"masked regression set: not kept ({type(e).__name__})"
            )
            return {"status": "not_stored", "reason": "error"}, None

    def package_words(self, profile: LogProfile) -> set[str]:
        """Names the package itself uses (app, sourcetypes, stanza names and conf keys, never
        values: a model-written REGEX or EVAL could quote a real token, appsec P17b-L7)."""
        words = {self.st, profile.sourcetype, self.app}

        def walk(node) -> None:
            if isinstance(node, dict):
                for k, v in node.items():
                    words.add(str(k))
                    walk(v)

        walk(self.confs)
        return words

    # --- checks ------------------------------------------------------------------------

    def check_search_time(self, make_report: Callable[[], Report]) -> Report:
        """Validate; if it fails, reload search-time config once and validate again."""
        report = make_report()
        if not report.passed:
            self.splunk.reload_search_time()
            report = make_report()
        self.show_report(report)
        return report

    def _set(self, s: SampleSet | None) -> tuple[dict, LogProfile, str | None]:
        return (s.manifest, s.profile, s.source) if s else (self.manifest, self.prof, None)

    def extraction_report(self, skip: set[str], s: SampleSet | None = None) -> Report:
        manifest, prof, source = self._set(s)
        rows = self.splunk.field_rows(self.index, self.st, source)
        if mechanical.is_mechanical(manifest):
            report = mechanical.validate_extraction(rows, prof, skip)
        else:
            report = extraction_validator.validate(rows, manifest, prof, skip)
            # A manifest checks only the fields it lists; every other value must still be
            # exactly in its own line (appsec M4).
            exact = mechanical.validate_extraction(rows, prof, skip).checks[1]
            report = Report([*report.checks, dataclasses.replace(exact, name="values in line")])
        regress = index_validator.regression(
            self.splunk, self.index, self.st, manifest, source, self.confs["index"]
        )
        return Report(report.checks + [_regressed(c, "index-time") for c in regress.checks])

    def cim_report(
        self, targets: set[str], s: SampleSet | None = None, cim: dict | None = None
    ) -> Report:
        """Sets self.scores to this sample set's scores. cim: the settings under test (a log
        without a manifest takes its data models from their tags)."""
        manifest, prof, source = self._set(s)
        if mechanical.is_mechanical(manifest):
            return self.cim_report_mechanical(targets, s, cim or self.confs["cim"])
        rows, children = self.model_rows(cim_validator.expected_by_model(manifest), source)
        report, self.scores = cim_validator.validate(rows, children, manifest, self.catalog)
        guards = self.meaning_guards(cim or self.confs["cim"], prof, source, list(rows))
        earlier = self.extraction_report(skip=targets, s=s)
        return Report(
            report.checks + guards + [_regressed(c, "extraction") for c in earlier.checks]
        )

    def meaning_guards(
        self, cim: dict, prof: LogProfile, source: str | None, models: list[str]
    ) -> list:
        """No invented CIM values, no source field mapped to both ends (both modes: a manifest
        covers only the fields it lists)."""
        props = {
            k: v for k, v in cim.get("props", {}).items() if k.startswith(("EVAL-", "FIELDALIAS-"))
        }
        rows = self.splunk.field_rows(self.index, self.st, source)
        extracted = {f.name for f in prof.fields}
        return [
            mechanical.check_directions(props, extracted),
            mechanical.check_invented(rows, props, models, self.catalog),
        ]

    def dm_rows(self, model: str, dataset: str, source: str | None) -> list[dict]:
        """Data model rows; the run's catalog names the datasets (the v1 list for bundled)."""
        cat = self.catalog
        kw = {} if cat.source == "bundled" else {"catalog": cat}
        return self.splunk.datamodel_rows(model, dataset, self.index, self.st, source, **kw)

    def model_rows(self, models, source: str | None) -> tuple[dict, dict]:
        cat = self.catalog
        rows, children = {}, {}
        for model in models:
            if model not in cat.models():
                continue
            rows[model] = self.dm_rows(model, cat.root(model), source)
            children[model] = {
                ds: len(self.dm_rows(model, ds, source)) for ds, _, _ in cat.children(model)
            }
        return rows, children

    def cim_report_mechanical(self, targets: set[str], s: SampleSet | None, cim: dict) -> Report:
        manifest, prof, source = self._set(s)
        rows, children = self.model_rows(mechanical.models_of(cim, self.catalog), source)
        mapped = targets | {f.name for f in prof.fields}
        report, self.scores = mechanical.validate_cim(
            rows,
            children,
            mapped,
            self.source_distinct(cim, prof, source),
            manifest["event_count"],
            self.catalog,
        )
        guards = self.meaning_guards(cim, prof, source, list(rows))
        earlier = self.extraction_report(skip=targets, s=s)
        return Report(
            report.checks + guards + [_regressed(c, "extraction") for c in earlier.checks]
        )

    def source_distinct(self, cim: dict, prof: LogProfile, source: str | None) -> dict[str, int]:
        """Distinct values of the source field(s) behind each CIM field: a CIM field that is
        constant while its source varies has been faked (the no-manifest constant check)."""
        if self.pre_cim:  # before the CIM layer: an EVAL may overwrite its own source field
            values: dict[str, set] = {}
            for r in self.pre_cim:
                if source is None or r.get("source") == source:
                    for k, v in r.items():
                        values.setdefault(k, set()).add(json.dumps(v, sort_keys=True))
            distinct = {k: len(v) for k, v in values.items()}
        else:
            summary = self.splunk.field_summary(
                self.index, self.st, self.manifest["event_count"], source
            )
            distinct = {r.get("field", ""): int(r.get("distinct_count") or 0) for r in summary}
        cat = self.catalog
        enumerated = {f for m in cat.models() for f in cat.expected_values(m)}
        out = {f.name: distinct.get(f.name, 0) for f in prof.fields}
        for key, value in cim.get("props", {}).items():
            if key.startswith("FIELDALIAS-"):
                src, _, dest = value.partition(" AS ")
                out[dest.strip()] = distinct.get(src.strip(), 0)
            elif key.startswith("EVAL-"):
                refs = search_time._references(value) & set(distinct)
                # Only a single-source EVAL can be judged: with several sources, the one each
                # event uses may be constant (dest = gateway on every login, found in the lab);
                # invented constants are caught by "CIM values from the event" instead.
                # A field with an allowed-value list (action) is judged however many fields it
                # reads: pinned to one allowed value while a source varies is faked (appsec H1).
                target = key.split("-", 1)[1]
                if len(refs) == 1 or (refs and target in enumerated):
                    out[target] = max(distinct[r] for r in refs)
                else:
                    out[target] = 0
        return out

    def report(self, s: SampleSet | None = None) -> dict:
        """The approval report's data, from the passing attempt's indexed events."""
        manifest, prof, source = self._set(s)
        cim_props = {
            k: v
            for k, v in self.confs["cim"].get("props", {}).items()
            if k.startswith(("EVAL-", "FIELDALIAS-"))
        }
        extracted = [f.name for f in prof.fields] + [k.split("-", 1)[1] for k in cim_props]
        try:
            rows = self.splunk.report_rows(self.index, self.st, report_mod.MAX_EVENTS, source)
        except Exception as e:  # noqa: BLE001 - a report problem must not fail a passing run
            self.emit_run(
                "info",
                "orchestrator",
                f"report: could not read events ({type(e).__name__}); recorded without one",
            )
            return {}
        built = report_mod.build(
            rows,
            list(dict.fromkeys(extracted)),
            cim_props,
            self.scores,
            self.last_pkg,
            len(self.samples),
            manifest["event_count"],
        )
        built["validation"] = "mechanical" if mechanical.is_mechanical(manifest) else "manifest"
        built["decisions"] = self.decisions(rows, cim_props, source, manifest)
        built["decisions"]["cim_selection"] = self.selection_report()
        built["decisions"]["format"] = {
            "hint": self.format_hint,
            "disagreement": self.format_disagreement,
            "format": prof.format,
            "payload_format": prof.payload_format,
            "encoding": prof.encoding,
            "header_lines": prof.header_lines,
            "time_source": prof.time_source,
        }
        built["key_check"] = self.key_check()
        built["cim_definitions"] = self.cim_definitions()
        return built

    def decisions(self, rows: list[dict], cim_props: dict, source, manifest: dict) -> dict:
        """What the agents decided, in plain values, for the human who approves: how the
        timestamp is read (with the first event's result) and how values map to the CIM."""
        settings = self.confs["index"]
        first = rows[0] if rows else {}
        values = []
        for key, expr in cim_props.items():
            if not key.startswith("EVAL-"):
                continue
            target = key.split("-", 1)[1]
            refs = sorted(search_time._references(expr) & {f.name for f in self.prof.fields})
            if not refs or (len(refs) > 1 and not (self.pre_cim and source is None)):
                continue
            try:
                pairs = self.value_pairs(refs, target, source)
            except Exception as e:  # noqa: BLE001 - a missing table must not fail a passing run
                values.append(
                    {
                        "cim_field": target,
                        "from": ", ".join(refs),
                        "pairs": [],
                        "unavailable": type(e).__name__,
                    }
                )
                continue
            entry = {"cim_field": target, "from": ", ".join(refs), "pairs": pairs}
            if pairs and all(p["from"] == p["to"] for p in pairs):  # copied unchanged
                entry = {**entry, "pairs": [], "identity": True, "distinct": len(pairs)}
            values.append(entry)
        return {
            "timestamp": {
                "time_prefix": settings.get("TIME_PREFIX"),
                "time_format": settings.get("TIME_FORMAT") or "recognised by Splunk",
                "tz": settings.get("TZ"),
                "confirmed_tz": manifest.get("confirmed_tz"),
                "first_raw": str(first.get("_raw", ""))[:300],
                "first_time": int(first.get("t", 0) or 0),
            },
            "values": values,
        }

    def value_pairs(self, fields: list[str], target: str, source: str | None) -> list[dict]:
        """Source value -> CIM value with counts. Events are matched by their raw line between
        the fields before the CIM layer and after it; without that snapshot (parser updates),
        Splunk counts them, which works when the CIM field has its own name. With several
        source fields, each event shows the ones it has (result=failure, verdict=deny)."""
        from collections import Counter

        def label(r: dict) -> str:
            if len(fields) == 1:
                return str(r.get(fields[0]))
            have = [f"{f}={r[f]}" for f in fields if r.get(f) not in (None, "", [])]
            return ", ".join(have) or "(none)"

        if self.pre_cim and source is None:
            before = {r.get(mechanical.RAW): label(r) for r in self.pre_cim}
            after = self.splunk.field_rows(self.index, self.st)
            counts = Counter(
                (before[r.get(mechanical.RAW)], str(r.get(target)))
                for r in after
                if r.get(mechanical.RAW) in before
            )
            return [{"from": a, "to": b, "count": n} for (a, b), n in counts.most_common(20)]
        if fields[0] == target:
            raise ValueError("no pre-CIM snapshot for a field that overwrites itself")
        return self.splunk.value_pairs(self.index, self.st, fields[0], target, source)

    def field_values(self, source: str | None = None) -> str:
        """Extracted fields with real values from the sample events, for the CIM mapper."""
        lines = []
        for r in self.splunk.field_summary(self.index, self.st, len(self.samples), source):
            name = r.get("field", "")
            if name in DEFAULT_FIELDS or name.startswith(("date_", "_")):
                continue
            try:
                top = [v["value"] for v in json.loads(r.get("values") or "[]")][:5]
            except (ValueError, TypeError, KeyError):
                top = []
            lines.append(
                f"{name} (count {r.get('count')}, distinct {r.get('distinct_count')}): "
                + ", ".join(map(str, top))
            )
        return "\n".join(lines)


def run(
    path: Path,
    llm: LLMClient,
    splunk: SplunkClient,
    test_index: str,
    packages_dir: Path,
    out: Callable[..., None] = print,
    timezone: str | None = None,
    vendor: str | None = None,
    product: str | None = None,
    keep: bool = False,
    max_attempts: int = MAX_ATTEMPTS,
    stages: tuple[str, ...] = STAGES,
    runs_dir: Path | None = None,
    caps: IngestCaps | None = None,
    job: str | None = None,
    state: dict | None = None,
    checkpoint: Callable[[dict], None] | None = None,
    review: bool = False,
    lock: Callable[[], AbstractContextManager] | None = None,
    abort: Callable[[], str | None] | None = None,
    record: Callable[..., None] | None = None,
    cim: CimContext | None = None,
    sandbox: str | None = None,
) -> RunResult:
    """review=True pauses after profiling (status "profile_review") until a human confirms;
    so does a log without a manifest whose timestamps carry no zone that nobody stated. state
    resumes a checkpointed run; record replaces the file run record (database mode).
    out takes each log line; an events.Structured out also gets the line's metadata.
    cim: the sandbox's CIM definitions and key table (orchestrator/cim_library.run_context);
    None means the bundled test catalog and no key table."""
    caps = caps or IngestCaps(runs_dir, job_mb=20, daily_mb=500)
    r = Run(path, llm, splunk, require_pmx_index(test_index), packages_dir, out, max_attempts, caps)
    r.job = job or r.job
    r.sandbox = sandbox
    if cim is not None:
        r.cim = cim
    r.lock, r.abort = lock or nullcontext, abort or (lambda: None)
    r.checkpoint = checkpoint or (lambda s: None)
    r.emit_run(
        "start",
        "orchestrator",
        f"job {r.job}: {path.name}, {r.manifest['event_count']} events in the manifest",
        start_detail("build", path, r.manifest, max_attempts, llm),
    )
    if r.cim.warning:
        r.emit_run("info", "orchestrator", f"cim: {r.cim.warning}", {"cim_warning": r.cim.warning})
    if cim is not None:
        r.announce_key_check()
    waiting = {"for": "profile_review"}
    fmt_wait = {"for": "profile_review", "reason": "format"}
    fmt_line = "profile review: code and the Profiler disagree on the format; waiting for a human"
    stated = timezone or (state or {}).get("tz_confirmed")  # typed by a human, never a hint
    r.tz_confirmed = (state or {}).get("tz_confirmed")
    tz_wait = {"for": "profile_review", "reason": "timezone"}
    tz_line = "profile review: the timestamps carry no timezone; waiting for a human to confirm it"
    if state and state.get("profile"):
        r.restore(state)
        if review:  # crashed between the profile checkpoint and the review pause (appsec L4)
            r.emit("human_wait", "human", "profile review: waiting for a human", waiting, **PROFILE)
            return RunResult(job=r.job, status="profile_review", attempts=0, tokens=llm.used)
        if r.needs_format():
            r.emit("human_wait", "human", fmt_line, fmt_wait, **PROFILE)
            return RunResult(job=r.job, status="profile_review", attempts=0, tokens=llm.used)
        if r.needs_timezone(stated):
            r.checkpoint({**r.state(), "needs_timezone": True})
            r.emit("human_wait", "human", tz_line, tz_wait, **PROFILE)
            return RunResult(job=r.job, status="profile_review", attempts=0, tokens=llm.used)
        r.emit_run(
            "info",
            "orchestrator",
            f"resumed at stage {r.stage_index + 1}/{len(stages)} after {r.attempts} attempts",
        )
    else:
        # Code detects the format first (design 7.17); the Profiler gets the hint as data and
        # its answer is cross-checked by code.
        r.format_hint = detect(r.raw).as_dict()
        models = r.cim.catalog.models() if r.cim.catalog is not None else None
        r.prof = profiler.profile(
            llm, r.samples, timezone, vendor, product, format_hint=r.format_hint, models=models
        )
        r.format_disagreement = profiler.cross_check(r.prof, r.format_hint)
        # Which lines the Validator ignores comes from code's detection (or a human), never
        # from the model alone (appsec P17c-L3).
        r.prof = r.prof.model_copy(
            update={"header_lines": int(r.format_hint.get("header_lines") or 0)}
        )
        r.emit(
            "proposal",
            "profiler",
            f"profile: {r.prof.format}, {r.prof.vendor}/{r.prof.product}, sourcetype "
            f"{r.prof.sourcetype}, timestamp {r.prof.timestamp_example!r}, tz in timestamp: "
            f"{r.prof.timezone_in_timestamp}, fields {len(r.prof.fields)}, "
            f"CIM {r.prof.cim_targets}",
            {
                "profile": r.prof.model_dump(mode="json"),
                "format_hint": r.format_hint,
                "format_disagreement": r.format_disagreement,
            },
            **PROFILE,
        )
        if r.format_disagreement:
            r.emit(
                "info",
                "orchestrator",
                f"format check: {r.format_disagreement}",
                {"format_disagreement": r.format_disagreement},
                **PROFILE,
            )
        # Decided now, so a normal review pause also asks for the zone (appsec M2).
        r.checkpoint({**r.state(), "needs_timezone": r.needs_timezone(stated)})
        if review:
            r.emit("human_wait", "human", "profile review: waiting for a human", waiting, **PROFILE)
            return RunResult(job=r.job, status="profile_review", attempts=0, tokens=llm.used)
        if r.needs_format():  # even when auto-approved: a human picks the format
            r.emit("human_wait", "human", fmt_line, fmt_wait, **PROFILE)
            return RunResult(job=r.job, status="profile_review", attempts=0, tokens=llm.used)
        if r.needs_timezone(stated):
            r.checkpoint({**r.state(), "needs_timezone": True})
            r.emit("human_wait", "human", tz_line, tz_wait, **PROFILE)
            return RunResult(job=r.job, status="profile_review", attempts=0, tokens=llm.used)
        r.emit("info", "orchestrator", "profile review: auto-approved", **PROFILE)
    # A stated timezone (upload form or profile review) is the one the add-on must use.
    r.settle(stated)
    r.app = test_app(r.prof.vendor, r.prof.product, r.job)
    if state and state.get("profile"):
        with r.lock():  # a crashed attempt may have left this job's own test app installed
            splunk.uninstall(r.app)
    result = RunResult(job=r.job, status="stage_failed", attempts=0, tokens=0, app=r.app)
    funcs = {"index-time": r.index_stage, "extraction": r.extraction_stage, "cim": r.cim_stage}
    try:
        i = r.stage_index
        while i < len(stages):
            r.stage_index = i
            if funcs[stages[i]]():
                i += 1
                r.stage_index = i
                r.checkpoint(r.state())
                continue
            r.emit(
                "budget",
                "orchestrator",
                f"{stages[i]}: FAIL after {max_attempts} attempts",
                {"reason": "attempts"},
                attempt=None,
            )
            if i > 0 and not result.backtracked:
                # One backtrack per run: the earlier stage may own the cause (design).
                result.backtracked = True
                last = r.history[stages[i]][-1]["outcome"] if r.history[stages[i]] else ""
                back = {"stage": stages[i - 1], "attempt": None}
                back["visit"] = r.visits.get(stages[i - 1], 0) + 1  # the visit it starts
                r.emit(
                    "backtrack",
                    "orchestrator",
                    f"backtrack: re-running {stages[i - 1]} once with {stages[i]}'s evidence",
                    {"from": stages[i], "to": stages[i - 1], "because": last},
                    **back,
                )
                r.add_evidence(
                    stages[i - 1], {}, f"a later stage ({stages[i]}) failed:\n{last}", **back
                )
                i -= 1
                continue
            result.failed_stage = stages[i]
            break
        else:
            result.status = "passed"
            r.emit_run(
                "info",
                "validator",
                f"holdout: learned from {len(r.samples)} lines, passed on the full file "
                f"({r.manifest['event_count']} events)",
                {"learned_from": len(r.samples), "validated_on": r.manifest["event_count"]},
            )
            emit_scores(r)
            if record is not None and r.last_pkg is not None and stages == STAGES:
                masked = r.masked_regression(r.prof)
                record(
                    r.job,
                    r.last_pkg,
                    vendor=r.prof.vendor,
                    product=r.prof.product,
                    sourcetype=r.prof.sourcetype,
                    test_sourcetype=r.st,
                    sample=path,
                    report={**r.report(), "masked_regression": masked[0]},
                    masked=masked,
                )
                r.emit_run(
                    "human_wait",
                    "human",
                    f"awaiting approval: sha256 {r.last_pkg.sha256}",
                    {"for": "approval", "sha256": r.last_pkg.sha256},
                )
            elif runs_dir is not None and r.last_pkg is not None and stages == STAGES:
                promote.record_passed_run(
                    runs_dir,
                    r.job,
                    r.last_pkg,
                    vendor=r.prof.vendor,
                    product=r.prof.product,
                    sourcetype=r.prof.sourcetype,
                    test_sourcetype=r.st,
                    sample=path,
                )
                r.emit_run(
                    "human_wait",
                    "human",
                    f"awaiting approval: parsemaxxing approve {r.job} --sha256 {r.last_pkg.sha256}",
                    {"for": "approval", "sha256": r.last_pkg.sha256},
                )
    except TimezoneUnconfirmed:
        # Back to profile review with everything else kept; the index-time stage starts again
        # once a human has stated the zone (new attempts, so never a reused sourcetype).
        r.stage_index = 0
        r.checkpoint({**r.state(), "needs_timezone": True})
        r.emit("human_wait", "human", tz_line, tz_wait, **PROFILE)
        result.status = "profile_review"
    except (BudgetExhausted, IngestCapExceeded) as e:
        result.failed_stage = "budget"
        r.emit_run("budget", "orchestrator", f"budget: {e}", {"reason": str(e)})
    finally:
        result.tokens, result.attempts = llm.used, r.attempts
        result.sourcetype, result.history, result.scores = r.st, r.history, r.scores
        result.cim_definitions = r.cim_definitions()
        if r.cim.catalog is not None and r.cim.catalog.source != "bundled":
            result.cim_version = r.cim.catalog.version
        if not keep:
            splunk.uninstall(r.app)
            for p in r.built:
                p.unlink(missing_ok=True)
    r.emit_run("info", "orchestrator", f"tokens used: {result.tokens}", {"tokens": result.tokens})
    return result


PROFILE = {"stage": "profile", "attempt": None, "visit": None}
SHOWN_CANDIDATES = 12  # ranked candidates the CIM mapper sees
MASKED = "parsemaxxing_masked"  # the masked regression set's source
MASKED_NAME = "masked.log"
CIM_PREFIXES = ("FIELDALIAS-", "EVAL-")


def regression_tgz(text: str, job: str, lines: int) -> bytes:
    """masked.log plus manifest.json (no real line, no key, no map), deterministic bytes."""
    body = text.encode("utf-8")
    manifest = json.dumps(
        {
            "job": job,
            "lines": lines,
            "sample_sha256": hashlib.sha256(body).hexdigest(),
            "masking": "per-set random HMAC key, discarded; no masking map kept",
        },
        sort_keys=True,
    ).encode("utf-8")
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tar:
            for name, data in ((MASKED_NAME, body), ("manifest.json", manifest)):
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o444
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def start_detail(job_type: str, path: Path, manifest: dict, max_attempts: int, llm) -> dict:
    return {
        "job_type": job_type,
        "file": path.name,
        "events": manifest["event_count"],
        "max_attempts": max_attempts,
        "token_ceiling": getattr(llm, "ceiling", None),
        "wall_clock_s": WALL_CLOCK_S,
    }


def emit_scores(r: Run) -> None:
    for s in r.scores:
        r.emit_run("info", "validator", s.line(), {"score": dataclasses.asdict(s)})


def report_lines(report: Report) -> list[str]:
    """The text of a Validator report, as the CLI has always printed it."""
    lines = []
    for c in report.checks:
        lines.append(
            f"  {'PASS' if c.passed else 'FAIL'} {c.name}: expected {c.expected}, actual {c.actual}"
        )
        lines.extend(f"    {e}" for e in c.examples + c.operator_detail)
    return lines


def report_detail(report: Report, sample_set: str | None = None) -> dict:
    """The checks as data. operator_detail stays out (it may carry splunkd host paths)."""
    return {
        "sample_set": sample_set,
        "checks": [
            {
                "name": c.name,
                "passed": c.passed,
                "expected": c.expected,
                "actual": c.actual,
                "examples": c.examples[:3],
            }
            for c in report.checks
        ],
    }


def print_report(report: Report, out: Callable[..., None], where: dict | None = None) -> None:
    """One Validator event for a report (outside a Run); `where` is its stage/attempt/visit."""
    lines = report_lines(report)
    if lines:
        kind = "check_pass" if report.passed else "check_fail"
        m = events.meta(kind, "validator", detail=report_detail(report), **(where or {}))
        events.sink(out)("\n".join(lines), m)
