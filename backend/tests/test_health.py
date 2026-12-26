import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.db import engine, get_db
from app.main import app

client = TestClient(app)


@pytest.fixture
def database_uses():
    """Collects one entry each time the app takes a database connection."""
    uses = []

    def record(*_):
        uses.append(1)

    event.listen(engine, "checkout", record)
    yield uses
    event.remove(engine, "checkout", record)


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_ping_never_touches_the_database(database_uses, method):
    assert client.request(method, "/ping").status_code == 200
    assert database_uses == []

    # Proves the counter works: /health does use the database.
    client.get("/health")
    assert len(database_uses) == 1


def test_health_reaches_the_database():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_returns_503_when_database_is_down():
    # Nothing listens on port 1, so this connection always fails.
    dead_engine = create_engine("postgresql+psycopg://secret_user@127.0.0.1:1/x")

    def dead_db():
        with Session(dead_engine) as db:
            yield db

    app.dependency_overrides[get_db] = dead_db
    try:
        response = client.get("/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}
