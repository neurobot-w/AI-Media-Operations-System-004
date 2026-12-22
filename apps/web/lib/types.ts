export type ProviderName = "openai" | "ollama" | "gemini";
export type ComponentStatus = "available" | "unavailable";
export type ProviderAvailability =
  | "not_configured"
  | "not_tested"
  | "available"
  | "unavailable"
  | "configuration_error";

export interface WorkflowSummary {
  id: string;
  workflow_name: string;
  status: "success" | "failed" | "running";
  provider: ProviderName | null;
  model: string | null;
  fallback_used: boolean;
  duration_ms: number | null;
  error_category: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface PipelineStage {
  key: string;
  label: string;
  total: number;
  by_status: Record<string, number>;
  href: string | null;
}

export interface NicheSummary {
  active_niche?: string;
  label?: string;
  editing_style?: string;
  target_audience: string;
  category_names: string[];
  regions: string[];
  updated_at: string | null;
}

export interface DashboardPipeline {
  niche: NicheSummary | null;
  stages: PipelineStage[];
}

export interface SystemOverview {
  platform: string;
  version: string;
  status: "ready" | "degraded";
  backend: { status: ComponentStatus };
  database: { status: ComponentStatus };
  redis: { status: ComponentStatus };
  uptime_seconds: number;
  latest_workflow: WorkflowSummary | null;
}

export interface ProviderStatus {
  provider: ProviderName;
  role: "primary" | "secondary" | "fallback" | "primary_and_fallback" | "standby";
  configuration_status: "configured" | "not_configured";
  availability_status: ProviderAvailability;
  model: string | null;
  last_checked_at: string | null;
  last_successful_check_at: string | null;
  last_error_category: string | null;
  last_error: string | null;
}

export interface ProvidersResponse {
  primary_provider: ProviderName;
  secondary_provider?: ProviderName | null;
  fallback_provider: ProviderName | null;
  fallback_enabled: boolean;
  last_test_provider: ProviderName | null;
  last_test_request_at: string | null;
  providers: ProviderStatus[];
}

export interface ProviderTestResult {
  provider: ProviderName;
  model: string | null;
  status: "success" | "failed";
  duration_ms: number;
  fallback_used: boolean;
  response_preview: string | null;
  error_category: string | null;
  message: string;
  tested_at: string;
}

export interface ActivityItem {
  id: string;
  kind: "ai_request" | "audit_event";
  type: string;
  status: string;
  provider: ProviderName | null;
  model: string | null;
  fallback_used: boolean;
  duration_ms: number | null;
  error_category: string | null;
  created_at: string;
}

export interface ActivityResponse {
  items: ActivityItem[];
  count: number;
}

export interface WorkflowResult {
  workflow_id: string;
  workflow_name: string;
  status: "success" | "failed";
  provider: ProviderName | null;
  model: string | null;
  fallback_used: boolean;
  duration_ms: number;
  error_category: string | null;
  error_message: string | null;
  response: string | null;
  persistence_status: "persisted" | "unavailable";
  created_at: string;
  completed_at: string;
}

export interface ApiErrorPayload {
  error?: { code?: string; message?: string; request_id?: string };
  detail?: { code?: string; message?: string } | string;
  status?: "success" | "failed";
  message?: string;
  error_message?: string | null;
  error_category?: string | null;
}

export interface IntelligenceSource {
  id: string;
  title: string;
  original_url: string | null;
  publisher: string;
  author: string | null;
  publication_date: string | null;
  event_date: string | null;
  retrieved_at: string;
  source_type: string;
  platform: string;
  provider: string;
  excerpt: string | null;
  content_identifier: string | null;
  reliability_assessment: string;
  availability_status: string;
  is_manual: boolean;
  retention_expires_at: string | null;
  engagement?: number | null;
  metrics?: Record<string, unknown>;
}

export interface SocialTrendPost {
  platform: string;
  title: string;
  url: string;
  author: string;
  published_at: string | null;
  engagement: number;
  metrics: Record<string, unknown>;
}

export interface SocialTrendList {
  niche_slug: string;
  niche_label: string;
  query: string;
  platforms: { platform: string; label: string; configured: boolean; posts: number }[];
  items: SocialTrendPost[];
  fetched_at: string;
}

export interface DimensionScore {
  weight: number;
  value: number | null;
  basis: "observed" | "estimated" | "unknown";
  reason: string;
  evidence_ids: string[];
  data_points: number;
}

export interface SourceList {
  items: IntelligenceSource[];
  count: number;
}

export interface Opportunity {
  id: string;
  run_id: string;
  cluster_id: string;
  working_title: string;
  category_slug: string | null;
  subcategory: string | null;
  related_subjects: string[];
  trend_types: string[];
  story_angle: string | null;
  rationale: string | null;
  evergreen_potential: number | null;
  event_date: string | null;
  timeliness: string;
  qualitative_interest: string;
  momentum_status: string;
  trend_metrics: Record<string, unknown>;
  evidence_count: number;
  discovered_at: string;
  score: number | null;
  scoring_version: string | null;
  methodology_version: string | null;
  confidence: string;
  data_completeness: number;
  ranking_eligible: boolean;
  dimensions: Record<string, DimensionScore>;
  origin: string;
  proposal_id: string | null;
  decision: string;
}

export interface OpportunityDetail extends Opportunity {
  sources: IntelligenceSource[];
  duplicate_cluster: {
    id: string;
    label: string;
    related_subjects: string[];
    candidate_count: number;
  };
  run_status: string;
}

export interface OpportunityList {
  items: Opportunity[];
  count: number;
  limit: number;
  offset: number;
}

export interface TaxonomyCategory {
  id: string;
  slug: string;
  name: string;
  category_type: "main" | "subcategory";
  parent_slug: string | null;
  description: string;
  keywords: string[];
  evergreen_potential: number | null;
  emerging: boolean;
  enabled: boolean;
}

export interface TaxonomyList {
  items: TaxonomyCategory[];
  count: number;
}

export interface NichePreset {
  slug: string;
  name: string;
  emoji: string;
  tagline: string;
  audience: string;
  focus_areas: string[];
  editing_style: string;
  active: boolean;
}

export interface NichePresetList {
  items: NichePreset[];
  active_niche: string;
}

export interface NicheConfiguration {
  active_niche: string;
  niche_label: string;
  editing_style: string;
  target_audience: string;
  target_regions: string[];
  discovery_windows_days: number[];
  discovery_batch_size: number;
  min_data_completeness: number;
  source_retention_days: number;
  youtube_retention_days: number;
  categories: TaxonomyCategory[];
  updated_at: string;
}

export type NicheConfigurationUpdate = Omit<
  NicheConfiguration,
  "categories" | "updated_at" | "active_niche" | "niche_label" | "editing_style"
>;

export interface ScoringConfiguration {
  weights: Record<string, number>;
  min_data_completeness: number;
  version: number;
  methodology_version: string;
  updated_at: string;
  default_weights: Record<string, number>;
}

export interface TaxonomyCategoryInput {
  slug: string;
  name: string;
  category_type: "main" | "subcategory";
  parent_slug: string | null;
  description: string;
  keywords: string[];
  evergreen_potential: number | null;
  emerging: boolean;
  enabled: boolean;
}

export interface DiscoveryRun {
  id: string;
  status: string;
  triggered_by: string;
  current_node: string | null;
  progress: number;
  stage_status: Record<string, string>;
  sources_collected: number;
  opportunities_found: number;
  error_count: number;
  error_summary: Record<string, unknown>;
  attempt_count: number;
  max_attempts: number;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface DiscoveryRunList {
  items: DiscoveryRun[];
  count: number;
  limit: number;
  offset: number;
}

export interface DiscoveryRunDetail {
  run: DiscoveryRun;
  state: Record<string, unknown>;
}

export interface ManualTopicInput {
  title: string;
  category_slug?: string | null;
  subcategory?: string | null;
  angle?: string | null;
  source_url?: string | null;
  publisher?: string | null;
  excerpt?: string;
  publication_date?: string | null;
  event_date?: string | null;
}

export interface DiscoveryRunRequest {
  manual_topics?: ManualTopicInput[];
  explicit_queries?: string[];
  include_youtube_signals?: boolean;
  include_competitor_analysis?: boolean;
  include_proposals?: boolean;
  max_results_per_query?: number | null;
}

export interface TrendItem {
  topic: Opportunity;
  sources: IntelligenceSource[];
}

export interface TrendList {
  items: TrendItem[];
  count: number;
  limit: number;
  offset: number;
}

export interface Competitor {
  id: string;
  platform: string;
  external_id: string | null;
  channel_url: string;
  handle: string | null;
  name: string;
  description: string | null;
  thumbnail_url: string | null;
  category: string;
  category_slugs: string[];
  priority: boolean;
  enabled: boolean;
  connector_status: string;
  public_subscriber_count: number | null;
  public_view_count: number | null;
  public_video_count: number | null;
  tracked_video_count: number;
  last_published_at: string | null;
  last_refreshed_at: string | null;
  last_refresh_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface CompetitorList {
  items: Competitor[];
  count: number;
  limit: number;
  offset: number;
}

export interface CompetitorVideo {
  id: string;
  platform: string;
  external_video_id: string;
  title: string;
  description_excerpt: string | null;
  published_at: string | null;
  duration_seconds: number | null;
  view_count: number | null;
  like_count: number | null;
  comment_count: number | null;
  thumbnail_url: string | null;
  category_id: string | null;
  video_url: string;
  public_metrics_available: string[];
  retrieved_at: string;
  expires_at: string;
  age_days: number | null;
  views_per_day_estimate: number | null;
}

export interface CompetitorVideosPage {
  items: CompetitorVideo[];
  count: number;
  limit: number;
  offset: number;
  tracked_total: number;
}

export interface CompetitorVideoSummary {
  video_id: string;
  title: string;
  video_url: string;
  published_at: string | null;
  view_count: number | null;
  like_count: number | null;
  comment_count: number | null;
  duration_seconds: number | null;
  age_days: number | null;
  views_per_day_estimate: number | null;
  estimate_label: string;
}

export interface CompetitorAnalysis {
  channel_id: string;
  sample_size: number;
  average_views: number | null;
  median_views: number | null;
  median_likes: number | null;
  median_comments: number | null;
  median_duration_seconds: number | null;
  public_metrics_available: string[];
  most_viewed_videos: CompetitorVideoSummary[];
  recent_videos: CompetitorVideoSummary[];
  repeated_subjects: string[];
  title_patterns: string[];
  coverage_gaps: string[];
  differentiation_angles: string[];
  limitations: string[];
  last_refreshed_at: string | null;
}

export interface ProposalContent {
  working_title?: string;
  main_subject?: string;
  category?: string;
  subcategory?: string;
  central_question?: string;
  core_premise?: string;
  recommended_angle?: string;
  why_it_deserves_attention?: string;
  intended_audience?: string;
  audience_knowledge_assumptions?: string;
  likely_viewer_interests?: string[];
  audience_appeal?: string;
  educational_value?: string;
  opportunity_explanation?: string;
  supporting_trend_signals?: string[];
  competitor_observations?: string[];
  content_gaps?: string[];
  time_horizon?: string;
  differentiation?: string;
  title_concepts?: Array<{
    title: string;
    storytelling_promise: string;
    curiosity_mechanism: string;
    audience_appeal: string;
    timing: string;
  }>;
  development?: {
    format: string;
    suggested_length: string;
    storytelling_approach: string;
    main_sections: string[];
    historical_geopolitical_connections: string[];
  };
  research_plan?: {
    questions_to_investigate: string[];
    potential_primary_sources: string[];
    potential_academic_sources: string[];
    government_institutional_sources: string[];
    historical_archives: string[];
    disputed_points: string[];
    caution_claims: string[];
    evidence_ids: string[];
  };
  evidence_ids?: string[];
  assumptions?: string[];
  risks?: string[];
  final_recommendation?: string;
}

export interface Proposal {
  id: string;
  candidate_id: string;
  run_id: string;
  working_title: string;
  status: "draft" | "saved" | "approved" | "rejected" | "archived" | string;
  content: ProposalContent & Record<string, unknown>;
  generation_method: string;
  opportunity_score: number | null;
  confidence: string;
  notes: string | null;
  sources: IntelligenceSource[];
  created_at: string;
  updated_at: string;
}

export interface ProposalList {
  items: Proposal[];
  count: number;
  limit: number;
  offset: number;
}

export type ResearchConnectorName =
  | "wikipedia"
  | "existing_search"
  | "youtube"
  | "openalex"
  | "library_of_congress"
  | "smithsonian";

export interface ResearchConnectorStatus {
  name: ResearchConnectorName;
  status: string;
  configured: boolean;
  selected: boolean;
  description: string;
  data_types: string[];
}

export interface ResearchConnectorStatusResponse {
  items: ResearchConnectorStatus[];
  limits: Record<string, number>;
  notice: string;
}

export interface ResearchReadinessGate {
  key: string;
  status: string;
  blocking: boolean;
  reason: string;
}

export interface ResearchReadiness {
  version?: string;
  status?: string;
  can_approve?: boolean;
  human_review_required?: boolean;
  blocking_gate_count?: number;
  gates?: ResearchReadinessGate[];
  metrics?: Record<string, number>;
  limitations?: string[];
}

export interface ResearchRun {
  id: string;
  status: string;
  current_node: string | null;
  progress: number;
  stage_status: Record<string, string>;
  attempt_count: number;
  external_request_count: number;
  model_call_count: number;
  input_tokens: number;
  output_tokens: number;
  error_summary: Record<string, unknown>;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface ResearchDossier {
  id: string;
  proposal_id: string;
  title: string;
  status: string;
  connector_selection: ResearchConnectorName[];
  allow_model_processing: boolean;
  current_node: string | null;
  progress: number;
  readiness: ResearchReadiness;
  gaps: Array<Record<string, unknown>>;
  cost_controls: Record<string, unknown>;
  review_outcome: string | null;
  review_note: string | null;
  reviewed_at: string | null;
  latest_run: ResearchRun | null;
  created_at: string;
  updated_at: string;
}

export interface ResearchDossierList {
  items: ResearchDossier[];
  count: number;
  limit: number;
  offset: number;
}

export interface ResearchDossierDetail {
  dossier: ResearchDossier;
  proposal: {
    id: string;
    working_title: string;
    status: string;
    central_question: string | null;
    recommended_angle: string | null;
    research_questions: string[];
    disputed_points: string[];
    caution_claims: string[];
  };
  sources: ResearchSourceRecord[];
  citations: ResearchCitation[];
  claims: ResearchClaim[];
  chronology: ResearchChronology[];
  agents: ResearchAgentRun[];
  reviews: ResearchReview[];
}

export interface ResearchSourceRecord {
  id: string;
  title: string;
  url: string | null;
  publisher: string;
  author: string | null;
  published_at: string | null;
  event_date: string | null;
  source_type: string;
  provider: string;
  access_level: string;
  license_name: string | null;
  excerpt: string;
  content_sha256: string | null;
  independence_group: string;
  independence_rationale: string;
  evaluation_score: number;
  evaluation: Record<string, unknown>;
  retrieved_at: string;
}

export interface ResearchCitation {
  id: string;
  source_id: string;
  reference: string;
  locator: string;
  quote: string;
  quote_verified: boolean;
}

export interface ResearchEvidenceLink {
  id: string;
  source_id: string;
  citation_id: string;
  relationship: "supports" | "refutes" | "context" | string;
  confidence: "low" | "medium" | "high" | string;
  rationale: string;
  added_by: string;
}

export interface ResearchClaim {
  id: string;
  text: string;
  claim_type: string;
  atomicity_status: "candidate" | "atomic" | "compound" | string;
  review_status: "unreviewed" | "in_review" | "contested" | "resolved" | "excluded" | string;
  is_material: boolean;
  scope_note: string;
  review_note: string | null;
  created_by: string;
  evidence: ResearchEvidenceLink[];
}

export interface ResearchChronology {
  id: string;
  source_id: string;
  citation_id: string | null;
  date_start: string | null;
  date_end: string | null;
  date_label: string;
  entry_type: string;
  description: string;
  date_basis: string;
}

export interface ResearchAgentRun {
  id: string;
  agent_name: string;
  status: string;
  analysis_method: string;
  output: Record<string, unknown>;
  evidence_source_ids: string[];
  warning_codes: string[];
  input_tokens: number;
  output_tokens: number;
  started_at: string | null;
  completed_at: string | null;
}

export interface ResearchReview {
  id: string;
  outcome: string;
  reviewer_label: string;
  note: string;
  sensitive_handling_acknowledged: boolean;
  readiness_snapshot: Record<string, unknown>;
  created_at: string;
}

export interface ResearchActionResult {
  dossier: ResearchDossier;
  message: string;
}

export interface ResearchExport {
  filename: string;
  media_type: string;
  markdown: string;
}

export type ScriptProjectStatus =
  | "draft"
  | "queued"
  | "running"
  | "paused"
  | "awaiting_story_approval"
  | "awaiting_final_approval"
  | "awaiting_research"
  | "requires_correction"
  | "blocked_research"
  | "failed"
  | "approved"
  | "rejected"
  | "cancelled"
  | string;

export interface ScriptProjectConfig {
  target_runtime_minutes: number;
  narrative_preference: string;
  complexity: "accessible" | "balanced" | "advanced";
  audience_familiarity: "new_to_subject" | "some_context" | "well_informed";
  tone: "measured" | "cinematic" | "investigative" | "educational" | "reflective";
  detail_level: "concise" | "balanced" | "detailed";
  target_audience: string;
  historical_scope: string;
  geographic_scope: string;
  preferred_chapter_count: number;
  language: string;
  words_per_minute: number | null;
  allow_model_processing: boolean;
}

export interface ScriptProject {
  id: string;
  proposal_id: string;
  research_dossier_id: string;
  title: string;
  status: ScriptProjectStatus;
  current_node: string | null;
  progress: number;
  config: ScriptProjectConfig;
  research_readiness: string;
  research_cutoff_at: string;
  active_run_id: string | null;
  active_version_id: string | null;
  version_number: number;
  integrity_status: string;
  created_at: string;
  updated_at: string;
}

export interface ScriptProjectList {
  items: ScriptProject[];
  count: number;
  limit: number;
  offset: number;
}

export interface ScriptRun {
  id: string;
  run_number: number;
  status: string;
  current_node: string | null;
  progress: number;
  stage_status: Record<string, string>;
  attempt_count: number;
  model_call_count: number;
  input_tokens: number;
  output_tokens: number;
  error_summary: Record<string, unknown>;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface ScriptNarrationBlock {
  id: string;
  block_key: string;
  order_index: number;
  text: string;
  delivery_notes: string;
  scene_ids: string[];
  word_count: number;
  claim_ids: string[];
  qualifications: string[];
}

export interface ScriptChapter {
  id: string;
  chapter_key: string;
  order_index: number;
  title: string;
  purpose: string;
  opening_question: string;
  ending: string;
  estimated_duration_seconds: number;
  word_allocation: number;
  scene_ids: string[];
  narration_blocks: ScriptNarrationBlock[];
  claim_ids: string[];
}

export interface ScriptScene {
  id: string;
  scene_key: string;
  chapter_id: string;
  chapter_key: string;
  order_index: number;
  title: string;
  purpose: string;
  narration_block_ids: string[];
  visual_intention: string;
  visual_category: string;
  estimated_duration_seconds: number;
  claim_ids: string[];
  factual_constraints: string[];
  animation_opportunities: Array<Record<string, unknown>>;
  transition: string;
}

export interface ScriptVersion {
  id: string;
  project_id: string;
  version_number: number;
  status: string;
  title: string;
  central_question: string;
  narrative_approach: string;
  intended_runtime_minutes: number;
  word_count: number;
  estimated_runtime_minutes: number;
  narrative_brief: Record<string, unknown>;
  architecture: Record<string, unknown>;
  retention_blueprint: Record<string, unknown>;
  integrity_report: Record<string, unknown>;
  revision_notes: string | null;
  content_hash: string;
  created_at: string;
  approved_at: string | null;
  chapters: ScriptChapter[];
  scenes: ScriptScene[];
}

export interface ScriptAgentRun {
  id: string;
  agent_name: string;
  status: string;
  analysis_method: string;
  prompt_version: string;
  provider: string | null;
  model: string | null;
  output: Record<string, unknown>;
  warning_codes: string[];
  input_tokens: number;
  output_tokens: number;
  started_at: string | null;
  completed_at: string | null;
}

export interface ScriptApprovalEvent {
  id: string;
  checkpoint: string;
  action: string;
  note: string;
  version_id: string | null;
  created_at: string;
}

export type ScriptResearchResolutionType = "evidence_added" | "claim_qualified" | "claim_removed";

export interface ScriptResearchRequest {
  id: string;
  project_id: string;
  dossier_id: string;
  version_id: string | null;
  claim_id: string | null;
  chapter_key: string | null;
  request_text: string;
  status: string;
  resolution_type: ScriptResearchResolutionType | null;
  resolution_note: string | null;
  related_claim_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface ScriptProjectDetail {
  project: ScriptProject;
  proposal: Record<string, unknown>;
  research_readiness: Record<string, unknown>;
  latest_run: ScriptRun | null;
  active_version: ScriptVersion | null;
  versions: ScriptVersion[];
  agents: ScriptAgentRun[];
  approvals: ScriptApprovalEvent[];
  research_requests: ScriptResearchRequest[];
  editorial_review: Record<string, unknown>;
  claim_coverage: Record<string, unknown>;
}

export interface ScriptActionResult {
  project: ScriptProject;
  message: string;
}

export interface ScriptExport {
  filename: string;
  media_type: string;
  content: Record<string, unknown>;
}

export interface ScriptProjectCreate {
  proposal_id: string;
  research_dossier_id: string;
  title?: string;
  config: Partial<ScriptProjectConfig>;
}

export interface ScriptNarrativeRevision {
  central_question?: string | null;
  narrative_approach?: string | null;
  premise?: string | null;
  thesis?: string | null;
  chapters?: Array<Record<string, unknown>> | null;
  revision_note: string;
}

export interface ScriptRevisionBlockChange {
  block_id: string;
  text: string;
  delivery_notes?: string | null;
  claim_ids?: string[] | null;
  qualifications?: string[] | null;
}

export interface ScriptRevision {
  base_version_id: string;
  changes: ScriptRevisionBlockChange[];
  revision_notes: string;
}

export interface ScriptResearchRequestCreate {
  request_text: string;
  claim_id?: string | null;
  chapter_key?: string | null;
  version_id?: string | null;
  resolution_type?: ScriptResearchResolutionType | null;
  resolution_note?: string | null;
  related_claim_ids?: string[];
}

export interface ScriptResearchResolution {
  resolution_type: ScriptResearchResolutionType;
  resolution_note: string;
  related_claim_ids: string[];
}

export interface ResearchSourceCreate {
  title: string;
  url: string | null;
  publisher: string;
  author?: string | null;
  published_at?: string | null;
  event_date?: string | null;
  excerpt: string;
  source_type: string;
  license_name?: string | null;
  fetch_public_url: boolean;
}

export interface ResearchSourceUpdate {
  independence_group: string;
  independence_rationale: string;
}

export interface ResearchCitationInput {
  source_id: string;
  quote: string;
  locator: string;
  relationship: "supports" | "refutes" | "context";
  confidence: "low" | "medium" | "high";
  rationale: string;
}

export interface ResearchClaimCreate {
  text: string;
  claim_type: "source_assertion" | "historical_fact" | "interpretation" | "date";
  is_material: boolean;
  scope_note: string;
  citations: ResearchCitationInput[];
}

export interface ResearchClaimUpdate {
  atomicity_status?: "candidate" | "atomic" | "compound";
  review_status?: "unreviewed" | "in_review" | "contested" | "resolved" | "excluded";
  is_material?: boolean;
  scope_note?: string;
  review_note?: string;
}

export interface ResearchReviewRequest {
  outcome: "ready_for_future_development" | "needs_more_research" | "rejected";
  note: string;
  sensitive_handling_acknowledged: boolean;
}

export interface Schedule {
  id: string;
  schedule_type: "discovery" | "competitor_refresh" | string;
  enabled: boolean;
  paused: boolean;
  interval_seconds: number;
  min_interval_seconds: number;
  next_run_at: string | null;
  last_run_at: string | null;
  last_run_id: string | null;
  config: Record<string, unknown>;
  updated_at: string;
}

export interface ConnectorStatusItem {
  name: string;
  platform: string;
  status: string;
  configured: boolean;
  available_data: string[];
  details: Record<string, unknown>;
}

export interface ConnectorStatusResponse {
  items: ConnectorStatusItem[];
  cache: Record<string, unknown>;
  usage: Record<string, unknown>;
  checked_at: string;
}

export interface UsageSummary {
  window_days: number;
  providers: Record<
    string,
    {
      events: number;
      requests: number;
      quota_units_observed_or_configured: number | null;
      input_tokens_observed: number;
      output_tokens_observed: number;
      cost: string;
    }
  >;
  cost_status: string;
}

export interface VisualProject {
  id: string;
  script_project_id: string;
  script_version_id: string;
  title: string;
  status: string;
  active_style_version_id: string | null;
  scene_count: number;
  asset_count: number;
  approved_asset_count: number;
  queued_render_count: number;
  failed_render_count: number;
  awaiting_review_count: number;
  config: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface VisualProjectList {
  items: VisualProject[];
  count: number;
  limit: number;
  offset: number;
}

export interface VisualStyleVersion {
  id: string;
  visual_project_id: string;
  version_number: number;
  status: string;
  style_bible: Record<string, unknown>;
  revision_note: string;
  prompt_hash: string;
  created_at: string;
  approved_at: string | null;
}

export interface VisualStyleResponse {
  visual_project_id: string;
  active_style_version_id: string | null;
  versions: VisualStyleVersion[];
}

export interface VisualAsset {
  id: string;
  visual_project_id: string;
  script_scene_id: string | null;
  style_version_id: string | null;
  asset_key: string;
  title: string;
  asset_type: string;
  production_method: string;
  source_type: string;
  status: string;
  rights_status: string;
  qa_status: string;
  approval_status: string;
  storage_key: string | null;
  content_type: string | null;
  file_sha256: string | null;
  file_size_bytes: number | null;
  width: number | null;
  height: number | null;
  duration_seconds: number | null;
  frame_rate: number | null;
  aspect_ratio: string | null;
  source_url: string | null;
  provider: string | null;
  model: string | null;
  claim_ids: string[];
  asset_metadata: Record<string, unknown>;
  version_number: number;
  created_at: string;
  updated_at: string;
}

export interface VisualAssetList {
  items: VisualAsset[];
  count: number;
  limit: number;
  offset: number;
}

export interface VisualSceneSourceReference {
  source_reference: string;
  source_id: string;
  citation_id: string;
  claim_id: string;
  title: string;
  publisher: string;
  url: string | null;
  event_date: string | null;
  reference: string;
  locator: string;
  quote: string;
  relationship: string;
  confidence: string;
}

export interface VisualScene extends ScriptScene {
  recommended_plan: Record<string, unknown>;
  source_references: VisualSceneSourceReference[];
  assets: VisualAsset[];
}

export interface VisualSceneList {
  items: VisualScene[];
  count: number;
}

export interface VisualProjectQuality {
  visual_project_id: string;
  status: string;
  continuity: {
    status: string;
    critical_finding_count: number;
    findings: Array<Record<string, unknown>>;
    approved_asset_count: number;
    agent_version: string;
    reviewer_type: string;
    limitations: string[];
  };
  items: Array<Record<string, unknown>>;
}

export interface VisualRenderJob {
  id: string;
  visual_project_id: string;
  asset_id: string | null;
  job_type: string;
  renderer: string;
  status: string;
  priority: number;
  progress: number;
  attempt_count: number;
  max_attempts: number;
  error_category: string | null;
  error_message: string | null;
  estimated_cost_usd: number | null;
  actual_cost_usd: number | null;
  output_location: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface VisualRenderJobList {
  items: VisualRenderJob[];
  count: number;
  limit: number;
  offset: number;
}

export interface VisualProvider {
  provider: string;
  configured: boolean;
  status: string;
  model: string | null;
  capabilities: Record<string, unknown>;
}

export interface VisualProvidersResponse {
  items: VisualProvider[];
  workers: Array<Record<string, unknown>>;
}

export interface VisualImageGenerationInput {
  visual_project_id: string;
  scene_id: string;
  user_direction: string;
  size: "1024x1024" | "1536x1024" | "1024x1536";
  quality: "low" | "medium" | "high";
  output_format: "png" | "jpeg" | "webp";
  confirm_cost: boolean;
}

export interface VisualRightsReviewInput {
  rights_status: string;
  license_name?: string | null;
  license_url?: string | null;
  attribution_text?: string;
  note: string;
}

// ── Phase 6 · Audio Production ──────────────────────────────────────────────

export interface AudioProject {
  id: string;
  script_project_id: string;
  script_version_id: string;
  visual_project_id: string | null;
  owner_id: string | null;
  title: string;
  status: string;
  active_style_version_id: string | null;
  selected_voice_profile_id: string | null;
  master_asset_id: string | null;
  settings: {
    sample_rate?: number;
    bit_depth?: number;
    target_loudness_lufs?: number;
    true_peak_dbtp?: number;
    loudness_range_lu?: number;
    mp3_bitrate?: string;
  } & Record<string, unknown>;
  project_metadata: Record<string, unknown>;
  mix_metadata: Record<string, unknown>;
  timeline_version: number;
  max_project_cost_usd: number | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface AudioProjectList {
  items: AudioProject[];
  total: number;
}

export interface AudioStyle {
  id: string;
  audio_project_id: string;
  version_number: number;
  status: string;
  style_bible: Record<string, unknown>;
  revision_note: string;
  style_hash: string;
  created_at: string;
  approved_at: string | null;
}

export interface AudioVoiceProfile {
  id: string;
  audio_project_id: string;
  version_number: number;
  status: string;
  provider: string;
  voice_id: string;
  model_id: string;
  name: string;
  language: string;
  accent: string;
  age_range: string;
  gender_description: string;
  direction: string;
  provenance: string;
  rights_status: string;
  consent_documented: boolean;
  likeness_rights_documented: boolean;
  rights_details: Record<string, unknown>;
  voice_parameters: Record<string, unknown>;
  intended_platforms: string[];
  is_cloned: boolean;
  license_plan: string;
  created_at: string;
  approved_at: string | null;
  updated_at: string;
}

export interface AudioVoiceAudition {
  id: string;
  audio_project_id: string;
  voice_profile_id: string | null;
  job_id: string | null;
  asset_id: string | null;
  provider: string;
  voice_id: string;
  model_id: string;
  language: string;
  accent: string;
  passage_hash: string;
  status: string;
  preview_duration_seconds: number | null;
  created_at: string;
  completed_at: string | null;
}

export interface AudioNarration {
  id: string;
  audio_project_id: string;
  source_narration_block_id: string;
  chapter_id: string;
  chapter_number: number;
  block_number: number;
  scene_id: string | null;
  text: string;
  delivery_notes: string;
  prepared_text: string;
  source_asset_ids: string[];
  sequence_order: number;
  status: string;
  generation_attempts: number;
  generated_asset_id: string | null;
  approved_asset_id: string | null;
  voice_profile_id: string | null;
  provider: string | null;
  model_id: string | null;
  duration_seconds: number | null;
  alignment_data: Array<Record<string, unknown>>;
  preparation_metadata: Record<string, unknown>;
  generation_metadata: Record<string, unknown>;
  last_error_code: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_notes: string;
  created_at: string;
  updated_at: string;
}

export interface AudioPronunciation {
  id: string;
  audio_project_id: string;
  term: string;
  term_normalized: string;
  pronunciation: string;
  phonetic_spelling: string;
  ipa: string;
  language: string;
  notes: string;
  approved: boolean;
  created_at: string;
  updated_at: string;
}

export interface AudioCue {
  id: string;
  audio_project_id: string;
  cue_key: string;
  scene_id: string | null;
  cue_type: string;
  description: string;
  prompt: string | null;
  start_seconds: number;
  duration_seconds: number;
  provider: string | null;
  generated_asset_id: string | null;
  approved_asset_id: string | null;
  status: string;
  generation_metadata: Record<string, unknown>;
  last_error_code: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_notes: string;
  created_at: string;
  updated_at: string;
}

export interface AudioTimelineEntry {
  id: string;
  audio_project_id: string;
  audio_asset_id: string;
  narration_id: string | null;
  cue_id: string | null;
  track_type: string;
  start_seconds: number;
  end_seconds: number | null;
  gain_db: number;
  pan: number;
  fade_in_seconds: number;
  fade_out_seconds: number;
  position: number;
  status: string;
  metadata_json: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface AudioAsset {
  id: string;
  audio_project_id: string;
  job_id: string | null;
  asset_type: string;
  source: string;
  provider: string | null;
  model_id: string | null;
  voice_id: string | null;
  content_type: string;
  sha256: string;
  size_bytes: number;
  duration_seconds: number | null;
  sample_rate: number | null;
  channel_count: number | null;
  bit_depth: number | null;
  rights_status: string;
  provenance: Record<string, unknown>;
  status: string;
  metadata_json: Record<string, unknown>;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AudioRightsRecord {
  id: string;
  audio_project_id: string;
  asset_id: string | null;
  voice_profile_id: string | null;
  asset_type: string;
  use_type: string;
  rights_holder: string;
  license_name: string;
  evidence_reference: string;
  source_url: string | null;
  terms: Record<string, unknown>;
  status: string;
  effective_at: string | null;
  expires_at: string | null;
  verification_notes: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AudioJob {
  id: string;
  audio_project_id: string;
  job_type: string;
  status: string;
  result: Record<string, unknown>;
  idempotency_key: string | null;
  requested_by: string | null;
  priority: number;
  attempts: number;
  max_attempts: number;
  scheduled_at: string | null;
  worker_id: string | null;
  heartbeat_at: string | null;
  locked_until: string | null;
  cancel_requested: boolean;
  error_code: string | null;
  error_message: string | null;
  estimated_cost_usd: number | null;
  actual_cost_usd: number | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string;
}

export interface AudioStem {
  id: string;
  audio_project_id: string;
  audio_asset_id: string;
  track_type: string;
  label: string;
  format: string;
  sample_rate: number;
  bit_depth: number;
  channel_count: number;
  duration_seconds: number | null;
  editable: boolean;
  created_at: string;
}

export interface AudioQualityReview {
  id: string;
  audio_project_id: string;
  job_id: string | null;
  review_type: string;
  status: string;
  score: number | null;
  findings: Array<Record<string, unknown>>;
  checks: Record<string, unknown>;
  measurements: Record<string, unknown>;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AudioProjectSnapshot {
  project: AudioProject;
  narrations: AudioNarration[];
  timeline: AudioTimelineEntry[];
  cues: AudioCue[];
  assets: AudioAsset[];
  voice_profiles: AudioVoiceProfile[];
  pronunciations: AudioPronunciation[];
  rights_records: AudioRightsRecord[];
  jobs: AudioJob[];
  stems: AudioStem[];
  styles: AudioStyle[];
  quality_reviews: AudioQualityReview[];
  phase_integration: Record<string, unknown>;
}

export interface AudioProviderHealth {
  configured: boolean;
  model_id: string | null;
  capabilities: Record<string, boolean>;
  health_status: string;
  last_success_at: string | null;
  last_error_category: string | null;
  live_tested: boolean;
}

export interface AudioStatusResponse {
  providers: Record<string, AudioProviderHealth>;
  processing: Record<string, unknown>;
  generation_enabled: boolean;
  worker_enabled: boolean;
  max_duration_seconds: number;
  commercial_approval_requires_rights_evidence: boolean;
  unknown_provider_cost_confirmation_required: boolean;
}

export interface AudioVoiceCandidate {
  provider: string;
  voice_id: string;
  name: string;
  language?: string;
  accent?: string;
  direction?: string;
  rights_details?: Record<string, unknown>;
  is_cloned?: boolean;
  consent_documented?: boolean;
  likeness_rights_documented?: boolean;
}

// ------------------------------------------------------------------ Phase 7
// Professional video editing and documentary assembly.

export interface VideoStatusResponse {
  status: "ok" | "degraded";
  capabilities: Record<string, unknown>;
  worker_enabled: boolean;
  storage_mode: string;
}

export interface VideoProject {
  id: string;
  title: string;
  status: string;
  script_id: string | null;
  script_version_id: string | null;
  visual_project_id: string | null;
  audio_project_id: string | null;
  owner_id: string | null;
  active_timeline_version_id: string | null;
  assembly_plan: Record<string, unknown>;
  readiness_report: Record<string, unknown> | null;
  output_profile: Record<string, unknown>;
  project_metadata: Record<string, unknown>;
  last_error: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface VideoProjectList {
  items: VideoProject[];
  total: number;
  limit: number;
  offset: number;
}

export interface VideoReadinessCheck {
  id: string;
  label: string;
  status: "passed" | "warning" | "failed";
  detail: string;
  blocking: boolean;
}

export interface VideoReadiness {
  project_id: string;
  status: "blocked" | "ready" | "ready_with_warnings";
  checks: VideoReadinessCheck[];
  critical_gaps: string[];
  warning_count: number;
  checked_at: string;
}

export interface VideoTimelineFinding {
  severity: string;
  category: string;
  code: string;
  message: string;
  start_frame?: number | null;
  end_frame?: number | null;
  evidence?: Record<string, unknown> | null;
}

export interface VideoTimelineClip {
  id: string;
  track_key: string;
  kind: string;
  source_kind: string;
  source_uri: string;
  source_asset_id: string | null;
  label: string;
  start_frame: number;
  end_frame: number;
  source_in_frame: number;
  source_out_frame: number;
  playback_rate: number;
  opacity: number;
  transform: Record<string, unknown>;
  effects: unknown[];
  transition_in: Record<string, unknown>;
  transition_out: Record<string, unknown>;
  audio_gain_db: number;
  audio_fade_in_ms: number;
  audio_fade_out_ms: number;
  scene_id: string | null;
  chapter_id: string | null;
  narration_id: string | null;
  cue_id: string | null;
  metadata: Record<string, unknown>;
}

export interface VideoTimelineTrack {
  track_key: string;
  kind: string;
  label: string;
  order_index: number;
  muted: boolean;
  locked: boolean;
  clips: VideoTimelineClip[];
}

export interface VideoSubtitleSegment {
  id: string;
  start_frame: number;
  end_frame: number;
  text: string;
  speaker?: string | null;
  source?: string | null;
  metadata?: Record<string, unknown>;
}

export interface VideoTimelineChapter {
  id: string;
  title: string;
  start_frame: number;
  end_frame?: number;
}

export interface VideoTimelineDocument {
  fps_num: number;
  fps_den: number;
  width: number;
  height: number;
  duration_frames?: number;
  tracks: VideoTimelineTrack[];
  subtitles: VideoSubtitleSegment[];
  chapters: VideoTimelineChapter[];
}

export interface VideoTimelineVersion {
  id: string;
  version_number: number;
  status: string;
  fps_num: number;
  fps_den: number;
  time_base_num: number;
  time_base_den: number;
  width: number;
  height: number;
  duration_frames: number;
  source_hash: string | null;
  created_by: string | null;
  note: string | null;
  parent_version_id: string | null;
  compile_report?: Record<string, unknown> | null;
  created_at: string | null;
}

export interface VideoTimelineState {
  project: VideoProject;
  version: VideoTimelineVersion | null;
  document: VideoTimelineDocument | null;
  findings: VideoTimelineFinding[];
  renderable: boolean;
}

export interface VideoTimelineSaveResult {
  version: VideoTimelineVersion;
  document?: VideoTimelineDocument;
  findings: VideoTimelineFinding[];
  renderable: boolean;
}

export interface VideoRevision {
  id: string;
  kind: string;
  summary: string;
  before_version_id: string | null;
  after_version_id: string | null;
  changed_by: string | null;
  details: Record<string, unknown>;
  created_at: string | null;
}

export interface VideoVersionList {
  items: VideoTimelineVersion[];
  total: number;
  revisions: VideoRevision[];
}

export interface VideoScene {
  id: string;
  scene_key: string;
  title: string;
  order_index: number;
  estimated_duration_seconds: number | null;
  visual_category: string | null;
  visual_asset_id: string | null;
  visual_asset_type: string | null;
  has_media: boolean;
  on_timeline: boolean;
}

export interface VideoClipMutationResult {
  clip: VideoTimelineClip;
  version: VideoTimelineVersion;
}

export interface VideoSubtitlesState {
  segments: VideoSubtitleSegment[];
  fps_num: number | null;
  fps_den: number | null;
  validation?: Record<string, unknown> | null;
}

export interface VideoSubtitleGenerateResult {
  segments: VideoSubtitleSegment[];
  sources: Record<string, number>;
  version: VideoTimelineVersion;
}

export interface VideoSubtitleExport {
  srt: string;
  vtt: string;
  segment_count: number;
  fps_num: number | null;
  fps_den: number | null;
}

export interface VideoProfile {
  key: string;
  name: string;
  scope: string;
  width: number;
  height: number;
  fps_num: number;
  fps_den: number;
  video_codec: string;
  audio_codec: string;
  container: string;
  crf: number | null;
  preset: string | null;
  burn_subtitles: boolean;
  is_default: boolean;
}

export interface VideoRenderJob {
  id: string;
  video_project_id: string;
  timeline_version_id: string | null;
  scope: string;
  status: string;
  progress: number;
  attempts: number;
  max_attempts: number;
  cancel_requested: boolean;
  worker_id: string | null;
  error_code: string | null;
  error_report: Record<string, unknown> | null;
  config: Record<string, unknown>;
  idempotency_key: string | null;
  requested_by: string | null;
  created_at: string | null;
  started_at: string | null;
  completed_at: string | null;
}

export interface VideoRenderOutput {
  id: string;
  output_kind: string;
  storage_key: string;
  content_type: string;
  size_bytes: number;
  sha256: string | null;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  video_codec: string | null;
  audio_codec: string | null;
  validated: boolean;
  validation_report: Record<string, unknown> | null;
  created_at: string | null;
}

export interface VideoRenderDetail {
  job: VideoRenderJob;
  outputs: VideoRenderOutput[];
  quality?: Record<string, unknown> | null;
}

export interface VideoRenderList {
  items: VideoRenderJob[];
  total: number;
}

export interface VideoRenderEnqueueResult {
  job: VideoRenderJob;
  deduplicated?: boolean;
  superseded_job_id?: string | null;
}

export interface VideoQualityFinding {
  id: string;
  qa_report_id: string | null;
  video_project_id: string | null;
  severity: string;
  category: string;
  code: string;
  message: string;
  start_frame: number | null;
  end_frame: number | null;
  evidence: Record<string, unknown> | null;
  finding_type: string | null;
  raised_by: string | null;
  status: string;
  created_at: string | null;
}

export interface VideoQualityState {
  reports: Record<string, unknown>[];
  findings: VideoQualityFinding[];
  latest: Record<string, unknown> | null;
}

export interface VideoPackage {
  id: string;
  render_job_id: string | null;
  package_name: string;
  package_type: string;
  status: string;
  manifest: Record<string, unknown>;
  asset_storage_keys: Record<string, string>;
  created_by: string | null;
  created_at: string | null;
}

export interface VideoPackageList {
  items: VideoPackage[];
  total: number;
}

export interface VideoApproval {
  id: string;
  render_job_id: string | null;
  qa_report_id: string | null;
  decision: string;
  note: string | null;
  human_approved_by: string | null;
  human_approved_at: string | null;
  checks: Record<string, unknown>;
  created_at: string | null;
}

export interface VideoApprovalList {
  items: VideoApproval[];
  total: number;
}

export interface VideoAgentResult {
  agent_id: string;
  status: string;
  summary: string;
  findings: VideoTimelineFinding[];
  output?: Record<string, unknown>;
}

export interface VideoAnalysisResult {
  project_id: string;
  status: string | null;
  blocked_reason: string;
  agents: Record<string, VideoAgentResult>;
  findings: VideoTimelineFinding[];
  summary: Record<string, unknown>;
  analysed_at: string | null;
}

export interface VideoSnapshot {
  project: VideoProject;
  readiness: VideoReadiness;
  timeline: VideoTimelineState;
  scenes: { items: VideoScene[]; total: number };
  subtitles: VideoSubtitlesState;
  renders: VideoRenderList;
  quality: VideoQualityState;
  packages: VideoPackageList;
  approvals: VideoApprovalList;
  profiles: VideoProfile[];
  agent_analysis: VideoAnalysisResult | null;
  capabilities: Record<string, unknown>;
}

// ------------------------------------------------------ Phase 8 short-form
// Short-form content production department (vertical cuts of approved
// Phase 7 documentaries). Publishing/upload/scheduling deliberately absent.

export interface ShortsProject {
  id: string;
  video_project_id: string;
  title: string;
  status: string;
  config: {
    target_platforms?: string[];
    duration_band_seconds?: number[];
    scoring_weights?: Record<string, number>;
    candidate_count?: number;
    caption_style?: string;
    created_from?: string;
  };
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface ShortsReadinessItem {
  id: string;
  label: string;
  status: string;
  detail: string;
  blocking: boolean;
}

export interface ShortsCandidate {
  id: string;
  title: string;
  status: string;
  score: number;
  scores: Record<string, number>;
  rationale: string[];
  claim_ids: string[];
  hook_concept: string;
  start_frame: number;
  end_frame: number;
  duration_seconds: number;
  chapter: string;
  boundary: string;
}

export interface ShortsHook {
  text: string;
  source: string;
  quote_verified: boolean;
}

export interface ShortsStoryBeat {
  key: string;
  text: string;
  sentence_indexes: number[];
  claim_ids: string[];
}

export interface ShortsNarrationUnit {
  text: string;
  source_sentence_index: number;
  beat: string;
  claim_ids: string[];
  source: string;
}

export interface ShortsStory {
  version: number;
  structure: { beats?: ShortsStoryBeat[] };
  hooks: ShortsHook[];
  selected_hook_id: string | null;
  narration_text: string;
  narration_sentences: ShortsNarrationUnit[];
  traceability: Record<string, unknown>;
  runtime_target_band: string;
  status: string;
}

export interface ShortsPlatformProfile {
  platform_key: string;
  name: string;
  spec: Record<string, unknown>;
  documentation_url: string;
  last_verified: string;
  spec_version: number;
  is_builtin: boolean;
  warnings: string[];
}

export interface ShortsPlatformCopy {
  platform_key: string;
  title: string;
  caption: string;
  hashtags: string[];
  cta: string;
  reuse_reason: string;
}

export interface ShortsValidationIssue {
  code: string;
  severity: "blocking" | "warning";
  detail: string;
  profile_key: string;
}

export interface ShortsStrategy {
  profiles: { platform_key: string; name: string; spec_version: number; documentation_url: string; last_verified: string }[];
  copies: ShortsPlatformCopy[];
  issues: ShortsValidationIssue[];
  blocking: number;
}

export interface ShortsAdaptation {
  strategy: string;
  reason: string;
  analysis: {
    kind: string;
    confidence: number;
    reasons: string[];
    focal_keyframes: { time_seconds: number; x_norm: number; y_norm: number }[];
    labels: { x_norm: number; y_norm: number; w_norm: number; h_norm: number }[];
    letterbox: string[];
  };
  crop_segments: [number, number, number, number][];
  focal_x_norm: number;
  focal_y_norm: number;
}

export interface ShortsCaption {
  id: string;
  start_frame: number;
  end_frame: number;
  text: string;
  source: string;
  order_index: number;
}

export interface ShortsRenderJob {
  id: string;
  status: string;
  progress: number;
  attempts: number;
  max_attempts: number;
  cancel_requested: boolean;
  error_code: string | null;
  error_message: string | null;
  config: { label?: string; mode?: string };
  requested_by: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface ShortsRenderOutcome {
  video_path: string;
  probe: {
    video: {
      codec: string;
      width: number;
      height: number;
      fps: number;
      duration_seconds: number;
    };
    audio: { codec: string; sample_rate?: number };
  };
  decode: Record<string, unknown>;
  package?: Record<string, unknown>;
  warnings: string[];
}

export interface ShortsPipelineResult {
  project_id: string;
  chosen_label: string | null;
  candidates: string[];
  qa: Record<string, ShortsQaResult>;
  renders: Record<string, ShortsRenderOutcome>;
}

export interface ShortsQaFinding {
  code: string;
  severity: string;
  category: string;
  message: string;
}

export interface ShortsQaResult {
  verdict: string;
  findings: ShortsQaFinding[];
  checks: Record<string, unknown>;
  blocking: number;
}

export interface ShortsQaReport {
  report: {
    id: string;
    status: string;
    score: number;
    summary: string;
    checks: Record<string, unknown>;
    reviewer_type: string;
    created_at: string;
  } | null;
  findings: ShortsQaFinding[];
}

export interface ShortsAsset {
  id: string;
  kind: string;
  content_type: string;
  validated: boolean;
  size_bytes: number;
  sha256: string;
}

export interface ShortsRun {
  id: string;
  status: string;
  config: Record<string, unknown>;
  weights: Record<string, number>;
  candidate_count: number;
  error: { code: string; message: string } | null;
  created_at: string;
  completed_at: string | null;
  nodes: string[];
  progress?: { done: number; total: number; stage: string };
  result: Omit<ShortsPipelineResult, "project_id"> | null;
}

export interface CompetitorSuggestion {
  channel_id: string;
  channel_url: string;
  name: string;
  handle: string | null;
  thumbnail_url: string | null;
  subscriber_count: number | null;
  matched_videos: number;
  sample_titles: string[];
}

export interface CompetitorSuggestionList {
  niche_slug: string;
  niche_label: string;
  query: string;
  configured: boolean;
  items: CompetitorSuggestion[];
  message: string | null;
}
