from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.core.config import ProviderName

AvailabilityStatus = Literal[
    "not_configured",
    "not_tested",
    "available",
    "unavailable",
    "configuration_error",
]
ConfigurationStatus = Literal["configured", "not_configured"]


class ProviderHealthSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: ProviderName
    role: Literal["primary", "secondary", "fallback", "standby", "primary_and_fallback"]
    configuration_status: ConfigurationStatus
    availability_status: AvailabilityStatus
    model: str | None
    last_checked_at: datetime | None
    last_successful_check_at: datetime | None
    last_error_category: str | None
    last_error: str | None


class ProvidersResponse(BaseModel):
    primary_provider: ProviderName
    secondary_provider: ProviderName | None = None
    fallback_provider: ProviderName | None
    fallback_enabled: bool
    last_test_provider: ProviderName | None
    last_test_request_at: datetime | None
    providers: list[ProviderHealthSchema]


class ProviderTestResponse(BaseModel):
    provider: ProviderName
    model: str | None
    status: Literal["success", "failed"]
    duration_ms: float
    fallback_used: bool = False
    response_preview: str | None = None
    error_category: str | None = None
    message: str
    tested_at: datetime
