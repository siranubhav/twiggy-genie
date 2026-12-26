"""Safety rules. Pure functions: no database and no web code, so they are easy to test.

Every rule is written once here and used by search, the menu, the cart and orders.
"""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, get_args

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
City = Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
Allergen = Literal["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"]

ALLERGENS: tuple[str, ...] = get_args(Allergen)

CITY_CENTRES: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
SPEED_KMPH = 25

MAX_QUANTITY = 20  # per dish
HIGH_VALUE_LIMIT = 2000  # rupees

# Which dish types each diet may eat. Jain has one more check, in check_dish.
ALLOWED_VEG_TYPES: dict[str, set[str]] = {
    "veg": {"veg"},
    "jain": {"veg"},
    "eggetarian": {"veg", "egg"},
    "nonveg": {"veg", "egg", "nonveg"},
}

# Everyday words -> the dataset's allergen names. Plurals are handled in normalise_allergens.
ALLERGEN_WORDS: dict[str, set[str]] = {
    **{name: {name} for name in ALLERGENS},
    "nut": {"peanut", "tree_nut"},
    "groundnut": {"peanut"},
    "almond": {"tree_nut"},
    "cashew": {"tree_nut"},
    "walnut": {"tree_nut"},
    "pistachio": {"tree_nut"},
    "milk": {"dairy"},
    "lactose": {"dairy"},
    "wheat": {"gluten"},
    "soya": {"soy"},
    "soybean": {"soy"},
    "prawn": {"shellfish"},
    "shrimp": {"shellfish"},
    "crab": {"shellfish"},
    "lobster": {"shellfish"},
}


@dataclass(frozen=True)
class Diner:
    """What the rules need to know about the person who is eating."""

    city: str
    diet: str
    allergens: frozenset[str]


@dataclass(frozen=True)
class Block:
    """Why something is refused."""

    code: str
    message: str


class UnknownAllergen(ValueError):
    pass


def normalise_allergens(words: Iterable[str]) -> set[str]:
    """Turn "Peanuts" or "milk" into dataset names. Unknown words raise, never pass silently."""
    found: set[str] = set()
    for word in words:
        key = re.sub(r"[\s_-]+", "_", word.strip().lower())
        match = ALLERGEN_WORDS.get(key) or ALLERGEN_WORDS.get(key.removesuffix("s"))
        if match is None:
            raise UnknownAllergen(
                f"Unknown allergen '{word}'. Use one of: {', '.join(ALLERGENS)}"
            )
        found |= match
    return found


def check_dish(dish, diet: str, allergens: Iterable[str]) -> Block | None:
    """Return why this person may not eat the dish, or None if it is safe."""
    unsafe = sorted(set(dish.allergens) & set(allergens))
    if unsafe:
        return Block("ALLERGEN_BLOCKED", f"{dish.name} contains {', '.join(unsafe)}")
    if dish.veg_type not in ALLOWED_VEG_TYPES[diet]:
        return Block("DIET_BLOCKED", f"{dish.name} is {dish.veg_type}, not allowed for a {diet} diet")
    if diet == "jain" and not dish.jain_friendly:
        return Block("DIET_BLOCKED", f"{dish.name} is not Jain-friendly")
    return None


def check_city(restaurant, city: str) -> Block | None:
    """The cart allows another city, with a warning. Preview and place refuse it."""
    if restaurant.city != city:
        return Block(
            "WRONG_CITY",
            f"{restaurant.name} is in {restaurant.city} and can't deliver to your address in {city}",
        )
    return None


def check_open(restaurant) -> Block | None:
    if not restaurant.is_open:
        return Block("RESTAURANT_CLOSED", f"{restaurant.name} is closed right now")
    return None


def travel_minutes(restaurant, city: str) -> int:
    """Haversine (straight-line over the globe) distance from the city centre, at 25 km/h."""
    lat1, lng1 = map(math.radians, CITY_CENTRES[city])
    lat2, lng2 = math.radians(restaurant.lat), math.radians(restaurant.lng)
    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    )
    distance_km = 2 * 6371 * math.asin(math.sqrt(a))
    return math.ceil(distance_km / SPEED_KMPH * 60)


def high_value_reason(total: int, budget: int | None) -> str | None:
    """Return why this total needs a second, separate yes, or None if it does not."""
    reasons = []
    if total > HIGH_VALUE_LIMIT:
        reasons.append(f"above ₹{HIGH_VALUE_LIMIT}")
    if budget is not None and total > budget:
        reasons.append(f"above your budget of ₹{budget}")
    return f"The total ₹{total} is {' and '.join(reasons)}" if reasons else None
