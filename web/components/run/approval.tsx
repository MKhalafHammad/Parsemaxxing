"use client";

import { Download, ShieldAlert, TriangleAlert } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { ActorAvatar } from "@/components/actors/actor";
import { AdminOnly } from "@/components/auth/session";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { Dialog } from "@/components/ui/dialog";
import { ErrorText } from "@/components/ui/error-text";
import { Meter, ToneIcon } from "@/components/ui/status";
import { api, ApiError, postJson, type Report, type RunDetail, type UpdateReview } from "@/lib/api";
import { STAGE_LABEL } from "@/lib/events";
import type { Phase } from "@/lib/phases";
import { changesFromUnified, confRows } from "@/lib/settings-diff";

import { ConfigView, SettingsDiff } from "./config-view";
import { DataModelSelection, flaggedChoices, KeyCheckRow } from "./data-model-selection";
import { EventCompare } from "./event-compare";

export function ApprovalSummary({ report, phases, source }: { report: Report; phases: Phase[]; source?: string }) {
  const worked = phases.filter((p) => p.attempts > 0);
  return (
    <section aria-labelledby="summary-title" className="grid gap-4">
      <h3 id="summary-title" className="text-base font-semibold">
        Summary
      </h3>
      <FlaggedLine report={report} />
      <p className="text-sm">
        Learned from <strong>{report.holdout.learned_from}</strong> lines, passed on <strong>{report.holdout.validated_on}</strong> events (the full file). Every check ran in Splunk.
      </p>
      <p className="flex items-start gap-2 text-sm">
        <ToneIcon tone="good" />
        {report.validation === "mechanical" ? (
          <span>
            <strong>Checked on every event, with no answer key:</strong> one event per record; each time read by code from its own line; every extracted value exactly as written in its line; CIM values traced to the event or from the allowed lists. What it cannot prove is meaning: the decisions below are the agents&apos;, so check them before approving.
          </span>
        ) : source === "uploaded" ? (
          <span>
            <strong>Checked against the uploaded manifest:</strong> an answer key supplied with the log, not verified by Parsemaxxing; values it does not list were checked against their own lines.
          </span>
        ) : (
          <span>
            <strong>Verified against known answers:</strong> a generator sample, checked against its own truth manifest from the repository.
          </span>
        )}
      </p>
      {report.key_check && (
        <div className="grid gap-1">
          <h4 className="text-[13px] font-semibold text-muted">How it was validated</h4>
          <KeyCheckRow check={report.key_check} />
        </div>
      )}
      <div className="grid gap-4 md:grid-cols-2">
        <div className="grid content-start gap-3">
          <h4 className="text-[13px] font-semibold text-muted">CIM scores</h4>
          {report.scores.map((s) => (
            <div key={s.model} className="grid gap-1">
              <Meter
                label={s.model}
                value={s.passed}
                max={s.in_source || 1}
                text={`${s.passed} of ${s.in_source} required fields pass`}
                tone={s.passed === s.in_source ? "good" : "bad"}
              />
              <p className="text-[13px] text-subtle">
                Mapped {s.mapped} of {s.in_source} · not in this source (no penalty): {s.not_in_source.length ? s.not_in_source.join(", ") : "none"}
              </p>
            </div>
          ))}
        </div>
        <div className="grid content-start gap-2">
          <h4 className="text-[13px] font-semibold text-muted">Attempts per phase</h4>
          <ul className="grid gap-1.5">
            {worked.map((p) => (
              <li key={p.id} className="flex items-center gap-2 text-sm">
                <ActorAvatar id={p.owner} size="sm" />
                <span className="flex-1">{p.label}</span>
                <span className="tabular-nums">
                  {p.attempts} {p.attempts === 1 ? "attempt" : "attempts"}
                </span>
              </li>
            ))}
          </ul>
          <nav aria-label="Report sections" className="mt-2 flex flex-wrap gap-3 text-sm">
            {report.decisions && (
              <a href="#decisions" className="underline underline-offset-2">
                Decisions the agents made
              </a>
            )}
            <a href="#raw-parsed" className="underline underline-offset-2">
              Raw vs parsed
            </a>
            <a href="#config" className="underline underline-offset-2">
              Configuration as tested
            </a>
            {report.update && (
              <a href="#update" className="underline underline-offset-2">
                Changes against production
              </a>
            )}
          </nav>
        </div>
      </div>
    </section>
  );
}

/** On load, next to the decision: data model choices code flagged, linking to the section (ux 17c M3). */
function FlaggedLine({ report }: { report: Report }) {
  const flagged = flaggedChoices(report.decisions?.cim_selection);
  if (!flagged.length) return null;
  const cats = [...new Set(flagged.map((f) => f.c.category))];
  return (
    <p className="flex items-start gap-2 rounded-md border border-warn bg-warn-bg p-2 text-sm">
      <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
      <span>
        {cats.length} data model {cats.length === 1 ? "choice is" : "choices are"} flagged for you: {cats.join(", ")}.{" "}
        <a
          href="#data-model-selection"
          className="underline underline-offset-2"
          onClick={() => requestAnimationFrame(() => document.getElementById("data-model-selection")?.focus())}
        >
          Check it
        </a>
      </span>
    </p>
  );
}

/** What the agents decided, in plain values: how the timestamp is read and how values map. */
export function Decisions({ report }: { report: Report }) {
  const d = report.decisions;
  if (!d) return null;
  const ts = d.timestamp;
  const first = ts.first_time ? new Date(ts.first_time * 1000).toISOString().replace(".000Z", "Z") : "";
  const aliases = report.mapping.filter((m) => m.kind === "FIELDALIAS");
  return (
    <section aria-labelledby="decisions" className="grid gap-3">
      <h3 id="decisions" className="scroll-mt-4 text-base font-semibold">
        Decisions the agents made
      </h3>
      <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[auto_1fr]">
        <dt className="text-subtle">Timestamp</dt>
        <dd>
          <span className="font-mono text-[13px]">{ts.time_format}</span>
          {ts.time_prefix ? (
            <>
              {" "}
              after <span className="font-mono text-[13px]">{ts.time_prefix}</span>
            </>
          ) : null}
        </dd>
        <dt className="text-subtle">Timezone</dt>
        <dd>
          {ts.tz ?? "from each timestamp"}
          {ts.confirmed_tz ? " (confirmed by you)" : ""}
        </dd>
        {first && (
          <>
            <dt className="text-subtle">First event</dt>
            <dd className="grid gap-1">
              <span className="break-all font-mono text-[13px]">{ts.first_raw}</span>
              <span>
                read as <strong className="tabular-nums">{first}</strong>
              </span>
            </dd>
          </>
        )}
      </dl>
      {aliases.length > 0 && (
        <ul aria-label="Field meanings" className="grid gap-1 text-sm">
          {aliases.map((m) => (
            <li key={m.cim_field}>
              <span className="font-mono">{m.cim_field}</span> ← <span className="font-mono">{m.from}</span>
              {m.example ? <span className="text-subtle"> · e.g. {m.example}</span> : null}
            </li>
          ))}
        </ul>
      )}
      {d.values.map((v) => (
        <div key={v.cim_field} className="grid gap-1">
          <h4 className="text-[13px] font-semibold text-muted">
            <span className="font-mono">{v.cim_field}</span> from <span className="font-mono">{v.from}</span>
          </h4>
          {v.identity ? (
            <p className="text-sm text-muted">Copied unchanged ({v.distinct} distinct values).</p>
          ) : v.pairs.length ? (
            <ul aria-label={`${v.cim_field} values`} className="flex flex-wrap gap-2 text-sm">
              {v.pairs.map((p, i) => (
                <li key={`${i}-${p.from}`} className="rounded-md bg-surface-2 px-2 py-1">
                  <span className="font-mono">{p.from}</span> → <span className="font-mono">{p.to}</span>
                  <span className="text-subtle"> · {p.count} events</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-subtle">Counts unavailable for this field.</p>
          )}
        </div>
      ))}
      <DataModelSelection selection={d.cim_selection} />
    </section>
  );
}

export function UpdateNotes({ update }: { update: UpdateReview }) {
  return (
    <section aria-labelledby="update" className="grid gap-3">
      <h3 id="update" className="scroll-mt-4 text-base font-semibold">
        Parser update: {update.app} {update.version_from} → {update.version_to}
      </h3>
      <p className="text-sm text-muted">
        Patched: {update.patched.length ? update.patched.map((s) => STAGE_LABEL[s] ?? s).join(", ") : "nothing"}. Every check passed on the new samples and on every earlier version&apos;s samples. Promotion replaces default/ in place and keeps local/.
      </p>
      {update.overrides.length > 0 ? (
        <div role="alert" className="flex gap-2 rounded-md border border-warn bg-warn-bg p-3 text-sm">
          <ShieldAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
          <div>
            <p className="mb-1 font-semibold">Overrides that would hide this fix</p>
            <ul className="list-disc pl-5">
              {update.overrides.map((o, i) => (
                <li key={`${i}-${o}`} className="break-words">
                  {o}
                </li>
              ))}
            </ul>
          </div>
        </div>
      ) : (
        <p className="flex items-center gap-2 text-sm text-muted">
          <ToneIcon tone="good" /> No local/ override touches the changed settings.
        </p>
      )}
      {update.notes.length > 0 && (
        <ul className="grid gap-1 text-sm">
          {update.notes.map((n, i) => (
            <li key={`${i}-${n}`} className="flex gap-2">
              <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
              {n}
            </li>
          ))}
        </ul>
      )}
      <h4 className="text-[13px] font-semibold text-muted">Changes against production</h4>
      {update.changes ? (
        <SettingsDiff label="Changes against production" changes={update.changes} />
      ) : Object.keys(update.diff ?? {}).length ? (
        <SettingsDiff label="Changes against production" changes={changesFromUnified(update.diff)} />
      ) : (
        <p className="text-sm text-muted">No changes were recorded for this update.</p>
      )}
      <p className="text-sm">
        To undo after promotion: <code className="rounded bg-surface-2 px-1 font-mono text-[13px]">{update.rollback}</code>
      </p>
    </section>
  );
}

export function ApprovalView({ run, report, phases, fieldOrder, tzNote, masked }: { run: RunDetail; report: Report; phases: Phase[]; fieldOrder: string[]; tzNote?: string; masked: MaskedState }) {
  return (
    <div className="grid gap-8">
      <ApprovalSummary report={report} phases={phases} source={typeof run.form.validation === "string" ? run.form.validation : undefined} />
      <Decisions report={report} />
      {report.update && <UpdateNotes update={report.update} />}
      <section aria-labelledby="raw-parsed" className="grid gap-3">
        <h3 id="raw-parsed" className="scroll-mt-4 text-base font-semibold">
          Raw vs parsed
        </h3>
        <EventCompare
          report={report}
          fieldOrder={fieldOrder}
          tzNote={tzNote}
          old={report.update?.old_event ? { label: `Old format (${report.update.version_from} samples)`, event: report.update.old_event } : undefined}
        />
      </section>
      <section aria-labelledby="config" className="grid gap-3">
        <h3 id="config" className="scroll-mt-4 text-base font-semibold">
          Configuration as tested
        </h3>
        <ConfigView rows={Object.entries(report.confs).flatMap(([file, text]) => confRows(file, text))} />
      </section>
      <MaskedRegression masked={masked} />
      {run.status === "done" && (
        <p role="status" className="flex items-center gap-2 rounded-md bg-good-bg p-3 text-sm">
          <ToneIcon tone="good" /> Promoted as <span className="font-mono">{run.record.app}</span> · smoke test {run.record.smoke}
        </p>
      )}
    </div>
  );
}

type Masked = { status: "ready"; sha256: string; line_count: number; lines: string[] } | { status: "not_stored"; reason: string };
/** The masked set as the approver has it: `seen` once its lines were shown on the report. */
export type MaskedState = { m: Masked | null; error: string | Error; loaded: boolean; seen: boolean; markSeen: () => void };
export const UNLOADED_MASKED = "The masked sample set couldn't be loaded, so it won't be kept with this version.";

/** GET /runs/{job}/masked-regression once the report exists. A 404 is a run from before masked sets. */
export function useMasked(job: string, enabled: boolean): MaskedState {
  const [m, setM] = useState<Masked | null>(null);
  const [error, setError] = useState<string | Error>("");
  const [loaded, setLoaded] = useState(false);
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    if (!enabled) return;
    api<Masked>(`/runs/${job}/masked-regression`).then(
      (r) => (setM(r), setLoaded(true)),
      (e) => (setError(e instanceof ApiError && e.status === 404 ? "" : e), setLoaded(true)),
    );
  }, [job, enabled]);
  const markSeen = useCallback(() => setSeen(true), []);
  return { m, error, loaded, seen, markSeen };
}

/** The masked sample set kept with the version for update tests: the approver checks it (appsec). */
export function MaskedRegression({ masked }: { masked: MaskedState }) {
  const { m, error, markSeen } = masked;
  const ready = m?.status === "ready";
  useEffect(() => {
    if (ready) markSeen();
  }, [ready, markSeen]);
  if (!m && !error) return null; // loading, or a run from before masked sets
  return (
    <section aria-labelledby="masked" className="grid gap-3">
      <h3 id="masked" className="scroll-mt-4 text-base font-semibold">
        Masked regression set
      </h3>
      {error ? (
        <div role="alert" className="grid gap-1 text-sm">
          <p className="flex items-start gap-2">
            <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
            {UNLOADED_MASKED}
          </p>
          <span className="text-muted">
            <ErrorText error={error} />
          </span>
        </div>
      ) : m!.status === "not_stored" ? (
        <p className="flex items-start gap-2 text-sm">
          <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
          <span>No masked sample set will be kept: {m!.reason}. Updates will need fresh samples.</span>
        </p>
      ) : (
        <>
          <p className="text-sm">Approving also keeps this masked sample set with the version for future update tests. Check that no real names, hosts or secrets remain.</p>
          <p className="flex flex-wrap items-center gap-2 text-sm">
            <span className="text-muted">SHA-256</span>
            <code className="font-mono text-[13px] break-all">{m!.sha256}</code>
            <CopyButton text={m!.sha256} failed="Select the hash and copy it." name="Copy SHA-256 of the masked regression set" />
          </p>
          <section
            role="region"
            aria-label={`Masked sample lines, ${m!.lines.length} of ${m!.line_count}`}
            tabIndex={0}
            className="max-h-96 overflow-auto rounded-xl border border-line focus-visible:ring-2 focus-visible:ring-focus focus-visible:outline-none"
          >
            <ol className="py-2 font-mono text-[13px] leading-6">
              {m!.lines.map((l, i) => (
                <li key={i} className="grid grid-cols-[3.25rem_1fr]">
                  <span aria-hidden className="border-r border-line pr-3 text-right text-subtle select-none">
                    {i + 1}
                  </span>
                  <span className="pl-3 whitespace-pre-wrap break-all">{l}</span>
                </li>
              ))}
            </ol>
          </section>
          {m!.line_count > m!.lines.length && (
            <p className="text-[13px] text-muted">
              Showing the first {m!.lines.length} of {m!.line_count} lines.
            </p>
          )}
        </>
      )}
    </section>
  );
}

/** Sticky decision bar: Approve (with the SHA-256 and a second confirmation), Reject, Download. */
export function DecisionBar({ run, onDone, masked }: { run: RunDetail; onDone: () => void; masked: MaskedState }) {
  const [confirming, setConfirming] = useState<"approve" | "reject" | null>(null);
  const [error, setError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);
  const sha = run.record.sha256_test ?? "";
  const update = run.record.report?.update;
  const awaiting = run.status === "awaiting_approval";
  const hashed = /^[0-9a-f]{64}$/.test(sha); // approve names exactly one package, or is not offered

  async function act(kind: "approve" | "reject") {
    setBusy(true);
    setError("");
    try {
      // The masked set is kept only when the approver was shown it (appsec P17b-M4).
      const keep = masked.seen && masked.m?.status === "ready" ? { masked_sha256: masked.m.sha256 } : {};
      await postJson(`/runs/${run.job}/${kind}`, kind === "approve" ? { sha256: sha, ...keep } : {});
      setConfirming(null);
      onDone();
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="decide" className="glass-strong sticky bottom-3 z-20 rounded-2xl px-4 py-3 shadow-2xl">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <h2 id="decide" className="text-sm font-semibold">
            {awaiting ? "Your decision" : "Package"}
          </h2>
          <p className="truncate font-mono text-[12px] text-muted" title={sha}>
            SHA-256 {sha}
          </p>
        </div>
        <Button asChild variant="outline">
          <a href={`/api/engine/runs/${run.job}/package`}>
            <Download aria-hidden className="h-4 w-4" /> Download .tgz
          </a>
        </Button>
        {awaiting && (
          <>
            <AdminOnly>
              <Button variant="destructive" onClick={() => setConfirming("reject")}>
                Reject…
              </Button>
            </AdminOnly>
            <AdminOnly>
              <Button disabled={!hashed} onClick={() => setConfirming("approve")}>
                Approve…
              </Button>
            </AdminOnly>
          </>
        )}
      </div>
      {error && !confirming && (
        <p role="alert" className="mt-2 text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
      <Dialog
        open={confirming !== null}
        onClose={() => setConfirming(null)}
        role="alertdialog"
        title={confirming === "approve" ? "Approve this package?" : "Reject this run?"}
      >
        <p className="text-sm">
          {confirming === "approve"
            ? update
              ? `Approve exactly this package (${sha.slice(0, 12)}…)? A worker then replaces ${update.app} ${update.version_from} in place with ${update.version_to} (local/ is kept) and runs a smoke test.`
              : `Approve exactly this package (${sha.slice(0, 12)}…)? A worker then installs it under its real name and runs a smoke test.`
            : "Reject this run? Nothing is promoted."}
        </p>
        {confirming === "approve" && <p className="break-all rounded bg-surface-2 p-2 font-mono text-[12px]">SHA-256 {sha}</p>}
        {confirming === "approve" && masked.error && <p className="text-sm">{UNLOADED_MASKED}</p>}
        {update && confirming === "approve" && <p className="text-sm">To undo later: <code className="font-mono text-[13px]">{update.rollback}</code></p>}
        {error && (
          <p role="alert" className="text-sm text-bad">
            <ErrorText error={error} />
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button data-autofocus variant="outline" onClick={() => setConfirming(null)}>
            Cancel
          </Button>
          <Button disabled={busy} variant={confirming === "reject" ? "destructive" : "default"} onClick={() => confirming && act(confirming)}>
            {confirming === "approve" ? "Yes, approve" : "Yes, reject"}
          </Button>
        </div>
      </Dialog>
    </section>
  );
}
