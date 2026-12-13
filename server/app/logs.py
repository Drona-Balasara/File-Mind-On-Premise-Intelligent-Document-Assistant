"""Logs: one line per request, each line tagged with the request's id, as JSON in production.

Every request gets an id: the X-Request-ID it came with, when that is a short plain token,
else a new one. The response carries it back, and every log line written while the request
runs names it, so one id finds everything a request did.
"""

import json
import logging
import re
import time
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import metrics

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_VALID_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")  # nothing that could forge a log line
_access = logging.getLogger("app.access")
_log = logging.getLogger(__name__)
# Each idle worker claims every second, and an answer posts progress several times a second:
# their successful calls would bury the rest. Errors on these routes still log at INFO.
_QUIET = {
    "/api/health",
    "/api/worker/heartbeat",
    "/api/worker/tasks/claim",
    "/api/worker/tasks/{task_id}/progress",
}


class _RequestId(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id.get()
        return True


class JsonFormatter(logging.Formatter):
    # Attributes every LogRecord has; anything else was passed with extra= and is logged too.
    _SKIP = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "request_id"}
    _SKIP.add("color_message")  # uvicorn's copy of the message with terminal colours

    def format(self, record: logging.LogRecord) -> str:
        line = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if getattr(record, "request_id", None):
            line["request_id"] = record.request_id
        line.update((k, v) for k, v in vars(record).items() if k not in self._SKIP)
        if record.exc_info:
            line["error"] = self.formatException(record.exc_info)
        return json.dumps(line, default=str)


def setup(as_json: bool) -> None:
    """Send the app's and uvicorn's logs through one handler, as JSON or as plain text."""
    handler = logging.StreamHandler()
    handler.addFilter(_RequestId())
    handler.setFormatter(
        JsonFormatter()
        if as_json
        else logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s")
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True
    # The access line below carries the request id; uvicorn's own would repeat it without.
    logging.getLogger("uvicorn.access").disabled = True


class RequestLog:
    """ASGI middleware: give the request an id, return it, then log and count the request.

    It also answers an unhandled error: Starlette would, from outside this middleware, where
    the id is gone. So the traceback and the 500 both carry the id.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        given = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        rid = given if _VALID_ID.fullmatch(given) else uuid.uuid4().hex
        token = request_id.set(rid)
        start = time.perf_counter()
        status = 500  # unless a response starts
        started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status, started
            if message["type"] == "http.response.start":
                status, started = message["status"], True
                message["headers"] = [*message.get("headers", []), (b"x-request-id", rid.encode())]
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            _log.exception("Unhandled error in %s %s", scope["method"], scope["path"])
            if not started:  # else the client sees the response cut short
                headers = [(b"content-type", b"text/plain; charset=utf-8")]
                await send_with_id(
                    {"type": "http.response.start", "status": 500, "headers": headers}
                )
                await send_with_id({"type": "http.response.body", "body": b"Internal Server Error"})
        finally:
            seconds = time.perf_counter() - start
            route = getattr(scope.get("route"), "path", None)  # /api/documents/{document_id}
            metrics.observe(scope["method"], route, status, seconds)
            # The path only: query strings can hold what people searched for.
            _access.log(
                logging.DEBUG if status < 400 and route in _QUIET else logging.INFO,
                "%s %s %s",
                scope["method"],
                scope["path"],
                status,
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status,
                    "ms": round(seconds * 1000, 1),
                },
            )
            request_id.reset(token)
