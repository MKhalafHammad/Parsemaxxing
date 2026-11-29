"use client";

import { Download } from "lucide-react";
import { useId, useState } from "react";

import { FormError, PasswordField } from "@/components/auth/fields";
import { AdminOnly, useSession } from "@/components/auth/session";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { Label } from "@/components/ui/input";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, postJson, type SettingsChange } from "@/lib/api";

const text = (v: unknown) => (v === null || v === undefined ? "Not set" : typeof v === "string" ? v : JSON.stringify(v));
const MAX_BYTES = 1_000_000; // the engine caps /settings bodies at 1 MB

/** Export the platform settings (no secrets), and import a file: plan, review the rows, apply. */
export function ImportExport() {
  const { isAdmin } = useSession();
  const id = useId();
  const [doc, setDoc] = useState<Record<string, unknown> | null>(null);
  const [plan, setPlan] = useState<{ changes: SettingsChange[]; plan: string } | null>(null);
  const [error, setError] = useState<string | Error>("");
  const [exportError, setExportError] = useState<string | Error>("");
  const [message, setMessage] = useState("");
  const [confirming, setConfirming] = useState(false);

  async function download() {
    setExportError("");
    try {
      const body = await api<unknown>("/settings/export");
      const url = URL.createObjectURL(new Blob([JSON.stringify(body, null, 2)], { type: "application/json" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = "parsemaxxing-settings.json";
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setExportError(e as Error);
    }
  }

  async function pick(file: File | undefined) {
    setPlan(null);
    setDoc(null);
    setError("");
    setMessage("");
    if (!file) return;
    if (file.size > MAX_BYTES) return setError("This file is over 1 MB. Pick a settings export.");
    let parsed: unknown;
    try {
      parsed = JSON.parse(await file.text());
    } catch {
      return setError("This file is not JSON. Pick a file from Download export.");
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return setError("This file is not a settings export.");
    const d = parsed as Record<string, unknown>;
    try {
      setPlan(await postJson<{ changes: SettingsChange[]; plan: string }>("/settings/import/plan", { doc: d }));
      setDoc(d);
    } catch (e) {
      setError(e as Error);
    }
  }

  const touchesAuth = plan?.changes.some((c) => c.group === "auth") ?? false;
  return (
    <section aria-labelledby={`${id}-title`} className="glass grid gap-4 p-4">
      <div>
        <h2 id={`${id}-title`} className="text-base font-semibold">
          Export and import
        </h2>
        <p className="text-sm text-muted">A JSON file of the platform settings. Secrets are never exported or imported. An import shows the changes first and applies nothing until you choose Apply changes.</p>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <AdminOnly>
          <Button type="button" variant="outline" onClick={() => isAdmin && download()}>
            <Download aria-hidden className="h-4 w-4" /> Download export
          </Button>
        </AdminOnly>
      </div>
      <FormError error={exportError} />
      <div className="grid gap-1">
        <Label htmlFor={`${id}-file`}>Settings file to import</Label>
        {isAdmin ? (
          <input id={`${id}-file`} type="file" accept="application/json,.json" onChange={(e) => pick(e.target.files?.[0])} className="text-sm file:mr-3 file:rounded-full file:border file:border-line file:bg-surface-2 file:px-3 file:py-1 file:text-fg" />
        ) : (
          <AdminOnly>
            <Button id={`${id}-file`} type="button" variant="outline">
              Choose file…
            </Button>
          </AdminOnly>
        )}
      </div>
      <FormError error={error} />
      {plan && (
        <div className="grid gap-3">
          {plan.changes.length === 0 ? (
            <p className="text-sm text-muted">This file matches the current settings. Nothing to change.</p>
          ) : (
            <>
              <Table aria-label="Import changes">
                <THead>
                  <Tr>
                    <Th scope="col">Setting</Th>
                    <Th scope="col">Now</Th>
                    <Th scope="col">After import</Th>
                  </Tr>
                </THead>
                <TBody>
                  {plan.changes.map((c) => (
                    <Tr key={`${c.group}.${c.field}`}>
                      <Td className="font-mono text-[13px] break-all">
                        {c.group}.{c.field}
                      </Td>
                      <Td className="font-mono text-[13px] break-all">{text(c.old)}</Td>
                      <Td className="font-mono text-[13px] break-all">{text(c.new)}</Td>
                    </Tr>
                  ))}
                </TBody>
              </Table>
              <p className="text-[13px] text-muted">
                Plan <span className="font-mono break-all">{plan.plan}</span>
              </p>
              <div>
                <Button type="button" onClick={() => setConfirming(true)}>
                  Apply changes…
                </Button>
              </div>
            </>
          )}
        </div>
      )}
      <p role="status" className="text-sm text-good empty:hidden">
        {message}
      </p>
      <Confirm
        open={confirming}
        onClose={() => setConfirming(false)}
        title={`Apply ${plan?.changes.length ?? 0} setting changes?`}
        confirm="Apply changes"
        onConfirm={async (f) => {
          const r = await postJson<{ applied: number }>("/settings/import/apply", {
            doc,
            plan: plan!.plan,
            ...(touchesAuth ? { current_password: String(f.get("import_password") ?? "") } : {}),
          });
          setPlan(null);
          setDoc(null);
          setMessage(`Applied ${r.applied} ${r.applied === 1 ? "change" : "changes"}. Running runs keep the settings they started with.`);
        }}
      >
        <p className="text-sm">Exactly the rows you reviewed are applied. If the settings changed since, nothing is applied and you review again.</p>
        {touchesAuth && <PasswordField id="import_password" label="Your password" autoComplete="current-password" hint="Needed because the import changes sign-in and session settings." />}
        <p className="text-[13px] text-muted">
          Plan <span className="font-mono break-all">{plan?.plan}</span>
        </p>
      </Confirm>
    </section>
  );
}
