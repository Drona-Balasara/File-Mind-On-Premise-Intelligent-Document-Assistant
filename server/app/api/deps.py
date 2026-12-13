import hmac
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.security import decode_access_token, hash_token, password_stamp
from app.db import SessionDep
from app.models import Role, User, Worker, WorkerState

SettingsDep = Annotated[Settings, Depends(get_settings)]
_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    session: SessionDep,
    settings: SettingsDep,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    claims = decode_access_token(creds.credentials, settings.jwt_secret) if creds else None
    user = session.get(User, claims[0]) if claims else None
    # Role, active state and password come from the database, not the token: changes apply at once.
    if (
        user is None
        or not user.is_active
        or not hmac.compare_digest(
            claims[1], password_stamp(user.password_hash, settings.jwt_secret)
        )
    ):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_admin(user: CurrentUser) -> User:
    if user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin role required")
    return user


AdminUser = Annotated[User, Depends(require_admin)]


def get_current_worker(
    session: SessionDep,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Worker:
    worker = (
        session.scalar(select(Worker).where(Worker.token_hash == hash_token(creds.credentials)))
        if creds
        else None
    )
    if worker is None or worker.state == WorkerState.DISABLED:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid worker token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return worker


CurrentWorker = Annotated[Worker, Depends(get_current_worker)]
