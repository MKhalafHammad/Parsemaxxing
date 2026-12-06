"use client";

import { CircleX, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { usePathname, useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { DeprecateDialog, LabDialog, LAB_LABEL, labMode } from "@/components/addons/dialogs";
import { FilesTab } from "@/components/addons/file-viewer";
import { LoadError, Loading, NotFound, useTitle } from "@/components/addons/page-states";
import { Hash, LegacyBadge, NotFiltered, Unavailable, VersionBadges } from "@/components/addons/parts";
import { useAddon } from "@/components/addons/use-addon";
import { useDownload } from "@/components/addons/use-download";
import { AdminOnly, useSession } from "@/components/auth/session";
import { Popover } from "@/components/shell/popover";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { api } from "@/lib/api";
import { addonHref, compareHref, day, focusH1, isIntegrityError, isMissingError, lineage, segment, short, since, VERSION_RE, versionHref, type AddonVersion, type VersionDetail } from "@/lib/addons";
import { absoluteTime, cn } from "@/lib/utils";

const TABS = ["overview", "files", "changelog"] as const;
type TabId = (typeof TABS)[number];
const TAB_LABEL: Record<TabId, string> = { overview: "Overview", files: "Files", changelog: "Changelog" };
const CHANGE_WORD: Record<string, string> = { added: "Added", removed: "Removed", changed: "Changed" };

export default function VersionPage() {
  const { app: rawApp, v: rawV } = useParams<{ app: string; v: string }>();
  const app = segment(rawApp);
  const v = segment(rawV);
  const { isAdmin } = useSession();
  const { state, error, reload } = useAddon(app);
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const dl = useDownload(app);
  const [detail, setDetail] = useState<VersionDetail | null>(null);
  const [broken, setBroken] = useState<"" | "failed" | "missing">("");
  const [dialog, setDialog] = useState<"" | "lab" | "deprecate">("");
  const [said, setSaid] = useState("");
  const tabRefs = useRef(new Map<TabId, HTMLButtonElement>());

  const entry = state?.versions.find((x) => x.version === v);
  const loadDetail = useCallback(() => {
    if (!VERSION_RE.test(v)) return;
    api<VersionDetail>(`/addons/${app}/versions/${v}`).then(setDetail, (e) => {
      if (isIntegrityError(e)) setBroken("failed");
      else if (isMissingError(e)) setBroken("missing");
    });
  }, [app, v]);
  useEffect(() => {
    if (entry && entry.integrity !== "missing") loadDetail();
  }, [entry, loadDetail]);
  const markFailed = useCallback(() => setBroken("failed"), []);
  useTitle(entry ? `${app} ${v}` : null);

  if (error === "not found" || (error && (error as { status?: number }).status === 404))
    return <NotFound title="Add-on not found" message={`No add-on named ${app} is registered.`} href="/addons" back="Open Add-ons" />;
  if (error) return <LoadError error={error} what={`Couldn't load ${app} ${v}.`} retry={() => void reload()} />;
  if (!state) return <Loading text={`Loading ${app} ${v}…`} />;
  if (!entry) return <NotFound title="Version not found" message={`${app} has no version ${v}.`} href={addonHref(app)} back={`Open ${app}`} />;

  const { versions, events, current, latest, summary } = state;
  const integrity: "" | "failed" | "missing" = broken || (dl.failed.includes(v) || entry.integrity === "failed" ? "failed" : entry.integrity === "missing" ? "missing" : "");
  const brokenWord = integrity === "failed" ? "Integrity failed" : integrity === "missing" ? "Package missing" : "";
  const mode = labMode(v, current);
  const { chain, children } = lineage(versions, v);
  const parent = entry.parent_version ?? versions.find((x) => x.version !== v && versions.indexOf(x) > versions.indexOf(entry))?.version ?? null;
  const tested = detail ? detail.packages?.some((p) => p.kind === "tested") : Boolean(entry.test_sha256);
  const fileParam = params.get("file");
  const tabParam = params.get("tab") as TabId | null;
  const tab: TabId = fileParam !== null ? "files" : tabParam && TABS.includes(tabParam) ? tabParam : "overview";
  const files = detail?.files ?? [];
  const selected = fileParam ?? (files.find((f) => f.path === "default/props.conf") ?? files[0])?.path ?? "";
  const got = entry.current ? since(events, current) : null;

  function setQuery(change: Record<string, string | null>) {
    const q = new URLSearchParams(params.toString());
    for (const [k, val] of Object.entries(change)) {
      if (val === null) q.delete(k);
      else q.set(k, val);
    }
    const s = q.toString();
    router.replace(`${pathname}${s ? `?${s}` : ""}`, { scroll: false });
  }
  const selectTab = (t: TabId) => setQuery({ tab: t === "overview" ? null : t, file: t === "files" ? (fileParam ?? null) : null });
  function onTabKey(e: React.KeyboardEvent, t: TabId) {
    const i = TABS.indexOf(t);
    const next = e.key === "ArrowRight" ? TABS[(i + 1) % TABS.length] : e.key === "ArrowLeft" ? TABS[(i + TABS.length - 1) % TABS.length] : e.key === "Home" ? TABS[0] : e.key === "End" ? TABS[TABS.length - 1] : null;
    if (!next) return;
    e.preventDefault();
    tabRefs.current.get(next)?.focus();
    if (!(next === "files" && brokenWord)) selectTab(next);
  }
  const done = (m: string) => {
    setSaid(m);
    void reload();
    loadDetail();
    focusH1();
  };
  const startDownload = () => void dl.start(v, "promoted", entry.sha256);

  return (
    <div className="grid gap-4">
      <div className="grid gap-2">
        <nav aria-label="Breadcrumb" className="text-[13px] text-muted">
          <Link href="/addons" className="underline underline-offset-2">
            Add-ons
          </Link>{" "}
          /{" "}
          <Link href={addonHref(app)} className="font-mono underline underline-offset-2">
            {app}
          </Link>{" "}
          / {v}
        </nav>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h1 className="text-xl font-semibold break-all">
            <span className="font-mono">{app}</span> {v}
          </h1>
          <VersionBadges v={entry} latest={latest} failed={integrity === "failed"} />
          {summary?.legacy_name && <LegacyBadge />}
          <NotFiltered />
        </div>
        <p className="text-sm text-muted">
          {entry.approved_by ? `Approved by ${entry.approved_by} on ${day(entry.created_at)}` : `Registered in v1 (approver not recorded) on ${day(entry.created_at)}`} · from run{" "}
          <Link href={`/runs/${entry.job_id}`} className="font-mono underline underline-offset-2">
            {entry.job_id}
          </Link>{" "}
          ·{" "}
          {entry.parent_version ? (
            <>
              patches{" "}
              <Link href={versionHref(app, entry.parent_version)} className="underline underline-offset-2">
                {entry.parent_version}
              </Link>
            </>
          ) : (
            "first version"
          )}
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <Unavailable reason={brokenWord}>
            <Button onClick={startDownload}>Download package</Button>
          </Unavailable>
          {mode ? (
            <AdminOnly>
              <Unavailable reason={brokenWord}>
                <Button variant="outline" onClick={() => setDialog("lab")}>
                  {LAB_LABEL[mode]}
                </Button>
              </Unavailable>
            </AdminOnly>
          ) : (
            <span className="text-sm font-medium">Runs on lab now</span>
          )}
          {parent && (
            <Unavailable reason={brokenWord}>
              <Button asChild variant="outline">
                <Link href={`${compareHref(app, parent, v)}&focus=from`}>Compare with…</Link>
              </Button>
            </Unavailable>
          )}
          <Popover label="More" buttonClassName="bubble" panelClassName="w-72">
            <ul className="grid gap-1">
              <li>
                <Unavailable reason="Planned (Phase 18)">
                  <button type="button" className="w-full rounded-md px-3 py-1.5 text-left text-sm">
                    Compare with installed…
                  </button>
                </Unavailable>
              </li>
              <li>
                <Unavailable reason={brokenWord || (tested ? "" : "Not stored (registered in v1)")}>
                  <button type="button" onClick={() => void dl.start(v, "tested", entry.test_sha256 ?? undefined)} className="w-full rounded-md px-3 py-1.5 text-left text-sm hover:bg-surface-2">
                    Download tested package
                  </button>
                </Unavailable>
              </li>
              <li>
                <button type="button" onClick={() => void dl.start(v, "sums")} className="w-full rounded-md px-3 py-1.5 text-left text-sm hover:bg-surface-2">
                  Download SHA256SUMS
                </button>
              </li>
              <li>
                <AdminOnly>
                  <button type="button" onClick={() => setDialog("deprecate")} className="w-full rounded-md px-3 py-1.5 text-left text-sm hover:bg-surface-2">
                    {entry.deprecated ? "Remove deprecation…" : "Deprecate…"}
                  </button>
                </AdminOnly>
              </li>
            </ul>
          </Popover>
        </div>
        <p className="text-[13px] text-muted">
          SHA-256 <span className="font-mono">{short(entry.sha256)}</span> (full value in Overview). Check after download: <code className="font-mono">sha256sum -c SHA256SUMS</code>. Downloads are recorded in the audit log with your name, the version and the hash.
        </p>
        <p role="status" className="text-sm text-good empty:hidden">
          {said || dl.status}
        </p>
        {dl.error && (
          <div role="alert" className="text-sm text-bad">
            <ErrorText error={dl.error} />
            <Button size="sm" variant="outline" className="ml-2" onClick={startDownload}>
              Try again
            </Button>
          </div>
        )}
      </div>

      {integrity === "failed" && (
        <div role="alert" className="flex items-start gap-2 rounded-xl border border-bad/50 bg-bad-bg p-3 text-sm">
          <CircleX aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-bad" />
          <p>
            <strong>The stored package for {v} failed its hash check.</strong> Its bytes no longer match the SHA-256 recorded when it was approved, so Parsemaxxing won&apos;t show, download or install it. An admin has been alerted.
            {isAdmin && (
              <>
                {" "}
                Admin:{" "}
                <Link href="/settings/security-health" className="underline underline-offset-2">
                  Open Security health
                </Link>
              </>
            )}
          </p>
        </div>
      )}
      {integrity === "missing" && (
        <div role="alert" className="flex items-start gap-2 rounded-xl border border-bad/50 bg-bad-bg p-3 text-sm">
          <CircleX aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-bad" />
          <p>
            <strong>The package for {v} isn&apos;t in the package store.</strong> The record is kept but the package was not found when moving from v1.{" "}
            {isAdmin ? (
              <>
                Restore the runs folder from a backup and run <code className="font-mono">parsemaxxing addons migrate-store</code>.
              </>
            ) : (
              "Ask an admin to restore it."
            )}
          </p>
        </div>
      )}
      {entry.deprecated && (
        <div role="status" className="flex items-start gap-2 rounded-xl border border-warn/50 bg-warn-bg p-3 text-sm">
          <TriangleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
          <p>
            <strong>{v} is deprecated.</strong> {entry.deprecated.reason} Deprecated by {entry.deprecated.by} on {day(entry.deprecated.at)}. You can still view, compare and download it; installing it needs a typed confirmation.
          </p>
        </div>
      )}
      {summary?.legacy_name && <p className="text-sm text-muted">This add-on keeps its v1 name {app}. Moving to the new prefix would make a new add-on at 1.0.0.</p>}

      <div role="tablist" aria-label={`${app} ${v}`} className="flex flex-wrap gap-1 border-b border-line">
        {TABS.map((t) => {
          const off = t === "files" && brokenWord;
          return (
            <button
              key={t}
              ref={(el) => void (el ? tabRefs.current.set(t, el) : tabRefs.current.delete(t))}
              type="button"
              role="tab"
              id={`tab-${t}`}
              aria-selected={tab === t}
              aria-controls={tab === t ? "version-tabpanel" : undefined}
              aria-disabled={off ? true : undefined}
              title={off ? brokenWord : undefined}
              tabIndex={tab === t ? 0 : -1}
              onKeyDown={(e) => onTabKey(e, t)}
              onClick={() => !off && selectTab(t)}
              className={cn("-mb-px flex min-h-9 items-center border-b-2 border-transparent px-3 text-sm text-muted hover:text-fg", tab === t && "border-focus font-semibold text-fg", off && "cursor-not-allowed opacity-50")}
            >
              {TAB_LABEL[t]}
              {off && <span className="sr-only">, {brokenWord}</span>}
            </button>
          );
        })}
      </div>
      <div id="version-tabpanel" role="tabpanel" aria-labelledby={`tab-${tab}`} className="min-w-0">
        {tab === "overview" && <Overview app={app} entry={entry} chain={chain} children_={children} current={current} since={got?.at ?? null} integrity={integrity} />}
        {tab === "files" &&
          (brokenWord ? (
            <p className="text-sm">Not shown: {integrity === "failed" ? "the package failed its hash check." : "the package isn't in the package store."}</p>
          ) : !detail ? (
            <p role="status" className="text-sm text-muted">
              Loading files of {app} {v}…
            </p>
          ) : (
            <FilesTab app={app} version={v} files={files} selected={selected} onSelect={(p) => setQuery({ file: p, tab: null })} onIntegrity={markFailed} onDownload={startDownload} />
          ))}
        {tab === "changelog" && <ChangelogTab app={app} entry={entry} parent={parent} />}
      </div>

      <LabDialog
        app={app}
        target={entry}
        current={current}
        versions={versions}
        open={dialog === "lab"}
        onClose={() => (setDialog(""), void reload())}
        onIntegrity={setBroken}
        onDone={done}
      />
      <DeprecateDialog app={app} target={entry} undo={Boolean(entry.deprecated)} open={dialog === "deprecate"} onClose={() => setDialog("")} onDone={done} />
    </div>
  );
}

function Overview({ app, entry, chain, children_, current, since: sinceAt, integrity }: { app: string; entry: AddonVersion; chain: string[]; children_: string[]; current: string | null; since: string | null; integrity: string }) {
  const regression =
    entry.regression === "ready"
      ? "Stored. Updates re-test against these masked samples."
      : entry.regression === "not_stored"
        ? `Not stored${entry.regression_reason ? `: ${entry.regression_reason}` : ""}. Updates will need fresh samples.`
        : "None (registered in v1)";
  return (
    <dl className="glass grid gap-x-6 gap-y-3 p-4 text-sm md:grid-cols-[max-content_1fr]">
      <dt className="text-muted">Package SHA-256</dt>
      <dd className="grid gap-1">
        <Hash sha={entry.sha256} of={`${app} ${entry.version} package`} />
        {!integrity && <span className="text-[13px] text-muted">{entry.integrity === "ok" ? "Verified on last read" : "Checked on every read"}</span>}
      </dd>
      <dt className="text-muted">Tested package SHA-256</dt>
      <dd className="grid gap-1">
        {entry.test_sha256 ? (
          <>
            <Hash sha={entry.test_sha256} of={`${app} ${entry.version} tested package`} />
            <span className="text-[13px] text-muted">
              The package that passed the sandbox checks under its test name (<code className="font-mono">__test_{entry.job_id}</code>).
            </span>
          </>
        ) : (
          "Not stored (registered in v1)"
        )}
      </dd>
      <dt className="text-muted">Approved</dt>
      <dd>{entry.approved_by ? `${entry.approved_by}, ${absoluteTime(new Date(entry.created_at))}` : "Registered in v1 (approver not recorded)"}</dd>
      <dt className="text-muted">Run</dt>
      <dd>
        <Link href={`/runs/${entry.job_id}`} className="font-mono underline underline-offset-2">
          {entry.job_id}
        </Link>
      </dd>
      <dt className="text-muted">Lineage</dt>
      <dd className="grid gap-1">
        <span>
          {chain.map((c, i) => (
            <span key={c}>
              {i > 0 && " → "}
              {c === entry.version ? (
                c
              ) : (
                <Link href={versionHref(app, c)} className="underline underline-offset-2">
                  {c}
                </Link>
              )}
            </span>
          ))}
        </span>
        <span>
          {children_.length ? (
            <>
              Patched by:{" "}
              {children_.map((c, i) => (
                <span key={c}>
                  {i > 0 && ", "}
                  <Link href={versionHref(app, c)} className="underline underline-offset-2">
                    {c}
                  </Link>
                </span>
              ))}
            </>
          ) : (
            "No later version patches it"
          )}
        </span>
      </dd>
      <dt className="text-muted">Masked regression set</dt>
      <dd>{regression}</dd>
      <dt className="text-muted">Runs on lab</dt>
      <dd>{entry.current ? `Yes${sinceAt ? `, since ${day(sinceAt)}` : ""}` : current ? `No (lab runs ${current})` : "No (nothing runs on lab)"}</dd>
      {entry.deprecated && (
        <>
          <dt className="text-muted">Deprecation</dt>
          <dd className="break-words">
            {entry.deprecated.reason} ({entry.deprecated.by}, {day(entry.deprecated.at)})
          </dd>
        </>
      )}
    </dl>
  );
}

function ChangelogTab({ app, entry, parent }: { app: string; entry: AddonVersion; parent: string | null }) {
  const c = entry.changelog;
  const compare = parent && (
    <Button asChild variant="outline" className="w-fit">
      <Link href={compareHref(app, parent, entry.version)}>Compare with {parent}</Link>
    </Button>
  );
  if (!c)
    return (
      <div className="glass grid gap-3 p-4 text-sm">
        <p>No changelog (registered in v1).</p>
        {compare}
      </div>
    );
  return (
    <div className="glass grid gap-3 p-4 text-sm">
      <p className="break-words">{c.summary === "first version" ? "First version." : (c.summary ?? "")}</p>
      {c.changes?.length ? (
        <Table>
          <caption className="sr-only">Changed settings in {entry.version}</caption>
          <THead>
            <Tr>
              <Th scope="col">File</Th>
              <Th scope="col">Stanza</Th>
              <Th scope="col">Setting</Th>
              <Th scope="col">Change</Th>
            </Tr>
          </THead>
          <TBody>
            {c.changes.map((r, i) => (
              <Tr key={i}>
                <Td className="font-mono text-[13px] break-all">{r.file}</Td>
                <Td className="font-mono text-[13px] break-all">{r.stanza}</Td>
                <Td className="font-mono text-[13px] break-all">{r.key}</Td>
                <Td>{CHANGE_WORD[r.change] ?? r.change}</Td>
              </Tr>
            ))}
          </TBody>
        </Table>
      ) : null}
      {c.truncated && <p className="text-muted">Only the first changes are listed. Compare the versions to see all of them.</p>}
      {compare}
    </div>
  );
}
