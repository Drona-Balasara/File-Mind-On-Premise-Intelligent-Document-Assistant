import json
import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import answers
from app.answers import NOT_FOUND
from app.core.config import get_settings
from app.core.security import new_token
from app.main import app
from app.models import Capability, Chunk, Document, Query, Role, Task, User

QUERIES = "/api/queries"


@pytest.fixture
def ana(make_user, login):
    make_user("ana@corp.lan")
    return login("ana@corp.lan")


@pytest.fixture
def register(client, make_user, login):
    """Register a worker through the admin API; it says it can GENERATE."""
    make_user("root@corp.lan", Role.ADMIN)
    admin = login("root@corp.lan")

    def _new(name: str, caps=("GENERATE",)) -> dict[str, str]:
        token = client.post("/api/admin/workers", json={"name": name}, headers=admin).json()
        auth = {"Authorization": f"Bearer {token['token']}"}
        client.post("/api/worker/heartbeat", json={"capabilities": list(caps)}, headers=auth)
        return auth

    _new.admin = admin
    return _new


def add_doc(db, owner: User, filename: str, texts: list[str]) -> Document:
    doc = Document(
        owner_id=owner.id,
        filename=filename,
        kind="pdf",
        file_sha256=new_token()[1],
        size_bytes=1,
        status="ready",
    )
    db.add(doc)
    db.flush()
    for i, text in enumerate(texts):
        db.add(
            Chunk(document_id=doc.id, chunk_index=i, page_start=i + 1, page_end=i + 1, text=text)
        )
    db.commit()
    return doc


def events(response) -> list[tuple[str, dict]]:
    out, event = [], None
    for line in response.iter_lines():
        if line.startswith("event: "):
            event = line[len("event: ") :]
        elif line.startswith("data: "):
            out.append((event, json.loads(line[len("data: ") :])))
    return out


def ask(client, headers, question: str) -> list[tuple[str, dict]]:
    with client.stream("POST", QUERIES, json={"question": question}, headers=headers) as r:
        assert r.status_code == 200, r.read()
        return events(r)


def run_worker(auth, steps, seen: dict) -> threading.Thread:
    """A stand-in GENERATE worker on its own HTTP client: claim, read the prompt, then steps."""

    def _run():
        w = TestClient(app)
        deadline = time.monotonic() + 10
        while (
            r := w.post(
                "/api/worker/tasks/claim", json={"capabilities": ["GENERATE"]}, headers=auth
            )
        ).status_code != 200:
            assert time.monotonic() < deadline, "no GENERATE task appeared"
            time.sleep(0.02)
        task = r.json()
        seen["task"] = task
        seen["prompt"] = w.get(f"/api/worker/tasks/{task['id']}/prompt", headers=auth).json()
        for step in steps:
            if callable(step):  # something else happens meanwhile, e.g. the asker stops
                step(w, task)
                continue
            kind, body = step
            r = w.post(f"/api/worker/tasks/{task['id']}/{kind}", json=body, headers=auth)
            seen.setdefault("codes", []).append((kind, r.status_code))
            time.sleep(0.15)  # let the stream see each step

    t = threading.Thread(target=_run)
    t.start()
    return t


def test_answer_streams_with_citations_and_is_saved(client, db, ana, register):
    owner = db.scalar(select(User).where(User.email == "ana@corp.lan"))
    add_doc(
        db, owner, "hr.pdf", ["Employees get 24 days of annual leave.", "Canteen opens at noon."]
    )
    auth = register("gpu-pc")
    seen: dict = {}
    steps = [
        ("progress", {"answer": "Draft"}),
        ("progress", {"answer": "You get 24"}),  # not a prefix of "Draft": a restart
        ("progress", {"answer": "You get 24 days of leave"}),
        (
            "complete",
            {"result": {"model": "llama3.2:3b", "answer": "You get 24 days of leave [1]."}},
        ),
    ]
    t = run_worker(auth, steps, seen)
    got = ask(client, ana, "How many leave days do I get?")
    t.join(10)

    kinds = [k for k, _ in got]
    assert kinds[0] == "query" and kinds[-1] == "done"
    assert "reset" in kinds
    first, final = got[0][1], got[-1][1]
    assert first["status"] == "pending" and first["search_mode"] == "keyword"
    assert final["answer"] == "You get 24 days of leave [1]."
    assert (final["status"], final["model"]) == ("done", "llama3.2:3b")
    assert [(s["n"], s["filename"], s["cited"]) for s in final["sources"]] == [(1, "hr.pdf", True)]
    # The streamed pieces add up to the answer the worker last reported before completing.
    text = ""
    for kind, data in got:
        if kind == "delta":
            text += data["text"]
        elif kind == "reset":
            text = data["text"]
    assert text in ("You get 24 days of leave", final["answer"])

    # The prompt carries the sources and question; the queue only the query id.
    user_msg = seen["prompt"]["messages"][1]["content"]
    assert "[1] hr.pdf, page 1:\nEmployees get 24 days" in user_msg
    assert user_msg.endswith("Question: How many leave days do I get?")
    assert set(seen["task"]["payload"]) == {"query_id"}
    task = db.scalar(select(Task).where(Task.type == Capability.GENERATE))
    db.refresh(task)
    assert task.result == {"chars": len(final["answer"])}

    [saved] = client.get(QUERIES, headers=ana).json()
    assert saved["answer"] == final["answer"]
    assert client.get(f"{QUERIES}/{saved['id']}", headers=ana).status_code == 200


def test_other_users_cannot_read_a_question(client, db, ana, register, make_user, login):
    register("gpu-pc")
    events_ = ask(client, ana, "anything?")
    query_id = events_[0][1]["id"]
    make_user("bob@corp.lan")
    bob = login("bob@corp.lan")
    assert client.get(f"{QUERIES}/{query_id}", headers=bob).status_code == 404
    assert client.get(QUERIES, headers=bob).json() == []


def test_no_sources_answers_at_once_without_a_worker_task(client, db, ana, register):
    register("gpu-pc")
    got = ask(client, ana, "What is the launch date?")
    assert [k for k, _ in got] == ["query", "delta", "done"]
    assert got[-1][1]["answer"] == NOT_FOUND
    assert db.scalars(select(Task)).all() == []


def test_no_generate_worker_online_is_503(client, db, ana, register):
    register("ocr-only", caps=("OCR",))
    r = client.post(QUERIES, json={"question": "hello?"}, headers=ana)
    assert r.status_code == 503
    assert db.scalars(select(Query)).all() == []


def test_failed_generation_ends_the_stream_with_an_error(client, db, ana, register):
    owner = db.scalar(select(User).where(User.email == "ana@corp.lan"))
    add_doc(db, owner, "a.pdf", ["quarterly budget numbers"])
    auth = register("gpu-pc")
    t = run_worker(auth, [("fail", {"error": "out of VRAM", "retryable": False})], {})
    got = ask(client, ana, "budget?")
    t.join(10)
    assert got[-1] == ("error", {"message": "The answer could not be written: out of VRAM"})
    assert client.get(QUERIES, headers=ana).json()[0]["status"] == "failed"


def test_stop_ends_the_stream_and_takes_the_task_from_the_worker(
    client, db, ana, register, make_user, login
):
    owner = db.scalar(select(User).where(User.email == "ana@corp.lan"))
    add_doc(db, owner, "a.pdf", ["quarterly budget numbers"])
    auth = register("gpu-pc")
    make_user("bob@corp.lan")
    bob = login("bob@corp.lan")

    def press_stop(w, task):
        query_id = task["payload"]["query_id"]
        assert w.post(f"{QUERIES}/{query_id}/stop", headers=bob).status_code == 404
        assert w.post(f"{QUERIES}/{query_id}/stop", headers=ana).status_code == 204
        assert w.post(f"{QUERIES}/{query_id}/stop", headers=ana).status_code == 204  # again: no-op

    steps = [
        ("progress", {"answer": "The budget"}),
        press_stop,
        ("progress", {"answer": "The budget is"}),  # the worker learns it was stopped
        ("complete", {"result": {"model": "m", "answer": "The budget is 5 [1]."}}),
    ]
    seen: dict = {}
    t = run_worker(auth, steps, seen)
    got = ask(client, ana, "budget?")
    t.join(10)

    assert got[-1][0] == "stopped"
    assert (got[-1][1]["status"], got[-1][1]["answer"]) == ("stopped", "The budget")
    assert seen["codes"] == [("progress", 204), ("progress", 409), ("complete", 409)]
    task = db.scalar(select(Task).where(Task.type == Capability.GENERATE))
    db.refresh(task)
    assert (task.status, task.error) == ("dead", "Stopped by the asker")
    [saved] = client.get(QUERIES, headers=ana).json()
    assert (saved["status"], saved["answer"]) == ("stopped", "The budget")
    assert saved["finished_at"] is not None


def test_stop_before_a_worker_starts_leaves_nothing_to_claim(
    client, db, ana, register, monkeypatch
):
    owner = db.scalar(select(User).where(User.email == "ana@corp.lan"))
    add_doc(db, owner, "a.pdf", ["quarterly budget numbers"])
    auth = register("gpu-pc")
    monkeypatch.setattr(get_settings(), "answer_stream_seconds", 0.2)  # no worker answers
    query_id = ask(client, ana, "budget?")[0][1]["id"]
    assert client.post(f"{QUERIES}/{query_id}/stop", headers=ana).status_code == 204
    claim = {"capabilities": ["GENERATE"]}
    assert client.post("/api/worker/tasks/claim", json=claim, headers=auth).status_code == 204
    assert client.get(f"{QUERIES}/{query_id}", headers=ana).json()["status"] == "stopped"


def test_prompt_is_for_the_holder_only_and_skips_deleted_sources(
    client, db, ana, register, monkeypatch
):
    owner = db.scalar(select(User).where(User.email == "ana@corp.lan"))
    doc = add_doc(db, owner, "a.pdf", ["quarterly budget numbers"])
    holder, other = register("w1"), register("w2")
    monkeypatch.setattr(get_settings(), "answer_stream_seconds", 0.2)
    assert ask(client, ana, "budget?")[-1][0] == "timeout"  # nobody answered in time
    task = client.post(
        "/api/worker/tasks/claim", json={"capabilities": ["GENERATE"]}, headers=holder
    ).json()
    url = f"/api/worker/tasks/{task['id']}/prompt"
    assert client.get(url, headers=other).status_code == 409
    db.execute(delete(Document).where(Document.id == doc.id))
    db.commit()
    content = client.get(url, headers=holder).json()["messages"][1]["content"]
    assert "budget numbers" not in content
    db.execute(delete(Query))
    db.commit()
    assert client.get(url, headers=holder).status_code == 410


def test_prompt_drops_the_weakest_sources_that_do_not_fit(client, db, ana, register):
    owner = db.scalar(select(User).where(User.email == "ana@corp.lan"))
    add_doc(db, owner, "big.pdf", [f"budget part {i} " + "x" * 3000 for i in range(4)])
    holder = register("w1")
    t = run_worker(holder, [], seen := {})
    ask_until_timeout = threading.Thread(target=lambda: ask(client, ana, "budget?"))
    ask_until_timeout.start()
    t.join(10)
    url = f"/api/worker/tasks/{seen['task']['id']}/prompt"
    small = client.get(url, params={"max_chars": 5000}, headers=holder).json()
    content = small["messages"][1]["content"]
    assert content.count("budget part") == 1  # only the best source fits; the rest are whole
    assert content.endswith("Question: budget?")
    assert len(small["messages"][0]["content"]) + len(content) <= 5000
    big = client.get(url, params={"max_chars": 100_000}, headers=holder).json()
    assert big["messages"][1]["content"].count("budget part") == 4
    client.post(
        f"/api/worker/tasks/{seen['task']['id']}/fail",
        json={"error": "x", "retryable": False},
        headers=holder,
    )
    ask_until_timeout.join(10)


def test_prompt_skips_a_source_too_long_and_keeps_shorter_ones_after_it(db, ana):
    owner = db.scalar(select(User).where(User.email == "ana@corp.lan"))
    doc = add_doc(db, owner, "a.pdf", ["first source", "x" * 6000, "third source"])
    chunks = db.scalars(
        select(Chunk).where(Chunk.document_id == doc.id).order_by(Chunk.chunk_index)
    ).all()
    sources = [
        {"n": n, "chunk_id": c.id, "filename": "a.pdf", "page_start": n, "page_end": n}
        for n, c in enumerate(chunks, 1)
    ]
    messages = answers.prompt(db, Query(question="q?", sources=sources), 5000)["messages"]
    content = messages[1]["content"]
    assert "[1] a.pdf" in content and "[3] a.pdf" in content
    assert "[2] a.pdf" not in content


def test_question_must_not_be_empty(client, ana, register):
    register("gpu-pc")
    assert client.post(QUERIES, json={"question": ""}, headers=ana).status_code == 422


def test_admin_retry_of_a_dead_answer_reopens_the_question(client, db, ana, register):
    owner = db.scalar(select(User).where(User.email == "ana@corp.lan"))
    add_doc(db, owner, "a.pdf", ["quarterly budget numbers"])
    auth = register("gpu-pc")
    t = run_worker(auth, [("fail", {"error": "out of VRAM", "retryable": False})], seen := {})
    assert ask(client, ana, "budget?")[-1][0] == "error"
    t.join(10)
    task_id = seen["task"]["id"]
    r = client.post(f"/api/admin/tasks/{task_id}/retry", headers=register.admin)
    assert r.status_code == 200
    [query] = client.get(QUERIES, headers=ana).json()
    assert (query["status"], query["error"]) == ("pending", None)
    client.post("/api/worker/tasks/claim", json={"capabilities": ["GENERATE"]}, headers=auth)
    done = {"result": {"model": "m", "answer": "The budget is in a.pdf [1]."}}
    client.post(f"/api/worker/tasks/{task_id}/complete", json=done, headers=auth)
    [query] = client.get(QUERIES, headers=ana).json()
    assert (query["status"], query["answer"]) == ("done", "The budget is in a.pdf [1].")
