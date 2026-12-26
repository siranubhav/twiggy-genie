from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import get_db
from app.main import app

client = TestClient(app)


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
