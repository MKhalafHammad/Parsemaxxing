"use client";

import { Clock } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { api, ApiError, BACKGROUND, postJson, type Me, type SessionTimes } from "@/lib/api";
import { loginUrl } from "@/lib/next-path";
import { absoluteTime } from "@/lib/utils";

export const WARN_MS = 2 * 60_000; // WCAG 2.2.1: two minutes' warning before the idle timeout
const POLL_MS = 30_000;
const TICK_MS = 1_000;

const toLogin = () => window.location.assign(loginUrl(window.location.pathname + window.location.search, true));
// Only the engine saying "no session" ends it here; a network blip just waits for the next poll.
const endedBy = (e: unknown) => e instanceof ApiError && e.status === 401;

const ms = (s: string | null | undefined) => (s ? new Date(s).getTime() : NaN);

/** What the banner says now, or null. Pure, so the rule is easy to read and test. */
export function sessionNotice(t: SessionTimes, now: number): { kind: "idle" | "absolute"; at: number } | null {
  const idle = ms(t.idle_expires_at);
  const abs = ms(t.absolute_expires_at);
  // The absolute end can't be moved: say when it comes, once it is the nearer of the two.
  if (!Number.isNaN(abs) && abs - now <= WARN_MS && (Number.isNaN(idle) || abs <= idle)) return { kind: "absolute", at: abs };
  if (!Number.isNaN(idle) && idle - now <= WARN_MS) return { kind: "idle", at: idle };
  return null;
}

/** Polls GET /auth/me (not activity) and warns before the session ends; at the end, sign-in. */
export function IdleBanner({ initial }: { initial: SessionTimes }) {
  const [times, setTimes] = useState<SessionTimes>({ idle_expires_at: initial.idle_expires_at, absolute_expires_at: initial.absolute_expires_at });
  const [now, setNow] = useState(() => Date.now());
  const [error, setError] = useState<Error | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const check = () =>
      api<Me>("/auth/me", BACKGROUND).then(
        (m) => setTimes({ idle_expires_at: m.idle_expires_at, absolute_expires_at: m.absolute_expires_at }),
        (e) => endedBy(e) && toLogin(),
      );
    const poll = setInterval(check, POLL_MS);
    const tick = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => (clearInterval(poll), clearInterval(tick));
  }, []);

  const notice = sessionNotice(times, now);
  const ended = notice !== null && notice.at <= now;
  useEffect(() => {
    // Another tab may have kept the session alive: ask once more before leaving.
    if (!ended) return;
    api<Me>("/auth/me", BACKGROUND).then(
      (m) => {
        const next = { idle_expires_at: m.idle_expires_at, absolute_expires_at: m.absolute_expires_at };
        const still = sessionNotice(next, Date.now());
        if (still && still.at <= Date.now()) toLogin();
        else setTimes(next);
      },
      (e) => endedBy(e) && toLogin(),
    );
  }, [ended]);

  async function stay() {
    setBusy(true);
    setError(null);
    try {
      setTimes(await postJson<SessionTimes>("/auth/session/extend", {}));
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  }

  const minutes = notice ? Math.max(1, Math.ceil((notice.at - now) / 60_000)) : 0;
  const text = !notice
    ? ""
    : notice.kind === "absolute"
      ? `Your session ends at ${absoluteTime(new Date(notice.at))}. Save your work; you will need to sign in again.`
      : `You will be signed out in ${minutes} ${minutes === 1 ? "minute" : "minutes"} because you have been inactive.`;
  return (
    <>
      {/* Always in the page so the warning is announced when it appears (polite, no focus move). */}
      <div aria-live="polite" className="sr-only">
        {text}
      </div>
      {notice && (
        <div className="mx-3 mb-2 flex flex-wrap items-center gap-3 rounded-md border border-warn bg-warn-bg p-3 text-sm sm:mx-4" aria-label="Session" role="region">
          <Clock aria-hidden className="h-4 w-4 text-warn" />
          <span className="flex-1">{text}</span>
          {notice.kind === "idle" && (
            <Button size="sm" onClick={stay} disabled={busy}>
              Stay signed in
            </Button>
          )}
          {error && (
            <span role="alert" className="w-full text-bad">
              <ErrorText error={error} />
            </span>
          )}
        </div>
      )}
    </>
  );
}
