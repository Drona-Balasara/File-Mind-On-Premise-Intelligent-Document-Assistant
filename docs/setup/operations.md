# Run File Mind

Back up, restore, upgrade, watch and tune a File Mind [server](server.md). Run each command in the folder File Mind was cloned to.

## Back up

```sh
docker compose -f deploy/compose.yaml run --rm backup
```

This writes a folder such as `deploy/backups/filemind-20261213-170000`, which holds:

| File | What it holds |
|---|---|
| `db.dump` | The database: users, documents' text and search vectors, questions, summaries, the audit log |
| `files.tar.gz` | The uploaded files |
| `caddy.tar.gz` | Caddy's certificate authority. Restored with the rest, browsers and workers need no new certificate |

The server keeps running while it backs up. Documents uploaded meanwhile can make tar warn that files changed or were removed as it read them; the backup is still complete. A backup holds every document, every password hash and the private key of File Mind's certificate authority. On Linux only root can read it. Copy it off the server, to a place as safe as the server itself. File Mind never deletes old backups: delete them by hand.

**Back up every night**, at 2:00 here:

- **Windows:** `schtasks /Create /TN "File Mind backup" /SC DAILY /ST 02:00 /TR "docker compose -f C:\filemind\deploy\compose.yaml run --rm backup"`. Docker Desktop must be running then.
- **macOS and Linux:** add this line with `crontab -e`, with the folder File Mind is in:

  ```
  0 2 * * * cd ~/filemind && /usr/local/bin/docker compose -f deploy/compose.yaml run --rm backup
  ```

## Restore

Restoring puts the database, the files and the certificate authority back as they were at the backup. Everything since is lost.

```sh
docker compose -f deploy/compose.yaml stop api caddy
docker compose -f deploy/compose.yaml run --rm backup restore filemind-20261213-170000
docker compose -f deploy/compose.yaml up -d
```

The restore refuses to run while the API is still connected. If the database restore fails, it changes nothing.

**On a new server**, [set it up](server.md) up to step 2. Its `deploy/.env` may have new passwords and a new JWT secret: people stay signed in either way. Copy the backup folder into `deploy/backups`, then run the restore line, then `docker compose -f deploy/compose.yaml up -d --build`.

## Upgrade

Read [`CHANGELOG.md`](../../CHANGELOG.md) for the new version first. Then:

1. **Back up**, as above.
2. **Upgrade the server:**

   ```sh
   git pull
   docker compose -f deploy/compose.yaml up -d --build
   ```

   The API updates the database when it starts.

3. **Upgrade each worker:** stop it, then run `git pull` and `uv sync` in its `worker` folder. Start it again. Run workers of the same version as the server.

## Watch

**Health.** `docker compose -f deploy/compose.yaml ps` shows each service's state. `https://<host>/api/health` answers `{"status":"ok"}`. The admin dashboard shows the queue and the workers.

**Logs.** The API writes one JSON object per line:

```sh
docker compose -f deploy/compose.yaml logs -f api
```

Each request has an id, which its response carries in the `X-Request-ID` header. Every line logged while the request ran names it. So when someone reports an error, its id finds everything that request did. A proxy in front of File Mind may send its own id in `X-Request-ID`, and File Mind keeps it. Request lines show the path, never the query string, and the logs never hold document text.

**Metrics.** Set `FILEMIND_METRICS_TOKEN` in `deploy/.env` to a long random value, such as `openssl rand -hex 32`. Then run `docker compose -f deploy/compose.yaml up -d`. `https://<host>/metrics` now answers Prometheus with that token, and nothing without it. A Prometheus scrape job:

```yaml
scrape_configs:
  - job_name: filemind
    scheme: https
    tls_config:
      ca_file: filemind-root.crt
    authorization:
      credentials: <FILEMIND_METRICS_TOKEN>
    static_configs:
      - targets: ["filemind.lan"]
```

| Metric | What it counts |
|---|---|
| `filemind_http_requests_total` | Requests answered, by method, route and status |
| `filemind_http_request_duration_seconds` | Time to answer, by method and route. A streamed answer counts until its end |
| `filemind_tasks` | Tasks queued, running and dead, by type |
| `filemind_queue_oldest_seconds` | How long the oldest queued task of each type has waited |
| `filemind_tasks_finished_total` | Tasks that ended done or dead, by type |
| `filemind_workers` | Workers online, offline, draining and disabled |
| `filemind_documents` | Documents being read, ready and failed |

The two `_total` counts and the request times start again at 0 when the API restarts. Prometheus' `rate()` allows for that.

## Limits

Each person may send, per minute:

| Setting | Default |
|---|---|
| `FILEMIND_RATE_QUESTIONS_PER_MINUTE` | 10 |
| `FILEMIND_RATE_SEARCHES_PER_MINUTE` | 60 |
| `FILEMIND_RATE_UPLOADS_PER_MINUTE` | 60: a dropped folder of up to 60 files |
| `FILEMIND_RATE_SUMMARIES_PER_MINUTE` | 10 |

Failed sign-ins have their own limits: 10 per email address, and `FILEMIND_LOGIN_FAILS_PER_IP` (50) per client address, each in 15 minutes. On Docker Desktop every client has the same address: see [server setup](server.md#good-to-know).

Over a limit, File Mind answers "Too many questions in a minute. Try again in 12 s." The web app shows that message. `0` turns a limit off. Uploads are at most 50 MB each (`FILEMIND_MAX_UPLOAD_MB`).

Set any of these in `deploy/.env`, then run `docker compose -f deploy/compose.yaml up -d`.
