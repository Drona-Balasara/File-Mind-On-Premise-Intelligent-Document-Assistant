from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import AdminUser, require_admin
from app.audit import record
from app.core.security import hash_password
from app.db import SessionDep
from app.models import User
from app.schemas import UserCreate, UserOut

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
