# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.0.0] - 2026-12-14

The first stable release. The server runs as a Docker stack behind HTTPS and is set up from the guides in `docs/setup`.

### Added
- The whole server in Docker: `docker compose -f deploy/compose.yaml up -d --build` starts Postgres, the API and Caddy. Caddy serves the web app and the API over HTTPS, with a certificate from its own certificate authority, and HTTP redirects to HTTPS. The API image runs as a user without root, with read-only code, and migrates the database before it serves. Development still starts only the database.
- `deploy/.env` carries any server setting to the API, such as a rate limit or the upload size.
- Backups: `docker compose -f deploy/compose.yaml run --rm backup` writes the database, the uploaded files and Caddy's certificate authority to a folder in `deploy/backups`, which gets its final name only once complete. `run --rm backup restore <name>` puts all three back, in one database transaction, and refuses while the server is still connected.
- Workers trust the server's certificate authority from a file: `FILEMIND_WORKER_CA_FILE`, such as Caddy's `root.crt`. Hostname checks stay on.
- Every request has an id, the `X-Request-ID` it came with when that is a plain token of up to 64 characters, else a new one. The response carries it back, and every log line written during the request names it, including the traceback of an unhandled error. `FILEMIND_LOG_JSON=true` writes every log line as one JSON object; the Docker stack turns it on.
- Per-user limits a minute on what costs a worker or disk: 10 questions, 60 searches, 60 uploads and 10 summaries (`FILEMIND_RATE_*_PER_MINUTE`, 0 turns one off). Over the limit the server answers 429 with `Retry-After` and a message the web app shows as is.
- Prometheus metrics at `/metrics`, for a scraper that sends `FILEMIND_METRICS_TOKEN`: requests and their duration by route, tasks waiting, running and dead by type, the oldest waiting task, tasks finished, workers by status and documents by status. Off without the token.
- `FILEMIND_LOGIN_FAILS_PER_IP` sets how many failed sign-ins one address may make in 15 minutes: 50 by default, 0 turns it off. The 10 per email address always apply.
- Setup guides: `docs/setup/server.md` (Docker on Windows, macOS or Linux, trusting the certificate on each kind of device), `docs/setup/worker.md` (Ollama, Tesseract, the settings, starting with the PC) and `docs/setup/operations.md` (backups, restore, upgrades, logs, metrics, limits).
- Two hand-drawn architecture diagrams in `docs/architecture`, with a text version: what runs where, and how a document, a question and a summary flow. `npm run diagrams` redraws them.
- An end-to-end test in a real browser (`scripts/e2e.py`): the real server, worker and web app, with a stand-in for Ollama. It signs in, uploads, reloads, asks and gets a cited answer, then summarizes. CI runs it, builds both Docker images, and runs `scripts/test-backup.sh`.

### Changed
- Successful health checks, heartbeats, claims and progress posts log at DEBUG, so the requests that matter are not buried. Their errors still log at INFO.
- When a source is too long for a worker's context, only that source is left out of the prompt. Shorter sources after it still get in.
- Signing in or refreshing deletes the user's expired sign-in tokens, so the table no longer grows with every refresh. A stolen token replayed after it expired gets a plain 401 instead of ending the user's other sessions.

### Security
- The API takes the client address from `X-Forwarded-For` only as Caddy sets it, after replacing any a client sent, so sign-in throttling counts the real address.
- Caddy sends `nosniff`, `X-Frame-Options DENY` and `Referrer-Policy same-origin`, and hides its `Server` header. The page itself is never cached.
- `/metrics` compares its token in constant time, and paths that match no route share one label, so a scanner cannot add series.
- Backups are readable by root only. The API refuses to start without a JWT secret of 32 characters or more.
- No document text, password or token reaches any container's log.

### Performance
- Uploads are read from the temporary file the server spools them to, never whole into memory, so several large uploads at once no longer take gigabytes of RAM.
- Backups compress with `gzip -1`: most stored files are PDFs, Word files and scans, compressed already.
- The server image keeps its dependencies in their own layer, and the web image ignores test output, so a code change rebuilds less.

### Reliability
- A backup taken while documents are uploaded or deleted finishes: tar's warning that a file changed counts as done, and a real error, such as a full disk, still fails it.
- Restore reads both archives to the end before it changes anything, so a copy cut short is refused and the current files stay.
- An unhandled error is answered with a 500 that keeps its request id.

### Verified
- On Docker Desktop, in its own compose project: all 11 migrations ran on an empty database; a worker signed in over HTTPS with Caddy's `root.crt`; a document was ready after 1 s; an answer's first event arrived at 1.2 s, so Caddy does not buffer the stream.
- A backup restored into a stack with new volumes kept the document, its chunks and embedding, the history and the file, and the root certificate was the same byte for byte, so no browser or worker had to trust it again.
- `scripts/test-backup.sh`: three backups during constant uploads all complete; files are root-only; a damaged backup is refused with the files untouched; a restore brings back a dropped table and removes a file added since.
- The end-to-end browser test passes locally with Edge in 24 s, and in CI with Chromium.

### Known limitations
- Rate-limit counts live in the one API process. Behind several processes each would allow the full rate.
- Docker Desktop on Windows and macOS shows the API one address for every client, so the per-address sign-in limit counts the whole office together. The guide says to raise it or set it to 0 there.
- Each worker needs Caddy's `root.crt` copied over, even on a PC that already trusts it: the worker checks certificates against its own list, not the PC's.
- A rate-limited upload is received whole before its 429.
- Deleting a document while someone else uploads the same file can lose that file, and a failed delete leaves an unused file. Nothing sweeps them yet.
- The audit log's append-only trigger does not stop `TRUNCATE`.
- Still open from 0.10.0: with thinking on, a question can use all its tokens thinking; search chunks are sized in words.

## [0.10.0] - 2026-12-13

### Added
- Document summaries, written map-reduce across the workers. `POST /api/documents/{id}/summary` cuts a document into parts of up to 12,000 characters, and each part is its own SUMMARIZE task, so several PCs summarize one document at once. When every part of a level is done, their summaries are combined, at least two at a time, until one task writes the whole summary: one sentence on what the document is, then at most 6 key points. Migration 0011 adds the `summaries` table, deleted with its document.
  - `GET /api/documents/{id}/summary` shows the status, how many parts are done, how many PCs worked on it, and the summary with its model. Owners only: anyone else gets 404.
  - Summarizing again replaces the summary. A second start while one runs gets 409, as does a document still being read or without text. With no online worker that can summarize, it gets 503.
  - Summaries run with the chat model an admin chose, like answers, and without thinking.
- Workers summarize when `SUMMARIZE` is in `FILEMIND_WORKER_CAPABILITIES`: add it on each PC that should. Keep `FILEMIND_WORKER_GENERATION_NUM_CTX` at 12288 or more there; the default 16384 is fine.
- A Summary button on each ready document in the library. While the summary is written, one hand-drawn box per part fills in, with "2 of 5 parts done, on 2 PCs at once". Then the summary, with how many parts and PCs wrote it, how long it took and which model. Summarize again, or try again after a failure.
- Load-aware scheduling. At each claim, a worker leaves a new task to an idle worker with clearly more room for it: 25% more free VRAM for EMBED, GENERATE and SUMMARIZE (a Mac's available memory), or more idle CPU cores for EXTRACT and OCR. When more tasks of a kind wait than there are such workers, everyone takes them at once. After `FILEMIND_SCHEDULE_GRACE_SECONDS` (3 by default) any worker may take the task; 0 turns this off.
- `scripts/demo_lease_recovery.py` kills a worker in the middle of a summary part and shows another worker finishing it once the lease runs out.
- `scripts/bench_llm.py` and `docs/benchmarks/llama-cpp-vs-ollama.md` compare llama.cpp's server with Ollama on the same model. llama.cpp was about 4% faster, which is not worth the switch, so File Mind keeps Ollama. `OLLAMA_KV_CACHE_TYPE=q8_0` saved about 190 MiB of VRAM at no cost in speed.

### Changed
- Choosing a chat model also needs an online summarizing worker that has it, when any worker summarizes. Otherwise it gets 409 with the `ollama pull` command to run.
- An admin's retry of a dead summary part picks the summary up again, and runs again every part that stopped while it had failed.

### Security
- Summary task payloads hold only the summary id and the part number, and their results are cut to a character count, so admins listing tasks never see document text. A worker reads a part's text only for a task it holds.
- Database errors no longer quote the statement's values. SQLAlchemy put them in the error message, which the server logs, so a failed insert could write document text, questions or hashes to the log.
- The lease-recovery demo writes its worker logs to a new folder only you can read, and keeps the admin password out of its workers' environment.

### Performance
- Starting a summary reads only the chunks' lengths from the database, not their text.

### Reliability
- A summary part whose document was read again meanwhile fails with "Summarize it again", instead of the model summarizing an empty part.
- A chunk longer than a part, which text without spaces such as Chinese or Japanese can make, is cut into pieces, so no part loses its end.
- A pending summary with no part left to run no longer blocks a new one.

### Verified
- On the RTX 3050 PC with real Ollama, on the test database:
  - In the browser: a 36,500-character document summarized in 5 parts on 2 workers in 20 to 36 s, also in dark mode and on a 390 px phone screen.
  - The lease-recovery demo: demo-a killed during a part, demo-b took it 61 s later as attempt 2, and the summary was done 80 s after the start.
  - With a stand-in idle worker reporting a 24 GB GPU, a question waited 3.05 s (the grace) before the real worker took it; without it, under 1 s.
  - The demo's worker logs, the server log and Ollama's log hold no document text, password or token.

### Known limitations
- Room is read from the last heartbeat, which comes every 15 s. A GPU that is not NVIDIA, other than a Mac's, counts as no GPU.
- With thinking on, a question can still use all of `FILEMIND_WORKER_GENERATION_MAX_TOKENS` thinking and get no answer; the live test saw it once. Summaries never think.
- Chunks for search are still sized in words, so text without spaces makes very long chunks to embed.
- Summarize again replaces the old summary at once. If the new one fails, the old one is gone.

## [0.9.0] - 2026-12-13

### Added
- The admin area at `/admin`, in the same hand-drawn look, with its own toolbar of seven tools switched with the keys 1 to 7. Employees who open it go back to their documents, and the server refuses them anyway. Admins switch areas from the account island.
  - Dashboard: the cluster's state in one hand-written sentence, with the numbers that need attention marked. Below it, tasks finished per hour over the last 24 hours (with a note pointing at the busiest hour), the queue by task type, and the work each worker did.
  - Cluster map: the Main Server and every worker as hand-drawn boxes on a view-only Excalidraw canvas, redrawn from the heartbeats every 3 s. A box's colour is its state, an offline worker is dashed, and a bold arrow labelled with the task marks work in flight. A list beside it says the same in words.
  - Workers: each PC with its state (online, busy, draining, disabled, offline), last heartbeat, capabilities, running task, CPU, memory, GPU, Ollama models and version. Drain, resume, disable and new token. A new worker's token is shown once, in a box that selects it on focus.
  - Tasks: a board of sticky notes in four columns (waiting, running, done, failed), the newest 30 of each. Failed tasks have a Retry button.
  - Users: add a user with a first password and a role, change a role, turn an account off or on, and set a new password. Your own row cannot demote or turn you off.
  - Models: the embedding and chat model in use, the online workers that lack each one, and the `ollama pull` command that fixes it.
  - Audit log: filter by kind of action, by who did it and by dates, 50 entries at a time. Actions read as plain sentences, with names instead of ids.
- Admin API:
  - `PATCH /api/admin/users/{id}` changes a user's role, active state or password.
  - `GET /api/admin/workers` now says whether each worker is online (a heartbeat within `FILEMIND_WORKER_OFFLINE_SECONDS`, 30 by default) and which tasks it is running.
  - `GET /api/admin/stats` returns the dashboard's numbers.
  - `GET /api/admin/audit` lists the audit log, newest first, filtered by action prefix, actor and time, and paged by id.
  - `GET /api/admin/models` and `PUT /api/admin/models/GENERATE`. The change is recorded in the audit log.
- The chat model can be chosen for all workers. Migration 0008 adds `model_config`, and migration 0009 limits it to the chat model. With no choice made, each worker answers with its own `FILEMIND_WORKER_GENERATION_MODEL`, as before.
- Workers report their Ollama models at start, with each heartbeat and with each claim. A worker only gets tasks whose model it has. A GENERATE task is handed out with the chat model chosen at that moment. If that model cannot think, the worker answers without thinking instead of failing.
- Charts are drawn with rough.js, which the borders already use, instead of roughViz. roughViz is unmaintained and pulls in old d3 modules with a known advisory.

### Changed
- The embedding model stays `FILEMIND_EMBEDDING_MODEL` in the server's `.env`: it re-embeds every document and must match on every worker, so it is a settings change, not a click. When the server restarts with a new one, embedding batches still queued for the old model are dropped and queued again, and a vector a running batch made with the old model is queued again.
- Choosing a chat model that no online worker has gets 409, with the `ollama pull` command to run first.

### Security
- Setting a new password or turning a user off ends their sessions at once:
  - Their refresh tokens are deleted. They are not marked revoked, so an old cookie shown later is simply unknown and does not raise a false theft alarm.
  - Each access token now carries a stamp of the password (an HMAC of its hash). Every request checks it against the current password, as it already did for role and active state.
  - Access tokens issued before 0.9.0 have no stamp. The web app gets a 401, refreshes once and carries on.
- Every new route sits on the admin router and needs the admin role. Admin replies never include token or password hashes.
- The audit log's action filter is matched literally: `_` and `%` are not wildcards. A password change is recorded as `password_reset`, never as the password.

### Performance
- Migration 0010 indexes `tasks (status, finished_at)`. The dashboard polls every 5 s and the map every 3 s, and tasks are never deleted. On 300,000 tasks, both stats queries use the index and take under 1 ms.

### Reliability
- The dashboard counts only tasks finished by the time it asks. A task finished in between used to land in hour -1 and fail the request.
- Disabled workers are left out of the dashboard's total, so retiring a PC no longer keeps the dashboard red.
- A heartbeat waits at most 5 s for Ollama's model list, and any failure keeps the last list. A hung Ollama no longer holds the heartbeat until the running task's lease runs out.
- The audit page ignores a reply that arrives after the filters changed.

### Accessibility
- Every chart is one labelled image for screen readers, with its numbers in a table under it. Each mark has a fixed seed, so a chart redrawn every 5 s does not wiggle.
- Each confirm box is named by its own title, so two on one page are no longer both announced by the first one's heading.
- The cluster map's zoom buttons are reachable and named. The map shows neither Excalidraw's menu, whose button has no name, nor Help, which links to Excalidraw's sites.
- Below 1280 px the admin tools show only their icon and key, and a tooltip names each one. Wide tables scroll inside their island on a phone.

### Verified
- In the browser, with the RTX 3050 PC as a real worker (EXTRACT, OCR, EMBED, GENERATE) and a stand-in OCR-only second worker:
  - The dashboard, cluster map (idle, busy, offline and dark), workers, task board, users, models and audit pages, as an admin.
  - A new worker's token shown whole, the disable and new-token confirm boxes named by their own titles, and a mistyped chat model refused with the pull command.
  - Questions answered while the map showed the GENERATE task in flight.
  - Dark mode, and a 390 px wide phone screen, without overflow.

### Known limitations
- The chat model is chosen for all workers at once, not per worker.
- The cluster map cannot be saved as an image any more.

## [0.8.0] - 2026-12-13

### Added
- The employee web app at `/app`, in File Mind's own hand-drawn look:
  - The design system: rough.js borders drawn by a `Sketch` wrapper with a fixed seed per element, Excalifont for headings and controls, Nunito for long text, a dotted whiteboard canvas and floating islands. There is a dark mode, and every border draws itself in, as if by pen, when it appears.
  - A toolbar with Documents, Ask and History, switched with the keys 1 to 3. A skip link, and a first-visit hint.
  - Sign-in. The access token stays in memory. The httpOnly refresh cookie restores the session after a reload, and a second tab no longer signs the first one out.
  - Documents: drop or choose files, with upload progress, each document's state (reading, ready, failed), and delete after a hand-drawn confirm box.
  - Ask: the answer streams in as it is written, and its citations link to the numbered sources. Stop cancels the answer on the server too, so the worker stops writing it and its GPU is free for the next question.
  - History: past questions, newest first, each opening to its answer and sources. A stopped question says so in grey.
- Document Boards: an Excalidraw whiteboard for each document, at `/app/documents/{id}/board`, saved a second after each edit.
  - *Sketch this answer* puts a question and its answer on the board of its first cited document, as a sticky note.
  - Migration 0006 adds the `boards` table. A board is deleted with its document.
  - `GET` and `PUT /api/documents/{id}/board`, for the document's owner only. A save holds at most 20,000 elements and 4 MB, and no images.
- `POST /api/queries/{id}/stop` stops a question for its asker. Migration 0007 adds the `stopped` status, and the answer stream ends with a `stopped` event.
- The web unit tests (vitest) run in CI.

### Changed
- `PUT /api/documents/{id}/board` takes `base`, the version the edit started from. A save built on an older board gets 409 and changes nothing, so a second tab or PC cannot silently overwrite a board.
- A worker checks in with the server every 0.25 s even while the model thinks, so a Stop reaches it at once. A 409 on a progress post ends the task quietly, without a failure report.

### Security
- Answers are rendered as plain text, never as HTML: they come from a model that read untrusted documents.
- Boards and the stop endpoint answer 404 for anyone but the owner, as the other document routes do.
- Excalidraw's fonts are served by File Mind itself, including the CJK font, so a board never fetches files from the internet.
- Excalidraw 0.18.1 pulls in vulnerable versions of katex, lodash-es and nanoid. npm overrides pin patched versions, and `npm audit` reports 0 vulnerabilities.

### Reliability
- Board saves run one at a time and always send the newest scene, so a slow older save never overwrites a newer one or shows Saved too early.
- A board never reports a conflict with itself: not when a save landed though its reply was lost, and not when you reopen it within a second of leaving.
- When a board cannot be saved, because of a conflict or an unreachable server, leaving it asks first. Signing out asks too, and a board saves its last edits before sign-out. *Keep my version* saves this tab's board over a newer one.
- Closing a tab with unsaved board edits asks first.

### Accessibility
- Sketched borders are decorative (`aria-hidden`), and the controls under them are native. Focus rings are visible, and muted text meets WCAG AA.
- After asking, focus moves to the answer, so screen readers read it and the 1 to 3 keys work at once.
- Keyboard hints hide on touch screens, and the draw-in animation is off when the system asks for reduced motion.

### Licenses
- The licenses of Excalidraw, rough.js, Excalifont and Nunito ship with the web app under `/licenses/`. So do the notices of the other fonts that come with Excalidraw: Virgil, Lilita One, Assistant, Cascadia Code, Xiaolai SC, Liberation Sans and Comic Shanns. The README credits them all.

### Verified
- End to end on the RTX 3050 PC with one worker (EXTRACT, OCR, EMBED, GENERATE) and qwen3.5:4b:
  - A 2-page PDF, a Word file and a scanned PNG were all ready in 3.1 s.
  - Answers were correct and cited their sources, including text OCRed from the scan. The first word came after 19.3 s, with thinking on.
  - Stop, pressed 4 s into a long answer while the model was still thinking, freed the worker 56 ms later. The next question was answered 12.8 s after it was asked.
  - Sketch this answer put the note on the right board, and it saved.
  - Dark mode, and a 390 px wide phone screen, without overflow.
- Board conflicts, a lost save reply, leaving and signing out with unsaved edits, and the draw-in animation were each checked in the browser.

### Known limitations
- Stop pressed in the first second, before the server has registered the question, stops only the stream: that answer still lands in history.
- A board shows the newest saved version after a reload. It is not edited live by two people at once.

## [0.7.0] - 2026-12-12

### Added
- Migration 0005: a `queries` table for question history. Each query holds the question, the answer, its status, a snapshot of its sources, the search mode, and the model and worker that answered.
- `POST /api/queries`: ask a question about your documents.
  - It retrieves the best 6 passages (hybrid search, your documents only) and queues a priority-0 GENERATE task.
  - The answer streams back as Server-Sent Events: `query`, then `delta` pieces (`reset` if a retry starts over), then `done` or `error`.
  - Sources are numbered, and the answer cites them as [1], [2]. Cited sources are marked.
  - A question with no matching passage gets "I could not find anything about this in your documents." at once, without the LLM.
  - With no GENERATE worker online, the request returns 503.
- `GET /api/queries` and `GET /api/queries/{id}`: your own question history.
- Worker GENERATE capability through Ollama chat. Each PC chooses its model: `FILEMIND_WORKER_GENERATION_MODEL`, default `qwen3.5:4b` with thinking on. The answer streams to the server every 0.25 s.
- Worker endpoints `GET /api/worker/tasks/{id}/prompt` (holder only) and `POST /api/worker/tasks/{id}/progress`.

### Security
- GENERATE payloads carry only the query id. The prompt, which holds document text, goes only to the worker holding the task. After the answer is saved, the task keeps only a character count.
- The system prompt treats sources as data and tells the model to ignore instructions inside them.
- Asking a question is audited by query id, without the question text.

### Reliability
- The answer stream is async, so a waiting question does not hold a server thread. It stops when the client disconnects, and the answer is saved either way.
- Answers are capped at 4096 tokens (`FILEMIND_WORKER_GENERATION_MAX_TOKENS`), thinking included, so a looping model stops.
- Prompts fit the worker's context: sources are added best first while they fit, so the model never silently loses its instructions.
- A model that spends all its tokens thinking fails the question with a clear reason, instead of saving an empty answer as done.
- A worker refuses to start with thinking on for a model that cannot think, instead of failing every question.
- An admin retry of a dead GENERATE task reopens its question, so the new answer reaches the user.

### Verified
- End to end on the RTX 3050 PC with 2 workers and qwen3.5:4b (3.3 GB of VRAM; 5.7 of 6 GB used with the embedding model).
  - Three questions were answered correctly with the right citations.
  - "What is the CEO's salary?" was answered as not found, instead of a guess.
  - Generation runs at about 48 tokens/s. With thinking on, the first word took 27 to 73 s, because the model thinks for 500 to 3000 tokens first. With thinking off, the same answer took 0.6 s.

### Known limitations
- With thinking on, the stream shows nothing until the model starts answering. Set `FILEMIND_WORKER_GENERATION_THINK=false` for fast answers.
- llama.cpp is still to be compared with Ollama as the LLM runtime (planned).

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
