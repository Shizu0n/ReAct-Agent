# ReAct-Agent

## Cloud sessions

In a Claude Code cloud session, `.claude/settings.json` runs `scripts/cloud-setup.sh` at start
(only when `CLAUDE_CODE_REMOTE=true`). It is idempotent; re-run it by hand after changing dependencies:

```bash
bash scripts/cloud-setup.sh
```

It installs backend deps into `.venv/` and frontend deps, starts PostgreSQL 16 with pgvector
(installs `postgresql-16-pgvector` from apt if missing), creates the local database `react_agent_test`
with the app and LangGraph schemas, and writes `backend/.env` and `frontend/.env.local` with no
provider keys and the local database URL. It never overwrites an existing `.env`.

Test (same as CI; no network, no Postgres needed):

```bash
cd backend && REACT_AGENT_SKIP_DOTENV=1 ../.venv/bin/python -m pytest -q
```

```bash
cd frontend && npm run lint && npm run build
```

Run the API against the local database (health, config, keepalive, runs work; `/run` needs a model key):

```bash
cd backend && ../.venv/bin/python run_local.py
```

Do not run `python -m evals.evaluate` here: it calls Gemini/Groq for real and spends free-tier quota.
`run_local.py` sets the selector event loop only on Windows; on Linux the default loop works with psycopg.
