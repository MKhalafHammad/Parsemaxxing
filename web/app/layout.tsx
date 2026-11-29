import type { Metadata } from "next";
import { cookies } from "next/headers";
import { connection } from "next/server";

import { isTheme, THEME_COOKIE } from "@/lib/theme";

import "./globals.css";

export const metadata: Metadata = {
  title: "Parsemaxxing",
  description: "Raw sample logs in, a tested CIM-compliant Splunk add-on out.",
};

// Route groups: (auth) for sign-in, MFA and setup (minimal frame); (app) for the signed-in shell.
export default async function RootLayout({ children }: { children: React.ReactNode }) {
  await connection(); // render per request, so Next.js can attach this request's CSP nonce
  const theme = (await cookies()).get(THEME_COOKIE)?.value;
  return (
    // The shell may switch data-theme to the platform default after sign-in.
    <html lang="en" data-theme={isTheme(theme) && theme !== "system" ? theme : undefined} suppressHydrationWarning>
      <body className="min-h-screen font-sans antialiased">
        <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:rounded-md focus:bg-surface-solid focus:p-2">
          Skip to content
        </a>
        {children}
      </body>
    </html>
  );
}
