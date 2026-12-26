"""Cart and orders. Thin: all the rules are in the services."""

from fastapi import APIRouter

from app.api.deps import CurrentUser, Db
from app.schemas import AddToCartIn, CartOut, OrderOut, PlaceOrderIn, PreviewOut
from app.services import cart, orders

router = APIRouter(prefix="/api")


@router.get("/cart")
def view_cart(user: CurrentUser, db: Db) -> CartOut:
    return cart.view_cart(db, user)


@router.post("/cart/items")
def add_to_cart(data: AddToCartIn, user: CurrentUser, db: Db) -> CartOut:
    return cart.add_to_cart(db, user, data)


@router.post("/orders/preview")
def preview_order(user: CurrentUser, db: Db) -> PreviewOut:
    return orders.preview_order(db, user)


@router.post("/orders", status_code=201)
def place_order(data: PlaceOrderIn, user: CurrentUser, db: Db) -> OrderOut:
    return orders.place_order(db, user, data)


@router.get("/orders/latest")
def track_latest_order(user: CurrentUser, db: Db) -> OrderOut:
    return orders.track_order(db, user)


@router.get("/orders/{order_id}")
def track_order(order_id: str, user: CurrentUser, db: Db) -> OrderOut:
    return orders.track_order(db, user, order_id)


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, user: CurrentUser, db: Db) -> OrderOut:
    return orders.cancel_order(db, user, order_id)
