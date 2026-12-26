from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, Db
from app.schemas import MenuOut, SearchFilters, SearchOut
from app.services import catalogue

router = APIRouter(prefix="/api/restaurants")


@router.get("")
def search(filters: Annotated[SearchFilters, Query()], user: CurrentUser, db: Db) -> SearchOut:
    return catalogue.search_restaurants(db, user.diner, filters)


@router.get("/{restaurant_id}/menu")
def menu(restaurant_id: str, user: CurrentUser, db: Db) -> MenuOut:
    return catalogue.get_menu(db, user.diner, restaurant_id)
