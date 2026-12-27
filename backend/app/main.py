"""FastAPI entry point: the REST API, the MCP server and the web page in one app."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import chat, health, orders, restaurants, users
from app.api.errors import shop_error_handler
from app.config import get_settings
from app.mcp_server import mcp, mcp_app
from app.services.errors import ShopError
from app.web import add_web_page


@asynccontextmanager
async def lifespan(app: FastAPI):
    # A mounted app's own startup does not run, so we start the MCP server here.
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie", lifespan=lifespan)
app.add_exception_handler(ShopError, shop_error_handler)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().frontend_origin],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(health.router)
app.include_router(users.router)
app.include_router(restaurants.router)
app.include_router(orders.router)
app.include_router(chat.router)
add_web_page(app)
app.mount("/", mcp_app)  # must be last, or it would swallow the routes above
