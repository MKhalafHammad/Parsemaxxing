"use client";

import { useState } from "react";

import { Field, FormError, formValues } from "@/components/auth/fields";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { postJson, type Customer } from "@/lib/api";
import { CUSTOMER_ID } from "@/lib/environments";

/** Add or edit a customer: display name, slug (new only) and real-data retention (0 to 30 days). */
export function CustomerDialog({ customer, onClose, onSaved }: { customer: Customer | "new" | null; onClose: () => void; onSaved: (c: Customer) => void }) {
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);
  const isNew = customer === "new";
  const c = customer && customer !== "new" ? customer : null;

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const v = formValues(e);
    const errs: Record<string, string> = {};
    if (!v("customer_name").trim()) errs.customer_name = "Enter the customer's name, for example Globex.";
    if (isNew && !CUSTOMER_ID.test(v("customer_id"))) errs.customer_id = "Use 2 to 32 lowercase letters, digits or hyphens, starting with a letter or digit (for example globex).";
    const days = Number(v("retention"));
    if (!Number.isInteger(days) || days < 0 || days > 30) errs.retention = "Enter a whole number of days from 0 to 30. No setting allows more than 30 days.";
    setErrors(errs);
    if (Object.keys(errs).length) return;
    setBusy(true);
    setError("");
    try {
      const body = { name: v("customer_name").trim(), sample_retention_days: days };
      const saved = isNew ? await postJson<Customer>("/customers", { id: v("customer_id"), ...body }) : await postJson<Customer>(`/customers/${c!.id}`, { ...body, expected_version: c!.version }, "PUT");
      onSaved(saved);
      onClose();
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={customer !== null} onClose={() => (setErrors({}), setError(""), onClose())} title={isNew ? "Add customer" : `Edit ${c?.name ?? ""}`}>
      <form onSubmit={submit} noValidate className="grid gap-4">
        <Field id="customer_name" label="Display name" defaultValue={c?.name ?? ""} maxLength={100} error={errors.customer_name} autoComplete="off" />
        {isNew && <Field id="customer_id" label="Slug" hint="Used in index names and URLs; can't be changed later. For example globex." maxLength={32} error={errors.customer_id} autoComplete="off" spellCheck={false} />}
        <Field
          id="retention"
          label="Real-data retention (days)"
          type="number"
          min={0}
          max={30}
          defaultValue={String(c?.sample_retention_days ?? 30)}
          hint="Days real samples are kept after a run ends, 0 to 30 (default 30). No setting allows more than 30 days. Deletion is enforced from Phase 21."
          error={errors.retention}
        />
        <FormError error={error} />
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={busy}>
            {isNew ? "Add customer" : "Save"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
