"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { Hash } from "@/components/addons/parts";
import { LoadError } from "@/components/cim/parts";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, ApiError } from "@/lib/api";
import { CIM_VERSION, type CimDataset, type CimField, type CimModelView } from "@/lib/cim";
import { cn } from "@/lib/utils";

const MODEL = /^[A-Za-z][A-Za-z0-9_]{0,99}$/;

function Values({ values }: { values: string[] }) {
  const [all, setAll] = useState(false);
  const shown = all ? values : values.slice(0, 8);
  return (
    <span className="flex flex-wrap items-center gap-1">
      {shown.map((v, i) => (
        <code key={`${i}-${v}`} className="rounded bg-surface-2 px-1.5 font-mono text-[13px] break-all">
          {v}
        </code>
      ))}
      {values.length > 8 && (
        <button type="button" aria-expanded={all} className="text-[13px] underline underline-offset-2" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `+${values.length - 8} more`}
        </button>
      )}
    </span>
  );
}

function FieldTable({ caption, fields }: { caption: string; fields: CimField[] }) {
  return (
    <div className="overflow-x-auto">
      <Table>
        <caption className="sr-only">{caption}</caption>
        <THead>
          <Tr>
            <Th scope="col">Field</Th>
            <Th scope="col">Type</Th>
            <Th scope="col">Required</Th>
            <Th scope="col">Expected values</Th>
            <Th scope="col">Description</Th>
          </Tr>
        </THead>
        <TBody>
          {fields.map((f) => (
            <Tr key={f.name}>
              <Th scope="row" className="font-mono font-normal text-fg">
                {f.name}
              </Th>
              <Td className="font-mono text-[13px]">{f.type}</Td>
              <Td>{f.required ? "Required" : ""}</Td>
              <Td>
                <Values values={f.expected_values} />
              </Td>
              <Td className="break-words">{f.description}</Td>
            </Tr>
          ))}
        </TBody>
      </Table>
    </div>
  );
}

/** The exact definition code uses for one data model: datasets, constraints, tags, fields. */
export default function CimModelPage() {
  const { version, model } = useParams<{ version: string; model: string }>();
  const params = useSearchParams();
  const [view, setView] = useState<CimModelView | null>(null);
  const [error, setError] = useState<string | Error>("");
  const [inherited, setInherited] = useState(false);
  const valid = CIM_VERSION.test(version) && MODEL.test(model);
  const reload = useCallback(() => {
    if (valid) api<CimModelView>(`/cim/library/${version}/models/${model}`).then((r) => (setView(r), setError("")), setError);
  }, [version, model, valid]);
  useEffect(reload, [reload]);

  const crumbs = (
    <nav aria-label="Breadcrumb" className="text-[13px] text-muted">
      <Link href="/environments" className="underline underline-offset-2">
        Environments
      </Link>{" "}
      /{" "}
      <Link href="/environments/cim-library" className="underline underline-offset-2">
        CIM library
      </Link>{" "}
      /{" "}
      <Link href={`/environments/cim-library/${version}`} className="font-mono underline underline-offset-2">
        {version}
      </Link>{" "}
      / <span>{model}</span>
    </nav>
  );
  const back = (
    <Link href={`/environments/cim-library/${version}`} className="underline underline-offset-2">
      Open Splunk_SA_CIM {version}
    </Link>
  );

  if (!valid || (error instanceof ApiError && error.status === 404))
    return (
      <div className="grid gap-2">
        {crumbs}
        <h1 className="text-xl font-semibold">{model}</h1>
        <p className="text-sm">
          Splunk_SA_CIM {version} has no data model {model}. {back}
        </p>
      </div>
    );

  const asked = params.get("dataset");
  const ds: CimDataset | undefined = view ? (asked ? view.datasets.find((d) => d.name === asked) : view.datasets[0]) : undefined;
  const children = (parent: string | null): CimDataset[] => (view?.datasets ?? []).filter((d) => d.parent === parent);
  const tree = (parent: string | null): React.ReactNode => {
    const list = children(parent);
    if (!list.length) return null;
    return (
      <ul className={cn("grid gap-0.5", parent && "ml-4 border-l border-line pl-2")}>
        {list.map((d) => (
          <li key={d.name}>
            <Link
              href={`?dataset=${encodeURIComponent(d.name)}`}
              aria-current={d.name === ds?.name ? "true" : undefined}
              className={cn("block rounded px-2 py-1 text-sm hover:bg-surface-2", d.name === ds?.name && "border-l-4 border-focus font-semibold")}
            >
              {d.name}
            </Link>
            {tree(d.name)}
          </li>
        ))}
      </ul>
    );
  };
  const own = ds?.fields.filter((f) => !f.inherited_from) ?? [];
  const inh = ds?.fields.filter((f) => f.inherited_from) ?? [];
  // The ancestor whose own constraint carries an inherited tag.
  const origin = (t: string) => {
    let p = ds?.parent ?? null;
    while (p) {
      const d = view?.datasets.find((x) => x.name === p);
      if (!d) return null;
      if (d.own_tags.includes(t)) return d.name;
      p = d.parent;
    }
    return null;
  };

  return (
    <div className="grid gap-4">
      {crumbs}
      <h1 className="text-xl font-semibold">{model}</h1>
      {error ? (
        <LoadError what={`Couldn't load ${model}.`} error={error} retry={reload} />
      ) : !view ? (
        <p role="status" aria-busy="true" className="text-sm text-muted">
          Loading {model}…
        </p>
      ) : (
        <>
          <div className="grid gap-1 text-sm">
            <span>Splunk_SA_CIM {version} · definition hash</span>
            <Hash sha={view.sha256} of={`the ${model} definition`} />
          </div>
          <div className="grid gap-4 xl:grid-cols-[16rem_minmax(0,1fr)]">
            <nav aria-label={`Datasets in ${model}`} className="glass p-2">
              {tree(null)}
            </nav>
            {!ds ? (
              <p className="text-sm">
                {model} has no dataset {asked}. {back}
              </p>
            ) : (
              <section aria-labelledby="ds-title" className="glass grid content-start gap-3 p-4">
                <div>
                  <h2 id="ds-title" className="text-base font-semibold">
                    {ds.name}
                  </h2>
                  {ds.parent && <p className="text-sm text-muted">Child of {ds.parent}</p>}
                </div>
                <div className="grid gap-1 text-sm">
                  <span className="text-muted">Constraint</span>
                  <code className="font-mono text-[13px] break-all">{ds.constraint || "none"}</code>
                </div>
                <div className="grid gap-1 text-sm">
                  <span className="text-muted">Tags</span>
                  <ul className="flex flex-wrap gap-2">
                    {ds.tags.map((t) => (
                      <li key={t} className="flex items-center gap-1">
                        <code className="rounded bg-surface-2 px-1.5 font-mono text-[13px]">{t}</code>
                        {!ds.own_tags.includes(t) && origin(t) && <span className="text-[13px] text-muted">from {origin(t)}</span>}
                      </li>
                    ))}
                    {ds.tags.length === 0 && <li className="text-muted">None</li>}
                  </ul>
                </div>
                <FieldTable caption={`Fields of ${ds.name}`} fields={own} />
                {inh.length > 0 && (
                  <div className="grid gap-2">
                    <p className="flex flex-wrap items-center gap-2 text-sm">
                      Inherited from {inh[0]!.inherited_from}: {inh.length} fields
                      <button type="button" aria-expanded={inherited} className="underline underline-offset-2" onClick={() => setInherited(!inherited)}>
                        {inherited ? "Hide" : "Show"}
                      </button>
                    </p>
                    {inherited && <FieldTable caption={`Fields ${ds.name} inherits`} fields={inh} />}
                  </div>
                )}
              </section>
            )}
          </div>
        </>
      )}
    </div>
  );
}
