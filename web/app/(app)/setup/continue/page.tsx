"use client";

import { Circle, CircleCheck, CircleDashed, CircleDot } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { AdminOnly, useSession } from "@/components/auth/session";
import { LlmTest, SplunkTestPanel } from "@/components/settings/connection-tests";
import { GroupForm } from "@/components/settings/group-form";
import { SetupChecklist } from "@/components/setup/checklist";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { ErrorText } from "@/components/ui/error-text";
import { api, postJson, type SetupStatus } from "@/lib/api";
import { LLM_NEEDS, SANDBOX, SPLUNK_NEEDS } from "@/lib/settings-rules";
import { cn } from "@/lib/utils";

// docs/ux/flows.md F1, after the public /setup step (token, first admin) and MFA enrolment.
type StepId = "token" | "admin" | "mfa" | "llm" | "sandbox" | "kek" | "production" | "done";
const STEPS: { id: StepId; label: string }[] = [
  { id: "token", label: "Setup token" },
  { id: "admin", label: "First admin" },
  { id: "mfa", label: "MFA" },
  { id: "llm", label: "LLM provider" },
  { id: "sandbox", label: "Sandbox" },
  { id: "kek", label: "KEK backup" },
  { id: "production", label: "Production environment (optional)" },
  { id: "done", label: "Done" },
];
const WORKING: StepId[] = ["llm", "sandbox", "kek", "production", "done"];
const KEK_COMMAND = "sudo cat secrets/pmx_kek";

function doneOf(s: SetupStatus) {
  const d = (id: string) => s.items.find((i) => i.id === id)?.done ?? false;
  return {
    token: d("admin_created"),
    admin: d("admin_created"),
    mfa: true, // this session finished its own MFA step to get here
    llm: d("llm_configured") && d("llm_tested"),
    sandbox: d("splunk_configured") && d("splunk_tested"),
    kek: d("kek_backup_acknowledged"),
    production: false,
    done: s.complete,
  } satisfies Record<StepId, boolean>;
}

/** The first step still open: where a returning admin resumes. */
const firstOpen = (s: SetupStatus): StepId => {
  const d = doneOf(s);
  return (["llm", "sandbox", "kek"] as const).find((id) => !d[id]) ?? "production";
};

export default function SetupWizard() {
  const router = useRouter();
  const { isAdmin } = useSession();
  const [status, setStatus] = useState<SetupStatus | null>(null);
  const [error, setError] = useState<string | Error>("");
  const [step, setStep] = useState<StepId | null>(null);
  const [resumed, setResumed] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [skipped, setSkipped] = useState<Set<StepId>>(new Set());

  const reload = useCallback(
    () =>
      api<SetupStatus>("/setup/status").then((s) => {
        setStatus(s);
        return s;
      }, setError),
    [],
  );

  useEffect(() => {
    reload().then((s) => {
      if (!s) return;
      const asked = new URLSearchParams(window.location.search).get("step") as StepId | null;
      const at = asked && WORKING.includes(asked) ? asked : firstOpen(s);
      setStep(at);
      const d = doneOf(s);
      if (!asked && (d.llm || d.sandbox || d.kek)) setResumed(true);
    });
  }, [reload]);

  // The heading of the new step gets focus, so keyboard and screen reader users land on it.
  useEffect(() => {
    if (step) document.getElementById("step-title")?.focus({ preventScroll: true });
  }, [step]);

  const go = (id: StepId) => {
    setDirty(false);
    setResumed(false);
    setStep(id);
  };
  const next = (from: StepId) => go(WORKING[WORKING.indexOf(from) + 1] ?? "done");

  if (error) {
    return (
      <p role="alert" className="text-sm text-bad">
        <ErrorText error={error} />
      </p>
    );
  }
  if (!status || !step) {
    return (
      <p aria-busy="true" className="text-sm text-muted">
        Loading…
      </p>
    );
  }
  const done = doneOf(status);
  const label = STEPS.find((s) => s.id === step)!.label;
  const kek = status.items.find((i) => i.id === "kek_backup_acknowledged");
  const kekBlocked = kek?.blocked ? kek.reason : "";

  return (
    <div className="grid gap-6">
      <div>
        <h1 className="text-xl font-semibold">Set up Parsemaxxing</h1>
        <p className="text-sm text-muted">A tested LLM provider and sandbox Splunk are all runs need. Each step saves as you go; you can leave and come back.</p>
      </div>
      {resumed && (
        <p role="status" className="text-sm">
          Welcome back. Continue at: {label}
        </p>
      )}
      <div className="grid gap-6 lg:grid-cols-[16rem_minmax(0,1fr)]">
        <nav aria-label="Setup steps" className="glass p-3">
          <ol className="grid gap-1">
            {STEPS.map((s) => {
              const current = s.id === step;
              const reachable = WORKING.includes(s.id);
              const state = current ? "Current" : s.id === "production" ? "Planned" : done[s.id] ? "Done" : skipped.has(s.id) ? "Skipped" : "Not started";
              const Icon = current ? CircleDot : state === "Done" ? CircleCheck : state === "Planned" ? CircleDashed : Circle;
              const content = (
                <>
                  <Icon aria-hidden className={cn("h-4 w-4 shrink-0", state === "Done" ? "text-good" : current ? "text-run" : "text-muted")} />
                  <span className="min-w-0">
                    <span className="block text-sm">{s.label}</span>
                    <span className="block text-[12px] text-muted">{state}</span>
                  </span>
                </>
              );
              return (
                <li key={s.id}>
                  {reachable ? (
                    <button
                      type="button"
                      onClick={() => go(s.id)}
                      aria-current={current ? "step" : undefined}
                      className={cn("flex w-full items-center gap-2 rounded-md px-2 py-1 text-left hover:bg-surface-2", current && "bg-surface-2 font-semibold")}
                    >
                      {content}
                    </button>
                  ) : (
                    <span className="flex items-center gap-2 px-2 py-1">{content}</span>
                  )}
                </li>
              );
            })}
          </ol>
        </nav>

        <section aria-labelledby="step-title" className="glass grid content-start gap-4 p-4">
          <h2 id="step-title" tabIndex={-1} className="text-lg font-semibold">
            {label}
          </h2>

          {step === "llm" && (
            <>
              <p className="text-sm text-muted">The agents use one OpenAI-compatible endpoint (for example a self-hosted model or the Meta Model API). Save, then Test: the test must pass before runs can start.</p>
              <GroupForm group="llm" only={["base_url", "model", "api_key"]} needsWith={LLM_NEEDS} onDirty={setDirty} onSaved={() => reload()} headingLevel={3}>
                <LlmTest dirty={dirty} onTested={() => reload()} />
              </GroupForm>
              <StepActions
                ready={done.llm}
                notReady="Test the provider first, or skip for now. Runs stay blocked until it passes."
                onContinue={() => next("llm")}
                onSkip={() => (setSkipped((s) => new Set(s).add("llm")), next("llm"))}
              />
            </>
          )}

          {step === "sandbox" && (
            <>
              <p className="text-sm text-muted">The standalone Splunk Enterprise (10.2 or later) where every attempt is tested. Use tokens for this Splunk only. Save, then Test both tokens.</p>
              <GroupForm group="splunk" environment={SANDBOX} only={["host", "port", "search_token", "deploy_token"]} needsWith={SPLUNK_NEEDS} onDirty={setDirty} onSaved={() => reload()} headingLevel={3}>
                <SplunkTestPanel dirty={dirty} onTested={() => reload()} />
              </GroupForm>
              <StepActions ready={done.sandbox} notReady="Test the sandbox first: both tokens must connect." onContinue={() => next("sandbox")} />
            </>
          )}

          {step === "kek" && <KekStep acknowledged={done.kek} blockedReason={kekBlocked} onDone={async () => (await reload(), next("kek"))} isAdmin={isAdmin} />}

          {step === "production" && (
            <>
              <p className="text-sm">
                Add the Splunk your add-ons should run on now, or later from Environments. Every run is still built and tested on a sandbox.{" "}
                <Link href="/environments/new" className="underline underline-offset-2">
                  Add one now
                </Link>
              </p>
              <StepActions ready onContinue={() => next("production")} continueLabel="Later" />
            </>
          )}

          {step === "done" && (
            <>
              <p className="text-sm">{status.complete ? "Setup is done. Overview shows what needs you next." : "Some steps are still open. Overview keeps this checklist until they are done."}</p>
              <SetupChecklist items={status.items} actions={false} onRetry={() => reload()} />
              <div>
                <Button onClick={() => router.push("/")}>Finish</Button>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}

function StepActions({ ready, notReady = "", onContinue, onSkip, continueLabel = "Continue" }: { ready: boolean; notReady?: string; onContinue: () => void; onSkip?: () => void; continueLabel?: string }) {
  return (
    <div className="flex flex-wrap items-center gap-3 border-t border-line pt-4">
      <Button aria-disabled={!ready || undefined} aria-describedby={!ready ? "step-blocked" : undefined} onClick={() => ready && onContinue()} className={cn(!ready && "cursor-not-allowed opacity-50")}>
        {continueLabel}
      </Button>
      {onSkip && (
        <Button variant="outline" onClick={onSkip}>
          Skip for now
        </Button>
      )}
      {!ready && (
        <span id="step-blocked" className="text-[13px] text-muted">
          {notReady}
        </span>
      )}
    </div>
  );
}

function KekStep({ acknowledged, blockedReason, onDone, isAdmin }: { acknowledged: boolean; blockedReason: string; onDone: () => Promise<void>; isAdmin: boolean }) {
  const [checked, setChecked] = useState(acknowledged);
  const [error, setError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!isAdmin) return;
    if (!checked) return setError("Tick the box once the KEK is stored somewhere safe.");
    setBusy(true);
    setError("");
    try {
      await postJson("/setup/kek-backup-acknowledged", {});
      await onDone();
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form onSubmit={submit} className="grid gap-4" noValidate>
      <p className="text-sm">
        The key encryption key (KEK) protects every stored credential: the LLM API key, the Splunk tokens and the directory password. Without a copy, a restored backup can&apos;t be decrypted. On the engine host, in the Parsemaxxing folder, run:
      </p>
      <div className="grid gap-2">
        <pre aria-label="Command to run" className="rounded-md bg-surface-2 p-2 font-mono text-[13px] break-all whitespace-pre-wrap">
          {KEK_COMMAND}
        </pre>
        <CopyButton text={KEK_COMMAND} label="Copy command" failed="Select the command and copy it." />
      </div>
      <p className="text-sm text-muted">Store the output in your password manager or offline, apart from the backups, then clear the terminal scrollback. Never paste it into Parsemaxxing.</p>
      {blockedReason && (
        <p role="alert" className="text-sm text-bad">
          {blockedReason}
        </p>
      )}
      <label htmlFor="kek-ack" className="flex items-center gap-2 text-sm font-medium">
        <input id="kek-ack" type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} disabled={!isAdmin} aria-describedby={error ? "kek-error" : undefined} aria-invalid={error && !checked ? true : undefined} className="h-4 w-4 accent-[var(--focus)]" />
        I have stored a copy of the KEK somewhere safe
      </label>
      {error && (
        <p id="kek-error" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
      <div className="flex flex-wrap items-center gap-3 border-t border-line pt-4">
        <AdminOnly>
          <Button type="submit" disabled={isAdmin && busy}>
            Continue
          </Button>
        </AdminOnly>
      </div>
    </form>
  );
}
