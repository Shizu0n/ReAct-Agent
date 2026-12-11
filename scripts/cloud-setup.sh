#!/usr/bin/env bash
# Bootstrap ReAct-Agent in a Claude Code cloud VM (Linux): Python + Node deps,
# local Postgres with pgvector and the app schema, and test-safe .env files.
# Idempotent: safe to re-run. Never writes real keys or remote database URLs.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
log() { echo "[cloud-setup] $*"; }

DB_NAME=react_agent_test
DB_USER=react_agent
DB_PASS=react_agent  # local-only throwaway credential
DB_URL="postgresql://${DB_USER}:${DB_PASS}@127.0.0.1:5432/${DB_NAME}"

# 1. Backend: same package set as CI (.github/workflows/ci.yml).
if [ ! -x .venv/bin/python ]; then
  log "creating .venv"
  python3 -m venv .venv
fi
log "installing backend dependencies"
.venv/bin/pip install -q --disable-pip-version-check -r requirements.txt pytest pytest-asyncio sympy numpy

# 2. Frontend.
log "installing frontend dependencies"
(cd frontend && npm ci --no-audit --no-fund --loglevel=error)

# 3. Local Postgres + pgvector. Tests do not need it; running the API locally does.
psql_admin() { su postgres -c "psql -v ON_ERROR_STOP=1 -tAq $*"; }
if command -v service >/dev/null && [ -x /usr/lib/postgresql/16/bin/postgres ]; then
  service postgresql start >/dev/null
  has_vector() { [ "$(psql_admin "-c \"select count(*) from pg_available_extensions where name='vector'\"")" = 1 ]; }
  if ! has_vector; then
    log "pgvector missing, installing postgresql-16-pgvector"
    { apt-get update -qq && apt-get install -y -qq --no-install-recommends postgresql-16-pgvector; } >/dev/null 2>&1 || true
  fi
  if has_vector; then PGVECTOR=yes; else PGVECTOR=no; fi
  log "pgvector available: $PGVECTOR"

  [ "$(psql_admin "-c \"select count(*) from pg_roles where rolname='${DB_USER}'\"")" = 1 ] \
    || psql_admin "-c \"create role ${DB_USER} login password '${DB_PASS}'\""
  [ "$(psql_admin "-c \"select count(*) from pg_database where datname='${DB_NAME}'\"")" = 1 ] \
    || psql_admin "-c \"create database ${DB_NAME} owner ${DB_USER}\""

  if [ "$PGVECTOR" = yes ]; then
    # Extension creation needs superuser; the rest of the schema is owned by the app role.
    psql_admin "-d ${DB_NAME} -c \"set client_min_messages=warning; create extension if not exists vector\""
    PGOPTIONS="-c client_min_messages=warning" PGPASSWORD="$DB_PASS" psql -v ON_ERROR_STOP=1 -q -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" \
      -f .planning/phases/01-foundation/migration.sql >/dev/null
    log "applied app schema (documents, document_chunks, traces, keepalive)"
  else
    log "WARNING: skipped app schema; RAG and trace endpoints will fail locally"
  fi
  SETUP_LANGGRAPH_SCHEMA=1
else
  log "WARNING: PostgreSQL 16 not found; skipping local database"
  SETUP_LANGGRAPH_SCHEMA=0
fi

# 4. .env files from the examples, local values only. Existing files are left alone.
if [ ! -f backend/.env ]; then
  log "writing backend/.env (no provider keys, local database)"
  sed -E \
    -e 's#^SUPABASE_POOLER_URL=.*#SUPABASE_POOLER_URL='"$DB_URL"'#' \
    -e 's#^SUPABASE_DIRECT_URL=.*#SUPABASE_DIRECT_URL='"$DB_URL"'#' \
    -e 's#^CRON_SECRET=.*#CRON_SECRET=local-test-cron-secret#' \
    -e 's#^SUPABASE_URL=.*#SUPABASE_URL=#' \
    -e 's#^(GEMINI_API_KEY|GROQ_API_KEY|TAVILY_API_KEY|SUPABASE_ANON_KEY)=.*#\1=#' \
    backend/.env.example > backend/.env
fi
[ -f frontend/.env.local ] || cp frontend/.env.example frontend/.env.local

# 5. LangGraph checkpoint/store tables.
if [ "$SETUP_LANGGRAPH_SCHEMA" = 1 ]; then
  # Explicit env wins over backend/.env, so a pre-existing .env can never redirect this.
  (cd backend && SUPABASE_DIRECT_URL="$DB_URL" ../.venv/bin/python scripts/setup_memory_schema.py >/dev/null) \
    && log "applied LangGraph memory schema" \
    || log "WARNING: LangGraph memory schema setup failed"
fi

log "done"
