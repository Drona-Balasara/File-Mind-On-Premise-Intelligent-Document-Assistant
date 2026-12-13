"""Admins choose the chat model; tasks go only to workers that have the model they need."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app import queue
from app.models import AuditLog, Capability, Role, Task

MODELS = "/api/admin/models"
CLAIM = "/api/worker/tasks/claim"


@pytest.fixture
def admin(make_user, login):
    make_user("root@corp.lan", Role.ADMIN)
    return login("root@corp.lan")


@pytest.fixture
def worker(client, admin):
    def _new(name: str, caps: list[str], models: list[str] | None) -> dict[str, str]:
        token = client.post("/api/admin/workers", json={"name": name}, headers=admin).json()
        auth = {"Authorization": f"Bearer {token['token']}"}
        metrics = {} if models is None else {"models": models}
        body = {"capabilities": caps, "metrics": metrics}
        assert client.post("/api/worker/heartbeat", json=body, headers=auth).status_code == 200
        return auth

    return _new


def set_model(client, admin, capability, tag):
    return client.put(f"{MODELS}/{capability}", json={"tag": tag}, headers=admin)


def test_defaults_and_validation(client, admin, worker, make_user, login):
    assert client.get(MODELS, headers=admin).json() == [
        {"capability": "EMBED", "tag": None, "default_tag": "nomic-embed-text"},
        {"capability": "GENERATE", "tag": None, "default_tag": None},
    ]
    assert set_model(client, admin, "OCR", "x").status_code == 404
    # The embedding model is FILEMIND_EMBEDDING_MODEL: changing it re-embeds everything.
    assert set_model(client, admin, "EMBED", "other-embed").status_code == 404
    for bad in ("", "-rm", "a b", "x;y", "a" * 201):
        assert set_model(client, admin, "GENERATE", bad).status_code == 422, bad
    worker("pc", ["GENERATE"], ["hf.co/org/repo:Q4_K_M"])
    assert set_model(client, admin, "GENERATE", "hf.co/org/repo:Q4_K_M").status_code == 200
    make_user("ana@corp.lan")
    employee = login("ana@corp.lan")
    assert client.get(MODELS, headers=employee).status_code == 403
    assert set_model(client, employee, "GENERATE", "x").status_code == 403


def claim(client, auth, caps, models):
    body = {"capabilities": caps, **({"models": models} if models is not None else {})}
    return client.post(CLAIM, json=body, headers=auth)


def test_a_worker_gets_only_tasks_whose_model_it_has(client, db, admin, worker):
    auth = worker("pc", ["GENERATE", "EMBED"], ["big:70b"])
    assert set_model(client, admin, "GENERATE", "big:70b").status_code == 200
    answer = queue.enqueue(db, Capability.GENERATE, {"query_id": "q"})
    embed = queue.enqueue(db, Capability.EMBED, {"model": "nomic-embed-text", "texts": ["x"]})
    db.commit()

    assert claim(client, auth, ["GENERATE"], ["qwen3.5:4b"]).status_code == 204
    r = claim(client, auth, ["GENERATE"], ["qwen3.5:4b", "big:70b"])
    assert (r.json()["id"], r.json()["payload"]) == (
        answer.id,
        {"query_id": "q", "model": "big:70b"},
    )
    # EMBED needs FILEMIND_EMBEDDING_MODEL. A worker that names no models is not checked.
    assert claim(client, auth, ["EMBED"], ["big:70b"]).status_code == 204
    assert claim(client, auth, ["EMBED"], None).json()["id"] == embed.id


def test_a_requeued_answer_takes_the_chat_model_chosen_now(client, db, admin, worker):
    auth = worker("pc", ["GENERATE"], ["big:70b", "qwen3.5:4b"])
    answer = queue.enqueue(db, Capability.GENERATE, {"query_id": "q"}, priority=0)
    db.commit()
    set_model(client, admin, "GENERATE", "big:70b")
    assert claim(client, auth, ["GENERATE"], None).json()["payload"]["model"] == "big:70b"

    # The worker stops; meanwhile the admin lets each worker use its own model again.
    db.execute(update(Task).values(lease_until=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()
    set_model(client, admin, "GENERATE", None)
    r = claim(client, auth, ["GENERATE"], None)
    assert (r.json()["id"], r.json()["payload"]) == (answer.id, {"query_id": "q"})
    db.refresh(answer)
    assert answer.payload == {"query_id": "q"}  # the model is never stored on the task
    entries = db.scalars(select(AuditLog).where(AuditLog.action == "model.set")).all()
    assert [e.detail for e in entries] == [
        {"from": None, "to": "big:70b"},
        {"from": "big:70b", "to": None},
    ]


def test_a_chat_model_no_online_worker_has_is_refused(client, db, admin, worker):
    worker("gpu-pc", ["GENERATE"], ["qwen3.5:4b"])
    r = set_model(client, admin, "GENERATE", "qwen3.5:4B")  # a typo
    assert r.status_code == 409
    assert "ollama pull qwen3.5:4B" in r.json()["detail"]
    assert not db.scalars(select(AuditLog).where(AuditLog.action == "model.set")).all()
    assert set_model(client, admin, "GENERATE", "qwen3.5:4b").status_code == 200


def test_questions_need_a_worker_with_the_chosen_model(client, db, admin, worker, make_user, login):
    worker("gpu-pc", ["GENERATE"], ["qwen3.5:4b"])
    big = worker("big-pc", ["GENERATE"], ["big:70b", "qwen3.5:4b"])
    make_user("ana@corp.lan")
    ana = login("ana@corp.lan")
    set_model(client, admin, "GENERATE", "big:70b")
    assert client.post("/api/queries", json={"question": "hi?"}, headers=ana).status_code == 200
    # big-pc's Ollama loses the model: no online worker has it any more.
    body = {"capabilities": ["GENERATE"], "metrics": {"models": ["qwen3.5:4b"]}}
    client.post("/api/worker/heartbeat", json=body, headers=big)
    assert client.post("/api/queries", json={"question": "hi?"}, headers=ana).status_code == 503
