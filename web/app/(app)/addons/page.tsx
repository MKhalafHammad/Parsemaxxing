"use client";

import { TriangleAlert } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useId, useState } from "react";

import { LegacyBadge, NotFiltered, Word } from "@/components/addons/parts";
import { useSession } from "@/components/auth/session";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/input";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, ApiError } from "@/lib/api";
import { addonHref, plural, versionHref, type AddonSummary, type MigrationReport } from "@/lib/addons";
import { when } from "@/lib/utils";

const SELECT = "h-9 rounded-md border border-line-strong bg-surface-solid px-2 text-sm";
const RESULT_WORD: Record<string, string> = { missing: "Package missing", mismatch: "Hash mismatch" };

/** Every add-on Parsemaxxing registered (screens-addons.md "Add-ons list"). */
export default function AddonsPage() {
  const { isAdmin } = useSession();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const id = useId();
  const [addons, setAddons] = useState<AddonSummary[] | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [report, setReport] = useState<MigrationReport | null>(null);
  const q = params.get("q") ?? "";
  const vendor = params.get("vendor") ?? "";

  const load = useCallback(() => {
    api<{ addons: AddonSummary[] }>("/addons?limit=200").then((r) => (setAddons(r.addons), setError(null)), setError);
  }, []);
  useEffect(load, [load]);
  // The migration report is an admin read: a viewer never asks for it.
  useEffect(() => {
    if (isAdmin) api<MigrationReport>("/addons/migration").then(setReport, () => setReport(null));
  }, [isAdmin]);

  function setParam(k: string, v: string) {
    const next = new URLSearchParams(params.toString());
    if (v) next.set(k, v);
    else next.delete(k);
    const s = next.toString();
    router.replace(`${pathname}${s ? `?${s}` : ""}`, { scroll: false });
  }

  const vendors = [...new Set((addons ?? []).map((a) => a.vendor))].sort();
  const needle = q.toLowerCase();
  const shown = (addons ?? [])
    .filter((a) => (!vendor || a.vendor === vendor) && (!needle || [a.app, a.vendor, a.product, a.sourcetype].some((s) => s?.toLowerCase().includes(needle))))
    .sort((a, b) => (b.updated_at ?? "").localeCompare(a.updated_at ?? ""));
  const broken = (report?.versions ?? []).filter((r) => r.result === "missing" || r.result === "mismatch");

  return (
    <div className="grid min-w-0 gap-4">
      <div>
        <h1 className="text-xl font-semibold">Add-ons</h1>
        <p className="text-sm text-muted">Every add-on Parsemaxxing registered. Versions are kept forever.</p>
        <NotFiltered />
      </div>
      {isAdmin && broken.length > 0 && (
        <div role="status" className="grid gap-2 rounded-xl border border-warn/50 bg-warn-bg p-3 text-sm">
          <p className="flex items-start gap-2">
            <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
            <span>
              <strong>{plural(broken.length, "version")} from v1 {broken.length === 1 ? "isn't" : "aren't"} in the package store.</strong> Their records are kept, but they can&apos;t be viewed, downloaded or installed. Restore the runs folder from a backup, then run{" "}
              <code className="font-mono">parsemaxxing addons migrate-store</code> again.
            </span>
          </p>
          <details>
            <summary className="cursor-pointer">Show versions</summary>
            <ul className="mt-2 grid gap-1">
              {broken.map((r) => (
                <li key={`${r.app}-${r.version}`}>
                  <Link href={versionHref(r.app, r.version)} className="underline underline-offset-2">
                    <span className="font-mono">{r.app}</span> {r.version}
                  </Link>{" "}
                  · {RESULT_WORD[r.result]}
                </li>
              ))}
            </ul>
          </details>
        </div>
      )}
      <div className="flex flex-wrap items-end gap-3">
        <div className="grid gap-1">
          <Label htmlFor={`${id}-q`}>Filter by add-on or sourcetype</Label>
          <Input id={`${id}-q`} type="search" value={q} onChange={(e) => setParam("q", e.target.value)} className="w-72 max-w-full" />
        </div>
        <div className="grid gap-1">
          <Label htmlFor={`${id}-vendor`}>Vendor</Label>
          <select id={`${id}-vendor`} value={vendor} onChange={(e) => setParam("vendor", e.target.value)} className={SELECT}>
            <option value="">All vendors</option>
            {vendors.map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
        </div>
      </div>
      <section className="glass min-w-0 overflow-hidden">
        {error ? (
          <div role="alert" className="grid gap-1 p-4 text-sm">
            <p className="font-medium text-bad">Couldn&apos;t load add-ons.</p>
            <p>The engine could not be reached.</p>
            <p>Try again in a moment.</p>
            {error instanceof ApiError && error.requestId && <span className="text-xs text-muted">Request id {error.requestId}</span>}
            <Button size="sm" variant="outline" className="w-fit" onClick={() => (setError(null), setAddons(null), load())}>
              Try again
            </Button>
          </div>
        ) : addons === null ? (
          <div className="p-4">
            <p role="status" className="text-sm text-muted">
              Loading add-ons…
            </p>
            {[0, 1, 2].map((i) => (
              <div key={i} aria-hidden className="mt-2 h-10 rounded-md bg-surface-2" />
            ))}
          </div>
        ) : addons.length === 0 ? (
          <div className="flex flex-wrap items-center gap-3 p-4 text-sm text-muted">
            {isAdmin ? "No add-ons yet. An add-on appears here when you approve a run." : "No add-ons yet."}
            {isAdmin && (
              <Button asChild size="sm">
                <Link href="/runs">New run</Link>
              </Button>
            )}
          </div>
        ) : shown.length === 0 ? (
          <p className="flex flex-wrap items-center gap-3 p-4 text-sm text-muted">
            No add-ons match these filters.
            <Button size="sm" variant="outline" onClick={() => router.replace(pathname, { scroll: false })}>
              Clear filters
            </Button>
          </p>
        ) : (
          <Table>
            <caption className="sr-only">Add-ons</caption>
            <THead>
              <Tr>
                <Th scope="col" className="pl-4">
                  Add-on
                </Th>
                <Th scope="col">Sourcetype</Th>
                <Th scope="col">Runs on lab</Th>
                <Th scope="col">Latest</Th>
                <Th scope="col">Versions</Th>
                <Th scope="col">Updated</Th>
              </Tr>
            </THead>
            <TBody>
              {shown.map((a) => (
                <Tr key={a.app}>
                  <Td className="pl-4">
                    <span className="flex flex-wrap items-center gap-2">
                      <Link href={addonHref(a.app)} className="font-mono text-[13px] break-all underline underline-offset-2">
                        {a.app}
                      </Link>
                      {a.legacy_name && <LegacyBadge />}
                      {a.integrity === "attention" && <Word word="Integrity failed" tone="bad" />}
                    </span>
                    <span className="block text-[13px] text-muted">
                      {a.vendor} · {a.product}
                    </span>
                  </Td>
                  <Td className="font-mono text-[13px]">{a.sourcetype}</Td>
                  <Td>{a.current_version ?? <span className="text-muted">Not installed</span>}</Td>
                  <Td>
                    {a.latest_version && a.current_version && a.latest_version !== a.current_version ? (
                      <span className="inline-flex items-center gap-1">
                        <TriangleAlert aria-hidden className="h-4 w-4 shrink-0 text-warn" />
                        {a.latest_version} · lab runs an older version
                      </span>
                    ) : (
                      (a.latest_version ?? "")
                    )}
                  </Td>
                  <Td>{plural(a.versions.length, "version")}</Td>
                  <Td>{when(a.updated_at)}</Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        )}
      </section>
    </div>
  );
}
