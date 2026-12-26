"""Shorthand for what most routes need."""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import User

Db = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]
