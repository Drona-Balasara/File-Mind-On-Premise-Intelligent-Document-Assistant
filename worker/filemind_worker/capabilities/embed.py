"""EMBED: turn texts into vectors with the embedding model served by the local Ollama.

Document batches arrive as chunk ids (the text is fetched from the server); a search
question arrives as texts. The server says which model and which task prefix to use.
"""

from typing import Any

from filemind_worker import ollama
from filemind_worker.capabilities import TaskContext, capability


@capability("EMBED")
def embed(payload: dict[str, Any], ctx: TaskContext) -> dict[str, Any]:
    model = payload["model"]
    prefix = payload.get("prefix", "")
    if "texts" in payload:
        texts = payload["texts"]
    else:
        texts = [c["text"] for c in ctx.get("chunks")["chunks"]]
    vectors = ollama.embed(model, [prefix + t for t in texts]) if texts else []
    return {"model": model, "embeddings": vectors}
