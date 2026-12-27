"""Turn a ShopError into an HTTP response."""

from fastapi import Request
from fastapi.responses import JSONResponse

from app.services.errors import ShopError

# Anything not listed is 409: the request is valid, but the shop refuses it as things stand.
STATUS_CODES = {
    "UNAUTHORIZED": 401,
    "BAD_LOGIN": 401,
    "RESTAURANT_NOT_FOUND": 404,
    "DISH_NOT_FOUND": 404,
    "ORDER_NOT_FOUND": 404,
    "UNKNOWN_ALLERGEN": 422,
    "INVALID_QUANTITY": 422,
    "GENIE_OFF": 503,
}


def shop_error_handler(request: Request, error: ShopError) -> JSONResponse:
    status = STATUS_CODES.get(error.code, 409)
    return JSONResponse(
        {"error": error.code, "message": error.message},
        status_code=status,
        headers={"WWW-Authenticate": "Bearer"} if status == 401 else None,
    )
