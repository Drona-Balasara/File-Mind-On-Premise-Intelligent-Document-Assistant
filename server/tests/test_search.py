import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import queue, retrieval
from app.core.config import get_settings
from app.core.security import new_token
from app.models import Capability, Chunk, Document, Role, Task, User, Worker

SEARCH = "/api/search"
DIM = 768


def unit(i: int) -> list[float]:
    """A unit vector along axis i: cosine distance 0 to itself, 1 to other axes."""
    v = [0.0] * DIM
    v[i] = 1.0
    return v


@pytest.fixture
def add_doc(db):
    def _add(owner: User, filename: str, chunks: list[tuple[str, list[float] | None]], **kw):
        doc = Document(
            owner_id=owner.id,
            filename=filename,
            kind="pdf",
            file_sha256=new_token()[1],
            size_bytes=1,
            status=kw.get("status", "ready"),
        )
        db.add(doc)
        db.flush()
        for i, (text, vec) in enumerate(chunks):
            db.add(
                Chunk(
                    document_id=doc.id,
                    chunk_index=i,
                    page_start=i + 1,
                    page_end=i + 1,
                    text=text,
                    embedding=vec,
                    embedding_model="nomic-embed-text" if vec else None,
                )
            )
        db.commit()
        return doc

    return _add


@pytest.fixture
def no_wait(monkeypatch):
    """No embedding worker in these tests: don't wait long for one."""
    monkeypatch.setattr(get_settings(), "query_embed_timeout_seconds", 0.2)


def search(client, headers, query, top_k=6):
    r = client.post(SEARCH, json={"query": query, "top_k": top_k}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def answer_query_embeddings(engine, vector: list[float], stop: threading.Event) -> None:
    """A stand-in EMBED worker: answers query embedding tasks with a fixed vector."""
    with Session(engine) as s:
        worker = Worker(
            name="embedder",
            token_hash=new_token()[1],
            capabilities=["EMBED"],
            last_heartbeat=datetime.now(UTC),
        )
        s.add(worker)
        s.commit()
        while not stop.is_set():
            task = queue.claim_next(s, worker, [Capability.EMBED], timedelta(seconds=30))
            if task is None:
                s.commit()
                time.sleep(0.01)
                continue
            assert task.payload["prefix"] == "search_query: "
            queue.complete(s, task, {"model": "nomic-embed-text", "embeddings": [vector]})
            s.commit()


def test_keyword_search_finds_stemmed_words_in_own_documents(
    client, make_user, login, add_doc, no_wait
):
    ana = make_user("ana@corp.lan")
    add_doc(ana, "hr.pdf", [("Our leave policy grants 24 days", None), ("Canteen menu", None)])
    body = search(client, login("ana@corp.lan"), "policies about leave")
    assert body["mode"] == "keyword"
    [hit] = body["hits"]
    assert (hit["filename"], hit["page_start"], hit["keyword_rank"]) == ("hr.pdf", 1, 1)
    assert hit["semantic_rank"] is None


def test_keyword_search_matches_any_word_of_a_question(client, make_user, login, add_doc, no_wait):
    ana = make_user("ana@corp.lan")
    add_doc(ana, "hr.pdf", [("Employees get 24 days of annual leave", None), ("Lunch menu", None)])
    [hit] = search(client, login("ana@corp.lan"), "how many leave days do I get?")["hits"]
    assert hit["filename"] == "hr.pdf"


def test_search_never_returns_other_users_documents(client, make_user, login, add_doc, no_wait):
    ana, bob = make_user("ana@corp.lan"), make_user("bob@corp.lan")
    add_doc(bob, "bob-salary.pdf", [("salary review for bob", unit(0))])
    add_doc(ana, "ana-notes.pdf", [("notes about the salary band", unit(1))])
    hits = search(client, login("ana@corp.lan"), "salary")["hits"]
    assert [h["filename"] for h in hits] == ["ana-notes.pdf"]


def test_only_ready_documents_are_searched(client, make_user, login, add_doc, no_wait):
    ana = make_user("ana@corp.lan")
    add_doc(ana, "half.pdf", [("budget draft", None)], status="processing")
    assert search(client, login("ana@corp.lan"), "budget")["hits"] == []


def test_hybrid_ranks_meaning_and_keywords(client, engine, make_user, login, add_doc, db):
    ana = make_user("ana@corp.lan")
    add_doc(
        ana,
        "handbook.pdf",
        [
            ("Staff may stay home on Fridays", unit(0)),  # same meaning, no keyword
            ("The remote access VPN guide", unit(5)),  # keyword only
            ("Remote work: employees may work from home", unit(0)),  # both
        ],
    )
    stop = threading.Event()
    t = threading.Thread(target=answer_query_embeddings, args=(engine, unit(0), stop))
    t.start()
    try:
        body = search(client, login("ana@corp.lan"), "remote work", top_k=3)
    finally:
        stop.set()
        t.join(5)

    assert body["mode"] == "hybrid"
    texts = [h["text"] for h in body["hits"]]
    assert texts[0] == "Remote work: employees may work from home"  # found by both
    assert set(texts[1:]) == {
        "Staff may stay home on Fridays",
        "The remote access VPN guide",
    }
    # The question text does not stay in the queue for admins to read.
    task = db.scalar(select(Task).where(Task.type == Capability.EMBED))
    db.refresh(task)
    assert task.payload["texts"] == 1
    assert task.result is None


def test_unanswered_query_embedding_falls_back_and_cleans_up(
    client, make_user, login, add_doc, db, no_wait
):
    ana = make_user("ana@corp.lan")
    add_doc(ana, "a.pdf", [("quarterly budget", unit(0))])
    body = search(client, login("ana@corp.lan"), "budget")
    assert body["mode"] == "keyword"
    assert [h["text"] for h in body["hits"]] == ["quarterly budget"]
    assert db.scalars(select(Task)).all() == []  # the unclaimed query task was removed


def test_search_needs_login_and_validates(client, make_user, login):
    make_user("ana@corp.lan", Role.EMPLOYEE)
    assert client.post(SEARCH, json={"query": "x"}).status_code == 401
    headers = login("ana@corp.lan")
    assert client.post(SEARCH, json={"query": ""}, headers=headers).status_code == 422
    assert client.post(SEARCH, json={"query": "x", "top_k": 99}, headers=headers).status_code == 422


def test_no_wait_and_no_task_when_no_embed_worker_is_online(client, make_user, login, db):
    make_user("ana@corp.lan")
    t0 = time.monotonic()
    assert search(client, login("ana@corp.lan"), "budget")["mode"] == "keyword"
    assert time.monotonic() - t0 < 1  # the default timeout is 5 s
    assert db.scalars(select(Task)).all() == []


def test_late_query_result_is_not_kept(db):
    worker = Worker(name="late", token_hash=new_token()[1])
    db.add(worker)
    task = queue.enqueue(db, Capability.EMBED, {"model": "m", "texts": ["secret question"]})
    db.commit()
    claimed = queue.claim_next(db, worker, [Capability.EMBED], timedelta(seconds=30))
    db.commit()
    retrieval._forget(db, claimed)  # the search gave up while the worker was still busy
    queue.complete(db, db.get(Task, task.id), {"model": "m", "embeddings": [[0.5] * DIM]})
    db.commit()
    db.refresh(task)
    assert (task.payload["texts"], task.result) == (1, None)
