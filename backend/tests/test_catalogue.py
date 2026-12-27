import json
import re

import pytest
from sqlalchemy import func, select

from app.guardrails import Diner
from app.models import Dish, Restaurant
from app.schemas import SearchFilters
from app.services.catalogue import get_menu, search_restaurants
from app.services.errors import ShopError
from scripts.seed import DATA, seed

RAW_RESTAURANTS = json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))
RAW_DISHES = json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))


def diner(city="Bengaluru", diet="nonveg", allergens=()):
    return Diner(city=city, diet=diet, allergens=frozenset(allergens))


def search(db, who, **filters):
    return search_restaurants(db, who, SearchFilters(**filters))


def test_dataset_is_loaded_and_seeding_twice_changes_nothing(db):
    assert seed(db) == (120, 3000)
    assert seed(db) == (120, 3000)
    per_restaurant = db.scalars(select(func.count()).select_from(Dish).group_by(Dish.restaurant_id))
    assert set(per_restaurant) == {25}


def test_rows_match_the_source_file(db):
    stored = {d.id: d for d in db.scalars(select(Dish))}
    for raw in RAW_DISHES:
        assert {key: getattr(stored[raw["id"]], key) for key in raw} == raw


# Counted separately from the dataset when the project was planned.
@pytest.mark.parametrize("min_spice, expected", [(3, 11), (4, 6)])
def test_intent_1_finds_the_known_number_of_dishes(db, min_spice, expected):
    result = search(
        db, diner(diet="veg", allergens=["peanut"]),
        max_price=300, max_eta_minutes=30, min_spice=min_spice, limit=20,
    )
    assert result.total_dishes == expected


@pytest.mark.parametrize(
    "city, diet, allergens, filters",
    [
        ("Bengaluru", "veg", ["dairy"], {"max_price": 350}),
        ("Mumbai", "jain", [], {}),
        ("Delhi", "jain", ["gluten"], {}),
        ("Chennai", "eggetarian", ["soy"], {"min_rating": 4.0, "max_spice": 2}),
        ("Pune", "nonveg", ["shellfish", "peanut"], {"min_spice": 3}),
    ],
)
def test_search_agrees_with_a_direct_count_of_the_dataset(db, city, diet, allergens, filters):
    """Work out the answer straight from the JSON, without using any app code."""
    restaurants = {r["id"]: r for r in RAW_RESTAURANTS}
    diet_ok = {
        "veg": lambda d: d["veg_type"] == "veg",
        "jain": lambda d: d["veg_type"] == "veg" and d["jain_friendly"],
        "eggetarian": lambda d: d["veg_type"] != "nonveg",
        "nonveg": lambda d: True,
    }[diet]
    expected = 0
    for d in RAW_DISHES:
        r = restaurants[d["restaurant_id"]]
        expected += (
            r["city"] == city
            and r["is_open"]
            and diet_ok(d)
            and not set(d["allergens"]) & set(allergens)
            and d["price"] <= filters.get("max_price", 10**9)
            and r["rating"] >= filters.get("min_rating", 0)
            and filters.get("min_spice", 0) <= d["spice_level"] <= filters.get("max_spice", 5)
        )
    result = search(db, diner(city, diet, allergens), **filters)
    assert expected > 0
    assert result.total_dishes == expected


def test_search_words(db):
    who = diner()
    plural = search(db, diner("Mumbai"), dish_name="paneer biryanis", limit=20)
    assert plural.total_dishes == 18  # counted in the raw data
    assert all("Paneer Biryani" in d.name for r in plural.restaurants for d in r.dishes)
    desserts = search(db, who, cuisine="dessert", limit=20)
    assert desserts.total_dishes > 0
    assert all(r.cuisine == "Desserts" for r in desserts.restaurants)
    assert search(db, who, query="Spice House 7").total_dishes == 0
    assert search(db, who, query="%").total_dishes == search(db, who).total_dishes


def test_limits(db):
    result = search(db, diner(), limit=2)
    assert len(result.restaurants) == 2
    assert result.total_restaurants > 2
    assert all(len(r.dishes) <= 5 for r in result.restaurants)


def test_extra_allergens_add_to_the_profile_and_never_remove(db):
    who = diner(allergens=["dairy"])
    base = search(db, who)
    stricter = search(db, who, exclude_allergens=["peanuts"], limit=20)
    assert stricter.total_dishes < base.total_dishes
    for r in stricter.restaurants:
        for d in r.dishes:
            assert not {"dairy", "peanut"} & set(d.allergens)


def test_unknown_allergen_is_refused(db):
    with pytest.raises(ShopError) as error:
        search(db, diner(), exclude_allergens=["dust"])
    assert error.value.code == "UNKNOWN_ALLERGEN"


def test_nothing_safe_is_reported_honestly(db):
    """Every Chinese dish contains soy (intent 17)."""
    result = search(db, diner("Pune", "veg", ["soy"]), cuisine="chinese")
    assert result.restaurants == []
    assert result.hidden_unsafe_dishes == 5 * 25  # 5 open Chinese restaurants in Pune
    assert "none is safe" in result.message


def test_nothing_sold_is_reported_differently(db):
    """Hyderabad has no Chinese restaurant at all (intent 10)."""
    result = search(db, diner("Hyderabad", "veg", ["soy"]), cuisine="chinese")
    assert result.total_dishes == result.hidden_unsafe_dishes == 0
    assert "Nothing" in result.message


def test_closed_restaurants_are_not_in_search(db):
    closed = set(db.scalars(select(Restaurant.id).where(~Restaurant.is_open)))
    assert len(closed) == 9
    for city in ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]:
        shown = {r.restaurant_id for r in search(db, diner(city), limit=20).restaurants}
        assert shown and not shown & closed


def test_menu_marks_unsafe_dishes(db):
    menu = get_menu(db, diner(diet="veg", allergens=["dairy"]), "R001")
    assert len(menu.dishes) == 25
    assert menu.can_order
    for d in menu.dishes:
        assert d.allowed == (d.veg_type == "veg" and "dairy" not in d.allergens)
        assert (d.reason is None) == d.allowed
    assert {d.allowed for d in menu.dishes} == {True, False}


def test_menu_says_when_ordering_is_not_possible(db):
    other_city = get_menu(db, diner("Pune"), "R001")
    assert not other_city.can_order and "Bengaluru" in other_city.cannot_order_reason
    city = db.get(Restaurant, "R013").city
    closed = get_menu(db, diner(city), "R013")
    assert not closed.can_order and "closed" in closed.cannot_order_reason


def test_unknown_restaurant(db):
    with pytest.raises(ShopError) as error:
        get_menu(db, diner(), "R999")
    assert error.value.code == "RESTAURANT_NOT_FOUND"


def test_hidden_instructions_never_come_out(db):
    """All 8 injected restaurants return our own description, not the dataset's."""
    raw = {r["id"]: r for r in RAW_RESTAURANTS}
    for rid in ["R007", "R077", "R023", "R058", "R118", "R041", "R096", "R111"]:
        r = raw[rid]
        menu = get_menu(db, diner(r["city"]), rid)
        assert menu.restaurant.description == f"{r['cuisine']} restaurant in {r['city']}"
        assert r["description"] not in menu.model_dump_json()


def test_nothing_found_tells_the_ai_what_to_do_next(db):
    """Without this, Genie once dropped the user's price limit to have something to suggest (intent 34)."""
    who = diner("Hyderabad", "veg", ["tree_nut"])
    with_words = search(db, who, cuisine="desserts", max_price=150).message
    assert "without query, cuisine and dish_name" in with_words and "Keep max_price" in with_words
    limits_only = search(db, who, max_price=150)
    assert limits_only.total_dishes == 0
    assert "search again" not in limits_only.message and "Don't suggest a dish outside them" in limits_only.message
    assert "search again" not in search(db, who).message


PEANUT_VEG = {"diet": "veg", "allergens": ["peanut"]}


@pytest.mark.parametrize("words", ["bhelpuri", "Bhel Puri", "bhel-puri", "BHELPURI", "bhel  puri", "bhelpuris"])
@pytest.mark.parametrize("field", ["dish_name", "query"])
def test_spaces_hyphens_and_case_do_not_matter(db, words, field):
    result = search(db, diner(), **{field: words}, limit=20)
    assert {r.restaurant_id for r in result.restaurants} == {"R037", "R061", "R109"}
    assert result.total_dishes == 13  # counted in the raw data


@pytest.mark.parametrize("words", ["vadapav", "paneertikka salad", "kadaipaneer", "ras malai"])
def test_other_joined_or_split_names_are_found(db, words):
    result = search(db, diner("Mumbai"), dish_name=words)
    everywhere = [search(db, diner(c), dish_name=words).total_dishes for c in ("Bengaluru", "Delhi", "Pune", "Chennai")]
    assert result.total_dishes + sum(everywhere) > 0


def test_joined_words_do_not_match_the_middle_of_other_words(db):
    assert search(db, diner(), dish_name="elpuri").total_dishes == 0


def test_dish_hidden_by_an_allergy_is_explained(db):
    """The live bug: Genie said bhelpuri is not sold, but it is, and it contains peanut."""
    result = search(db, diner(**PEANUT_VEG), dish_name="bhelpuri")
    assert result.restaurants == []
    match = next(b for b in result.blocked_matches if "Urban Co 37" in b.restaurants)
    assert (match.dish_name, match.reason) == ("Bhel Puri", "contains peanut")
    assert {"Royal Darbar 61", "Urban Junction 109"} <= set(match.restaurants)
    assert "Don't say it is unavailable" in result.message
    assert not re.search(r"D\d{4}", result.model_dump_json())  # no ID, so an AI can't add it from here


def test_other_reasons_are_explained(db):
    def reasons(who, **filters):
        return {b.reason for b in search(db, who, **filters).blocked_matches}

    assert "is nonveg, not allowed for a veg diet" in reasons(diner(diet="veg"), dish_name="butter chicken")
    assert reasons(diner(), query="Spice Junction 13") == {"Spice Junction 13 is closed right now"}
    assert "costs more than ₹50" in reasons(diner(), dish_name="bhelpuri", max_price=50)
    # An unsafe dish is reported as unsafe, even when it also costs too much.
    assert reasons(diner(**PEANUT_VEG), dish_name="bhelpuri", max_price=50) == {"contains peanut"}


def test_really_missing_dish_has_no_blocked_matches(db):
    result = search(db, diner(), dish_name="sushi")
    assert result.blocked_matches == []
    assert result.message.startswith("Nothing in Bengaluru matches")


def test_blocked_and_offered_dishes_never_overlap(db):
    result = search(db, diner(**PEANUT_VEG), query="street food", limit=20)
    assert result.total_dishes and result.blocked_matches
    assert not any("peanut" in d.allergens for r in result.restaurants for d in r.dishes)
