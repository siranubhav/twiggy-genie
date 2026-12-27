"""Create the tables and load the dataset. Safe to run twice: existing rows are updated.

Run from the backend folder:  python -m scripts.seed
"""

import json
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.auth import login, signup, update_profile, user_for_token
from app.db import SessionLocal, engine
from app.models import Base, Dish, Restaurant
from app.schemas import LoginIn, ProfilePatch, SignupIn
from app.services.errors import ShopError

DATA = Path(__file__).resolve().parents[1] / "data"

# Public test logins, listed in the README. They hold nothing private.
DEMO_PASSWORD = "twiggy-demo"
DEMO_PROFILES = {
    "veg@twiggy.example.com": {
        "name": "Demo Veg", "diet": "veg", "allergens": ["peanut"], "city": "Bengaluru",
        "address": "12 Demo Street, Bengaluru", "budget": None,
    },
    "nonveg@twiggy.example.com": {
        "name": "Demo Nonveg", "diet": "nonveg", "allergens": [], "city": "Mumbai",
        "address": "34 Demo Road, Mumbai", "budget": 500,
    },
}


def _load(db: Session, model: type[Base], filename: str) -> None:
    rows = json.loads((DATA / filename).read_text(encoding="utf-8"))
    columns = [c.name for c in model.__table__.columns]
    # Keeping only our columns is what leaves the restaurant descriptions out.
    rows = [{name: row[name] for name in columns} for row in rows]
    statement = insert(model)
    statement = statement.on_conflict_do_update(
        index_elements=["id"],
        set_={name: statement.excluded[name] for name in columns if name != "id"},
    )
    db.execute(statement, rows)


def seed(db: Session) -> tuple[int, int]:
    _load(db, Restaurant, "restaurants.json")
    _load(db, Dish, "dishes.json")
    db.commit()
    return (
        db.scalar(select(func.count()).select_from(Restaurant)),
        db.scalar(select(func.count()).select_from(Dish)),
    )


def seed_demo_users(db: Session) -> None:
    """Create the demo accounts, or put their profiles back to the start."""
    for email, profile in DEMO_PROFILES.items():
        try:
            signup(db, SignupIn(email=email, password=DEMO_PASSWORD, **profile))
        except ShopError:  # the account exists already
            token = login(db, LoginIn(email=email, password=DEMO_PASSWORD))
            update_profile(db, user_for_token(db, token), ProfilePatch(**profile))


if __name__ == "__main__":
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        restaurants, dishes = seed(session)
        seed_demo_users(session)
    print(f"Loaded {restaurants} restaurants and {dishes} dishes, and {len(DEMO_PROFILES)} demo accounts")
