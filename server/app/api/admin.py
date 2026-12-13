import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import answers, model_tags, pipeline, queue, summaries
from app.api.deps import AdminUser, SettingsDep, require_admin
from app.audit import record
from app.core.security import hash_password, new_token
from app.db import SessionDep
from app.models import (
    AuditLog,
    Capability,
    Document,
    ModelConfig,
    RefreshToken,
    Role,
    Task,
    TaskStatus,
    User,
    Worker,
    WorkerState,
)
from app.models import Query as Question
from app.schemas import (
    AuditOut,
    FinishedCount,
    ModelIn,
    ModelSetting,
    QueueCount,
    RunningTask,
    StatsOut,
    TaskOut,
    UserCreate,
    UserOut,
    UserUpdate,
    WorkerCreate,
    WorkerFinished,
    WorkerOut,
    WorkerStateIn,
    WorkerStatus,
    WorkerToken,
)

# Makes a leaked worker token easy to recognise (e.g. by secret scanners).
WORKER_TOKEN_PREFIX = "fmw_"  # noqa: S105 - a prefix, not a secret

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])


@router.get("/users")
def list_users(session: SessionDep) -> list[UserOut]:
    users = session.scalars(select(User).order_by(User.created_at))
    return [UserOut.model_validate(u) for u in users]


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(
    body: UserCreate, request: Request, admin: AdminUser, session: SessionDep
) -> UserOut:
    user = User(
        email=body.email.strip().lower(),
        password_hash=hash_password(body.password),
        role=body.role,
    )
    session.add(user)
    try:
        session.flush()
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered") from None
    record(
        session,
        "user.create",
        request=request,
        actor_id=admin.id,
        target=str(user.id),
        detail={"email": user.email, "role": user.role},
    )
    session.commit()
    session.refresh(user)
    return UserOut.model_validate(user)


@router.patch("/users/{user_id}")
def update_user(
    user_id: uuid.UUID, body: UserUpdate, request: Request, admin: AdminUser, session: SessionDep
) -> UserOut:
    """Change a user's role, turn their account off or on, or set a new password."""
    user = _get_or_404(session, User, user_id)
    if user.id == admin.id and (
        (body.role is not None and body.role != Role.ADMIN) or body.is_active is False
    ):
        # Guards against locking the last way in; another admin can still do it.
        raise HTTPException(
            status.HTTP_409_CONFLICT, "You cannot remove your own admin role or turn yourself off"
        )
    detail: dict[str, object] = {}
    if body.role is not None and body.role != user.role:
        detail["role"] = {"from": user.role, "to": body.role}
        user.role = body.role
    if body.is_active is not None and body.is_active != user.is_active:
        detail["is_active"] = body.is_active
        user.is_active = body.is_active
    if body.password is not None:
        detail["password_reset"] = True  # never the password itself
        user.password_hash = hash_password(body.password)
    if detail.get("is_active") is False or "password_reset" in detail:
        # Signed-in browsers lose their session at the next refresh, not only new logins.
        # Deleted, not revoked: a revoked token shown again looks stolen to /refresh, which
        # would log a false theft and end the session the user opens with the new password.
        session.execute(delete(RefreshToken).where(RefreshToken.user_id == user.id))
    if detail:
        record(
            session,
            "user.update",
            request=request,
            actor_id=admin.id,
            target=str(user.id),
            detail=detail,
        )
    session.commit()
    return UserOut.model_validate(user)


def _get_or_404[M](session: Session, model: type[M], key: object) -> M:
    row = session.get(model, key)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{model.__name__} not found")
    return row


@router.get("/workers")
def list_workers(session: SessionDep, settings: SettingsDep) -> list[WorkerStatus]:
    """Every worker, whether it is online, and the tasks it is running now."""
    running: dict[uuid.UUID, list[RunningTask]] = {}
    rows = session.execute(
        select(Task.worker_id, Task.id, Task.type, Task.started_at)
        .where(Task.status == TaskStatus.RUNNING)
        .order_by(Task.id)
    )
    for worker_id, *task in rows:
        running.setdefault(worker_id, []).append(
            RunningTask(id=task[0], type=task[1], started_at=task[2])
        )
    seen_since = datetime.now(UTC) - timedelta(seconds=settings.worker_offline_seconds)
    return [
        WorkerStatus(
            **WorkerOut.model_validate(w).model_dump(),
            online=w.last_heartbeat is not None and w.last_heartbeat > seen_since,
            running=running.get(w.id, []),
        )
        for w in session.scalars(select(Worker).order_by(Worker.name))
    ]


@router.get("/stats")
def stats(session: SessionDep, settings: SettingsDep) -> StatsOut:
    """Numbers for the admin dashboard: workers, the queue now, and the last 24 hours."""
    now = datetime.now(UTC)
    day_ago = now - timedelta(hours=24)
    seen_since = now - timedelta(seconds=settings.worker_offline_seconds)

    queue_now = {c: QueueCount(type=c) for c in Capability}
    open_statuses = (TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.DEAD)
    for type_, status_, n in session.execute(
        select(Task.type, Task.status, func.count())
        .where(Task.status.in_(open_statuses))
        .group_by(Task.type, Task.status)
    ):
        setattr(queue_now[Capability(type_)], status_, n)

    # Up to `now` only: a worker can finish a task after it was read, which would be hour -1.
    finished = (
        Task.status.in_((TaskStatus.DONE, TaskStatus.DEAD)),
        Task.finished_at > day_ago,
        Task.finished_at <= now,
    )
    # Hours counted back from now, so buckets need no time zone: 0 is the last 60 minutes.
    hours_ago = func.floor(func.extract("epoch", now - Task.finished_at) / 3600).label("h")
    throughput = [FinishedCount() for _ in range(24)]
    for h, status_, n in session.execute(
        select(hours_ago, Task.status, func.count())
        .where(*finished)
        .group_by(hours_ago, Task.status)
    ):
        setattr(throughput[23 - int(h)], status_, n)  # the filter keeps h in 0..23

    per_worker: dict[str, WorkerFinished] = {}
    for name, status_, n in session.execute(
        select(Worker.name, Task.status, func.count())
        .join(Task, Task.worker_id == Worker.id)
        .where(*finished)
        .group_by(Worker.name, Task.status)
        .order_by(Worker.name)
    ):
        setattr(per_worker.setdefault(name, WorkerFinished(name=name)), status_, n)

    return StatsOut(
        workers_online=session.scalar(
            select(func.count()).where(
                Worker.state != WorkerState.DISABLED, Worker.last_heartbeat > seen_since
            )
        ),
        # Disabled workers are out on purpose: counting them would mark the cluster as short.
        workers_total=session.scalar(
            select(func.count()).where(Worker.state != WorkerState.DISABLED)
        ),
        documents=session.scalar(select(func.count()).select_from(Document)),
        questions_24h=session.scalar(
            select(func.count()).select_from(Question).where(Question.created_at > day_ago)
        ),
        queue=list(queue_now.values()),
        throughput=throughput,
        per_worker=list(per_worker.values()),
    )


@router.post("/workers", status_code=status.HTTP_201_CREATED)
def create_worker(
    body: WorkerCreate, request: Request, admin: AdminUser, session: SessionDep
) -> WorkerToken:
    raw, token_hash = new_token(WORKER_TOKEN_PREFIX)
    worker = Worker(name=body.name, token_hash=token_hash)
    session.add(worker)
    try:
        session.flush()
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Worker name already taken") from None
    record(session, "worker.create", request=request, actor_id=admin.id, target=str(worker.id))
    session.commit()
    session.refresh(worker)
    return WorkerToken(worker=WorkerOut.model_validate(worker), token=raw)


@router.patch("/workers/{worker_id}")
def set_worker_state(
    worker_id: uuid.UUID,
    body: WorkerStateIn,
    request: Request,
    admin: AdminUser,
    session: SessionDep,
) -> WorkerOut:
    """active, draining (no new tasks), or disabled (token refused; its leases run out)."""
    worker = _get_or_404(session, Worker, worker_id)
    old, worker.state = worker.state, body.state
    if body.state == WorkerState.DISABLED:
        queue.release_worker(session, worker)  # don't wait for its leases to run out
    record(
        session,
        "worker.state",
        request=request,
        actor_id=admin.id,
        target=str(worker.id),
        detail={"from": old, "to": body.state},
    )
    session.commit()
    return WorkerOut.model_validate(worker)


@router.post("/workers/{worker_id}/token")
def rotate_worker_token(
    worker_id: uuid.UUID, request: Request, admin: AdminUser, session: SessionDep
) -> WorkerToken:
    """Issue a new token. The old one stops working at once."""
    worker = _get_or_404(session, Worker, worker_id)
    raw, worker.token_hash = new_token(WORKER_TOKEN_PREFIX)
    record(
        session, "worker.token_rotate", request=request, actor_id=admin.id, target=str(worker.id)
    )
    session.commit()
    return WorkerToken(worker=WorkerOut.model_validate(worker), token=raw)


@router.get("/tasks")
def list_tasks(
    session: SessionDep,
    status_: Annotated[TaskStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[TaskOut]:
    query = select(Task).order_by(Task.id.desc()).limit(limit)
    if status_ is not None:
        query = query.where(Task.status == status_)
    return [TaskOut.model_validate(t) for t in session.scalars(query)]


def _model_setting(session: Session, capability: Capability) -> ModelSetting:
    return ModelSetting(
        capability=capability,
        tag=model_tags.chosen(session, capability),
    )


@router.get("/models")
def list_models(session: SessionDep, settings: SettingsDep) -> list[ModelSetting]:
    """The embedding model, from the server's .env and shown only, then the chat model."""
    embed = ModelSetting(capability=Capability.EMBED, default_tag=settings.embedding_model)
    return [embed, *(_model_setting(session, c) for c in model_tags.CONFIGURABLE)]


@router.put("/models/{capability}")
def set_model(
    capability: Capability,
    body: ModelIn,
    request: Request,
    admin: AdminUser,
    session: SessionDep,
    settings: SettingsDep,
) -> ModelSetting:
    """Make every worker answer with one chat model, or with its own again (null).

    Answers take the model when a worker claims them, so queued ones switch too.
    """
    if capability not in model_tags.CONFIGURABLE:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Only the chat model is chosen here. The embedding model is FILEMIND_EMBEDDING_MODEL"
            " in the server's .env.",
        )
    old = model_tags.chosen(session, capability)
    if body.tag == old:
        return _model_setting(session, capability)
    lease = timedelta(seconds=settings.task_lease_seconds)  # as when a question is asked
    if body.tag and not queue.worker_online(session, capability, lease, body.tag):
        # Else every answer would wait for a worker that may never come: a typo strands them.
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"No online worker has {body.tag}. Run ollama pull {body.tag} on a worker first.",
        )
    # Summaries run with the chat model too: where PCs summarize, one of them needs it.
    summarize = Capability.SUMMARIZE
    if (
        body.tag
        and queue.worker_online(session, summarize, lease)
        and not queue.worker_online(session, summarize, lease, body.tag)
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"No online worker that summarizes has {body.tag}. Run ollama pull {body.tag} on"
            " one of them first.",
        )
    if body.tag is None:
        session.execute(ModelConfig.__table__.delete().where(ModelConfig.capability == capability))
    else:
        values = {"tag": body.tag, "updated_at": func.now(), "updated_by": admin.id}
        session.execute(
            insert(ModelConfig)
            .values(capability=capability, **values)
            .on_conflict_do_update(index_elements=[ModelConfig.capability], set_=values)
        )
    record(
        session,
        "model.set",
        request=request,
        actor_id=admin.id,
        target=capability,
        detail={"from": old, "to": body.tag},
    )
    session.commit()
    return _model_setting(session, capability)


@router.get("/audit")
def list_audit(
    session: SessionDep,
    action: Annotated[str | None, Query(max_length=64)] = None,
    actor_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    before: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditOut]:
    """Newest first. `action` matches a prefix, so `auth.` finds every sign-in entry.
    For the next page, pass the last id seen as `before`."""
    query = (
        select(*AuditLog.__table__.c, User.email.label("actor_email"))
        .outerjoin(User, User.id == AuditLog.actor_id)
        .order_by(AuditLog.id.desc())
        .limit(limit)
    )
    if action:
        query = query.where(AuditLog.action.startswith(action, autoescape=True))
    if actor_id is not None:
        query = query.where(AuditLog.actor_id == actor_id)
    if since is not None:
        query = query.where(AuditLog.at >= since)
    if until is not None:
        query = query.where(AuditLog.at < until)
    if before is not None:
        query = query.where(AuditLog.id < before)
    return [AuditOut.model_validate(row) for row in session.execute(query).mappings()]


@router.post("/tasks/{task_id}/retry")
def retry_task(task_id: int, request: Request, admin: AdminUser, session: SessionDep) -> TaskOut:
    task = session.scalar(select(Task).where(Task.id == task_id).with_for_update())
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    if task.status != TaskStatus.DEAD:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only dead tasks can be retried")
    queue.retry_dead(task)
    pipeline.reopen(session, task)
    answers.reopen(session, task)
    summaries.reopen(session, task)
    record(session, "task.retry", request=request, actor_id=admin.id, target=str(task.id))
    session.commit()
    return TaskOut.model_validate(task)
