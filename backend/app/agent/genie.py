"""Genie: a LangGraph agent that shops through our own MCP server, like any other assistant."""

import json
import logging
import time
from collections.abc import AsyncIterator

from fastmcp.client import Client
from fastmcp.client.transports import StreamableHttpTransport
from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ModelFallbackMiddleware, ToolCallLimitMiddleware
from langchain.mcp import MCPAdapter
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    ToolMessage,
    messages_from_dict,
    messages_to_dict,
)
from langchain_google_genai import ChatGoogleGenerativeAI

from app.agent.gate import ConfirmationGate, after_user_message
from app.agent.prompt import system_prompt
from app.config import get_settings
from app.db import SessionLocal
from app.models import Chat, User

logger = logging.getLogger(__name__)
KEEP_TURNS = 6  # older messages are dropped, to save tokens. The cart itself lives in the shop.
MAX_TOOL_CALLS = 10


def _model(name: str) -> ChatGoogleGenerativeAI:
    settings = get_settings()
    return ChatGoogleGenerativeAI(
        model=name, google_api_key=settings.gemini_api_key, timeout=30, max_retries=2
    )


def models() -> list:
    """The main model first, then the backup for when it is busy or out of quota."""
    settings = get_settings()
    return [_model(name) for name in (settings.llm_model, settings.llm_fallback_model) if name]


def _load_chat(user_id: str) -> tuple[list, dict | None]:
    with SessionLocal() as db:
        chat = db.get(Chat, user_id)
        return (messages_from_dict(chat.messages), chat.pending) if chat else ([], None)


def _save_chat(user_id: str, messages: list, pending: dict | None) -> None:
    starts = [i for i, m in enumerate(messages) if isinstance(m, HumanMessage)]
    if len(starts) > KEEP_TURNS:
        messages = messages[starts[-KEEP_TURNS]:]
    # Through JSON, so anything the model library adds (such as bytes) can't break the save.
    saved = json.loads(json.dumps(messages_to_dict(messages), default=str))
    with SessionLocal() as db:
        db.merge(Chat(user_id=user_id, messages=saved, pending=pending))
        db.commit()


def clear_chat(user_id: str) -> None:
    _save_chat(user_id, [], None)


def _tool_event(message: ToolMessage) -> dict:
    ok = message.status != "error"
    result = message.artifact["structured_content"] if ok and message.artifact else None
    return {
        "type": "tool_result", "id": message.tool_call_id, "name": message.name, "ok": ok,
        "result": result, "error": None if ok else str(message.text),
    }


async def run_turn(user: User, token: str, text: str) -> AsyncIterator[dict]:
    """Answer one message. Yields events for the page: text, tool_call, tool_result, done."""
    started = time.perf_counter()
    history, saved_pending = _load_chat(user.id)
    gate = ConfirmationGate(after_user_message(saved_pending, text))
    # Saved before anything can fail, so one yes can never be used twice.
    _save_chat(user.id, history, gate.dump())

    main, *backups = models()
    middleware = [
        ModelCallLimitMiddleware(run_limit=MAX_TOOL_CALLS + 1),
        ToolCallLimitMiddleware(run_limit=MAX_TOOL_CALLS),
        gate,
    ]
    if backups:
        middleware.append(ModelFallbackMiddleware(*backups))

    new_messages = [HumanMessage(text)]
    usage = {"model_calls": 0, "tool_calls": 0, "input_tokens": 0, "output_tokens": 0, "models": []}
    transport = StreamableHttpTransport(get_settings().mcp_url, headers={"Authorization": f"Bearer {token}"})
    try:
        async with MCPAdapter(Client(transport, timeout=30)) as adapter:
            agent = create_agent(
                main, await adapter.list_tools(), system_prompt=system_prompt(user), middleware=middleware
            )
            stream = agent.astream(
                {"messages": history + new_messages}, stream_mode=["messages", "updates"]
            )
            async for mode, data in stream:
                if mode == "messages":
                    chunk, _ = data
                    if isinstance(chunk, AIMessageChunk) and chunk.text:
                        yield {"type": "text", "text": str(chunk.text)}
                    continue
                for update in data.values():
                    for message in (update or {}).get("messages", []):
                        new_messages.append(message)
                        if isinstance(message, AIMessage):
                            _count(usage, message)
                            if message.text and not message.usage_metadata:
                                yield {"type": "text", "text": str(message.text)}  # from a limit, not the model
                            for call in message.tool_calls:
                                yield {"type": "tool_call", "id": call["id"], "name": call["name"], "args": call["args"]}
                        elif isinstance(message, ToolMessage):
                            usage["tool_calls"] += 1
                            yield _tool_event(message)
    except Exception:
        # A half-finished turn is not kept: a tool call without its result would break the next one.
        logger.exception("Genie could not finish a turn")
        _save_chat(user.id, history, gate.dump())
        yield {
            "type": "error",
            "message": "Genie can't answer right now. Please try again in a minute. If that doesn't help, its "
            "free AI limit for today is used up, and it resets around 1:30 PM India time. Your cart is "
            "saved. If you had just said yes, check Latest order before trying again.",
        }
        return
    _save_chat(user.id, history + new_messages, gate.dump())
    usage["seconds"] = round(time.perf_counter() - started, 2)
    yield {"type": "done", "usage": usage}


def _count(usage: dict, message: AIMessage) -> None:
    tokens = message.usage_metadata
    if not tokens:
        return
    usage["model_calls"] += 1
    usage["input_tokens"] += tokens["input_tokens"]
    usage["output_tokens"] += tokens["output_tokens"]
    name = message.response_metadata.get("model_name", "unknown")
    if name not in usage["models"]:
        usage["models"].append(name)


def chat_history(user_id: str) -> list[dict]:
    """What the page shows after a reload: only the words, not the tool calls."""
    messages, _ = _load_chat(user_id)
    return [
        {"role": "user" if isinstance(m, HumanMessage) else "genie", "text": str(m.text)}
        for m in messages
        if isinstance(m, HumanMessage | AIMessage) and m.text
    ]
