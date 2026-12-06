#!/usr/bin/env bash
# Runs once, on an empty data directory (docker-entrypoint-initdb.d). Creates:
#   - role/db "horizon"  : application data (runs, knowledge base); pgvector enabled
#   - role/db "litellm"  : LiteLLM gateway spend logs, virtual keys, budgets
# Extensions are created here, as superuser, because pgvector is not a "trusted" extension and the
# app role must not be a superuser. `horizon migrate` then owns the schema.
set -euo pipefail

: "${HORIZON_DB_PASSWORD:?HORIZON_DB_PASSWORD must be set}"
: "${LITELLM_DB_PASSWORD:?LITELLM_DB_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v horizon_pw="$HORIZON_DB_PASSWORD" -v litellm_pw="$LITELLM_DB_PASSWORD" <<'SQL'
CREATE ROLE horizon LOGIN PASSWORD :'horizon_pw';
CREATE ROLE litellm LOGIN PASSWORD :'litellm_pw';
CREATE DATABASE horizon OWNER horizon;
CREATE DATABASE litellm OWNER litellm;
REVOKE ALL ON DATABASE horizon FROM PUBLIC;
REVOKE ALL ON DATABASE litellm FROM PUBLIC;
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname horizon <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
SQL
