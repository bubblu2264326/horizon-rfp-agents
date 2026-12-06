# syntax=docker/dockerfile:1
#
# Horizon web console (Next.js 16) as a standalone server.
# Pattern: https://nextjs.org/docs/app/api-reference/config/next-config-js/output (standalone)
# and the official with-docker example. Build context: ./web
#
# API_ORIGIN is a *build* argument: next.config.ts rewrites /api/* to it and Next resolves rewrites
# at build time. The default "http://api:8000" matches both the compose service and the Kubernetes
# Service name, so one image works in both.

ARG NODE_IMAGE=node:24.23.0-alpine3.24@sha256:da569d43a16b0fb87cfd57abdbf55e8bf7175a19683ebca4328bbddb68061a4c

# ---------------------------------------------------------------------------- deps
FROM ${NODE_IMAGE} AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci --no-audit --no-fund

# ---------------------------------------------------------------------------- build
FROM ${NODE_IMAGE} AS build
WORKDIR /app
ARG API_ORIGIN=http://api:8000
ENV API_ORIGIN=${API_ORIGIN} \
    NEXT_TELEMETRY_DISABLED=1 \
    NODE_ENV=production
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build \
 && rm -f .next/standalone/.env .next/standalone/.env.production

# ---------------------------------------------------------------------------- runtime
FROM ${NODE_IMAGE} AS runtime
ARG VERSION=dev
ARG REVISION=unknown
LABEL org.opencontainers.image.title="horizon-web" \
      org.opencontainers.image.description="Horizon RFP agents web console" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.licenses="Proprietary"

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000
WORKDIR /app

# Traced server + static assets; files are root-owned (read-only to the app user).
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
# The only path Next writes at runtime (image/ISR cache); mount a tmpfs/emptyDir here when the
# root filesystem is read-only.
RUN mkdir -p /app/.next/cache && chown 1000:1000 /app/.next/cache

# "node" user from the official image, numeric for Kubernetes runAsNonRoot.
USER 1000:1000
EXPOSE 3000

# /favicon.ico is outside the auth proxy's matcher (web/src/proxy.ts), so the probe needs no
# credentials whatever the console's auth settings are.
HEALTHCHECK --interval=15s --timeout=4s --start-period=20s --retries=3 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:3000/favicon.ico"]

CMD ["node", "server.js"]
