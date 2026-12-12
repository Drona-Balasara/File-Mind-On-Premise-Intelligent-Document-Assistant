"""Capability registry. A handler turns a task payload into a result dict.

Add a capability by writing a module with an @capability("NAME") function and importing it
at the bottom of this file. The worker refuses to advertise a capability with no handler.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


class PermanentError(Exception):
    """The input is bad, so retrying on another worker will not help."""


@dataclass(frozen=True)
class TaskContext:
    task_id: int
    fetch_file: Callable[[], bytes]  # downloads the task's source file from the server
    # EMBED: the text of the task's chunks, as [{"id": ..., "text": ...}]
    fetch_chunks: Callable[[], list[dict[str, Any]]] = list


Handler = Callable[[dict[str, Any], TaskContext], dict[str, Any]]
HANDLERS: dict[str, Handler] = {}


def capability(name: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        HANDLERS[name] = fn
        return fn

    return register


from filemind_worker.capabilities import embed, extract, ocr  # noqa: E402, F401 - registers them
