"""Lease-recovery demo: a worker dies in the middle of a task, and another worker finishes it.

It starts worker demo-a on this PC, uploads a generated handbook and asks for its summary.
While demo-a summarizes a part, the demo kills it outright, as a power cut would: no report,
no goodbye. Then demo-b starts. The server hears nothing more from demo-a, so the part's lease
runs out (60 s by default), the task goes back in the queue, and demo-b runs it as its second
attempt. Nothing is lost, and nothing is done twice.

Needs the Main Server, an admin account, and Ollama on this PC with the chat and embedding
models. Stop the other workers first, so demo-a and demo-b are the only ones. Run it from
worker/, whose packages it uses:

    cd worker
    uv run python ../scripts/demo_lease_recovery.py --admin admin@example.com

The password is asked for, or read from FILEMIND_DEMO_PASSWORD. Workers demo-a and demo-b are
registered on the first run, and disabled again at the end. Their logs go to a new folder in
the temp folder that only you can read.
"""

import argparse
import getpass
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import psutil

WORKER_DIR = Path(__file__).resolve().parents[1] / "worker"
CAPABILITIES = "EXTRACT,EMBED,SUMMARIZE"
TOPICS = [
    "safety briefings",
    "vehicle checks",
    "site access",
    "first aid",
    "radio use",
    "waste handling",
    "night work",
    "visitor escort",
    "tool loans",
    "incident reports",
    "weather stops",
    "shift handover",
]
START = time.monotonic()
PASSWORD_ENV = "FILEMIND_DEMO_PASSWORD"  # noqa: S105 - the variable's name, not a password


def say(message: str) -> None:
    print(f"[{time.monotonic() - START:6.1f} s] {message}", flush=True)


def handbook() -> bytes:
    """About 16,000 characters: two parts to summarize, then one step to combine them."""
    lines = [f"Northwind Field Handbook (demo copy {time.strftime('%Y-%m-%d %H:%M:%S')})"]
    for i, topic in enumerate(TOPICS, 1):
        rules = " ".join(
            f"Rule {i}.{j}: crews follow step {j} of the {topic} procedure and note it in the "
            "site log before the shift ends."
            for j in range(1, 12)
        )
        lines.append(f"\nSection {i}: {topic.capitalize()}\n{rules}")
    return "\n".join(lines).encode()


def until(what: str, check, timeout: float = 300, every: float = 0.5):
    """Poll check() until it returns something truthy."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(every)
    raise SystemExit(f"Gave up waiting for {what} after {timeout:.0f} s")


class Demo:
    def __init__(self, server: str, admin: str, password: str):
        self.server = server
        self.api = httpx.Client(base_url=server, timeout=30)
        r = self.api.post("/api/auth/login", json={"email": admin, "password": password})
        r.raise_for_status()
        self.api.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
        self.procs: list[subprocess.Popen] = []
        # A new folder with a random name, readable only by you: on a shared PC nobody else can
        # read the logs, or plant a link where a log will be written.
        self.logs = Path(tempfile.mkdtemp(prefix="filemind-demo-"))

    def worker(self, name: str) -> dict:
        return next((w for w in self.get("/api/admin/workers") if w["name"] == name), {})

    def get(self, path: str, **params):
        r = self.api.get(path, params=params)
        r.raise_for_status()
        return r.json()

    def token(self, name: str) -> str:
        """A fresh token for a demo worker, registering it the first time."""
        r = self.api.post("/api/admin/workers", json={"name": name})
        if r.status_code == 409:  # registered by an earlier run: new token, back to active
            worker_id = self.worker(name)["id"]
            self.api.patch(f"/api/admin/workers/{worker_id}", json={"state": "active"})
            r = self.api.post(f"/api/admin/workers/{worker_id}/token")
        r.raise_for_status()
        return r.json()["token"]

    def start(self, name: str) -> subprocess.Popen:
        env = {
            **{k: v for k, v in os.environ.items() if k != PASSWORD_ENV},  # workers never need it
            "FILEMIND_WORKER_SERVER_URL": self.server,
            "FILEMIND_WORKER_TOKEN": self.token(name),
            "FILEMIND_WORKER_CAPABILITIES": CAPABILITIES,
        }
        log = self.logs / f"{name}.log"
        proc = subprocess.Popen(
            [sys.executable, "-m", "filemind_worker"],
            cwd=WORKER_DIR,
            env=env,
            stdout=log.open("w"),
            stderr=subprocess.STDOUT,
        )
        self.procs.append(proc)
        until(f"{name} to come online", lambda: self.worker(name).get("online"), timeout=120)
        say(f"{name} is online (log: {log})")
        return proc

    def task(self, task_id: int) -> dict:
        return next(t for t in self.get("/api/admin/tasks", limit=500) if t["id"] == task_id)

    def run(self) -> None:
        a = self.start("demo-a")
        names = {self.worker("demo-a")["id"]: "demo-a"}
        files = {"file": ("northwind-handbook.txt", handbook(), "text/plain")}
        r = self.api.post("/api/documents", files=files)
        r.raise_for_status()
        doc = r.json()["id"]
        say("Uploaded northwind-handbook.txt")
        until(
            "the handbook to be read",
            lambda: self.get(f"/api/documents/{doc}")["status"] == "ready",
        )
        r = self.api.post(f"/api/documents/{doc}/summary")
        r.raise_for_status()
        say(f"Asked for its summary: {r.json()['parts']} parts to summarize, then one to combine")

        def running_on_a():
            tasks = self.get("/api/admin/tasks", status="running")
            return next(
                (t for t in tasks if t["type"] == "SUMMARIZE" and t["worker_id"] in names), None
            )

        victim = until("demo-a to start a part", running_on_a)
        say(f"demo-a is summarizing task #{victim['id']} (attempt {victim['attempts']})")
        kill(a)  # no report and no lease given back
        killed = time.monotonic()
        say("Killed demo-a mid-task, like a power cut")

        self.start("demo-b")
        names[self.worker("demo-b")["id"]] = "demo-b"
        seen = set()
        while True:
            t = self.task(victim["id"])
            step = (t["status"], t["worker_id"], t["attempts"])
            if step not in seen:
                seen.add(step)
                if t["status"] == "queued":
                    lost = time.monotonic() - killed
                    say(
                        f"The lease ran out {lost:.0f} s after the kill: #{t['id']} is queued again"
                    )
                elif t["status"] == "running" and names.get(t["worker_id"]) == "demo-b":
                    after = time.monotonic() - killed
                    say(
                        f"demo-b took #{t['id']} {after:.0f} s after the kill, as attempt "
                        f"{t['attempts']} (the server's note: {t['error']})"
                    )
                elif t["status"] == "done":
                    say(f"#{t['id']} is done, by {names.get(t['worker_id'], 'another worker')}")
                    break
                elif t["status"] == "dead":
                    raise SystemExit(f"#{t['id']} failed: {t['error']}")
            time.sleep(0.5)

        summary = until(
            "the summary",
            lambda: (s := self.get(f"/api/documents/{doc}/summary"))["status"] != "pending" and s,
        )
        if summary["status"] != "done":
            raise SystemExit(f"The summary failed: {summary['error']}")
        pcs = f"{summary['workers']} PC{'' if summary['workers'] == 1 else 's'}"
        say(f"Summary ready: {summary['parts']} parts on {pcs}, nothing lost:\n")
        print(summary["summary"])
        self.api.delete(f"/api/documents/{doc}")

    def stop(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                kill(proc)
        for name in ("demo-a", "demo-b"):
            if worker_id := self.worker(name).get("id"):
                self.api.patch(f"/api/admin/workers/{worker_id}", json={"state": "disabled"})


def kill(proc: subprocess.Popen) -> None:
    """Kill a worker and its child processes at once (on Windows a venv's python is two)."""
    parent = psutil.Process(proc.pid)
    for p in [*parent.children(recursive=True), parent]:
        p.kill()
    proc.wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--server", default="http://127.0.0.1:8000")
    parser.add_argument("--admin", required=True, help="an admin's email")
    args = parser.parse_args()
    password = os.environ.get(PASSWORD_ENV) or getpass.getpass("Admin password: ")
    demo = Demo(args.server, args.admin, password)
    try:
        demo.run()
    finally:
        demo.stop()


if __name__ == "__main__":
    main()
