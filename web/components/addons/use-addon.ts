"use client";

import { useCallback, useEffect, useState } from "react";

import { api } from "@/lib/api";
import { APP_RE, newestFirst, type AddonSummary, type AddonVersion, type Versions } from "@/lib/addons";

export type AddonState = { summary: AddonSummary | null; versions: AddonVersion[]; events: Versions["events"]; current: string | null; latest: string | null };

/** One add-on: its list row (sourcetype, vendor, legacy name) and every version, newest first.
 * An app name that fails the engine's pattern is "not found" without a request. */
export function useAddon(app: string) {
  const valid = APP_RE.test(app);
  const [state, setState] = useState<AddonState | null>(null);
  const [error, setError] = useState<string | Error>(valid ? "" : "not found");
  const reload = useCallback(
    () =>
      Promise.all([api<Versions>(`/addons/${app}/versions`), api<AddonSummary>(`/addons/${app}`)]).then(([v, summary]) => {
        const versions = newestFirst(v.versions);
        setState({
          summary,
          versions,
          events: v.events,
          current: versions.find((x) => x.current)?.version ?? null,
          latest: versions[0]?.version ?? null,
        });
        setError("");
      }, setError),
    [app],
  );
  useEffect(() => {
    if (valid) void reload();
  }, [reload, valid]);
  return { state, error, reload, valid };
}
