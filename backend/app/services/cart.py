"""The cart. Every change is checked first, and a refused change alters nothing."""

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload

from app.guardrails import MAX_QUANTITY, check_city, check_dish, check_open, travel_minutes
from app.models import Cart, CartItem, Dish, User
from app.schemas import AddToCartIn, CartOut, LineItem
from app.services.catalogue import combined_allergens
from app.services.errors import ShopError

Line = tuple[Dish, int]  # a dish and how many of it


def lock_user(db: Session, user: User) -> User:
    """Make this user's requests take turns until the transaction ends, and reload the profile.

    populate_existing matters: while we waited for the lock, the allergies may have changed.
    """
    query = select(User).where(User.id == user.id).with_for_update()
    return db.scalars(query, execution_options={"populate_existing": True}).one()


def load_lines(db: Session, user: User) -> list[Line]:
    query = (
        select(Dish, CartItem.quantity)
        .join(CartItem, CartItem.dish_id == Dish.id)
        .where(CartItem.user_id == user.id)
        .options(joinedload(Dish.restaurant))
        .order_by(Dish.id)
    )
    rows = db.execute(query, execution_options={"populate_existing": True})
    return [(dish, quantity) for dish, quantity in rows]


def line_items(lines: list[Line]) -> list[LineItem]:
    return [
        LineItem(dish_id=d.id, name=d.name, quantity=q, unit_price=d.price, line_total=d.price * q)
        for d, q in lines
    ]


def cart_total(lines: list[Line]) -> int:
    return sum(dish.price * quantity for dish, quantity in lines)


def cart_eta(lines: list[Line], city: str) -> int:
    """The slowest dish decides when the food is ready."""
    return max(dish.prep_minutes for dish, _ in lines) + travel_minutes(lines[0][0].restaurant, city)


def find_blocks(user: User, lines: list[Line]) -> list:
    """Everything that stops this cart from being ordered right now."""
    if not lines:
        return []
    restaurant = lines[0][0].restaurant
    blocks = [check_city(restaurant, user.city), check_open(restaurant)]
    blocks += [check_dish(dish, user.diet, user.allergens) for dish, _ in lines]
    return [block for block in blocks if block]


def _cart_out(user: User, lines: list[Line]) -> CartOut:
    restaurant = lines[0][0].restaurant if lines else None
    too_far = check_city(restaurant, user.city) if restaurant else None
    return CartOut(
        restaurant_id=restaurant.id if restaurant else None,
        restaurant_name=restaurant.name if restaurant else None,
        items=line_items(lines),
        total=cart_total(lines),
        # A delivery time from another city would be meaningless.
        eta_minutes=cart_eta(lines, user.city) if restaurant and not too_far else None,
        outside_delivery_area=too_far is not None,
        problems=[block.message for block in find_blocks(user, lines)],
    )


def view_cart(db: Session, user: User) -> CartOut:
    return _cart_out(user, load_lines(db, user))


def clear_cart(db: Session, user: User) -> None:
    db.execute(delete(Cart).where(Cart.user_id == user.id))  # its items go with it


def add_to_cart(db: Session, user: User, data: AddToCartIn) -> CartOut:
    allergens = combined_allergens(user.diner, data.exclude_allergens)
    user = lock_user(db, user)
    allergens |= set(user.allergens)
    lines = load_lines(db, user)
    in_cart = {dish.id: quantity for dish, quantity in lines}

    lowest = 1 if data.mode == "add" else 0
    if data.quantity < lowest:
        raise ShopError("INVALID_QUANTITY", f"Quantity must be at least {lowest} when mode is '{data.mode}'")

    dish = db.get(Dish, data.dish_id)
    if dish is None:
        raise ShopError("DISH_NOT_FOUND", f"There is no dish {data.dish_id}")

    if data.quantity == 0:  # removing is always allowed, even if the dish has become unsafe
        db.execute(delete(CartItem).where(CartItem.user_id == user.id, CartItem.dish_id == dish.id))
        if set(in_cart) <= {dish.id}:
            clear_cart(db, user)
    else:
        # Another city is allowed here: the result carries an outside_delivery_area warning.
        block = check_open(dish.restaurant) or check_dish(dish, user.diet, allergens)
        if block:
            raise ShopError(block.code, block.message)
        if lines and lines[0][0].restaurant_id != dish.restaurant_id:
            raise ShopError(
                "DIFFERENT_RESTAURANT",
                f"The cart has items from {lines[0][0].restaurant.name}. Ask the user whether to remove "
                f"them (set each quantity to 0) before adding from {dish.restaurant.name}",
            )
        quantity = data.quantity + (in_cart.get(dish.id, 0) if data.mode == "add" else 0)
        if quantity > MAX_QUANTITY:
            raise ShopError("QUANTITY_LIMIT", f"At most {MAX_QUANTITY} of one dish. This would make {quantity}")

        db.execute(
            insert(Cart).values(user_id=user.id, restaurant_id=dish.restaurant_id).on_conflict_do_nothing()
        )
        db.execute(
            insert(CartItem)
            .values(user_id=user.id, dish_id=dish.id, quantity=quantity)
            .on_conflict_do_update(index_elements=["user_id", "dish_id"], set_={"quantity": quantity})
        )

    result = _cart_out(user, load_lines(db, user))
    db.commit()
    return result
