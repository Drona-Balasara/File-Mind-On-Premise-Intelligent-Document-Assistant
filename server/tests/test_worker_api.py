import io
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app import queue, storage
from app.core.config import get_settings
from app.models import Capability, Role, Task, TaskStatus

CLAIM = "/api/worker/tasks/claim"
OCR_ONLY = {"capabilities": ["OCR"]}


@pytest.fixture
def admin(make_user, login):
    make_user("root@corp.lan", Role.ADMIN)
    return login("root@corp.lan")


@pytest.fixture
def new_worker(client, admin):
    """Register a worker through the admin API; return (worker json, auth headers)."""

    def _new(name: str = "w1") -> tuple[dict, dict[str, str]]:
        r = client.post("/api/admin/workers", json={"name": name}, headers=admin)
        assert r.status_code == 201, r.text
        body = r.json()
        return body["worker"], {"Authorization": f"Bearer {body['token']}"}

    return _new


def enqueue(db, capability=Capability.OCR, **kw) -> Task:
    task = queue.enqueue(db, capability, {"doc": 1}, **kw)
    db.commit()
    return task


def test_worker_admin_needs_admin_role(client, make_user, login):
    make_user("ana@corp.lan")
    employee = login("ana@corp.lan")
    assert client.get("/api/admin/workers", headers=employee).status_code == 403
    assert (
        client.post("/api/admin/workers", json={"name": "x"}, headers=employee).status_code == 403
    )


def test_register_worker_and_heartbeat(client, admin, new_worker):
    worker, auth = new_worker("pc-1.gpu")
    assert worker["state"] == "active"

    r = client.post(
        "/api/worker/heartbeat",
        json={"capabilities": ["OCR", "EMBED"], "metrics": {"cpu": 30, "vram_free_mb": 4100}},
        headers=auth,
    )
    assert r.status_code == 200
    assert r.json() == {"state": "active", "lease_seconds": 60}

    [listed] = client.get("/api/admin/workers", headers=admin).json()
    assert listed["capabilities"] == ["OCR", "EMBED"]
    assert listed["metrics"]["vram_free_mb"] == 4100
    assert listed["last_heartbeat"] is not None
    dup = client.post("/api/admin/workers", json={"name": "pc-1.gpu"}, headers=admin)
    assert dup.status_code == 409


def test_worker_endpoints_reject_bad_tokens(client, make_user, login):
    make_user("ana@corp.lan")
    user_jwt = login("ana@corp.lan")  # a user token is not a worker token
    for headers in [{}, {"Authorization": "Bearer fmw_nope"}, user_jwt]:
        assert client.post(CLAIM, json=OCR_ONLY, headers=headers).status_code == 401


def test_claim_complete_cycle(client, db, admin, new_worker):
    _, auth = new_worker()
    assert client.post(CLAIM, json=OCR_ONLY, headers=auth).status_code == 204

    task = enqueue(db)
    r = client.post(CLAIM, json=OCR_ONLY, headers=auth)
    assert r.status_code == 200
    assert (r.json()["id"], r.json()["status"], r.json()["payload"]) == (
        task.id,
        "running",
        {"doc": 1},
    )

    done = f"/api/worker/tasks/{task.id}/complete"
    assert client.post(done, json={"result": {"pages": 3}}, headers=auth).status_code == 204
    assert client.post(done, json={}, headers=auth).status_code == 409  # already finished

    [row] = client.get("/api/admin/tasks?status=done", headers=admin).json()
    assert (row["id"], row["result"]) == (task.id, {"pages": 3})
    assert client.get("/api/admin/tasks?status=queued", headers=admin).json() == []


def test_failed_task_goes_dead_and_admin_can_retry(client, db, admin, new_worker):
    _, auth = new_worker()
    task = enqueue(db)
    client.post(CLAIM, json=OCR_ONLY, headers=auth)
    r = client.post(
        f"/api/worker/tasks/{task.id}/fail",
        json={"error": "unreadable scan", "retryable": False},
        headers=auth,
    )
    assert r.status_code == 204

    retry = f"/api/admin/tasks/{task.id}/retry"
    r = client.post(retry, headers=admin)
    assert (r.status_code, r.json()["status"], r.json()["attempts"]) == (200, "queued", 0)
    assert client.post(retry, headers=admin).status_code == 409  # only dead tasks
    assert client.post("/api/admin/tasks/999999/retry", headers=admin).status_code == 404


def test_dead_worker_task_is_finished_by_another(client, db, new_worker):
    _, crashed = new_worker("w1")
    _, healthy = new_worker("w2")
    task = enqueue(db)
    assert client.post(CLAIM, json=OCR_ONLY, headers=crashed).json()["id"] == task.id

    # w1 stops heartbeating; its lease runs out.
    db.execute(update(Task).values(lease_until=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()

    r = client.post(CLAIM, json=OCR_ONLY, headers=healthy)
    assert (r.json()["id"], r.json()["attempts"]) == (task.id, 2)
    late = client.post(f"/api/worker/tasks/{task.id}/complete", json={}, headers=crashed)
    assert late.status_code == 409
    ok = client.post(f"/api/worker/tasks/{task.id}/complete", json={}, headers=healthy)
    assert ok.status_code == 204


def test_drain_disable_and_token_rotation(client, db, admin, new_worker):
    worker, auth = new_worker()
    enqueue(db)
    state = f"/api/admin/workers/{worker['id']}"

    assert client.patch(state, json={"state": "draining"}, headers=admin).status_code == 200
    assert client.post("/api/worker/heartbeat", json={}, headers=auth).json()["state"] == "draining"
    assert client.post(CLAIM, json=OCR_ONLY, headers=auth).status_code == 204

    client.patch(state, json={"state": "active"}, headers=admin)
    task_id = client.post(CLAIM, json=OCR_ONLY, headers=auth).json()["id"]
    hb = client.post("/api/worker/heartbeat", json={"running": [task_id]}, headers=auth)
    assert hb.status_code == 200

    # Disabling refuses the token and puts its running task straight back in the queue.
    assert client.patch(state, json={"state": "disabled"}, headers=admin).status_code == 200
    assert client.post("/api/worker/heartbeat", json={}, headers=auth).status_code == 401

    client.patch(state, json={"state": "active"}, headers=admin)
    r = client.post(f"/api/admin/workers/{worker['id']}/token", headers=admin)
    new_auth = {"Authorization": f"Bearer {r.json()['token']}"}
    assert client.post("/api/worker/heartbeat", json={}, headers=auth).status_code == 401
    assert client.post("/api/worker/heartbeat", json={}, headers=new_auth).status_code == 200
    assert db.query(Task).filter_by(status=TaskStatus.QUEUED).count() == 1


def test_worker_body_size_is_limited(client, new_worker):
    _, auth = new_worker()
    huge = {"metrics": {"blob": "x" * (9 * 1024 * 1024)}}
    assert client.post("/api/worker/heartbeat", json=huge, headers=auth).status_code == 413


def test_worker_reads_only_files_of_tasks_it_holds(client, db, new_worker):
    _, holder = new_worker("w1")
    _, other = new_worker("w2")
    sha = storage.save(get_settings().storage_dir, io.BytesIO(b"%PDF-1.7 fake"))
    task = queue.enqueue(db, Capability.EXTRACT, {"file_sha256": sha, "filename": "a.pdf"})
    missing = queue.enqueue(db, Capability.EXTRACT, {"file_sha256": "../../etc/passwd"})
    db.commit()
    extract = {"capabilities": ["EXTRACT"]}
    client.post(CLAIM, json=extract, headers=holder)
    client.post(CLAIM, json=extract, headers=holder)

    r = client.get(f"/api/worker/tasks/{task.id}/file", headers=holder)
    assert (r.status_code, r.content) == (200, b"%PDF-1.7 fake")
    assert client.get(f"/api/worker/tasks/{task.id}/file", headers=other).status_code == 409
    assert client.get(f"/api/worker/tasks/{missing.id}/file", headers=holder).status_code == 404


def test_storage_is_content_addressed(tmp_path):
    sha = storage.save(tmp_path, io.BytesIO(b"hello"))
    assert storage.save(tmp_path, io.BytesIO(b"hello")) == sha
    assert storage.path_for(tmp_path, sha).read_bytes() == b"hello"
    assert storage.path_for(tmp_path, "../x") is None
    assert storage.path_for(tmp_path, sha.upper()) is None
