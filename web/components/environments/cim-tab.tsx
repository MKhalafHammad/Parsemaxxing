"use client";

import { CircleX, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useState } from "react";

import { Hash, Unavailable, Word } from "@/components/addons/parts";
import { AdminOnly, useSession } from "@/components/auth/session";
import { day, SplunkbaseLink } from "@/components/cim/parts";
import { CimUploadDialog, SpecUploadDialog } from "@/components/cim/uploads";
import { ActionButton } from "@/components/environments/action-button";
import { KindBadge } from "@/components/environments/badges";
import { useEnv } from "@/components/environments/env-context";
import { ConfirmContext, Panel } from "@/components/environments/tabs";
import { Button } from "@/components/ui/button";
import { Confirm } from "@/components/ui/confirm";
import { ErrorText } from "@/components/ui/error-text";
import { Input, Label } from "@/components/ui/input";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api, postJson, type EnvDetail } from "@/lib/api";
import { CIM_VERSION, type CimLibrary, type EnvCim, type EnvRef, type LocalModel, type ModelResult } from "@/lib/cim";
import { when } from "@/lib/utils";

type Tone = "good" | "warn" | "bad" | "neutral";
const STATUS: Record<EnvCim["status"], { word: string; tone: Tone }> = {
  match: { word: "Matches the library", tone: "good" },
  blocked: { word: "CIM work blocked", tone: "bad" },
  not_installed: { word: "Not installed", tone: "warn" },
  unknown: { word: "Unknown", tone: "neutral" },
};
const RESULT: Record<ModelResult, { word: string; tone: Tone }> = {
  same: { word: "Same as package", tone: "good" },
  modified: { word: "Modified in this environment", tone: "warn" },
  env_only: { word: "Only in this environment", tone: "neutral" },
  package_only: { word: "Not found in this environment", tone: "warn" },
  unknown: { word: "Unknown", tone: "neutral" },
};

/** The CIM state word (icon + word + colour); blocked is a warning while the library isn't required. */
export function CimStatusWord({ cim }: { cim: EnvCim }) {
  const s = STATUS[cim.status];
  return <Word word={s.word} tone={cim.status === "blocked" && !cim.library_required ? "warn" : s.tone} />;
}

/** "CIM and versions" for one environment (screens-cim.md): its own values only. */
export function CimTab() {
  const { env, cim, setCim, reloadCim } = useEnv();
  if (cim === null)
    return (
      <div aria-busy="true" className="grid gap-4">
        <Panel title="CIM">
          <p role="status" className="text-sm text-muted">
            Loading the CIM state of {env.name}…
          </p>
        </Panel>
      </div>
    );
  if (cim instanceof Error)
    return (
      <Panel title="CIM">
        <div role="alert" className="grid gap-1 text-sm">
          <p className="font-semibold text-bad">Couldn&apos;t load the CIM state of {env.name}.</p>
          <p>
            <ErrorText error={cim} />
          </p>
          <Button className="w-fit" size="sm" variant="outline" onClick={() => void reloadCim()}>
            Try again
          </Button>
        </div>
      </Panel>
    );
  return (
    <div className="grid gap-4">
      <CimPanel env={env} cim={cim} setCim={setCim} />
      <LocalChanges key={String(cim.use_modified)} env={env} cim={cim} setCim={setCim} />
      <SplunkVersions env={env} cim={cim} />
      {env.kind === "sandbox" && <LinkedPanel env={env} cim={cim} />}
    </div>
  );
}

function CimPanel({ env, cim, setCim }: { env: EnvDetail; cim: EnvCim; setCim: (c: EnvCim) => void }) {
  const { reloadCim } = useEnv();
  const [editing, setEditing] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [said, setSaid] = useState("");
  const [changed, setChanged] = useState<string[]>([]);
  const v = cim.installed_version;
  const blockedTone = cim.library_required ? "bad" : "warn";

  async function refresh() {
    setSaid("");
    const before = new Map(cim.local_changes.models.filter((m) => m.result === "modified").map((m) => [m.model, m.environment_sha256]));
    const r = await api<EnvCim & { read: { installed_version: string | null; models: number; read_error: string | null } }>(`/environments/${env.id}/cim/refresh`, { method: "POST" });
    const { read, ...status } = r;
    setCim(status);
    setChanged(cim.use_modified ? status.local_changes.models.filter((m) => m.result === "modified" && before.has(m.model) && before.get(m.model) !== m.environment_sha256).map((m) => m.model) : []);
    setSaid(read.read_error ? "" : `Read Splunk_SA_CIM ${read.installed_version ?? "(not installed)"} and ${read.models} data models from ${env.name}.`);
  }

  const source =
    cim.source === "rest" ? (
      <>
        Read from {env.name} over REST, {when(cim.read_at)}
      </>
    ) : cim.source === "admin" ? (
      <>
        Entered by {cim.updated_by ?? "an admin"} on {day(cim.updated_at)}
        {!env.connected && ` (${env.name} has no connection)`}
      </>
    ) : !env.connected ? (
      <>{env.name} has no connection: enter the installed version.</>
    ) : (
      <>Not read yet.</>
    );

  return (
    <Panel
      title="CIM"
      action={
        env.connected ? (
          <ActionButton variant="outline" busyLabel={`Refreshing from ${env.name}…`} run={refresh}>
            Refresh from {env.name}
          </ActionButton>
        ) : (
          <AdminOnly>
            <Button variant="outline" onClick={() => setEditing(true)}>
              Edit installed version
            </Button>
          </AdminOnly>
        )
      }
    >
      {cim.status === "blocked" && v ? (
        <div role="status" className={`grid gap-2 rounded-md border p-3 text-sm ${blockedTone === "bad" ? "border-bad bg-bad-bg" : "border-warn bg-warn-bg"}`}>
          <CimStatusWord cim={cim} />
          <p className="font-semibold">{cim.block_reason}</p>
          {!cim.fallback && <p>CIM checks for {env.name} can&apos;t run until then. Parsing stages still run, and runs end as parsing-only add-ons.</p>}
          {cim.fallback && <p>Until then, runs use the bundled test catalog ({cim.fallback.models} data models) and say so in their report.</p>}
          <span className="flex flex-wrap items-center gap-3">
            <AdminOnly>
              <Button variant="outline" size="sm" onClick={() => setUploading(true)}>
                Upload Splunk_SA_CIM {v}…
              </Button>
            </AdminOnly>
            <SplunkbaseLink version={v} />
          </span>
        </div>
      ) : (
        <p className="flex flex-wrap items-center gap-3 text-sm">
          <span className="font-mono font-medium">{v ? `Splunk_SA_CIM ${v}` : "Splunk_SA_CIM"}</span>
          <CimStatusWord cim={cim} />
        </p>
      )}
      {cim.status === "not_installed" && (
        <p className="flex items-start gap-1 text-sm text-warn">
          <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
          <span>No Splunk_SA_CIM found on {env.name}. Tags and data model mapping will have no effect there.</span>
        </p>
      )}
      <p className="text-sm text-muted">{source}</p>
      {env.connected && cim.read_error && (
        <div role="alert" className="grid gap-1 text-sm">
          <p className="font-semibold text-bad">Couldn&apos;t read the CIM version from {env.name}.</p>
          <p>{cim.read_error}</p>
          <p>Fix the read role, then refresh. Or enter the version by hand.</p>
          <AdminOnly>
            <Button className="w-fit" size="sm" variant="outline" onClick={() => setEditing(true)}>
              Enter it by hand
            </Button>
          </AdminOnly>
        </div>
      )}
      {editing && <EditVersion env={env} cim={cim} setCim={setCim} onClose={() => setEditing(false)} />}
      {cim.library && (
        <p className="flex flex-wrap items-center gap-2 text-sm">
          Library: Splunk_SA_CIM {cim.library.version}, uploaded by {cim.library.uploaded_by} on {day(cim.library.uploaded_at)}
          <Button asChild size="sm" variant="outline">
            <Link href={`/environments/cim-library/${cim.library.version}`}>Open {cim.library.version}</Link>
          </Button>
        </p>
      )}
      {cim.status === "match" && <p className="text-sm">Runs for {env.name} use: {cim.use_modified ? `${env.name}'s definitions` : "package definitions"}</p>}
      {env.kind === "production" && cim.sandbox && v && (
        <p className="flex flex-wrap items-center gap-2 text-sm">
          {cim.sandbox.same ? (
            <>
              Its sandbox <span className="font-mono">{cim.sandbox.id}</span> runs the same CIM version.
            </>
          ) : (
            <>
              Its sandbox <span className="font-mono">{cim.sandbox.id}</span> runs {cim.sandbox.cim_version ?? "an unknown CIM version"}.
              <InstallCim env={env} cim={cim} />
            </>
          )}
        </p>
      )}
      <p role="status" className="text-sm text-good empty:hidden">
        {said}
      </p>
      {changed.length > 0 && (
        <p className="flex items-start gap-1 text-sm text-warn">
          <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
          <span>
            {changed.join(", ")} changed in {env.name} since you chose its definitions. Runs use the new read.
          </span>
        </p>
      )}
      <CimUploadDialog
        open={uploading}
        onClose={() => setUploading(false)}
        expected={v ? { version: v, envs: [{ id: env.id, name: env.name, kind: env.kind }] } : null}
        onDone={() => void reloadCim()}
      />
    </Panel>
  );
}

function EditVersion({ env, cim, setCim, onClose }: { env: EnvDetail; cim: EnvCim; setCim: (c: EnvCim) => void; onClose: () => void }) {
  const id = useId();
  const [value, setValue] = useState(cim.installed_version ?? "");
  const [error, setError] = useState<string | Error>("");
  const [busy, setBusy] = useState(false);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!CIM_VERSION.test(value.trim())) return setError("Use x.y.z, for example 8.5.1.");
    setBusy(true);
    setError("");
    try {
      setCim(await postJson<EnvCim>(`/environments/${env.id}/cim`, { installed_version: value.trim() }, "PUT"));
      onClose();
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form onSubmit={save} className="grid max-w-sm gap-2" noValidate>
      <Label htmlFor={`${id}-v`}>Installed CIM version</Label>
      <Input id={`${id}-v`} value={value} onChange={(e) => setValue(e.target.value)} aria-invalid={Boolean(error)} aria-describedby={error ? `${id}-err` : undefined} autoComplete="off" spellCheck={false} autoFocus />
      {error && (
        <p id={`${id}-err`} role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
      <span className="flex gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save"}
        </Button>
        <Button type="button" variant="outline" onClick={onClose}>
          Cancel
        </Button>
      </span>
    </form>
  );
}

function ResultWord({ r }: { r: ModelResult }) {
  return <Word word={RESULT[r].word} tone={RESULT[r].tone} />;
}

function Differences({ env, m }: { env: EnvDetail; m: LocalModel }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className="grid gap-2">
      <button type="button" aria-expanded={open} aria-controls={open ? id : undefined} className="w-fit text-sm underline underline-offset-2" onClick={() => setOpen(!open)}>
        {open ? "Hide differences" : "Show differences"}
        <span className="sr-only"> in {m.model}</span>
      </button>
      {open && (
        <section id={id} role="region" aria-label={`Differences in ${m.model}`}>
          <ul className="grid gap-1 text-sm">
            {m.differences.map((d, i) => (
              <li key={i} className="break-words">
                {d}
              </li>
            ))}
            {m.differences.length === 0 && <li className="text-muted">The definitions differ in {env.name}, but no readable difference was recorded.</li>}
          </ul>
        </section>
      )}
    </div>
  );
}

function LocalChanges({ env, cim, setCim }: { env: EnvDetail; cim: EnvCim; setCim: (c: EnvCim) => void }) {
  const { isAdmin } = useSession();
  const [showSame, setShowSame] = useState(false);
  const [choice, setChoice] = useState(cim.use_modified);
  const [confirming, setConfirming] = useState(false);
  const id = useId();
  const lc = cim.local_changes;
  const v = cim.installed_version;
  const lib = cim.library?.version ?? v;
  const total = lc.models.length;
  const modified = lc.models.filter((m) => m.result === "modified");
  const unknown = lc.models.filter((m) => m.result === "unknown");
  const same = lc.models.filter((m) => m.result === "same");
  const other = lc.models.filter((m) => m.result !== "same");

  let body: React.ReactNode;
  if (!env.connected) body = <p className="text-sm">Local changes can&apos;t be checked: {env.name} has no connection. Runs use the package definitions.</p>;
  else if (lc.reason === "no_library_package") body = <p className="text-sm">{v ? `Checked once Splunk_SA_CIM ${v} is in the library.` : "Checked once the CIM version is known and in the library."}</p>;
  else if (!lc.checked) body = <p className="text-sm">Not read yet. Refresh from {env.name} to compare its data models with the package.</p>;
  else
    body = (
      <>
        <p className="text-sm">
          {modified.length === 0 && unknown.length === 0
            ? `All ${total} data models are the same as Splunk_SA_CIM ${lib}.`
            : `${modified.length} of ${total} data models ${modified.length === 1 ? "is" : "are"} modified compared with Splunk_SA_CIM ${lib}${modified.length ? `: ${modified.map((m) => m.model).join(", ")}` : ""}.`}
          {unknown.length > 0 && ` ${unknown.length} couldn't be compared: ${unknown.map((m) => m.model).join(", ")}.`}{" "}
          <span className="text-muted">Read {when(lc.read_at)}</span>
        </p>
        <div className="overflow-x-auto">
          <Table>
            <caption className="sr-only">
              Data models in {env.name} compared with Splunk_SA_CIM {lib}
            </caption>
            <THead>
              <Tr>
                <Th scope="col">Data model</Th>
                <Th scope="col">Result</Th>
                <Th scope="col">Differences</Th>
              </Tr>
            </THead>
            <TBody>
              {[...other, ...(showSame ? same : [])].map((m) => (
                <Tr key={m.model}>
                  <Th scope="row" className="font-normal text-fg">
                    {m.result === "env_only" ? (
                      m.model
                    ) : (
                      <Link href={`/environments/cim-library/${lib}/models/${encodeURIComponent(m.model)}`} className="underline underline-offset-2">
                        {m.model}
                      </Link>
                    )}
                  </Th>
                  <Td>
                    <ResultWord r={m.result} />
                  </Td>
                  <Td>
                    {m.result === "modified" ? (
                      <Differences env={env} m={m} />
                    ) : m.result === "unknown" ? (
                      <span className="text-sm">Couldn&apos;t read this model&apos;s definition from {env.name}, so it is never treated as the same (pending Q21).</span>
                    ) : null}
                  </Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </div>
        {same.length > 0 && (
          <Button className="w-fit" size="sm" variant="outline" aria-expanded={showSame} onClick={() => setShowSame(!showSame)}>
            {showSame ? `Hide ${same.length} unchanged models` : `Show ${same.length} unchanged models`}
          </Button>
        )}
        <fieldset className="grid gap-2 text-sm">
          <legend className="mb-1 font-semibold">CIM checks for runs that target {env.name} use</legend>
          <label className="flex items-start gap-2">
            <input type="radio" name={`${id}-defs`} checked={!choice} disabled={!isAdmin} onChange={() => setChoice(false)} className="mt-1 accent-[var(--focus)]" />
            <span>Package definitions: Splunk_SA_CIM {lib} as uploaded</span>
          </label>
          <label className="flex items-start gap-2">
            <input type="radio" name={`${id}-defs`} checked={choice} disabled={!isAdmin || modified.length === 0} onChange={() => setChoice(true)} aria-describedby={modified.length === 0 ? `${id}-none` : undefined} className="mt-1 accent-[var(--focus)]" />
            <span>
              {env.name}&apos;s definitions: the package, with {env.name}&apos;s versions of {modified.map((m) => m.model).join(", ") || "its modified models"} (read {when(lc.read_at)})
              {modified.length === 0 && (
                <span id={`${id}-none`} className="block text-muted">
                  No data model is modified in {env.name}
                </span>
              )}
            </span>
          </label>
          {!isAdmin && <p className="text-muted">Current: {cim.use_modified ? `${env.name}'s definitions` : "package definitions"}.</p>}
          <AdminOnly>
            <Button className="w-fit" variant="outline" disabled={choice === cim.use_modified} onClick={() => setConfirming(true)}>
              Save choice…
            </Button>
          </AdminOnly>
        </fieldset>
        <Confirm
          open={confirming}
          onClose={() => setConfirming(false)}
          title={choice ? `Use ${env.name}'s data model definitions?` : `Use Splunk_SA_CIM ${lib} definitions for ${env.name}?`}
          confirm={choice ? `Use ${env.name}'s definitions` : "Use package definitions"}
          onConfirm={async () => setCim(await postJson<EnvCim>(`/environments/${env.id}/cim`, { use_modified: choice }, "PUT"))}
        >
          <ConfirmContext />
          <p className="text-sm">
            {choice
              ? `CIM checks for runs that target ${env.name} use ${env.name}'s versions of ${modified.map((m) => m.model).join(", ")} (read ${lc.read_at ? lc.read_at.slice(0, 16).replace("T", " ") : "earlier"}); every other model uses Splunk_SA_CIM ${lib}.`
              : `CIM checks for runs that target ${env.name} use Splunk_SA_CIM ${lib} as uploaded.`}{" "}
            Each run records which definitions it used.
          </p>
        </Confirm>
      </>
    );
  return <Panel title="Local changes to data models">{body}</Panel>;
}

function SplunkVersions({ env, cim }: { env: EnvDetail; cim: EnvCim }) {
  const [uploading, setUploading] = useState<string | null>(null);
  const { reloadCim } = useEnv();
  return (
    <Panel title="Splunk versions">
      {cim.splunk_versions.length === 0 ? (
        <p className="text-sm text-muted">No Splunk version is known for {env.name} yet.</p>
      ) : (
        <div className="overflow-x-auto">
          <Table>
            <caption className="sr-only">Splunk versions in {env.name}</caption>
            <THead>
              <Tr>
                <Th scope="col">Splunk version</Th>
                <Th scope="col">Nodes</Th>
                <Th scope="col">Spec bundle</Th>
              </Tr>
            </THead>
            <TBody>
              {cim.splunk_versions.map((sv) => (
                <Tr key={sv.version}>
                  <Th scope="row" className="font-mono font-normal text-fg">
                    {sv.version}
                  </Th>
                  <Td>
                    {sv.nodes.length} {sv.nodes.length === 1 ? "node" : "nodes"}
                    {sv.nodes.length > 0 && <span className="font-mono text-[13px]"> ({sv.nodes.join(", ")})</span>}
                  </Td>
                  <Td>
                    {sv.spec_bundle ? (
                      <span className="flex flex-wrap items-center gap-2">
                        <Word word={sv.spec_bundle.source === "sandbox" ? "Collected from lab" : "Uploaded"} tone="good" />
                        {sv.spec_bundle.keys.toLocaleString("en")} settings
                        <Link href="/environments/spec-bundles" className="text-sm underline underline-offset-2">
                          Open Spec bundles
                        </Link>
                      </span>
                    ) : (
                      <span className="flex flex-wrap items-center gap-2">
                        <Word word={`Missing: key check skipped for runs and deployments on Splunk ${sv.version}`} tone="warn" />
                        <AdminOnly>
                          <Button size="sm" variant="outline" onClick={() => setUploading(sv.version)}>
                            Upload spec bundle for {sv.version}…
                          </Button>
                        </AdminOnly>
                      </span>
                    )}
                  </Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </div>
      )}
      {env.kind === "production" && (
        <p className="text-[13px] text-muted">Runs for {env.name} are tested on its sandbox, so the gate checks against the sandbox&apos;s Splunk version; this environment&apos;s version is re-checked by the deployment plan (Phase 18).</p>
      )}
      <SpecUploadDialog
        open={uploading !== null}
        onClose={() => setUploading(null)}
        expected={uploading ? { version: uploading, envs: [{ id: env.id, name: env.name, kind: env.kind }] } : null}
        onDone={() => void reloadCim()}
      />
    </Panel>
  );
}

function LinkedPanel({ env, cim }: { env: EnvDetail; cim: EnvCim }) {
  const linked = cim.linked ?? [];
  return (
    <Panel title="CIM versions of linked environments" action={<InstallCim env={env} cim={cim} />}>
      {linked.length === 0 ? (
        <p className="text-sm text-muted">No production environment is tested on {env.name} yet.</p>
      ) : (
        <Table>
          <caption className="sr-only">CIM versions of environments linked to {env.name}</caption>
          <THead>
            <Tr>
              <Th scope="col">Environment</Th>
              <Th scope="col">CIM version</Th>
              <Th scope="col">Against {env.name}</Th>
            </Tr>
          </THead>
          <TBody>
            {linked.map((l) => (
              <Tr key={l.id}>
                <Th scope="row" className="font-normal text-fg">
                  <Link href={`/environments/${l.id}/cim`} className="font-mono underline underline-offset-2">
                    {l.name}
                  </Link>
                </Th>
                <Td>{l.cim_version ?? "Unknown"}</Td>
                <Td>
                  <Word word={l.same ? `Same as ${env.name}` : `Differs from ${env.name}`} tone={l.same ? "good" : "warn"} />
                </Td>
              </Tr>
            ))}
          </TBody>
        </Table>
      )}
    </Panel>
  );
}

/** Install a library CIM version on a sandbox (admin, confirmed). From a production environment the
 * version is its own and the target its sandbox; from a sandbox the admin picks the version. */
export function InstallCim({ env, cim }: { env: EnvDetail; cim: EnvCim }) {
  const { reloadCim } = useEnv();
  const id = useId();
  const sandbox = env.kind === "sandbox";
  const target = sandbox ? env.id : (cim.sandbox?.id ?? "");
  const current = sandbox ? cim.installed_version : (cim.sandbox?.cim_version ?? null);
  const fixed = sandbox ? null : cim.installed_version;
  const [open, setOpen] = useState(false);
  const [lib, setLib] = useState<CimLibrary | null>(null);
  const [linked, setLinked] = useState<string[]>([]);
  const [pick, setPick] = useState("");
  const [done, setDone] = useState("");
  const [matches, setMatches] = useState(false);
  const [error, setError] = useState<string | Error>("");

  useEffect(() => {
    if (!open) return;
    api<CimLibrary>("/cim/library").then(setLib, setError);
    if (!sandbox) api<EnvDetail>(`/environments/${target}`).then((s) => setLinked(s.linked), () => setLinked([]));
  }, [open, sandbox, target]);

  if (!target || (!sandbox && !fixed)) return null;
  const version = fixed ?? pick;
  const pkg = lib?.packages.find((p) => p.version === version);
  const label = sandbox ? `Install a CIM version on ${target}…` : `Install CIM ${fixed} on ${target}…`;
  const missing = !sandbox && !cim.library ? `Upload Splunk_SA_CIM ${fixed} first` : "";
  const names = (l: EnvRef[]) => l.map((e) => e.name).join(", ");

  return (
    <span className="inline-grid gap-1">
      <span className="flex flex-wrap items-center gap-2">
        <AdminOnly>
          <Unavailable reason={missing}>
            <Button variant="outline" size="sm" onClick={() => (setDone(""), setPick(""), setMatches(false), setOpen(true))}>
              {label}
            </Button>
          </Unavailable>
        </AdminOnly>
        {missing && (
          <Link href="/environments/cim-library" className="text-sm underline underline-offset-2">
            Open CIM library
          </Link>
        )}
      </span>
      <span role="status" className="text-sm text-good empty:hidden">
        {done}
      </span>
      <Confirm
        open={open}
        onClose={() => setOpen(false)}
        title={version ? `Install Splunk_SA_CIM ${version} on ${target}?` : `Install CIM on ${target}?`}
        confirm={version ? `Install CIM ${version} on ${target}` : "Install CIM"}
        busyLabel={`Installing CIM ${version} on ${target}…`}
        disabled={!pkg || !matches}
        onConfirm={async () => {
          // The engine installs only the package whose stored SHA-256 the admin confirmed here.
          const r = await postJson<{ install: { installed_version: string } }>(`/environments/${env.id}/cim/install`, { version, confirm_sha256: pkg!.sha256 });
          setDone(`${target} now runs Splunk_SA_CIM ${r.install.installed_version}.`);
          await reloadCim();
        }}
      >
        <p className="flex flex-wrap items-center gap-2 text-sm">
          <KindBadge kind="sandbox" /> <span className="font-mono">{target}</span>, not a production environment.
        </p>
        {sandbox && (
          <div className="grid gap-1">
            <Label htmlFor={`${id}-v`}>Version</Label>
            <select id={`${id}-v`} value={pick} onChange={(e) => (setPick(e.target.value), setMatches(false))} className="h-9 rounded-md border border-line-strong bg-surface-solid px-2 text-sm">
              <option value="">Choose a version</option>
              {(lib?.packages ?? []).map((p) => (
                <option key={p.version} value={p.version}>
                  {p.version}
                  {p.installed_in.length ? ` (used by ${names(p.installed_in)})` : ""}
                </option>
              ))}
            </select>
          </div>
        )}
        {version && (
          <p className="text-sm">
            {target} runs Splunk_SA_CIM {current ?? "(unknown)"} now; this installs {version} from the CIM library. Every run on {target} uses it from then on
            {(sandbox ? env.linked : linked).length ? `, including runs for ${(sandbox ? env.linked : linked).join(", ")} (linked)` : ""}. Runs wait until the install finishes. No production environment is touched. Recorded in the ledger.
          </p>
        )}
        {pkg && (
          <div className="grid gap-2 text-sm">
            <p className="flex items-start gap-1 font-semibold">
              <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" /> This package&apos;s code runs on the sandbox.
            </p>
            <span className="text-muted">SHA-256</span>
            <Hash sha={pkg.sha256} of={`Splunk_SA_CIM ${pkg.version}`} />
            <label className="flex items-start gap-2">
              <input type="checkbox" checked={matches} onChange={(e) => setMatches(e.target.checked)} className="mt-1 h-4 w-4 accent-[var(--focus)]" />
              <span>This SHA-256 matches the checksum Splunkbase publishes for Splunk_SA_CIM {pkg.version}.</span>
            </label>
          </div>
        )}
        {error && (
          <p role="alert" className="flex items-start gap-1 text-sm text-bad">
            <CircleX aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
            <ErrorText error={error} />
          </p>
        )}
      </Confirm>
    </span>
  );
}
