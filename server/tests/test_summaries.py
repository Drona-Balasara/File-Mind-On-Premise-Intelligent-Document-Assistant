"""Summaries: a document is cut into parts that several workers summarize, then combined."""

import pytest
from sqlalchemy import delete, select, update
from test_queries import add_doc

from app import summaries
from app.models import Chunk, Document, Role, Summary, Task

CLAIM = "/api/worker/tasks/claim"


@pytest.fixture
def admin(make_user, login):
    make_user("root@corp.lan", Role.ADMIN)
    return login("root@corp.lan")


@pytest.fixture
def worker(client, admin):
    def _new(name: str, models: list[str] | None = None, caps=("SUMMARIZE",)) -> dict[str, str]:
        token = client.post("/api/admin/workers", json={"name": name}, headers=admin).json()
        auth = {"Authorization": f"Bearer {token['token']}"}
        metrics = {} if models is None else {"models": models}
        body = {"capabilities": list(caps), "metrics": metrics}
        assert client.post("/api/worker/heartbeat", json=body, headers=auth).status_code == 200
        return auth

    return _new


@pytest.fixture
def ana(make_user, login, db):
    user = make_user("ana@corp.lan")
    return user, login("ana@corp.lan")


def url(doc) -> str:
    return f"/api/documents/{doc.id}/summary"


def claim(client, auth, models=None) -> dict | None:
    body = {"capabilities": ["SUMMARIZE"], **({"models": models} if models else {})}
    r = client.post(CLAIM, json=body, headers=auth)
    return None if r.status_code == 204 else r.json()


def user_text(client, auth, task) -> str:
    r = client.get(f"/api/worker/tasks/{task['id']}/prompt", headers=auth)
    assert r.status_code == 200, r.text
    return r.json()["messages"][1]["content"]


def finish(client, auth, task, text: str) -> None:
    body = {"result": {"model": "qwen3.5:4b", "summary": text}}
    r = client.post(f"/api/worker/tasks/{task['id']}/complete", json=body, headers=auth)
    assert r.status_code == 204, r.text


def test_parts_go_to_several_workers_and_are_combined(client, db, ana, worker):
    user, headers = ana
    # Six chunks of 5,000 characters: two per part, so three parts.
    doc = add_doc(db, user, "report.pdf", [f"chunk {i} " + "x" * 4990 for i in range(6)])
    gpu, mac = worker("gpu-pc"), worker("mac")

    r = client.post(url(doc), headers=headers)
    assert r.status_code == 202, r.text
    assert r.json() | {"created_at": None} == {
        "status": "pending",
        "summary": None,
        "error": None,
        "model": None,
        "parts": 3,
        "parts_done": 0,
        "workers": 0,
        "created_at": None,
        "finished_at": None,
    }
    assert client.post(url(doc), headers=headers).status_code == 409  # already running

    first, second = claim(client, gpu), claim(client, mac)  # two PCs at once
    assert set(first["payload"]) == {"summary_id", "part"}  # no document text in the queue
    text = user_text(client, gpu, first)
    assert text.startswith("List the main points of this part") and "Pages 1-2:" in text
    assert "chunk 0" in text and "chunk 1" in text and "chunk 2" not in text
    finish(client, gpu, first, "Part one says A.")
    finish(client, mac, second, "Part two says B.")
    third = claim(client, gpu)
    assert claim(client, mac) is None  # nothing to combine until every part is done
    finish(client, gpu, third, "Part three says C.")
    assert client.get(url(doc), headers=headers).json()["parts_done"] == 3

    last = claim(client, mac)
    text = user_text(client, mac, last)
    assert text.startswith("These are the main points") and "Summarize the whole" in text
    assert text.index("Part one") < text.index("Part two") < text.index("Part three")
    assert "Pages 5-6:\nPart three says C." in text
    finish(client, mac, last, "The whole report: A, B and C.")

    out = client.get(url(doc), headers=headers).json()
    assert out["status"] == "done"
    assert out["summary"] == "The whole report: A, B and C."
    assert (out["model"], out["parts"], out["parts_done"], out["workers"]) == (
        "qwen3.5:4b",
        3,
        3,
        2,
    )
    results = db.scalars(select(Task.result).where(Task.type == "SUMMARIZE")).all()
    assert all(set(r) == {"chars"} for r in results)  # part texts never stay in the queue


def test_a_chunk_longer_than_a_part_is_cut_into_parts(client, db, ana, worker):
    user, headers = ana
    # Text without spaces is one "word" per line, so one chunk can hold 30,000 characters.
    # Characters, not bytes: each of these takes 3 bytes in UTF-8.
    doc = add_doc(db, user, "notes-ja.txt", ["あ" * 12_000 + "い" * 12_000 + "う" * 6_000])
    gpu = worker("gpu-pc")
    assert client.post(url(doc), headers=headers).json()["parts"] == 3
    bodies = [user_text(client, gpu, claim(client, gpu)).split(":\n", 1)[1] for _ in range(3)]
    assert bodies == ["あ" * 12_000, "い" * 12_000, "う" * 6_000]  # all of it, none cut short


def test_a_short_document_is_summarized_in_one_step(client, db, ana, worker):
    user, headers = ana
    doc = add_doc(db, user, "memo.txt", ["A short memo about lunch."])
    gpu = worker("gpu-pc")
    client.post(url(doc), headers=headers)
    task = claim(client, gpu)
    assert user_text(client, gpu, task).startswith("Summarize the whole document")
    finish(client, gpu, task, "A memo about lunch.")
    assert client.get(url(doc), headers=headers).json()["summary"] == "A memo about lunch."
    # Summarizing again replaces it.
    assert client.post(url(doc), headers=headers).json()["status"] == "pending"
    assert db.scalar(select(Summary.status).where(Summary.document_id == doc.id)) == "pending"


def test_a_failed_part_fails_the_summary_until_an_admin_retries_it(client, db, ana, worker, admin):
    user, headers = ana
    doc = add_doc(db, user, "report.pdf", ["x" * 9000, "y" * 9000])  # two parts
    gpu = worker("gpu-pc")
    client.post(url(doc), headers=headers)
    first, second = claim(client, gpu), claim(client, gpu)
    body = {"error": "model crashed", "retryable": False}
    client.post(f"/api/worker/tasks/{first['id']}/fail", json=body, headers=gpu)
    out = client.get(url(doc), headers=headers).json()
    assert out["status"] == "failed" and "Part 1 could not be summarized" in out["error"]
    # The other part stops at once instead of keeping a GPU busy.
    r = client.get(f"/api/worker/tasks/{second['id']}/prompt", headers=gpu)
    assert r.status_code == 410

    body = {"error": r.json()["detail"], "retryable": False}  # what the worker does on 410
    client.post(f"/api/worker/tasks/{second['id']}/fail", json=body, headers=gpu)

    assert client.post(f"/api/admin/tasks/{first['id']}/retry", headers=admin).status_code == 200
    assert client.get(url(doc), headers=headers).json()["status"] == "pending"
    # The part that was refused its prompt runs again too, so the summary can finish.
    again = [claim(client, gpu), claim(client, gpu)]
    assert {t["payload"]["part"] for t in again} == {0, 1}
    for task in again:
        finish(client, gpu, task, f"Part {task['payload']['part']}.")
    finish(client, gpu, claim(client, gpu), "The whole report.")
    assert client.get(url(doc), headers=headers).json()["summary"] == "The whole report."


def test_a_summary_with_no_part_left_to_run_can_start_again(client, db, ana, worker):
    user, headers = ana
    doc = add_doc(db, user, "memo.txt", ["A short memo about lunch."])
    gpu = worker("gpu-pc")
    client.post(url(doc), headers=headers)
    assert client.post(url(doc), headers=headers).status_code == 409  # its part is queued
    # Its part ended without finishing it, so it would stay pending for good.
    db.execute(update(Task).where(Task.type == "SUMMARIZE").values(status="dead"))
    db.commit()
    assert client.post(url(doc), headers=headers).status_code == 202
    finish(client, gpu, claim(client, gpu), "A memo about lunch.")
    assert client.get(url(doc), headers=headers).json()["status"] == "done"


def test_a_summary_fails_when_the_document_is_read_again_meanwhile(client, db, ana, worker):
    user, headers = ana
    doc = add_doc(db, user, "scan.pdf", ["Old text of the scan."])
    gpu = worker("gpu-pc")
    client.post(url(doc), headers=headers)
    task = claim(client, gpu)
    # An admin retried its OCR: the chunks the part names are replaced by new ones.
    db.execute(delete(Chunk).where(Chunk.document_id == doc.id))
    db.commit()
    r = client.get(f"/api/worker/tasks/{task['id']}/prompt", headers=gpu)
    assert r.status_code == 410  # not an empty part the model would invent a summary for
    body = {"error": r.json()["detail"], "retryable": False}
    client.post(f"/api/worker/tasks/{task['id']}/fail", json=body, headers=gpu)
    out = client.get(url(doc), headers=headers).json()
    assert out["status"] == "failed" and "Summarize it again" in out["error"]


def test_who_can_summarize_what(client, db, ana, worker, make_user, login):
    user, headers = ana
    doc = add_doc(db, user, "report.pdf", ["text"])
    make_user("ben@corp.lan")
    ben = login("ben@corp.lan")
    assert client.post(url(doc), headers=headers).status_code == 503  # no worker yet
    worker("gpu-pc")
    assert client.post(url(doc), headers=ben).status_code == 404  # not his document
    assert client.get(url(doc), headers=headers).status_code == 404  # no summary yet
    db.execute(update(Document).where(Document.id == doc.id).values(status="processing"))
    db.commit()
    assert client.post(url(doc), headers=headers).status_code == 409  # still being read
    empty = add_doc(db, user, "blank.pdf", [])
    assert client.post(url(empty), headers=headers).status_code == 409  # no text


def test_summaries_run_with_the_chosen_chat_model(client, db, ana, worker, admin):
    user, headers = ana
    doc = add_doc(db, user, "memo.txt", ["text"])
    small = worker("small-pc", ["qwen3.5:4b"])
    big = worker("big-pc", ["big:70b"], caps=("GENERATE", "SUMMARIZE"))
    r = client.put("/api/admin/models/GENERATE", json={"tag": "big:70b"}, headers=admin)
    assert r.status_code == 200
    client.post(url(doc), headers=headers)
    assert claim(client, small, ["qwen3.5:4b"]) is None  # lacks the chosen model
    assert claim(client, big, ["big:70b"])["payload"]["model"] == "big:70b"


def test_a_chat_model_no_summarizing_worker_has_is_refused(client, worker, admin):
    worker("answer-pc", ["big:70b"], caps=("GENERATE",))
    worker("summary-pc", ["qwen3.5:4b"])
    r = client.put("/api/admin/models/GENERATE", json={"tag": "big:70b"}, headers=admin)
    assert r.status_code == 409  # else every summary would wait for good
    assert "ollama pull big:70b" in r.json()["detail"]
    worker("summary-pc-2", ["big:70b"])
    r = client.put("/api/admin/models/GENERATE", json={"tag": "big:70b"}, headers=admin)
    assert r.status_code == 200


def test_combining_always_converges():
    # Summaries longer than a part still pair up, so every level halves the count.
    big = ["s" * 9000] * 5
    groups = summaries._group(big, len, at_least=2)
    assert [len(g) for g in groups] == [2, 2, 1]
