"use client";

import { ArrowLeftRight, CircleMinus, CirclePlus, Link2, Pencil } from "lucide-react";
import Link from "next/link";
import { usePathname, useParams, useRouter, useSearchParams } from "next/navigation";
import { Fragment, useEffect, useId, useRef, useState } from "react";

import { LoadError, Loading, NotFound, useTitle } from "@/components/addons/page-states";
import { NotFiltered } from "@/components/addons/parts";
import { useAddon } from "@/components/addons/use-addon";
import { useDownload } from "@/components/addons/use-download";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { Label } from "@/components/ui/input";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api } from "@/lib/api";
import { addonHref, badges, cmpVersion, day, isIntegrityError, isMissingError, plural, segment, type AddonVersion, type CompareResult, type TextRow } from "@/lib/addons";
import { cn } from "@/lib/utils";

const SELECT = "h-9 rounded-md border border-line-strong bg-surface-solid px-2 text-sm";
const STATUS = {
  added: { word: "Added", icon: CirclePlus, tone: "text-good", row: "bg-good-bg" },
  removed: { word: "Removed", icon: CircleMinus, tone: "text-bad", row: "bg-bad-bg" },
  changed: { word: "Changed", icon: Pencil, tone: "text-warn", row: "bg-warn-bg" },
} as const;
const OP = { add: "added", remove: "removed", change: "changed" } as const;
const COLLAPSE = 6;

export default function ComparePage() {
  const { app: raw } = useParams<{ app: string }>();
  const app = segment(raw);
  const { state, error, reload } = useAddon(app);
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const dl = useDownload(app);
  const id = useId();
  const fromRef = useRef<HTMLSelectElement>(null);
  const [result, setResult] = useState<{ key: string; data?: CompareResult; error?: unknown } | null>(null);
  const [linkSaid, setLinkSaid] = useState("");

  const versions = state?.versions ?? [];
  const known = (x: string | null) => (x ? versions.some((v) => v.version === x) : false);
  const to = params.get("to") ?? state?.latest ?? "";
  const toEntry = versions.find((v) => v.version === to);
  const from = params.get("from") ?? (toEntry ? (toEntry.parent_version ?? versions[versions.indexOf(toEntry) + 1]?.version ?? "") : "");
  const file = params.get("file");
  const ready = Boolean(state) && known(from) && known(to) && from !== to;
  const key = `${from}|${to}`;

  useEffect(() => {
    if (!ready) return;
    let live = true;
    api<CompareResult>(`/addons/${app}/compare?${new URLSearchParams({ from, to })}`).then(
      (data) => live && setResult({ key, data }),
      (e) => live && setResult({ key, error: e }),
    );
    return () => {
      live = false;
    };
  }, [app, from, to, key, ready]);
  useEffect(() => {
    if (params.get("focus") === "from") fromRef.current?.focus();
  }, [params, state]);
  useTitle(state ? `Compare ${app} ${from} and ${to}` : null);

  if (error === "not found" || (error && (error as { status?: number }).status === 404))
    return <NotFound title="Add-on not found" message={`No add-on named ${app} is registered.`} href="/addons" back="Open Add-ons" />;
  if (error) return <LoadError error={error} what={`Couldn't load ${app}.`} retry={() => void reload()} />;
  if (!state) return <Loading text={`Loading ${app}…`} />;

  function setQuery(next: { from?: string; to?: string; file?: string | null }, data?: CompareResult) {
    const q = new URLSearchParams({ from: next.from ?? from, to: next.to ?? to });
    const f = next.file === undefined ? file : next.file;
    // Keep the file only while it is in the result.
    if (f && (!data || data.files.some((x) => x.path === f))) q.set("file", f);
    router.replace(`${pathname}?${q}`, { scroll: false });
  }
  const pick = (which: "from" | "to", value: string) => setQuery({ [which]: value, file: file && result?.data?.files.some((x) => x.path === file) ? file : null });

  const header = (
    <div className="grid gap-2">
      <nav aria-label="Breadcrumb" className="text-[13px] text-muted">
        <Link href="/addons" className="underline underline-offset-2">
          Add-ons
        </Link>{" "}
        /{" "}
        <Link href={addonHref(app)} className="font-mono underline underline-offset-2">
          {app}
        </Link>{" "}
        / Compare
      </nav>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h1 className="text-xl font-semibold break-all">
          Compare <span className="font-mono">{app}</span> {from || "…"} and {to || "…"}
        </h1>
        <NotFiltered />
      </div>
    </div>
  );

  if (versions.length < 2)
    return (
      <div className="grid gap-4">
        {header}
        <p className="text-sm">
          Needs two versions. {app} has only {versions[0]?.version ?? "no version"}.{" "}
          <Link href={addonHref(app)} className="underline underline-offset-2">
            Open {app}
          </Link>
        </p>
      </div>
    );

  const option = (v: AddonVersion) => [v.version, ...badges(v, state.latest).filter((b) => b.word !== "No regression set").map((b) => b.word)].join(" · ");
  const picker = (which: "from" | "to", value: string) => (
    <div className="grid gap-1">
      <Label htmlFor={`${id}-${which}`}>{which === "from" ? "From" : "To"}</Label>
      <select ref={which === "from" ? fromRef : undefined} id={`${id}-${which}`} value={known(value) ? value : ""} onChange={(e) => pick(which, e.target.value)} className={SELECT}>
        {!known(value) && <option value="">Pick a version</option>}
        {versions.map((v) => (
          <option key={v.version} value={v.version}>
            {option(v)}
          </option>
        ))}
      </select>
    </div>
  );
  const unknown = [from, to].find((x) => !known(x));
  const current = result?.key === key ? result : null;

  let body: React.ReactNode;
  if (unknown !== undefined) body = <p className="text-sm">{unknown ? `${app} has no version ${unknown}. Pick a version.` : "Pick a version."}</p>;
  else if (from === to) body = <p className="text-sm">Pick two different versions.</p>;
  else if (!current)
    body = (
      <p role="status" className="text-sm text-muted">
        Comparing {from} and {to}…
      </p>
    );
  else if (current.error) {
    const sides = versions.filter((v) => v.version === from || v.version === to);
    const bad = sides.find((v) => v.integrity === "failed") ?? sides.find((v) => v.integrity === "missing") ?? sides[0]!;
    body = isIntegrityError(current.error) ? (
      <div role="alert" className="grid gap-1 text-sm">
        <p className="font-medium text-bad">Couldn&apos;t compare these versions.</p>
        <p>The stored package for {bad.version} failed its hash check.</p>
        <p>Pick another version. An admin has been alerted.</p>
      </div>
    ) : isMissingError(current.error) ? (
      <div role="alert" className="grid gap-1 text-sm">
        <p className="font-medium text-bad">Couldn&apos;t compare these versions.</p>
        <p>The package for {bad.version} isn&apos;t in the package store.</p>
        <p>Pick another version.</p>
      </div>
    ) : (
      <LoadError error={current.error as Error} what="Couldn't compare these versions." retry={() => setResult(null)} />
    );
  } else body = <Result app={app} data={current.data!} from={from} to={to} file={file} events={state.events} onFile={(f) => setQuery({ file: f }, current.data)} />;

  return (
    <div className="grid gap-4">
      {header}
      <div className="flex flex-wrap items-end gap-3">
        {picker("from", from)}
        <Button variant="outline" aria-label="Swap from and to" onClick={() => setQuery({ from: to, to: from })} disabled={!known(from) || !known(to)}>
          <ArrowLeftRight aria-hidden className="h-4 w-4" /> Swap
        </Button>
        {picker("to", to)}
        <Button
          variant="outline"
          onClick={() => navigator.clipboard.writeText(window.location.href).then(() => setLinkSaid("Link copied"), () => setLinkSaid("Copy failed. Copy the address from the address bar."))}
        >
          <Link2 aria-hidden className="h-4 w-4" /> Copy link
        </Button>
        <span role="status" className="text-sm text-muted">
          {linkSaid || dl.status}
        </span>
      </div>
      <div className="flex flex-wrap gap-2">
        {[from, to].filter(known).map((v) => (
          <Button key={v} size="sm" variant="outline" onClick={() => void dl.start(v, "promoted", versions.find((x) => x.version === v)?.sha256)}>
            Download {v}
          </Button>
        ))}
      </div>
      {dl.error && (
        <p role="alert" className="text-sm text-bad">
          <ErrorText error={dl.error} />
        </p>
      )}
      {body}
      <p className="text-[13px] text-muted">Compare with what an environment runs: Planned (Phase 18).</p>
    </div>
  );
}

function Result({ app, data, from, to, file, events, onFile }: { app: string; data: CompareResult; from: string; to: string; file: string | null; events: { at: string; event: string; data: Record<string, unknown> }[]; onFile: (f: string) => void }) {
  const changed = data.files.filter((f) => f.status !== "same");
  const same = data.files.filter((f) => f.status === "same");
  const n = (s: string) => data.files.filter((f) => f.status === s).length;
  const confParts = Object.entries(data.confs)
    .map(([path, rows]) => {
      const stanzas = new Set(rows.map((r) => r.stanza)).size;
      const parts = [plural(stanzas, "stanza") + " changed"];
      for (const s of ["added", "changed", "removed"] as const) {
        const c = rows.filter((r) => r.key && r.status === s).length;
        if (c) parts.push(`${plural(c, "setting")} ${s}`);
      }
      return `${path.split("/").pop()}: ${parts.join(", ")}.`;
    })
    .join(" ");
  // A revert to one of the two from a version between them (inclusive): keyed on versions, since a
  // revert always happens after both exist.
  const [lo, hi] = [from, to].sort(cmpVersion);
  const inside = (x: unknown) => cmpVersion(String(x), lo!) >= 0 && cmpVersion(String(x), hi!) <= 0;
  const revert = events.find((e) => e.event === "reverted" && [from, to].includes(String(e.data.to)) && inside(e.data.from));
  const selected = file ? data.files.find((f) => f.path === file) : (changed[0] ?? undefined);

  return (
    <div className="grid gap-4">
      <div role="status" className="grid gap-1 text-sm">
        {changed.length === 0 ? (
          <p>
            {from} and {to} have identical files.
          </p>
        ) : (
          <p>
            From {from} to {to}: {plural(n("changed"), "file")} changed, {n("added")} added, {n("removed")} removed. {confParts}
          </p>
        )}
        {cmpVersion(from, to) > 0 && (
          <p>
            Showing changes from the newer version {from} back to the older {to}.
          </p>
        )}
        {data.truncated && <p>Some files have too many changed lines to show here; they are marked in the list.</p>}
        {revert && (
          <p>
            lab was reverted from {String(revert.data.from)} to {String(revert.data.to)} on {day(revert.at)}.
          </p>
        )}
      </div>
      <div className="grid gap-4 lg:grid-cols-[minmax(14rem,18rem)_1fr]">
        <div className="glass grid content-start gap-2 p-3">
          <ul aria-label="Files compared" className="grid gap-1">
            {changed.map((f) => (
              <FileItem key={f.path} path={f.path} status={f.status} truncated={f.truncated} current={selected?.path === f.path} onFile={onFile} />
            ))}
          </ul>
          {same.length > 0 && (
            <details open={Boolean(selected && selected.status === "same")}>
              <summary className="cursor-pointer text-sm text-muted">Show {plural(same.length, "unchanged file")}</summary>
              <ul aria-label="Unchanged files" className="mt-1 grid gap-1">
                {same.map((f) => (
                  <FileItem key={f.path} path={f.path} status="same" current={selected?.path === f.path} onFile={onFile} />
                ))}
              </ul>
            </details>
          )}
        </div>
        <div className="grid min-w-0 content-start gap-4">
          {file && !selected ? (
            <p className="text-sm">{file} isn&apos;t in either version.</p>
          ) : selected ? (
            <FileDiff app={app} data={data} path={selected.path} status={selected.status} truncated={Boolean(selected.truncated)} from={from} to={to} />
          ) : null}
        </div>
      </div>
    </div>
  );
}

function FileItem({ path, status, truncated, current, onFile }: { path: string; status: string; truncated?: boolean; current: boolean; onFile: (f: string) => void }) {
  const s = STATUS[status as keyof typeof STATUS];
  const Icon = s?.icon;
  return (
    <li>
      <button
        type="button"
        aria-current={current ? "true" : undefined}
        onClick={() => onFile(path)}
        className={cn("flex w-full min-h-7 items-center gap-2 rounded-md px-2 text-left text-sm hover:bg-surface-2", current && "bg-surface-2 font-semibold")}
      >
        {Icon && <Icon aria-hidden className={cn("h-4 w-4 shrink-0", s.tone)} />}
        <span className="shrink-0 text-[13px]">{s?.word ?? "Unchanged"}</span>
        <span className="min-w-0 font-mono text-[13px] break-all">{path}</span>
        {truncated && <span className="text-[12px] text-muted">(too many lines to show)</span>}
      </button>
    </li>
  );
}

function FileDiff({ data, path, status, truncated, from, to }: { app: string; data: CompareResult; path: string; status: string; truncated: boolean; from: string; to: string }) {
  const conf = data.confs[path];
  const rows = data.text[path];
  return (
    <>
      {path.endsWith(".conf") && status !== "same" && (
        <section aria-labelledby="settings-h" className="grid gap-2">
          <h3 id="settings-h" className="text-sm font-semibold">
            Settings in {path}
          </h3>
          {!conf ? null : conf.length === 0 ? (
            <p className="text-sm">No setting changed; only comments or order differ.</p>
          ) : (
            <Table>
              <caption className="sr-only">Settings changed in {path}</caption>
              <THead>
                <Tr>
                  <Th scope="col">Stanza</Th>
                  <Th scope="col">Setting</Th>
                  <Th scope="col">From ({from})</Th>
                  <Th scope="col">To ({to})</Th>
                  <Th scope="col">Change</Th>
                </Tr>
              </THead>
              <TBody>
                {conf.map((r, i) => (
                  <Tr key={i}>
                    <Td className="font-mono text-[13px] break-all">{r.stanza}</Td>
                    <Td className="font-mono text-[13px] break-all">{r.key ?? "(stanza)"}</Td>
                    <Td className="font-mono text-[13px] break-all">{r.from ?? <span className="font-sans text-muted">not set</span>}</Td>
                    <Td className="font-mono text-[13px] break-all">{r.to ?? <span className="font-sans text-muted">not set</span>}</Td>
                    <Td>{STATUS[r.status].word}</Td>
                  </Tr>
                ))}
              </TBody>
            </Table>
          )}
        </section>
      )}
      <section aria-labelledby="text-h" className="grid gap-2">
        <h3 id="text-h" className="text-sm font-semibold">
          Text of {path}
        </h3>
        {status === "same" ? (
          <p className="text-sm">
            {path} is the same in {from} and {to}.
          </p>
        ) : truncated ? (
          <p className="text-sm">{path} has too many changed lines to show here. Download both packages to compare it.</p>
        ) : !rows ? (
          <p className="text-sm">Binary or non-text file: changed. Contents are not compared. Download both packages to inspect them.</p>
        ) : (
          <SideBySide rows={rows} label={`${path}, ${from} and ${to} side by side`} sides={status === "added" ? "to" : status === "removed" ? "from" : "both"} from={from} to={to} />
        )}
      </section>
    </>
  );
}

function SideBySide({ rows, label, sides, from, to }: { rows: TextRow[]; label: string; sides: "both" | "from" | "to"; from: string; to: string }) {
  const [open, setOpen] = useState<Set<number>>(new Set());
  // Runs of unchanged rows longer than COLLAPSE fold into one button.
  const blocks: { start: number; rows: TextRow[]; same: boolean }[] = [];
  rows.forEach((r, i) => {
    const same = r.op === "same";
    const last = blocks[blocks.length - 1];
    if (last && last.same === same) last.rows.push(r);
    else blocks.push({ start: i, rows: [r], same });
  });
  const showFrom = sides !== "to";
  const showTo = sides !== "from";
  const cell = "px-2 py-0.5 align-top font-mono text-[13px] whitespace-pre-wrap break-all";
  const no = "w-12 select-none border-r border-line px-2 py-0.5 text-right align-top font-mono text-[12px] text-subtle";
  return (
    <section role="region" aria-label={label} tabIndex={0} className="max-h-[70vh] overflow-auto rounded-xl border border-line focus-visible:ring-2 focus-visible:ring-focus focus-visible:outline-none">
      <table className="w-full min-w-[40rem] border-collapse">
        <caption className="sr-only">{label}</caption>
        <thead>
          <tr className="border-b border-line text-left text-[13px] text-muted">
            <th scope="col" className="w-8 px-1">
              <span className="sr-only">Change</span>
            </th>
            {showFrom && (
              <>
                <th scope="col" className="px-2">
                  <span className="sr-only">Line in </span>
                  {from}
                </th>
                <th scope="col" className="px-2">
                  Text in {from}
                </th>
              </>
            )}
            {showTo && (
              <>
                <th scope="col" className="px-2">
                  <span className="sr-only">Line in </span>
                  {to}
                </th>
                <th scope="col" className="px-2">
                  Text in {to}
                </th>
              </>
            )}
          </tr>
        </thead>
        <tbody>
          {blocks.map((b) =>
            b.same && b.rows.length > COLLAPSE && !open.has(b.start) ? (
              <tr key={b.start}>
                <td colSpan={5} className="px-2 py-1">
                  <Button size="sm" variant="ghost" onClick={() => setOpen(new Set([...open, b.start]))}>
                    Show {b.rows.length} unchanged lines
                  </Button>
                </td>
              </tr>
            ) : (
              <Fragment key={b.start}>
                {b.rows.map((r, i) => {
                  const s = r.op === "same" ? null : STATUS[OP[r.op]];
                  const Icon = s?.icon;
                  return (
                    <tr key={i} data-op={r.op} className={cn(s?.row)}>
                      <td className="px-1 py-0.5 align-top">
                        {Icon && <Icon aria-hidden className={cn("h-3.5 w-3.5", s.tone)} />}
                        {s && <span className="sr-only">{s.word}</span>}
                      </td>
                      {showFrom && (
                        <>
                          <td className={no}>{r.from_no ?? ""}</td>
                          <td className={cell}>{r.from ?? ""}</td>
                        </>
                      )}
                      {showTo && (
                        <>
                          <td className={no}>{r.to_no ?? ""}</td>
                          <td className={cell}>{r.to ?? ""}</td>
                        </>
                      )}
                    </tr>
                  );
                })}
              </Fragment>
            ),
          )}
        </tbody>
      </table>
    </section>
  );
}
