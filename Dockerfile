# syntax=docker/dockerfile:1
#
# Horizon RFP agents: one Python image, three roles selected by the command.
#   api      : horizon api --host 0.0.0.0 --port 8000      (default CMD)
#   worker   : horizon worker --concurrency N              (health/metrics on :9100)
#   migrate  : horizon migrate                             (one-shot job)
#
# Pattern follows the uv Docker guide (https://docs.astral.sh/uv/guides/integration/docker/):
# dependencies in their own cached layer, project layer on top, only the venv copied to runtime.
# Base images are pinned by tag *and* digest; Dependabot/Renovate bump both together.

ARG PYTHON_IMAGE=python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af

FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------------------- builder
FROM ${PYTHON_IMAGE} AS builder
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_NO_DEV=1 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app

# 1) Third-party dependencies only: this layer changes when uv.lock changes, not on every commit.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-dev

# 2) The project itself. Installed editable on purpose: config.py resolves data/, runs/ and .cache/
#    relative to the source tree (ROOT = parents[2]), so the package must run from /app/src.
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

# ---------------------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE} AS runtime

ARG VERSION=dev
ARG REVISION=unknown
LABEL org.opencontainers.image.title="horizon-rfp-agents" \
      org.opencontainers.image.description="Horizon RFP agents: API, worker and migrations" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.licenses="Proprietary"

# Fixed numeric UID/GID so Kubernetes runAsNonRoot/runAsUser can verify it.
RUN groupadd --system --gid 10001 horizon \
 && useradd --system --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin horizon

WORKDIR /app
# Code and data are root-owned and read-only to the app user; only runs/ and .cache/ are writable.
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/src /app/src
COPY --from=builder /app/pyproject.toml /app/pyproject.toml
COPY data /app/data
# Recorded model responses: replay mode (CI eval, load tests, demos) runs the whole graph for $0.
COPY --chown=10001:10001 .cache/llm_cache.sqlite /app/.cache/llm_cache.sqlite
COPY deploy/docker/healthcheck.py /usr/local/bin/healthcheck
RUN mkdir -p /app/runs \
 && chown 10001:10001 /app/runs /app/.cache \
 && chmod 0755 /usr/local/bin/healthcheck

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LOG_FORMAT=json \
    HEALTHCHECK_PORT=8000

USER 10001:10001
EXPOSE 8000 9100

# Liveness of whichever role runs: api on :8000, worker on :9100 (set HEALTHCHECK_PORT=9100).
HEALTHCHECK --interval=15s --timeout=4s --start-period=20s --retries=3 CMD ["healthcheck"]

ENTRYPOINT ["horizon"]
CMD ["api", "--host", "0.0.0.0", "--port", "8000"]
