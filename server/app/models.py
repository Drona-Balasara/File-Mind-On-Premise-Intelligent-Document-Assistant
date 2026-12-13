import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True)}


class Role(StrEnum):
    EMPLOYEE = "employee"
    ADMIN = "admin"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('employee', 'admin')", name="users_role_check"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    email: Mapped[str] = mapped_column(Text, unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text, server_default=Role.EMPLOYEE.value)
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class AuditLog(Base):
    """Append-only: a database trigger rejects UPDATE and DELETE."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), index=True)
    action: Mapped[str] = mapped_column(Text)
    target: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class Capability(StrEnum):
    """What a worker can do. A task's type is the capability it needs."""

    EXTRACT = "EXTRACT"
    OCR = "OCR"
    EMBED = "EMBED"
    GENERATE = "GENERATE"
    SUMMARIZE = "SUMMARIZE"


class WorkerState(StrEnum):
    ACTIVE = "active"
    DRAINING = "draining"  # finishes its running tasks, gets no new ones
    DISABLED = "disabled"  # its token is refused


class Worker(Base):
    __tablename__ = "workers"
    __table_args__ = (
        CheckConstraint("state IN ('active', 'draining', 'disabled')", name="workers_state_check"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    name: Mapped[str] = mapped_column(Text, unique=True)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    capabilities: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'::text[]")
    )
    state: Mapped[str] = mapped_column(Text, server_default=WorkerState.ACTIVE.value)
    last_heartbeat: Mapped[datetime | None]
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class TaskStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    DEAD = "dead"  # out of attempts, or failed with retryable=false; an admin can retry it


class Task(Base):
    """The work queue. Workers claim rows with SELECT ... FOR UPDATE SKIP LOCKED."""

    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'done', 'dead')", name="tasks_status_check"
        ),
        CheckConstraint(
            "type IN ('EXTRACT', 'OCR', 'EMBED', 'GENERATE', 'SUMMARIZE')", name="tasks_type_check"
        ),
        # Serves the claim query: queued tasks of a type, lowest priority number first.
        Index(
            "ix_tasks_claimable",
            "type",
            "priority",
            "id",
            postgresql_where=text("status = 'queued'"),
        ),
        Index("ix_tasks_running_lease", "lease_until", postgresql_where=text("status = 'running'")),
        # Serves the admin pages, polled every few seconds: failed tasks, and tasks finished in
        # the last 24 hours. Tasks are never deleted, so without it each poll reads them all.
        Index("ix_tasks_status_finished", "status", "finished_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=TaskStatus.QUEUED.value)
    # Lower runs first: questions (0) jump ahead of bulk ingestion (10).
    priority: Mapped[int] = mapped_column(server_default=text("10"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    worker_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workers.id", ondelete="SET NULL"), index=True
    )
    # Deleting a document deletes its tasks; a worker still running one gets 409 on report.
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    lease_until: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(server_default=text("3"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class DocumentStatus(StrEnum):
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(
            "status IN ('processing', 'ready', 'failed')", name="documents_status_check"
        ),
        # The same user uploading the same bytes again gets the existing document.
        UniqueConstraint("owner_id", "file_sha256", name="documents_owner_file_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    filename: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)  # pdf, docx, text, image
    file_sha256: Mapped[str] = mapped_column(Text, index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(Text, server_default=DocumentStatus.PROCESSING.value)
    error: Mapped[str | None] = mapped_column(Text)
    page_count: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Page(Base):
    __tablename__ = "pages"

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    page_no: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    needs_ocr: Mapped[bool]  # text layer was empty: the text comes from an OCR task


# Fixed by the column type. Every worker must use a model with this many dimensions
# (nomic-embed-text); switching to another size needs a migration and re-embedding.
EMBEDDING_DIM = 768


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="chunks_document_index_key"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    chunk_index: Mapped[int]
    page_start: Mapped[int]
    page_end: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    # Recorded per chunk: vectors from different models are not comparable.
    embedding_model: Mapped[str | None] = mapped_column(Text)
    # Keyword search. 'english' stems words (policy, policies); kept by Postgres itself.
    tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', text)", persisted=True)
    )


class QueryStatus(StrEnum):
    PENDING = "pending"  # waiting for a GENERATE worker
    ANSWERING = "answering"  # a worker is streaming the answer in
    DONE = "done"
    FAILED = "failed"
    STOPPED = "stopped"  # the asker pressed Stop


class Query(Base):
    """One question a user asked, with its answer and sources: the query history."""

    __tablename__ = "queries"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'answering', 'done', 'failed', 'stopped')",
            name="queries_status_check",
        ),
        Index("ix_queries_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text, server_default="")
    status: Mapped[str] = mapped_column(Text, server_default=QueryStatus.PENDING.value)
    error: Mapped[str | None] = mapped_column(Text)
    # [{n, chunk_id, document_id, filename, page_start, page_end, cited}]: a snapshot, so the
    # history still names its sources after a document is deleted.
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    search_mode: Mapped[str | None] = mapped_column(Text)  # hybrid or keyword
    model: Mapped[str | None] = mapped_column(Text)  # the LLM that answered
    worker_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workers.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]


class Board(Base):
    """A document's whiteboard: the Excalidraw scene its owner sketched. One per document."""

    __tablename__ = "boards"

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    # {"elements": [...]}: Excalidraw elements, drawn by the owner's browser only.
    scene: Mapped[dict[str, Any]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


class SummaryStatus(StrEnum):
    PENDING = "pending"  # parts are being summarized, then combined
    DONE = "done"
    FAILED = "failed"


class Summary(Base):
    """A document's summary, written map-reduce by SUMMARIZE tasks (see summaries.py)."""

    __tablename__ = "summaries"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'done', 'failed')", name="summaries_status_check"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # One per document: summarizing again replaces it, with a new id.
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[str] = mapped_column(Text, server_default=SummaryStatus.PENDING.value)
    # One entry per SUMMARIZE task: {level, chunk_ids (level 0) or children, pages, final,
    # text, worker_id}. Level 0 summarizes chunks; each next level combines the one below.
    parts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    summary: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)  # the model that wrote the last step
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]


class ModelConfig(Base):
    """The model tag an admin chose for a capability. No row: the default (see model_tags.py)."""

    __tablename__ = "model_config"
    __table_args__ = (
        CheckConstraint("capability IN ('GENERATE')", name="model_config_capability_check"),
    )

    capability: Mapped[str] = mapped_column(Text, primary_key=True)
    tag: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
