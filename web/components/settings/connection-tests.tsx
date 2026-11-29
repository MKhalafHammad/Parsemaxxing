"use client";

import { CircleCheck, CircleX, Circle, TriangleAlert } from "lucide-react";
import { useId, useState } from "react";

import { AdminOnly } from "@/components/auth/session";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { postJson, type SplunkTest, type TestResult } from "@/lib/api";

function Verdict({ ok, yes, no }: { ok: boolean | null; yes: string; no: string }) {
  if (ok === null) return <span className="inline-flex items-center gap-1 text-muted"><Circle aria-hidden className="h-4 w-4" /> Unknown</span>;
  return ok ? (
    <span className="inline-flex items-center gap-1 text-good"><CircleCheck aria-hidden className="h-4 w-4" /> {yes}</span>
  ) : (
    <span className="inline-flex items-center gap-1 text-bad"><CircleX aria-hidden className="h-4 w-4" /> {no}</span>
  );
}

/** The Test button and its running state; the result is shown by the caller. */
function TestButton<T>({ path, label, blocked, onResult }: { path: string; label: string; blocked: string; onResult: (r: T | null, e: Error | null) => void }) {
  const [busy, setBusy] = useState(false);
  const id = useId();
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <AdminOnly>
        <Button
          type="button"
          variant="outline"
          aria-disabled={blocked ? true : undefined}
          aria-describedby={blocked ? id : undefined}
          onClick={async () => {
            if (blocked || busy) return;
            setBusy(true);
            onResult(null, null);
            try {
              onResult(await postJson<T>(path, {}), null);
            } catch (e) {
              onResult(null, e as Error);
            } finally {
              setBusy(false);
            }
          }}
        >
          {busy ? "Testing…" : label}
        </Button>
      </AdminOnly>
      {blocked && (
        <span id={id} className="text-[13px] text-muted">
          {blocked}
        </span>
      )}
      <span aria-live="polite" className="sr-only">
        {busy ? "Testing. This takes up to 15 seconds." : ""}
      </span>
    </span>
  );
}

const ms = (n: number) => `${n.toLocaleString()} ms`;

export function LlmTest({ dirty, onTested }: { dirty: boolean; onTested?: (ok: boolean) => void }) {
  const [result, setResult] = useState<TestResult | null>(null);
  const [error, setError] = useState<Error | null>(null);
  return (
    <div className="grid gap-2">
      <TestButton<TestResult>
        path="/settings/llm/test"
        label="Test"
        blocked={dirty ? "Save your changes, then test." : ""}
        onResult={(r, e) => {
          setResult(r);
          setError(e);
          if (r) onTested?.(r.ok);
        }}
      />
      {error && (
        <p role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
      {result && (
        <div role="group" aria-label="LLM test result" className="grid gap-1 rounded-lg bg-surface-2 p-3 text-sm">
          <Verdict ok={result.ok} yes="Test passed" no="Test failed" />
          <p>{result.message}</p>
          <p className="text-[13px] text-muted">
            Model <span className="font-mono break-all">{result.model}</span> · {ms(result.latency_ms)}
            {typeof result.tokens === "number" && ` · ${result.tokens} tokens`}
            {result.reason && ` · reason ${result.reason}`}
          </p>
        </div>
      )}
    </div>
  );
}

export function SplunkTestPanel({ dirty, onTested }: { dirty: boolean; onTested?: (ok: boolean) => void }) {
  const [result, setResult] = useState<SplunkTest | null>(null);
  const [error, setError] = useState<Error | null>(null);
  return (
    <div className="grid gap-2">
      <TestButton<SplunkTest>
        path="/settings/splunk/test"
        label="Test"
        blocked={dirty ? "Save your changes, then test." : ""}
        onResult={(r, e) => {
          setResult(r);
          setError(e);
          if (r) onTested?.(r.ok);
        }}
      />
      {error && (
        <p role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
      {result && (
        <div role="group" aria-label="Sandbox test result" className="grid gap-2 rounded-lg bg-surface-2 p-3 text-sm">
          <Verdict ok={result.ok} yes="Test passed" no="Test failed" />
          <p className="text-[13px] text-muted">
            Tested <span className="font-mono break-all">{result.host}:{result.port}</span>
          </p>
          <ul className="grid gap-1">
            {(["search", "deploy"] as const).map((k) => {
              const t = result.tokens[k];
              return (
                <li key={k} className="flex flex-wrap items-center gap-2">
                  <span className="w-28 font-medium">{k === "search" ? "Search token" : "Deploy token"}</span>
                  <Verdict ok={t?.ok ?? null} yes="Connected" no="Failed" />
                  <span className="text-muted">
                    {t?.message} {t && `(${ms(t.latency_ms)})`}
                  </span>
                </li>
              );
            })}
            <li className="flex flex-wrap items-center gap-2">
              <span className="w-28 font-medium">Splunk version</span>
              <Verdict ok={result.version_supported} yes={`Splunk Enterprise ${result.version ?? ""}: supported`} no={`Splunk Enterprise ${result.version ?? ""}: not supported (10.2 and later)`} />
            </li>
            <li className="flex flex-wrap items-center gap-2">
              <span className="w-28 font-medium">CIM add-on</span>
              <Verdict ok={result.cim_installed} yes="Installed" no="Not installed" />
              {result.cim_installed === false && <span className="text-muted">Not blocking: runs without CIM build parsing-only add-ons. The CIM library arrives in Phase 17c.</span>}
            </li>
          </ul>
          {!result.tls_verify && (
            <p className="flex items-start gap-2 rounded-md border border-warn bg-warn-bg p-2">
              <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
              <span>
                <span className="font-semibold">Warning: TLS certificate not verified.</span> The engine does not check this Splunk&apos;s certificate yet (threat model R2; CA bundles per environment arrive in Phase 17). Use the sandbox only on a network you trust.
              </span>
            </p>
          )}
        </div>
      )}
    </div>
  );
}
