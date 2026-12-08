"use client";

import { useId, useState } from "react";

import { FormError } from "@/components/auth/fields";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";

/** A second confirmation (copy.md "Confirmation dialogs"): Cancel has initial focus, the confirm button repeats the verb. */
export function Confirm({
  open,
  onClose,
  title,
  confirm,
  onConfirm,
  destructive = false,
  disabled = false,
  busyLabel,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  confirm: string;
  onConfirm: (form: FormData) => Promise<void>;
  destructive?: boolean;
  /** Keeps the confirm button off until the dialog's choice is valid. */
  disabled?: boolean;
  /** Shown on the confirm button while it runs (e.g. "Installing CIM 6.3.0 on lab…"). */
  busyLabel?: string;
  children?: React.ReactNode;
}) {
  const [error, setError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);
  const bodyId = useId();

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await onConfirm(new FormData(e.currentTarget));
      onClose();
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={open}
      onClose={() => {
        setError("");
        onClose();
      }}
      role="alertdialog"
      title={title}
      describedBy={children ? bodyId : undefined}
    >
      <form onSubmit={submit} className="grid gap-4">
        {children && (
          <div id={bodyId} className="grid gap-4">
            {children}
          </div>
        )}
        <FormError error={error} />
        <div className="flex justify-end gap-2">
          <Button type="button" data-autofocus variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={busy || disabled} variant={destructive ? "destructive" : "default"}>
            {busy && busyLabel ? busyLabel : confirm}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
