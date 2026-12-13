"""GET /metrics: Prometheus metrics for the server, the queue and the workers.

Off unless FILEMIND_METRICS_TOKEN is set; then a scraper sends it as a bearer token. Request
counts and finished tasks are counted in this process, so they start again at 0 after a
restart (Prometheus' rate() allows for that); the rest is read from the database at each scrape.
"""

import hmac
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import queue
from app.api.deps import SettingsDep
from app.db import SessionDep
from app.models import Document, Task, TaskStatus, Worker, WorkerState

REQUESTS = Counter(
    "filemind_http_requests", "HTTP requests answered", ["method", "route", "status"]
)
LATENCY = Histogram(
    "filemind_http_request_duration_seconds",
    "Time to answer an HTTP request (to the end of the stream for streamed answers)",
    ["method", "route"],
)
FINISHED = Counter("filemind_tasks_finished", "Tasks that ended done or dead", ["type", "status"])
TASKS = Gauge("filemind_tasks", "Tasks waiting, running or dead, by type", ["type", "status"])
OLDEST = Gauge("filemind_queue_oldest_seconds", "Age of the oldest waiting task", ["type"])
WORKERS = Gauge("filemind_workers", "Registered workers by status", ["status"])
DOCUMENTS = Gauge("filemind_documents", "Documents by status", ["status"])

router = APIRouter(tags=["metrics"])
_bearer = HTTPBearer(auto_error=False)


def observe(method: str, route: str | None, status_code: int, seconds: float) -> None:
    """Count one answered request. Unknown paths share one label, so scans cannot add series."""
    route = route or "unmatched"
    REQUESTS.labels(method, route, str(status_code)).inc()
    LATENCY.labels(method, route).observe(seconds)


@queue.on_finish
def _finished(session: Session, task: Task) -> None:
    FINISHED.labels(task.type, task.status).inc()


def _read(session: Session, offline_after: timedelta) -> None:
    now = datetime.now(UTC)
    TASKS.clear()
    open_tasks = select(Task.type, Task.status, func.count(), func.min(Task.created_at))
    rows = session.execute(
        open_tasks.where(
            Task.status.in_([TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.DEAD])
        ).group_by(Task.type, Task.status)
    ).all()
    OLDEST.clear()
    for type_, status_, count, oldest in rows:
        TASKS.labels(type_, status_).set(count)
        if status_ == TaskStatus.QUEUED:
            OLDEST.labels(type_).set((now - oldest).total_seconds())
    WORKERS.clear()
    counts = dict.fromkeys(["online", "offline", "draining", "disabled"], 0)
    for state, beat in session.execute(select(Worker.state, Worker.last_heartbeat)).all():
        if state != WorkerState.ACTIVE:
            counts[str(state)] += 1
        else:
            counts["online" if beat and beat > now - offline_after else "offline"] += 1
    for name, count in counts.items():
        WORKERS.labels(name).set(count)
    DOCUMENTS.clear()
    for status_, count in session.execute(
        select(Document.status, func.count()).group_by(Document.status)
    ).all():
        DOCUMENTS.labels(status_).set(count)


@router.get("/metrics", include_in_schema=False)
def metrics(
    session: SessionDep,
    settings: SettingsDep,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Response:
    token = settings.metrics_token
    if not token:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if creds is None or not hmac.compare_digest(creds.credentials.encode(), token.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, headers={"WWW-Authenticate": "Bearer"})
    _read(session, timedelta(seconds=settings.worker_offline_seconds))
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
