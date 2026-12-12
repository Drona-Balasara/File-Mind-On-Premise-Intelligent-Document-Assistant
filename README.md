# File Mind

On-premise, AI-powered document assistant. Employees upload documents and ask questions in natural language. A Main Server splits the work into tasks, and Worker PCs on the local network run OCR, embeddings and a local LLM. No document leaves the LAN.

> Status: **v0.1.0 — scaffold.** See the [roadmap](#roadmap) and [CHANGELOG](CHANGELOG.md).

## Architecture

```
 Employee PC ─┐                         ┌─► Worker 1 ─┐
 (browser)    │   HTTPS    ┌─────────┐  │   Worker 2  │  Ollama (LLM + embeddings)
              ├──────────► │  Main   │ ◄┤   Worker 3  │  Tesseract (OCR)
 Admin PC  ───┘            │ Server  │  └─  Worker 4 ─┘  PyMuPDF / python-docx
 (browser)                 └────┬────┘   workers pull tasks over HTTP
                                │
                        Postgres + pgvector
               (users, documents, chunks, vectors,
                task queue, query history, audit log)
```

- **Main Server** (`server/`) runs FastAPI. It handles auth, documents and retrieval, and owns the task queue. It decides which worker gets which task: capability match, priority, load, and admin drain state.
- **Workers** (`worker/`) all run the same code. Each one advertises its capabilities (`EXTRACT`, `OCR`, `EMBED`, `GENERATE`, `SUMMARIZE`), claims matching tasks, and reports results. If a worker dies mid-task, the task is re-queued and finishes on another worker.
- **Web** (`web/`) is a single React app with two areas: `/app` for employees and `/admin` for administrators. The design is hand-drawn and Excalidraw-style.

## Repository layout

| Path | What |
|---|---|
| `server/` | Main Server: Python 3.12, FastAPI, managed with `uv` |
| `worker/` | Worker node agent: Python 3.12, managed with `uv` |
| `web/` | Employee and Admin UI: React, TypeScript, Vite |
| `deploy/` | `compose.yaml` for the server stack, plus deployment scripts |
| `docs/` | Architecture notes and setup guides |

## Development

Prerequisites: Python 3.12, [uv](https://docs.astral.sh/uv/), Node 24, and Docker.

```bash
# Database (Postgres 18 + pgvector)
cp deploy/.env.example deploy/.env      # then set POSTGRES_PASSWORD
docker compose -f deploy/compose.yaml up -d

# Server
cd server && uv sync
cp .env.example .env                    # then set the DB password and FILEMIND_JWT_SECRET
uv run alembic upgrade head
uv run python -m app.seed_admin admin@example.com   # prompts for a password (12+ chars)
uv run uvicorn app.main:app --reload
# -> http://127.0.0.1:8000/api/health, API docs at /docs

# Server tests use a separate, disposable database (its contents are wiped)
docker compose -f ../deploy/compose.yaml exec db createdb -U filemind filemind_test
FILEMIND_TEST_DATABASE_URL=postgresql+psycopg://filemind:<password>@127.0.0.1:5432/filemind_test uv run pytest

# Worker (one per PC; Windows or macOS)
# An admin registers the worker first: POST /api/admin/workers returns its token once.
# OCR needs Tesseract: the UB Mannheim installer on Windows, `brew install tesseract` on macOS.
# EMBED needs Ollama (ollama.com) running, with the model pulled: `ollama pull nomic-embed-text`.
# Every EMBED worker must serve the same embedding model.
cd worker && uv sync
cp .env.example .env                    # then set the server URL, token and capabilities
uv run python -m filemind_worker        # Ctrl+C once: finish the task; twice: stop now
uv run pytest

# Web
cd web && npm install && npm run dev
```

## Roadmap

| Version | Milestone |
|---|---|
| v0.1.0 | Scaffold: monorepo, CI, Postgres + pgvector compose |
| v0.2.0 | Server core: database, migrations, auth, roles, audit log |
| v0.3.0 | Distributed task queue: leases, retries, worker registration |
| v0.4.0 | Worker agent: claim loop, heartbeat metrics, text extraction |
| v0.5.0 | Ingestion: uploads, OCR fan-out, chunking |
| v0.6.0 | Embeddings and hybrid retrieval (pgvector + full-text) |
| v0.7.0 | Question answering with citations and streamed answers |
| v0.8.0 | Hand-drawn design system and Employee UI |
| v0.9.0 | Admin UI: live cluster map, workers, tasks, users, audit |
| v0.10.0 | Distributed extras: map-reduce summaries, load-aware scheduling |
| v1.0.0 | Hardening: TLS, rate limits, metrics, backups, end-to-end tests |
