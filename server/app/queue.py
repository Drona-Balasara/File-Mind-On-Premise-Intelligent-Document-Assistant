"""Postgres task queue: claim with SKIP LOCKED, leases extended by heartbeat, bounded retries.

Functions here change the session but never commit: the caller owns the transaction.
"""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import case, select, update
from sqlalchemy.orm import Session

from app.models import Capability, Task, TaskStatus, Worker, WorkerState


def enqueue(
    session: Session,
    capability: Capability,
    payload: dict[str, Any] | None = None,
    *,
    priority: int = 10,
    max_attempts: int = 3,
) -> Task:
    task = Task(
        type=capability,
        payload=payload or {},
        priority=priority,
        max_attempts=max_attempts,
    )
    session.add(task)
    return task


def requeue_expired(session: Session, now: datetime | None = None) -> int:
    """Put tasks whose lease ran out back in the queue, or mark them dead when out of attempts."""
    now = now or datetime.now(UTC)
    out_of_attempts = Task.attempts >= Task.max_attempts
    result = session.execute(
        update(Task)
        .where(Task.status == TaskStatus.RUNNING, Task.lease_until < now)
        .values(
            status=case((out_of_attempts, TaskStatus.DEAD.value), else_=TaskStatus.QUEUED.value),
            finished_at=case((out_of_attempts, now), else_=None),
            worker_id=None,
            lease_until=None,
            error="lease expired",
        )
    )
    return result.rowcount


def claim_next(
    session: Session, worker: Worker, capabilities: Iterable[Capability], lease: timedelta
) -> Task | None:
    """Lease the most urgent queued task this worker can run, or return None."""
    if worker.state != WorkerState.ACTIVE:
        return None
    now = datetime.now(UTC)
    requeue_expired(session, now)
    # SKIP LOCKED: concurrent claims pass over rows another transaction holds,
    # so no task is handed out twice and claimers never wait on each other.
    task = session.scalar(
        select(Task)
        .where(Task.status == TaskStatus.QUEUED, Task.type.in_(list(capabilities)))
        .order_by(Task.priority, Task.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if task is None:
        return None
    task.status = TaskStatus.RUNNING
    task.worker_id = worker.id
    task.lease_until = now + lease
    task.attempts += 1
    task.started_at = now
    return task


def leased_task(session: Session, worker: Worker, task_id: int) -> Task | None:
    """The running task with this id, if this worker still holds it (row locked)."""
    return session.scalar(
        select(Task)
        .where(
            Task.id == task_id,
            Task.worker_id == worker.id,
            Task.status == TaskStatus.RUNNING,
        )
        .with_for_update()
    )


def complete(task: Task, result: dict[str, Any]) -> None:
    task.status = TaskStatus.DONE
    task.result = result
    task.lease_until = None
    task.finished_at = datetime.now(UTC)


def fail(task: Task, error: str, *, retryable: bool) -> None:
    if retryable and task.attempts < task.max_attempts:
        task.status = TaskStatus.QUEUED
        task.worker_id = None
    else:
        task.status = TaskStatus.DEAD
        task.finished_at = datetime.now(UTC)
    task.error = error
    task.lease_until = None


def heartbeat(session: Session, worker: Worker, metrics: dict[str, Any], lease: timedelta) -> None:
    """Record the worker as alive and extend the lease on every task it is running."""
    now = datetime.now(UTC)
    worker.last_heartbeat = now
    worker.metrics = metrics
    session.execute(
        update(Task)
        .where(Task.worker_id == worker.id, Task.status == TaskStatus.RUNNING)
        .values(lease_until=now + lease)
    )


def retry_dead(task: Task) -> None:
    """Admin action: give a dead task a fresh set of attempts."""
    task.status = TaskStatus.QUEUED
    task.attempts = 0
    task.worker_id = None
    task.finished_at = None
