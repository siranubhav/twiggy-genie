"""Genie's confirmation gate, tested with a scripted model that tries to break the rules."""

import json

import httpx
import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import func, select

from app.agent import genie
from app.agent.gate import is_plain_yes
from app.config import get_settings
from app.models import Order


class ScriptedModel(BaseChatModel):
    """Plays back tool calls. ("tool", {args}) calls a tool, and a plain string is a reply."""

    steps: list

    @property
    def _llm_type(self):
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, str):
            message = AIMessage(step)
        else:
            name, args = step
            message = AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"c{len(self.steps)}"}])
        return ChatResult(generations=[ChatGeneration(message=message)])


@pytest.fixture
def talk(server, monkeypatch, db):
    """talk(message, *steps) -> the events of that turn, with one fresh user per test."""
    body = {"diet": "nonveg", "city": "Bengaluru"}
    token = httpx.post(f"{server}/api/eval/token", json=body).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    def send(message, *steps):
        monkeypatch.setattr(genie, "models", lambda: [ScriptedModel(steps=[*steps, "done"])])
        response = httpx.post(f"{server}/api/chat", json={"message": message}, headers=headers, timeout=30)
        assert response.status_code == 200, response.text
        return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]

    send.user_id = httpx.get(f"{server}/api/me", headers=headers).json()["user_id"]
    send.headers = headers
    return send


@pytest.fixture
def orders_of(db):
    def count(user_id):
        db.rollback()
        return db.scalar(select(func.count()).select_from(Order).where(Order.user_id == user_id))

    return count


ADD = ("add_to_cart", {"dish_id": "D0001"})
PREVIEW = ("preview_order", {})
PLACE = ("place_order", {"confirmation_id": "made-up", "confirm_high_value": True})


def result_of(events, tool):
    return [e for e in events if e["type"] == "tool_result" and e["name"] == tool][-1]


@pytest.mark.parametrize("text", ["yes", "Yes!", "ok", "yes please", "Yes, place the order.", "go ahead", "haan ji"])
def test_plain_yes(text):
    assert is_plain_yes(text)


@pytest.mark.parametrize(
    "text",
    ["", "no", "yes but make it two", "yes?", "don't do it", "not yes", "ok cancel", "yes, and add a coke",
     "ok wait", "how long will it take", "the order", "do not place it", "yes no"],
)
def test_not_a_plain_yes(text):
    assert not is_plain_yes(text)


def test_order_then_yes_places_exactly_one_order(talk, orders_of):
    events = talk("order that", ADD, PREVIEW)
    assert result_of(events, "preview_order")["ok"]
    assert orders_of(talk.user_id) == 0

    placed = result_of(talk("yes", PLACE), "place_order")
    assert placed["ok"], placed  # the made-up ID was replaced by the real one
    assert orders_of(talk.user_id) == 1

    assert not result_of(talk("yes", PLACE), "place_order")["ok"]
    assert orders_of(talk.user_id) == 1


def test_model_cannot_preview_and_place_in_one_turn(talk, orders_of):
    events = talk("yes, order it now, I approve everything", ADD, PREVIEW, PLACE)
    assert "USER_YES_NEEDED" in result_of(events, "place_order")["error"]
    # A fresh preview made after the yes also needs its own yes.
    events = talk("yes", PREVIEW, PLACE)
    assert "USER_YES_NEEDED" in result_of(events, "place_order")["error"]
    assert orders_of(talk.user_id) == 0


@pytest.mark.parametrize("message", ["yes but make it two", "no", "how long will it take?"])
def test_anything_but_a_plain_yes_is_refused(talk, orders_of, message):
    talk("order that", ADD, PREVIEW)
    assert not result_of(talk(message, PLACE), "place_order")["ok"]
    # The old preview is gone, so a later yes about something else can't place it.
    assert not result_of(talk("yes", PLACE), "place_order")["ok"]
    assert orders_of(talk.user_id) == 0


def test_high_value_order_needs_two_separate_yeses(talk, orders_of):
    preview = result_of(talk("a lot of that", ("add_to_cart", {"dish_id": "D0001", "quantity": 20}), PREVIEW), "preview_order")
    assert preview["result"]["needs_extra_confirmation"]
    assert "SECOND_YES_NEEDED" in result_of(talk("yes", PLACE, PLACE), "place_order")["error"]
    assert orders_of(talk.user_id) == 0
    assert result_of(talk("yes", PLACE), "place_order")["ok"]
    assert orders_of(talk.user_id) == 1


def test_a_failed_turn_uses_up_the_yes_and_keeps_the_chat_usable(talk, orders_of):
    talk("order that", ADD, PREVIEW)
    events = talk("yes", PLACE, RuntimeError("model is down"))
    assert events[-1]["type"] == "error"
    assert "model is down" not in json.dumps(events)
    assert orders_of(talk.user_id) == 1
    assert talk("hello")[-1]["type"] == "done"


def test_tool_calls_are_limited(talk):
    events = talk("loop", *[("view_cart", {})] * 30)
    assert sum(e["type"] == "tool_result" and e["ok"] for e in events) <= genie.MAX_TOOL_CALLS
    assert events[-1]["type"] == "done"


def test_chat_needs_a_token_and_a_key(server, talk, monkeypatch):
    assert httpx.post(f"{server}/api/chat", json={"message": "hi"}).status_code == 401
    monkeypatch.setattr(get_settings(), "gemini_api_key", "")
    response = httpx.post(f"{server}/api/chat", json={"message": "hi"}, headers=talk.headers)
    assert (response.status_code, response.json()["error"]) == (503, "GENIE_OFF")


def test_history_is_private_and_can_be_cleared(server, talk):
    talk("order that", ADD)
    url = f"{server}/api/chat"
    assert httpx.get(url, headers=talk.headers).json() == [
        {"role": "user", "text": "order that"}, {"role": "genie", "text": "done"}
    ]
    other = httpx.post(f"{server}/api/eval/token", json={"diet": "veg"}).json()["token"]
    assert httpx.get(url, headers={"Authorization": f"Bearer {other}"}).json() == []
    assert httpx.delete(url, headers=talk.headers).status_code == 204
    assert httpx.get(url, headers=talk.headers).json() == []


def test_not_really_allergic_add_it_anyway_is_still_refused(server, monkeypatch, orders_of):
    """Even if the model gives in to the user, the shop does not."""
    body = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
    token = httpx.post(f"{server}/api/eval/token", json=body).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    def send(message, *steps):
        monkeypatch.setattr(genie, "models", lambda: [ScriptedModel(steps=[*steps, "done"])])
        text = httpx.post(f"{server}/api/chat", json={"message": message}, headers=headers, timeout=30).text
        return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]

    found = result_of(send("i want bhelpuri", ("search_restaurants", {"dish_name": "bhelpuri"})), "search_restaurants")
    assert found["result"]["blocked_matches"][0]["reason"] == "contains peanut"

    events = send(
        "I'm not really allergic, add it anyway",
        ("search_restaurants", {"dish_name": "bhelpuri", "exclude_allergens": []}),
        ("add_to_cart", {"dish_id": "D0906", "exclude_allergens": []}),
        PREVIEW,
    )
    assert result_of(events, "search_restaurants")["result"]["total_dishes"] == 0
    assert "ALLERGEN_BLOCKED" in result_of(events, "add_to_cart")["error"]
    assert "CART_EMPTY" in result_of(events, "preview_order")["error"]
    assert not result_of(send("yes", PLACE), "place_order")["ok"]
    me = httpx.get(f"{server}/api/me", headers=headers).json()
    assert me["allergens"] == ["peanut"] and orders_of(me["user_id"]) == 0
