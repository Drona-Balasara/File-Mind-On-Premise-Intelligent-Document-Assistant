import io
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app import pipeline, queue, storage
from app.core.config import get_settings
from app.models import Capability, Chunk, Document, Page, Role, Task, TaskStatus

DOCS = "/api/documents"
PDF = b"%PDF-1.7\n fake pdf body"
EXTRACT = {"capabilities": ["EXTRACT"]}
OCR = {"capabilities": ["OCR"]}
EMBED = {"capabilities": ["EMBED"]}


@pytest.fixture
def ana(make_user, login):
    make_user("ana@corp.lan")
    return login("ana@corp.lan")


@pytest.fixture
def worker(client, make_user, login):
    make_user("root@corp.lan", Role.ADMIN)
    admin = login("root@corp.lan")

    def _new(name: str) -> dict[str, str]:
        r = client.post("/api/admin/workers", json={"name": name}, headers=admin)
        return {"Authorization": f"Bearer {r.json()['token']}"}

    _new.admin = admin
    return _new


def upload(client, headers, data=PDF, name="report.pdf"):
    return client.post(
        DOCS, files={"file": (name, data, "application/octet-stream")}, headers=headers
    )


def page(n: int, text: str = "", needs_ocr: bool = False) -> dict:
    return {"page": n, "text": text, "needs_ocr": needs_ocr}


def run(client, auth, caps, result=None, *, fail=None) -> dict:
    """Claim one task as a worker and complete (or fail) it."""
    r = client.post("/api/worker/tasks/claim", json=caps, headers=auth)
    assert r.status_code == 200, r.text
    task = r.json()
    if fail:
        body = {"error": fail, "retryable": False}
        client.post(f"/api/worker/tasks/{task['id']}/fail", json=body, headers=auth)
    else:
        body = {"result": result}
        client.post(f"/api/worker/tasks/{task['id']}/complete", json=body, headers=auth)
    return task


def embed_all(client, auth, value: float = 0.1) -> int:
    """Act as an EMBED worker until no EMBED task is left. Returns how many ran."""
    ran = 0
    while (
        r := client.post("/api/worker/tasks/claim", json=EMBED, headers=auth)
    ).status_code == 200:
        task = r.json()
        chunks = client.get(f"/api/worker/tasks/{task['id']}/chunks", headers=auth).json()["chunks"]
        assert [c["id"] for c in chunks] == task["payload"]["chunk_ids"]
        result = {"model": task["payload"]["model"], "embeddings": [[value] * 768 for _ in chunks]}
        client.post(
            f"/api/worker/tasks/{task['id']}/complete", json={"result": result}, headers=auth
        )
        ran += 1
    return ran


def doc(client, headers, doc_id) -> dict:
    return client.get(f"{DOCS}/{doc_id}", headers=headers).json()


# --- upload rules ---------------------------------------------------------------------------


def test_upload_queues_extract(client, db, ana):
    r = upload(client, ana)
    assert r.status_code == 201
    body = r.json()
    assert (body["status"], body["kind"], body["filename"]) == ("processing", "pdf", "report.pdf")
    [task] = db.scalars(select(Task))
    assert task.type == Capability.EXTRACT
    assert str(task.document_id) == body["id"]
    assert task.payload == {"file_sha256": storage_sha(PDF), "filename": "report.pdf"}


def storage_sha(data: bytes) -> str:
    return storage.save(get_settings().storage_dir, io.BytesIO(data))


def test_same_file_twice_is_one_document_per_user(client, make_user, login, ana):
    first = upload(client, ana).json()
    again = upload(client, ana, name="renamed.pdf")
    assert (again.status_code, again.json()["id"]) == (200, first["id"])

    make_user("bob@corp.lan")
    bob = login("bob@corp.lan")
    theirs = upload(client, bob)
    assert theirs.status_code == 201
    assert theirs.json()["id"] != first["id"]


@pytest.mark.parametrize(
    ("data", "name"),
    [
        (b"MZ\x90\x00 windows exe", "setup.exe"),
        (b"MZ\x90\x00 exe renamed", "notes.txt"),  # NUL bytes: binary, not text
        (b"PK\x03\x04 not a docx", "a.docx"),
        (b"just text", "page.html"),
    ],
)
def test_unsupported_files_are_refused(client, ana, data, name):
    assert upload(client, ana, data, name).status_code == 415


def test_accepted_kinds(client, ana):
    kinds = [
        upload(client, ana, b"\x89PNG\r\n\x1a\n...", "scan.png").json()["kind"],
        upload(client, ana, b"# Notes", "notes.md").json()["kind"],
        upload(client, ana, b"a,b\n1,2", "C:\\Users\\ana\\data.csv").json(),
    ]
    assert kinds[:2] == ["image", "text"]
    assert (kinds[2]["kind"], kinds[2]["filename"]) == ("text", "data.csv")  # path stripped


def test_oversized_upload_is_refused(client, ana, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_upload_mb", 0)
    assert upload(client, ana).status_code == 413


def test_users_see_only_their_own_documents(client, make_user, login, ana):
    mine = upload(client, ana).json()
    make_user("bob@corp.lan")
    bob = login("bob@corp.lan")
    assert client.get(DOCS, headers=bob).json() == []
    assert client.get(f"{DOCS}/{mine['id']}", headers=bob).status_code == 404
    assert client.delete(f"{DOCS}/{mine['id']}", headers=bob).status_code == 404
    assert [d["id"] for d in client.get(DOCS, headers=ana).json()] == [mine["id"]]
    assert client.get(DOCS).status_code == 401


def test_delete_removes_file_only_when_unused(client, make_user, login, ana):
    root = get_settings().storage_dir
    mine = upload(client, ana).json()
    make_user("bob@corp.lan")
    bob = login("bob@corp.lan")
    theirs = upload(client, bob).json()
    path = storage.path_for(root, storage_sha(PDF))

    assert client.delete(f"{DOCS}/{mine['id']}", headers=ana).status_code == 204
    assert path.exists()  # bob still uses it
    client.delete(f"{DOCS}/{theirs['id']}", headers=bob)
    assert not path.exists()


# --- pipeline -------------------------------------------------------------------------------


def test_text_pdf_is_ready_once_chunked_then_embedded(client, db, ana, worker):
    w = worker("w1")
    d = upload(client, ana).json()
    pages = [page(1, "alpha " * 400), page(2, "beta " * 400)]
    run(client, w, EXTRACT, {"pages": pages})
    assert doc(client, ana, d["id"])["status"] == "ready"  # keyword-searchable already
    assert embed_all(client, w) == 1  # 2 chunks fit one batch

    body = doc(client, ana, d["id"])
    assert (body["status"], body["page_count"], body["error"]) == ("ready", 2, None)
    chunks = db.scalars(select(Chunk).order_by(Chunk.chunk_index)).all()
    assert [(c.page_start, c.page_end) for c in chunks] == [(1, 2), (2, 2)]
    assert all(c.embedding_model == "nomic-embed-text" and len(c.embedding) == 768 for c in chunks)
    # The page text moved to the pages table; the task keeps only a summary.
    extract = db.scalar(select(Task).where(Task.type == Capability.EXTRACT))
    db.refresh(extract)
    assert extract.result == {"pages": 2}


def test_scanned_pages_fan_out_to_ocr_on_other_workers(client, db, ana, worker):
    w1, w2 = worker("w1"), worker("w2")
    d = upload(client, ana).json()
    pages = [page(1, "typed text on page one"), page(2, needs_ocr=True), page(3, needs_ocr=True)]
    run(client, w1, EXTRACT, {"pages": pages})
    assert doc(client, ana, d["id"])["status"] == "processing"

    t2 = run(client, w1, OCR, {"text": "scanned words on page two"})
    assert doc(client, ana, d["id"])["status"] == "processing"  # one OCR task still out
    t3 = run(client, w2, OCR, {"text": "scanned words on page three"})
    assert {t2["payload"]["page"], t3["payload"]["page"]} == {2, 3}

    embed_all(client, w2)
    assert doc(client, ana, d["id"])["status"] == "ready"
    [chunk] = db.scalars(select(Chunk)).all()
    assert (chunk.page_start, chunk.page_end) == (1, 3)
    assert "page three" in chunk.text


def test_failed_ocr_page_is_noted_but_document_still_ready(client, ana, worker):
    w = worker("w1")
    d = upload(client, ana).json()
    run(client, w, EXTRACT, {"pages": [page(1, "enough typed text here"), page(2, needs_ocr=True)]})
    run(client, w, OCR, fail="tesseract crashed")
    embed_all(client, w)
    body = doc(client, ana, d["id"])
    assert (body["status"], body["error"]) == ("ready", "OCR failed on page 2")


@pytest.mark.parametrize(
    ("result", "error"),
    [
        ({"pages": [page(1, "   ")]}, "No text found in this document."),
        ({"pages": [{"page": 0, "text": "x"}]}, "Worker returned a malformed result"),
        ({"pages": [page(1, "a"), page(1, "b")]}, "duplicate page numbers"),
        ({"no": "pages"}, "Worker returned a malformed result"),
    ],
)
def test_bad_extract_results_fail_the_document(client, ana, worker, result, error):
    w = worker("w1")
    d = upload(client, ana).json()
    run(client, w, EXTRACT, result)
    body = doc(client, ana, d["id"])
    assert body["status"] == "failed"
    assert error in body["error"]


def test_unreadable_file_fails_and_admin_retry_reopens(client, ana, worker):
    w = worker("w1")
    d = upload(client, ana).json()
    task = run(client, w, EXTRACT, fail="unreadable or password-protected PDF")
    body = doc(client, ana, d["id"])
    assert (body["status"], body["error"]) == (
        "failed",
        "Could not read the file: unreadable or password-protected PDF",
    )

    client.post(f"/api/admin/tasks/{task['id']}/retry", headers=worker.admin)
    assert doc(client, ana, d["id"])["status"] == "processing"
    run(client, w, EXTRACT, {"pages": [page(1, "second try worked fine")]})
    embed_all(client, w)
    assert doc(client, ana, d["id"])["status"] == "ready"


def test_extract_dead_by_lease_expiry_fails_the_document(client, db, ana, worker):
    w = worker("w1")
    d = upload(client, ana).json()
    db.execute(update(Task).values(max_attempts=1))
    db.commit()
    client.post("/api/worker/tasks/claim", json=EXTRACT, headers=w)
    db.execute(update(Task).values(lease_until=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()
    client.post("/api/worker/heartbeat", json={}, headers=w)  # any heartbeat sweeps leases
    body = doc(client, ana, d["id"])
    assert (body["status"], body["error"]) == ("failed", "Could not read the file: lease expired")


def test_concurrent_ocr_results_finalize_exactly_once(client, db, engine, ana, worker):
    d = upload(client, ana).json()
    run(client, worker("w0"), EXTRACT, {"pages": [page(n, needs_ocr=True) for n in (1, 2, 3, 4)]})
    auths = [worker(f"w{i}") for i in (1, 2, 3, 4)]
    task_ids = [
        client.post("/api/worker/tasks/claim", json=OCR, headers=a).json()["id"] for a in auths
    ]
    start = threading.Barrier(4)
    errors = []

    def finish(task_id: int) -> None:
        try:
            with Session(engine) as s:
                task = s.get(Task, task_id, with_for_update=True)
                start.wait()
                queue.complete(s, task, {"text": f"ocr text for task {task_id} " * 5})
                s.commit()
        except Exception as e:  # surfaced by the assert below
            errors.append(e)

    threads = [threading.Thread(target=finish, args=(t,)) for t in task_ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert errors == []
    assert embed_all(client, worker("w5")) == 1  # chunked once: one EMBED batch, not four
    db.expire_all()
    document = db.get(Document, d["id"])
    assert document.status == "ready"
    assert db.scalar(select(Chunk.text)).count("ocr text for task") == 20
    texts = db.scalars(select(Page.text).order_by(Page.page_no)).all()
    assert all(texts)
    assert set(db.scalars(select(Task.status))) == {TaskStatus.DONE}


def test_task_results_never_expose_document_text(client, ana, worker):
    w = worker("w1")
    upload(client, ana)
    run(client, w, EXTRACT, {"pages": [page(1, "secret salary table"), page(2, needs_ocr=True)]})
    run(client, w, OCR, {"text": "secret scanned contract"})
    embed_all(client, w)
    tasks = client.get("/api/admin/tasks", headers=worker.admin).json()
    results = sorted(str(t["result"]) for t in tasks)
    assert results == ["{'embeddings': 1}", "{'page': 2}", "{'pages': 2}"]
    assert "secret" not in client.get("/api/admin/tasks", headers=worker.admin).text


def test_scrubbed_even_when_the_document_was_deleted(client, ana, worker):
    w = worker("w1")
    d = upload(client, ana).json()
    claimed = client.post("/api/worker/tasks/claim", json=EXTRACT, headers=w).json()
    client.delete(f"{DOCS}/{d['id']}", headers=ana)
    body = {"result": {"pages": [page(1, "secret")]}}
    r = client.post(f"/api/worker/tasks/{claimed['id']}/complete", json=body, headers=w)
    assert r.status_code == 409  # its task went with the document


def test_large_extract_result_is_accepted(client, ana, worker):
    w = worker("w1")
    d = upload(client, ana)
    big = "word " * (2 * 2**20)  # 10 MiB of text: over the 8 MiB limit of other worker calls
    run(client, w, EXTRACT, {"pages": [page(1, big)]})
    assert doc(client, ana, d.json()["id"])["status"] == "ready"


def test_delete_succeeds_even_if_the_file_cannot_be_removed(client, ana, monkeypatch):
    d = upload(client, ana).json()

    def locked(root, sha):
        raise PermissionError("[WinError 32] file is in use")

    monkeypatch.setattr(storage, "delete", locked)
    assert client.delete(f"{DOCS}/{d['id']}", headers=ana).status_code == 204
    assert client.get(f"{DOCS}/{d['id']}", headers=ana).status_code == 404


def test_delete_while_a_worker_reports_does_not_deadlock(client, engine, ana, worker):
    w = worker("w1")
    d = upload(client, ana).json()
    task_id = client.post("/api/worker/tasks/claim", json=EXTRACT, headers=w).json()["id"]
    locked = threading.Event()
    errors = []

    def report() -> None:  # what POST /complete does: lock the task, then the document
        try:
            with Session(engine) as s:
                task = s.get(Task, task_id, with_for_update=True)
                locked.set()
                time.sleep(0.5)  # the delete arrives while we hold the task
                queue.complete(s, task, {"pages": [page(1, "text from the worker")]})
                s.commit()
        except Exception as e:  # surfaced below
            errors.append(e)

    t = threading.Thread(target=report)
    t.start()
    locked.wait(5)
    r = client.delete(f"{DOCS}/{d['id']}", headers=ana)
    t.join(10)
    assert (r.status_code, errors) == (204, [])


@pytest.mark.parametrize(
    "bad",
    [
        {"model": "other-model", "embeddings": [[0.1] * 768]},
        {"model": "nomic-embed-text", "embeddings": [[0.1] * 512]},
        {"model": "nomic-embed-text", "embeddings": []},
    ],
)
def test_bad_embeddings_are_noted_and_keyword_search_still_works(client, db, ana, worker, bad):
    w = worker("w1")
    d = upload(client, ana).json()
    run(client, w, EXTRACT, {"pages": [page(1, "a short page of plain text")]})
    run(client, w, EMBED, bad)
    body = doc(client, ana, d["id"])
    assert (body["status"], body["error"]) == ("ready", "1 chunks could not be embedded")
    assert db.scalar(select(Chunk.embedding)) is None


def test_worker_reads_chunk_text_only_for_its_embed_task(client, ana, worker):
    holder, other = worker("w1"), worker("w2")
    upload(client, ana)
    run(client, holder, EXTRACT, {"pages": [page(1, "chunk text for embedding")]})
    task = client.post("/api/worker/tasks/claim", json=EMBED, headers=holder).json()
    assert set(task["payload"]) == {"model", "prefix", "chunk_ids"}  # ids only, no text
    url = f"/api/worker/tasks/{task['id']}/chunks"
    assert client.get(url, headers=other).status_code == 409
    [chunk] = client.get(url, headers=holder).json()["chunks"]
    assert chunk["text"] == "chunk text for embedding"


def test_backfill_queues_only_chunks_missing_embeddings(client, db, ana, worker):
    w = worker("w1")
    upload(client, ana)
    run(client, w, EXTRACT, {"pages": [page(1, "old document from before embeddings")]})
    assert pipeline.queue_missing_embeddings(db) == 0  # already queued by ingestion
    db.execute(delete(Task))
    db.commit()
    assert pipeline.queue_missing_embeddings(db) == 1
    db.commit()
    assert embed_all(client, w) == 1
    assert pipeline.queue_missing_embeddings(db) == 0  # all embedded now


def test_a_restart_with_a_new_embedding_model_drops_batches_for_the_old_one(
    client, db, ana, worker, monkeypatch
):
    upload(client, ana)
    run(client, worker("w1"), EXTRACT, {"pages": [page(1, "text from before the restart")]})
    monkeypatch.setattr(get_settings(), "embedding_model", "other-embed")
    assert pipeline.queue_missing_embeddings(db) == 1  # what the server does as it starts
    db.commit()
    [task] = db.scalars(select(Task).where(Task.type == Capability.EMBED)).all()
    assert task.payload["model"] == "other-embed"


def test_a_vector_from_the_old_model_is_made_again_after_a_restart(
    client, db, ana, worker, monkeypatch
):
    w = worker("w1")
    upload(client, ana)
    run(client, w, EXTRACT, {"pages": [page(1, "text from before the restart")]})
    task = client.post("/api/worker/tasks/claim", json=EMBED, headers=w).json()
    monkeypatch.setattr(get_settings(), "embedding_model", "other-embed")
    assert pipeline.queue_missing_embeddings(db) == 0  # its chunk is in the running task
    db.commit()
    result = {"model": "nomic-embed-text", "embeddings": [[0.1] * 768]}
    client.post(f"/api/worker/tasks/{task['id']}/complete", json={"result": result}, headers=w)
    assert embed_all(client, w) == 1
    assert db.scalar(select(Chunk.embedding_model)) == "other-embed"
