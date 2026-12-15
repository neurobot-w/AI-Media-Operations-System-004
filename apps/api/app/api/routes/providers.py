from __future__ import annotations

from typing import cast, get_args

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi import status as http_status

from app.api.idempotency import claim_operation
from app.core.config import ProviderName
from app.schemas.providers import ProvidersResponse, ProviderTestResponse
from app.services.providers import ProviderMonitoringService

router = APIRouter(prefix="/providers", tags=["providers"])


@router.get("", response_model=ProvidersResponse)
async def list_providers(request: Request) -> ProvidersResponse:
    monitor = cast(ProviderMonitoringService, request.app.state.provider_monitor)
    return monitor.snapshot()


@router.post("/test/{provider}", response_model=ProviderTestResponse)
async def test_provider(
    provider: str,
    request: Request,
    response: Response,
) -> ProviderTestResponse:
    if provider not in set(get_args(ProviderName)):
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail={
                "code": "provider_not_found",
                "message": "The requested provider is not supported.",
            },
        )
    claim_operation(request, "provider_test")
    monitor = cast(ProviderMonitoringService, request.app.state.provider_monitor)
    result = await monitor.test_provider(cast(ProviderName, provider))
    if result.status == "failed":
        response.status_code = http_status.HTTP_503_SERVICE_UNAVAILABLE
    return result
