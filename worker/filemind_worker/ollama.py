"""Minimal client for the local Ollama server (https://ollama.com), which runs the models."""

import json
from collections.abc import Iterator
from typing import Any

import httpx

_client: httpx.Client | None = None


def configure(url: str, timeout: float, transport: httpx.BaseTransport | None = None) -> None:
    global _client
    _client = httpx.Client(base_url=url, timeout=timeout, transport=transport)


def _http() -> httpx.Client:
    if _client is None:
        raise RuntimeError("Ollama client not configured")
    return _client


def models(timeout: float | None = None) -> list[str]:
    """The model tags Ollama has. A :latest tag is listed both ways, as people write it.

    timeout: seconds to wait. None: the client's own, which is long enough for model loads.
    """
    r = _http().get("/api/tags", timeout=timeout or httpx.USE_CLIENT_DEFAULT)
    r.raise_for_status()
    names = [m["name"] for m in r.json().get("models", [])]
    return names + [n.removesuffix(":latest") for n in names if n.endswith(":latest")]


def check_model(model: str) -> None:
    """Fail at startup, with the fix, if Ollama is down or the model is not pulled."""
    try:
        names = models()
    except httpx.HTTPError as e:
        raise ValueError(
            f"Ollama is not reachable at {_http().base_url}: {e}. Start Ollama, or set "
            "FILEMIND_WORKER_OLLAMA_URL."
        ) from e
    if model not in names:
        raise ValueError(f"Ollama has no model {model!r}. Run: ollama pull {model}")


def supports_thinking(model: str) -> bool:
    r = _http().post("/api/show", json={"model": model})
    r.raise_for_status()
    return "thinking" in r.json().get("capabilities", [])


def load(model: str, options: dict[str, Any]) -> None:
    """Load a chat model and keep it loaded. Options must match the chats', or Ollama reloads."""
    body = {"model": model, "keep_alive": -1, "options": options}
    _http().post("/api/generate", json=body).raise_for_status()


def chat_stream(
    model: str, messages: list[dict[str, str]], options: dict[str, Any], *, think: bool
) -> Iterator[str]:
    """Yield the answer as it is written, piece by piece. Thinking is not part of it: each
    thinking step yields "", so the caller can still check in with the server meanwhile."""
    body = {
        "model": model,
        "messages": messages,
        "options": options,
        "think": think,  # thinking then comes in message.thinking, kept out of the answer
        "keep_alive": -1,
    }
    with _http().stream("POST", "/api/chat", json=body) as r:
        if r.status_code == 404:
            raise RuntimeError(f"Ollama has no model {model!r} on this worker")
        r.raise_for_status()
        for line in r.iter_lines():
            if not line:
                continue
            part = json.loads(line)
            if "error" in part:
                raise RuntimeError(f"Ollama: {part['error']}")
            piece = part.get("message", {}).get("content", "")
            if piece or not part.get("done"):
                yield piece


def embed(model: str, texts: list[str]) -> list[list[float]]:
    # keep_alive -1: stay loaded, so a search question never waits for a model load.
    body = {"model": model, "input": texts, "truncate": True, "keep_alive": -1}
    r = _http().post("/api/embed", json=body)
    if r.status_code == 404:
        # Retryable on purpose: another worker may have the model.
        raise RuntimeError(f"Ollama has no model {model!r} on this worker")
    r.raise_for_status()
    embeddings = r.json()["embeddings"]
    if len(embeddings) != len(texts):
        raise RuntimeError(f"Ollama returned {len(embeddings)} embeddings for {len(texts)} texts")
    return embeddings
