"use client";

import { useEffect, useState } from "react";

import { Hash, Tree, type TreeNode } from "@/components/addons/parts";
import { ConfigView } from "@/components/run/config-view";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, ApiError } from "@/lib/api";
import { fileApi, FILE_VIEW_LIMIT, isIntegrityError, LINE_LIMIT, lines, plural, size, type FileEntry, type FileView } from "@/lib/addons";
import { confRows } from "@/lib/settings-diff";

/** The version's files as a tree (folders from the file list only). */
function treeOf(files: FileEntry[]): TreeNode[] {
  const root: TreeNode[] = [];
  for (const f of [...files].sort((a, b) => a.path.localeCompare(b.path))) {
    const parts = f.path.split("/");
    let level = root;
    parts.slice(0, -1).forEach((dir, i) => {
      const id = `dir:${parts.slice(0, i + 1).join("/")}`;
      let d = level.find((n) => n.id === id);
      if (!d) level.push((d = { id, name: parts.slice(0, i + 1).join("/"), label: <span>{dir}</span>, children: [], selectable: false }));
      level = d.children!;
    });
    level.push({
      id: f.path,
      name: `${f.path}, ${size(f.size)}`,
      label: (
        <>
          <span className="font-mono">{parts[parts.length - 1]}</span>{" "}
          <span className="text-[12px] text-muted">{size(f.size)}</span>
        </>
      ),
    });
  }
  return root;
}

/** The Files tab: tree and viewer. `selected` is the `?file=` value; anything not exactly in the
 * file list (`../`, absolute, encoded, another version's path) sends no request. */
export function FilesTab({
  app,
  version,
  files,
  selected,
  onSelect,
  onIntegrity,
  onDownload,
}: {
  app: string;
  version: string;
  files: FileEntry[];
  selected: string;
  onSelect: (path: string) => void;
  onIntegrity: () => void;
  onDownload: () => void;
}) {
  const entry = files.find((f) => f.path === selected);
  const [view, setView] = useState<{ path: string; file?: FileView; error?: string | Error; integrity?: boolean } | null>(null);
  const tooBig = entry && entry.size > FILE_VIEW_LIMIT;

  useEffect(() => {
    if (!entry || tooBig) return;
    let live = true;
    api<FileView>(fileApi(app, version, entry.path)).then(
      (file) => live && setView({ path: entry.path, file }),
      (e) => {
        if (!live) return;
        if (isIntegrityError(e)) onIntegrity();
        setView({ path: entry.path, error: e, integrity: isIntegrityError(e) });
      },
    );
    return () => {
      live = false;
    };
  }, [app, version, entry, tooBig, onIntegrity]);

  const notListed = `${selected} isn't a file in ${app} ${version}. Pick a file from the list.`;
  const current = view?.path === selected ? view : null;
  let pane: React.ReactNode;
  if (!entry) pane = <p className="text-sm">{notListed}</p>;
  else if (tooBig)
    pane = (
      <p className="text-sm">
        {entry.path} is larger than the 1 MB viewer limit and isn&apos;t shown. <DownloadLink onDownload={onDownload} />
      </p>
    );
  else if (!current)
    pane = (
      <p role="status" className="text-sm text-muted">
        Loading {entry.path}…
      </p>
    );
  else if (current.integrity) pane = <p className="text-sm">Not shown: the package failed its hash check.</p>;
  else if (current.error instanceof ApiError && current.error.status === 404) pane = <p className="text-sm">{notListed}</p>;
  else if (current.error)
    pane = (
      <p role="alert" className="text-sm text-bad">
        <ErrorText error={current.error} />
      </p>
    );
  else pane = <Viewer file={current.file!} onDownload={onDownload} />;

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(14rem,18rem)_1fr]">
      <div className="glass min-w-0 p-3">
        <p className="mb-2 text-sm font-semibold">Files ({files.length})</p>
        <Tree label={`Files in ${app} ${version}`} nodes={treeOf(files)} selected={entry?.path} onActivate={onSelect} />
      </div>
      <div className="min-w-0">{pane}</div>
    </div>
  );
}

function DownloadLink({ onDownload }: { onDownload: () => void }) {
  return (
    <Button size="sm" variant="outline" onClick={onDownload}>
      Download package
    </Button>
  );
}

function Viewer({ file, onDownload }: { file: FileView; onDownload: () => void }) {
  const [wrap, setWrap] = useState(true);
  const [asText, setAsText] = useState(false);
  const all = file.text === null ? [] : lines(file.text);
  const shown = all.slice(0, LINE_LIMIT);
  const name = file.path.split("/").pop()!;
  const head = (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px]">
      <span className="font-mono font-semibold">{file.path}</span>
      <span className="text-muted">{size(file.size)}</span>
      <span className="text-muted">SHA-256</span>
      <Hash sha={file.sha256} of={file.path} />
    </div>
  );
  if (file.binary || file.text === null)
    return (
      <div className="grid gap-2">
        {head}
        <p className="text-sm">
          Binary file, not shown. {size(file.size)}, SHA-256 <span className="font-mono break-all">{file.sha256}</span>. Download the package to inspect it. <DownloadLink onDownload={onDownload} />
        </p>
      </div>
    );
  const text = shown.join("\n");
  let body: React.ReactNode;
  if (file.kind === "conf") body = <ConfigView rows={confRows(file.path, text)} empty="This file has no settings." />;
  else if (file.kind === "csv" && file.rows?.length && !asText) {
    const [header, ...rows] = file.rows;
    body = (
      <Table>
        <caption className="text-left text-[13px] text-muted">
          {name}, {plural(rows.length, "row")}
        </caption>
        <THead>
          <Tr>
            {header!.map((h, i) => (
              <Th key={i} scope="col" className="font-mono">
                {h}
              </Th>
            ))}
          </Tr>
        </THead>
        <TBody>
          {rows.slice(0, LINE_LIMIT).map((r, i) => (
            <Tr key={i}>
              {r.map((c, j) => (
                <Td key={j} className="font-mono text-[13px] break-all">
                  {c}
                </Td>
              ))}
            </Tr>
          ))}
        </TBody>
      </Table>
    );
  } else
    body = (
      <ol className="py-2 font-mono text-[13px] leading-6">
        {shown.map((l, i) => (
          <li key={i} className="grid grid-cols-[3.25rem_1fr]">
            <span aria-hidden className="border-r border-line pr-3 text-right text-subtle select-none">
              {i + 1}
            </span>
            <span className={wrap ? "pl-3 whitespace-pre-wrap break-all" : "pl-3 whitespace-pre"}>{l}</span>
          </li>
        ))}
      </ol>
    );
  return (
    <div className="grid gap-2">
      {head}
      <div className="flex flex-wrap gap-2">
        {file.kind === "csv" && file.rows?.length ? (
          <Button size="sm" variant="outline" aria-pressed={asText} onClick={() => setAsText(!asText)}>
            Show as text
          </Button>
        ) : null}
        {file.kind !== "conf" && (file.kind !== "csv" || asText) && (
          <Button size="sm" variant="outline" aria-pressed={wrap} onClick={() => setWrap(!wrap)}>
            Wrap lines
          </Button>
        )}
      </div>
      {/* A focusable region that scrolls on its own (keyboard users scroll it with arrows). */}
      <section
        role="region"
        aria-label={`${file.path}, ${plural(all.length, "line")}`}
        tabIndex={0}
        className="max-h-[70vh] overflow-auto rounded-xl border border-line focus-visible:ring-2 focus-visible:ring-focus focus-visible:outline-none"
      >
        {body}
      </section>
      {all.length > LINE_LIMIT && (
        <p className="text-sm">
          Showing the first 2,000 lines of {all.length.toLocaleString("en-US")}. <DownloadLink onDownload={onDownload} />
        </p>
      )}
    </div>
  );
}
