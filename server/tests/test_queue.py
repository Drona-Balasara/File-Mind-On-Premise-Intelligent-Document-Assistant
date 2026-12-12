import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import queue
from app.core.security import new_token
from app.models import Capability, Task, TaskStatus, Worker, WorkerState

LEASE = timedelta(seconds=60)
ALL = list(Capability)


@pytest.fixture
def make_worker(db):
    def _make(name: str, state: WorkerState = WorkerState.ACTIVE) -> Worker:
        worker = Worker(name=name, token_hash=new_token()[1], state=state)
        db.add(worker)
        db.commit()
        return worker

    return _make


def test_claim_takes_lowest_priority_number_then_oldest(db, make_worker):
    w = make_worker("w1")
    bulk = queue.enqueue(db, Capability.EMBED, {"n": 1})
    bulk2 = queue.enqueue(db, Capability.EMBED, {"n": 2})
    urgent = queue.enqueue(db, Capability.EMBED, {"n": 3}, priority=0)
    db.commit()

    order = [queue.claim_next(db, w, ALL, LEASE).id for _ in range(3)]
    assert order == [urgent.id, bulk.id, bulk2.id]
    assert queue.claim_next(db, w, ALL, LEASE) is None


def test_claim_matches_capability_and_sets_lease(db, make_worker):
    w = make_worker("w1")
    ocr = queue.enqueue(db, Capability.OCR)
    db.commit()

    assert queue.claim_next(db, w, [Capability.EMBED], LEASE) is None
    task = queue.claim_next(db, w, [Capability.OCR], LEASE)
    assert task.id == ocr.id
    assert task.status == TaskStatus.RUNNING
    assert task.worker_id == w.id
    assert task.attempts == 1
    assert task.lease_until > datetime.now(UTC)


@pytest.mark.parametrize("state", [WorkerState.DRAINING, WorkerState.DISABLED])
def test_inactive_worker_gets_no_tasks(db, make_worker, state):
    w = make_worker("w1", state)
    queue.enqueue(db, Capability.OCR)
    db.commit()
    assert queue.claim_next(db, w, ALL, LEASE) is None


def test_expired_lease_requeues_then_dead_letters(db, make_worker):
    w = make_worker("w1")
    task = queue.enqueue(db, Capability.OCR, max_attempts=2)
    db.commit()
    later = datetime.now(UTC) + LEASE * 2

    queue.claim_next(db, w, ALL, LEASE)
    assert queue.requeue_expired(db, later) == 1
    db.refresh(task)
    assert (task.status, task.worker_id, task.error) == (TaskStatus.QUEUED, None, "lease expired")

    queue.claim_next(db, w, ALL, LEASE)
    queue.requeue_expired(db, later)
    db.refresh(task)
    assert task.status == TaskStatus.DEAD
    assert task.finished_at is not None


def test_heartbeat_extends_only_the_tasks_the_worker_reports(db, make_worker):
    w = make_worker("w1")
    queue.enqueue(db, Capability.OCR)
    queue.enqueue(db, Capability.OCR)
    db.commit()
    reported = queue.claim_next(db, w, ALL, timedelta(seconds=30))
    forgotten = queue.claim_next(db, w, ALL, timedelta(seconds=30))
    before = forgotten.lease_until

    queue.heartbeat(db, w, {"cpu": 12}, LEASE, running=[reported.id])
    db.refresh(reported)
    db.refresh(forgotten)
    assert reported.lease_until > before + timedelta(seconds=20)
    assert forgotten.lease_until == before
    assert w.metrics == {"cpu": 12}
    assert w.last_heartbeat is not None


def test_any_heartbeat_requeues_expired_tasks(db, make_worker):
    gone, alive = make_worker("w1"), make_worker("w2")
    task = queue.enqueue(db, Capability.OCR)
    db.commit()
    queue.claim_next(db, gone, ALL, timedelta(seconds=-1))  # lease already over
    db.commit()

    queue.heartbeat(db, alive, {}, LEASE)
    db.refresh(task)
    assert (task.status, task.worker_id) == (TaskStatus.QUEUED, None)


def test_release_worker_requeues_its_tasks(db, make_worker):
    w = make_worker("w1")
    task = queue.enqueue(db, Capability.OCR)
    db.commit()
    queue.claim_next(db, w, ALL, LEASE)
    assert queue.release_worker(db, w) == 1
    db.refresh(task)
    assert (task.status, task.error) == (TaskStatus.QUEUED, "worker disabled")


def test_fail_retries_until_attempts_run_out(db, make_worker):
    w = make_worker("w1")
    task = queue.enqueue(db, Capability.OCR, max_attempts=2)
    db.commit()

    queue.fail(db, queue.claim_next(db, w, ALL, LEASE), "boom", retryable=True)
    assert task.status == TaskStatus.QUEUED
    queue.fail(db, queue.claim_next(db, w, ALL, LEASE), "boom again", retryable=True)
    assert (task.status, task.error) == (TaskStatus.DEAD, "boom again")

    queue.retry_dead(task)
    assert (task.status, task.attempts) == (TaskStatus.QUEUED, 0)


def test_non_retryable_failure_is_dead_at_once(db, make_worker):
    w = make_worker("w1")
    task = queue.enqueue(db, Capability.OCR)
    db.commit()
    queue.fail(db, queue.claim_next(db, w, ALL, LEASE), "corrupt file", retryable=False)
    assert task.status == TaskStatus.DEAD


def test_only_the_holder_can_report_on_a_task(db, make_worker):
    w1, w2 = make_worker("w1"), make_worker("w2")
    task = queue.enqueue(db, Capability.OCR)
    db.commit()
    queue.claim_next(db, w1, ALL, LEASE)
    assert queue.leased_task(db, w2, task.id) is None
    assert queue.leased_task(db, w1, task.id) is task


def test_concurrent_workers_never_claim_a_task_twice(db, engine, make_worker):
    workers = [make_worker(f"w{i}") for i in range(4)]
    for i in range(200):
        queue.enqueue(db, Capability.EMBED, {"i": i})
    db.commit()

    claimed: dict[str, list[int]] = {w.name: [] for w in workers}
    start = threading.Barrier(len(workers))

    def run(worker: Worker) -> None:
        with Session(engine) as session:
            worker = session.get(Worker, worker.id)
            start.wait()
            while task := queue.claim_next(session, worker, ALL, LEASE):
                claimed[worker.name].append(task.id)
                session.commit()  # each claim is its own transaction, as over HTTP

    threads = [threading.Thread(target=run, args=(w,)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    ids = [i for per_worker in claimed.values() for i in per_worker]
    assert len(ids) == 200
    assert len(set(ids)) == 200
    db.expire_all()
    statuses = set(db.scalars(select(Task.status)))
    assert statuses == {TaskStatus.RUNNING}
