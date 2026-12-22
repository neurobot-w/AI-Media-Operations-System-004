from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator

ResearchConnectorName = Literal[
    "existing_search", "wikipedia", "youtube", "openalex", "library_of_congress", "smithsonian"
]


class ResearchDossierCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal_id: UUID
    # Left out, the dossier reads every source that is configured. A list (even an
    # empty one) is taken as the reader's own choice; Wikipedia is read either way.
    connectors: list[ResearchConnectorName] | None = Field(default=None, max_length=6)
    allow_model_processing: bool = True

    @field_validator("connectors")
    @classmethod
    def unique_connectors(
        cls, values: list[ResearchConnectorName] | None
    ) -> list[ResearchConnectorName] | None:
        return None if values is None else list(dict.fromkeys(values))


class ResearchRunOut(BaseModel):
    id: UUID
    status: str
    current_node: str | None
    progress: float
    stage_status: dict[str, str]
    attempt_count: int
    external_request_count: int
    model_call_count: int
    input_tokens: int
    output_tokens: int
    error_summary: dict[str, Any]
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class ResearchDossierOut(BaseModel):
    id: UUID
    proposal_id: UUID
    title: str
    status: str
    connector_selection: list[str]
    allow_model_processing: bool
    current_node: str | None
    progress: float
    readiness: dict[str, Any]
    gaps: list[dict[str, Any]]
    cost_controls: dict[str, Any]
    review_outcome: str | None
    review_note: str | None
    reviewed_at: datetime | None
    latest_run: ResearchRunOut | None
    created_at: datetime
    updated_at: datetime


class ResearchDossierList(BaseModel):
    items: list[ResearchDossierOut]
    count: int
    limit: int
    offset: int


class ResearchSourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=1000)
    url: AnyHttpUrl | None = None
    publisher: str = Field(default="User-provided", min_length=1, max_length=300)
    author: str | None = Field(default=None, max_length=300)
    published_at: datetime | None = None
    event_date: datetime | None = None
    excerpt: str = Field(default="", max_length=5000)
    source_type: Literal[
        "primary_source",
        "government_institutional",
        "academic",
        "reputable_news",
        "specialist_publication",
        "commentary",
        "social_media",
        "unverified",
    ] = "unverified"
    license_name: str | None = Field(default=None, max_length=160)
    fetch_public_url: bool = False


class ResearchSourceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    independence_group: str = Field(min_length=2, max_length=300)
    independence_rationale: str = Field(min_length=5, max_length=600)


class ResearchCitationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: UUID
    quote: str = Field(min_length=8, max_length=1200)
    locator: str = Field(default="", max_length=300)
    relationship: Literal["supports", "refutes", "context"] = "context"
    confidence: Literal["low", "medium", "high"] = "low"
    rationale: str = Field(default="", max_length=800)


class ResearchClaimCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=8, max_length=800)
    claim_type: Literal["source_assertion", "historical_fact", "interpretation", "date"] = (
        "historical_fact"
    )
    is_material: bool = True
    scope_note: str = Field(default="", max_length=1000)
    citations: list[ResearchCitationInput] = Field(default_factory=list, max_length=12)


class ResearchClaimUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    atomicity_status: Literal["candidate", "atomic", "compound"] | None = None
    review_status: (
        Literal["unreviewed", "in_review", "contested", "resolved", "excluded"] | None
    ) = None
    is_material: bool | None = None
    scope_note: str | None = Field(default=None, max_length=1000)
    review_note: str | None = Field(default=None, max_length=2000)


class ResearchReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["ready_for_future_development", "needs_more_research", "rejected"]
    note: str = Field(default="", max_length=3000)
    sensitive_handling_acknowledged: bool = False


class ResearchSourceOut(BaseModel):
    id: UUID
    title: str
    url: str | None
    publisher: str
    author: str | None
    published_at: datetime | None
    event_date: datetime | None
    source_type: str
    provider: str
    access_level: str
    license_name: str | None
    excerpt: str
    content_sha256: str | None
    independence_group: str
    independence_rationale: str
    evaluation_score: float
    evaluation: dict[str, Any]
    retrieved_at: datetime


class ResearchCitationOut(BaseModel):
    id: UUID
    source_id: UUID
    reference: str
    locator: str
    quote: str
    quote_verified: bool


class ResearchClaimEvidenceOut(BaseModel):
    id: UUID
    source_id: UUID
    citation_id: UUID
    relationship: str
    confidence: str
    rationale: str
    added_by: str


class ResearchClaimOut(BaseModel):
    id: UUID
    text: str
    claim_type: str
    atomicity_status: str
    review_status: str
    is_material: bool
    scope_note: str
    review_note: str | None
    created_by: str
    evidence: list[ResearchClaimEvidenceOut]


class ResearchAgentRunOut(BaseModel):
    id: UUID
    agent_name: str
    status: str
    analysis_method: str
    output: dict[str, Any]
    evidence_source_ids: list[str]
    warning_codes: list[str]
    input_tokens: int
    output_tokens: int
    started_at: datetime | None
    completed_at: datetime | None


class ResearchChronologyOut(BaseModel):
    id: UUID
    source_id: UUID
    citation_id: UUID | None
    date_start: datetime | None
    date_end: datetime | None
    date_label: str
    entry_type: str
    description: str
    date_basis: str


class ResearchReviewOut(BaseModel):
    id: UUID
    outcome: str
    reviewer_label: str
    note: str
    sensitive_handling_acknowledged: bool
    readiness_snapshot: dict[str, Any]
    created_at: datetime


class ResearchProposalSummary(BaseModel):
    id: UUID
    working_title: str
    status: str
    central_question: str | None
    recommended_angle: str | None
    research_questions: list[str]
    disputed_points: list[str]
    caution_claims: list[str]


class ResearchDossierDetail(BaseModel):
    dossier: ResearchDossierOut
    proposal: ResearchProposalSummary
    sources: list[ResearchSourceOut]
    citations: list[ResearchCitationOut]
    claims: list[ResearchClaimOut]
    chronology: list[ResearchChronologyOut]
    agents: list[ResearchAgentRunOut]
    reviews: list[ResearchReviewOut]


class ResearchConnectorStatus(BaseModel):
    name: str
    status: str
    configured: bool
    selected: bool = False
    description: str
    data_types: list[str] = Field(default_factory=list)


class ResearchConnectorStatusResponse(BaseModel):
    items: list[ResearchConnectorStatus]
    limits: dict[str, int]
    notice: str


class ResearchExportOut(BaseModel):
    filename: str
    media_type: str = "text/markdown; charset=utf-8"
    markdown: str


class ResearchActionOut(BaseModel):
    dossier: ResearchDossierOut
    message: str
