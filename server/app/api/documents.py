"""Employee document API: upload, list, view, summarize and delete your own documents."""

import logging
import os
import re
import uuid
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import model_tags, pipeline, queue, storage, summaries
from app.api.deps import CurrentUser, SettingsDep
from app.audit import record
from app.db import SessionDep
from app.filetypes import sniff
from app.models import (
    Board,
    Capability,
    Document,
    DocumentStatus,
    Summary,
    SummaryStatus,
    Task,
    User,
)
from app.ratelimit import per_minute
from app.schemas import BoardIn, BoardOut, DocumentOut, SummaryOut

log = logging.getLogger(__name__)

# Hard ceiling for the whole request; the configurable per-file limit is checked below.
router = APIRouter(prefix="/api/documents", tags=["documents"], max_body_size=512 * 2**20)


def _own(session: Session, user: User, document_id: uuid.UUID) -> Document:
    document = session.get(Document, document_id)
    # 404 for other people's documents too, so ids cannot be probed.
    if document is None or document.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return document


def _existing(session: Session, user: User, sha256: str) -> Document | None:
    query = select(Document).where(Document.owner_id == user.id, Document.file_sha256 == sha256)
    return session.scalar(query)


@router.post("", status_code=status.HTTP_201_CREATED, dependencies=[per_minute("uploads")])
def upload(
    file: UploadFile,
    request: Request,
    response: Response,
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
) -> DocumentOut:
    # Starlette has spooled the upload to a temporary file: read it from there, never whole
    # into memory, or a few large uploads at once could take gigabytes.
    size = file.file.seek(0, os.SEEK_END)
    if size > settings.max_upload_mb * 2**20:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"Files over {settings.max_upload_mb} MB are refused"
        )
    filename = re.split(r"[\\/]", file.filename or "")[-1][:255] or "upload"
    kind = sniff(file.file, filename)
    if kind is None:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "Supported files: PDF, Word (.docx), text, Markdown, CSV, PNG, JPEG, TIFF",
        )

    sha256 = storage.save(settings.storage_dir, file.file)  # a file already stored stays as is
    if (document := _existing(session, user, sha256)) is not None:
        response.status_code = status.HTTP_200_OK  # same file again: no new document
        return DocumentOut.model_validate(document)

    document = Document(
        owner_id=user.id, filename=filename, kind=kind, file_sha256=sha256, size_bytes=size
    )
    session.add(document)
    try:
        session.flush()
    except IntegrityError:  # the same file arrived twice at once
        session.rollback()
        response.status_code = status.HTTP_200_OK
        return DocumentOut.model_validate(_existing(session, user, sha256))
    pipeline.start(session, document)
    record(
        session,
        "document.upload",
        request=request,
        actor_id=user.id,
        target=str(document.id),
        detail={"filename": filename, "size_bytes": size},
    )
    session.commit()
    session.refresh(document)
    return DocumentOut.model_validate(document)


@router.get("")
def list_documents(user: CurrentUser, session: SessionDep) -> list[DocumentOut]:
    query = (
        select(Document).where(Document.owner_id == user.id).order_by(Document.created_at.desc())
    )
    return [DocumentOut.model_validate(d) for d in session.scalars(query)]


@router.get("/{document_id}")
def get_document(document_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> DocumentOut:
    return DocumentOut.model_validate(_own(session, user, document_id))


def _summary_out(summary: Summary) -> SummaryOut:
    first = [p for p in summary.parts if p["level"] == 0]
    return SummaryOut(
        status=summary.status,
        summary=summary.summary,
        error=summary.error,
        model=summary.model,
        parts=len(first),
        parts_done=sum(p["text"] is not None for p in first),
        workers=len({p["worker_id"] for p in summary.parts if p["worker_id"]}),
        created_at=summary.created_at,
        finished_at=summary.finished_at,
    )


@router.post(
    "/{document_id}/summary",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[per_minute("summaries")],
)
def summarize(
    document_id: uuid.UUID, user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> SummaryOut:
    """Start a summary, replacing the last one. Its parts go to several workers at once."""
    document = _own(session, user, document_id)
    session.refresh(document, with_for_update=True)  # one start at a time per document
    if document.status != DocumentStatus.READY:
        raise HTTPException(status.HTTP_409_CONFLICT, "This document is not ready yet")
    lease = timedelta(seconds=settings.task_lease_seconds)
    model = model_tags.generation_model(session)
    if not queue.worker_online(session, Capability.SUMMARIZE, lease, model):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "No worker can summarize right now"
        )
    old = session.scalar(select(Summary).where(Summary.document_id == document.id))
    # A pending summary with no part left to run never finishes: let it start again.
    if (
        old is not None
        and old.status == SummaryStatus.PENDING
        and summaries.in_progress(session, old)
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "This document is already being summarized")
    summary = summaries.start(session, document)
    if summary is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This document has no text to summarize")
    session.commit()
    session.refresh(summary)
    return _summary_out(summary)


@router.get("/{document_id}/summary")
def get_summary(document_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> SummaryOut:
    document = _own(session, user, document_id)
    summary = session.scalar(select(Summary).where(Summary.document_id == document.id))
    if summary is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This document has no summary yet")
    return _summary_out(summary)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
) -> None:
    document = _own(session, user, document_id)
    sha256 = document.file_sha256
    # Lock the document's tasks before the document, the order every queue path uses
    # (task, then document); the cascade would otherwise take them in reverse and deadlock.
    session.scalars(
        select(Task.id).where(Task.document_id == document_id).order_by(Task.id).with_for_update()
    ).all()
    session.refresh(document, with_for_update=True)
    session.delete(document)  # cascades to pages, chunks and tasks
    record(session, "document.delete", request=request, actor_id=user.id, target=str(document_id))
    session.flush()
    still_used = session.scalar(
        select(func.count()).select_from(Document).where(Document.file_sha256 == sha256)
    )
    session.commit()
    if not still_used:
        # shortcut: a concurrent upload of the same bytes by someone else can lose its file
        # here, and a failed delete leaves a file no document uses. If a worker ever gets 404
        # for a document's file, or the files volume outgrows the library, add a sweep that
        # removes files no document names and older than a day, so uploads in flight survive.
        try:
            storage.delete(settings.storage_dir, sha256)
        except OSError:  # e.g. Windows: a worker is still downloading it. The delete stands.
            log.warning("Could not remove stored file %s; it is now unreferenced", sha256)


@router.get("/{document_id}/board")
def get_board(document_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> BoardOut:
    _own(session, user, document_id)
    board = session.get(Board, document_id)
    if board is None:
        return BoardOut(elements=[], updated_at=None)
    return BoardOut(elements=board.scene["elements"], updated_at=board.updated_at)


# A board is drawn by hand: 4 MB of elements is far beyond any real sketch.
@router.put("/{document_id}/board", max_body_size=4 * 2**20)
def save_board(
    document_id: uuid.UUID, scene: BoardIn, user: CurrentUser, session: SessionDep
) -> BoardOut:
    """Save the board, only if nobody saved it since `base`: another tab or PC may have."""
    _own(session, user, document_id)
    stmt = insert(Board).values(document_id=document_id, scene={"elements": scene.elements})
    stmt = stmt.on_conflict_do_update(
        index_elements=[Board.document_id],
        set_={"scene": stmt.excluded.scene, "updated_at": func.now()},
        where=Board.updated_at == scene.base,  # IS NULL when base is None: never true here
    ).returning(Board.updated_at)
    updated_at = session.scalar(stmt)
    if updated_at is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This board changed in another tab or on another PC"
        )
    session.commit()
    return BoardOut(elements=scene.elements, updated_at=updated_at)
