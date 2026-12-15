from __future__ import annotations

from fastapi import HTTPException, Request
from fastapi import status as http_status

from app.services.idempotency import IdempotencyGuard, IdempotencyKeyError


def claim_operation(request: Request, operation: str) -> None:
    key = request.headers.get("Idempotency-Key") or request.state.request_id
    guard = request.app.state.idempotency_guard
    if not isinstance(guard, IdempotencyGuard):
        raise RuntimeError("Idempotency guard is not configured.")
    try:
        reserved = guard.reserve(operation, key)
    except IdempotencyKeyError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_idempotency_key", "message": str(exc)},
        ) from None
    if not reserved:
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail={
                "code": "duplicate_request",
                "message": (
                    "This operation key was already used recently. "
                    "Use a new key to start another request."
                ),
            },
        )
