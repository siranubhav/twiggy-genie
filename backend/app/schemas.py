"""Typed inputs and outputs, shared by the REST API and the MCP tools."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, EmailStr, Field

from app.guardrails import City, Diet, normalise_allergens

# "peanuts" becomes "peanut". An unknown allergen gives a 422 error.
AllergenList = Annotated[list[str], AfterValidator(lambda words: sorted(normalise_allergens(words)))]
Budget = Annotated[int, Field(gt=0)]


class SearchFilters(BaseModel):
    """Every filter is optional. They can only narrow the results, never loosen a safety rule."""

    query: str | None = Field(None, description="Words to find in the restaurant, cuisine or dish name")
    cuisine: str | None = Field(None, description="For example Chinese, South Indian, Desserts")
    dish_name: str | None = Field(None, description="For example paneer biryani")
    max_price: Annotated[int, Field(ge=0)] | None = Field(None, description="Highest price of one dish, in rupees")
    min_rating: Annotated[float, Field(ge=0, le=5)] | None = Field(None, description="Lowest restaurant rating")
    max_eta_minutes: Annotated[int, Field(ge=0)] | None = Field(None, description="Longest delivery time")
    min_spice: Annotated[int, Field(ge=0, le=5)] | None = Field(None, description="0 is mild, 5 is hottest. Spicy means 3 or more")
    max_spice: Annotated[int, Field(ge=0, le=5)] | None = None
    exclude_allergens: list[str] = Field([], description="Extra allergens to avoid, on top of the profile")
    limit: Annotated[int, Field(ge=1, le=20)] = Field(5, description="How many restaurants to return")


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


class SearchOut(BaseModel):
    restaurants: list[RestaurantMatch]
    total_restaurants: int
    total_dishes: int
    hidden_unsafe_dishes: int = Field(description="Dishes that matched but break the user's diet or allergies")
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
    city: City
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
    quantity: int = 1
    mode: Literal["add", "set"] = Field("add", description="add: this many more. set: exactly this many, 0 removes")
    exclude_allergens: list[str] = []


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
