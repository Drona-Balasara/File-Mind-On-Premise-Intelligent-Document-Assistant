import uuid
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from app.models import AuditLog


def record(
    session: Session,
    action: str,
    *,
    request: Request | None = None,
    actor_id: uuid.UUID | None = None,
    target: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Add an audit entry to the session. It is written with the caller's commit."""
    ip = request.client.host if request and request.client else None
    session.add(
        AuditLog(action=action, actor_id=actor_id, target=target, ip=ip, detail=detail or {})
    )
