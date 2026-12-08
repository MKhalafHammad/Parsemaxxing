"use client";

import Link from "next/link";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useId, useState } from "react";

import { Hash } from "@/components/addons/parts";
import { day, EnvLinks, LoadError } from "@/components/cim/parts";
import { Input, Label } from "@/components/ui/input";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, ApiError } from "@/lib/api";
import { CIM_VERSION, type CimVersionView } from "@/lib/cim";

const mb = (n: number) => `${(n / 1048576).toFixed(1)} MB`;

/** One uploaded Splunk_SA_CIM version: its data models and where it is installed. */
export default function CimVersionPage() {
  const { version } = useParams<{ version: string }>();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const id = useId();
  const q = params.get("q") ?? "";
  const [view, setView] = useState<CimVersionView | null>(null);
  const [error, setError] = useState<string | Error>("");
  const reload = useCallback(() => {
    if (CIM_VERSION.test(version)) api<CimVersionView>(`/cim/library/${version}`).then((r) => (setView(r), setError("")), setError);
  }, [version]);
  useEffect(reload, [reload]);

  const setQ = (v: string) => {
    const s = new URLSearchParams(params.toString());
    if (v) s.set("q", v);
    else s.delete("q");
    router.replace(`${pathname}${s.size ? `?${s}` : ""}`, { scroll: false });
  };

  const crumbs = (
    <nav aria-label="Breadcrumb" className="text-[13px] text-muted">
      <Link href="/environments" className="underline underline-offset-2">
        Environments
      </Link>{" "}
      /{" "}
      <Link href="/environments/cim-library" className="underline underline-offset-2">
        CIM library
      </Link>{" "}
      / <span className="font-mono">{version}</span>
    </nav>
  );

  if (!CIM_VERSION.test(version) || (error instanceof ApiError && error.status === 404))
    return (
      <div className="grid gap-2">
        {crumbs}
        <h1 className="text-xl font-semibold">Splunk_SA_CIM {version}</h1>
        <p className="text-sm">
          Splunk_SA_CIM {version} isn&apos;t in the library.{" "}
          <Link href="/environments/cim-library" className="underline underline-offset-2">
            Open CIM library
          </Link>
        </p>
      </div>
    );

  const shown = (view?.data_models ?? []).filter((m) => !q || m.model.toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="grid gap-4">
      {crumbs}
      <h1 className="font-mono text-xl font-semibold">Splunk_SA_CIM {version}</h1>
      {error ? (
        <LoadError what={`Couldn't load Splunk_SA_CIM ${version}.`} error={error} retry={reload} />
      ) : !view ? (
        <p role="status" aria-busy="true" className="text-sm text-muted">
          Loading Splunk_SA_CIM {version}…
        </p>
      ) : (
        <>
          <div className="glass grid gap-2 p-4 text-sm">
            <div className="grid gap-1">
              <span className="text-muted">SHA-256</span>
              <Hash sha={view.sha256} of={`Splunk_SA_CIM ${version}`} />
            </div>
            <p>
              Uploaded by {view.uploaded_by}, {day(view.uploaded_at)} · {view.models} data models · {mb(view.size)}
            </p>
            <div className="flex flex-wrap items-start gap-2">
              <span className="text-muted">Installed in:</span>
              <EnvLinks envs={view.installed_in} />
            </div>
            {view.modified_in > 0 && (
              <p>
                Modified in {view.modified_in} {view.modified_in === 1 ? "environment" : "environments"}
              </p>
            )}
            <p className="text-muted">Kept for good; not shipped or shared outside this install.</p>
          </div>
          <div className="grid max-w-sm gap-1">
            <Label htmlFor={`${id}-q`}>Filter data models</Label>
            <Input id={`${id}-q`} type="search" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          {shown.length === 0 ? (
            <p className="text-sm">
              No data model matches &quot;{q}&quot;.{" "}
              <button type="button" className="underline underline-offset-2" onClick={() => setQ("")}>
                Clear filter
              </button>
            </p>
          ) : (
            <div className="glass overflow-x-auto">
              <Table>
                <caption className="sr-only">Data models in Splunk_SA_CIM {version}</caption>
                <THead>
                  <Tr>
                    <Th scope="col" className="pl-4">Data model</Th>
                    <Th scope="col">Root datasets</Th>
                    <Th scope="col">Datasets</Th>
                    <Th scope="col">Fields</Th>
                    <Th scope="col">Required</Th>
                    <Th scope="col">Tags</Th>
                  </Tr>
                </THead>
                <TBody>
                  {shown.map((m) => (
                    <Tr key={m.model}>
                      <Th scope="row" className="pl-4 font-normal text-fg">
                        <Link href={`/environments/cim-library/${version}/models/${encodeURIComponent(m.model)}`} className="underline underline-offset-2">
                          {m.model}
                        </Link>
                      </Th>
                      <Td className="font-mono text-[13px]">{m.roots.join(", ")}</Td>
                      <Td>{m.datasets}</Td>
                      <Td>{m.fields}</Td>
                      <Td>{m.required}</Td>
                      <Td>
                        <span className="flex flex-wrap gap-1">
                          {m.tags.map((t) => (
                            <code key={t} className="rounded bg-surface-2 px-1.5 font-mono text-[13px]">
                              {t}
                            </code>
                          ))}
                        </span>
                      </Td>
                    </Tr>
                  ))}
                </TBody>
              </Table>
            </div>
          )}
        </>
      )}
    </div>
  );
}
