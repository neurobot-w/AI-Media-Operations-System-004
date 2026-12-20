"""Phase 8 request/response models for the short-form department."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ProjectCreateRequest(BaseModel):
    video_project_id: str
    title: str = ""
    target_platforms: list[str] = Field(default_factory=lambda: ["youtube_shorts"])
    duration_band_seconds: list[float] = Field(default_factory=lambda: [15.0, 60.0])
    scoring_weights: dict[str, float] | None = None
    candidate_count: int | None = None
    caption_style: str = "auto"


class CaptionStyleRequest(BaseModel):
    caption_style: str = "auto"


class CandidateUpdateRequest(BaseModel):
    status: str | None = None
    title: str | None = None
    hook_concept: str | None = None


class StoryUpdateRequest(BaseModel):
    content: dict[str, Any]
    change_summary: str = "manual edit"


class PlatformValidateRequest(BaseModel):
    platform_key: str
    spec: dict[str, Any]
    duration_seconds: float
    width: int
    height: int
    fps: float
    container: str = "mp4"
    title: str = ""
    caption: str = ""
    hashtag_count: int = 0
    active_rights_claim: bool = False


class RenderRequest(BaseModel):
    label: str | None = None
    mode: str = "clip"


class ApprovalRequest(BaseModel):
    action: str  # approve | reject | request_changes
    note: str = ""
    checks: dict[str, Any] = Field(default_factory=dict)


class ClipRequest(BaseModel):
    """Everything the simple studio asks: which video, how many clips, and their look."""

    video_project_id: str
    clip_count: int = Field(default=3, ge=1, le=10)
    caption_style: str = "auto"
    min_seconds: float = Field(default=15.0, ge=5.0, le=170.0)
    max_seconds: float = Field(default=60.0, ge=10.0, le=180.0)
    platform: str = "youtube_shorts"


class PipelineRequest(BaseModel):
    mode: str = "clip"
    actor: str = "api"


class ShortsResponse(BaseModel):
    data: Any


class ShortsListResponse(BaseModel):
    items: list[Any]
    total: int
