from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FILEMIND_", env_file=".env", extra="ignore")

    # e.g. postgresql+psycopg://filemind:secret@127.0.0.1:5432/filemind
    database_url: str
    jwt_secret: str = Field(min_length=32)
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    # Workers heartbeat well inside this; a task whose lease runs out goes back in the queue.
    task_lease_seconds: int = 60
    # Uploaded files, stored by sha256. Back this directory up with the database.
    storage_dir: Path = Path("data/files")
    max_upload_mb: int = 50
    # Every worker must serve this model; it must output 768 dimensions (see models.py).
    embedding_model: str = "nomic-embed-text"
    # nomic-embed-text was trained with these task prefixes; other models may want "".
    embed_document_prefix: str = "search_document: "
    embed_query_prefix: str = "search_query: "
    embed_batch_size: int = 32  # chunks per EMBED task: the unit spread across workers
    # How long a search waits for a worker to embed the question before using keywords only.
    query_embed_timeout_seconds: float = 5.0
    answer_sources: int = 6  # chunks given to the LLM as numbered sources
    # LLM context window in tokens. 6 sources of 600 words need about 5000; Ollama's default
    # is smaller and would silently cut sources off.
    generation_num_ctx: int = 8192
    # How long POST /api/queries streams before telling the client to check history instead.
    answer_stream_seconds: float = 600.0
    # Secure cookies are only sent over HTTPS. Set to false for local http dev only.
    cookie_secure: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
