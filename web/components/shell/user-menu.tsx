"use client";

import { ChevronDown, KeyRound, LifeBuoy, LogOut, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useId, useState } from "react";

import { Popover } from "@/components/shell/popover";
import { Badge } from "@/components/ui/badge";
import { postJson, type Me } from "@/lib/api";
import { chooseTheme, chosenTheme, THEMES, type Theme } from "@/lib/theme";

const ROW = "flex min-h-9 w-full items-center gap-2 rounded-md px-2 text-left text-sm hover:bg-surface-2";

/** Light, dark or system, or the platform default. A plain cookie, theme only. */
export function ThemeChoice({ platformDefault = "system" }: { platformDefault?: Theme }) {
  const id = useId();
  // Rendered only in the browser (the shell waits for /auth/me), so the cookie can be read here.
  const [choice, setChoice] = useState<Theme | "default">(() => chosenTheme() ?? "default");
  const label = THEMES.find((t) => t.value === platformDefault)?.label ?? "System";
  const options: { value: Theme | "default"; label: string }[] = [{ value: "default", label: `Platform default (${label})` }, ...THEMES];
  return (
    <fieldset className="grid gap-1 px-2 py-1">
      <legend className="text-[13px] font-semibold text-muted">Theme</legend>
      {options.map((o) => (
        <label key={o.value} htmlFor={`${id}-${o.value}`} className="flex min-h-7 items-center gap-2 text-sm">
          <input
            id={`${id}-${o.value}`}
            type="radio"
            name={`${id}-theme`}
            value={o.value}
            checked={choice === o.value}
            onChange={() => {
              setChoice(o.value);
              chooseTheme(o.value === "default" ? null : o.value, platformDefault);
            }}
            className="h-4 w-4 accent-[var(--focus)]"
          />
          {o.label}
        </label>
      ))}
    </fieldset>
  );
}

export function UserMenu({ me, platformTheme }: { me: Me; platformTheme: Theme }) {
  const router = useRouter();
  const name = me.user.display_name || me.user.username;
  const role = me.user.role === "admin" ? "Admin" : "Viewer";

  async function signOut(everywhere: boolean) {
    // The cookie is cleared either way; "everywhere" also ends every other session.
    if (everywhere) await postJson("/auth/sessions/revoke-all", {}).catch(() => undefined);
    await postJson("/auth/logout", {}).catch(() => undefined);
    router.replace("/login");
  }

  return (
    <Popover
      label={
        <>
          <span className="sr-only">Account: </span>
          <span className="max-w-40 truncate">{name}</span>
          <Badge variant={me.user.role === "admin" ? "running" : "default"}>{role}</Badge>
          <ChevronDown aria-hidden className="h-4 w-4 text-muted" />
        </>
      }
    >
      {(
        <div className="grid gap-1">
          <p className="px-2 pt-1 text-sm">
            Signed in as <span className="font-mono break-all">{me.user.username}</span> ({role})
          </p>
          <Link href="/me/security" className={ROW}>
            <ShieldCheck aria-hidden className="h-4 w-4" /> Account security (password, MFA, sessions)
          </Link>
          <Link href="/settings/api-tokens?mine=1" className={ROW}>
            <KeyRound aria-hidden className="h-4 w-4" /> API tokens
          </Link>
          <Link href="/settings/about" className={ROW}>
            <LifeBuoy aria-hidden className="h-4 w-4" /> Help and about
          </Link>
          <div className="border-t border-line pt-1">
            <ThemeChoice platformDefault={platformTheme} />
          </div>
          <div className="grid gap-1 border-t border-line pt-1">
            <button type="button" className={ROW} onClick={() => signOut(false)}>
              <LogOut aria-hidden className="h-4 w-4" /> Sign out
            </button>
            <button type="button" className={ROW} onClick={() => signOut(true)}>
              <LogOut aria-hidden className="h-4 w-4" /> Sign out everywhere
            </button>
          </div>
        </div>
      )}
    </Popover>
  );
}
