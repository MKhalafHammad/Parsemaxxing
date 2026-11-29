// Theme only (never anything about the session): the person's choice is a plain cookie so the
// server can render <html data-theme> without a flash; with no choice the platform default
// (`ui.default_theme`) applies, and "system" follows prefers-color-scheme.
export type Theme = "system" | "light" | "dark";
export const THEME_COOKIE = "pmx_theme";
export const THEMES: { value: Theme; label: string }[] = [
  { value: "system", label: "System" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
];

export const isTheme = (v: unknown): v is Theme => v === "system" || v === "light" || v === "dark";

/** The person's own choice, or null when they never picked one. */
export function chosenTheme(): Theme | null {
  const m = document.cookie.match(new RegExp(`(?:^|; )${THEME_COOKIE}=([a-z]+)`));
  return m && isTheme(m[1]) ? m[1] : null;
}

/** Show `theme` now ("system" removes the attribute, so the system preference decides). */
export function applyTheme(theme: Theme) {
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
}

/** Save the person's choice (null: back to the platform default) and show it. */
export function chooseTheme(theme: Theme | null, platformDefault: Theme) {
  document.cookie = theme
    ? `${THEME_COOKIE}=${theme}; Path=/; Max-Age=31536000; SameSite=Lax; Secure`
    : `${THEME_COOKIE}=; Path=/; Max-Age=0; SameSite=Lax; Secure`;
  applyTheme(theme ?? platformDefault);
}
