"""All settings come from environment variables, or from .env on a laptop."""

from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # hide_input_in_errors keeps the database password out of error messages.
    model_config = SettingsConfigDict(
        env_file=ENV_FILE, extra="ignore", hide_input_in_errors=True
    )

    database_url: str  # no default, so the app refuses to start without it
    order_step_seconds: int = Field(20, gt=0)  # how long an order stays in each status

    # Where this server is reached from outside. MCP requests with any other Host header are refused.
    # Render sets RENDER_EXTERNAL_URL by itself, so a first deploy works without knowing the address.
    public_base_url: str = Field(
        "http://127.0.0.1:8000",
        validation_alias=AliasChoices("PUBLIC_BASE_URL", "RENDER_EXTERNAL_URL"),
    )
    frontend_origin: str = "http://localhost:5173"  # the only website whose pages may call us

    # Genie. Without a key the shop and the MCP server still work.
    gemini_api_key: str = Field("", validation_alias=AliasChoices("GEMINI_API", "GEMINI_API_KEY"))
    llm_model: str = "gemini-3.5-flash-lite"
    llm_fallback_model: str = "gemini-3.1-flash-lite"  # empty means no backup
    port: int = 8000  # Genie calls our own MCP server on this port. Render sets PORT.

    @property
    def mcp_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    @property
    def public_host(self) -> str:
        return urlsplit(self.public_base_url).netloc

    @field_validator("public_base_url", "frontend_origin")
    @classmethod
    def check_web_address(cls, url: str) -> str:
        if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).netloc:
            raise ValueError("must be a full address, such as https://example.com")
        return url.rstrip("/")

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
