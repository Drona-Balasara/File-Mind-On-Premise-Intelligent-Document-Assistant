# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-11

### Added
- Monorepo layout: `server/` (FastAPI), `worker/` (Python agent), `web/` (React + TypeScript + Vite).
- Server health endpoint, `GET /api/health`, with a test.
- `deploy/compose.yaml` running Postgres 18 with pgvector, with a health check. The password comes from `deploy/.env`.
- GitHub Actions CI: ruff lint and format checks plus pytest for server and worker, and lint plus build for web. Actions are pinned to commit SHAs and the workflow token is read-only.
- Project conventions in `CLAUDE.md`, plus `.editorconfig` and `.gitattributes`.
