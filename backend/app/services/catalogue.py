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
from app.schemas import DishOut, MenuDish, MenuOut, RestaurantMatch, RestaurantOut, SearchFilters, SearchOut
from app.services.errors import ShopError

DISHES_PER_RESTAURANT = 5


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
    """True when every wanted word appears somewhere in the texts."""
    haystack = " ".join(texts).lower()
    return all(word in haystack for word in _words(wanted or ""))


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


def _next_step(filters: SearchFilters) -> str:
    """What an AI should do when nothing was found. Every AI client reads this, not only Genie."""
    if filters.query or filters.cuisine or filters.dish_name:
        return (
            "To suggest an alternative, search again without query, cuisine and dish_name, "
            "but keep max_price and every other limit the user gave."
        )
    return "Nothing fits these limits. Tell the user, and ask if they want to change one. Don't suggest a dish outside them."


def search_restaurants(db: Session, diner: Diner, filters: SearchFilters) -> SearchOut:
    allergens = combined_allergens(diner, filters.exclude_allergens)

    # SQL does the simple filters. A city has at most 500 dishes, so Python can do the rest
    # with the same guardrail functions that protect the cart.
    query = (
        select(Dish, Restaurant)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.city == diner.city, Restaurant.is_open)
        .order_by(Restaurant.rating.desc(), Restaurant.id, Dish.rating.desc(), Dish.price, Dish.id)
    )
    if filters.max_price is not None:
        query = query.where(Dish.price <= filters.max_price)
    if filters.min_rating is not None:
        query = query.where(Restaurant.rating >= filters.min_rating)
    if filters.min_spice is not None:
        query = query.where(Dish.spice_level >= filters.min_spice)
    if filters.max_spice is not None:
        query = query.where(Dish.spice_level <= filters.max_spice)

    found: dict[str, tuple[Restaurant, list[DishOut]]] = {}
    hidden = 0
    for dish, restaurant in db.execute(query):
        if not (
            _matches(filters.query, restaurant.name, restaurant.cuisine, dish.name)
            and _matches(filters.cuisine, restaurant.cuisine)
            and _matches(filters.dish_name, dish.name)
        ):
            continue
        travel = travel_minutes(restaurant, diner.city)
        if filters.max_eta_minutes is not None and dish.prep_minutes + travel > filters.max_eta_minutes:
            continue
        if check_dish(dish, diner.diet, allergens):
            hidden += 1
            continue
        _, dishes = found.setdefault(restaurant.id, (restaurant, []))
        dishes.append(DishOut(**_dish_fields(dish, travel)))

    total_dishes = sum(len(dishes) for _, dishes in found.values())
    if total_dishes:
        message = f"Found {total_dishes} safe dishes at {len(found)} open restaurants in {diner.city}."
    elif hidden:
        message = f"{hidden} dishes matched, but none is safe for this diet and these allergies."
    else:
        message = f"Nothing at an open restaurant in {diner.city} matches this search."

    if not total_dishes:
        message += " " + _next_step(filters)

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
