"use client";

import { useState } from "react";

import { AdminOnly } from "@/components/auth/session";
import { Button, type ButtonProps } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";

/** An admin action that calls the API: busy word while it runs, the error (with request id) under it. */
export function ActionButton({ run, busyLabel, children, ...props }: { run: () => Promise<unknown>; busyLabel: string } & Omit<ButtonProps, "onClick">) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | Error>("");
  async function click() {
    setBusy(true);
    setError("");
    try {
      await run();
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  }
  return (
    <span className="inline-grid gap-1">
      <AdminOnly>
        <Button {...props} disabled={busy || props.disabled} onClick={click}>
          {busy ? busyLabel : children}
        </Button>
      </AdminOnly>
      {error && (
        <span role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </span>
      )}
    </span>
  );
}
