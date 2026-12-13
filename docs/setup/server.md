# Set up the server

The server is one PC that runs File Mind's database, API and web app, in Docker. The heavy work (reading scans, search, answers, summaries) runs on [worker PCs](worker.md), which may include this one.

## What it needs

- **Windows 10 or 11, or macOS, with [Docker Desktop](https://www.docker.com/products/docker-desktop/).** On Windows, Docker Desktop uses WSL 2. Linux with Docker Engine works the same way.
- **A fixed address on the network.** Browsers and workers use it to reach the server, and the HTTPS certificate is made for it. Use one of these:
  - a DHCP reservation for its IP address, such as `192.168.1.10`;
  - a name in the office DNS, such as `filemind.lan`.
- **Ports 80 and 443** free. When Windows or macOS asks whether Docker may accept connections, allow it.
- **Git**, to get File Mind. Git for Windows also brings Git Bash, which has `openssl`.
- **Memory and disk:** about 2 GB of memory for the database, the API and Caddy, and disk space for the documents.

## Install

1. **Get File Mind**, then open a terminal in its folder:

   ```sh
   git clone <this repository's URL> filemind
   cd filemind
   ```

2. **Write the settings.** Copy `deploy/.env.example` to `deploy/.env` and fill it in:

   | Setting | What to put |
   |---|---|
   | `POSTGRES_PASSWORD` | The database password, letters and digits only: `openssl rand -hex 24` |
   | `FILEMIND_HOST` | The server's one name or IP address, such as `filemind.lan` or `192.168.1.10` |
   | `FILEMIND_JWT_SECRET` | 32 random characters or more: `openssl rand -hex 32` |

   `deploy/.env` holds secrets: never commit it or send it to anyone.

3. **Start File Mind.** The first build takes a few minutes:

   ```sh
   docker compose -f deploy/compose.yaml up -d --build
   docker compose -f deploy/compose.yaml ps     # db and api "healthy", caddy "running"
   ```

   The API updates the database to the current version each time it starts. It refuses to start without a good JWT secret, and its log says why:

   ```sh
   docker compose -f deploy/compose.yaml logs api
   ```

4. **Create the first admin.** It asks for a password of 12 characters or more:

   ```sh
   docker compose -f deploy/compose.yaml exec api python -m app.seed_admin you@corp.lan
   ```

5. **Trust File Mind's certificate on each PC** (see the next section).

6. **Open `https://<FILEMIND_HOST>` and sign in.** On the admin's Workers page, add a worker for each worker PC. Each worker's token shows only once. Then [set up the workers](worker.md).

## Trust the certificate

Caddy serves File Mind over HTTPS, with a certificate from its own certificate authority. Caddy creates that authority on the first start. No PC trusts it yet, so browsers warn until it is installed.

1. **Copy the authority's certificate out of Caddy**, then copy that file to each PC:

   ```sh
   docker compose -f deploy/compose.yaml cp caddy:/data/caddy/pki/authorities/local/root.crt filemind-root.crt
   ```

   The certificate is public and not a secret. The authority's private key never leaves the server's `caddy_data` volume, and [backups](operations.md#back-up) include it.

2. **Install it on each PC and phone that opens File Mind:**

   - **Windows (Edge, Chrome):** double-click the file, then Install Certificate, Local Machine, and "Place all certificates in the following store". Choose Trusted Root Certification Authorities. Or run this in PowerShell as an administrator:

     ```powershell
     Import-Certificate -FilePath filemind-root.crt -CertStoreLocation Cert:\LocalMachine\Root
     ```

   - **macOS (Safari, Chrome):**

     ```sh
     sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain filemind-root.crt
     ```

   - **Firefox** keeps its own list. Go to Settings, Privacy & Security, View Certificates, Authorities, then Import. Tick "Trust this CA to identify websites".
   - **iPhone and iPad:** send yourself the file and install the profile. Then turn the certificate on under Settings, General, About, Certificate Trust Settings.
   - **Android:** Settings, Security, Encryption & credentials, Install a certificate, CA certificate.

3. **Workers do not use the PC's list.** Set `FILEMIND_WORKER_CA_FILE` to the file instead (see [worker setup](worker.md)).

Windows' own `curl` checks whether a certificate was revoked, and Caddy's authority publishes no revocation list. Add `--ssl-no-revoke` when you test with it.

## Good to know

- **Other ports.** When 80 or 443 is taken, set `FILEMIND_HTTP_PORT` and `FILEMIND_HTTPS_PORT` in `deploy/.env`. Browsers and workers then use `https://<host>:<port>`. The redirect from plain HTTP still points to port 443, so give people the HTTPS address. `FILEMIND_DB_PORT` moves the database port, which only this PC can reach.
- **Server settings.** Any setting in [`server/app/core/config.py`](../../server/app/core/config.py) can go in `deploy/.env` with its `FILEMIND_` name, for example `FILEMIND_MAX_UPLOAD_MB=100`. Apply it with `docker compose -f deploy/compose.yaml up -d`. [Operations](operations.md#limits) lists the limits.
- **Sign-in throttling on Docker Desktop.** After 10 failed sign-ins in 15 minutes, File Mind refuses more for that email address. After 50, it refuses them for that client address. Docker Desktop on Windows and macOS hides each browser's real address, so the API sees every client with the same one. The 50 failures then count for the whole office together: once they are reached, nobody can sign in for up to 15 minutes. On Docker Desktop, set `FILEMIND_LOGIN_FAILS_PER_IP=0` in `deploy/.env` to turn that limit off, or raise it. The 10 failures per email address still stop anyone guessing one person's password. Docker Engine on Linux keeps the real addresses.
- **Development** needs only the database: `docker compose -f deploy/compose.yaml up -d db`. See the [README](../../README.md#development).
