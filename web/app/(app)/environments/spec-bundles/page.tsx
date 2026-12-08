"use client";

import { Fragment, useCallback, useEffect, useState } from "react";

import { NotFiltered, Word } from "@/components/addons/parts";
import { AdminOnly, useSession } from "@/components/auth/session";
import { day, EnvLinks, LoadError, ShortHash } from "@/components/cim/parts";
import { SpecUploadDialog } from "@/components/cim/uploads";
import { SectionHeader } from "@/components/environments/section";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, ApiError } from "@/lib/api";
import type { EnvRef, SpecBundle, SpecList } from "@/lib/cim";

const n = (x: number) => x.toLocaleString("en");

/** Environments → Spec bundles (screens-cim.md): the settings each Splunk version knows. */
export default function SpecBundlesPage() {
  const { isAdmin } = useSession();
  const [list, setList] = useState<SpecList | null>(null);
  const [error, setError] = useState<string | Error>("");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [uploading, setUploading] = useState<{ version: string; envs: EnvRef[] } | null | "any">(null);
  const [collecting, setCollecting] = useState(false);
  const [collected, setCollected] = useState<{ ok: string } | { error: string | Error } | null>(null);

  const reload = useCallback(() => {
    api<SpecList>("/specs").then((r) => (setList(r), setError("")), setError);
  }, []);
  useEffect(reload, [reload]);

  async function collect() {
    setCollecting(true);
    setCollected(null);
    try {
      const r = await api<SpecBundle & { created: boolean }>("/specs/collect", { method: "POST" });
      setCollected({ ok: r.created ? `Spec bundle for Splunk ${r.version} collected from lab: ${n(r.keys)} settings.` : `lab's Splunk ${r.version} already has a spec bundle. Nothing changed.` });
      reload();
    } catch (e) {
      setCollected({ error: e as Error });
    } finally {
      setCollecting(false);
    }
  }

  const missing = list?.missing ?? [];
  const first = missing[0];

  return (
    <div className="grid gap-6">
      <SectionHeader
        action={
          <span className="flex flex-wrap items-start gap-2">
            <AdminOnly>
              <Button variant="outline" disabled={collecting} onClick={collect}>
                {collecting ? "Collecting from lab…" : "Collect from lab"}
              </Button>
            </AdminOnly>
            <AdminOnly>
              <Button onClick={() => setUploading("any")}>Upload spec bundle…</Button>
            </AdminOnly>
          </span>
        }
      />
      <div className="grid gap-1">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-base font-semibold">Spec bundles</h2>
          <NotFiltered />
        </div>
        <p className="text-sm text-muted">Settings each Splunk version knows, read from its .spec files. Without a bundle for a version, the settings key check is skipped for it, and runs and reports say so.</p>
      </div>
      {collected && "ok" in collected && (
        <p role="status" className="text-sm text-good">
          {collected.ok}
        </p>
      )}
      {collected && "error" in collected && (
        <div role="alert" className="grid gap-1 text-sm">
          <p className="font-semibold text-bad">Couldn&apos;t collect from lab.</p>
          <p>
            <ErrorText error={collected.error} />
          </p>
          {collected.error instanceof ApiError && collected.error.status === 409 && <p>See docs/setup.md, Spec bundles, or upload a bundle instead.</p>}
        </div>
      )}
      {first && (
        <div role="status" className="grid gap-2 rounded-md border border-warn bg-warn-bg p-3 text-sm">
          <p>
            <strong>
              The settings key check is skipped for {missing.length} Splunk {missing.length === 1 ? "version" : "versions"}.
            </strong>{" "}
            {first.used_by.map((e) => e.name).join(" and ")} {first.used_by.length === 1 ? "runs" : "run"} Splunk {first.version}, which has no spec bundle.
          </p>
          {isAdmin && (
            <Button className="w-fit" size="sm" variant="outline" onClick={() => setUploading({ version: first.version, envs: first.used_by })}>
              Upload spec bundle for {first.version}…
            </Button>
          )}
        </div>
      )}
      {error ? (
        <LoadError what="Couldn't load the spec bundles." error={error} retry={reload} />
      ) : list === null ? (
        <p role="status" aria-busy="true" className="text-sm text-muted">
          Loading the spec bundles…
        </p>
      ) : list.bundles.length === 0 && missing.length === 0 ? (
        <p className="glass p-4 text-sm">
          {isAdmin
            ? "No spec bundles yet. Collect one from lab, or upload one per production Splunk version. Until then the settings key check is skipped."
            : "No spec bundles yet. An admin adds them; until then the settings key check is skipped."}
        </p>
      ) : (
        <div className="glass overflow-x-auto">
          <Table>
            <caption className="sr-only">Spec bundles</caption>
            <THead>
              <Tr>
                <Th scope="col" className="pl-4">Splunk version</Th>
                <Th scope="col">Status</Th>
                <Th scope="col">Settings</Th>
                <Th scope="col">SHA-256</Th>
                <Th scope="col">Added</Th>
                <Th scope="col">Used by</Th>
                <Th scope="col">Action</Th>
              </Tr>
            </THead>
            <TBody>
              {missing.map((m) => (
                <Tr key={`m-${m.version}`}>
                  <Th scope="row" className="pl-4 font-mono font-normal text-fg">
                    {m.version}
                  </Th>
                  <Td>
                    <Word word="Missing: key check skipped" tone="warn" />
                  </Td>
                  <Td />
                  <Td />
                  <Td />
                  <Td>
                    <EnvLinks envs={m.used_by} />
                  </Td>
                  <Td>
                    <AdminOnly>
                      <Button size="sm" variant="outline" onClick={() => setUploading({ version: m.version, envs: m.used_by })}>
                        Upload spec bundle for {m.version}…
                      </Button>
                    </AdminOnly>
                  </Td>
                </Tr>
              ))}
              {list.bundles.map((b) => (
                <Fragment key={b.version}>
                  <Tr>
                    <Th scope="row" className="pl-4 font-mono font-normal text-fg">
                      {b.version}
                    </Th>
                    <Td>
                      <Word word={b.source === "sandbox" ? "Collected from lab" : "Uploaded"} tone="good" />
                    </Td>
                    <Td>
                      <button type="button" aria-expanded={Boolean(open[b.version])} aria-controls={open[b.version] ? `files-${b.version}` : undefined} className="text-left underline underline-offset-2" onClick={() => setOpen({ ...open, [b.version]: !open[b.version] })}>
                        {n(b.keys)} settings from {b.files.length} spec files
                      </button>
                    </Td>
                    <Td>
                      <ShortHash sha={b.sha256} of={`the spec bundle for Splunk ${b.version}`} />
                    </Td>
                    <Td>
                      {b.uploaded_by} · {day(b.uploaded_at)}
                    </Td>
                    <Td>
                      <EnvLinks envs={b.used_by} none="No environment yet" />
                    </Td>
                    <Td />
                  </Tr>
                  {open[b.version] && (
                    <Tr id={`files-${b.version}`}>
                      <Td colSpan={7} className="pl-4">
                        <ul aria-label={`Spec files for Splunk ${b.version}`} className="grid gap-0.5 text-[13px]">
                          {b.files.map((f) => (
                            <li key={f.file}>
                              <span className="font-mono">{f.file}</span>: {n(f.keys)} settings{f.deprecated ? `, ${n(f.deprecated)} deprecated` : ""}
                            </li>
                          ))}
                        </ul>
                      </Td>
                    </Tr>
                  )}
                </Fragment>
              ))}
            </TBody>
          </Table>
        </div>
      )}
      <SpecUploadDialog open={uploading !== null} onClose={() => setUploading(null)} expected={uploading === "any" ? null : uploading} onDone={reload} />
    </div>
  );
}
