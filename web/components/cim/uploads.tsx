"use client";

import { CircleCheck, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";

import { Hash } from "@/components/addons/parts";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { Dialog } from "@/components/ui/dialog";
import { Input, Label } from "@/components/ui/input";
import { ApiError, CSRF_HEADER } from "@/lib/api";
import { refusal, SPEC_COMMAND, type CimUploadResult, type EnvRef, type SpecBundle } from "@/lib/cim";

/** POST multipart with upload progress (fetch has none); errors as ApiError like api(). */
function upload<T>(path: string, form: FormData, progress: (pct: number | null) => void): Promise<T> {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("POST", `/api/engine${path}`);
    x.setRequestHeader(CSRF_HEADER, "1");
    x.upload.onprogress = (e) => progress(e.lengthComputable ? Math.round((e.loaded / e.total) * 100) : null);
    x.upload.onload = () => progress(null); // sent: the engine is reading it now
    x.onerror = () => reject(new ApiError("the engine is not reachable", 502, "bad_gateway", ""));
    x.onload = () => {
      let body: { error?: Record<string, unknown>; detail?: unknown } = {};
      try {
        body = JSON.parse(x.responseText);
      } catch {}
      if (x.status >= 200 && x.status < 300) return resolve(body as T);
      const err = body.error ?? {};
      const msg = typeof err.message === "string" ? err.message : typeof body.detail === "string" ? body.detail : `request failed (${x.status})`;
      reject(new ApiError(msg, x.status, String(err.code ?? ""), String(err.request_id ?? ""), null, { reason: err.reason as string, member: err.member as string, sha256: err.sha256 as string, version: err.version as string }));
    };
    x.send(form);
  });
}

type Phase = { at: "idle" } | { at: "sending"; pct: number | null } | { at: "refused"; why: string; fix: string } | { at: "done" };

function useUpload() {
  const [phase, setPhase] = useState<Phase>({ at: "idle" });
  const [file, setFile] = useState<File | null>(null);
  return { phase, setPhase, file, setFile };
}

/** The refusal in the error pattern: what happened, why, what to do (role=alert, focused). */
function Refused({ first, why, fix }: { first: string; why: string; fix: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => ref.current?.focus(), [why]);
  return (
    <div ref={ref} tabIndex={-1} role="alert" className="grid gap-1 rounded-md border border-bad bg-bad-bg p-3 text-sm focus-visible:ring-2 focus-visible:ring-focus focus-visible:outline-none">
      <p className="font-semibold text-bad">{first}</p>
      <p className="break-words">{why}</p>
      <p>{fix}</p>
    </div>
  );
}

function Progress({ phase, what }: { phase: Phase; what: string }) {
  return (
    <p role="status" className="text-sm text-muted">
      {phase.at === "sending" ? (phase.pct !== null && phase.pct < 100 ? `Uploading ${what}… ${phase.pct}%` : "Reading the files…") : ""}
    </p>
  );
}

/** Focus the success heading when the dialog content is replaced by the result. */
function ResultHeading({ children }: { children: React.ReactNode }) {
  const ref = useRef<HTMLHeadingElement>(null);
  useEffect(() => ref.current?.focus(), []);
  return (
    <h3 ref={ref} tabIndex={-1} className="flex items-center gap-2 text-base font-semibold focus-visible:outline-none">
      <CircleCheck aria-hidden className="h-4 w-4 text-good" />
      {children}
    </h3>
  );
}

const CIM_NOTE =
  "Download Splunk_SA_CIM from Splunkbase under your own account and its terms. Parsemaxxing never ships, fetches or shares this package. It is stored only in this install, kept for good, and nothing in it is run: only default/app.conf and the data model files are read.";

/** Upload Splunk_SA_CIM (screens-cim.md "Upload dialog"); `expected` from a Missing row or a blocked tab. */
type Props = { open: boolean; onClose: () => void; expected?: { version: string; envs: EnvRef[] } | null; onDone: () => void };
type BodyProps = Props & { onBusy: (busy: boolean) => void };
// While a file is sending the dialog stays open, so a refusal is always seen (ux 17c F1).
export function CimUploadDialog(p: Props) {
  const [busy, setBusy] = useState(false);
  return (
    <Dialog open={p.open} onClose={() => !busy && p.onClose()} title="Upload Splunk_SA_CIM" description={CIM_NOTE}>
      <CimUpload {...p} onBusy={setBusy} />
    </Dialog>
  );
}

// The body mounts when the dialog opens, so every opening starts clean.
function CimUpload({ onClose, expected, onDone, onBusy }: BodyProps) {
  const id = useId();
  const { phase, setPhase, file, setFile } = useUpload();
  const [result, setResult] = useState<CimUploadResult | null>(null);
  const [checksum, setChecksum] = useState("");
  const envNames = expected?.envs.map((e) => e.name).join(", ") ?? "";
  const sum = checksum.trim().toLowerCase();
  const badSum = sum !== "" && !/^[0-9a-f]{64}$/.test(sum);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    if (expected) form.append("expected_version", expected.version);
    if (badSum) return;
    if (sum) form.append("expected_sha256", sum);
    setPhase({ at: "sending", pct: 0 });
    try {
      onBusy(true);
      const r = await upload<CimUploadResult>("/cim/library", form, (pct) => setPhase({ at: "sending", pct })).finally(() => onBusy(false));
      setResult(r);
      setPhase({ at: "done" });
      onDone();
    } catch (err) {
      setPhase({ at: "refused", ...refusal(err, "cim") });
    }
  }

  return phase.at === "done" && result ? (
        <div className="grid gap-3 text-sm">
          {result.created ? (
            <ResultHeading>Splunk_SA_CIM {result.version} added.</ResultHeading>
          ) : (
            <ResultHeading>Splunk_SA_CIM {result.version} is already in the library. Nothing changed.</ResultHeading>
          )}
          {result.created && <p>{result.models} data models read.</p>}
          <div className="grid gap-1">
            <span className="text-muted">SHA-256</span>
            <Hash sha={result.sha256} of={`Splunk_SA_CIM ${result.version}`} />
          </div>
          {expected && result.matches_expected === false && (
            <p className="flex items-start gap-1 text-warn">
              <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
              <span>
                This is {result.version}; {envNames} {expected.envs.length === 1 ? "runs" : "run"} {expected.version}, so it stays blocked.
              </span>
            </p>
          )}
          {result.unblocked.length > 0 && (
            <p>
              {result.unblocked.map((e) => e.name).join(", ")} can run CIM work again.
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button asChild variant="outline">
              <Link href={`/environments/cim-library/${result.version}`}>Open {result.version}</Link>
            </Button>
            <Button data-autofocus onClick={onClose}>
              Done
            </Button>
          </div>
        </div>
      ) : (
        <form onSubmit={send} className="grid gap-3">
          {expected && (
            <p className="text-sm">
              Expected version: {expected.version} (installed in {envNames})
            </p>
          )}
          <p className="text-sm">Accepted: Splunk_SA_CIM 6.3.0 or later and below 9.0.0, as a .tgz or .spl file up to 64 MB.</p>
          <div className="grid gap-1">
            <Label htmlFor={`${id}-file`}>Package file</Label>
            <Input id={`${id}-file`} type="file" accept=".tgz,.spl,.tar.gz" onChange={(e) => (setFile(e.target.files?.[0] ?? null), setPhase({ at: "idle" }))} />
          </div>
          <div className="grid gap-1">
            <Label htmlFor={`${id}-sum`}>Splunkbase checksum (optional)</Label>
            <Input
              id={`${id}-sum`}
              value={checksum}
              onChange={(e) => setChecksum(e.target.value)}
              aria-invalid={badSum}
              aria-describedby={`${id}-sum-help`}
              autoComplete="off"
              spellCheck={false}
              className="font-mono"
            />
            <p id={`${id}-sum-help`} className={badSum ? "text-[13px] text-bad" : "text-[13px] text-subtle"}>
              {badSum ? "Use the 64-character SHA-256 from the Splunkbase page." : "The SHA-256 Splunkbase shows for this download. The upload is refused if the file doesn't match it."}
            </p>
          </div>
          {phase.at === "refused" && <Refused first="Splunk_SA_CIM wasn't added." why={phase.why} fix={phase.fix} />}
          <Progress phase={phase} what="Splunk_SA_CIM" />
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" disabled={phase.at === "sending"} onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={!file || badSum || phase.at === "sending"}>
              Upload
            </Button>
          </div>
        </form>
      );
}

/** Upload a spec bundle; `expected` from a Missing row (the Splunk version and who runs it). */
export function SpecUploadDialog(p: Props) {
  const [busy, setBusy] = useState(false);
  return (
    <Dialog open={p.open} onClose={() => !busy && p.onClose()} title={p.expected ? `Upload spec bundle for Splunk ${p.expected.version}` : "Upload spec bundle"}>
      <SpecUpload {...p} onBusy={setBusy} />
    </Dialog>
  );
}

function SpecUpload({ onClose, expected, onDone, onBusy }: BodyProps) {
  const id = useId();
  const { phase, setPhase, file, setFile } = useUpload();
  const [result, setResult] = useState<(SpecBundle & { created: boolean; used_by: EnvRef[]; matches_expected: boolean | null }) | null>(null);
  const envNames = expected?.envs.map((e) => e.name).join(" and ") ?? "";
  // The engine refuses a bundle for another Splunk version (409 version_mismatch) until the admin confirms.
  const [mismatch, setMismatch] = useState<string | null>(null);

  async function send(e?: React.FormEvent, confirmMismatch = false) {
    e?.preventDefault();
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    if (expected) form.append("expected_version", expected.version);
    if (confirmMismatch) form.append("confirm_mismatch", "true");
    setMismatch(null);
    setPhase({ at: "sending", pct: 0 });
    try {
      onBusy(true);
      const r = await upload<NonNullable<typeof result>>("/specs", form, (pct) => setPhase({ at: "sending", pct })).finally(() => onBusy(false));
      setResult(r);
      setPhase({ at: "done" });
      onDone();
    } catch (err) {
      if (err instanceof ApiError && err.reason === "version_mismatch") {
        setMismatch(err.version || "another version");
        setPhase({ at: "idle" });
        return;
      }
      setPhase({ at: "refused", ...refusal(err, "spec") });
    }
  }

  return phase.at === "done" && result ? (
        <div className="grid gap-3 text-sm">
          {result.created ? (
            <ResultHeading>Spec bundle for Splunk {result.version} added.</ResultHeading>
          ) : (
            <ResultHeading>Splunk {result.version} already has a spec bundle. Nothing changed.</ResultHeading>
          )}
          <p>
            {result.keys.toLocaleString("en")} settings read.
            {result.used_by.length > 0 && ` The settings key check now runs for ${result.used_by.map((e) => e.name).join(" and ")}.`}
          </p>
          {expected && result.matches_expected === false && (
            <p className="flex items-start gap-1 text-warn">
              <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
              <span>
                This bundle is for Splunk {result.version}; {envNames} {expected.envs.length === 1 ? "runs" : "run"} {expected.version}, so the key check stays skipped there.
              </span>
            </p>
          )}
          <div className="grid gap-1">
            <span className="text-muted">SHA-256</span>
            <Hash sha={result.sha256} of={`the spec bundle for Splunk ${result.version}`} />
          </div>
          <div className="flex justify-end">
            <Button data-autofocus onClick={onClose}>
              Done
            </Button>
          </div>
        </div>
      ) : (
        <form onSubmit={send} className="grid gap-3 text-sm">
          <p>On any node that runs Splunk {expected?.version ?? "the version you need"}, run:</p>
          <pre className="overflow-x-auto rounded-md bg-surface-2 p-2 font-mono text-[13px] whitespace-pre-wrap break-all">{SPEC_COMMAND}</pre>
          <CopyButton text={SPEC_COMMAND} label="Copy command" failed="Select the command and copy it." />
          <p className="text-muted">
            These files are part of your Splunk installation. Parsemaxxing reads only the .spec files, system/default/props.conf and splunk.version; it stores the result only in this install and never shares it.
          </p>
          <div className="grid gap-1">
            <Label htmlFor={`${id}-file`}>Spec bundle file</Label>
            <Input id={`${id}-file`} type="file" accept=".tgz,.tar.gz" onChange={(e) => (setFile(e.target.files?.[0] ?? null), setPhase({ at: "idle" }))} />
          </div>
          {phase.at === "refused" && <Refused first="The spec bundle wasn't added." why={phase.why} fix={phase.fix} />}
          {mismatch && expected && (
            <div role="alert" className="grid gap-2 rounded-md border border-warn bg-warn-bg p-3">
              <p className="flex items-start gap-1">
                <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
                <span>
                  This bundle is for Splunk {mismatch}; {envNames} {expected.envs.length === 1 ? "runs" : "run"} {expected.version}. Nothing is saved yet.
                </span>
              </p>
              <span className="flex gap-2">
                <Button type="button" size="sm" onClick={() => void send(undefined, true)}>
                  Save it for {mismatch}
                </Button>
                <Button type="button" size="sm" variant="outline" onClick={() => setMismatch(null)}>
                  Cancel
                </Button>
              </span>
            </div>
          )}
          <Progress phase={phase} what="the spec bundle" />
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" disabled={phase.at === "sending"} onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={!file || phase.at === "sending"}>
              Upload
            </Button>
          </div>
        </form>
      );
}
