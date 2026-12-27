from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.web import add_web_page


def test_page_and_assets_are_served_and_hide_nothing_else(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<h1>Twiggy</h1>")
    (tmp_path / "assets" / "app.js").write_text("1")
    (tmp_path.parent / "secret.txt").write_text("secret")
    app = FastAPI()
    add_web_page(app, tmp_path)
    app.get("/ping")(lambda: "ok")
    web = TestClient(app)
    assert "Twiggy" in web.get("/").text
    assert web.get("/assets/app.js").status_code == 200
    assert web.get("/ping").json() == "ok"
    assert web.get("/api/unknown").status_code == 404
    assert web.get("/assets/%2e%2e/%2e%2e/secret.txt").status_code == 404


def test_app_works_without_a_built_page(tmp_path):
    app = FastAPI()
    add_web_page(app, tmp_path)
    assert TestClient(app).get("/").status_code == 404
