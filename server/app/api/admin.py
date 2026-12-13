import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import answers, pipeline, queue
from app.api.deps import AdminUser, require_admin
from app.audit import record
from app.core.security import hash_password, new_token
from app.db import SessionDep
from app.models import RefreshToken, Role, Task, TaskStatus, User, Worker, WorkerState
from app.schemas import (
    TaskOut,
    UserCreate,
    UserOut,
    UserUpdate,
    WorkerCreate,
    WorkerOut,
    WorkerStateIn,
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
        session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )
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
def list_workers(session: SessionDep) -> list[WorkerOut]:
    workers = session.scalars(select(Worker).order_by(Worker.name))
    return [WorkerOut.model_validate(w) for w in workers]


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
    record(session, "task.retry", request=request, actor_id=admin.id, target=str(task.id))
    session.commit()
    return TaskOut.model_validate(task)
