"""Ask questions about your documents; answers stream back as Server-Sent Events."""

import time
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi import Query as QueryParam
from fastapi.sse import EventSourceResponse, ServerSentEvent
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import answers, audit, model_tags, queue, retrieval
from app.api.deps import CurrentUser, SettingsDep
from app.db import SessionDep
from app.models import Capability, Query, QueryStatus
from app.ratelimit import per_minute
from app.schemas import AskIn, QueryOut

router = APIRouter(prefix="/api/queries", tags=["queries"])

POLL_SECONDS = 0.1


def _create_query(
    body: AskIn,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
) -> QueryOut:
    """Retrieve sources and queue the answer. A dependency: it runs before the stream starts,
    so its errors are still real HTTP statuses."""
    lease = timedelta(seconds=settings.task_lease_seconds)
    if not queue.worker_online(
        session, Capability.GENERATE, lease, model_tags.generation_model(session)
    ):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "No worker can answer questions right now"
        )
    vector = retrieval.embed_query(session, settings, body.question)
    hits = retrieval.search(
        session,
        user.id,
        body.question,
        vector,
        model=settings.embedding_model,
        top_k=settings.answer_sources,
    )
    query = Query(
        user_id=user.id,
        question=body.question,
        sources=answers.sources_from(hits),
        search_mode="hybrid" if vector else "keyword",
    )
    session.add(query)
    session.flush()
    answers.start(session, query)
    audit.record(session, "query.ask", request=request, actor_id=user.id, target=str(query.id))
    session.commit()
    return QueryOut.model_validate(query, from_attributes=True)


@router.post("", response_class=EventSourceResponse, dependencies=[per_minute("questions")])
async def ask(
    first: Annotated[QueryOut, Depends(_create_query)], request: Request, settings: SettingsDep
) -> AsyncIterator[ServerSentEvent]:
    """Ask a question. Events: `query` (its id and sources), then `delta` pieces of the answer
    (`reset` if a retry restarts it), then `done` with the final query, `stopped` if the
    asker pressed Stop, or `error`.

    The answer is saved either way: if the stream ends early, read it from history.
    Async on purpose: a stream waits minutes for a worker, and must not hold a server thread
    while it does. Only each short database read runs in a thread.
    """
    make_session: sessionmaker = request.app.state.sessionmaker
    limit = settings.answer_stream_seconds
    yield ServerSentEvent(data=first.model_dump(mode="json"), event="query")
    sent = ""
    deadline = time.monotonic() + limit
    while True:
        out = await anyio.to_thread.run_sync(_load, make_session, first.id)
        if out is None:
            yield ServerSentEvent(data={"message": "The question was deleted"}, event="error")
            return
        if out.answer != sent:
            if out.answer.startswith(sent):
                yield ServerSentEvent(data={"text": out.answer[len(sent) :]}, event="delta")
            else:  # a retry on another worker started the answer over
                yield ServerSentEvent(data={"text": out.answer}, event="reset")
            sent = out.answer
        if out.status == QueryStatus.DONE:
            yield ServerSentEvent(data=out.model_dump(mode="json"), event="done")
            return
        if out.status == QueryStatus.STOPPED:
            yield ServerSentEvent(data=out.model_dump(mode="json"), event="stopped")
            return
        if out.status == QueryStatus.FAILED:
            yield ServerSentEvent(data={"message": out.error}, event="error")
            return
        if time.monotonic() > deadline:
            message = "Still working on it: the answer will appear in your history"
            yield ServerSentEvent(data={"message": message}, event="timeout")
            return
        if await request.is_disconnected():
            return  # the answer still lands in history
        await anyio.sleep(POLL_SECONDS)


def _load(make_session: sessionmaker, query_id: uuid.UUID) -> QueryOut | None:
    with make_session() as s:
        query = s.get(Query, query_id)
        return QueryOut.model_validate(query, from_attributes=True) if query else None


@router.get("")
def history(
    user: CurrentUser,
    session: SessionDep,
    limit: Annotated[int, QueryParam(ge=1, le=200)] = 50,
) -> list[QueryOut]:
    """Your questions, newest first."""
    rows = session.scalars(
        select(Query)
        .where(Query.user_id == user.id)
        .order_by(Query.created_at.desc(), Query.id)
        .limit(limit)
    )
    return [QueryOut.model_validate(q, from_attributes=True) for q in rows]


@router.get("/{query_id}")
def get_query(query_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> QueryOut:
    query = session.get(Query, query_id)
    if query is None or query.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Question not found")
    return QueryOut.model_validate(query, from_attributes=True)


@router.post("/{query_id}/stop", status_code=status.HTTP_204_NO_CONTENT)
def stop_query(query_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> None:
    """Stop a question while it is answered: the worker stops writing, and its GPU is free.

    Leaving the page does not stop a question: its answer still lands in history.
    """
    query = session.get(Query, query_id)
    if query is None or query.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Question not found")
    answers.stop(session, query)
    session.commit()
