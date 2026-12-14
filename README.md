# File Mind

On-premise, AI-powered document assistant. Employees upload documents and ask questions in natural language. A Main Server splits the work into tasks, and Worker PCs on the local network run OCR, embeddings and a local LLM. No document leaves the LAN.

> Status: **v1.0.0 — first stable release.** Employees sign in to a hand-drawn web app: upload documents and watch them being read, ask questions and read cited answers as they stream in, summarize a document on several PCs at once, browse their history, and sketch on a whiteboard per document. Admins get their own area: a live map of the cluster, a dashboard, workers, a task board, users, the chat model and the audit log. Workers extract, OCR, embed, answer and summarize on the LAN, and new work goes to the strongest idle PC. The server runs in Docker behind HTTPS, with backups, metrics, rate limits and setup guides. See [what works today](#what-works-today), the [roadmap](#roadmap) and the [CHANGELOG](CHANGELOG.md).

## Architecture

```
 Employee PC ─┐                         ┌─► Worker 1 ─┐
 (browser)    │   HTTPS    ┌─────────┐  │   Worker 2  │  Ollama (LLM + embeddings)
              ├──────────► │  Main   │ ◄┤   Worker 3  │  Tesseract (OCR)
 Admin PC  ───┘            │ Server  │  └─  Worker 4 ─┘  pypdfium2 / python-docx
 (browser)                 └────┬────┘   workers pull tasks over HTTP
                                │
                        Postgres + pgvector
               (users, documents, chunks, vectors,
                task queue, query history, audit log)
```

- **Main Server** (`server/`) runs FastAPI. It handles auth, documents and retrieval, and owns the task queue. It decides which worker gets which task: capability match, priority, load, and admin drain state.
- **Workers** (`worker/`) all run the same code. Each one advertises its capabilities (`EXTRACT`, `OCR`, `EMBED`, `GENERATE`, `SUMMARIZE`), claims matching tasks, and reports results. If a worker dies mid-task, the task is re-queued and finishes on another worker.
- **Web** (`web/`) is a single React app with two areas: `/app` for employees and `/admin` for administrators. The design is hand-drawn and Excalidraw-style.

Drawn out, with how a document, a question and a summary flow: [docs/architecture](docs/architecture/README.md).

## What works today

| Area | What you can do | Since |
|---|---|---|
| Auth | Log in with email and password. Access tokens last 15 minutes, and refresh cookies rotate on every use with reuse detection. Failed logins are throttled. Roles: admin and employee. | v0.2.0 |
| Audit | Every admin action, login and upload goes to an append-only audit log. | v0.2.0 |
| Task queue | A Postgres-backed queue with leases, retries, priorities and dead tasks an admin can retry. A crashed worker's task moves to another worker. | v0.3.0 |
| Workers | Register a worker and get a token. Workers send heartbeats with CPU, RAM and GPU metrics. An admin can set a worker to drain or disable it. | v0.3.0 |
| Extraction | Workers read PDF, DOCX, text, Markdown, CSV and images. | v0.4.0 |
| Ingestion | Upload documents (deduplicated per user). Each scanned page is OCRed as its own task, so several PCs share one scan. Text is chunked with page ranges. | v0.5.0 |
| Search | Workers embed chunks with Ollama (`nomic-embed-text`). `POST /api/search` combines meaning search (pgvector) and keyword search, and only searches your own documents. | v0.6.0 |
| Questions | `POST /api/queries` answers a question from your documents with a local LLM (default `qwen3.5:4b`), citing sources as [1], [2]. The answer streams back as Server-Sent Events. `GET /api/queries` is your question history. | v0.7.0 |
| Web app | A hand-drawn web app for employees: sign in, upload with progress, document status, delete, ask with streamed answers and clickable citations, stop an answer (the worker stops too), history. Keyboard shortcuts 1 to 3, light and dark mode, borders that draw themselves in. | v0.8.0 |
| Boards | Each document has an Excalidraw whiteboard, saved as you draw. *Sketch this answer* puts a question and its answer on the board as a note. A second tab or PC can never silently overwrite a board. | v0.8.0 |
| Admin area | A dashboard (the cluster in one sentence, tasks finished per hour, the queue, the work each worker did) and a live hand-drawn map of the server and its workers. Workers: state, metrics and models; drain, disable or give a new token. A task board with retry. Users: add, change role, turn off, set a new password (both sign the user out at once). The audit log with filters. Keys 1 to 7 switch tools. | v0.9.0 |
| Models | An admin chooses the chat model the workers answer with, from the models the online workers have. Workers report their Ollama models, and a worker only gets tasks whose model it has. The embedding model stays `FILEMIND_EMBEDDING_MODEL` in the server's `.env`. | v0.9.0 |
| Summaries | Summarize a document from the library. It is cut into parts of up to 12,000 characters that several PCs summarize at once, then combined into one sentence on what it is and at most 6 key points. One hand-drawn box per part fills in as the workers finish. | v0.10.0 |
| Scheduling | A new task waits up to 3 s for an idle PC with clearly more room for it (free VRAM for model work, idle CPU cores otherwise), unless more tasks wait than there are such PCs. `scripts/demo_lease_recovery.py` kills a worker mid-task and shows another finishing it. | v0.10.0 |
| Deploy | The server runs in Docker: Postgres, the API, and Caddy serving everything over HTTPS with its own certificate authority. Workers trust it from one file. Guides for the server, the workers and day-to-day operations. | v1.0.0 |
| Backups | One command backs up the database, the uploaded files and the certificate authority, while the server runs; another restores them, and refuses a damaged backup. | v1.0.0 |
| Operations | A request id in every response and log line, JSON logs, Prometheus metrics at `/metrics`, and per-user limits on questions, searches, uploads and summaries. | v1.0.0 |
| Tests | An end-to-end browser test signs in, uploads, asks and summarizes against the real server and worker. CI runs it, builds both Docker images and tests backup and restore. | v1.0.0 |

The API docs are at `http://127.0.0.1:8000/docs` while the server runs.

## Repository layout

| Path | What |
|---|---|
| `server/` | Main Server: Python 3.12, FastAPI, managed with `uv` |
| `worker/` | Worker node agent: Python 3.12, managed with `uv` |
| `web/` | Employee and Admin UI: React, TypeScript, Vite |
| `deploy/` | `compose.yaml` for the server stack (Postgres, API, Caddy with HTTPS), the `Caddyfile` and `backup.sh` |
| `docs/` | Setup guides and architecture diagrams |
| `scripts/` | The end-to-end test, the backup test, the lease-recovery demo and an LLM benchmark |

## Install

- [Server](docs/setup/server.md): Docker on Windows, macOS or Linux, served over HTTPS by Caddy.
- [Workers](docs/setup/worker.md): Windows or macOS, with Ollama and Tesseract.
- [Operations](docs/setup/operations.md): backups, restore, upgrades, logs, metrics and limits.

## Development

Prerequisites: Python 3.12, [uv](https://docs.astral.sh/uv/), Node 24, and Docker.

```bash
# Database (Postgres 18 + pgvector)
cp deploy/.env.example deploy/.env      # then set POSTGRES_PASSWORD
docker compose -f deploy/compose.yaml up -d db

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
# An admin registers the worker first, on the Workers page (or POST /api/admin/workers),
# which shows its token once.
# OCR needs Tesseract: the UB Mannheim installer on Windows, `brew install tesseract` on macOS.
# EMBED needs Ollama (ollama.com) running, with the model pulled: `ollama pull nomic-embed-text`.
# Every EMBED worker must serve the same embedding model.
# GENERATE and SUMMARIZE need a chat model: `ollama pull qwen3.5:4b`. Each PC uses its own
# (FILEMIND_WORKER_GENERATION_MODEL) unless an admin picks one for all on the Models page.
# Setting OLLAMA_KV_CACHE_TYPE=q8_0 for Ollama saves VRAM at no cost in speed
# (docs/benchmarks/llama-cpp-vs-ollama.md).
cd worker && uv sync
cp .env.example .env                    # then set the server URL, token and capabilities
uv run python -m filemind_worker        # Ctrl+C once: finish the task; twice: stop now
uv run pytest
# Lease-recovery demo: stop the other workers first. It registers demo-a and demo-b.
uv run python ../scripts/demo_lease_recovery.py --admin admin@example.com

# Web (http://localhost:5173; it forwards /api to the server on port 8000)
cd web && npm install && npm run dev
npm run lint && npm test && npm run build
```

## Roadmap

| Version | Milestone | Status |
|---|---|---|
| v0.1.0 | Scaffold: monorepo, CI, Postgres + pgvector compose | ✅ Done |
| v0.2.0 | Server core: database, migrations, auth, roles, audit log | ✅ Done |
| v0.3.0 | Distributed task queue: leases, retries, worker registration | ✅ Done |
| v0.4.0 | Worker agent: claim loop, heartbeat metrics, text extraction | ✅ Done |
| v0.5.0 | Ingestion: uploads, OCR fan-out, chunking | ✅ Done |
| v0.6.0 | Embeddings and hybrid retrieval (pgvector + full-text) | ✅ Done |
| v0.7.0 | Question answering with citations and streamed answers | ✅ Done |
| v0.8.0 | Hand-drawn design system and Employee UI | ✅ Done |
| v0.9.0 | Admin UI: live cluster map, workers, tasks, users, audit | ✅ Done |
| v0.10.0 | Distributed extras: map-reduce summaries, load-aware scheduling | ✅ Done |
| v1.0.0 | Hardening: TLS, rate limits, metrics, backups, end-to-end tests, docs | ✅ Done |

Each finished milestone has a git tag (`v0.X.0`) and a CHANGELOG entry.

## Credits and licenses

File Mind's look borrows the hand-drawn style of [Excalidraw](https://excalidraw.com). The name and logo are File Mind's own. These open-source projects make it possible, and their licenses ship with the web app under `/licenses/`:

| Project | Used for | License |
|---|---|---|
| [Excalidraw](https://github.com/excalidraw/excalidraw) (`@excalidraw/excalidraw`) | The per-document whiteboards | MIT |
| [rough.js](https://github.com/rough-stuff/rough) | The hand-drawn borders of every panel and control | MIT |
| [Excalifont](https://github.com/excalidraw/excalidraw) | Headings and controls. © 2024 Excalidraw, designed by Ján Filípek / DizajnDesign, based on Virgil | SIL OFL 1.1 |
| [Nunito](https://github.com/googlefonts/nunito) | Body text. © 2014 The Nunito Project Authors | SIL OFL 1.1 |
| The other fonts that come with Excalidraw: Virgil, Lilita One, Assistant, Cascadia Code, Xiaolai SC, Liberation Sans, Comic Shanns | The boards' font choices, and Chinese, Japanese and Korean text | SIL OFL 1.1, MIT and the Liberation license; see `/licenses/Excalidraw-fonts.txt` |
