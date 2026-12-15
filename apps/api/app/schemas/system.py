from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.core.config import ProviderName


class ComponentReadiness(BaseModel):
    status: Literal["available", "unavailable"]


class WorkflowSummary(BaseModel):
    id: str
    workflow_name: str
    status: Literal["success", "failed", "running"]
    provider: ProviderName | None
    model: str | None
    fallback_used: bool
    duration_ms: float | None
    error_category: str | None
    created_at: datetime
    completed_at: datetime | None


class SystemOverviewResponse(BaseModel):
    platform: str
    version: str
    status: Literal["ready", "degraded"]
    backend: ComponentReadiness
    database: ComponentReadiness
    redis: ComponentReadiness
    uptime_seconds: float
    latest_workflow: WorkflowSummary | None


class ActivityItem(BaseModel):
    id: str
    kind: Literal["ai_request", "audit_event"]
    type: str
    status: str
    provider: ProviderName | None = None
    model: str | None = None
    fallback_used: bool = False
    duration_ms: float | None = None
    error_category: str | None = None
    created_at: datetime


class ActivityResponse(BaseModel):
    items: list[ActivityItem]
    count: int


class PipelineStage(BaseModel):
    key: str
    label: str
    total: int
    by_status: dict[str, int]
    href: str | None


class NicheSummary(BaseModel):
    active_niche: str = "history-documentaries"
    label: str = "History & Documentaries"
    editing_style: str = ""
    target_audience: str
    category_names: list[str]
    regions: list[str]
    updated_at: datetime | None


class DashboardPipelineResponse(BaseModel):
    niche: NicheSummary | None
    stages: list[PipelineStage]
