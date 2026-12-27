"""Genie's chat endpoint. The reply is streamed as server-sent events."""

import json
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.agent import genie
from app.api.deps import CurrentUser, Db
from app.config import get_settings
from app.services.errors import ShopError

router = APIRouter(prefix="/api/chat")
busy: set[str] = set()  # users whose last message is still being answered


class ChatIn(BaseModel):
    message: Annotated[str, Field(min_length=1, max_length=1000)]


@router.post("")
async def chat(
    data: ChatIn,
    user: CurrentUser,
    db: Db,
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())],
) -> StreamingResponse:
    if not get_settings().gemini_api_key:
        raise ShopError("GENIE_OFF", "Genie has no AI key on this server. The shop and /mcp still work")
    if user.id in busy:
        raise ShopError("GENIE_BUSY", "Genie is still answering your last message")
    db.expunge(user)
    db.close()  # a reply takes seconds, so give the connection back first
    busy.add(user.id)

    async def events():
        try:
            async for event in genie.run_turn(user, credentials.credentials, data.message):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        finally:
            busy.discard(user.id)

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@router.get("")
def history(user: CurrentUser) -> list[dict]:
    return genie.chat_history(user.id)


@router.delete("", status_code=204)
def new_chat(user: CurrentUser) -> None:
    genie.clear_chat(user.id)
