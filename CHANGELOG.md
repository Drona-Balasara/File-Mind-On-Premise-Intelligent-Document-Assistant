# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.6.0] - 2026-12-12

### Added
- Migration 0004. Chunks gain:
  - an `embedding vector(768)` column with an HNSW cosine index
  - `embedding_model`, the name of the model that made the vector
  - a generated English `tsvector` column with a GIN index
- Embeddings in the ingestion pipeline:
  - Chunking queues one EMBED task per 32 chunks (`FILEMIND_EMBED_BATCH_SIZE`), so several workers embed one document at once.
  - A document is `ready`, and keyword-searchable, as soon as it is chunked. Embeddings fill in afterwards.
  - Bad or failed batches are noted on the document.
  - At startup the server queues EMBED for chunks that lack a vector from the configured model: documents from before 0.6, failed batches, or a model change.
- Search: `POST /api/search` (`query`, `top_k` up to 20).
  - Hybrid retrieval: pgvector cosine search plus English full-text search (stemmed, any word), fused with reciprocal rank fusion (k = 60).
  - The question is embedded by a worker as a priority-0 task.
  - Search falls back to keywords when no EMBED worker is online, or when none answers within `FILEMIND_QUERY_EMBED_TIMEOUT_SECONDS` (default 5).
  - Each hit carries the file name, page range, text, score, and its semantic and keyword ranks.
- Worker EMBED capability through a local Ollama (`FILEMIND_WORKER_OLLAMA_URL`; model `nomic-embed-text` with its `search_document:` / `search_query:` prefixes).
  - At startup the worker checks that Ollama is up and has the model, and names the `ollama pull` that fixes it.
  - It then loads the model and keeps it loaded.
- `GET /api/worker/tasks/{id}/chunks`: the holder of an EMBED task reads the text of its chunks.
- The worker's idle poll interval drops from 2 s to 1 s.

### Security
- Both searches filter on the asking user's ready documents inside the SQL. HNSW iterative scans stop that filter from starving the vector results.
- EMBED payloads carry chunk ids, not text. After a search, the question text and its vector are removed from the task, including when a worker answers after the search gave up.

### Verified
- End to end with 2 real workers and Ollama on the RTX 3050 PC. Three documents were embedded by both workers. Four questions ran in hybrid mode, each with the right document first. "how much holiday do I get" found the HR handbook by meaning alone.

## [0.5.0] - 2026-12-12

### Added
- Migration 0003: `documents`, `pages` and `chunks` tables, and `tasks.document_id`.
- Document API under `/api/documents`:
  - upload, list, view and delete
  - uploads checked by content (PDF, DOCX, text, Markdown, CSV, PNG, JPEG, TIFF) and size (`FILEMIND_MAX_UPLOAD_MB`, default 50)
  - the same file uploaded twice by one user returns the existing document
  - users see only their own documents; other ids return 404
  - deleting removes pages, chunks and tasks, and the stored file once nothing references it
- Ingestion pipeline, driven by queue finish hooks:
  - EXTRACT stores the pages, and queues one OCR task per scanned page, so a scan is read by several workers at once.
  - Once nothing is outstanding, the text is chunked (600 words with an 80-word overlap, tagged with page ranges) and the document becomes `ready`.
  - Failed OCR pages are noted on the document, which still becomes ready. An unreadable file fails it.
  - An admin retry of a dead task reopens its document.
- Worker OCR capability with Tesseract:
  - renders PDF pages at 300 DPI
  - reads PNG, JPEG and multi-page TIFF, applying EXIF rotation
  - checks Tesseract and its language data at startup
- A worker reuses the last downloaded file, so the OCR tasks of one scan download it once.
- CI installs Tesseract for the worker OCR tests.

### Security
- Task results no longer carry document text once it is stored. Admins listing tasks cannot read employees' documents.
- OCR caps rendered pages at 40 MP and refuses oversized TIFF frames.

### Verified
- End to end on one PC with 2 real workers: a scanned 3-page PDF, a phone-style PNG and a Markdown file all became `ready`. The OCR text was correct, and the 7 tasks were split 4 and 3 between the workers.

## [0.4.0] - 2026-12-12

### Added
- Worker agent: `uv run python -m filemind_worker`, configured with `FILEMIND_WORKER_*` variables or `worker/.env`.
  - Claim loop that runs one task at a time and polls when the queue is empty.
  - Heartbeat thread that reports capabilities, the running task id (which keeps its lease) and machine metrics: CPU, RAM and, through NVML, NVIDIA VRAM and utilisation. AMD, Intel and Mac machines report CPU and RAM only.
  - Graceful shutdown: Ctrl+C once finishes the current task and keeps heartbeating meanwhile; twice gives the task back to the queue.
  - Waits for the server at startup, and stops if the server rejects its token.
- Capability registry: handlers register with `@capability("NAME")`. A worker will not advertise a capability it has no handler for. `PermanentError` marks a task dead without retries.
- EXTRACT capability, which returns text page by page:
  - PDF through pypdfium2, chosen over PyMuPDF for its permissive licence
  - DOCX, including tables
  - text and Markdown, in UTF-8, UTF-16 or cp1252
  - Pages with almost no text are flagged `needs_ocr` for the OCR fan-out in v0.5.
- Server: a content-addressed file store under `FILEMIND_STORAGE_DIR`, and `GET /api/worker/tasks/{id}/file`, which serves a task's file only to the worker holding the task.

### Verified
- End to end on one PC: a real server and worker over HTTP extracted a PDF (with a blank page flagged for OCR) and a text file, dead-lettered an `.exe`, and reported the RTX 3050 through NVML.

## [0.3.0] - 2026-12-12

### Added
- Migration 0002: `workers` and `tasks` tables. The task queue lives in Postgres; there is no broker.
- Task queue service (`app/queue.py`):
  - Workers claim tasks with `SELECT ... FOR UPDATE SKIP LOCKED`, so no task is handed out twice.
  - The lowest priority number runs first: questions (0) before bulk ingestion (10), oldest first within a priority.
  - Each claim leases the task for `FILEMIND_TASK_LEASE_SECONDS` (default 60), and heartbeats extend it.
  - An expired lease puts the task back in the queue. After `max_attempts` (default 3), or a failure marked not retryable, the task is dead.
- Worker API under `/api/worker`, authenticated with per-worker bearer tokens stored as hashes:
  - `heartbeat`, which takes capabilities, metrics and the ids of running tasks
  - `tasks/claim`, `tasks/{id}/complete` and `tasks/{id}/fail`
  - Reporting on a task the worker no longer holds returns 409.
  - Request bodies are capped at 8 MiB.
- Admin API (all actions audited):
  - register workers (the `fmw_` token is shown once)
  - drain, disable or re-enable a worker; disabling also requeues its running tasks
  - rotate a worker's token
  - list tasks by status
  - retry dead tasks
- Tests:
  - 4 concurrent workers claiming 200 tasks, with none claimed twice
  - a crashed worker's task finished by another worker
  - drain, disable and token rotation

### Changed
- A heartbeat extends only the leases of the tasks it lists. A task the worker lost track of expires and is requeued.

## [0.2.0] - 2026-12-12

### Added
- Server settings from `FILEMIND_*` environment variables, with `server/.env.example`.
- Postgres access through SQLAlchemy 2 and psycopg 3, plus Alembic migrations in `server/migrations`. The first migration creates `users`, `refresh_tokens` and `audit_log`, and enables pgvector.
- Append-only audit log: a database trigger rejects UPDATE and DELETE. Logins, failed logins, logouts, refresh-token reuse and user creation are recorded.
- Auth API under `/api/auth`:
  - `login`, `refresh`, `logout` and `me`
  - argon2id password hashing
  - 15-minute JWT access tokens
  - an httpOnly, SameSite=Strict refresh cookie that rotates on every use
- Refresh-token reuse detection: a rotated token presented again revokes all of that user's refresh tokens. A 10-second grace window covers two tabs refreshing at once.
- Login throttling, counted from the audit log: 429 after 10 failures per email or 50 per IP within 15 minutes.
- Role-based access: `/api/admin/*` requires the admin role. Role and active state are read from the database on each request.
- Admin endpoints to list and create users: `GET` and `POST /api/admin/users`.
- `python -m app.seed_admin <email>` to create the first admin.
- Server tests against a real Postgres, including a migration down/up round trip and an `alembic check` drift test. CI runs them with a Postgres service.

### Known limitations
- An access token stays valid until it expires (up to 15 minutes), even after its refresh tokens are revoked.
- `TRUNCATE` on `audit_log` is still allowed to the app's database role. Scheduled for v1.0.
- Audit IP addresses will show the reverse proxy's address until proxy headers are trusted (v1.0, with Caddy).

## [0.1.0] - 2026-12-11

### Added
- Monorepo layout: `server/` (FastAPI), `worker/` (Python agent), `web/` (React + TypeScript + Vite).
- Server health endpoint, `GET /api/health`, with a test.
- `deploy/compose.yaml` running Postgres 18 with pgvector, with a health check. The password comes from `deploy/.env`.
- GitHub Actions CI: ruff lint and format checks plus pytest for server and worker, and lint plus build for web. Actions are pinned to commit SHAs and the workflow token is read-only.
- Project conventions in `CLAUDE.md`, plus `.editorconfig` and `.gitattributes`.
