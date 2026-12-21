from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

NarrativeApproachName = Literal[
    "chronological",
    "investigative",
    "question_driven",
    "cause_and_effect",
    "turning_point",
    "character_centred",
    "political_institutional",
    "conflict_consequence",
    "comparative",
    "multi_perspective",
]
IntegrityStatus = Literal[
    "PASS",
    "PASS_WITH_REQUIRED_QUALIFICATIONS",
    "REQUIRES_CORRECTION",
    "BLOCKED_PENDING_ADDITIONAL_RESEARCH",
]


class ScriptProjectConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_runtime_minutes: int = Field(default=15, ge=1, le=120)
    narrative_preference: Literal[
        "auto",
        "chronological",
        "investigative",
        "question_driven",
        "cause_and_effect",
        "turning_point",
        "character_centred",
        "political_institutional",
        "conflict_consequence",
        "comparative",
        "multi_perspective",
    ] = "auto"
    complexity: Literal["accessible", "balanced", "advanced"] = "balanced"
    audience_familiarity: Literal["new_to_subject", "some_context", "well_informed"] = (
        "new_to_subject"
    )
    tone: Literal["measured", "cinematic", "investigative", "educational", "reflective"] = (
        "measured"
    )
    detail_level: Literal["concise", "balanced", "detailed"] = "balanced"
    target_audience: str = Field(default="General adult audience", min_length=3, max_length=300)
    historical_scope: str = Field(default="", max_length=500)
    geographic_scope: str = Field(default="", max_length=300)
    # 0 lets the story architect choose the chapter count from the runtime and evidence.
    preferred_chapter_count: int = Field(default=0, ge=0, le=30)
    language: str = Field(default="English", min_length=2, max_length=80)
    words_per_minute: int | None = Field(default=None, ge=80, le=220)
    allow_model_processing: bool = False


class ScriptProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal_id: UUID
    research_dossier_id: UUID
    title: str | None = Field(default=None, min_length=3, max_length=500)
    config: ScriptProjectConfigIn = Field(default_factory=ScriptProjectConfigIn)


class ScriptProjectOut(BaseModel):
    id: UUID
    proposal_id: UUID
    research_dossier_id: UUID
    title: str
    status: str
    current_node: str | None
    progress: float
    config: dict[str, Any]
    research_readiness: str
    research_cutoff_at: datetime
    active_run_id: UUID | None
    active_version_id: UUID | None
    version_number: int
    integrity_status: str
    created_at: datetime
    updated_at: datetime


class ScriptProjectList(BaseModel):
    items: list[ScriptProjectOut]
    count: int
    limit: int
    offset: int


class ScriptRunOut(BaseModel):
    id: UUID
    run_number: int
    status: str
    current_node: str | None
    progress: float
    stage_status: dict[str, str]
    attempt_count: int
    model_call_count: int
    input_tokens: int
    output_tokens: int
    error_summary: dict[str, Any]
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class ScriptChapterOut(BaseModel):
    id: UUID
    chapter_key: str
    order_index: int
    title: str
    purpose: str
    opening_question: str
    ending: str
    estimated_duration_seconds: int
    word_allocation: int
    scene_ids: list[str]
    narration_blocks: list[NarrationBlockOut] = Field(default_factory=list)
    claim_ids: list[UUID] = Field(default_factory=list)


class NarrationBlockOut(BaseModel):
    id: UUID
    block_key: str
    order_index: int
    text: str
    delivery_notes: str
    scene_ids: list[str]
    word_count: int
    claim_ids: list[UUID]
    qualifications: list[str] = Field(default_factory=list)


class ScriptSceneOut(BaseModel):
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


class ScriptVersionOut(BaseModel):
    id: UUID
    project_id: UUID
    version_number: int
    status: str
    title: str
    central_question: str
    narrative_approach: str
    intended_runtime_minutes: int
    word_count: int
    estimated_runtime_minutes: float
    narrative_brief: dict[str, Any]
    architecture: dict[str, Any]
    retention_blueprint: dict[str, Any]
    integrity_report: dict[str, Any]
    revision_notes: str | None
    content_hash: str
    created_at: datetime
    approved_at: datetime | None
    chapters: list[ScriptChapterOut] = Field(default_factory=list)
    scenes: list[ScriptSceneOut] = Field(default_factory=list)


class ScriptAgentRunOut(BaseModel):
    id: UUID
    agent_name: str
    status: str
    analysis_method: str
    prompt_version: str
    provider: str | None
    model: str | None
    output: dict[str, Any]
    warning_codes: list[str]
    input_tokens: int
    output_tokens: int
    started_at: datetime | None
    completed_at: datetime | None


class ScriptApprovalEventOut(BaseModel):
    id: UUID
    checkpoint: str
    action: str
    note: str
    version_id: UUID | None
    created_at: datetime


class ScriptResearchRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_text: str = Field(min_length=8, max_length=3000)
    claim_id: UUID | None = None
    chapter_key: str | None = Field(default=None, max_length=80)
    version_id: UUID | None = None
    resolution_type: Literal["evidence_added", "claim_qualified", "claim_removed"] | None = None
    resolution_note: str | None = Field(default=None, max_length=3000)
    related_claim_ids: list[UUID] = Field(default_factory=list, max_length=20)


class ScriptResearchRequestOut(BaseModel):
    id: UUID
    project_id: UUID
    dossier_id: UUID
    version_id: UUID | None
    claim_id: UUID | None
    chapter_key: str | None
    request_text: str
    status: str
    resolution_type: str | None
    resolution_note: str | None
    related_claim_ids: list[str]
    created_at: datetime
    updated_at: datetime


class ScriptResearchResolutionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution_type: Literal["evidence_added", "claim_qualified", "claim_removed"]
    resolution_note: str = Field(min_length=8, max_length=3000)
    related_claim_ids: list[UUID] = Field(default_factory=list, max_length=20)


class ScriptApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(default="", max_length=3000)
    # A script the editorial engine did not approve goes to production only when a
    # person says so, in words, and the reason is kept with the approval.
    override: bool = False
    override_reason: str = Field(default="", max_length=1000)


class ScriptRevisionBlockIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    block_id: UUID
    text: str = Field(min_length=1, max_length=20000)
    delivery_notes: str | None = Field(default=None, max_length=500)
    claim_ids: list[UUID] | None = Field(default=None, max_length=30)
    qualifications: list[str] | None = Field(default=None, max_length=20)


class ScriptRevisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_version_id: UUID
    changes: list[ScriptRevisionBlockIn] = Field(min_length=1, max_length=100)
    revision_notes: str = Field(default="Human editorial revision.", max_length=3000)


class ScriptImportIn(BaseModel):
    """A finished script written outside the system, to be reviewed like a generated one."""

    model_config = ConfigDict(extra="forbid")

    proposal_id: UUID
    research_dossier_id: UUID
    title: str | None = Field(default=None, min_length=3, max_length=500)
    script_text: str = Field(default="", max_length=400_000)
    # A .txt, .md or .docx file, base64-encoded, instead of pasted text.
    filename: str | None = Field(default=None, max_length=300)
    file_base64: str | None = Field(default=None, max_length=8_000_000)
    allow_model_processing: bool = False


class ScriptProjectDetail(BaseModel):
    project: ScriptProjectOut
    proposal: dict[str, Any]
    research_readiness: dict[str, Any]
    latest_run: ScriptRunOut | None
    active_version: ScriptVersionOut | None
    versions: list[ScriptVersionOut]
    agents: list[ScriptAgentRunOut]
    approvals: list[ScriptApprovalEventOut]
    research_requests: list[ScriptResearchRequestOut]
    editorial_review: dict[str, Any]
    claim_coverage: dict[str, Any]


class ScriptActionOut(BaseModel):
    project: ScriptProjectOut
    message: str


class ScriptPageOut(BaseModel):
    project_id: UUID
    version: ScriptVersionOut | None
    items: list[dict[str, Any]] = Field(default_factory=list)
    notice: str = (
        "Editorial assessments are not predictions of platform performance or certifications "
        "of historical truth."
    )


class ScriptIntegrityOut(BaseModel):
    project_id: UUID
    version_id: UUID | None
    status: IntegrityStatus
    claim_coverage: dict[str, Any]
    unresolved_issues: list[dict[str, Any]]
    required_qualifications: list[dict[str, Any]]
    disclaimer: str = (
        "Process checks do not certify historical truth. A human editor remains responsible "
        "for approval."
    )


class ScriptExportOut(BaseModel):
    filename: str
    media_type: str = "application/json"
    content: dict[str, Any]


class NarrativeRevisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    central_question: str | None = Field(default=None, max_length=1000)
    narrative_approach: str | None = Field(default=None, max_length=64)
    premise: str | None = Field(default=None, max_length=2000)
    thesis: str | None = Field(default=None, max_length=2000)
    chapters: list[dict[str, Any]] | None = Field(default=None, max_length=30)
    revision_note: str = Field(default="User requested narrative changes.", max_length=2000)

    @model_validator(mode="after")
    def at_least_one_change(self) -> NarrativeRevisionIn:
        if all(
            value is None
            for value in (
                self.central_question,
                self.narrative_approach,
                self.premise,
                self.thesis,
                self.chapters,
            )
        ):
            raise ValueError("Provide at least one narrative change.")
        return self
