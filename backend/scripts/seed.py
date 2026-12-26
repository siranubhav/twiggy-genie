"""Create the tables and load the dataset. Safe to run twice: existing rows are updated.

Run from the backend folder:  python -m scripts.seed
"""

import json
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db import SessionLocal, engine
from app.models import Base, Dish, Restaurant

DATA = Path(__file__).resolve().parents[1] / "data"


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


if __name__ == "__main__":
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        restaurants, dishes = seed(session)
    print(f"Loaded {restaurants} restaurants and {dishes} dishes")
