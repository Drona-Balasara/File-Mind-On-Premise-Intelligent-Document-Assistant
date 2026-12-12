"""Hybrid retrieval: pgvector cosine search and Postgres full-text search, fused with RRF.

Access control is part of the SQL: both searches only ever see the asking user's ready
documents, so no ranking step can leak another user's chunk.
"""

import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
from sqlalchemy import exists, select, text
from sqlalchemy.orm import Session

from app import queue
from app.core.config import Settings
from app.models import Capability, Task, TaskStatus, Worker, WorkerState
from app.pipeline import EmbedResult, embed_payload

RRF_K = 60  # the usual constant: dampens the weight of the very top ranks
POOL = 50  # candidates taken from each search before fusing


@dataclass(frozen=True)
class Hit:
    chunk_id: int
    document_id: uuid.UUID
    filename: str
    page_start: int
    page_end: int
    text: str
    score: float
    semantic_rank: int | None
    keyword_rank: int | None


def embed_query(session: Session, settings: Settings, query: str) -> list[float] | None:
    """Embed the question on a worker (priority 0: ahead of ingestion). None if none answered.

    The question text is removed from the task afterwards, so admins cannot read it there.
    """
    if not _embedder_online(session, settings):
        return None  # don't make the user wait for a worker that isn't there
    payload = embed_payload(settings.embedding_model, settings.embed_query_prefix, texts=[query])
    task = queue.enqueue(session, Capability.EMBED, payload, priority=0, max_attempts=1)
    session.commit()
    deadline = time.monotonic() + settings.query_embed_timeout_seconds
    delay = 0.02
    vector = None
    try:
        while time.monotonic() < deadline:
            time.sleep(delay)
            delay = min(delay * 2, 0.2)
            session.rollback()  # end the previous snapshot so the refresh sees new commits
            session.refresh(task)
            if task.status == TaskStatus.DONE:
                vector = _single_vector(task, settings.embedding_model)
                break
            if task.status == TaskStatus.DEAD:
                break
    finally:
        _forget(session, task)
    return vector


def _embedder_online(session: Session, settings: Settings) -> bool:
    recent = datetime.now(UTC) - timedelta(seconds=settings.task_lease_seconds)
    return bool(
        session.scalar(
            select(
                exists().where(
                    Worker.state == WorkerState.ACTIVE,
                    Worker.capabilities.contains([Capability.EMBED.value]),
                    Worker.last_heartbeat > recent,
                )
            )
        )
    )


@queue.on_finish
def _drop_late_query_vector(session: Session, task: Task) -> None:
    """A worker finished a question after the search gave up on it: don't keep its vector.

    Both this hook and _forget hold the task row lock, so one of them always clears it.
    """
    if task.type == Capability.EMBED and task.document_id is None:
        if not isinstance(task.payload.get("texts"), list):  # already forgotten
            task.result = None


def _single_vector(task: Task, model: str) -> list[float] | None:
    try:
        result = EmbedResult.model_validate(task.result)
    except ValidationError:
        return None
    if result.model != model or len(result.embeddings) != 1:
        return None
    return result.embeddings[0]


def _forget(session: Session, task: Task) -> None:
    session.refresh(task, with_for_update=True)
    if task.status == TaskStatus.QUEUED:
        session.delete(task)  # nobody took it; the question goes unanswered by vectors
    else:
        task.payload = {**task.payload, "texts": len(task.payload.get("texts", []))}
        task.result = None
    session.commit()


_SEMANTIC = """
    SELECT c.id, row_number() OVER (ORDER BY c.embedding <=> CAST(:vec AS vector)) AS rank
    FROM chunks c JOIN documents d ON d.id = c.document_id
    WHERE d.owner_id = :owner AND d.status = 'ready' AND c.embedding_model = :model
    ORDER BY c.embedding <=> CAST(:vec AS vector)
    LIMIT :pool
"""
_NO_SEMANTIC = "SELECT NULL::bigint AS id, NULL::bigint AS rank WHERE false"
# Any word may match (OR): a question's words rarely all appear in one passage. Chunks that
# match more of them rank higher. Stop words like "how" and "do" are dropped by Postgres.
_KEYWORD = """
    SELECT c.id, row_number() OVER (ORDER BY ts_rank_cd(c.tsv, q) DESC) AS rank
    FROM chunks c JOIN documents d ON d.id = c.document_id,
         CAST(replace(CAST(plainto_tsquery('english', :query) AS text), '&', '|') AS tsquery)
             AS q
    WHERE d.owner_id = :owner AND d.status = 'ready' AND c.tsv @@ q
    ORDER BY ts_rank_cd(c.tsv, q) DESC
    LIMIT :pool
"""
_FUSE = """
    WITH semantic AS ({semantic}), keyword AS ({keyword}),
    fused AS (
        SELECT coalesce(s.id, k.id) AS id, s.rank AS s_rank, k.rank AS k_rank,
               coalesce(1.0 / (:rrf_k + s.rank), 0) + coalesce(1.0 / (:rrf_k + k.rank), 0)
                   AS score
        FROM semantic s FULL JOIN keyword k ON k.id = s.id
    )
    SELECT c.id, c.document_id, d.filename, c.page_start, c.page_end, c.text,
           f.score, f.s_rank, f.k_rank
    FROM fused f JOIN chunks c ON c.id = f.id JOIN documents d ON d.id = c.document_id
    ORDER BY f.score DESC, c.id
    LIMIT :top_k
"""


def search(
    session: Session,
    owner_id: uuid.UUID,
    query: str,
    vector: list[float] | None,
    *,
    model: str,
    top_k: int,
) -> list[Hit]:
    """Best chunks for the query among the owner's ready documents. vector=None: keywords only."""
    # Keep walking the HNSW graph until enough rows pass the owner filter.
    session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    sql = _FUSE.format(semantic=_SEMANTIC if vector else _NO_SEMANTIC, keyword=_KEYWORD)
    params = {
        "owner": owner_id,
        "query": query,
        "model": model,
        "pool": POOL,
        "rrf_k": RRF_K,
        "top_k": top_k,
        "vec": str(vector) if vector else None,
    }
    rows = session.execute(text(sql), params).all()
    return [
        Hit(
            chunk_id=r.id,
            document_id=r.document_id,
            filename=r.filename,
            page_start=r.page_start,
            page_end=r.page_end,
            text=r.text,
            score=float(r.score),
            semantic_rank=r.s_rank,
            keyword_rank=r.k_rank,
        )
        for r in rows
    ]
