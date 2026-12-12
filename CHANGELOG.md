# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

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
