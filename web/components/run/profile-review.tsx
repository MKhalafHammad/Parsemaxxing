"use client";

import { CircleCheck, Hand, PenLine, TriangleAlert, Undo2 } from "lucide-react";
import { useId, useState } from "react";

import { ActorChip } from "@/components/actors/actor";
import { AdminOnly, useSession } from "@/components/auth/session";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { Input, Label } from "@/components/ui/input";
import { Meter } from "@/components/ui/status";
import { Badge } from "@/components/ui/badge";
import { postJson, type FormatHint, type Profile } from "@/lib/api";
import { encodingWord, formatWord } from "@/lib/cim";

const headerWord = (n: number | undefined) => (!n ? "none" : `${n} header ${n === 1 ? "line" : "lines"}, never counted as an event`);

/** What the Profiler found, read-only: format details, timestamp, field coverage (no data models: 7.16). */
export function ProfileFindings({ profile }: { profile: Profile }) {
  return (
    <div className="grid gap-4">
      <ActorChip id="profiler" size="md" tagline />
      <dl aria-label="Format details" className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[auto_1fr]">
        <dt className="text-subtle">Format</dt>
        <dd>{formatWord(profile.format, profile.payload_format)}</dd>
        {profile.format === "syslog_payload" && profile.payload_format && (
          <>
            <dt className="text-subtle">Payload format</dt>
            <dd>{formatWord(profile.payload_format)}</dd>
          </>
        )}
        <dt className="text-subtle">Encoding</dt>
        <dd>{encodingWord(profile.encoding)}</dd>
        {["csv", "delimited", "w3c"].includes(profile.format) && (
          <>
            <dt className="text-subtle">Header lines</dt>
            <dd>{headerWord(profile.header_lines)}</dd>
          </>
        )}
        <dt className="text-subtle">Timestamp example</dt>
        <dd className="break-all font-mono text-[13px]">{profile.timestamp_example}</dd>
        <dt className="text-subtle">Timezone in the timestamp</dt>
        <dd>{profile.timezone_in_timestamp ? "Yes" : "No: the timezone below is applied"}</dd>
        <dt className="text-subtle">Event types</dt>
        <dd>{profile.event_categories.join(", ") || "none"}</dd>
      </dl>
      <div>
        <h4 className="mb-2 text-[13px] font-semibold text-muted">Fields, by share of sample events that carry them</h4>
        <ul className="grid gap-2 sm:grid-cols-2">
          {profile.fields.map((f) => (
            <li key={f.name}>
              <Meter label={f.name} value={f.coverage} max={1} text={`${Math.round(f.coverage * 100)}%`} tone={f.coverage >= 0.5 ? "run" : "warn"} />
            </li>
          ))}
        </ul>
        <p className="mt-2 text-[13px] text-subtle">The Profiler gives no confidence score; the coverage bars show how often each field appears.</p>
      </div>
    </div>
  );
}

type Form = { vendor: string; product: string; sourcetype: string; tz: string };

function Changed({ said }: { said: string }) {
  return (
    <span className="flex items-center gap-1 text-[13px]">
      <PenLine aria-hidden className="h-3.5 w-3.5 text-warn" /> You changed this. The Profiler said {said}.
    </span>
  );
}

/** Code's detected format next to the Profiler's answer (design 7.17); a disagreement needs a pick. */
function FormatCheck({ hint, disagreement, profile, choice, setChoice }: { hint: FormatHint; disagreement: string | null; profile: Profile; choice: "code" | "profiler" | null; setChoice: (c: "code" | "profiler") => void }) {
  const id = useId();
  const { isAdmin } = useSession();
  const [evidence, setEvidence] = useState(false);
  const code = formatWord(hint.format, hint.payload_format);
  const theirs = formatWord(profile.format, profile.payload_format);
  const evidenceList = (
    <ul className="grid gap-0.5">
      {hint.evidence.map((e, i) => (
        <li key={i} className="break-words">
          {e}
        </li>
      ))}
    </ul>
  );
  return (
    <section aria-labelledby={`${id}-t`} className="grid gap-2 rounded-md border border-line p-3 text-sm">
      <h3 id={`${id}-t`} className="text-base font-semibold">
        Format check
      </h3>
      {disagreement ? (
        <>
          <Badge variant="waiting" className="w-fit">
            <Hand aria-hidden className="h-3.5 w-3.5" /> Disagree: pick one
          </Badge>
          <p className="break-words">{disagreement}</p>
          <fieldset className="grid gap-2">
            <legend className="mb-1 font-semibold">Pick the format Splunk should use</legend>
            <label className="flex items-start gap-2">
              <input type="radio" name={`${id}-f`} checked={choice === "code"} disabled={!isAdmin} onChange={() => setChoice("code")} aria-describedby={`${id}-code`} className="mt-1 accent-[var(--focus)]" />
              <span>
                {code} - detected by code (confidence {hint.confidence.toFixed(2)})
                <span id={`${id}-code`} className="block text-[13px] text-muted">
                  Evidence: {hint.evidence.join("; ") || "none recorded"}
                </span>
                {choice === "code" && <Changed said={theirs} />}
              </span>
            </label>
            <label className="flex items-start gap-2">
              <input type="radio" name={`${id}-f`} checked={choice === "profiler"} disabled={!isAdmin} onChange={() => setChoice("profiler")} className="mt-1 accent-[var(--focus)]" />
              <span>{theirs} - the Profiler&apos;s answer</span>
            </label>
          </fieldset>
        </>
      ) : (
        <>
          <Badge variant="good" className="w-fit">
            <CircleCheck aria-hidden className="h-3.5 w-3.5" /> Agree
          </Badge>
          <p>Code detected: {code}. The Profiler says the same.</p>
          <p>
            Encoding: {encodingWord(hint.encoding)} · Header lines: {headerWord(hint.header_lines)}
          </p>
          <button type="button" aria-expanded={evidence} className="w-fit underline underline-offset-2" onClick={() => setEvidence(!evidence)}>
            {evidence ? "Hide detection evidence" : "Show detection evidence"}
          </button>
          {evidence && (
            <div className="grid gap-1 text-[13px]">
              <p>Confidence {hint.confidence.toFixed(2)}</p>
              {evidenceList}
            </div>
          )}
        </>
      )}
    </section>
  );
}

export function ProfileReview({
  job,
  profile,
  onDone,
  needsTimezone = false,
  hint = null,
  disagreement = null,
}: {
  job: string;
  profile: Profile;
  onDone: () => void;
  needsTimezone?: boolean;
  hint?: FormatHint | null;
  disagreement?: string | null;
}) {
  const original: Form = { vendor: profile.vendor, product: profile.product, sourcetype: profile.sourcetype, tz: profile.timezone_hint ?? "" };
  const [form, setForm] = useState<Form>(original);
  const [error, setError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);
  const { isAdmin } = useSession();
  const [choice, setChoice] = useState<"code" | "profiler" | null>(null);
  const picked = choice === "code" && hint ? { format: hint.format, payload_format: hint.payload_format } : { format: profile.format, payload_format: profile.payload_format ?? null };
  const payload = picked.format === "syslog_payload";
  const profilerTime = profile.time_source ?? "header";
  const [timeSource, setTimeSource] = useState<"header" | "payload">(profilerTime);
  const mustPick = Boolean(disagreement) && choice === null;
  // Header lines (CSV, TSV, W3C): a correction of 0 to 10 lines, never counted as events.
  const profilerHeaders = profile.header_lines ?? 0;
  const [headers, setHeaders] = useState(String(profilerHeaders));
  const headerFormat = ["csv", "delimited", "w3c"].includes(picked.format) || profilerHeaders > 0;
  const headerCount = /^\d+$/.test(headers) ? Number(headers) : NaN;
  const badHeaders = headerFormat && !(headerCount >= 0 && headerCount <= 10);

  async function confirm(e: React.FormEvent) {
    e.preventDefault();
    if (!isAdmin || mustPick || badHeaders) return; // display only: the engine refuses a viewer anyway
    if (needsTimezone && !form.tz.trim()) {
      setError("Choose the timezone the timestamps are written in.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await postJson(`/runs/${job}/profile`, {
        ...form,
        tz: form.tz || null,
        ...(disagreement && choice ? { format: picked.format, payload_format: picked.payload_format } : {}),
        ...(payload ? { time_source: timeSource } : {}),
        ...(headerFormat && headerCount !== profilerHeaders ? { header_lines: headerCount } : {}),
      });
      onDone();
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }

  const field = (id: keyof Form, label: string, hint?: string) => {
    const changed = form[id] !== original[id];
    return (
      <div className={changed ? "grid gap-1 rounded-md border-l-4 border-warn bg-warn-bg p-2" : "grid gap-1 p-2"}>
        <Label htmlFor={`pr-${id}`}>{label}</Label>
        <Input
          id={`pr-${id}`}
          value={form[id]}
          readOnly={!isAdmin}
          onChange={(e) => setForm({ ...form, [id]: e.target.value })}
          aria-describedby={[hint ? `pr-${id}-hint` : "", changed ? `pr-${id}-changed` : ""].filter(Boolean).join(" ") || undefined}
        />
        {hint && (
          <p id={`pr-${id}-hint`} className="text-[13px] text-subtle">
            {hint}
          </p>
        )}
        {changed && (
          <p id={`pr-${id}-changed`} className="flex flex-wrap items-center gap-2 text-[13px]">
            <PenLine aria-hidden className="h-3.5 w-3.5 text-warn" />
            <span>
              You changed this. The Profiler said <span className="font-mono">{original[id] || "(empty)"}</span>.
            </span>
            <button type="button" onClick={() => setForm({ ...form, [id]: original[id] })} className="inline-flex items-center gap-1 underline underline-offset-2">
              <Undo2 aria-hidden className="h-3.5 w-3.5" /> Undo
            </button>
          </p>
        )}
      </div>
    );
  };

  return (
    <section aria-labelledby="pr-title" className="grid gap-6">
      <div>
        <h3 id="pr-title" className="text-base font-semibold">
          Profile review
        </h3>
        <p className="text-sm text-muted">The Profiler read the samples. Check what it found, correct anything wrong, then confirm. The run continues from here.</p>
      </div>
      {needsTimezone && (
        <div role="alert" className="flex gap-2 rounded-md border border-warn bg-warn-bg p-3 text-sm">
          <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
          <div>
            <p className="font-semibold">Which timezone are these timestamps in?</p>
            <p>
              They carry no zone, and nothing in the file can prove one. The add-on will use exactly the timezone you confirm here
              {profile.timezone_hint ? (
                <>
                  ; the Profiler suggests <span className="font-mono">{profile.timezone_hint}</span>
                </>
              ) : null}
              .
            </p>
          </div>
        </div>
      )}
      {hint && <FormatCheck hint={hint} disagreement={disagreement} profile={profile} choice={choice} setChoice={setChoice} />}
      <ProfileFindings profile={profile} />
      <form onSubmit={confirm} className="grid gap-2 sm:grid-cols-2">
        {headerFormat && (
          <div className={headerCount !== profilerHeaders ? "grid gap-1 rounded-md border-l-4 border-warn bg-warn-bg p-2 sm:col-span-2" : "grid gap-1 p-2 sm:col-span-2"}>
            <Label htmlFor="pr-headers">Header lines</Label>
            <Input
              id="pr-headers"
              type="number"
              min={0}
              max={10}
              inputMode="numeric"
              className="max-w-24"
              value={headers}
              readOnly={!isAdmin}
              onChange={(e) => setHeaders(e.target.value)}
              aria-invalid={badHeaders}
              aria-describedby="pr-headers-help"
            />
            <p id="pr-headers-help" className={badHeaders ? "text-[13px] text-bad" : "text-[13px] text-subtle"}>
              {badHeaders ? "Use a whole number from 0 to 10." : "Lines at the top of the file that are never counted as events (0 to 10)."}
            </p>
            {headerCount !== profilerHeaders && !badHeaders && <Changed said={String(profilerHeaders)} />}
          </div>
        )}
        {payload && (
          <fieldset className="grid gap-2 p-2 text-sm sm:col-span-2">
            <legend className="mb-1 font-semibold">Event time comes from</legend>
            {(["header", "payload"] as const).map((t) => (
              <label key={t} className="flex items-start gap-2">
                <input type="radio" name="pr-time" checked={timeSource === t} disabled={!isAdmin} onChange={() => setTimeSource(t)} className="mt-1 accent-[var(--focus)]" />
                <span>
                  {t === "header" ? "The syslog header" : "The payload's own time (rt=)"}
                  {profilerTime === t && " (Profiler's choice)"}
                  {timeSource === t && profilerTime !== t && <Changed said={profilerTime === "header" ? "the syslog header" : "the payload's own time"} />}
                </span>
              </label>
            ))}
          </fieldset>
        )}
        {field("vendor", "Vendor")}
        {field("product", "Product")}
        {field("sourcetype", "Sourcetype", "vendor:product or vendor:product:type")}
        {field(
          "tz",
          needsTimezone ? "Timezone (required)" : "Timezone",
          needsTimezone || !profile.timezone_in_timestamp ? "IANA name, e.g. UTC or Asia/Tokyo" : "Not needed: timestamps carry an offset",
        )}
        <div className="p-2 sm:col-span-2">
          <span className="flex flex-wrap items-center gap-2">
            <AdminOnly>
              <Button type="submit" disabled={busy || mustPick || badHeaders} aria-describedby={mustPick ? "pr-pick" : undefined}>
                {busy ? "Confirming…" : "Confirm profile"}
              </Button>
            </AdminOnly>
            {mustPick && (
              <span id="pr-pick" className="text-sm text-muted">
                Pick a format in Format check first.
              </span>
            )}
          </span>
          {error && (
            <p role="alert" className="mt-2 text-sm text-bad">
              <ErrorText error={error} />
            </p>
          )}
        </div>
      </form>
    </section>
  );
}
