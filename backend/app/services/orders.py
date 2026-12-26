"""Preview, place, track and cancel orders."""

import secrets
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.guardrails import high_value_reason
from app.models import Confirmation, Order, OrderItem, User, utcnow
from app.schemas import LineItem, OrderOut, PlaceOrderIn, PreviewOut
from app.services.cart import Line, cart_eta, cart_total, clear_cart, find_blocks, line_items, load_lines, lock_user
from app.services.errors import ShopError

CONFIRMATION_LIFETIME = timedelta(minutes=10)
STATUSES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CANCELLABLE = {"PLACED", "ACCEPTED"}


def _snapshot(user: User, lines: list[Line]) -> dict:
    """Exactly what the user agrees to. If any of it changes, they must preview again."""
    return {
        "address": user.address,
        "items": [[dish.id, quantity, dish.price] for dish, quantity in lines],
        "total": cart_total(lines),
    }


def _refuse_if_blocked(user: User, lines: list[Line]) -> None:
    """The profile or the restaurant may have changed since the dish was added."""
    for block in find_blocks(user, lines):
        raise ShopError(block.code, block.message)


def preview_order(db: Session, user: User) -> PreviewOut:
    user = lock_user(db, user)
    lines = load_lines(db, user)
    if not lines:
        raise ShopError("CART_EMPTY", "The cart is empty")
    _refuse_if_blocked(user, lines)

    confirmation = Confirmation(
        id=secrets.token_urlsafe(16),
        user_id=user.id,
        snapshot=_snapshot(user, lines),
        expires_at=utcnow() + CONFIRMATION_LIFETIME,
    )
    db.add(confirmation)
    total = cart_total(lines)
    reason = high_value_reason(total, user.budget)
    result = PreviewOut(
        confirmation_id=confirmation.id,
        expires_at=confirmation.expires_at,
        restaurant_name=lines[0][0].restaurant.name,
        items=line_items(lines),
        total=total,
        eta_minutes=cart_eta(lines, user.city),
        address=user.address,
        needs_extra_confirmation=reason is not None,
        extra_confirmation_reason=reason,
    )
    db.commit()
    return result


def place_order(db: Session, user: User, data: PlaceOrderIn) -> OrderOut:
    """All checks and all changes are one transaction: either everything happens or nothing does."""
    user = lock_user(db, user)
    now = utcnow()

    confirmation = db.scalar(
        select(Confirmation).where(Confirmation.id == data.confirmation_id, Confirmation.user_id == user.id)
    )
    if confirmation is None:  # the same answer for a made-up ID and for another user's ID
        raise ShopError("CONFIRMATION_INVALID", "Unknown confirmation ID. Preview the order first")
    if confirmation.used_at is not None:
        raise ShopError("CONFIRMATION_USED", "This confirmation ID was already used. Preview the order again")
    if confirmation.expires_at <= now:
        raise ShopError("CONFIRMATION_EXPIRED", "This confirmation ID has expired. Preview the order again")

    lines = load_lines(db, user)
    _refuse_if_blocked(user, lines)
    if confirmation.snapshot != _snapshot(user, lines):
        raise ShopError("CART_CHANGED", "The cart, a price or the address changed. Preview the order again")

    reason = high_value_reason(confirmation.snapshot["total"], user.budget)
    if reason and not data.confirm_high_value:
        raise ShopError("EXTRA_CONFIRMATION_REQUIRED", f"{reason}. Ask the user to confirm this separately")

    # Use up the ID. The database lets only one request match "used_at IS NULL".
    consumed = db.scalar(
        update(Confirmation)
        .where(
            Confirmation.id == data.confirmation_id,
            Confirmation.user_id == user.id,
            Confirmation.used_at.is_(None),
            Confirmation.expires_at > now,
        )
        .values(used_at=now)
        .returning(Confirmation.id)
        .execution_options(synchronize_session=False)
    )
    if consumed is None:
        raise ShopError("CONFIRMATION_USED", "This confirmation ID was already used. Preview the order again")

    # Cancel this user's other previews, so refilling the same cart always needs a new one.
    db.execute(
        update(Confirmation)
        .where(Confirmation.user_id == user.id, Confirmation.used_at.is_(None))
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )

    restaurant = lines[0][0].restaurant
    order = Order(
        id=f"ORD-{secrets.token_hex(5).upper()}",
        user_id=user.id,
        confirmation_id=consumed,
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        address=user.address,
        total=confirmation.snapshot["total"],
        eta_minutes=cart_eta(lines, user.city),
        placed_at=now,
        items=[OrderItem(dish_id=d.id, name=d.name, price=d.price, quantity=q) for d, q in lines],
    )
    db.add(order)
    clear_cart(db, user)
    db.commit()
    return _order_out(order)


def order_status(order: Order) -> str:
    """Worked out from the clock, so there is no background job and restarts don't matter."""
    if order.cancelled_at:
        return "CANCELLED"
    steps = int((utcnow() - order.placed_at).total_seconds() // get_settings().order_step_seconds)
    return STATUSES[min(steps, len(STATUSES) - 1)]


def _order_out(order: Order) -> OrderOut:
    status = order_status(order)
    return OrderOut(
        order_id=order.id,
        status=status,
        can_cancel=status in CANCELLABLE,
        restaurant_name=order.restaurant_name,
        items=[
            LineItem(dish_id=i.dish_id, name=i.name, quantity=i.quantity, unit_price=i.price, line_total=i.price * i.quantity)
            for i in order.items
        ],
        total=order.total,
        eta_minutes=order.eta_minutes,
        address=order.address,
        placed_at=order.placed_at,
    )


def track_order(db: Session, user: User, order_id: str | None = None) -> OrderOut:
    """One order, or the latest one if no ID is given."""
    query = select(Order).where(Order.user_id == user.id).options(selectinload(Order.items))
    if order_id is not None:
        query = query.where(Order.id == order_id)
    order = db.scalar(query.order_by(Order.placed_at.desc()).limit(1))
    if order is None:
        message = f"You have no order {order_id}" if order_id is not None else "You have no orders yet"
        raise ShopError("ORDER_NOT_FOUND", message)
    return _order_out(order)


def cancel_order(db: Session, user: User, order_id: str) -> OrderOut:
    user = lock_user(db, user)
    order = db.scalar(select(Order).where(Order.id == order_id, Order.user_id == user.id))
    if order is None:
        raise ShopError("ORDER_NOT_FOUND", f"You have no order {order_id}")
    status = order_status(order)
    if status not in CANCELLABLE:
        raise ShopError("CANNOT_CANCEL", f"The order is {status}. Only PLACED or ACCEPTED orders can be cancelled")
    order.cancelled_at = utcnow()
    db.commit()
    return _order_out(order)
