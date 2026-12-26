"""Typed inputs and outputs, shared by the REST API and the MCP tools."""

from typing import Annotated

from pydantic import BaseModel, Field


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
