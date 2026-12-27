"""Serves the built React page from the same address as the API, so there is one service to host."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def add_web_page(app: FastAPI, dist: Path = DIST) -> None:
    if not (dist / "index.html").exists():
        return  # not built, for example in the backend tests. Everything else still works.

    # Only these two paths, so /api, /mcp, /ping and /health can never be hidden by the page.
    app.mount("/assets", StaticFiles(directory=dist / "assets"))

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    def page() -> FileResponse:
        # Asset names change with every build, but this file must always be fresh.
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
