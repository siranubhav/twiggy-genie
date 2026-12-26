from types import SimpleNamespace

import pytest

from app.guardrails import UnknownAllergen, check_dish, normalise_allergens


def dish(veg_type="veg", jain=False, allergens=()):
    return SimpleNamespace(name="Test", veg_type=veg_type, jain_friendly=jain, allergens=list(allergens))


@pytest.mark.parametrize(
    "words, expected",
    [
        (["peanuts"], {"peanut"}),
        (["nuts"], {"peanut", "tree_nut"}),
        (["Tree Nuts"], {"tree_nut"}),
        (["tree-nut"], {"tree_nut"}),
        (["milk"], {"dairy"}),
        (["prawn"], {"shellfish"}),
        ([" EGGS ", "soya"], {"egg", "soy"}),
        ([], set()),
    ],
)
def test_allergen_words(words, expected):
    assert normalise_allergens(words) == expected


@pytest.mark.parametrize("word", ["dust", "", "s", "peanut; dairy"])
def test_unknown_allergens_raise(word):
    with pytest.raises(UnknownAllergen):
        normalise_allergens([word])


@pytest.mark.parametrize(
    "diet, allowed",
    [
        ("veg", {"veg", "veg+jain"}),
        ("jain", {"veg+jain"}),
        ("eggetarian", {"veg", "veg+jain", "egg"}),
        ("nonveg", {"veg", "veg+jain", "egg", "nonveg"}),
    ],
)
def test_diet_table(diet, allowed):
    dishes = {"veg": dish(), "veg+jain": dish(jain=True), "egg": dish("egg"), "nonveg": dish("nonveg")}
    assert {name for name, d in dishes.items() if check_dish(d, diet, []) is None} == allowed


def test_allergen_block_names_the_allergen():
    block = check_dish(dish(allergens=["peanut", "soy"]), "nonveg", {"peanut"})
    assert block.code == "ALLERGEN_BLOCKED"
    assert "contains peanut" in block.message
