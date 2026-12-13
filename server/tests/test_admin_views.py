"""The read-only admin views: worker status, dashboard numbers and the audit log."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app import queue
from app.audit import record
from app.models import Capability, Role, Task, TaskStatus, Worker

CLAIM = "/api/worker/tasks/claim"


@pytest.fixture
def admin(make_user, login):
    make_user("root@corp.lan", Role.ADMIN)
    return login("root@corp.lan")


def register(client, admin, name):
    r = client.post("/api/admin/workers", json={"name": name}, headers=admin)
    return r.json()["worker"], {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.mark.parametrize("path", ["/api/admin/stats", "/api/admin/audit"])
def test_admin_views_need_the_admin_role(client, make_user, login, path):
    make_user("ana@corp.lan")
    assert client.get(path).status_code == 401
    assert client.get(path, headers=login("ana@corp.lan")).status_code == 403


def test_workers_show_online_and_running_tasks(client, db, admin):
    _, busy = register(client, admin, "pc-1")
    register(client, admin, "pc-2")  # never sent a heartbeat
    _, stale = register(client, admin, "pc-3")
    for auth in (busy, stale):
        client.post("/api/worker/heartbeat", json={"capabilities": ["OCR"]}, headers=auth)
    db.execute(
        update(Worker)
        .where(Worker.name == "pc-3")
        .values(last_heartbeat=datetime.now(UTC) - timedelta(seconds=31))
    )
    task = queue.enqueue(db, Capability.OCR, {})
    db.commit()
    assert client.post(CLAIM, json={"capabilities": ["OCR"]}, headers=busy).status_code == 200

    listed = {w["name"]: w for w in client.get("/api/admin/workers", headers=admin).json()}
    assert {n: w["online"] for n, w in listed.items()} == {
        "pc-1": True,
        "pc-2": False,
        "pc-3": False,
    }
    assert [(t["id"], t["type"]) for t in listed["pc-1"]["running"]] == [(task.id, "OCR")]
    assert listed["pc-2"]["running"] == []


def test_stats_count_the_queue_and_the_last_24_hours(client, db, admin):
    w1, auth = register(client, admin, "pc-1")
    register(client, admin, "pc-2")
    retired, _ = register(client, admin, "old-pc")
    client.patch(f"/api/admin/workers/{retired['id']}", json={"state": "disabled"}, headers=admin)
    client.post("/api/worker/heartbeat", json={"capabilities": ["OCR"]}, headers=auth)
    now = datetime.now(UTC)
    tasks = [queue.enqueue(db, Capability.OCR, {}) for _ in range(6)]
    queue.enqueue(db, Capability.GENERATE, {})
    db.flush()
    finished = [
        (TaskStatus.DONE, timedelta(minutes=5)),
        (TaskStatus.DONE, timedelta(minutes=50)),
        (TaskStatus.DEAD, timedelta(hours=2, minutes=1)),
        (TaskStatus.DONE, timedelta(hours=23, minutes=59)),
        (TaskStatus.DONE, timedelta(hours=25)),  # too old to count
    ]
    for task, (status_, ago) in zip(tasks, finished, strict=False):
        task.status, task.finished_at, task.worker_id = status_, now - ago, uuid.UUID(w1["id"])
    tasks[5].status = TaskStatus.RUNNING
    db.commit()

    body = client.get("/api/admin/stats", headers=admin).json()
    assert (body["workers_online"], body["workers_total"]) == (1, 2)
    queue_now = {q["type"]: q for q in body["queue"]}
    assert list(queue_now) == ["EXTRACT", "OCR", "EMBED", "GENERATE", "SUMMARIZE"]
    assert queue_now["OCR"] == {"type": "OCR", "queued": 0, "running": 1, "dead": 1}
    assert queue_now["GENERATE"]["queued"] == 1

    hours = body["throughput"]
    assert len(hours) == 24
    assert hours[23] == {"done": 2, "dead": 0}  # the last 60 minutes
    assert hours[21] == {"done": 0, "dead": 1}
    assert hours[0] == {"done": 1, "dead": 0}
    assert sum(h["done"] + h["dead"] for h in hours) == 4
    assert body["per_worker"] == [{"name": "pc-1", "done": 3, "dead": 1}]


def test_audit_log_filters_and_pages(client, db, admin, make_user):
    ana = make_user("ana@corp.lan")
    for action in ("doc.upload", "doc.delete", "doc_x", "auth.login_failed"):
        record(db, action, actor_id=ana.id if action != "auth.login_failed" else None)
    db.commit()

    def actions(**params):
        r = client.get("/api/admin/audit", params=params, headers=admin)
        assert r.status_code == 200, r.text
        return [e["action"] for e in r.json()]

    assert actions(action="doc.") == ["doc.delete", "doc.upload"]  # "." is not a wildcard
    assert actions(action="doc_") == ["doc_x"]  # nor is "_"
    assert actions(actor_id=str(ana.id), limit=2) == ["doc_x", "doc.delete"]
    page = client.get("/api/admin/audit", params={"limit": 2}, headers=admin).json()
    more = actions(before=page[-1]["id"], action="doc")
    assert more == ["doc.delete", "doc.upload"]
    [entry] = [e for e in page if e["action"] == "doc_x"]
    assert entry["actor_email"] == "ana@corp.lan"
    future = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    assert actions(since=future) == []
    assert "auth.login" in actions(until=future)  # the admin's own sign-in
    assert client.get("/api/admin/audit?limit=501", headers=admin).status_code == 422


def test_stats_ignore_queued_tasks_with_no_worker(client, db, admin):
    queue.enqueue(db, Capability.EMBED, {})
    db.execute(update(Task).values(status=TaskStatus.DONE, finished_at=datetime.now(UTC)))
    db.commit()
    body = client.get("/api/admin/stats", headers=admin).json()
    assert body["per_worker"] == []
    assert body["throughput"][23] == {"done": 1, "dead": 0}


def test_stats_skip_a_task_that_finished_after_the_request_began(client, db, admin):
    # A worker can finish a task between stats() reading the clock and running its queries.
    queue.enqueue(db, Capability.OCR, {})
    later = datetime.now(UTC) + timedelta(minutes=1)
    db.execute(update(Task).values(status=TaskStatus.DONE, finished_at=later))
    db.commit()
    r = client.get("/api/admin/stats", headers=admin)
    assert r.status_code == 200
    assert sum(h["done"] for h in r.json()["throughput"]) == 0
