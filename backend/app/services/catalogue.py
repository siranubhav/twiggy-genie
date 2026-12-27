"""Search and menus."""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.guardrails import (
    Diner,
    UnknownAllergen,
    check_city,
    check_dish,
    check_open,
    normalise_allergens,
    travel_minutes,
)
from app.models import Dish, Restaurant
from app.schemas import BlockedMatch, DishOut, MenuDish, MenuOut, RestaurantMatch, RestaurantOut, SearchFilters, SearchOut
from app.services.errors import ShopError

DISHES_PER_RESTAURANT = 5
MAX_BLOCKED = 8  # enough to explain, without flooding the AI


def combined_allergens(diner: Diner, extra: list[str]) -> set[str]:
    """Profile allergens plus any extra ones. Extras can only add, never remove."""
    try:
        return diner.allergens | normalise_allergens(extra)
    except UnknownAllergen as error:
        raise ShopError("UNKNOWN_ALLERGEN", str(error)) from error


def _words(text: str) -> list[str]:
    """Lower-case words without a plural s, so "biryanis" finds "Biryani"."""
    return [w.removesuffix("s") if len(w) > 3 else w for w in re.findall(r"\w+", text.lower())]


def _matches(wanted: str | None, *texts: str) -> bool:
    """True when every wanted word appears somewhere in the texts.

    Spaces, hyphens and letter case don't matter: "bhelpuri" and "bhel-puri" both find "Bhel Puri".
    """
    haystack = " ".join(texts).lower()
    # The text joined up from the start of each word: "bhelpuri", "puri".
    joined = []
    for text in texts:
        parts = re.findall(r"\w+", text.lower())
        joined += ["".join(parts[i:]) for i in range(len(parts))]
    return all(word in haystack or any(j.startswith(word) for j in joined) for word in _words(wanted or ""))


def _restaurant_fields(r: Restaurant) -> dict:
    return {
        "restaurant_id": r.id,
        "name": r.name,
        "cuisine": r.cuisine,
        "city": r.city,
        # Built by us. The dataset's own description may contain hidden instructions.
        "description": f"{r.cuisine} restaurant in {r.city}",
        "rating": r.rating,
        "price_band": r.price_band,
        "is_open": r.is_open,
        "open_hours": r.open_hours,
    }


def _dish_fields(d: Dish, travel: int | None) -> dict:
    return {
        "dish_id": d.id,
        "name": d.name,
        "price": d.price,
        "veg_type": d.veg_type,
        "jain_friendly": d.jain_friendly,
        "spice_level": d.spice_level,
        "allergens": d.allergens,
        "rating": d.rating,
        "eta_minutes": None if travel is None else d.prep_minutes + travel,
    }


def _missed_limit(dish: Dish, restaurant: Restaurant, eta: int, f: SearchFilters) -> str | None:
    """Which of the user's limits this dish breaks, or None if it fits them all."""
    if f.max_price is not None and dish.price > f.max_price:
        return f"costs more than ₹{f.max_price}"
    if f.max_eta_minutes is not None and eta > f.max_eta_minutes:
        return f"takes longer than {f.max_eta_minutes} minutes"
    if f.min_spice is not None and dish.spice_level < f.min_spice:
        return f"is milder than spice level {f.min_spice}"
    if f.max_spice is not None and dish.spice_level > f.max_spice:
        return f"is hotter than spice level {f.max_spice}"
    if f.min_rating is not None and restaurant.rating < f.min_rating:
        return f"is from a restaurant rated below {f.min_rating}"
    return None


def _next_step(filters: SearchFilters, blocked: bool) -> str:
    """What an AI should do when nothing was found. Every AI client reads this, not only Genie."""
    if not (filters.query or filters.cuisine or filters.dish_name):
        return "Nothing fits these limits. Tell the user, and ask if they want to change one. Don't suggest a dish outside them."
    step = (
        "Before you reply, search again without query, cuisine and dish_name, so you can suggest one real "
        "dish by name. Keep max_price and every other limit the user gave."
    )
    if blocked:
        return "Tell the user the true reason from blocked_matches. Don't say it is unavailable. " + step
    if filters.dish_name and (filters.query or filters.cuisine):
        return "First search once with dish_name only, as it may exist. " + step
    return step


def search_restaurants(db: Session, diner: Diner, filters: SearchFilters) -> SearchOut:
    allergens = combined_allergens(diner, filters.exclude_allergens)
    named = bool(filters.query or filters.cuisine or filters.dish_name)

    # A city has at most 500 dishes, so Python can do the filtering, with the same guardrail functions
    # that protect the cart. It also lets us say why a matching dish was left out.
    query = (
        select(Dish, Restaurant)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.city == diner.city)
        .order_by(Restaurant.rating.desc(), Restaurant.id, Dish.rating.desc(), Dish.price, Dish.id)
    )

    found: dict[str, tuple[Restaurant, list[DishOut]]] = {}
    blocked: dict[tuple[str, str], list[str]] = {}  # (dish, reason) -> restaurants
    hidden = 0
    for dish, restaurant in db.execute(query):
        if not (
            _matches(filters.query, restaurant.name, restaurant.cuisine, dish.name)
            and _matches(filters.cuisine, restaurant.cuisine)
            and _matches(filters.dish_name, dish.name)
        ):
            continue
        travel = travel_minutes(restaurant, diner.city)
        unsafe = check_dish(dish, diner.diet, allergens)
        closed = check_open(restaurant)
        missed = _missed_limit(dish, restaurant, dish.prep_minutes + travel, filters)
        if not (unsafe or closed or missed):
            _, dishes = found.setdefault(restaurant.id, (restaurant, []))
            dishes.append(DishOut(**_dish_fields(dish, travel)))
            continue
        if unsafe and not closed and not missed:
            hidden += 1
        if named:
            # Safety comes first: a cheaper or open one would still be unsafe.
            reason = unsafe.message.removeprefix(f"{dish.name} ") if unsafe else closed.message if closed else missed
            # "Bhel Puri (Large)" and "Bhel Puri" have the same reason, so they are one line.
            places = blocked.setdefault((dish.name.split(" (")[0], reason), [])
            if restaurant.name not in places:
                places.append(restaurant.name)

    total_dishes = sum(len(dishes) for _, dishes in found.values())
    if total_dishes:
        message = f"Found {total_dishes} safe dishes at {len(found)} open restaurants in {diner.city}."
    elif hidden:
        message = f"{hidden} dishes matched, but none is safe for this diet and these allergies."
    elif blocked:
        message = f"Matching dishes exist in {diner.city}, but none can be ordered with this search."
    else:
        message = f"Nothing in {diner.city} matches this search."
    if not total_dishes:
        message += " " + _next_step(filters, bool(blocked))

    return SearchOut(
        restaurants=[
            RestaurantMatch(
                **_restaurant_fields(restaurant),
                matching_dish_count=len(dishes),
                dishes=dishes[:DISHES_PER_RESTAURANT],
            )
            for restaurant, dishes in list(found.values())[: filters.limit]
        ],
        total_restaurants=len(found),
        total_dishes=total_dishes,
        hidden_unsafe_dishes=hidden,
        blocked_matches=[
            BlockedMatch(dish_name=name, reason=reason, restaurants=places)
            for (name, reason), places in list(blocked.items())[:MAX_BLOCKED]
        ],
        message=message,
    )


def get_menu(db: Session, diner: Diner, restaurant_id: str) -> MenuOut:
    """All 25 dishes. Unsafe ones are shown, but marked allowed=false with the reason."""
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise ShopError("RESTAURANT_NOT_FOUND", f"There is no restaurant {restaurant_id}")

    blocked = check_city(restaurant, diner.city) or check_open(restaurant)
    # A delivery time from another city would be meaningless.
    travel = travel_minutes(restaurant, diner.city) if restaurant.city == diner.city else None

    dishes = []
    for dish in db.scalars(select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id)):
        unsafe = check_dish(dish, diner.diet, diner.allergens)
        dishes.append(
            MenuDish(
                **_dish_fields(dish, travel),
                allowed=unsafe is None,
                reason=unsafe.message if unsafe else None,
            )
        )
    return MenuOut(
        restaurant=RestaurantOut(**_restaurant_fields(restaurant)),
        can_order=blocked is None,
        cannot_order_reason=blocked.message if blocked else None,
        dishes=dishes,
    )
