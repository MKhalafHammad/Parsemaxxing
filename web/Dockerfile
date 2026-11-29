# Parsemaxxing web UI: the Next.js standalone server. Non-root; no secrets at build time; the
# engine URL is a server-side runtime variable (ENGINE_URL), never exposed to the browser.
# Base image pinned by digest (R12); scripts/refresh_digests.py updates it for review.
FROM node:24-trixie-slim@sha256:4d00acb4bcc42c454c4eb801526f7ad7f772ea3bd4fd168c5cc2e384abcbb9d4 AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM node:24-trixie-slim@sha256:4d00acb4bcc42c454c4eb801526f7ad7f772ea3bd4fd168c5cc2e384abcbb9d4
LABEL org.opencontainers.image.licenses="LicenseRef-PolyForm-Shield-1.0.0"
# The server needs only node: drop npm, npx and corepack (and their bundled dependencies).
RUN rm -rf /usr/local/lib/node_modules /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack
# Debian security fixes newer than the pinned base (as the engine image).
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
# LICENSE, NOTICE and THIRD_PARTY_NOTICES.md come from the repo root (additional context "repo").
COPY --from=repo LICENSE NOTICE THIRD_PARTY_NOTICES.md ./
USER node
EXPOSE 3000
CMD ["node", "server.js"]
