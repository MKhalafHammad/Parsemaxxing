"use client";

import { Circle, CircleCheck, CircleX, TriangleAlert } from "lucide-react";
import { Fragment, useEffect, useState } from "react";

import { AdminOnly, useSession } from "@/components/auth/session";
import { SettingsHeader } from "@/components/settings/page-header";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { api, postJson, type HealthCheck, type SecurityHealth } from "@/lib/api";
import { cn, when } from "@/lib/utils";

const CHECK_STATUS = {
  ok: { word: "OK", Icon: CircleCheck, tone: "text-good" },
  warn: { word: "Warning", Icon: TriangleAlert, tone: "text-warn" },
  fail: { word: "Failed", Icon: CircleX, tone: "text-bad" },
  unknown: { word: "Unknown", Icon: Circle, tone: "text-muted" },
} as const;

// The UI's name for each engine check id; the engine's detail and fix are shown as text.
const TITLE: Record<string, string> = {
  kek_file: "KEK file",
  vault_kek: "Vault key",
  require_mfa_admins: "Require MFA for admins",
  admins_without_mfa: "Admins without MFA",
  local_admins: "Break-glass local admins",
  ledger_chain: "Ledger integrity",
  auth_events_chain: "Audit log integrity",
  backup_age: "Newest backup",
  splunk_tls_verify: "Sandbox Splunk TLS verification",
  ldap_tls: "Directory (LDAP) TLS",
  tokens_expiring: "API tokens expiring",
  placeholders: "Placeholder values",
  debug_logging: "Debug logging",
};

/** `make backup` in a fix hint shown as code: React elements from the backtick split, never HTML. */
function Code({ text }: { text: string }) {
  return (
    <>
      {text.split("`").map((part, i) =>
        i % 2 ? (
          <code key={i} className="rounded bg-surface-2 px-1 font-mono text-[13px]">
            {part}
          </code>
        ) : (
          <Fragment key={i}>{part}</Fragment>
        ),
      )}
    </>
  );
}

function Status({ s }: { s: HealthCheck["status"] }) {
  const c = CHECK_STATUS[s] ?? CHECK_STATUS.unknown;
  return (
    <span className={cn("inline-flex items-center gap-1 font-medium whitespace-nowrap", c.tone)}>
      <c.Icon aria-hidden className="h-4 w-4" /> {c.word}
    </span>
  );
}

export default function SecurityHealthPage() {
  const { isAdmin } = useSession();
  const [health, setHealth] = useState<SecurityHealth | null>(null);
  const [error, setError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => {
    if (isAdmin) api<SecurityHealth>("/security/health").then(setHealth, setError); // admin only in the engine
  }, [isAdmin]);

  async function verify() {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const h = await postJson<SecurityHealth>("/security/health/verify", {});
      setHealth(h);
      setMessage("Verified the ledger and the audit log.");
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  }

  const order = { fail: 0, warn: 1, unknown: 2, ok: 3 } as const;
  const checks = [...(health?.checks ?? [])].sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9));
  return (
    <div className="grid gap-6">
      <SettingsHeader title="Security health" description="Every insecure setting that is on and every integrity check, with how to fix it.">
        <AdminOnly>
          <Button onClick={() => isAdmin && !busy && verify()} disabled={isAdmin && busy}>
            {busy ? "Verifying…" : "Verify integrity now"}
          </Button>
        </AdminOnly>
      </SettingsHeader>
      <p role="status" className="text-sm text-good empty:hidden">
        {message}
      </p>
      {error && (
        <p role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
      {!isAdmin ? (
        <p className="glass p-4 text-sm text-muted">Only admins can see Security health. Ask an admin if a check needs attention.</p>
      ) : health === null ? (
        !error && (
          <p aria-busy="true" className="text-sm text-muted">
            Loading…
          </p>
        )
      ) : (
        <section aria-labelledby="checks-title" className="glass grid gap-3 p-4">
          <h2 id="checks-title" className="flex flex-wrap items-center gap-2 text-base font-semibold">
            Overall <Status s={health.status} />
          </h2>
          <ul className="grid gap-2" aria-label="Checks">
            {checks.map((c) => (
              <li key={c.id} className="grid gap-1 rounded-lg bg-surface-2 p-3 sm:grid-cols-[9rem_minmax(0,1fr)]">
                <Status s={c.status} />
                <div className="min-w-0">
                  <p className="text-sm font-medium">{TITLE[c.id] ?? c.id}</p>
                  <p className="text-sm break-words">
                    <Code text={c.detail} />
                  </p>
                  {c.fix && (
                    <p className="text-[13px] break-words text-muted">
                      How to fix: <Code text={c.fix} />
                    </p>
                  )}
                  {typeof c.checked_at === "string" && <p className="text-[13px] text-subtle">Checked {when(c.checked_at)}</p>}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
