"""/ping says the app is awake. /health also proves it can reach the database."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db import get_db

logger = logging.getLogger(__name__)
router = APIRouter()


# HEAD too, because many uptime monitors send HEAD instead of GET.
@router.api_route("/ping", methods=["GET", "HEAD"], include_in_schema=False)
async def ping() -> dict[str, str]:
    """For Render and the uptime monitor. Never use the database here, so Neon can sleep."""
    return {"status": "ok"}


@router.get("/health")
def health(db: Annotated[Session, Depends(get_db)]) -> dict[str, str]:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        # Details go to our log only. They could reveal the database host.
        logger.exception("Health check could not reach the database")
        raise HTTPException(status_code=503, detail="Database unavailable")
    return {"status": "ok", "database": "ok"}
