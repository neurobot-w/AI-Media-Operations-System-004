"""Pydantic request/response schemas for the Phase 7 video editing API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ORMOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ----------------------------------------------------------------- projects


class VideoProjectCreateIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    script_id: uuid.UUID
    visual_project_id: uuid.UUID | None = None
    audio_project_id: uuid.UUID | None = None
    fps_num: int = Field(default=30, ge=1, le=120)
    fps_den: int = Field(default=1, ge=1, le=1001)
    width: int = Field(default=1920, ge=160, le=7680)
    height: int = Field(default=1080, ge=90, le=4320)
    target_duration_seconds: float | None = Field(default=None, gt=0, le=86400)
    profile_key: str | None = Field(default=None, max_length=80)
    burn_subtitles: bool = False


class VideoProjectOut(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    script_id: uuid.UUID | None = None
    script_version_id: uuid.UUID | None = None
    visual_project_id: uuid.UUID | None = None
    audio_project_id: uuid.UUID | None = None
    active_timeline_version_id: uuid.UUID | None = None
    output_profile: dict[str, Any] = Field(default_factory=dict)
    project_metadata: dict[str, Any] = Field(default_factory=dict)
    readiness: dict[str, Any] | None = None
    assembly_plan: dict[str, Any] | None = None
    last_error: dict[str, Any] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class VideoProjectListOut(BaseModel):
    items: list[VideoProjectOut]
    total: int


class VideoReadinessCheckOut(BaseModel):
    id: str
    label: str
    status: Literal["passed", "failed", "warning"]
    detail: str
    blocking: bool


class VideoReadinessOut(BaseModel):
    project_id: uuid.UUID
    status: Literal["blocked", "ready", "ready_with_warnings"]
    checks: list[VideoReadinessCheckOut]
    critical_gaps: list[str]
    warning_count: int
    checked_at: str


# ----------------------------------------------------------------- timeline


class VideoTimelinePutIn(BaseModel):
    document: dict[str, Any]
    note: str = Field(default="", max_length=2000)

    @field_validator("document")
    @classmethod
    def _require_tracks(cls, value: dict[str, Any]) -> dict[str, Any]:
        if "tracks" not in value:
            raise ValueError("document must contain a 'tracks' array")
        if not isinstance(value.get("tracks"), list):
            raise ValueError("'tracks' must be an array")
        return value


class VideoTimelineOut(BaseModel):
    project: dict[str, Any]
    version: dict[str, Any] | None
    document: dict[str, Any] | None
    findings: list[dict[str, Any]]
    renderable: bool


class VideoVersionOut(BaseModel):
    version: dict[str, Any] | None
    document: dict[str, Any] | None
    findings: list[dict[str, Any]] = Field(default_factory=list)


class VideoVersionListOut(BaseModel):
    items: list[dict[str, Any]]
    total: int
    revisions: list[dict[str, Any]] = Field(default_factory=list)


class VideoRestoreIn(BaseModel):
    version_id: uuid.UUID


# ------------------------------------------------------------ scenes & clips


class VideoSceneListOut(BaseModel):
    items: list[dict[str, Any]]
    total: int


class VideoClipIn(BaseModel):
    track_key: str = Field(min_length=1, max_length=80)
    track_kind: str | None = Field(default=None, max_length=24)
    track_label: str | None = Field(default=None, max_length=120)
    clip: dict[str, Any]


class VideoClipUpdateIn(BaseModel):
    clip: dict[str, Any]


class VideoClipListOut(BaseModel):
    items: list[dict[str, Any]]
    total: int
    version_id: uuid.UUID | None = None


class VideoClipOut(BaseModel):
    clip: dict[str, Any]
    version: dict[str, Any]


# --------------------------------------------------------------- subtitles


class VideoSubtitleSegmentUpdateIn(BaseModel):
    segment: dict[str, Any]


class VideoSubtitleSegmentPatchOut(BaseModel):
    segment: dict[str, Any]
    version: dict[str, Any]


class VideoSubtitleOut(BaseModel):
    segments: list[dict[str, Any]]
    fps_num: int | None = None
    fps_den: int | None = None
    validation: dict[str, Any] | None = None
    version_id: uuid.UUID | None = None


class VideoSubtitleGenerateOut(BaseModel):
    segments: list[dict[str, Any]]
    sources: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    validation: dict[str, Any] = Field(default_factory=dict)
    version: dict[str, Any] | None = None


class VideoSubtitleExportOut(BaseModel):
    srt: str
    vtt: str
    segment_count: int
    assets: list[dict[str, Any]] = Field(default_factory=list)


# ----------------------------------------------------------------- renders


class VideoRenderEnqueueIn(BaseModel):
    scope: Literal["proxy", "preview", "scene", "chapter", "review", "final"] = "final"
    profile_key: str | None = Field(default=None, max_length=80)
    timeline_version_id: uuid.UUID | None = None
    frame_range: list[int] | None = None
    burn_subtitles: bool | None = None
    title: str | None = Field(default=None, max_length=500)

    @field_validator("frame_range")
    @classmethod
    def _valid_range(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return value
        if len(value) != 2 or value[1] <= value[0] or value[0] < 0:
            raise ValueError("frame_range must be [start_frame, end_frame] with end > start")
        return value


class VideoJobOut(BaseModel):
    job: dict[str, Any]
    outputs: list[dict[str, Any]] = Field(default_factory=list)
    deduplicated: bool | None = None
    superseded_job_id: str | None = None


class VideoJobListOut(BaseModel):
    items: list[dict[str, Any]]
    total: int


class VideoRenderCancelOut(BaseModel):
    job: dict[str, Any]


class VideoProfileOut(BaseModel):
    key: str
    name: str
    scope: str
    width: int
    height: int
    fps_num: int
    fps_den: int
    video_codec: str
    audio_codec: str
    container: str
    crf: int | None = None
    preset: str | None = None
    burn_subtitles: bool = False
    is_default: bool = False


# ----------------------------------------------------------------- quality


class VideoFindingIn(BaseModel):
    severity: Literal["critical", "warning", "info"] = "warning"
    category: str = Field(default="editorial", max_length=40)
    code: str = Field(default="manual_note", max_length=80)
    message: str = Field(min_length=1, max_length=2000)
    start_frame: int | None = None
    end_frame: int | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)
    qa_report_id: uuid.UUID | None = None
    finding_type: Literal["manual", "agent", "automated_qa"] = "manual"


class VideoFindingUpdateIn(BaseModel):
    status: Literal["open", "acknowledged", "resolved"] | None = None
    resolution_note: str | None = Field(default=None, max_length=2000)


class VideoFindingOut(BaseModel):
    finding: dict[str, Any]


class VideoQualityOut(BaseModel):
    reports: list[dict[str, Any]]
    findings: list[dict[str, Any]]
    latest: dict[str, Any] | None = None


# ----------------------------------------------------------- deliverables


class VideoPackageIn(BaseModel):
    render_job_id: uuid.UUID | None = None


class VideoPackageOut(BaseModel):
    package: dict[str, Any]


class VideoPackageListOut(BaseModel):
    items: list[dict[str, Any]]
    total: int


class VideoPackageFileOut(BaseModel):
    filename: str
    content_type: str
    size_bytes: int


# ---------------------------------------------------------------- approvals


class VideoApprovalIn(BaseModel):
    decision: Literal["approved", "changes_requested"]
    note: str = Field(default="", max_length=4000)


class VideoApprovalOut(BaseModel):
    approval: dict[str, Any]
    project_status: str | None = None
    shorts_project_id: str | None = None


class VideoApprovalListOut(BaseModel):
    items: list[dict[str, Any]]
    total: int


# --------------------------------------------------------------- analysis


class VideoAnalysisOut(BaseModel):
    project_id: uuid.UUID
    status: str | None = None
    blocked_reason: str = ""
    agents: dict[str, Any] = Field(default_factory=dict)
    findings: list[dict[str, Any]] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)
    analysed_at: str | None = None


class VideoSnapshotOut(BaseModel):
    project: dict[str, Any]
    readiness: dict[str, Any]
    timeline: dict[str, Any]
    scenes: dict[str, Any]
    subtitles: dict[str, Any]
    renders: dict[str, Any]
    quality: dict[str, Any]
    packages: dict[str, Any]
    approvals: dict[str, Any]
    profiles: list[dict[str, Any]]
    agent_analysis: dict[str, Any] | None = None
    capabilities: dict[str, Any] = Field(default_factory=dict)


class VideoStatusOut(BaseModel):
    status: Literal["ok", "degraded"]
    capabilities: dict[str, Any]
    worker_enabled: bool
    storage_mode: str
