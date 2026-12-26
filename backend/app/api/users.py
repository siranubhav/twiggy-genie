"""Signup, login, profile, and the token endpoint for the judges' tests."""

from fastapi import APIRouter

from app import auth
from app.api.deps import CurrentUser, Db
from app.models import User
from app.schemas import EvalTokenIn, LoginIn, ProfileOut, ProfilePatch, SignupIn, TokenOut

router = APIRouter(prefix="/api")


def _profile(user: User) -> ProfileOut:
    return ProfileOut(
        user_id=user.id, name=user.name, email=user.email, diet=user.diet, allergens=user.allergens,
        city=user.city, address=user.address, budget=user.budget,
    )


@router.post("/auth/signup", status_code=201)
def signup(data: SignupIn, db: Db) -> TokenOut:
    return TokenOut(token=auth.signup(db, data))


@router.post("/auth/login")
def login(data: LoginIn, db: Db) -> TokenOut:
    return TokenOut(token=auth.login(db, data))


@router.post("/eval/token")
def eval_token(data: EvalTokenIn, db: Db) -> TokenOut:
    """Fixed contract: no login needed, and a fresh user every time."""
    return TokenOut(token=auth.create_eval_user(db, data))


@router.get("/me")
def get_profile(user: CurrentUser) -> ProfileOut:
    return _profile(user)


@router.patch("/me")
def update_profile(patch: ProfilePatch, user: CurrentUser, db: Db) -> ProfileOut:
    return _profile(auth.update_profile(db, user, patch))
