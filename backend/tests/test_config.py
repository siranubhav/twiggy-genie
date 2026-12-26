import pytest
from pydantic import ValidationError

from app.config import Settings


@pytest.mark.parametrize("prefix", ["postgres://", "postgresql://", "postgresql+psycopg://"])
def test_database_url_uses_psycopg(prefix):
    settings = Settings(database_url=f"{prefix}u:p@host/db?sslmode=require")
    assert settings.database_url == "postgresql+psycopg://u:p@host/db?sslmode=require"


def test_bad_database_url_is_refused_without_leaking_it():
    with pytest.raises(ValidationError) as error:
        Settings(database_url="mysql://u:hunter2@host/db")
    assert "hunter2" not in str(error.value)


def load(monkeypatch, **variables):
    for name in ("PUBLIC_BASE_URL", "RENDER_EXTERNAL_URL"):
        monkeypatch.delenv(name, raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    return Settings(_env_file=None, database_url="postgresql://u:p@host/db")


def test_public_address(monkeypatch):
    assert load(monkeypatch).public_host == "127.0.0.1:8000"
    on_render = load(monkeypatch, RENDER_EXTERNAL_URL="https://twiggy.onrender.com")
    assert on_render.public_host == "twiggy.onrender.com"
    both = load(monkeypatch, RENDER_EXTERNAL_URL="https://a.example", PUBLIC_BASE_URL="https://b.example/")
    assert both.public_base_url == "https://b.example"
    with pytest.raises(ValidationError):
        load(monkeypatch, PUBLIC_BASE_URL="twiggy.onrender.com")  # https:// is missing
