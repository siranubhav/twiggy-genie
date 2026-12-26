"""Accounts and tokens. The token is the only thing that says who a user is."""

import hashlib
import secrets
import uuid
from datetime import timedelta
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Token, User, utcnow
from app.schemas import EvalTokenIn, LoginIn, ProfilePatch, SignupIn
from app.services.errors import ShopError

TOKEN_LIFETIME = timedelta(days=30)

password_hasher = PasswordHasher()  # argon2id
# Checked when the email is unknown, so a wrong email takes as long as a wrong password.
DUMMY_HASH = password_hasher.hash("no such user")


def _hash_token(token: str) -> str:
    # A fast hash is fine here: a token is 32 random bytes, so it can't be guessed like a password.
    return hashlib.sha256(token.encode()).hexdigest()


def _add_token(db: Session, user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    db.add(Token(token_hash=_hash_token(token), user_id=user_id, expires_at=utcnow() + TOKEN_LIFETIME))
    return token


def _default_address(city: str) -> str:
    return f"City centre, {city}"


def _create_user(db: Session, *, city: str, address: str | None = None, **fields) -> str:
    user = User(id=f"U{uuid.uuid4().hex}", city=city, address=address or _default_address(city), **fields)
    db.add(user)
    db.flush()  # the user row must exist before its token
    token = _add_token(db, user.id)
    db.commit()
    return token


def signup(db: Session, data: SignupIn) -> str:
    fields = data.model_dump(exclude={"password", "email"})
    try:
        return _create_user(
            db, email=data.email.lower(), password_hash=password_hasher.hash(data.password), **fields
        )
    except IntegrityError as error:  # the unique email rule, so two parallel signups can't both win
        db.rollback()
        raise ShopError("EMAIL_TAKEN", "An account with this email already exists") from error


def login(db: Session, data: LoginIn) -> str:
    user = db.scalar(select(User).where(User.email == data.email.lower()))
    try:
        password_hasher.verify(user.password_hash if user else DUMMY_HASH, data.password)
    except VerifyMismatchError:
        user = None
    if user is None:
        raise ShopError("BAD_LOGIN", "Wrong email or password")
    token = _add_token(db, user.id)
    db.commit()
    return token


def create_eval_user(db: Session, data: EvalTokenIn) -> str:
    """A fresh user every time, so test runs never share a cart."""
    return _create_user(
        db, name="Eval user", city=data.city, diet=data.diet,
        allergens=data.allergens or [], budget=data.budget,
    )


def update_profile(db: Session, user: User, patch: ProfilePatch) -> User:
    changes = patch.model_dump(exclude_unset=True)
    if "city" in changes and changes["city"] != user.city and "address" not in changes:
        changes["address"] = _default_address(changes["city"])  # the old address is in the old city
    for name, value in changes.items():
        setattr(user, name, value)
    db.commit()
    return user


def user_for_token(db: Session, token: str) -> User | None:
    """Used by both the REST API and the MCP server."""
    return db.scalar(
        select(User)
        .join(Token, Token.user_id == User.id)
        .where(Token.token_hash == _hash_token(token), Token.expires_at > utcnow())
    )


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    user = user_for_token(db, credentials.credentials) if credentials else None
    if user is None:
        raise ShopError("UNAUTHORIZED", "Missing, invalid or expired token")
    return user
