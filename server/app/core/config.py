from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FILEMIND_", env_file=".env", extra="ignore")

    # e.g. postgresql+psycopg://filemind:secret@127.0.0.1:5432/filemind
    database_url: str
    jwt_secret: str = Field(min_length=32)
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    # Secure cookies are only sent over HTTPS. Set to false for local http dev only.
    cookie_secure: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
