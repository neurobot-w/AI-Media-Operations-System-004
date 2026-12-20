from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.intelligence.scoring import DEFAULT_SCORING_WEIGHTS


class ManualTopicInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=500)
    category_slug: str | None = Field(default=None, max_length=100)
    subcategory: str | None = Field(default=None, max_length=160)
    angle: str | None = Field(default=None, max_length=1200)
    source_url: AnyHttpUrl | None = None
    publisher: str | None = Field(default=None, max_length=300)
    excerpt: str = Field(default="", max_length=2000)
    publication_date: datetime | None = None
    event_date: datetime | None = None


class DiscoveryRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manual_topics: list[ManualTopicInput] = Field(default_factory=list, max_length=20)
    explicit_queries: list[str] = Field(default_factory=list, max_length=30)
    include_youtube_signals: bool = True
    include_competitor_analysis: bool = True
    include_proposals: bool = True
    max_results_per_query: int | None = Field(default=None, ge=1, le=20)

    @field_validator("explicit_queries")
    @classmethod
    def clean_queries(cls, values: list[str]) -> list[str]:
        normalized = list(
            dict.fromkeys(" ".join(value.split())[:500] for value in values if value.strip())
        )
        return normalized


class DiscoveryRunOut(BaseModel):
    id: UUID
    status: str
    triggered_by: str
    current_node: str | None
    progress: float
    stage_status: dict[str, Any]
    sources_collected: int
    opportunities_found: int
    error_count: int
    error_summary: dict[str, Any]
    attempt_count: int
    max_attempts: int
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class DiscoveryRunList(BaseModel):
    items: list[DiscoveryRunOut]
    count: int
    limit: int
    offset: int


class DiscoveryRunDetail(BaseModel):
    run: DiscoveryRunOut
    state: dict[str, Any]


class SourceOut(BaseModel):
    id: UUID
    title: str
    original_url: str | None
    publisher: str
    author: str | None
    publication_date: datetime | None
    event_date: datetime | None
    retrieved_at: datetime
    source_type: str
    platform: str
    provider: str
    excerpt: str | None
    content_identifier: str | None
    reliability_assessment: str
    availability_status: str
    is_manual: bool
    retention_expires_at: datetime | None
    engagement: int | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)


class ManualLeadCreate(ManualTopicInput):
    pass


class ManualLeadOut(SourceOut):
    pass


class TaxonomyCategoryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=2, max_length=100, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name: str = Field(min_length=2, max_length=160)
    category_type: Literal["main", "subcategory"] = "subcategory"
    parent_slug: str | None = Field(default=None, max_length=100)
    description: str = Field(default="", max_length=1200)
    keywords: list[str] = Field(default_factory=list, max_length=40)
    evergreen_potential: float | None = Field(default=None, ge=0, le=100)
    emerging: bool = False
    enabled: bool = True


class TaxonomyCategoryOut(TaxonomyCategoryIn):
    id: UUID


class TaxonomyCategoryList(BaseModel):
    items: list[TaxonomyCategoryOut]
    count: int


class NichePresetOut(BaseModel):
    slug: str
    name: str
    emoji: str
    tagline: str
    audience: str
    focus_areas: list[str]
    editing_style: str
    active: bool = False


class NichePresetList(BaseModel):
    items: list[NichePresetOut]
    active_niche: str


class NicheSwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preset_slug: str | None = Field(default=None, max_length=80)
    custom_label: str | None = Field(default=None, min_length=2, max_length=60)

    @model_validator(mode="after")
    def need_one(self) -> NicheSwitchRequest:
        if not self.preset_slug and not (self.custom_label or "").strip():
            raise ValueError("Choose a preset or type a custom niche.")
        return self


class NicheConfigurationOut(BaseModel):
    active_niche: str = "history-documentaries"
    niche_label: str = "History & Documentaries"
    editing_style: str = ""
    target_audience: str
    target_regions: list[str]
    discovery_windows_days: list[int]
    discovery_batch_size: int
    min_data_completeness: float
    source_retention_days: int
    youtube_retention_days: int
    categories: list[TaxonomyCategoryOut]
    updated_at: datetime


class NicheConfigurationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_audience: str = Field(min_length=10, max_length=1000)
    target_regions: list[str] = Field(default_factory=list, max_length=30)
    discovery_windows_days: list[int] = Field(
        default_factory=lambda: [7, 14, 30, 90], min_length=2, max_length=8
    )
    discovery_batch_size: int = Field(default=8, ge=1, le=20)
    min_data_completeness: float = Field(default=0.4, ge=0.1, le=1)
    source_retention_days: int = Field(default=29, ge=1, le=365)
    youtube_retention_days: int = Field(default=29, ge=1, le=30)

    @field_validator("discovery_windows_days")
    @classmethod
    def validate_windows(cls, values: list[int]) -> list[int]:
        if any(value < 1 or value > 365 for value in values):
            raise ValueError("Discovery windows must be between one and 365 days.")
        unique = sorted(set(values))
        if len(unique) != len(values):
            raise ValueError("Discovery windows must not contain duplicates.")
        return unique


class CompetitorCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel_url: AnyHttpUrl
    name: str | None = Field(default=None, max_length=300)
    category: str = Field(default="Uncategorised", min_length=2, max_length=120)
    category_slugs: list[str] = Field(default_factory=list, max_length=20)
    priority: bool = False


class CompetitorUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=300)
    category: str | None = Field(default=None, min_length=2, max_length=120)
    category_slugs: list[str] | None = Field(default=None, max_length=20)
    priority: bool | None = None
    enabled: bool | None = None


class CompetitorOut(BaseModel):
    id: UUID
    platform: str
    external_id: str | None
    channel_url: str
    handle: str | None
    name: str
    description: str | None
    thumbnail_url: str | None
    category: str
    category_slugs: list[str]
    priority: bool
    enabled: bool
    connector_status: str
    public_subscriber_count: int | None
    public_view_count: int | None
    public_video_count: int | None
    tracked_video_count: int
    last_published_at: datetime | None
    last_refreshed_at: datetime | None
    last_refresh_error: str | None
    created_at: datetime
    updated_at: datetime


class CompetitorList(BaseModel):
    items: list[CompetitorOut]
    count: int
    limit: int
    offset: int


class CompetitorVideoOut(BaseModel):
    id: UUID
    platform: str
    external_video_id: str
    title: str
    description_excerpt: str | None
    published_at: datetime | None
    duration_seconds: int | None
    view_count: int | None
    like_count: int | None
    comment_count: int | None
    thumbnail_url: str | None
    category_id: str | None
    video_url: str
    public_metrics_available: list[str]
    retrieved_at: datetime
    expires_at: datetime
    age_days: float | None = None
    views_per_day_estimate: float | None = None


class CompetitorVideosPage(BaseModel):
    items: list[CompetitorVideoOut]
    count: int
    limit: int
    offset: int
    tracked_total: int


class CompetitorAnalysisOut(BaseModel):
    channel_id: UUID
    sample_size: int
    average_views: float | None
    median_views: float | None
    median_likes: float | None
    median_comments: float | None
    median_duration_seconds: float | None
    public_metrics_available: list[str]
    most_viewed_videos: list[dict[str, Any]]
    recent_videos: list[dict[str, Any]]
    repeated_subjects: list[str]
    title_patterns: list[str]
    coverage_gaps: list[str]
    differentiation_angles: list[str]
    limitations: list[str]
    last_refreshed_at: datetime | None


class DimensionScoreOut(BaseModel):
    weight: float
    value: float | None
    basis: Literal["observed", "estimated", "unknown"]
    reason: str
    evidence_ids: list[str]
    data_points: int


class OpportunityOut(BaseModel):
    id: UUID
    run_id: UUID
    cluster_id: UUID
    working_title: str
    category_slug: str | None
    subcategory: str | None
    related_subjects: list[str]
    trend_types: list[str]
    story_angle: str | None
    rationale: str | None
    evergreen_potential: float | None
    event_date: datetime | None
    timeliness: str
    qualitative_interest: str
    momentum_status: str
    trend_metrics: dict[str, Any]
    evidence_count: int
    discovered_at: datetime
    score: float | None
    scoring_version: str | None
    methodology_version: str | None
    confidence: str
    data_completeness: float
    ranking_eligible: bool
    dimensions: dict[str, DimensionScoreOut]
    # "queued" when the user asked for this discovery by hand, else "auto".
    origin: str = "auto"
    proposal_id: UUID | None = None
    # undecided, approved or rejected.
    decision: str = "undecided"


class OpportunityDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]


class OpportunityDetail(OpportunityOut):
    sources: list[SourceOut]
    duplicate_cluster: dict[str, Any]
    run_status: str


class OpportunityList(BaseModel):
    items: list[OpportunityOut]
    count: int
    limit: int
    offset: int


class ScoringConfigurationOut(BaseModel):
    weights: dict[str, float]
    min_data_completeness: float
    version: int
    methodology_version: str
    updated_at: datetime
    default_weights: dict[str, float] = Field(
        default_factory=lambda: {str(key): value for key, value in DEFAULT_SCORING_WEIGHTS.items()}
    )


class ScoringConfigurationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weights: dict[str, float]
    min_data_completeness: float = Field(default=0.4, ge=0.1, le=1)

    @model_validator(mode="after")
    def validate_weights(self) -> ScoringConfigurationUpdate:
        expected = set(DEFAULT_SCORING_WEIGHTS)
        if set(self.weights) != expected:
            raise ValueError("All scoring dimensions must be supplied exactly once.")
        if any(not 0 <= value <= 100 for value in self.weights.values()):
            raise ValueError("Weights must be between zero and 100.")
        if abs(sum(self.weights.values()) - 100) > 0.001:
            raise ValueError("Scoring weights must sum to 100.")
        return self


class ProposalGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: UUID | None = None
    limit: int = Field(default=5, ge=1, le=20)


class ProposalUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["draft", "saved", "approved", "rejected", "archived"] | None = None
    notes: str | None = Field(default=None, max_length=3000)
    revised_angle: str | None = Field(default=None, min_length=10, max_length=1200)


class ProposalOut(BaseModel):
    id: UUID
    candidate_id: UUID
    run_id: UUID
    working_title: str
    status: str
    content: dict[str, Any]
    generation_method: str
    opportunity_score: float | None
    confidence: str
    notes: str | None
    sources: list[SourceOut]
    created_at: datetime
    updated_at: datetime


class ProposalList(BaseModel):
    items: list[ProposalOut]
    count: int
    limit: int
    offset: int


class ScheduleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    paused: bool = False
    interval_seconds: int = Field(ge=3600, le=31_536_000)
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("config")
    @classmethod
    def limit_config_size(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(str(value)) > 5000:
            raise ValueError("Schedule configuration is too large.")
        return value


class ScheduleOut(BaseModel):
    id: UUID
    schedule_type: str
    enabled: bool
    paused: bool
    interval_seconds: int
    min_interval_seconds: int
    next_run_at: datetime | None
    last_run_at: datetime | None
    last_run_id: UUID | None
    config: dict[str, Any]
    updated_at: datetime


class ConnectorStatusItem(BaseModel):
    name: str
    platform: str
    status: str
    configured: bool
    available_data: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class ConnectorStatusResponse(BaseModel):
    items: list[ConnectorStatusItem]
    cache: dict[str, Any]
    usage: dict[str, Any]
    checked_at: datetime


class SourceList(BaseModel):
    items: list[SourceOut]
    count: int


class TrendOut(BaseModel):
    topic: OpportunityOut
    sources: list[SourceOut]


class TrendList(BaseModel):
    items: list[TrendOut]
    count: int
    limit: int
    offset: int


class SocialTrendPost(BaseModel):
    platform: str
    title: str
    url: str
    author: str
    published_at: datetime | None
    engagement: int
    metrics: dict[str, Any] = Field(default_factory=dict)


class SocialPlatformStatus(BaseModel):
    platform: str
    label: str
    configured: bool
    posts: int = 0


class SocialTrendList(BaseModel):
    niche_slug: str
    niche_label: str
    query: str
    platforms: list[SocialPlatformStatus]
    items: list[SocialTrendPost]
    fetched_at: datetime


class CompetitorSuggestion(BaseModel):
    channel_id: str
    channel_url: str
    name: str
    handle: str | None = None
    thumbnail_url: str | None = None
    subscriber_count: int | None = None
    matched_videos: int
    sample_titles: list[str]


class CompetitorSuggestionList(BaseModel):
    niche_slug: str
    niche_label: str
    query: str
    configured: bool
    items: list[CompetitorSuggestion]
    message: str | None = None
