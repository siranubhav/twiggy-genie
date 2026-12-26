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
