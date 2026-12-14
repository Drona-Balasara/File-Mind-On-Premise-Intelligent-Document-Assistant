# File Mind: project conventions

On-premise AI document assistant. One Main Server (`server/`), N generic workers (`worker/`), and one React UI (`web/`) with `/app` (employee) and `/admin` areas. The architecture and milestones are in `README.md`. `docs/` has the setup guides and architecture diagrams.

## Commands
- Server: `cd server && uv run ruff check . && uv run ruff format --check . && uv run pytest -q`
- Worker: `cd worker && uv run ruff check . && uv run pytest -q`
- Web: `cd web && npm run lint && npm test && npm run build`
- DB: `docker compose -f deploy/compose.yaml up -d db` (needs `deploy/.env`; without `db` it starts the whole stack)

## Git workflow (required)
- Commit every meaningful upgrade or feature on its own. The history is part of the project submission, so it must show the progression from scaffold to production grade.
- Use Conventional Commits: `feat(server): …`, `fix(worker): …`, `docs: …`, `ci: …`, `test: …`, `chore: …`.
- End each milestone with: a `CHANGELOG.md` entry, a version bump, an update to `README.md` (the status line, "What works today" and the roadmap Status column), and an annotated tag `vX.Y.0`.
- Never commit `.env` files, tokens or uploaded documents.
- No AI attribution anywhere: no `Co-Authored-By` trailers, and no "Generated with" lines in commits or PRs. The repo owner is the sole author.

## Architecture rules
- Postgres is the only stateful service. The task queue is the `tasks` table, claimed with `FOR UPDATE SKIP LOCKED` and protected by leases. Do not add Redis or a broker.
- Workers pull tasks. The server decides which task a worker gets. Workers never talk to the UI.
- Enforce RBAC and document ACLs on the server, including inside vector search queries.
- Every worker must use the same embedding model. Record the model name on each chunk.
- Every schema change is an Alembic migration with a working downgrade.

## UI rules
- The look is hand-drawn and Excalidraw-style:
  - `roughjs` borders through the `<Sketch>` wrapper, with a fixed seed per element.
  - Excalifont for headings and controls, Nunito for long text.
  - Tokens: ink `#1b1b1f`, primary `#6965db`, primary-pale `#e0dfff`.
- `@excalidraw/excalidraw` provides the Admin Cluster Map and the per-document boards.
- Use File Mind's own name and logo. Never use Excalidraw branding. Credit and ship the MIT and OFL licenses.
- Accessibility comes first: rough borders are `aria-hidden`, focus rings are visible, contrast meets WCAG AA, and everything works by keyboard.

## Skill routing
| When | Use |
|---|---|
| New feature | `caveman:lean-build` + ponytail (smallest complete change) |
| Migration | `caveman:migration`, `supabase-postgres-best-practices` |
| Bug | `caveman:investigate-first`, then `caveman:surgical-patch` |
| Commit | `caveman:caveman-commit` |
| FastAPI code | `fastapi` |
| Vectors / search | `pgvector-semantic-search` |
| Compose / Dockerfile | `docker-compose-patterns`, `multi-stage-dockerfile` |
| CI workflow | `github-actions-hardening` |
| Tests / coverage | `pytest-coverage`, `playwright-cli` (e2e) |
| UI | `frontend-design`, `taste-skill:design-taste-frontend`, `ui-ux-pro-max`, `ui-styling`, `design-system`, `vercel-react-best-practices`, `dataviz` |
| Excalidraw scenes / doc diagrams | `excalidraw-diagram-generator` |
| End of milestone | `/code-review`, then `ponytail:ponytail-review`, then `/security-review` (auth, upload, worker protocol), then `caveman:verify-and-stop`, then `chrisbanes-skills:changelog`, then tag |
| v1.0 wrap-up | `ponytail:ponytail-audit`, `ponytail:ponytail-debt`, `/simplify` |
