from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.config import ProviderName


class FoundationWorkflowRequest(BaseModel):
    task: str = Field(
        default="Respond with a short acknowledgement that the foundation workflow is available.",
        min_length=1,
        max_length=2000,
    )


class FoundationWorkflowResponse(BaseModel):
    workflow_id: str
    workflow_name: str
    status: Literal["success", "failed"]
    provider: ProviderName | None
    model: str | None
    fallback_used: bool
    duration_ms: float
    error_category: str | None
    error_message: str | None
    response: str | None
    persistence_status: Literal["persisted", "unavailable"]
    created_at: datetime
    completed_at: datetime
