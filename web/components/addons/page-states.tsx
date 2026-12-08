"use client";

import Link from "next/link";
import { useEffect } from "react";

import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";

/** Not found: the name the user asked for, as text, and the way back. */
export function NotFound({ title, message, href, back }: { title: string; message: string; href: string; back: string }) {
  return (
    <div className="grid gap-2">
      <h1 className="text-xl font-semibold">{title}</h1>
      <p className="text-sm text-muted">
        {message}{" "}
        <Link href={href} className="underline underline-offset-2">
          {back}
        </Link>
      </p>
    </div>
  );
}

export function LoadError({ error, what, retry }: { error: string | Error; what: string; retry: () => void }) {
  return (
    <div role="alert" className="grid gap-1 text-sm">
      <p className="font-medium text-bad">{what}</p>
      <ErrorText error={error} />
      <Button className="mt-1 w-fit" size="sm" variant="outline" onClick={retry}>
        Try again
      </Button>
    </div>
  );
}

export function Loading({ text }: { text: string }) {
  return (
    <div className="grid gap-2">
      <p role="status" className="text-sm text-muted">
        {text}
      </p>
      <div aria-hidden className="h-16 rounded-2xl bg-surface-2" />
    </div>
  );
}

/** The page title names the add-on and version: "<h1> · Add-ons · Parsemaxxing". */
export function useTitle(h1: string | null) {
  useEffect(() => {
    if (h1) document.title = `${h1} · Add-ons · Parsemaxxing`;
  });
}
