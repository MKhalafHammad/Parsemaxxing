"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";

import { NotFiltered, Word } from "@/components/addons/parts";
import { AdminOnly, useSession } from "@/components/auth/session";
import { day, EnvLinks, LoadError, ShortHash, SplunkbaseLink } from "@/components/cim/parts";
import { CimUploadDialog } from "@/components/cim/uploads";
import { SectionHeader } from "@/components/environments/section";
import { Button } from "@/components/ui/button";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api } from "@/lib/api";
import type { CimLibrary, EnvRef } from "@/lib/cim";

/** Environments → CIM library (screens-cim.md): Missing versions first, then uploads newest first. */
export default function CimLibraryPage() {
  const { isAdmin } = useSession();
  const [lib, setLib] = useState<CimLibrary | null>(null);
  const [error, setError] = useState<string | Error>("");
  const [uploading, setUploading] = useState<{ version: string; envs: EnvRef[] } | null | "any">(null);

  const reload = useCallback(() => {
    api<CimLibrary>("/cim/library").then((r) => (setLib(r), setError("")), setError);
  }, []);
  useEffect(reload, [reload]);

  const missing = lib?.missing ?? [];
  const blocked = missing.flatMap((m) => m.installed_in);
  const first = missing[0];

  return (
    <div className="grid gap-6">
      <SectionHeader
        action={
          <AdminOnly>
            <Button onClick={() => setUploading("any")}>Upload Splunk_SA_CIM…</Button>
          </AdminOnly>
        }
      />
      <div className="grid gap-1">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-base font-semibold">CIM library</h2>
          <NotFiltered />
        </div>
        <p className="text-sm text-muted">Data model definitions for CIM checks, one package per CIM version. Kept for good; not shipped or shared outside this install.</p>
      </div>
      {first && (
        <div role="status" className="grid gap-2 rounded-md border border-bad bg-bad-bg p-3 text-sm">
          <p>
            <strong>
              CIM work is blocked for {blocked.length} {blocked.length === 1 ? "environment" : "environments"}.
            </strong>{" "}
            {missing.length === 1 ? (
              <>
                {first.installed_in.slice(0, 2).map((e) => e.name).join(", ")}
                {first.installed_in.length > 2 && `, +${first.installed_in.length - 2} more`} {first.installed_in.length === 1 ? "runs" : "run"} Splunk_SA_CIM {first.version}, which isn&apos;t in the library.
              </>
            ) : (
              <>
                {blocked.slice(0, 2).map((e) => e.name).join(", ")}
                {blocked.length > 2 && `, +${blocked.length - 2} more`} run CIM versions that aren&apos;t in the library.
              </>
            )}
          </p>
          {isAdmin && (
            <Button className="w-fit" variant="outline" size="sm" onClick={() => setUploading({ version: first.version, envs: first.installed_in })}>
              Upload Splunk_SA_CIM {first.version}…
            </Button>
          )}
        </div>
      )}
      {error ? (
        <LoadError what="Couldn't load the CIM library." error={error} retry={reload} />
      ) : lib === null ? (
        <p role="status" aria-busy="true" className="text-sm text-muted">
          Loading the CIM library…
        </p>
      ) : lib.packages.length === 0 && missing.length === 0 ? (
        <p className="glass p-4 text-sm">
          {isAdmin ? "No CIM packages yet. CIM checks need the Splunk_SA_CIM version each environment runs, downloaded from Splunkbase by your team." : "No CIM packages yet. An admin uploads them."}
        </p>
      ) : (
        <div className="glass overflow-x-auto">
          <Table>
            <caption className="sr-only">CIM library</caption>
            <THead>
              <Tr>
                <Th scope="col" className="pl-4">Version</Th>
                <Th scope="col">Status</Th>
                <Th scope="col">Data models</Th>
                <Th scope="col">SHA-256</Th>
                <Th scope="col">Uploaded</Th>
                <Th scope="col">Installed in</Th>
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
                    <Word word="Missing" tone="bad" />
                  </Td>
                  <Td className="text-muted">Not uploaded</Td>
                  <Td />
                  <Td />
                  <Td>
                    <EnvLinks envs={m.installed_in} />
                  </Td>
                  <Td>
                    <span className="flex flex-wrap items-center gap-2">
                      <AdminOnly>
                        <Button size="sm" variant="outline" onClick={() => setUploading({ version: m.version, envs: m.installed_in })}>
                          Upload Splunk_SA_CIM {m.version}…
                        </Button>
                      </AdminOnly>
                      <SplunkbaseLink version={m.version} />
                    </span>
                  </Td>
                </Tr>
              ))}
              {lib.packages.map((p) => (
                <Tr key={p.version}>
                  <Th scope="row" className="pl-4 font-normal text-fg">
                    <Link href={`/environments/cim-library/${p.version}`} className="font-mono underline underline-offset-2">
                      {p.version}
                    </Link>
                  </Th>
                  <Td>
                    <Word word="Uploaded" tone="good" />
                  </Td>
                  <Td>{p.models} models</Td>
                  <Td>
                    <ShortHash sha={p.sha256} of={`Splunk_SA_CIM ${p.version}`} />
                  </Td>
                  <Td>
                    {p.uploaded_by} · <time dateTime={p.uploaded_at ?? undefined} title={p.uploaded_at ?? undefined}>{day(p.uploaded_at)}</time>
                  </Td>
                  <Td>
                    <EnvLinks envs={p.installed_in} />
                  </Td>
                  <Td />
                </Tr>
              ))}
            </TBody>
          </Table>
        </div>
      )}
      <CimUploadDialog open={uploading !== null} onClose={() => setUploading(null)} expected={uploading === "any" ? null : uploading} onDone={reload} />
    </div>
  );
}
