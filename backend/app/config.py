"""All settings come from environment variables, or from .env on a laptop."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # hide_input_in_errors keeps the database password out of error messages.
    model_config = SettingsConfigDict(
        env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True
    )

    database_url: str  # no default, so the app refuses to start without it
    order_step_seconds: int = Field(20, gt=0)  # how long an order stays in each status

    @field_validator("database_url")
    @classmethod
    def use_psycopg_driver(cls, url: str) -> str:
        """Hosts give postgres:// or postgresql://. SQLAlchemy must be told to use psycopg 3."""
        for prefix in ("postgresql://", "postgres://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url.removeprefix(prefix)
        if url.startswith("postgresql+psycopg://"):
            return url
        raise ValueError("DATABASE_URL must be a Postgres connection string")


@lru_cache
def get_settings() -> Settings:
    return Settings()
