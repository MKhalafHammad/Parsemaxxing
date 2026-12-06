"use client";

import { useState } from "react";

import { download, isIntegrityError } from "@/lib/addons";

/** Downloads with a status line; a 409 integrity failure, or received bytes whose SHA-256 differs
 * from the recorded one (`sha`), marks the version failed (the caller shows that state). */
export function useDownload(app: string) {
  const [status, setStatus] = useState("");
  const [error, setError] = useState<string | Error>("");
  const [failed, setFailed] = useState<string[]>([]);
  async function start(version: string, kind: "promoted" | "tested" | "sums", sha?: string) {
    const name = kind === "sums" ? "SHA256SUMS" : `${app}-${version}${kind === "tested" ? "-tested" : ""}.tgz`;
    const path = kind === "sums" ? `/addons/${app}/versions/${version}/sha256sums` : `/addons/${app}/versions/${version}/download?package=${kind}`;
    setError("");
    setStatus(`Downloading ${name}`);
    try {
      await download(path, name, kind === "sums" ? null : sha);
    } catch (e) {
      setStatus("");
      if (isIntegrityError(e)) setFailed((f) => [...f, version]);
      else setError(e as Error);
    }
  }
  return { start, status, error, failed };
}
