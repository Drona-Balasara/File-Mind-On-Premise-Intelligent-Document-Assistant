"""Minimal client for the local Ollama server (https://ollama.com), which runs the models."""

import httpx

_client: httpx.Client | None = None


def configure(url: str, timeout: float, transport: httpx.BaseTransport | None = None) -> None:
    global _client
    _client = httpx.Client(base_url=url, timeout=timeout, transport=transport)


def _http() -> httpx.Client:
    if _client is None:
        raise RuntimeError("Ollama client not configured")
    return _client


def check_model(model: str) -> None:
    """Fail at startup, with the fix, if Ollama is down or the model is not pulled."""
    try:
        r = _http().get("/api/tags")
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise ValueError(
            f"Ollama is not reachable at {_http().base_url}: {e}. Start Ollama, or set "
            "FILEMIND_WORKER_OLLAMA_URL."
        ) from e
    names = {m["name"] for m in r.json().get("models", [])}
    if model not in names and f"{model}:latest" not in names:
        raise ValueError(f"Ollama has no model {model!r}. Run: ollama pull {model}")
    embed(model, ["warm-up"])  # load it now: a cold load takes seconds a search can't wait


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
