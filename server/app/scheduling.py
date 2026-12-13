"""Load-aware scheduling: a new task waits a moment for a clearly stronger idle worker.

Workers pull, so the server decides at each claim. A worker leaves a task it could run to
another idle worker with clearly more room for that kind of work (free VRAM for model work,
idle CPU cores otherwise), unless the queue holds more tasks of that kind than there are such
workers, or the task has already waited FILEMIND_SCHEDULE_GRACE_SECONDS. So a question goes
to the biggest free GPU, yet nothing waits long when that GPU is busy or gone.
"""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Capability, Task, TaskStatus, Worker, WorkerState

MODEL_WORK = {Capability.EMBED, Capability.GENERATE, Capability.SUMMARIZE}
MARGIN = 1.25  # "clearly stronger": 25% more room, so near-equal PCs never wait on each other


def _num(value: Any) -> float:
    # Metrics come from the worker: anything that is not a number counts as nothing.
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0


def room(metrics: dict[str, Any], capability: str) -> float:
    """How much room a worker has for this kind of task, from its last heartbeat."""
    if capability in MODEL_WORK:
        gpus = metrics.get("gpus")
        if isinstance(gpus, list) and gpus:
            return sum(_num(g.get("vram_free_mb")) for g in gpus if isinstance(g, dict))
        # A Mac's GPU shares its memory. Elsewhere no NVIDIA GPU means the model runs on CPU.
        return _num(metrics.get("ram_available_mb")) if metrics.get("os") == "Darwin" else 0.0
    return _num(metrics.get("cpu_count")) * (1 - _num(metrics.get("cpu_percent")) / 100)


def _has(worker: Worker, model: str | None) -> bool:
    models = (worker.metrics or {}).get("models")
    return model is None or not isinstance(models, list) or model in models


def deferred(
    session: Session,
    worker: Worker,
    capabilities: Iterable[str],
    needs: dict[Capability, str],
    online: timedelta,
) -> set[str]:
    """The capabilities whose new tasks this worker should leave to stronger idle workers."""
    queued = dict(
        session.execute(
            select(Task.type, func.count())
            .where(Task.status == TaskStatus.QUEUED, Task.type.in_(list(capabilities)))
            .group_by(Task.type)
        ).all()
    )
    if not queued:
        return set()
    busy = select(Task.worker_id).where(
        Task.status == TaskStatus.RUNNING, Task.worker_id.is_not(None)
    )
    idle = session.scalars(
        select(Worker).where(
            Worker.id != worker.id,
            Worker.state == WorkerState.ACTIVE,
            Worker.last_heartbeat > datetime.now(UTC) - online,
            Worker.id.not_in(busy),
        )
    ).all()
    out = set()
    for capability, waiting in queued.items():
        mine = room(worker.metrics or {}, capability)
        stronger = sum(
            capability in (w.capabilities or [])
            and _has(w, needs.get(Capability(capability)))
            and room(w.metrics or {}, capability) > mine * MARGIN
            for w in idle
        )
        if stronger >= waiting:
            out.add(capability)
    return out
