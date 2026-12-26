"""Tests use their own local Postgres, never the one in .env. Start it with scripts/test_db.ps1."""

import os

# This must run before anything imports app.db.
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://twiggy@127.0.0.1:55432/postgres"
)

import pytest

from app.db import SessionLocal, engine
from app.models import Base
from scripts.seed import seed


@pytest.fixture(scope="session", autouse=True)
def fresh_database():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        seed(session)


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session
