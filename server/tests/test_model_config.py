"""Admins choose the embedding and chat model; tasks go only to workers that have it."""

import pytest
from sqlalchemy import select

from app import queue
from app.core.security import new_token
from app.models import AuditLog, Capability, Chunk, Document, Role, Task, TaskStatus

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


def test_defaults_and_validation(client, admin, make_user, login):
    assert client.get(MODELS, headers=admin).json() == [
        {"capability": "EMBED", "tag": None, "default_tag": "nomic-embed-text"},
        {"capability": "GENERATE", "tag": None, "default_tag": None},
    ]
    assert set_model(client, admin, "OCR", "x").status_code == 404
    for bad in ("", "-rm", "a b", "x;y", "a" * 201):
        assert set_model(client, admin, "GENERATE", bad).status_code == 422, bad
    assert set_model(client, admin, "GENERATE", "hf.co/org/repo:Q4_K_M").status_code == 200
    make_user("ana@corp.lan")
    employee = login("ana@corp.lan")
    assert client.get(MODELS, headers=employee).status_code == 403
    assert set_model(client, employee, "GENERATE", "x").status_code == 403


def test_a_task_naming_a_model_goes_only_to_a_worker_that_has_it(client, db, admin):
    task = queue.enqueue(db, Capability.GENERATE, {"query_id": "q", "model": "big:70b"})
    db.commit()
    token = client.post("/api/admin/workers", json={"name": "w"}, headers=admin).json()
    auth = {"Authorization": f"Bearer {token['token']}"}

    def claim(models):
        body = {"capabilities": ["GENERATE"], **({"models": models} if models is not None else {})}
        return client.post(CLAIM, json=body, headers=auth)

    assert claim(["qwen3.5:4b"]).status_code == 204
    r = claim(["qwen3.5:4b", "big:70b"])
    assert (r.status_code, r.json()["id"]) == (200, task.id)
    # A task naming no model, and a worker naming no models, are not checked.
    free = queue.enqueue(db, Capability.GENERATE, {"query_id": "r"})
    named = queue.enqueue(db, Capability.GENERATE, {"query_id": "s", "model": "big:70b"})
    db.commit()
    assert claim(["tiny:1b"]).json()["id"] == free.id
    assert claim(None).json()["id"] == named.id


def test_choosing_a_chat_model_moves_queued_answers_to_it(client, db, admin):
    queued = queue.enqueue(db, Capability.GENERATE, {"query_id": "q"}, priority=0)
    running = queue.enqueue(db, Capability.GENERATE, {"query_id": "r"}, priority=0)
    running.status = TaskStatus.RUNNING
    db.commit()

    r = set_model(client, admin, "GENERATE", "big:70b")
    assert r.json() == {"capability": "GENERATE", "tag": "big:70b", "default_tag": None}
    db.refresh(queued)
    db.refresh(running)
    assert queued.payload == {"query_id": "q", "model": "big:70b"}
    assert running.payload == {"query_id": "r"}  # it already runs on a worker's own model

    set_model(client, admin, "GENERATE", None)
    db.refresh(queued)
    assert queued.payload == {"query_id": "q"}
    entries = db.scalars(select(AuditLog).where(AuditLog.action == "model.set")).all()
    assert [e.detail for e in entries] == [
        {"from": None, "to": "big:70b"},
        {"from": "big:70b", "to": None},
    ]


def test_questions_need_a_worker_with_the_chosen_model(client, admin, worker, make_user, login):
    worker("gpu-pc", ["GENERATE"], ["qwen3.5:4b"])
    make_user("ana@corp.lan")
    ana = login("ana@corp.lan")
    set_model(client, admin, "GENERATE", "big:70b")
    assert client.post("/api/queries", json={"question": "hi?"}, headers=ana).status_code == 503
    worker("big-pc", ["GENERATE"], ["big:70b", "qwen3.5:4b"])
    r = client.post("/api/queries", json={"question": "hi?"}, headers=ana)
    assert r.status_code == 200


def test_a_new_embedding_model_re_embeds_every_document(client, db, admin, make_user):
    owner = make_user("ana@corp.lan")
    doc = Document(
        owner_id=owner.id,
        filename="a.pdf",
        kind="pdf",
        file_sha256=new_token()[1],
        size_bytes=1,
        status="ready",
    )
    db.add(doc)
    db.flush()
    chunks = [
        Chunk(document_id=doc.id, chunk_index=i, page_start=1, page_end=1, text=f"t{i}")
        for i in range(3)
    ]
    db.add_all(chunks)
    db.flush()
    ids = [c.id for c in chunks]
    # Chunk 0 is being embedded with the old model right now.
    in_flight = queue.enqueue(
        db,
        Capability.EMBED,
        {"model": "nomic-embed-text", "prefix": "", "chunk_ids": ids[:1]},
        document_id=doc.id,
    )
    in_flight.status = TaskStatus.RUNNING
    db.commit()

    assert set_model(client, admin, "EMBED", "other-embed").status_code == 200
    db.expire_all()
    [embed] = db.scalars(select(Task).where(Task.status == TaskStatus.QUEUED)).all()
    assert embed.payload["model"] == "other-embed"
    assert embed.payload["chunk_ids"] == ids[1:]  # chunk 0 is in the running task

    # The old model's vector lands after the change: chunk 0 is queued again.
    queue.complete(db, in_flight, {"model": "nomic-embed-text", "embeddings": [[0.1] * 768]})
    db.commit()
    again = db.scalars(
        select(Task).where(Task.status == TaskStatus.QUEUED, Task.id != embed.id)
    ).one()
    assert (again.payload["model"], again.payload["chunk_ids"]) == ("other-embed", ids[:1])
    [entry] = db.scalars(select(AuditLog).where(AuditLog.action == "model.set")).all()
    assert entry.detail == {"from": None, "to": "other-embed", "embed_tasks": 1}
