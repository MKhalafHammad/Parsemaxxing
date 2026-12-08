"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { ErrorText } from "@/components/ui/error-text";
import { Input, Label } from "@/components/ui/input";
import { api, type Customer, type TA } from "@/lib/api";
import type { EnvCim } from "@/lib/cim";
import { SANDBOX } from "@/lib/settings-rules";

/** "New run" as a side sheet: every upload field and its hints, a new TA or an update. */
export function NewRunSheet({ open, onClose, tas, onQueued }: { open: boolean; onClose: () => void; tas: TA[]; onQueued: (message: string) => void }) {
  const [updateOf, setUpdateOf] = useState("");
  const [error, setError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [cim, setCim] = useState<EnvCim | null>(null);

  // The customer decides the run's data policy and retention (appsec P17-H2); optional.
  useEffect(() => {
    if (open) api<{ customers: Customer[] }>("/customers").then((r) => setCustomers(r.customers), () => setCustomers([]));
  }, [open]);
  // Every run is tested on the sandbox: its CIM version and spec bundle decide the CIM stage and key check.
  useEffect(() => {
    if (open) api<EnvCim>(`/environments/${SANDBOX}/cim`).then(setCim, () => setCim(null));
  }, [open]);
  const noSpec = cim?.splunk_versions.find((v) => !v.spec_bundle);

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const form = new FormData(e.currentTarget);
      if (!form.get("update_of")) form.delete("update_of");
      if (!form.get("customer")) form.delete("customer");
      const r = await api<{ job: string; duplicate: boolean; events: number; estimated_tokens: number }>("/uploads", { method: "POST", body: form });
      onQueued(
        r.duplicate
          ? `Already known: this log is job ${r.job}.`
          : `Job ${r.job} queued: ${r.events} events, about ${r.estimated_tokens.toLocaleString()} tokens.`,
      );
      setUpdateOf("");
      onClose();
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onClose={onClose} sheet title="New run" description="One log source per job, raw as the device writes it.">
      <form onSubmit={submit} className="grid gap-4" aria-describedby="upload-help">
        <div className="grid gap-1">
          <Label htmlFor="file">Log file</Label>
          <Input id="file" name="file" type="file" required accept=".log,.txt,.json,.csv,.tsv,.xml,.gz" aria-describedby="file-help" />
          <p id="file-help" className="text-[13px] text-subtle">
            JSON, key=value, syslog, CEF, LEEF, CSV, TSV, W3C, XML or plain text. UTF-8, UTF-16 with a byte order mark, or Latin-1. The file is kept exactly as uploaded.
          </p>
        </div>
        <div className="grid gap-1">
          <Label htmlFor="update_of">Update an existing TA (new log format)</Label>
          <select
            id="update_of"
            name="update_of"
            value={updateOf}
            onChange={(e) => setUpdateOf(e.target.value)}
            className="h-9 rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-fg"
          >
            <option value="">No: build a new TA</option>
            {tas.map((t) => (
              <option key={t.app} value={t.app}>
                {t.app} {t.current_version}
              </option>
            ))}
          </select>
        </div>
        <div className="grid gap-1">
          <Label htmlFor="customer">Customer</Label>
          <select id="customer" name="customer" defaultValue="" aria-describedby="customer-help" className="h-9 rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-fg">
            <option value="">No customer</option>
            {customers.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
          <p id="customer-help" className="text-[13px] text-subtle">
            Whose logs these are. Their data policy decides which models may see the samples and how long real data is kept.
          </p>
        </div>
        <fieldset disabled={updateOf !== ""} className="grid gap-4 disabled:opacity-50">
          <div className="grid grid-cols-2 gap-3">
            <div className="grid gap-1">
              <Label htmlFor="vendor">Vendor</Label>
              <Input id="vendor" name="vendor" maxLength={40} placeholder="acme" />
            </div>
            <div className="grid gap-1">
              <Label htmlFor="product">Product</Label>
              <Input id="product" name="product" maxLength={40} placeholder="vpn" />
            </div>
          </div>
          <div className="grid gap-1">
            <Label htmlFor="tz">Timezone of the logs (if no offset)</Label>
            <Input id="tz" name="tz" maxLength={64} placeholder="UTC" />
          </div>
          <div className="flex items-center gap-2">
            <input id="auto_approve" name="auto_approve" type="checkbox" value="true" className="h-4 w-4" />
            <Label htmlFor="auto_approve">Skip profile review</Label>
          </div>
        </fieldset>
        {cim && (
          <ul aria-label="Checks for this run" className="grid gap-1 rounded-md bg-surface-2 p-2 text-[13px]">
            <li>
              {cim.status === "match"
                ? `CIM: Splunk_SA_CIM ${cim.installed_version} on ${cim.environment} (library)`
                : cim.status === "blocked" && cim.fallback
                  ? `CIM: Splunk_SA_CIM ${cim.installed_version} isn't in the library, so this run uses the bundled test catalog (${cim.fallback.models} data models).`
                  : cim.status === "blocked"
                    ? `CIM checks blocked: upload Splunk_SA_CIM ${cim.installed_version}. This run will build a parsing-only add-on.`
                    : cim.status === "not_installed"
                      ? `CIM: no Splunk_SA_CIM found on ${cim.environment}. Tags and data model mapping will have no effect there.`
                      : `CIM: no Splunk_SA_CIM version is known on ${cim.environment}.`}
            </li>
            <li>
              {noSpec ? (
                <>
                  Settings key check: skipped (no spec bundle for Splunk {noSpec.version}).{" "}
                  <Link href="/environments/spec-bundles" className="underline underline-offset-2">
                    Spec bundles
                  </Link>
                </>
              ) : cim.splunk_versions.length ? (
                `Settings key check: against Splunk ${cim.splunk_versions.map((v) => v.version).join(", ")}.`
              ) : (
                "Settings key check: skipped (the Splunk version is unknown)."
              )}
            </li>
          </ul>
        )}
        <p id="upload-help" className="text-[13px] text-subtle">
          Only the log is needed. Checked before anything is stored: text, UTF-8, UTF-16 with a byte order mark or Latin-1, at least 50 events, at most 10 MB. An update keeps the TA&apos;s names and profile, and must pass on its old samples too.
        </p>
        <Button type="submit" disabled={busy}>
          {busy ? "Uploading…" : updateOf ? "Start update" : "Start run"}
        </Button>
        {error && (
          <p role="alert" className="text-sm text-bad">
            <ErrorText error={error} />
          </p>
        )}
      </form>
    </Dialog>
  );
}
