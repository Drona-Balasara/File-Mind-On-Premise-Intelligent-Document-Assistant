"""GENERATE: write a cited answer with this PC's chat model, streaming it to the server.

The server sends the prompt (numbered sources and the question). The model and its context
size are this PC's own choice, so a stronger GPU can run a bigger model.
"""

import time
from typing import Any

from filemind_worker import ollama
from filemind_worker.capabilities import TaskContext, capability

PROGRESS_SECONDS = 0.25  # how often the answer so far goes to the server

_model = ""
_options: dict[str, Any] = {}


def configure(model: str, options: dict[str, Any]) -> None:
    global _model, _options
    _model, _options = model, options


@capability("GENERATE")
def generate(payload: dict[str, Any], ctx: TaskContext) -> dict[str, Any]:
    messages = ctx.get("prompt")["messages"]
    answer = ""
    last = time.monotonic()
    for piece in ollama.chat_stream(_model, messages, _options):
        answer += piece
        if time.monotonic() - last >= PROGRESS_SECONDS:
            ctx.post("progress", {"answer": answer})
            last = time.monotonic()
    return {"model": _model, "answer": answer}
