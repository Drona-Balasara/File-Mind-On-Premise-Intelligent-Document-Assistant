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
    # The admin pages show a worker offline once its heartbeats (every 15 s) stop this long.
    worker_offline_seconds: int = 30
    # How long a new task waits for a clearly stronger idle worker before any worker that can
    # run it may take it (see scheduling.py). 0 turns load-aware scheduling off.
    schedule_grace_seconds: float = 3.0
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
    # How long POST /api/queries streams before telling the client to check history instead.
    answer_stream_seconds: float = 600.0
    # Secure cookies are only sent over HTTPS. Set to false for local http dev only.
    cookie_secure: bool = True
    # One JSON object per log line, for log collectors. Plain text reads better in a terminal.
    log_json: bool = False
    # Per user and minute (see ratelimit.py); 0 turns a limit off. Each file of a dropped
    # folder is its own upload, so uploads get room for a folder of up to 60 files.
    rate_questions_per_minute: int = 10
    rate_searches_per_minute: int = 60
    rate_uploads_per_minute: int = 60
    rate_summaries_per_minute: int = 10
    # Failed sign-ins from one address in 15 minutes before it must wait; 0 turns this off.
    # Behind Docker Desktop every client has the same address, so this counts everyone at
    # once: raise it or turn it off there. 10 failures per email address always apply.
    login_fails_per_ip: int = 50
    # GET /metrics answers only with this bearer token; unset, it is off (404).
    metrics_token: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
