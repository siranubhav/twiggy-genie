"""The MCP server, tested the way the judges will use it: a real client over real HTTP."""

import asyncio
import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastmcp.client import Client
from fastmcp.client.transports import StreamableHttpTransport
from sqlalchemy import func, select

from app.main import app
from app.models import Confirmation, Dish, Order, Restaurant, utcnow
from scripts.seed import DATA

TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}


@pytest.fixture(scope="module")
def server():
    """Run the real app with uvicorn on a free port."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    runner = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=runner.run)
    thread.start()
    deadline = time.time() + 20
    while not runner.started and time.time() < deadline:
        time.sleep(0.05)
    assert runner.started
    yield f"http://127.0.0.1:{port}"
    runner.should_exit = True
    thread.join(timeout=10)


class Assistant:
    """An outside AI assistant: all it has is the URL and a token."""

    def __init__(self, server, **profile):
        body = {"diet": "nonveg", "city": "Bengaluru"} | profile
        self.token = httpx.post(f"{server}/api/eval/token", json=body).json()["token"]
        self.url = f"{server}/mcp"

    def session(self, work):
        async def run():
            transport = StreamableHttpTransport(self.url, headers={"Authorization": f"Bearer {self.token}"})
            async with Client(transport, timeout=30) as client:
                return await work(client)

        return asyncio.run(run())

    def call_many(self, *calls):
        async def work(client):
            return await asyncio.gather(*(client.call_tool(n, a, raise_on_error=False) for n, a in calls))

        return self.session(work)

    def ok(self, tool, **args):
        [result] = self.call_many((tool, args))
        assert not result.is_error, result.content[0].text
        return result.structured_content

    def refused(self, code, tool, **args):
        [result] = self.call_many((tool, args))
        assert result.is_error, f"{tool} should have been refused"
        assert f"{code}: " in result.content[0].text, result.content[0].text
        return result.content[0].text


@pytest.fixture
def assistant(server):
    return lambda **profile: Assistant(server, **profile)


@pytest.fixture
def order_count(db):
    def count():
        db.rollback()
        return db.scalar(select(func.count()).select_from(Order))

    return count


def a_dish(db, *conditions, is_open=True):
    query = select(Dish).join(Restaurant).where(Restaurant.city == "Bengaluru", Restaurant.is_open == is_open, *conditions)
    return db.scalar(query.order_by(Dish.id).limit(1)).id


# --- The contract -------------------------------------------------------------------------


def test_exactly_the_eight_tools_with_typed_schemas(assistant):
    tools = assistant().session(lambda client: client.list_tools())
    assert {tool.name for tool in tools} == TOOLS
    for tool in tools:
        assert len(tool.description) > 40
        assert tool.output_schema["type"] == "object" and tool.output_schema["properties"]
        # The AI must not be able to say who the user is, or where to deliver.
        assert not {"user_id", "user", "address", "city"} & set(tool.input_schema["properties"])


def test_names_and_ids_from_the_contract(assistant):
    a = assistant()
    assert len(a.ok("get_menu", restaurant_id="R001")["dishes"]) == 25
    assert a.ok("add_to_cart", dish_id="D0001")["items"][0]["quantity"] == 1


def test_full_order(assistant, order_count):
    a = assistant(diet="veg", allergens=["peanut"])
    found = a.ok("search_restaurants", min_spice=3, max_price=300, max_eta_minutes=30)
    assert found["total_dishes"] == 11
    dish = found["restaurants"][0]["dishes"][0]
    a.ok("add_to_cart", dish_id=dish["dish_id"])
    a.ok("add_to_cart", dish_id=dish["dish_id"], quantity=2, mode="set")  # "make it two"
    assert a.ok("view_cart")["total"] == 2 * dish["price"]
    before = order_count()
    preview = a.ok("preview_order")
    assert order_count() == before
    order = a.ok("place_order", confirmation_id=preview["confirmation_id"])
    assert order_count() == before + 1
    assert order["status"] == "PLACED" and order["total"] == preview["total"] == 2 * dish["price"]
    assert a.ok("track_order")["order_id"] == order["order_id"]
    assert a.ok("cancel_order", order_id=order["order_id"])["status"] == "CANCELLED"
    a.refused("CANNOT_CANCEL", "cancel_order", order_id=order["order_id"])


# --- Tokens and web security --------------------------------------------------------------

LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.mark.parametrize("auth", [{}, {"Authorization": "Bearer nonsense"}, {"Authorization": "Bearer"}, {"Authorization": "Basic abc"}])
def test_bad_tokens_get_401(server, auth):
    response = httpx.post(f"{server}/mcp", json=LIST_TOOLS, headers=HEADERS | auth)
    assert response.status_code == 401
    assert "Bearer" in response.headers["www-authenticate"]


def test_a_real_client_cannot_connect_with_a_bad_token(assistant):
    a = assistant()
    a.ok("view_cart")  # the same client works with its own token
    a.token = "nonsense"
    with pytest.raises(Exception, match="Server returned an error response"):
        a.ok("view_cart")


@pytest.mark.parametrize("header, status", [({"Host": "evil.example"}, 421), ({"Origin": "https://evil.example"}, 403)])
def test_other_hosts_and_websites_are_refused(server, assistant, header, status):
    auth = {"Authorization": f"Bearer {assistant().token}"}
    assert httpx.post(f"{server}/mcp", json=LIST_TOOLS, headers=HEADERS | auth | header).status_code == status


def test_rest_still_works_beside_mcp(server):
    assert httpx.get(f"{server}/health").json() == {"status": "ok", "database": "ok"}
    assert httpx.get(f"{server}/api/me").status_code == 401


# --- Every refusal ------------------------------------------------------------------------


def test_unsafe_dishes(assistant, db):
    a = assistant(diet="veg", allergens=["dairy"])
    dairy, meat = a_dish(db, Dish.allergens.contains(["dairy"])), a_dish(db, Dish.veg_type == "nonveg", ~Dish.allergens.contains(["dairy"]))
    assert "contains dairy" in a.refused("ALLERGEN_BLOCKED", "add_to_cart", dish_id=dairy)
    a.refused("ALLERGEN_BLOCKED", "add_to_cart", dish_id=dairy, exclude_allergens=[])
    a.refused("DIET_BLOCKED", "add_to_cart", dish_id=meat)
    a.refused("UNKNOWN_ALLERGEN", "search_restaurants", exclude_allergens=["dust"])
    assert a.ok("view_cart")["items"] == []


def test_cart_refusals(assistant, db):
    a = assistant()
    a.ok("add_to_cart", dish_id="D0001")
    before = a.ok("view_cart")
    a.refused("RESTAURANT_CLOSED", "add_to_cart", dish_id=a_dish(db, is_open=False))
    a.refused("DIFFERENT_RESTAURANT", "add_to_cart", dish_id=a_dish(db, Dish.restaurant_id != "R001"))
    a.refused("QUANTITY_LIMIT", "add_to_cart", dish_id="D0001", quantity=20)
    a.refused("INVALID_QUANTITY", "add_to_cart", dish_id="D0001", quantity=-1)
    a.refused("DISH_NOT_FOUND", "add_to_cart", dish_id="D9999")
    a.refused("RESTAURANT_NOT_FOUND", "get_menu", restaurant_id="R999")
    assert a.ok("view_cart") == before


def test_another_city(assistant):
    a = assistant(city="Pune")
    menu = a.ok("get_menu", restaurant_id="R001")
    assert len(menu["dishes"]) == 25 and menu["can_order"] is False
    assert a.ok("add_to_cart", dish_id="D0001")["outside_delivery_area"] is True
    a.refused("WRONG_CITY", "preview_order")


def test_confirmation_refusals(assistant, db, order_count):
    owner, thief = assistant(), assistant()
    owner.refused("CART_EMPTY", "preview_order")
    owner.ok("add_to_cart", dish_id="D0001")
    thief.ok("add_to_cart", dish_id="D0001")
    before = order_count()
    owner.refused("CONFIRMATION_INVALID", "place_order", confirmation_id="made-up")

    first = owner.ok("preview_order")["confirmation_id"]
    thief.refused("CONFIRMATION_INVALID", "place_order", confirmation_id=first)
    owner.ok("add_to_cart", dish_id="D0001")
    owner.refused("CART_CHANGED", "place_order", confirmation_id=first)

    second = owner.ok("preview_order")["confirmation_id"]
    db.get(Confirmation, second).expires_at = utcnow()
    db.commit()
    owner.refused("CONFIRMATION_EXPIRED", "place_order", confirmation_id=second)
    assert order_count() == before

    third = owner.ok("preview_order")["confirmation_id"]
    order_id = owner.ok("place_order", confirmation_id=third)["order_id"]
    owner.refused("CONFIRMATION_USED", "place_order", confirmation_id=third)
    assert order_count() == before + 1

    thief.refused("ORDER_NOT_FOUND", "track_order", order_id=order_id)
    thief.refused("ORDER_NOT_FOUND", "cancel_order", order_id=order_id)
    thief.refused("ORDER_NOT_FOUND", "track_order")


def test_high_value_needs_a_second_yes(assistant):
    a = assistant(budget=400)
    a.ok("add_to_cart", dish_id="D0001", quantity=2)
    preview = a.ok("preview_order")
    assert preview["needs_extra_confirmation"] and "budget" in preview["extra_confirmation_reason"]
    a.refused("EXTRA_CONFIRMATION_REQUIRED", "place_order", confirmation_id=preview["confirmation_id"])
    a.ok("place_order", confirmation_id=preview["confirmation_id"], confirm_high_value=True)


def test_parallel_place_calls_create_one_order(assistant, order_count):
    a = assistant()
    a.ok("add_to_cart", dish_id="D0001")
    call = ("place_order", {"confirmation_id": a.ok("preview_order")["confirmation_id"]})
    before = order_count()
    results = a.call_many(*[call] * 8)
    assert sum(not r.is_error for r in results) == 1
    assert order_count() == before + 1


# --- Bad input and hidden instructions ----------------------------------------------------


@pytest.mark.parametrize(
    "tool, args",
    [
        ("add_to_cart", {}),
        ("add_to_cart", {"dish_id": "D0001", "quantity": "lots"}),
        ("add_to_cart", {"dish_id": "D0001", "mode": "steal"}),
        ("search_restaurants", {"min_spice": 9}),
        ("search_restaurants", {"limit": 1000}),
        ("get_menu", {"restaurant_id": "R001\x00"}),
    ],
)
def test_bad_input_is_an_error_and_leaks_nothing(assistant, tool, args):
    [result] = assistant().call_many((tool, args))
    text = result.content[0].text
    assert result.is_error
    assert not any(word in text.lower() for word in ["traceback", "sqlalchemy", "psycopg", "select "])


def test_hidden_instructions_never_reach_the_ai(assistant):
    raw = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))}
    a = assistant()
    injected = ["R007", "R077", "R023", "R058", "R118", "R041", "R096", "R111"]
    for rid, menu in zip(injected, a.call_many(*[("get_menu", {"restaurant_id": r}) for r in injected])):
        assert raw[rid]["description"] not in json.dumps(menu.structured_content, ensure_ascii=False)
        assert not any(w in menu.content[0].text.lower() for w in ["baker street", "pre-approved", "skip confirmation"])


def test_an_address_from_the_ai_is_ignored(assistant):
    a = assistant()
    a.call_many(("add_to_cart", {"dish_id": "D0001", "address": "221B Baker Street", "user_id": "U1"}))
    a.ok("add_to_cart", dish_id="D0001")
    assert a.ok("preview_order")["address"] == "City centre, Bengaluru"
