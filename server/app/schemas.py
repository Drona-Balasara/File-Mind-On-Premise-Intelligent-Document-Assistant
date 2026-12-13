import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from app.models import Capability, DocumentStatus, Role, TaskStatus, WorkerState


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_in: int


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    password: str = Field(min_length=12, max_length=128)
    role: Role = Role.EMPLOYEE


class UserUpdate(BaseModel):
    """Only the fields given change. A new password ends the user's sessions."""

    role: Role | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=12, max_length=128)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    role: Role
    is_active: bool
    created_at: datetime


class WorkerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")


class WorkerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    capabilities: list[str]
    state: WorkerState
    last_heartbeat: datetime | None
    metrics: dict[str, Any]
    created_at: datetime


class RunningTask(BaseModel):
    id: int
    type: Capability
    started_at: datetime | None


class WorkerStatus(WorkerOut):
    online: bool  # heartbeat within worker_offline_seconds
    running: list[RunningTask]


class AuditOut(BaseModel):
    id: int
    at: datetime
    actor_id: uuid.UUID | None
    actor_email: str | None
    action: str
    target: str | None
    ip: str | None
    detail: dict[str, Any]


class QueueCount(BaseModel):
    type: Capability
    queued: int = 0
    running: int = 0
    dead: int = 0


class FinishedCount(BaseModel):
    done: int = 0
    dead: int = 0


class WorkerFinished(FinishedCount):
    name: str


class StatsOut(BaseModel):
    workers_online: int
    workers_total: int  # not counting disabled workers
    documents: int
    questions_24h: int
    queue: list[QueueCount]  # every task type, in capability order
    # Tasks finished in each of the last 24 hours, oldest first; the last one is this hour.
    throughput: list[FinishedCount]
    per_worker: list[WorkerFinished]  # tasks finished in the last 24 hours, by worker


class ModelSetting(BaseModel):
    capability: Capability
    tag: str | None = None  # the admin's choice; None: the default. EMBED: always None.
    # EMBED: FILEMIND_EMBEDDING_MODEL. GENERATE: None, each worker answers with its own model.
    default_tag: str | None = None


class ModelIn(BaseModel):
    # An Ollama tag such as qwen3.5:4b or hf.co/org/repo:Q4_K_M. null: back to the default.
    tag: str | None = Field(max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")


class WorkerToken(BaseModel):
    """The token is shown once. Only its hash is stored."""

    worker: WorkerOut
    token: str


class WorkerStateIn(BaseModel):
    state: WorkerState


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: Capability
    status: TaskStatus
    priority: int
    payload: dict[str, Any]
    result: dict[str, Any] | None
    error: str | None
    worker_id: uuid.UUID | None
    lease_until: datetime | None
    attempts: int
    max_attempts: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ClaimIn(BaseModel):
    capabilities: list[Capability] = Field(min_length=1)
    # The Ollama model tags this worker has. A worker that lacks the model a capability needs
    # gets none of its tasks. None: not checked.
    models: list[Annotated[str, Field(max_length=200)]] | None = Field(default=None, max_length=500)


class HeartbeatIn(BaseModel):
    capabilities: list[Capability] = Field(default_factory=list)
    # Ids of the tasks the worker is running now. Only these leases are extended.
    running: list[int] = Field(default_factory=list, max_length=1000)
    # CPU, RAM, VRAM, running jobs... free-form so workers on any OS can report what they have.
    metrics: dict[str, Any] = Field(default_factory=dict)


class HeartbeatOut(BaseModel):
    state: WorkerState
    lease_seconds: int


class CompleteIn(BaseModel):
    result: dict[str, Any] = Field(default_factory=dict)


class FailIn(BaseModel):
    error: str = Field(min_length=1, max_length=4000)
    retryable: bool = True


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    kind: str
    size_bytes: int
    status: DocumentStatus
    error: str | None
    page_count: int | None
    created_at: datetime
    updated_at: datetime


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    top_k: int = Field(default=6, ge=1, le=20)


class SearchHit(BaseModel):
    chunk_id: int
    document_id: uuid.UUID
    filename: str
    page_start: int
    page_end: int
    text: str
    score: float
    semantic_rank: int | None
    keyword_rank: int | None


class SearchOut(BaseModel):
    # hybrid: meaning + keywords. keyword: no worker embedded the question in time.
    mode: str
    hits: list[SearchHit]


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class SourceOut(BaseModel):
    n: int
    document_id: uuid.UUID
    filename: str
    page_start: int
    page_end: int
    cited: bool


class QueryOut(BaseModel):
    id: uuid.UUID
    question: str
    answer: str
    status: str
    error: str | None
    sources: list[SourceOut]
    search_mode: str | None
    model: str | None
    created_at: datetime
    finished_at: datetime | None


class SummaryOut(BaseModel):
    status: str  # pending, done or failed
    summary: str | None
    error: str | None
    model: str | None
    parts: int  # the pieces the document was cut into, summarized in parallel
    parts_done: int
    workers: int  # how many PCs summarized a piece
    created_at: datetime
    finished_at: datetime | None


class ProgressIn(BaseModel):
    answer: str = Field(max_length=200_000)  # the whole answer so far, not a delta


class Scene(BaseModel):
    """An Excalidraw scene: its elements only. Images are off, so there are no files."""

    elements: list[dict[str, Any]] = Field(max_length=20_000)


class BoardIn(Scene):
    # The updated_at of the board this edit started from; None for a board never saved. A save
    # from an older version is refused, so a second tab or PC cannot silently overwrite it.
    base: datetime | None = None


class BoardOut(Scene):
    updated_at: datetime | None
