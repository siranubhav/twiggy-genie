"""Typed inputs and outputs, shared by the REST API and the MCP tools."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, EmailStr, Field

from app.guardrails import City, Diet, normalise_allergens

# "peanuts" becomes "peanut". An unknown allergen gives a 422 error.
AllergenList = Annotated[list[str], AfterValidator(lambda words: sorted(normalise_allergens(words)))]


def _tidy_city(value):
    """Accept "pune", "BANGALORE" or no city at all. An unknown city is still refused."""
    if value is None:
        return "Bengaluru"
    if isinstance(value, str):
        value = value.strip().title()
        return "Bengaluru" if value == "Bangalore" else value
    return value


LooseCity = Annotated[City, BeforeValidator(_tidy_city)]
Budget = Annotated[int, Field(gt=0)]


# The search options. Named types, so the REST API and the MCP tool share the same limits and help text.
Query = Annotated[str | None, Field(description="Words to find in the restaurant, cuisine or dish name")]
Cuisine = Annotated[str | None, Field(description="For example Chinese, South Indian, Biryani, Desserts")]
DishName = Annotated[str | None, Field(description="For example paneer biryani")]
MaxPrice = Annotated[int | None, Field(ge=0, description="Highest price of one dish, in rupees")]
MinRating = Annotated[float | None, Field(ge=0, le=5, description="Lowest restaurant rating")]
MaxEta = Annotated[int | None, Field(ge=0, description="Longest delivery time in minutes")]
MinSpice = Annotated[int | None, Field(ge=0, le=5, description="0 is mild, 5 is hottest. Spicy means 3 or more")]
MaxSpice = Annotated[int | None, Field(ge=0, le=5, description="Use 1 or less for mild food")]
ExtraAllergens = Annotated[
    list[str], Field(description="More allergens to avoid. The user's saved allergies always apply too")
]
Limit = Annotated[int, Field(ge=1, le=20, description="How many restaurants to return")]

# The add_to_cart options, shared in the same way.
Quantity = Annotated[int, Field(description="1 to 20. With mode 'set', 0 removes the dish")]
CartMode = Annotated[
    Literal["add", "set"], Field(description="add: this many more. set: exactly this many")
]


class SearchFilters(BaseModel):
    """Every filter is optional. They can only narrow the results, never loosen a safety rule."""

    query: Query = None
    cuisine: Cuisine = None
    dish_name: DishName = None
    max_price: MaxPrice = None
    min_rating: MinRating = None
    max_eta_minutes: MaxEta = None
    min_spice: MinSpice = None
    max_spice: MaxSpice = None
    exclude_allergens: ExtraAllergens = []
    limit: Limit = 5


class DishOut(BaseModel):
    dish_id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    rating: float
    eta_minutes: int | None


class RestaurantOut(BaseModel):
    restaurant_id: str
    name: str
    cuisine: str
    city: str
    description: str
    rating: float
    price_band: int
    is_open: bool
    open_hours: str


class RestaurantMatch(RestaurantOut):
    matching_dish_count: int
    dishes: list[DishOut]


class BlockedMatch(BaseModel):
    """A dish that matches the user's words but can't be ordered. It has no dish ID on purpose."""

    dish_name: str
    reason: str
    restaurants: list[str]


class SearchOut(BaseModel):
    restaurants: list[RestaurantMatch]
    total_restaurants: int
    total_dishes: int
    hidden_unsafe_dishes: int = Field(description="Dishes that matched but break the user's diet or allergies")
    blocked_matches: list[BlockedMatch] = Field(
        description="Dishes that match the words but can't be ordered, and why. Explain the reason. Never offer them"
    )
    message: str


class MenuDish(DishOut):
    allowed: bool
    reason: str | None


class MenuOut(BaseModel):
    restaurant: RestaurantOut
    can_order: bool
    cannot_order_reason: str | None
    dishes: list[MenuDish]


class SignupIn(BaseModel):
    email: EmailStr
    password: Annotated[str, Field(min_length=8, max_length=128)]
    name: Annotated[str, Field(min_length=1, max_length=80)]
    diet: Diet
    allergens: AllergenList = []
    city: City
    address: Annotated[str, Field(min_length=1, max_length=300)] | None = None
    budget: Budget | None = None


class LoginIn(BaseModel):
    email: EmailStr
    password: Annotated[str, Field(max_length=128)]


class EvalTokenIn(BaseModel):
    diet: Diet
    allergens: AllergenList | None = None
    city: LooseCity = "Bengaluru"
    budget: Budget | None = None


class TokenOut(BaseModel):
    token: str


class ProfileOut(BaseModel):
    user_id: str
    name: str
    email: str | None
    diet: Diet
    allergens: list[str]
    city: City
    address: str
    budget: int | None


class ProfilePatch(BaseModel):
    """Send only the fields to change. The defaults are never used: we read only what was sent.

    Only budget may be null, which removes it.
    """

    name: Annotated[str, Field(min_length=1, max_length=80)] = ""
    diet: Diet = "veg"
    allergens: AllergenList = []
    city: City = "Pune"
    address: Annotated[str, Field(min_length=1, max_length=300)] = ""
    budget: Budget | None = None


class AddToCartIn(BaseModel):
    dish_id: str
    quantity: Quantity = 1
    mode: CartMode = "add"
    exclude_allergens: ExtraAllergens = []


class LineItem(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int


class CartOut(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[LineItem]
    total: int
    eta_minutes: int | None
    outside_delivery_area: bool = Field(
        description="Warning: the restaurant is in another city, so this cart can't be ordered"
    )
    problems: list[str] = Field(description="Reasons this cart can't be ordered now")


class PreviewOut(BaseModel):
    confirmation_id: str
    expires_at: datetime
    restaurant_name: str
    items: list[LineItem]
    total: int
    eta_minutes: int
    address: str
    needs_extra_confirmation: bool
    extra_confirmation_reason: str | None


class PlaceOrderIn(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


OrderStatus = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]


class OrderOut(BaseModel):
    order_id: str
    status: OrderStatus
    can_cancel: bool
    restaurant_name: str
    items: list[LineItem]
    total: int
    eta_minutes: int
    address: str
    placed_at: datetime
