"use client";

import { FlaskConical } from "lucide-react";
import Link from "next/link";
import { useId, useState } from "react";

import { Hash } from "@/components/addons/parts";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { ErrorText } from "@/components/ui/error-text";
import { Input, Label } from "@/components/ui/input";
import { ApiError, postJson } from "@/lib/api";
import { cmpVersion, isIntegrityError, isMissingError, plural, type AddonVersion } from "@/lib/addons";

export type LabMode = "revert" | "forward" | "install";
/** What the lab action does for `target`, given what lab runs (by version order); null: it runs it. */
export function labMode(target: string, current: string | null): LabMode | null {
  if (!current) return "install";
  const c = cmpVersion(target, current);
  return c === 0 ? null : c < 0 ? "revert" : "forward";
}
export const LAB_LABEL: Record<LabMode, string> = { revert: "Revert lab to this version…", forward: "Roll lab forward to this version…", install: "Install on lab…" };
const BUSY: Record<LabMode, string> = { revert: "Reverting lab…", forward: "Rolling lab forward…", install: "Installing on lab…" };

type Failure = { what: string; why: string; todo: string; link?: { href: string; label: string }; requestId?: string; field?: boolean };

/** Revert, roll forward or install a stored version on the sandbox lab (screens-addons.md). */
export function LabDialog({
  app,
  target,
  current,
  versions,
  open,
  onClose,
  onDone,
  onIntegrity,
}: {
  app: string;
  target: AddonVersion;
  current: string | null;
  versions: AddonVersion[];
  open: boolean;
  onClose: () => void;
  onDone: (message: string) => void;
  /** The stored package failed its hash check or is missing: the page shows that state. */
  onIntegrity: (kind: "failed" | "missing") => void;
}) {
  const mode = labMode(target.version, current) ?? "install";
  const v = target.version;
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [fail, setFail] = useState<Failure | null>(null);
  const [integrity, setIntegrity] = useState<"" | "failed" | "missing">("");
  const id = useId();
  const newer = versions.filter((x) => cmpVersion(x.version, v) > 0).map((x) => x.version).sort(cmpVersion);
  const blocked = Boolean(target.deprecated) && typed !== v;
  const title = mode === "revert" ? `Revert lab to ${app} ${v}?` : mode === "forward" ? `Roll lab forward to ${app} ${v}?` : `Install ${app} ${v} on lab?`;
  const confirm = mode === "revert" ? `Revert lab to ${v}` : mode === "forward" ? `Roll lab forward to ${v}` : `Install ${v} on lab`;

  function close() {
    if (busy) return;
    setTyped("");
    setFail(null);
    onClose();
    if (integrity) onIntegrity(integrity);
    setIntegrity("");
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (blocked) {
      document.getElementById(`${id}-typed`)?.focus();
      return;
    }
    setBusy(true);
    setFail(null);
    try {
      await postJson(`/addons/${app}/versions/${v}/revert`, target.deprecated ? { environment: "lab", confirm: typed } : { environment: "lab" });
      setTyped("");
      onClose();
      onDone(`lab runs ${app} ${v}. ${mode === "revert" ? "Newer versions are kept." : "All versions are kept."}`);
    } catch (err) {
      const rid = err instanceof ApiError ? err.requestId : "";
      const status = err instanceof ApiError ? err.status : 0;
      if (isIntegrityError(err)) {
        setIntegrity("failed");
        setFail({ what: "lab was not changed.", why: `The stored package for ${v} failed its hash check.`, todo: "An admin has been alerted. Open Security health.", link: { href: "/settings/security-health", label: "Open Security health" }, requestId: rid });
      } else if (isMissingError(err)) {
        setIntegrity("missing");
        setFail({ what: "lab was not changed.", why: `The package for ${v} isn't in the package store.`, todo: "Pick another version, or restore it (see the banner).", requestId: rid });
      } else if (status === 409 && err instanceof ApiError && err.message === "type the version to confirm") {
        setFail({ what: "lab was not changed.", why: `${v} is deprecated and needs its version typed.`, todo: `Type ${v} and try again.`, requestId: rid, field: true });
        requestAnimationFrame(() => document.getElementById(`${id}-typed`)?.focus());
      } else if (status === 403) {
        setFail({ what: "You can't change lab.", why: "Only admins can revert or install versions.", todo: "Ask an admin.", requestId: rid });
      } else if (status >= 500 || status === 0) {
        setFail({ what: "lab was not changed, or the change didn't finish.", why: "Parsemaxxing couldn't reach the sandbox Splunk.", todo: "Check Settings, Sandbox Splunk, then try again.", link: { href: "/settings/sandbox", label: "Open Sandbox Splunk settings" }, requestId: rid });
        setIntegrity("");
      } else {
        // The engine's own words (for example the Phase 18 refusal), as text.
        setFail({ what: "lab was not changed.", why: err instanceof Error ? err.message : String(err), todo: "", requestId: rid });
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onClose={close} role="alertdialog" title={title} describedBy={`${id}-body`}>
      <form onSubmit={submit} className="grid gap-4">
        <div id={`${id}-body`} className="grid gap-3 text-sm">
          <p className="flex flex-wrap items-center gap-2 rounded-md bg-surface-2 p-2">
            <Badge variant="running">
              <FlaskConical aria-hidden className="h-3.5 w-3.5" /> Sandbox
            </Badge>
            <span>
              <span className="font-mono">lab</span> · Standalone · not a production environment
            </span>
          </p>
          <ul className="grid list-disc gap-1 pl-5">
            <li>{current ? `lab runs ${current} now. This installs ${v}'s stored package on lab now.` : `Nothing runs on lab now. This installs ${v}'s stored package on lab now.`}</li>
            {mode === "revert" ? (
              <li>
                <strong>Newer versions are kept.</strong> {newer.length > 1 ? `${newer.slice(0, -1).join(", ")} and ${newer.at(-1)}` : newer[0]} {newer.length === 1 ? "stays" : "stay"} in the registry; you can roll lab forward to {newer.length === 1 ? "it" : "them"} at any time.
              </li>
            ) : (
              <li>
                <strong>All versions are kept.</strong> {current ? `${current} stays in the registry; you can revert to it again.` : `${plural(versions.length, "version")} stay in the registry.`}
              </li>
            )}
            <li>Index-time changes affect only data indexed after the {mode === "revert" ? "revert" : "change"}.</li>
            <li>No production environment is touched. Reverting a production environment arrives with deployments (Phase 18).</li>
          </ul>
          {target.deprecated && (
            <div className="grid gap-2 rounded-md border border-warn/50 bg-warn-bg p-2">
              <p>
                {v} is deprecated: {target.deprecated.reason}
              </p>
              <div className="grid gap-1">
                <Label htmlFor={`${id}-typed`} id={`${id}-typed-label`}>
                  Type <span className="font-mono">{v}</span> to confirm
                </Label>
                <Input
                  id={`${id}-typed`}
                  value={typed}
                  onChange={(e) => setTyped(e.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                  aria-invalid={fail?.field || undefined}
                  aria-describedby={fail?.field ? `${id}-fail` : undefined}
                />
              </div>
            </div>
          )}
          <div className="grid gap-1">
            <p className="font-medium">Package SHA-256</p>
            <Hash sha={target.sha256} of={`${app} ${v} package`} />
          </div>
        </div>
        {fail && (
          <div id={`${id}-fail`} role="alert" className="grid gap-1 text-sm text-bad">
            <p className="font-medium">{fail.what}</p>
            <p>{fail.why}</p>
            {fail.todo && <p>{fail.todo}</p>}
            {fail.link && (
              <Link href={fail.link.href} className="underline underline-offset-2">
                {fail.link.label}
              </Link>
            )}
            {fail.requestId && <span className="text-xs text-muted">Request id {fail.requestId}</span>}
          </div>
        )}
        <p role="status" className="text-sm text-muted empty:hidden">
          {busy ? BUSY[mode] : ""}
        </p>
        <div className="flex flex-wrap justify-end gap-2">
          <Button type="button" data-autofocus variant="outline" onClick={close} disabled={busy}>
            Cancel
          </Button>
          <Button
            type="submit"
            aria-disabled={blocked || busy || undefined}
            aria-describedby={blocked ? `${id}-typed-label` : undefined}
            disabled={busy}
            className={blocked ? "cursor-not-allowed opacity-50" : undefined}
          >
            {busy ? BUSY[mode] : confirm}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/** Deprecate a version or remove its deprecation, with a required reason. */
export function DeprecateDialog({
  app,
  target,
  undo,
  open,
  onClose,
  onDone,
}: {
  app: string;
  target: AddonVersion;
  undo: boolean;
  open: boolean;
  onClose: () => void;
  onDone: (message: string) => void;
}) {
  const v = target.version;
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [fieldError, setFieldError] = useState<string | Error>("");
  const [error, setError] = useState<string | Error>("");
  const id = useId();
  function close() {
    if (busy) return;
    setReason("");
    setError("");
    setFieldError("");
    onClose();
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!reason.trim()) return;
    setBusy(true);
    setError("");
    setFieldError("");
    try {
      await postJson(`/addons/${app}/versions/${v}/${undo ? "undeprecate" : "deprecate"}`, { reason });
      setReason("");
      onClose();
      onDone(undo ? `${v} is no longer deprecated.` : `${v} is deprecated.`);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 422 || err.status === 400)) setFieldError(err);
      else setError(err as Error);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={open} onClose={close} role="alertdialog" title={undo ? `Remove the deprecation of ${app} ${v}?` : `Deprecate ${app} ${v}?`} describedBy={`${id}-body`}>
      <form onSubmit={submit} className="grid gap-4">
        <div id={`${id}-body`} className="grid gap-2 text-sm">
          {undo ? (
            <p>It becomes a normal version again. The deprecation stays in its history.</p>
          ) : (
            <>
              <p>It stays viewable, downloadable and comparable. Installing it will need its version typed. Nothing is deleted.</p>
              {target.current && <p>lab runs {v} now; it keeps running.</p>}
            </>
          )}
        </div>
        <div className="grid gap-1">
          <Label htmlFor={`${id}-reason`}>Reason (required)</Label>
          <textarea
            id={`${id}-reason`}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            rows={3}
            maxLength={500}
            aria-required
            aria-invalid={fieldError ? true : undefined}
            aria-describedby={`${id}-help${fieldError ? ` ${id}-err` : ""}`}
            className="rounded-md border border-line-strong bg-surface-2 px-3 py-2 text-sm text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
          />
          <p id={`${id}-help`} className="text-[13px] text-subtle">
            Shown to everyone on this version&apos;s page and in its history.
          </p>
          {fieldError && (
            <p id={`${id}-err`} role="alert" className="text-sm text-bad">
              <ErrorText error={fieldError} />
            </p>
          )}
        </div>
        {error && (
          <p role="alert" className="text-sm text-bad">
            <ErrorText error={error} />
          </p>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          <Button type="button" data-autofocus variant="outline" onClick={close} disabled={busy}>
            Cancel
          </Button>
          <Button type="submit" disabled={busy || !reason.trim()}>
            {undo ? "Remove deprecation" : `Deprecate ${v}`}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
