from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FILEMIND_WORKER_", env_file=".env", extra="ignore"
    )

    # The Main Server, e.g. http://192.168.1.10:8000
    server_url: str
    # Issued once by an admin (POST /api/admin/workers); starts with fmw_.
    token: SecretStr
    # Comma-separated, e.g. "EXTRACT,OCR,EMBED". Only capabilities this worker has code for
    # may be listed.
    capabilities: str = "EXTRACT"
    # OCR only. Found on PATH or in the default install folder when unset.
    tesseract_cmd: str | None = None
    ocr_lang: str = "eng"  # Tesseract language codes, e.g. "eng+hin" (needs the language data)
    ocr_dpi: int = 300
    poll_seconds: float = 2.0  # wait between claims when the queue is empty
    heartbeat_seconds: float = 15.0  # must stay well under the server's task lease (60 s)
    timeout_seconds: float = 30.0

    @property
    def capability_list(self) -> list[str]:
        return [c.strip().upper() for c in self.capabilities.split(",") if c.strip()]
