"""Postgres task queue: claim with SKIP LOCKED, leases extended by heartbeat, bounded retries.

Functions here change the session but never commit: the caller owns the transaction.
Code that must react when a task finishes (done or dead) registers with @on_finish.
"""

import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Row, case, exists, func, or_, select, true, update
from sqlalchemy.orm import Session

from app.models import Capability, Task, TaskStatus, Worker, WorkerState

FinishHook = Callable[[Session, Task], None]
_finish_hooks: list[FinishHook] = []


def on_finish(hook: FinishHook) -> FinishHook:
    """Register a hook run in the same transaction whenever a task becomes done or dead."""
    _finish_hooks.append(hook)
    return hook


def _finished(session: Session, task: Task) -> None:
    for hook in _finish_hooks:
        hook(session, task)


def enqueue(
    session: Session,
    capability: Capability,
    payload: dict[str, Any] | None = None,
    *,
    priority: int = 10,
    max_attempts: int = 3,
    document_id: uuid.UUID | None = None,
) -> Task:
    task = Task(
        type=capability,
        payload=payload or {},
        priority=priority,
        max_attempts=max_attempts,
        document_id=document_id,
    )
    session.add(task)
    return task


def _lock_running(session: Session, *where: ColumnElement[bool]) -> list[int]:
    """Lock matching running tasks in id order, skipping rows another transaction holds.

    Every bulk change to running tasks goes through here. Locking in one order and never
    waiting (SKIP LOCKED) means claims, heartbeats and admin actions cannot deadlock.
    """
    query = (
        select(Task.id)
        .where(Task.status == TaskStatus.RUNNING, *where)
        .order_by(Task.id)
        .with_for_update(skip_locked=True)
    )
    return list(session.scalars(query))


def _requeue(session: Session, ids: list[int], now: datetime, error: str) -> int:
    """Put tasks back in the queue, or mark them dead when they are out of attempts."""
    if not ids:
        return 0
    out_of_attempts = Task.attempts >= Task.max_attempts
    changed = session.scalars(
        update(Task)
        .where(Task.id.in_(ids))
        .values(
            status=case((out_of_attempts, TaskStatus.DEAD.value), else_=TaskStatus.QUEUED.value),
            finished_at=case((out_of_attempts, now), else_=None),
            worker_id=None,
            lease_until=None,
            error=error,
        )
        .returning(Task)
    ).all()
    for task in changed:
        if task.status == TaskStatus.DEAD:
            _finished(session, task)
    return len(ids)


def requeue_expired(session: Session, now: datetime | None = None) -> int:
    """Requeue every task whose lease ran out. Runs on each claim and heartbeat."""
    now = now or datetime.now(UTC)
    return _requeue(session, _lock_running(session, Task.lease_until < now), now, "lease expired")


def release_worker(session: Session, worker: Worker) -> int:
    """Requeue everything a worker is running, e.g. when an admin disables it."""
    ids = _lock_running(session, Task.worker_id == worker.id)
    return _requeue(session, ids, datetime.now(UTC), "worker disabled")


def claim_next(
    session: Session,
    worker: Worker,
    capabilities: Iterable[Capability],
    lease: timedelta,
    *,
    defer: Iterable[str] = (),
    grace: timedelta = timedelta(0),
) -> Task | None:
    """Lease the most urgent queued task this worker can run, or return None.

    defer: capabilities whose tasks this worker takes only once they waited grace, because a
    stronger worker is free for them (see scheduling.py).
    """
    if worker.state != WorkerState.ACTIVE:
        return None
    now = datetime.now(UTC)
    requeue_expired(session, now)
    defer = list(defer)
    # SKIP LOCKED: concurrent claims pass over rows another transaction holds,
    # so no task is handed out twice and claimers never wait on each other.
    task = session.scalar(
        select(Task)
        .where(
            Task.status == TaskStatus.QUEUED,
            Task.type.in_(list(capabilities)),
            or_(Task.type.not_in(defer), Task.created_at < now - grace) if defer else true(),
        )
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


def complete(session: Session, task: Task, result: dict[str, Any]) -> None:
    task.status = TaskStatus.DONE
    task.result = result
    task.lease_until = None
    task.finished_at = datetime.now(UTC)
    _finished(session, task)


def fail(session: Session, task: Task, error: str, *, retryable: bool) -> None:
    task.error = error
    task.lease_until = None
    if retryable and task.attempts < task.max_attempts:
        task.status = TaskStatus.QUEUED
        task.worker_id = None
    else:
        task.status = TaskStatus.DEAD
        task.finished_at = datetime.now(UTC)
        _finished(session, task)


def heartbeat(
    session: Session,
    worker: Worker,
    metrics: dict[str, Any],
    lease: timedelta,
    running: Iterable[int] = (),
) -> None:
    """Record the worker as alive and extend the leases of the tasks it says it is running.

    Only listed tasks are extended. A task the worker lost track of (lost claim response,
    restart, dead job thread) is not listed, so its lease runs out and it is requeued.
    """
    now = datetime.now(UTC)
    worker.last_heartbeat = now
    worker.metrics = metrics
    ids = _lock_running(session, Task.worker_id == worker.id, Task.id.in_(list(running)))
    if ids:
        session.execute(update(Task).where(Task.id.in_(ids)).values(lease_until=now + lease))
    requeue_expired(session, now)


def retry_dead(task: Task) -> None:
    """Admin action: give a dead task a fresh set of attempts."""
    task.status = TaskStatus.QUEUED
    task.attempts = 0
    task.worker_id = None
    task.finished_at = None


def worker_online(
    session: Session, capability: Capability, within: timedelta, model: str | None = None
) -> bool:
    """Whether an active worker with this capability (and model, if given) beat recently."""
    recent = datetime.now(UTC) - within
    return bool(
        session.scalar(
            select(
                exists().where(
                    Worker.state == WorkerState.ACTIVE,
                    Worker.capabilities.contains([capability.value]),
                    Worker.last_heartbeat > recent,
                    # A worker that does not report its models is not checked, as in claim.
                    or_(
                        ~Worker.metrics.has_key("models"),
                        Worker.metrics.contains({"models": [model]}),
                    )
                    if model
                    else true(),
                )
            )
        )
    )


def unsettled(session: Session) -> list[Row]:
    """Queued, running and dead tasks: (type, status, count, oldest created_at) per pair."""
    return session.execute(
        select(Task.type, Task.status, func.count(), func.min(Task.created_at))
        .where(Task.status.in_([TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.DEAD]))
        .group_by(Task.type, Task.status)
    ).all()
