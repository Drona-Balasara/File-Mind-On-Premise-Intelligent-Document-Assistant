"""GENERATE: write a cited answer with this PC's chat model, streaming it to the server.
SUMMARIZE: summarize one part of a document, or combine part summaries, with the same model.

The server sends the prompt (numbered sources and the question). The model is this PC's own
choice, so a stronger GPU can run a bigger one, unless an admin chose one model for every
worker: the task then names it. The context size is always this PC's.
"""

import time
from functools import cache
from typing import Any

from filemind_worker import ollama
from filemind_worker.capabilities import PermanentError, TaskContext, capability

# How often the answer so far goes to the server, also while the model thinks: the reply
# (409) is how the worker learns that the asker pressed Stop.
PROGRESS_SECONDS = 0.25
# Conservative: English averages about 4 characters per token, many languages fewer.
CHARS_PER_TOKEN = 3
MIN_PROMPT_TOKENS = 2000

_model = ""
_num_ctx = 0
_max_tokens = 0
_think = False


def configure(model: str, num_ctx: int, max_tokens: int, think: bool) -> None:
    global _model, _num_ctx, _max_tokens, _think
    if num_ctx - max_tokens < MIN_PROMPT_TOKENS:
        raise ValueError(
            f"generation context {num_ctx} leaves under {MIN_PROMPT_TOKENS} tokens for the "
            f"prompt after {max_tokens} answer tokens: raise FILEMIND_WORKER_GENERATION_NUM_CTX"
        )
    _model, _num_ctx, _max_tokens, _think = model, num_ctx, max_tokens, think


def options() -> dict[str, Any]:
    return {"num_ctx": _num_ctx, "num_predict": _max_tokens}


@cache
def _can_think(model: str) -> bool:
    return ollama.supports_thinking(model)


def _prompt_chars() -> int:
    """Ask for a prompt that fits, so the model never loses its instructions to truncation."""
    return (_num_ctx - _max_tokens) * CHARS_PER_TOKEN


@capability("GENERATE")
def generate(payload: dict[str, Any], ctx: TaskContext) -> dict[str, Any]:
    messages = ctx.get(f"prompt?max_chars={_prompt_chars()}")["messages"]
    model = payload.get("model") or _model
    # The admin's model may not think; answering without thinking beats refusing to answer.
    think = _think and (model == _model or _can_think(model))
    answer = ""
    last = time.monotonic()
    for piece in ollama.chat_stream(model, messages, options(), think=think):
        answer += piece
        if time.monotonic() - last >= PROGRESS_SECONDS:
            ctx.post("progress", {"answer": answer})
            last = time.monotonic()
    if not answer.strip():
        # Thinking counts toward max_tokens: a model can spend them all before answering.
        raise PermanentError("the model wrote no answer; it may have used all its tokens thinking")
    return {"model": model, "answer": answer}


@capability("SUMMARIZE")
def summarize(payload: dict[str, Any], ctx: TaskContext) -> dict[str, Any]:
    messages = ctx.get(f"prompt?max_chars={_prompt_chars()}")["messages"]
    model = payload.get("model") or _model
    # No thinking: a summary does not need it, and it would cost minutes on every part.
    text = "".join(ollama.chat_stream(model, messages, options(), think=False))
    if not text.strip():
        raise PermanentError("the model wrote no summary")
    return {"model": model, "summary": text}
