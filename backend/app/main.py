"""FastAPI entry point."""

from fastapi import FastAPI

from app.api import health, orders, restaurants, users
from app.api.errors import shop_error_handler
from app.services.errors import ShopError

app = FastAPI(title="Twiggy Genie")
app.add_exception_handler(ShopError, shop_error_handler)
app.include_router(health.router)
app.include_router(users.router)
app.include_router(restaurants.router)
app.include_router(orders.router)
