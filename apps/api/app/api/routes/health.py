from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from app.services.health import database_is_ready, redis_is_ready

router = APIRouter(tags=["health"])


class LiveResponse(BaseModel):
    status: Literal["alive"]


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"]


@router.get("/health/live", response_model=LiveResponse)
async def live() -> LiveResponse:
    return LiveResponse(status="alive")


@router.get("/health/ready", response_model=ReadyResponse)
async def ready(request: Request, response: Response) -> ReadyResponse:
    settings = request.app.state.settings
    database_ready, redis_ready_state = await asyncio.gather(
        database_is_ready(request.app.state.database, settings.database_connect_timeout_seconds),
        redis_is_ready(request.app.state.redis_client, settings.redis_connect_timeout_seconds),
    )
    all_ready = database_ready and redis_ready_state
    if not all_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadyResponse(status="ready" if all_ready else "not_ready")
