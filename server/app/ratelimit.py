"""Per-user rate limits on what costs a worker or disk: questions, searches, uploads, summaries.

Each limit is a count per minute in the settings (FILEMIND_RATE_QUESTIONS_PER_MINUTE and so
on); 0 turns it off. Sign-in has its own throttle, on failed attempts (api/auth.py).

shortcut: the counts live in this process, and the Docker stack runs one API process. Behind
several processes each one allows the full rate: keep the counts in Postgres then.
"""

import math
import threading
import time
import uuid
from collections import defaultdict, deque
from typing import Literal

from fastapi import Depends, HTTPException, params, status

from app.api.deps import CurrentUser, SettingsDep

WINDOW = 60.0  # seconds
Action = Literal["questions", "searches", "uploads", "summaries"]

_hits: defaultdict[tuple[Action, uuid.UUID], deque[float]] = defaultdict(deque)
_lock = threading.Lock()  # sync routes run in a thread pool


def _check(action: Action, user_id: uuid.UUID, per_minute: int) -> None:
    if per_minute <= 0:
        return
    now = time.monotonic()
    with _lock:
        hits = _hits[(action, user_id)]
        while hits and hits[0] <= now - WINDOW:
            hits.popleft()
        if len(hits) >= per_minute:
            wait = math.ceil(hits[0] + WINDOW - now)
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                f"Too many {action} in a minute. Try again in {wait} s.",
                headers={"Retry-After": str(wait)},
            )
        hits.append(now)


def per_minute(action: Action) -> params.Depends:
    """A route dependency that allows each user the configured number of `action` a minute."""

    def check(user: CurrentUser, settings: SettingsDep) -> None:
        _check(action, user.id, getattr(settings, f"rate_{action}_per_minute"))

    return Depends(check)
