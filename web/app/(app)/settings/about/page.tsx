"use client";

import { useEffect, useState } from "react";

import { SettingsHeader } from "@/components/settings/page-header";
import { ErrorText } from "@/components/ui/error-text";
import { api, type About } from "@/lib/api";

export default function AboutPage() {
  const [about, setAbout] = useState<About | null>(null);
  const [error, setError] = useState<string | Error>("");
  useEffect(() => {
    api<About>("/about").then(setAbout, setError);
  }, []);
  const row = "grid gap-1 border-b border-line py-2 sm:grid-cols-[14rem_minmax(0,1fr)]";
  return (
    <div className="grid gap-6">
      <SettingsHeader title="About" description="Agents propose · code acts · Splunk judges · you approve." />
      {error && (
        <p role="alert" className="text-sm text-bad">
          <ErrorText error={error} />
        </p>
      )}
      {!about && !error && (
        <p aria-busy="true" className="text-sm text-muted">
          Loading…
        </p>
      )}
      {about && (
        <section aria-labelledby="about-title" className="glass p-4">
          <h2 id="about-title" className="sr-only">
            This installation
          </h2>
          <dl className="text-sm">
            <div className={row}>
              <dt className="text-muted">Version</dt>
              <dd className="font-mono break-all">{about.version}</dd>
            </div>
            <div className={row}>
              <dt className="text-muted">Commit</dt>
              <dd className="font-mono break-all">{about.commit || "Not recorded"}</dd>
            </div>
            <div className={row}>
              <dt className="text-muted">Database migrations</dt>
              <dd>
                {about.migrations.applied.length} applied
                {about.migrations.pending.length > 0 ? (
                  <span className="text-warn">
                    {" "}
                    · {about.migrations.pending.length} pending: <span className="font-mono break-all">{about.migrations.pending.join(", ")}</span>
                  </span>
                ) : (
                  ", none pending"
                )}
              </dd>
            </div>
            <div className={row}>
              <dt className="text-muted">Licence</dt>
              <dd className="break-words">{about.licence}</dd>
            </div>
            <div className={row}>
              <dt className="text-muted">Third-party notices</dt>
              <dd className="font-mono break-all">{about.third_party_notices}</dd>
            </div>
            <div className={row}>
              <dt className="text-muted">Supported Splunk Enterprise</dt>
              <dd>{about.splunk_supported}</dd>
            </div>
            <div className={row}>
              <dt className="text-muted">Help</dt>
              <dd>The setup guide and design are in the docs folder of the repository (docs/setup.md, docs/design.md).</dd>
            </div>
          </dl>
        </section>
      )}
    </div>
  );
}
