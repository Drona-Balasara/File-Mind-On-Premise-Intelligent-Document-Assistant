"""End-to-end test: File Mind in a browser, with the real server, worker and web app.

Only the models are fake: a small Ollama stand-in in this script gives fixed answers, so the
test needs no GPU and its replies never change. It starts the server on port 8000, a worker
with every capability but OCR, and the built web app on port 4173. Then it runs the
Playwright test in web/e2e and stops everything again.

It wipes the database named by FILEMIND_TEST_DATABASE_URL, as the server tests do: never point
that at a database you care about. Run it from worker/, whose packages it uses:

    cd worker
    uv run python ../scripts/e2e.py                    # with the installed Edge (Windows)
    uv run python ../scripts/e2e.py --channel ""       # with Playwright's Chromium, as CI does

Playwright's Chromium needs a one-time `npx playwright install chromium` in web/.
"""

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import psutil

ROOT = Path(__file__).resolve().parents[1]
SERVER = "http://127.0.0.1:8000"  # where web/vite.config.ts sends /api
WEB = "http://127.0.0.1:4173"
EMAIL = "e2e-admin@corp.lan"
PASSWORD = secrets.token_urlsafe(18)  # a new one each run; only this run's processes see it
EMBEDDING_DIM = 768  # the server's chunk embedding size
ANSWER = "Hotels in Berlin cost up to 140 euros a night [1]."
SUMMARY = "A travel policy for staff.\n- Hotels in Berlin cost up to 140 euros a night [1]."


class FakeOllama(BaseHTTPRequestHandler):
    """The few Ollama endpoints the worker calls, with fixed replies."""

    def do_GET(self) -> None:
        if self.path == "/api/tags":
            self._json({"models": [{"name": "nomic-embed-text:latest"}, {"name": "qwen3.5:4b"}]})
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/show":
            self._json({"capabilities": ["completion", "thinking"]})  # as qwen3.5 has
        elif self.path == "/api/generate":  # the worker loads its chat model
            self._json({"done": True})
        elif self.path == "/api/embed":
            self._json({"embeddings": [[0.036] * EMBEDDING_DIM for _ in body["input"]]})
        elif self.path == "/api/chat":
            system = body["messages"][0]["content"]
            self._stream(SUMMARY if "You summarize" in system else ANSWER)
        else:
            self.send_error(404)

    def _json(self, value: dict) -> None:
        data = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _stream(self, text: str) -> None:
        """Word by word, as a model writes, so the answer streams to the browser."""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        for word in text.split(" "):
            line = {"message": {"role": "assistant", "content": word + " "}, "done": False}
            self.wfile.write(json.dumps(line).encode() + b"\n")
            self.wfile.flush()
            time.sleep(0.05)
        self.wfile.write(json.dumps({"message": {"content": ""}, "done": True}).encode() + b"\n")

    def log_message(self, *args) -> None:  # quiet: the worker's log shows each call
        pass


def until(what: str, check, procs: list, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for name, proc in procs:
            if proc.poll() is not None:
                raise RuntimeError(f"The {name} stopped while waiting for {what}: see its log")
        try:
            if check():
                return
        except httpx.HTTPError:
            pass  # not up yet
        time.sleep(0.5)
    raise RuntimeError(f"Gave up waiting for {what} after {timeout:.0f} s")


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def kill(proc: subprocess.Popen) -> None:
    """Stop a process and its children (uv and npx start the real program as a child)."""
    if proc.poll() is not None:
        return
    parent = psutil.Process(proc.pid)
    for p in [*parent.children(recursive=True), parent]:
        p.kill()
    proc.wait()


# This script runs in worker/'s environment; uv must pick each project's own.
BASE_ENV = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}


class Run:
    def __init__(self, database_url: str):
        self.logs = Path(tempfile.mkdtemp(prefix="filemind-e2e-"))
        self.procs: list[tuple[str, subprocess.Popen]] = []
        self.server_env = {
            **BASE_ENV,
            "FILEMIND_DATABASE_URL": database_url,
            "FILEMIND_JWT_SECRET": secrets.token_hex(32),
            "FILEMIND_COOKIE_SECURE": "false",  # the browser talks plain http to the preview
            "FILEMIND_STORAGE_DIR": str(self.logs / "files"),
            "FILEMIND_ADMIN_PASSWORD": PASSWORD,
        }

    def run(self, args: list[str], cwd: Path) -> None:
        subprocess.run(args, cwd=cwd, env=self.server_env, check=True)  # noqa: S603 - fixed args

    def start(self, name: str, args: list[str], cwd: Path, env: dict[str, str]) -> None:
        log = (self.logs / f"{name}.log").open("w")
        proc = subprocess.Popen(  # noqa: S603 - fixed args
            args, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT
        )
        self.procs.append((name, proc))

    def stop(self, failed: bool) -> None:
        for _, proc in self.procs:
            kill(proc)
        if failed:  # the end of each log, for a failure in CI where the folder is gone
            for name, _ in self.procs:
                lines = (self.logs / f"{name}.log").read_text(errors="replace").splitlines()
                print(f"\n--- last lines of {name}.log ---", *lines[-40:], sep="\n")
        print(f"Logs: {self.logs}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--channel", default="msedge", help='browser channel; "" for Chromium')
    args = parser.parse_args()
    database_url = os.environ.get("FILEMIND_TEST_DATABASE_URL")
    if not database_url:
        sys.exit("Set FILEMIND_TEST_DATABASE_URL to a database this test may wipe.")
    for port in (8000, 4173):
        if not port_free(port):
            sys.exit(f"Port {port} is in use: stop what runs there first.")
    uv, npm, npx = (shutil.which(p) for p in ("uv", "npm", "npx"))
    server, worker, web = ROOT / "server", ROOT / "worker", ROOT / "web"

    ollama = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=ollama.serve_forever, daemon=True).start()
    run = Run(database_url)
    failed = True
    try:
        # A fresh database, as the server tests make it: down to nothing, then up again.
        run.run([uv, "run", "alembic", "downgrade", "base"], server)
        run.run([uv, "run", "alembic", "upgrade", "head"], server)
        run.run([uv, "run", "python", "-m", "app.seed_admin", EMAIL], server)
        run.run([npm, "run", "build"], web)

        uvicorn = [uv, "run", "uvicorn", "app.main:app", "--port", "8000"]
        run.start("server", uvicorn, server, run.server_env)
        until("the server", lambda: httpx.get(f"{SERVER}/api/health").is_success, run.procs)
        api = httpx.Client(base_url=SERVER, timeout=30)
        login = api.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
        api.headers["Authorization"] = f"Bearer {login.raise_for_status().json()['access_token']}"
        token = api.post("/api/admin/workers", json={"name": "e2e"}).raise_for_status().json()
        run.start(
            "worker",
            [sys.executable, "-m", "filemind_worker"],
            worker,
            {
                **BASE_ENV,  # the server's secrets stay with the server
                "FILEMIND_WORKER_SERVER_URL": SERVER,
                "FILEMIND_WORKER_TOKEN": token["token"],
                "FILEMIND_WORKER_CAPABILITIES": "EXTRACT,EMBED,GENERATE,SUMMARIZE",
                "FILEMIND_WORKER_OLLAMA_URL": f"http://127.0.0.1:{ollama.server_port}",
            },
        )
        until("the worker", lambda: api.get("/api/admin/workers").json()[0]["online"], run.procs)
        # vite preview serves the build, and sends /api to the server as the dev server does.
        preview = [npx, "vite", "preview", "--host", "127.0.0.1", "--port", "4173", "--strictPort"]
        run.start("web", preview, web, BASE_ENV)
        until("the web app", lambda: httpx.get(WEB).is_success, run.procs)

        result = subprocess.run(  # noqa: S603 - fixed args
            [npm, "run", "e2e"],
            cwd=web,
            env={
                **BASE_ENV,
                "E2E_BASE_URL": WEB,
                "E2E_EMAIL": EMAIL,
                "E2E_PASSWORD": PASSWORD,
                "E2E_CHANNEL": args.channel,
            },
        )
        failed = result.returncode != 0
        return result.returncode
    finally:
        run.stop(failed)
        ollama.shutdown()


if __name__ == "__main__":
    sys.exit(main())
