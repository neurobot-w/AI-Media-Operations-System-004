from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SourceKind = Literal[
    "primary_source",
    "government_institutional",
    "academic",
    "reputable_news",
    "specialist_publication",
    "commentary",
    "social_media",
    "search_snippet",
    "platform_metadata",
    "manual_lead",
    "unverified",
]
TrendKind = Literal["trending_now", "emerging", "evergreen", "event_driven", "underexplored"]
QualitativeLevel = Literal["very_low", "low", "moderate", "high", "very_high", "unknown"]


class AgentEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    title: str
    publisher: str = "Unknown"
    source_type: SourceKind = "unverified"
    excerpt: str = Field(default="", max_length=700)
    url: str | None = None
    publication_date: str | None = None
    event_date: str | None = None


class NicheAnalysisInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    categories: list[dict[str, object]]
    target_audience: str
    existing_coverage: list[str] = Field(default_factory=list)
    recent_signals: list[AgentEvidence] = Field(default_factory=list)


class NicheCategoryAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    related_subjects: list[str] = Field(default_factory=list, max_length=20)
    audience_relevance: QualitativeLevel = "unknown"
    coverage_status: Literal["well_covered", "partially_covered", "gap", "unknown"] = "unknown"
    gap_rationale: str = Field(default="", max_length=800)
    evergreen_assessment: QualitativeLevel = "unknown"
    emerging_indicators: list[str] = Field(default_factory=list, max_length=10)


class NicheAnalysisOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=1600)
    categories: list[NicheCategoryAnalysis] = Field(default_factory=list, max_length=80)
    audience_clusters: list[str] = Field(default_factory=list, max_length=16)
    suggested_investigations: list[str] = Field(default_factory=list, max_length=20)
    evidence_ids: list[str] = Field(default_factory=list, max_length=50)
    analysis_method: Literal["llm", "taxonomy_rules"] = "taxonomy_rules"
    limitations: list[str] = Field(default_factory=list, max_length=20)


class TrendAnalysisInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    category_slug: str | None = None
    subcategory: str | None = None
    sources: list[AgentEvidence] = Field(default_factory=list, max_length=50)
    competitor_subjects: list[str] = Field(default_factory=list, max_length=100)
    observations: dict[str, int | None] = Field(default_factory=dict)
    previous_period_observations: dict[str, int | None] = Field(default_factory=dict)
    event_date: str | None = None
    evergreen_potential: float | None = None


class TrendAnalysisOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    story_angle: str = Field(min_length=1, max_length=1200)
    rationale: str = Field(min_length=1, max_length=1600)
    trend_types: list[TrendKind] = Field(default_factory=list, max_length=5)
    qualitative_interest: QualitativeLevel = "unknown"
    timeliness: Literal["time_sensitive", "recent_context", "evergreen", "unknown"] = "unknown"
    momentum_status: Literal[
        "observed_growth",
        "stable_observation",
        "declining_observation",
        "insufficient_history",
        "unknown",
    ] = "insufficient_history"
    related_subjects: list[str] = Field(default_factory=list, max_length=20)
    evidence_ids: list[str] = Field(default_factory=list, max_length=50)
    analysis_method: Literal["llm", "evidence_rules"] = "evidence_rules"
    limitations: list[str] = Field(default_factory=list, max_length=20)


class CompetitorVideoObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video_id: str
    title: str
    description_excerpt: str | None = None
    published_at: str | None = None
    duration_seconds: int | None = None
    view_count: int | None = None
    like_count: int | None = None
    comment_count: int | None = None
    video_url: str


class CompetitorChannelObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel_id: str
    channel_name: str
    category: str
    category_slugs: list[str] = Field(default_factory=list)
    channel_url: str
    public_subscriber_count: int | None = None
    public_video_count: int | None = None
    public_view_count: int | None = None
    videos: list[CompetitorVideoObservation] = Field(default_factory=list, max_length=1000)


class CompetitorAnalysisInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channels: list[CompetitorChannelObservation] = Field(default_factory=list, max_length=200)
    niche_categories: list[str] = Field(default_factory=list)
    discovered_topics: list[str] = Field(default_factory=list)


class CompetitorVideoSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video_id: str
    title: str
    video_url: str
    published_at: str | None = None
    view_count: int | None = None
    like_count: int | None = None
    comment_count: int | None = None
    duration_seconds: int | None = None
    age_days: float | None = None
    views_per_day_estimate: float | None = None
    estimate_label: str = "derived_public_indicator"


class CompetitorChannelAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel_id: str
    channel_name: str
    channel_url: str
    sample_size: int
    published_video_count_tracked: int
    average_views: float | None = None
    median_views: float | None = None
    median_likes: float | None = None
    median_comments: float | None = None
    median_duration_seconds: float | None = None
    public_metrics_available: list[str] = Field(default_factory=list)
    most_viewed_videos: list[CompetitorVideoSummary] = Field(default_factory=list, max_length=10)
    recent_videos: list[CompetitorVideoSummary] = Field(default_factory=list, max_length=10)
    repeated_subjects: list[str] = Field(default_factory=list, max_length=30)
    title_patterns: list[str] = Field(default_factory=list, max_length=12)
    coverage_gaps: list[str] = Field(default_factory=list, max_length=30)
    differentiation_angles: list[str] = Field(default_factory=list, max_length=30)
    limitations: list[str] = Field(default_factory=list, max_length=20)


class CompetitorAnalysisOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channels: list[CompetitorChannelAnalysis] = Field(default_factory=list, max_length=200)
    analysis_scope: str = "Tracked public metadata only"
    limitations: list[str] = Field(default_factory=list, max_length=20)


class ProposalTitle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=8, max_length=120)
    storytelling_promise: str = Field(min_length=1, max_length=600)
    curiosity_mechanism: str = Field(min_length=1, max_length=600)
    audience_appeal: str = Field(min_length=1, max_length=600)
    timing: Literal["evergreen", "time_sensitive"]


class ProposalDevelopment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: str = Field(min_length=1, max_length=400)
    suggested_length: str = Field(min_length=1, max_length=200)
    storytelling_approach: str = Field(min_length=1, max_length=1200)
    main_sections: list[str] = Field(min_length=3, max_length=12)
    historical_geopolitical_connections: list[str] = Field(default_factory=list, max_length=20)


class ProposalResearchPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions_to_investigate: list[str] = Field(min_length=3, max_length=25)
    potential_primary_sources: list[str] = Field(default_factory=list, max_length=15)
    potential_academic_sources: list[str] = Field(default_factory=list, max_length=15)
    government_institutional_sources: list[str] = Field(default_factory=list, max_length=15)
    historical_archives: list[str] = Field(default_factory=list, max_length=15)
    disputed_points: list[str] = Field(default_factory=list, max_length=20)
    caution_claims: list[str] = Field(default_factory=list, max_length=20)
    evidence_ids: list[str] = Field(default_factory=list, max_length=50)


class DocumentaryProposalContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    working_title: str = Field(min_length=8, max_length=180)
    main_subject: str = Field(min_length=3, max_length=500)
    category: str = Field(min_length=2, max_length=160)
    subcategory: str = Field(default="", max_length=160)
    central_question: str = Field(min_length=8, max_length=500)
    core_premise: str = Field(min_length=20, max_length=1800)
    recommended_angle: str = Field(min_length=20, max_length=1800)
    why_it_deserves_attention: str = Field(min_length=20, max_length=1800)
    intended_audience: str = Field(min_length=3, max_length=600)
    audience_knowledge_assumptions: str = Field(min_length=3, max_length=600)
    likely_viewer_interests: list[str] = Field(min_length=2, max_length=15)
    audience_appeal: str = Field(min_length=10, max_length=1200)
    educational_value: str = Field(min_length=10, max_length=1000)
    opportunity_explanation: str = Field(min_length=20, max_length=2000)
    supporting_trend_signals: list[str] = Field(default_factory=list, max_length=15)
    competitor_observations: list[str] = Field(default_factory=list, max_length=15)
    content_gaps: list[str] = Field(default_factory=list, max_length=15)
    time_horizon: Literal["evergreen", "time_sensitive", "mixed", "unknown"]
    differentiation: str = Field(min_length=10, max_length=1200)
    title_concepts: list[ProposalTitle] = Field(min_length=5, max_length=8)
    development: ProposalDevelopment
    research_plan: ProposalResearchPlan
    evidence_ids: list[str] = Field(default_factory=list, max_length=50)
    assumptions: list[str] = Field(default_factory=list, max_length=20)
    risks: list[str] = Field(default_factory=list, max_length=20)
    final_recommendation: str = Field(min_length=20, max_length=1600)


class AgentOutputEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["success", "partial", "failed"]
    analysis_method: str
    warnings: list[str] = Field(default_factory=list)
