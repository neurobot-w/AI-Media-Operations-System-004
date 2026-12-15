from __future__ import annotations

import hmac
import uuid
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

from app.core.config import Settings


def request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    return str(value or uuid.uuid4())


def error_payload(
    request: Request,
    *,
    code: str,
    message: str,
    details: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message, "request_id": request_id(request)}
    if details:
        error["details"] = details
    return {"error": error}


def is_admin_request_authorized(request: Request, settings: Settings) -> bool:
    expected = settings.admin_api_token.get_secret_value()
    if not expected:
        return not settings.is_production
    supplied = request.headers.get("x-admin-token", "")
    return bool(supplied) and hmac.compare_digest(supplied, expected)


def unauthorized_response(request: Request) -> JSONResponse:
    return JSONResponse(
        status_code=401,
        content=error_payload(
            request,
            code="admin_auth_required",
            message="A valid administrative token is required.",
        ),
        headers={"WWW-Authenticate": "Bearer"},
    )
