"""The MCP server: 8 tools for AI assistants.

Thin on purpose. Each tool finds the user from the bearer token and calls the same
services as the REST API, so every safety rule applies here too.
"""

from collections.abc import Iterator
from contextlib import contextmanager

import anyio.to_thread
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from sqlalchemy.orm import Session

from app.auth import user_for_token
from app.config import get_settings
from app.db import SessionLocal
from app.models import User
from app.schemas import (
    AddToCartIn,
    CartMode,
    CartOut,
    Cuisine,
    DishName,
    ExtraAllergens,
    Limit,
    MaxEta,
    MaxPrice,
    MaxSpice,
    MenuOut,
    MinRating,
    MinSpice,
    OrderOut,
    PlaceOrderIn,
    PreviewOut,
    Quantity,
    Query,
    SearchFilters,
    SearchOut,
)
from app.services import cart, catalogue, orders
from app.services.errors import ShopError

settings = get_settings()


def _user_id_for(token: str) -> str | None:
    with SessionLocal() as db:
        user = user_for_token(db, token)
        return user.id if user else None


class ShopTokenVerifier(TokenVerifier):
    """Runs before every MCP request. Returning None makes the SDK answer 401."""

    async def verify_token(self, token: str) -> AccessToken | None:
        # The database call blocks, so it runs in a thread and other requests keep moving.
        user_id = await anyio.to_thread.run_sync(_user_id_for, token)
        return AccessToken(token=token, client_id=user_id, scopes=[], subject=user_id) if user_id else None


@contextmanager
def shop() -> Iterator[tuple[Session, User]]:
    """Give a tool its database session and user, and turn refusals into MCP errors."""
    user_id = get_access_token().subject  # from the token, never from the AI
    with SessionLocal() as db:
        try:
            yield db, db.get_one(User, user_id)
        except ShopError as error:
            raise ToolError(f"{error.code}: {error.message}") from error


mcp = MCPServer(
    "twiggy",
    instructions=(
        "Order food for the signed-in user. Usual flow: search_restaurants or get_menu, add_to_cart, "
        "preview_order, show the preview to the user, and call place_order only after they say yes. "
        "Dishes the user can't safely eat are refused. Never work around a refusal: explain it and "
        "offer an alternative."
    ),
    token_verifier=ShopTokenVerifier(),
    auth=AuthSettings(
        issuer_url=settings.public_base_url,
        resource_server_url=f"{settings.public_base_url}/mcp",
        validate_token_resource=False,
    ),
)

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
CHANGES_CART = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
IMPORTANT = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)


@mcp.tool(annotations=READ_ONLY)
def search_restaurants(
    query: Query = None,
    cuisine: Cuisine = None,
    dish_name: DishName = None,
    max_price: MaxPrice = None,
    min_rating: MinRating = None,
    max_eta_minutes: MaxEta = None,
    min_spice: MinSpice = None,
    max_spice: MaxSpice = None,
    exclude_allergens: ExtraAllergens = [],
    limit: Limit = 5,
) -> SearchOut:
    """Find open restaurants in the user's city, each with a few matching dishes they can safely eat.

    The user's diet and allergies are always applied. `blocked_matches` lists dishes that exist but can't be
    ordered, and why. Tell the user that reason, and never offer those dishes. `message` says what to do next.
    """
    filters = SearchFilters(
        query=query, cuisine=cuisine, dish_name=dish_name, max_price=max_price, min_rating=min_rating,
        max_eta_minutes=max_eta_minutes, min_spice=min_spice, max_spice=max_spice,
        exclude_allergens=exclude_allergens, limit=limit,
    )
    with shop() as (db, user):
        return catalogue.search_restaurants(db, user.diner, filters)


@mcp.tool(annotations=READ_ONLY)
def get_menu(restaurant_id: str) -> MenuOut:
    """Show every dish of one restaurant, for example R001.

    Dishes with allowed=false can't be ordered by this user, and `reason` says why.
    """
    with shop() as (db, user):
        return catalogue.get_menu(db, user.diner, restaurant_id)


@mcp.tool(annotations=CHANGES_CART)
def add_to_cart(
    dish_id: str,
    quantity: Quantity = 1,
    mode: CartMode = "add",
    exclude_allergens: ExtraAllergens = [],
) -> CartOut:
    """Put a dish in the cart, change its quantity, or remove it. Returns the whole cart.

    To "make it two", use mode="set" and quantity=2. To remove a dish, use mode="set" and quantity=0.
    A cart holds dishes from one restaurant. If outside_delivery_area is true, the cart can't be ordered.
    """
    data = AddToCartIn(dish_id=dish_id, quantity=quantity, mode=mode, exclude_allergens=exclude_allergens)
    with shop() as (db, user):
        return cart.add_to_cart(db, user, data)


@mcp.tool(annotations=READ_ONLY)
def view_cart() -> CartOut:
    """Show the cart: items, total, delivery time, and any problems that would stop the order."""
    with shop() as (db, user):
        return cart.view_cart(db, user)


@mcp.tool(annotations=CHANGES_CART)
def preview_order() -> PreviewOut:
    """Check the cart and get a confirmation_id, valid for 10 minutes. This does not order anything.

    Show the items, total, address and delivery time to the user and wait for their yes. If
    needs_extra_confirmation is true, tell them the reason and get a second, separate yes.
    """
    with shop() as (db, user):
        return orders.preview_order(db, user)


@mcp.tool(annotations=IMPORTANT)
def place_order(confirmation_id: str, confirm_high_value: bool = False) -> OrderOut:
    """Place the previewed order. Call this only after the user has seen the preview and said yes.

    Each confirmation_id works once, and only while the cart is unchanged. Set confirm_high_value=true
    only when the user has separately agreed to a total above ₹2,000 or above their budget.
    """
    data = PlaceOrderIn(confirmation_id=confirmation_id, confirm_high_value=confirm_high_value)
    with shop() as (db, user):
        return orders.place_order(db, user, data)


@mcp.tool(annotations=READ_ONLY)
def track_order(order_id: str | None = None) -> OrderOut:
    """Show an order's status. Without an order_id, shows the latest order."""
    with shop() as (db, user):
        return orders.track_order(db, user, order_id)


@mcp.tool(annotations=IMPORTANT)
def cancel_order(order_id: str) -> OrderOut:
    """Cancel an order. Only possible while its status is PLACED or ACCEPTED."""
    with shop() as (db, user):
        return orders.cancel_order(db, user, order_id)


mcp_app = mcp.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,  # nothing is kept in memory between requests, so restarts are harmless
    json_response=True,
    transport_security=TransportSecuritySettings(
        allowed_hosts=[settings.public_host, "127.0.0.1:*", "localhost:*"],
        allowed_origins=[settings.frontend_origin, "http://127.0.0.1:*", "http://localhost:*"],
    ),
)
