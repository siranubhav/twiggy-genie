"""Tests use their own local Postgres, never the one in .env. Start it with scripts/test_db.ps1."""

import os
import socket
import threading
import time

# This must run before anything imports app.db.
os.environ["ORDER_STEP_SECONDS"] = "20"
os.environ["GEMINI_API"] = "test"  # tests use a scripted model and never call Gemini
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://twiggy@127.0.0.1:55432/postgres"
)

import pytest
import uvicorn
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import SessionLocal, engine
from app.main import app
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


@pytest.fixture(scope="session")
def client():
    return TestClient(app)


@pytest.fixture
def new_user(client):
    """new_user(city=..., diet=...) -> login headers for a fresh eval user."""

    def create(**profile) -> dict[str, str]:
        body = {"diet": "nonveg", "city": "Bengaluru"} | profile
        response = client.post("/api/eval/token", json=body)
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['token']}"}

    return create


@pytest.fixture(scope="module")
def server():
    """Run the real app with uvicorn on a free port."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    runner = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=runner.run)
    thread.start()
    deadline = time.time() + 20
    while not runner.started and time.time() < deadline:
        time.sleep(0.05)
    assert runner.started
    get_settings().port = port  # where Genie finds the MCP server
    yield f"http://127.0.0.1:{port}"
    runner.should_exit = True
    thread.join(timeout=10)
