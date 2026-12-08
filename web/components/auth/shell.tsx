"use client";

import { ListChecks, Menu, OctagonX, TriangleAlert, X } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

import { notice, SessionContext } from "@/components/auth/session";
import { ContextSwitcher, useEnvironment } from "@/components/shell/context-switcher";
import { IdleBanner } from "@/components/shell/idle-banner";
import { MainNav } from "@/components/shell/nav";
import { NeedsYouBell, NeedsYouProvider, useNeedsYou } from "@/components/shell/needs-you";
import { GlobalSearch } from "@/components/shell/search";
import { UserMenu } from "@/components/shell/user-menu";
import { Button } from "@/components/ui/button";
import { ErrorText } from "@/components/ui/error-text";
import { api, ApiError, BACKGROUND, type Me, type SettingsView } from "@/lib/api";
import { loginUrl, stagePath } from "@/lib/next-path";
import { applyTheme, chosenTheme, isTheme, type Theme } from "@/lib/theme";
import { cn } from "@/lib/utils";

/** The (app) shell: nothing inside renders until the engine says who is signed in. */
export function Shell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<Error | null>(null);

  useEffect(() => {
    const here = window.location.pathname + window.location.search;
    api<Me>("/auth/me")
      .then((m) => {
        if (m.stage !== "full") router.replace(stagePath(m.stage, here));
        else setMe(m);
      })
      .catch((e: Error) => {
        if (e instanceof ApiError && e.status === 401) router.replace(loginUrl(here, true));
        else setError(e);
      });
  }, [router]);

  return (
    <SessionContext.Provider value={me}>
      {/* useSearchParams (context switcher) needs a Suspense boundary. */}
      <Suspense>
        {me ? (
          <NeedsYouProvider>
            <Frame me={me}>{children}</Frame>
          </NeedsYouProvider>
        ) : (
          <>
            <header className="glass-strong sticky top-0 z-30 border-x-0 border-t-0 px-4 py-3">
              <Link href="/" className="brand text-lg font-bold tracking-tight">
                Parsemaxxing
              </Link>
            </header>
            <main id="main" className="mx-auto max-w-[90rem] px-4 py-6 sm:px-6">
              {error ? (
                <div role="alert" className="glass p-4 text-sm text-bad">
                  <p className="font-semibold">Parsemaxxing isn&apos;t responding.</p>
                  <ErrorText error={error} />
                  <Button className="mt-3" size="sm" variant="outline" onClick={() => window.location.reload()}>
                    Try again
                  </Button>
                </div>
              ) : (
                <p aria-busy="true" className="text-sm text-muted">
                  Loading…
                </p>
              )}
            </main>
          </>
        )}
      </Suspense>
    </SessionContext.Provider>
  );
}

function Frame({ me, children }: { me: Me; children: React.ReactNode }) {
  const pathname = usePathname();
  const env = useEnvironment();
  const admin = me.user.role === "admin";
  const { data, killSwitch } = useNeedsYou();
  const search = useRef<HTMLInputElement>(null);
  const drawer = useRef<HTMLDialogElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null);
  const [collapsed, setCollapsed] = useState(false); // shortcut: per page load; a profile setting later
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [platformTheme, setPlatformTheme] = useState<Theme>("system");
  const [recoveryLeft] = useState(() => {
    const n = notice.recoveryLeft;
    notice.recoveryLeft = null;
    return n;
  });
  const first = useRef(true);

  // The platform's default theme applies until the person picks their own (user menu).
  useEffect(() => {
    api<SettingsView>("/settings/ui", BACKGROUND)
      .then((v) => {
        const t = v.fields.default_theme?.value;
        if (!isTheme(t)) return;
        setPlatformTheme(t);
        if (chosenTheme() === null) applyTheme(t);
      })
      .catch(() => undefined);
  }, []);

  // Client navigation: the title names the page and focus moves to its heading (WCAG 2.4.2, 2.4.3).
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      const h1 = document.querySelector<HTMLHeadingElement>("main h1");
      if (h1) document.title = `${h1.textContent} · Parsemaxxing`;
      if (first.current) {
        first.current = false;
        return;
      }
      if (h1) {
        h1.tabIndex = -1;
        h1.focus({ preventScroll: false });
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [pathname]);

  // Ctrl/Cmd K focuses search. No single-key shortcuts (WCAG 2.1.4).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        search.current?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    const d = drawer.current;
    if (!d) return;
    if (drawerOpen && !d.open) d.showModal();
    if (!drawerOpen && d.open) {
      d.close();
      menuButton.current?.focus();
    }
  }, [drawerOpen]);

  const setupLeft = admin && pathname !== "/" && !pathname.startsWith("/setup") && data?.items.some((i) => i.kind === "setup_incomplete");

  return (
    <>
      <header className="glass-strong sticky top-0 z-30 border-x-0 border-t-0">
        <div className="mx-auto flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2 sm:px-4">
          <button
            ref={menuButton}
            type="button"
            onClick={() => setDrawerOpen(true)}
            aria-label="Menu"
            aria-expanded={drawerOpen}
            className="inline-flex h-9 w-9 items-center justify-center rounded-full hover:bg-surface-2 lg:hidden"
          >
            <Menu aria-hidden className="h-5 w-5" />
          </button>
          <Link href="/" className="brand text-lg font-bold tracking-tight">
            Parsemaxxing
          </Link>
          <ContextSwitcher />
          <div className="order-last flex w-full justify-center md:order-none md:w-auto md:flex-1">
            <GlobalSearch ref={search} />
          </div>
          <div className="ml-auto flex items-center gap-1">
            <NeedsYouBell admin={admin} />
            <UserMenu me={me} platformTheme={platformTheme} />
          </div>
        </div>
        {/* The environment strip: colour plus the name and kind in the switcher, never colour alone. */}
        {env && <div aria-hidden className="h-1 bg-run" />}
        {/* In the sticky header, so the warning stays in view however far the page is scrolled. */}
        <IdleBanner initial={me} />
        {killSwitch && (
          <div role="status" className="flex flex-wrap items-center gap-2 border-t border-bad bg-bad-bg px-4 py-2 text-sm text-fg">
            <OctagonX aria-hidden className="h-4 w-4 shrink-0 text-bad" />
            <span>Model calls are stopped. Runs wait at their next model call; no data is lost.</span>
            <Link href="/settings/llm" className="underline underline-offset-2">
              Open LLM providers and agents
            </Link>
          </div>
        )}
      </header>

      <dialog
        ref={drawer}
        aria-label="Main menu"
        onClose={() => setDrawerOpen(false)}
        className="glass-strong m-0 h-dvh max-h-dvh w-72 max-w-[85vw] p-0 text-fg"
      >
        {drawerOpen && (
          <div className="flex h-full flex-col">
            <div className="flex items-center justify-between p-3">
              <span className="brand font-bold">Parsemaxxing</span>
              <button type="button" onClick={() => setDrawerOpen(false)} aria-label="Close menu" className="rounded-md p-1 text-muted hover:bg-surface-2">
                <X aria-hidden className="h-4 w-4" />
              </button>
            </div>
            <MainNav onNavigate={() => setDrawerOpen(false)} />
          </div>
        )}
      </dialog>

      <div className="flex">
        <aside className={cn("sticky top-14 hidden h-[calc(100dvh-3.5rem)] shrink-0 overflow-y-auto border-r border-line lg:block", collapsed ? "w-16" : "w-60")}>
          <MainNav collapsed={collapsed} onToggle={() => setCollapsed(!collapsed)} />
        </aside>
        <main id="main" className="mx-auto w-full max-w-[90rem] min-w-0 px-4 py-6 sm:px-6">
          {recoveryLeft !== null && (
            <div role="status" className="mb-4 flex flex-wrap items-center gap-2 rounded-md border border-warn bg-warn-bg p-3 text-sm">
              <TriangleAlert aria-hidden className="h-4 w-4 text-warn" />
              You used a recovery code. {recoveryLeft} {recoveryLeft === 1 ? "is" : "are"} left.
              <Link href="/me/security#recovery" className="underline underline-offset-2">
                Create new codes
              </Link>
            </div>
          )}
          {setupLeft && (
            <div className="mb-4 flex flex-wrap items-center gap-2 rounded-md border border-warn bg-warn-bg p-3 text-sm" role="region" aria-label="Setup">
              <ListChecks aria-hidden className="h-4 w-4 text-warn" />
              Setup isn&apos;t finished. Runs need a tested LLM provider and sandbox.
              <Link href="/setup/continue" className="underline underline-offset-2">
                Continue setup
              </Link>
            </div>
          )}
          {children}
        </main>
      </div>
    </>
  );
}
