"use client";

import { Copy } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";

/** Copy to the clipboard; a failed copy says how to recover (`failed`, e.g. "Select the key and copy it."). */
/** `name` is the accessible name when "Copy" alone would not say what is copied; `done` the status word. */
export function CopyButton({ text, failed, label = "Copy", name, done = "Copied." }: { text: string | (() => string); failed: string; label?: string; name?: string; done?: string }) {
  const [said, setSaid] = useState("");
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Button
        type="button"
        variant="outline"
        size="sm"
        aria-label={name}
        onClick={() => navigator.clipboard.writeText(typeof text === "function" ? text() : text).then(() => setSaid(done), () => setSaid(`Copy failed. ${failed}`))}
      >
        <Copy aria-hidden className="h-4 w-4" /> {label}
      </Button>
      <span role="status" className="text-sm text-muted">
        {said}
      </span>
    </span>
  );
}
