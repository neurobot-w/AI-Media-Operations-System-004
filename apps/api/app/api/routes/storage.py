"""Storage API: what fills the asset disk, and deleting it."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi import status as http_status

from app import storage_manager
from app.api.idempotency import claim_operation

router = APIRouter(prefix="/storage", tags=["storage"])


@router.get("")
async def storage_overview(request: Request) -> dict[str, Any]:
    state = request.app.state
    return await storage_manager.overview(state.database, state.settings)


@router.post("/cleanup")
async def storage_cleanup(request: Request) -> dict[str, int]:
    claim_operation(request, "storage_cleanup")
    state = request.app.state
    return await storage_manager.cleanup(state.database, state.settings)


@router.delete("/{kind}/{item_id}")
async def storage_delete(kind: str, item_id: uuid.UUID, request: Request) -> dict[str, Any]:
    claim_operation(request, "storage_delete")
    state = request.app.state
    try:
        return await storage_manager.delete_item(state.database, state.settings, kind, item_id)
    except storage_manager.StorageNotFound as exc:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={"code": "storage_item_not_found", "message": str(exc)},
        ) from None
    except storage_manager.StorageBusy as exc:
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail={"code": "storage_item_in_use", "message": str(exc)},
        ) from None
