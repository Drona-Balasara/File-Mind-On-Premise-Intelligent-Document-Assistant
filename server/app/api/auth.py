from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Cookie, HTTPException, Request, Response, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, SettingsDep
from app.audit import record
from app.core.config import Settings
from app.core.security import (
    create_access_token,
    hash_token,
    new_token,
    password_stamp,
    verify_password,
)
from app.db import SessionDep
from app.models import AuditLog, RefreshToken, User
from app.schemas import LoginIn, TokenOut, UserOut

router = APIRouter(prefix="/api/auth", tags=["auth"])

COOKIE = "filemind_refresh"
COOKIE_PATH = "/api/auth"  # the browser sends the refresh cookie to auth endpoints only

RefreshCookie = Annotated[str | None, Cookie(alias=COOKIE)]

# A rotated token seen again this soon is a concurrent refresh (two tabs), not theft.
REUSE_GRACE = timedelta(seconds=10)
# Failed logins counted from the audit log, so the limit needs no extra store.
LOGIN_WINDOW = timedelta(minutes=15)
MAX_FAILS_PER_EMAIL = 10


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail)


def _issue_tokens(session: Session, response: Response, settings: Settings, user: User) -> TokenOut:
    raw, token_hash = new_token()
    days = settings.refresh_token_days
    now = datetime.now(UTC)
    # Each refresh adds a row: drop this user's expired ones, which /refresh refuses anyway.
    session.execute(
        delete(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.expires_at <= now)
    )
    session.add(
        RefreshToken(user_id=user.id, token_hash=token_hash, expires_at=now + timedelta(days=days))
    )
    response.set_cookie(
        COOKIE,
        raw,
        max_age=days * 86400,
        path=COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
    )
    minutes = settings.access_token_minutes
    return TokenOut(
        access_token=create_access_token(
            user.id,
            password_stamp(user.password_hash, settings.jwt_secret),
            settings.jwt_secret,
            minutes,
        ),
        expires_in=minutes * 60,
    )


def _find_refresh(session: Session, raw: str | None) -> RefreshToken | None:
    if not raw:
        return None
    # Row lock: two concurrent refreshes with one token cannot both rotate it.
    query = select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw))
    return session.scalar(query.with_for_update())


def _login_throttled(session: Session, email: str, ip: str | None, per_ip: int) -> bool:
    fails = AuditLog.action == "auth.login_failed"
    by_email, by_ip = session.execute(
        select(
            func.count().filter(AuditLog.target == email),
            func.count().filter(AuditLog.ip == ip),
        ).where(fails, AuditLog.at > datetime.now(UTC) - LOGIN_WINDOW)
    ).one()
    return by_email >= MAX_FAILS_PER_EMAIL or 0 < per_ip <= by_ip


@router.post("/login")
def login(
    body: LoginIn,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    raw: RefreshCookie = None,
) -> TokenOut:
    email = body.email.strip().lower()
    ip = request.client.host if request.client else None
    if _login_throttled(session, email, ip, settings.login_fails_per_ip):
        # Not audited: throttled attempts must not keep growing the append-only log.
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many failed logins. Try again later.",
            headers={"Retry-After": str(int(LOGIN_WINDOW.total_seconds()))},
        )
    user = session.scalar(select(User).where(User.email == email))
    if not verify_password(user.password_hash if user else None, body.password) or not (
        user and user.is_active
    ):
        record(session, "auth.login_failed", request=request, target=email)
        session.commit()
        raise _unauthorized("Invalid email or password")

    old = _find_refresh(session, raw)
    if old is not None and old.revoked_at is None:
        old.revoked_at = datetime.now(UTC)  # a new login replaces the browser's old session
    tokens = _issue_tokens(session, response, settings, user)
    record(session, "auth.login", request=request, actor_id=user.id)
    session.commit()
    return tokens


@router.post("/refresh")
def refresh(
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    raw: RefreshCookie = None,
) -> TokenOut:
    token = _find_refresh(session, raw)
    if token is None:
        raise _unauthorized("Invalid refresh token")

    now = datetime.now(UTC)
    if token.revoked_at is not None and now - token.revoked_at < REUSE_GRACE:
        raise _unauthorized("Invalid refresh token")
    if token.revoked_at is not None:
        # A rotated token came back: assume it was stolen and end every session of this user.
        session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == token.user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        record(session, "auth.refresh_reuse", request=request, actor_id=token.user_id)
        session.commit()
        raise _unauthorized("Invalid refresh token")

    user = session.get(User, token.user_id)
    if token.expires_at <= now or user is None or not user.is_active:
        raise _unauthorized("Invalid refresh token")

    token.revoked_at = now
    tokens = _issue_tokens(session, response, settings, user)
    session.commit()
    return tokens


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    raw: RefreshCookie = None,
) -> None:
    token = _find_refresh(session, raw)
    if token is not None and token.revoked_at is None:
        token.revoked_at = datetime.now(UTC)
        record(session, "auth.logout", request=request, actor_id=token.user_id)
        session.commit()
    response.delete_cookie(
        COOKIE, path=COOKIE_PATH, httponly=True, secure=settings.cookie_secure, samesite="strict"
    )


@router.get("/me")
def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
