"""FastAPI entry point."""

from fastapi import FastAPI

from app.api import health

app = FastAPI(title="Twiggy Genie")
app.include_router(health.router)
