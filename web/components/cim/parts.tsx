"use client";

import { ExternalLink } from "lucide-react";
import Link from "next/link";

import { CopyButton } from "@/components/ui/copy-button";
import { ErrorText } from "@/components/ui/error-text";
import { Button } from "@/components/ui/button";
import { SPLUNKBASE_CIM, type EnvRef } from "@/lib/cim";

/** A 12-character SHA-256 prefix; the full value in the accessible name, a tooltip and Copy. */
export function ShortHash({ sha, of }: { sha: string; of: string }) {
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <code className="font-mono text-[13px]" title={sha} aria-label={`SHA-256 ${sha}`}>
        {sha.slice(0, 12)}
      </code>
      <CopyButton text={sha} failed="Select the hash and copy it." name={`Copy SHA-256 of ${of}`} />
    </span>
  );
}

/** Environment names linking to their CIM and versions tab (shared resources list names only). */
export function EnvLinks({ envs, none = "Nowhere yet" }: { envs: EnvRef[]; none?: string }) {
  if (!envs.length) return <span className="text-muted">{none}</span>;
  return (
    <ul className="grid gap-0.5">
      {envs.map((e) => (
        <li key={e.id}>
          <Link href={`/environments/${e.id}/cim`} className="font-mono underline underline-offset-2">
            {e.name}
          </Link>
          {e.kind === "sandbox" && <span className="text-muted"> (sandbox)</span>}
        </li>
      ))}
    </ul>
  );
}

export function SplunkbaseLink({ version }: { version?: string }) {
  return (
    <a href={SPLUNKBASE_CIM} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-sm underline underline-offset-2">
      Splunkbase page
      <ExternalLink aria-hidden className="h-3.5 w-3.5" />
      <span className="sr-only">
        {" "}
        for Splunk_SA_CIM{version ? ` ${version}` : ""} (opens in a new tab)
      </span>
    </a>
  );
}

/** The error pattern for a failed read: what happened, the reason, what to do, Try again. */
export function LoadError({ what, error, retry }: { what: string; error: string | Error; retry: () => void }) {
  return (
    <div role="alert" className="grid gap-1 text-sm">
      <p className="font-semibold text-bad">{what}</p>
      <p>
        <ErrorText error={error} />
      </p>
      <p>Try again in a moment.</p>
      <Button className="w-fit" size="sm" variant="outline" onClick={retry}>
        Try again
      </Button>
    </div>
  );
}

export function day(s: string | null | undefined): string {
  return s ? s.slice(0, 10) : "";
}
