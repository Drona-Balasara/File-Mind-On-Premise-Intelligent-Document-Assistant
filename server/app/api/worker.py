"""Endpoints workers call. Workers pull work; the server decides which task each one gets."""

import uuid
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import answers, model_tags, queue, scheduling, storage, summaries
from app.api.deps import CurrentWorker, SettingsDep
from app.db import SessionDep
from app.models import Capability, Chunk, Task, Worker
from app.models import Query as QueryRow
from app.schemas import (
    ClaimIn,
    CompleteIn,
    FailIn,
    HeartbeatIn,
    HeartbeatOut,
    ProgressIn,
    TaskOut,
)

# Results such as an embedding batch can be large; anything bigger is refused unread.
router = APIRouter(prefix="/api/worker", tags=["worker"], max_body_size=8 * 1024 * 1024)


def _held(session: Session, worker: Worker, task_id: int) -> Task:
    task = queue.leased_task(session, worker, task_id)
    if task is None:
        # The lease expired and the task was requeued, or it was never this worker's.
        raise HTTPException(status.HTTP_409_CONFLICT, "Task is not leased to this worker")
    return task


@router.post("/heartbeat")
def heartbeat(
    body: HeartbeatIn, worker: CurrentWorker, session: SessionDep, settings: SettingsDep
) -> HeartbeatOut:
    if body.capabilities:
        worker.capabilities = list(body.capabilities)
    lease = timedelta(seconds=settings.task_lease_seconds)
    queue.heartbeat(session, worker, body.metrics, lease, body.running)
    session.commit()
    return HeartbeatOut(state=worker.state, lease_seconds=settings.task_lease_seconds)


@router.post(
    "/tasks/claim",
    response_model=TaskOut,
    responses={204: {"description": "No task for this worker right now"}},
)
def claim(body: ClaimIn, worker: CurrentWorker, session: SessionDep, settings: SettingsDep) -> Any:
    lease = timedelta(seconds=settings.task_lease_seconds)
    needs = model_tags.required(session)
    # A worker that lacks the model a capability needs gets none of its tasks. One that does
    # not report its models is not checked: it fails the task if the model is missing.
    capabilities = [
        c
        for c in body.capabilities
        if body.models is None or c not in needs or needs[c] in body.models
    ]
    grace = timedelta(seconds=settings.schedule_grace_seconds)
    online = timedelta(seconds=settings.worker_offline_seconds)
    defer = scheduling.deferred(session, worker, capabilities, needs, online) if grace else set()
    task = queue.claim_next(session, worker, capabilities, lease, defer=defer, grace=grace)
    session.commit()
    if task is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    out = TaskOut.model_validate(task)
    if task.type in model_tags.CHAT and task.type in needs:
        # Named at claim, not when queued: a requeued or retried task follows the admin's
        # current choice instead of waiting for a model no worker has any more.
        out.payload = {**out.payload, "model": needs[Capability.GENERATE]}
    return out


# EXTRACT returns a document's whole text, and uploads go up to FILEMIND_MAX_UPLOAD_MB (50):
# JSON escaping can roughly triple it. Every other worker call keeps the 8 MiB limit.
@router.post(
    "/tasks/{task_id}/complete",
    status_code=status.HTTP_204_NO_CONTENT,
    max_body_size=160 * 2**20,
)
def complete(task_id: int, body: CompleteIn, worker: CurrentWorker, session: SessionDep) -> None:
    queue.complete(session, _held(session, worker, task_id), body.result)
    session.commit()


@router.post("/tasks/{task_id}/fail", status_code=status.HTTP_204_NO_CONTENT)
def fail(task_id: int, body: FailIn, worker: CurrentWorker, session: SessionDep) -> None:
    queue.fail(session, _held(session, worker, task_id), body.error, retryable=body.retryable)
    session.commit()


@router.get("/tasks/{task_id}/file")
def task_file(
    task_id: int, worker: CurrentWorker, session: SessionDep, settings: SettingsDep
) -> FileResponse:
    """The source file of a task. A worker can read only files of tasks it holds."""
    task = _held(session, worker, task_id)
    path = storage.path_for(settings.storage_dir, task.payload.get("file_sha256"))
    session.rollback()  # release the row lock before streaming the file
    if path is None or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task has no stored file")
    return FileResponse(path, media_type="application/octet-stream")


@router.get("/tasks/{task_id}/chunks")
def task_chunks(task_id: int, worker: CurrentWorker, session: SessionDep) -> dict[str, Any]:
    """The text of the chunks an EMBED task covers, in payload order. Holders only.

    Payloads carry chunk ids, not text, because admins can list task payloads.
    """
    task = _held(session, worker, task_id)
    ids = task.payload.get("chunk_ids") or []
    rows = dict(
        session.execute(
            select(Chunk.id, Chunk.text).where(
                Chunk.id.in_(ids), Chunk.document_id == task.document_id
            )
        ).all()
    )
    return {"chunks": [{"id": i, "text": rows[i]} for i in ids if i in rows]}


def _query_of(session: Session, task: Task) -> QueryRow:
    query_id = (task.payload or {}).get("query_id")
    query = session.get(QueryRow, uuid.UUID(query_id), with_for_update=True) if query_id else None
    if query is None:
        # The asker's account was deleted meanwhile: nothing left to answer.
        raise HTTPException(status.HTTP_410_GONE, "This question no longer exists")
    return query


@router.get("/tasks/{task_id}/prompt")
def task_prompt(
    task_id: int,
    worker: CurrentWorker,
    session: SessionDep,
    max_chars: Annotated[int, Query(ge=4000, le=2_000_000)] = 24_000,
) -> dict[str, Any]:
    """The LLM messages for a GENERATE or SUMMARIZE task. Holders only: they contain
    document text.

    max_chars: the most prompt text the worker's model context can take.
    """
    task = _held(session, worker, task_id)
    if task.type == Capability.SUMMARIZE:
        summary = summaries.of_task(session, task)
        if summary is None:
            raise HTTPException(status.HTTP_410_GONE, "This summary is no longer being written")
        messages = summaries.prompt(session, summary, task.payload["part"], max_chars)
        if messages is None:
            raise HTTPException(
                status.HTTP_410_GONE,
                "The document was read again while it was being summarized. Summarize it again.",
            )
        return messages
    return answers.prompt(session, _query_of(session, task), max_chars)


@router.post("/tasks/{task_id}/progress", status_code=status.HTTP_204_NO_CONTENT)
def task_progress(
    task_id: int, body: ProgressIn, worker: CurrentWorker, session: SessionDep
) -> None:
    """A GENERATE worker sends the answer so far; the asker's stream relays it."""
    task = _held(session, worker, task_id)
    answers.record_progress(_query_of(session, task), body.answer)
    session.commit()
