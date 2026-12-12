"""Ingestion pipeline: EXTRACT, one OCR task per scanned page, chunking, EMBED batches. Ready.

Runs as a queue finish hook, inside the transaction that finishes the task. The document row
is locked first, so two OCR tasks finishing at once cannot both (or neither) finalize it.
"""

from typing import Annotated

from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app import queue
from app.chunking import chunk_pages
from app.core.config import get_settings
from app.models import (
    EMBEDDING_DIM,
    Capability,
    Chunk,
    Document,
    DocumentStatus,
    Page,
    Task,
    TaskStatus,
)


class ExtractedPage(BaseModel):
    page: int = Field(ge=1)
    text: str
    needs_ocr: bool


_pages_adapter = TypeAdapter(list[ExtractedPage])

Vector = Annotated[
    list[Annotated[float, Field(allow_inf_nan=False)]],
    Field(min_length=EMBEDDING_DIM, max_length=EMBEDDING_DIM),
]


class EmbedResult(BaseModel):
    model: str
    embeddings: list[Vector]


def embed_payload(model: str, prefix: str, **what: object) -> dict[str, object]:
    """EMBED payload: chunk_ids (the worker fetches their text) or texts (a query)."""
    return {"model": model, "prefix": prefix, **what}


def start(session: Session, document: Document) -> Task:
    """Queue the first step for a freshly uploaded document."""
    payload = {"file_sha256": document.file_sha256, "filename": document.filename}
    return queue.enqueue(session, Capability.EXTRACT, payload, document_id=document.id)


def reopen(session: Session, task: Task) -> None:
    """An admin retried a dead task: put its document back in processing."""
    if task.document_id is None:
        return
    document = session.get(Document, task.document_id, with_for_update=True)
    if document is not None:
        document.status = DocumentStatus.PROCESSING
        document.error = None


@queue.on_finish
def advance(session: Session, task: Task) -> None:
    if task.document_id is None:
        return
    try:
        _advance(session, task)
    finally:
        _scrub(task)


def _scrub(task: Task) -> None:
    """Drop document text from the task result on every path.

    The text now lives in pages, which only the owner can read. Admins can list tasks.
    """
    if not isinstance(task.result, dict):
        return
    if task.type == Capability.EXTRACT:
        pages = task.result.get("pages")
        task.result = {"pages": len(pages) if isinstance(pages, list) else 0}
    elif task.type == Capability.OCR:
        task.result = {"page": task.payload.get("page")}
    elif task.type == Capability.EMBED:
        task.result = {"embeddings": len(task.payload.get("chunk_ids", []))}


def _advance(session: Session, task: Task) -> None:
    document = session.get(Document, task.document_id, with_for_update=True)
    if document is None or document.status != DocumentStatus.PROCESSING:
        return  # deleted meanwhile, or already settled

    if task.type == Capability.EXTRACT:
        if task.status == TaskStatus.DEAD:
            _settle(document, DocumentStatus.FAILED, f"Could not read the file: {task.error}")
            return
        try:
            pages = _pages_adapter.validate_python((task.result or {}).get("pages"))
            if len({p.page for p in pages}) != len(pages):
                raise ValueError("duplicate page numbers")
        except (ValidationError, ValueError) as e:
            _settle(document, DocumentStatus.FAILED, f"Worker returned a malformed result: {e}")
            return
        _store_pages(session, document, task, pages)
    elif task.type == Capability.OCR:
        page = session.get(Page, (document.id, task.payload["page"]))
        text = (task.result or {}).get("text")
        if task.status == TaskStatus.DONE and page is not None and isinstance(text, str):
            page.text = _clean(text)
        else:
            _note(document, f"OCR failed on page {task.payload['page']}")
    elif task.type == Capability.EMBED:
        _store_embeddings(session, document, task)

    session.flush()
    outstanding = session.scalar(
        select(func.count())
        .select_from(Task)
        .where(
            Task.document_id == document.id,
            Task.status.in_([TaskStatus.QUEUED, TaskStatus.RUNNING]),
        )
    )
    if outstanding == 0:
        if task.type == Capability.EMBED:
            _settle(document, DocumentStatus.READY, document.error)
        else:
            _chunk_and_embed(session, document)


def _store_embeddings(session: Session, document: Document, task: Task) -> None:
    ids = task.payload["chunk_ids"]
    try:
        result = EmbedResult.model_validate(task.result) if task.status == TaskStatus.DONE else None
    except ValidationError:
        result = None
    if (
        result is None
        or result.model != task.payload["model"]
        or len(result.embeddings) != len(ids)
    ):
        # Keyword search still finds these chunks; only semantic search misses them.
        _note(document, f"{len(ids)} chunks could not be embedded")
        return
    session.execute(
        update(Chunk),
        [
            {"id": chunk_id, "embedding": vector, "embedding_model": result.model}
            for chunk_id, vector in zip(ids, result.embeddings, strict=True)
        ],
    )


def _store_pages(
    session: Session, document: Document, task: Task, pages: list[ExtractedPage]
) -> None:
    for p in pages:
        session.add(
            Page(
                document_id=document.id,
                page_no=p.page,
                text=_clean(p.text),
                needs_ocr=p.needs_ocr,
            )
        )
        if p.needs_ocr:
            payload = {
                "file_sha256": document.file_sha256,
                "filename": document.filename,
                "page": p.page,
            }
            queue.enqueue(session, Capability.OCR, payload, document_id=document.id)
    document.page_count = len(pages)


def _chunk_and_embed(session: Session, document: Document) -> None:
    pages = session.execute(
        select(Page.page_no, Page.text)
        .where(Page.document_id == document.id)
        .order_by(Page.page_no)
    ).all()
    chunks = chunk_pages([(no, text) for no, text in pages])
    session.execute(delete(Chunk).where(Chunk.document_id == document.id))  # re-run after retry
    if not chunks:
        _settle(document, DocumentStatus.FAILED, "No text found in this document.")
        return
    rows = [
        Chunk(
            document_id=document.id,
            chunk_index=i,
            page_start=c.page_start,
            page_end=c.page_end,
            text=c.text,
        )
        for i, c in enumerate(chunks)
    ]
    session.add_all(rows)
    session.flush()  # assigns chunk ids
    settings = get_settings()
    size = settings.embed_batch_size
    for start in range(0, len(rows), size):
        ids = [c.id for c in rows[start : start + size]]
        payload = embed_payload(
            settings.embedding_model, settings.embed_document_prefix, chunk_ids=ids
        )
        queue.enqueue(session, Capability.EMBED, payload, document_id=document.id)


def _settle(document: Document, status: DocumentStatus, error: str | None) -> None:
    document.status = status
    document.error = error


def _note(document: Document, message: str) -> None:
    """Record a non-fatal problem; the document can still become ready."""
    document.error = f"{document.error}; {message}" if document.error else message


def _clean(text: str) -> str:
    return text.replace("\x00", "")  # Postgres text cannot hold NUL; never trust worker output
