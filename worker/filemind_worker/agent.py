"""The worker agent: heartbeat in the background, claim a task, run its handler, report back.

One task runs at a time. Run more worker processes on a machine to get more parallelism.
"""

import logging
import ssl
import threading
from typing import Any

import httpx

from filemind_worker import metrics, ollama
from filemind_worker.capabilities import HANDLERS, PermanentError, TaskContext, generate, ocr
from filemind_worker.config import Settings

log = logging.getLogger("filemind_worker")
MAX_ERROR_CHARS = 4000  # the server refuses longer error messages


class TokenRejected(Exception):
    """The server refused this worker's token: revoked, rotated or disabled."""


class LeaseLost(Exception):
    """The server took the task back (lease expired): stop working on it."""


class Agent:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        unknown = sorted(set(settings.capability_list) - HANDLERS.keys())
        if unknown:
            raise ValueError(f"no handler for capabilities: {', '.join(unknown)}")
        if not settings.capability_list:
            raise ValueError("configure at least one capability")
        if "OCR" in settings.capability_list:  # fail at start, not on the first scanned page
            version = ocr.configure(settings.tesseract_cmd, settings.ocr_lang, settings.ocr_dpi)
            log.info("Tesseract %s, languages: %s", version, settings.ocr_lang)
        chat = {"GENERATE", "SUMMARIZE"} & set(settings.capability_list)
        if chat or "EMBED" in settings.capability_list:
            ollama.configure(settings.ollama_url, settings.ollama_timeout_seconds, transport)
        # Check and load the models now: a cold load takes seconds a waiting user should not.
        if "EMBED" in settings.capability_list:
            ollama.check_model(settings.embedding_model)
            ollama.embed(settings.embedding_model, ["warm-up"])
            log.info("Ollama at %s has %s", settings.ollama_url, settings.embedding_model)
        if chat:
            ollama.check_model(settings.generation_model)
            if (
                "GENERATE" in chat
                and settings.generation_think
                and not ollama.supports_thinking(settings.generation_model)
            ):
                # Ollama would refuse every chat with think on: fail now, not per question.
                raise ValueError(
                    f"{settings.generation_model} cannot think: "
                    "set FILEMIND_WORKER_GENERATION_THINK=false"
                )
            generate.configure(
                settings.generation_model,
                settings.generation_num_ctx,
                settings.generation_max_tokens,
                settings.generation_think,
            )
            ollama.load(settings.generation_model, generate.options())
            log.info("Ollama at %s has %s", settings.ollama_url, settings.generation_model)
        self.settings = settings
        self.capabilities = settings.capability_list
        # Sent with each claim: the server gives this PC no tasks of a capability whose model
        # (the embedding model, or the chat model an admin chose) it lacks.
        self._models = ollama.models() if chat or "EMBED" in self.capabilities else None
        # Last file downloaded, by sha256: the OCR tasks of one scan all need the same file.
        self._file_cache: tuple[str, bytes] | None = None
        self.stop = threading.Event()  # set: claim nothing new, exit after the current task
        self._exited = threading.Event()  # set: the main loop is done; heartbeats may stop
        self._current: int | None = None  # id of the task running now
        # Two clients: the heartbeat thread never waits behind a long task download.
        self._http, self._hb_http = (
            httpx.Client(
                base_url=settings.server_url,
                headers={"Authorization": f"Bearer {settings.token.get_secret_value()}"},
                timeout=settings.timeout_seconds,
                verify=server_trust(settings),
                transport=transport,
            )
            for _ in range(2)
        )

    def _post(self, client: httpx.Client, path: str, body: dict[str, Any]) -> httpx.Response:
        r = client.post(path, json=body)
        if r.status_code == 401:
            raise TokenRejected(r.text)
        return r

    # --- heartbeat -------------------------------------------------------------------------

    def heartbeat(self) -> str:
        """Report liveness and load; extend the lease of the running task. Returns our state."""
        running = [self._current] if self._current is not None else []
        load = metrics.collect()
        if self._models is not None:
            try:
                # An admin may have pulled or removed one. A short wait: a busy or hung Ollama
                # must not hold up the heartbeat, or the running task's lease runs out.
                self._models = ollama.models(timeout=5)
            except Exception as e:  # an odd reply too: keep the last list, still send the beat
                log.warning("Could not list Ollama's models: %s", e)
            load["models"] = self._models
        body = {"capabilities": self.capabilities, "metrics": load, "running": running}
        r = self._post(self._hb_http, "/api/worker/heartbeat", body)
        r.raise_for_status()
        return r.json()["state"]

    def _heartbeat_loop(self) -> None:
        # Keeps beating after stop is set, so the task being finished keeps its lease.
        while not self._exited.wait(self.settings.heartbeat_seconds):
            try:
                self.heartbeat()
            except TokenRejected:
                log.error("Server rejected the worker token; stopping.")
                self.stop.set()
            except httpx.HTTPError as e:
                log.warning("Heartbeat failed (will retry): %s", e)
            except Exception:  # never let this thread die: running tasks would lose their lease
                log.exception("Heartbeat failed unexpectedly (will retry)")

    # --- tasks -----------------------------------------------------------------------------

    def run_once(self) -> bool:
        """Claim and run one task. Returns False when there was nothing to do."""
        body: dict[str, Any] = {"capabilities": self.capabilities}
        if self._models is not None:
            body["models"] = self._models
        r = self._post(self._http, "/api/worker/tasks/claim", body)
        if r.status_code == 204:
            return False
        r.raise_for_status()
        self._execute(r.json())
        return True

    def _execute(self, task: dict[str, Any]) -> None:
        task_id = task["id"]
        log.info("Task %s (%s) started, attempt %s", task_id, task["type"], task["attempts"])
        sha256 = task["payload"].get("file_sha256")
        ctx = TaskContext(
            task_id=task_id,
            fetch_file=lambda: self._fetch_file(task_id, sha256),
            get=lambda name: self._task_get(task_id, name),
            post=lambda name, body: self._task_post(task_id, name, body),
        )
        self._current = task_id
        try:
            result = HANDLERS[task["type"]](task["payload"], ctx)
        except PermanentError as e:
            self._report(task_id, "fail", {"error": _clip(e), "retryable": False})
        except LeaseLost:
            # Not a failure: the asker pressed Stop, or the lease ran out. Nothing to report.
            log.info("Task %s: taken back by the server; stopped", task_id)
        except KeyboardInterrupt:
            # Second Ctrl+C: give the task back now instead of waiting for the lease to expire.
            self._report(task_id, "fail", {"error": "worker stopped", "retryable": True})
            raise
        except Exception as e:  # any other failure may be transient: let another try run it
            log.exception("Task %s failed", task_id)
            self._report(task_id, "fail", {"error": _clip(e), "retryable": True})
        else:
            try:
                self._report(task_id, "complete", {"result": result})
            except httpx.HTTPStatusError as e:
                # The server refused the result (too large, or it could not store it). Say why,
                # instead of letting the lease expire with the cause lost.
                code = e.response.status_code
                error = f"server refused the result: HTTP {code} {e.response.text[:500]}"
                self._report(task_id, "fail", {"error": error, "retryable": code >= 500})
        finally:
            self._current = None

    def _fetch_file(self, task_id: int, sha256: str | None) -> bytes:
        if sha256 and self._file_cache and self._file_cache[0] == sha256:
            return self._file_cache[1]
        r = self._http.get(f"/api/worker/tasks/{task_id}/file")
        if r.status_code == 404:
            raise PermanentError("the server has no file for this task")
        r.raise_for_status()
        if sha256:
            self._file_cache = (sha256, r.content)
        return r.content

    def _task_get(self, task_id: int, name: str) -> Any:
        r = self._http.get(f"/api/worker/tasks/{task_id}/{name}")
        if r.status_code == 410:
            raise PermanentError(r.json().get("detail", "gone"))
        r.raise_for_status()
        return r.json()

    def _task_post(self, task_id: int, name: str, body: dict[str, Any]) -> None:
        r = self._post(self._http, f"/api/worker/tasks/{task_id}/{name}", body)
        if r.status_code == 409:
            raise LeaseLost(f"task {task_id} was taken back by the server")
        r.raise_for_status()

    def _report(self, task_id: int, outcome: str, body: dict[str, Any]) -> None:
        r = self._post(self._http, f"/api/worker/tasks/{task_id}/{outcome}", body)
        if r.status_code == 409:
            log.warning("Task %s: lease lost before reporting; the server requeued it", task_id)
            return
        r.raise_for_status()
        log.info("Task %s %s", task_id, "done" if outcome == "complete" else "failed")

    # --- main loop -------------------------------------------------------------------------

    def run(self) -> None:
        """Run until stop is set. Raises TokenRejected if the token is refused at start."""
        # Workers may boot before the server: wait for it rather than exit.
        while True:
            try:
                state = self.heartbeat()
                break
            except httpx.HTTPError as e:
                log.warning("Server not reachable yet (will retry): %s", e)
                if self.stop.wait(self.settings.poll_seconds):
                    return
        log.info("State: %s. Capabilities: %s", state, ", ".join(self.capabilities))
        threading.Thread(target=self._heartbeat_loop, name="heartbeat", daemon=True).start()
        try:
            while not self.stop.is_set():
                try:
                    worked = self.run_once()
                except TokenRejected:
                    log.error("Server rejected the worker token; stopping.")
                    break
                except httpx.HTTPError as e:
                    log.warning("Server unreachable (will retry): %s", e)
                    worked = False
                if not worked:
                    self.stop.wait(self.settings.poll_seconds)
        finally:
            self._exited.set()
        log.info("Worker stopped.")

    def close(self) -> None:
        self._http.close()
        self._hb_http.close()


def server_trust(settings: Settings) -> ssl.SSLContext | bool:
    """What the server's certificate must be signed by: the CA file if set, else the usual CAs."""
    return ssl.create_default_context(cafile=settings.ca_file) if settings.ca_file else True


def _clip(error: BaseException) -> str:
    return (str(error) or type(error).__name__)[:MAX_ERROR_CHARS]
