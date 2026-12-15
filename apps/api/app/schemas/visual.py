from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

VisualRightsStatus = Literal[
    "unknown",
    "review_required",
    "restricted",
    "public_domain",
    "cc0",
    "cc_by",
    "cc_by_sa",
    "licensed_permission",
    "original_work",
    "provider_terms_review_required",
    "provider_terms_reviewed",
]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VisualProjectCreateIn(StrictInput):
    script_project_id: UUID
    script_version_id: UUID | None = None
    title: str | None = Field(default=None, min_length=3, max_length=500)


class VisualProjectOut(BaseModel):
    id: UUID
    script_project_id: UUID
    script_version_id: UUID
    title: str
    status: str
    active_style_version_id: UUID | None
    scene_count: int
    asset_count: int
    approved_asset_count: int
    queued_render_count: int
    failed_render_count: int
    awaiting_review_count: int
    config: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class VisualProjectListOut(BaseModel):
    items: list[VisualProjectOut]
    count: int
    limit: int
    offset: int


class StyleBibleGenerateIn(StrictInput):
    preferences: dict[str, Any] = Field(default_factory=dict)
    revision_note: str = Field(default="", max_length=1200)

    @model_validator(mode="after")
    def bound_preferences(self) -> StyleBibleGenerateIn:
        import json

        if len(json.dumps(self.preferences, ensure_ascii=True, default=str)) > 8000:
            raise ValueError("Style preferences exceed 8 KB.")
        return self


class StyleBibleOut(BaseModel):
    id: UUID
    visual_project_id: UUID
    version_number: int
    status: str
    style_bible: dict[str, Any]
    revision_note: str
    prompt_hash: str
    created_at: datetime
    approved_at: datetime | None


class StyleApprovalIn(StrictInput):
    note: str = Field(default="", max_length=2000)


class ScenePlanIn(StrictInput):
    method_override: (
        Literal[
            "licensed_archival",
            "animated_map",
            "data_visualization",
            "blender_3d",
            "2d_motion_graphics",
            "original_illustration",
        ]
        | None
    ) = None
    note: str = Field(default="", max_length=1200)


class VisualAssetOut(BaseModel):
    id: UUID
    visual_project_id: UUID
    script_scene_id: UUID | None
    style_version_id: UUID | None
    asset_key: str
    title: str
    asset_type: str
    production_method: str
    source_type: str
    status: str
    rights_status: str
    qa_status: str
    approval_status: str
    storage_key: str | None
    content_type: str | None
    file_sha256: str | None
    file_size_bytes: int | None
    width: int | None
    height: int | None
    duration_seconds: float | None
    frame_rate: float | None
    aspect_ratio: str | None
    source_url: str | None
    provider: str | None
    model: str | None
    claim_ids: list[str]
    asset_metadata: dict[str, Any]
    version_number: int
    created_at: datetime
    updated_at: datetime


class VisualAssetListOut(BaseModel):
    items: list[VisualAssetOut]
    count: int
    limit: int
    offset: int


class VisualSceneOut(BaseModel):
    id: UUID
    scene_key: str
    chapter_id: UUID
    chapter_key: str
    order_index: int
    title: str
    purpose: str
    narration_block_ids: list[str]
    visual_intention: str
    visual_category: str
    estimated_duration_seconds: int
    claim_ids: list[str]
    factual_constraints: list[str]
    animation_opportunities: list[dict[str, Any]]
    transition: str
    recommended_plan: dict[str, Any]
    source_references: list[dict[str, Any]]
    assets: list[VisualAssetOut]


class VisualSceneListOut(BaseModel):
    items: list[VisualSceneOut]
    count: int


class ImageGenerationIn(StrictInput):
    visual_project_id: UUID
    scene_id: UUID
    user_direction: str = Field(default="", max_length=800)
    size: Literal["1024x1024", "1536x1024", "1024x1536"] = "1536x1024"
    quality: Literal["low", "medium", "high"] = "low"
    output_format: Literal["png", "jpeg", "webp"] = "png"
    confirm_cost: bool = False


class ArchivalResearchIn(StrictInput):
    visual_project_id: UUID
    scene_id: UUID
    query: str = Field(min_length=2, max_length=500)
    provider: Literal["wikimedia_commons", "smithsonian_open_access"] = "wikimedia_commons"
    limit: int = Field(default=8, ge=1, le=10)


class MapPointIn(StrictInput):
    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)


class MapRenderIn(StrictInput):
    visual_project_id: UUID
    scene_id: UUID
    title: str = Field(min_length=2, max_length=160)
    subtitle: str = Field(default="", max_length=240)
    source_reference: str = Field(min_length=8, max_length=600)
    date_context: str = Field(min_length=2, max_length=160)
    boundary_status: str = Field(min_length=3, max_length=240)
    points: list[MapPointIn] = Field(min_length=2, max_length=500)
    width: int = Field(default=960, ge=320, le=1920)
    height: int = Field(default=540, ge=180, le=1080)
    frame_rate: int = Field(default=12, ge=1, le=30)
    duration_seconds: int = Field(default=4, ge=1, le=30)


class ChartValueIn(StrictInput):
    label: str = Field(min_length=1, max_length=120)
    value: float


class DataVisualizationIn(StrictInput):
    visual_project_id: UUID
    scene_id: UUID
    title: str = Field(min_length=2, max_length=160)
    subtitle: str = Field(default="", max_length=240)
    source_reference: str = Field(min_length=8, max_length=600)
    date_context: str = Field(min_length=2, max_length=160)
    values: list[ChartValueIn] = Field(min_length=2, max_length=100)
    width: int = Field(default=960, ge=320, le=1920)
    height: int = Field(default=540, ge=180, le=1080)
    frame_rate: int = Field(default=12, ge=1, le=30)
    duration_seconds: int = Field(default=4, ge=1, le=30)


class TimelineEventIn(StrictInput):
    label: str = Field(min_length=1, max_length=120)
    date: str = Field(min_length=1, max_length=32)


class Animation2DIn(StrictInput):
    visual_project_id: UUID
    scene_id: UUID
    template: Literal["timeline", "diagram", "title_card"] = "timeline"
    title: str = Field(min_length=2, max_length=160)
    subtitle: str = Field(default="", max_length=240)
    source_reference: str = Field(default="", max_length=600)
    events: list[TimelineEventIn] = Field(default_factory=list, max_length=20)
    width: int = Field(default=960, ge=320, le=1920)
    height: int = Field(default=540, ge=180, le=1080)
    frame_rate: int = Field(default=12, ge=1, le=30)
    duration_seconds: int = Field(default=4, ge=1, le=30)


class BlenderPrimitiveIn(StrictInput):
    kind: Literal["cube", "cylinder", "sphere", "plane"]
    position: list[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0], min_length=3, max_length=3
    )
    scale: list[float] = Field(default_factory=lambda: [1.0, 1.0, 1.0], min_length=3, max_length=3)
    color: list[float] = Field(
        default_factory=lambda: [0.35, 0.45, 0.5, 1.0], min_length=4, max_length=4
    )


class Animation3DIn(StrictInput):
    visual_project_id: UUID
    scene_id: UUID
    preset: Literal["blockout_city", "artifact_turntable", "terrain_flyover", "camera_pan"] = (
        "blockout_city"
    )
    title: str = Field(min_length=2, max_length=160)
    source_reference: str = Field(min_length=8, max_length=600)
    reconstruction_basis: str = Field(min_length=10, max_length=1200)
    uncertainty_notes: str = Field(min_length=10, max_length=1200)
    objects: list[BlenderPrimitiveIn] = Field(default_factory=list, max_length=80)
    width: int = Field(default=640, ge=320, le=1920)
    height: int = Field(default=360, ge=180, le=1080)
    frame_rate: int = Field(default=12, ge=1, le=30)
    duration_seconds: int = Field(default=4, ge=1, le=30)


class VisualRenderJobCreateIn(StrictInput):
    asset_id: UUID
    action: Literal["render_preview"] = "render_preview"
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=180)


class VisualRenderJobOut(BaseModel):
    id: UUID
    visual_project_id: UUID
    asset_id: UUID | None
    job_type: str
    renderer: str
    status: str
    priority: int
    progress: float
    attempt_count: int
    max_attempts: int
    error_category: str | None
    error_message: str | None
    estimated_cost_usd: float | None
    actual_cost_usd: float | None
    output_location: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class VisualRenderJobListOut(BaseModel):
    items: list[VisualRenderJobOut]
    count: int
    limit: int
    offset: int


class AssetRightsReviewIn(StrictInput):
    rights_status: VisualRightsStatus
    license_name: str | None = Field(default=None, max_length=160)
    license_url: str | None = Field(default=None, max_length=2000)
    attribution_text: str = Field(default="", max_length=1000)
    note: str = Field(min_length=12, max_length=2000)


class AssetReviewIn(StrictInput):
    action: Literal["approve", "reject", "request_changes"]
    note: str = Field(default="", max_length=2000)


class ProjectApprovalIn(StrictInput):
    note: str = Field(default="", max_length=2000)


class VisualProviderOut(BaseModel):
    provider: str
    configured: bool
    status: str
    model: str | None
    capabilities: dict[str, Any]


class VisualProviderListOut(BaseModel):
    items: list[VisualProviderOut]


class VisualProviderTestIn(StrictInput):
    provider: Literal[
        "openai_images", "pillow_motion_graphics", "blender_cli", "manim_cli", "ffmpeg_cli"
    ]


class VisualProviderTestOut(BaseModel):
    provider: str
    configured: bool
    status: str
    live_request_made: bool = False
    message: str


class VisualQualityReportOut(BaseModel):
    id: UUID
    asset_id: UUID
    status: str
    score: float | None
    checks: dict[str, Any]
    findings: list[dict[str, Any]]
    reviewer_type: str
    created_at: datetime
