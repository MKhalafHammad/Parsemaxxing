import type { NextConfig } from "next";

// Security headers on every page (threat model T8.x). The Content-Security-Policy, with a
// per-request script nonce, and the Host allowlist are set in proxy.ts.
const config: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  // The v1 registry became Add-ons (Phase 17b): 308, the query string kept.
  async redirects() {
    return [{ source: "/tas", destination: "/addons", permanent: true }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
          { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
        ],
      },
    ];
  },
};

export default config;
