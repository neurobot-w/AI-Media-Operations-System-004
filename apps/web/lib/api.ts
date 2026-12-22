import type {
  ActivityResponse,
  ApiErrorPayload,
  Competitor,
  CompetitorAnalysis,
  CompetitorList,
  CompetitorSuggestionList,
  CompetitorVideosPage,
  ConnectorStatusResponse,
  DashboardPipeline,
  DiscoveryRun,
  DiscoveryRunDetail,
  DiscoveryRunList,
  DiscoveryRunRequest,
  IntelligenceSource,
  NicheConfiguration,
  NichePresetList,
  NicheConfigurationUpdate,
  OpportunityDetail,
  OpportunityList,
  Proposal,
  ProposalList,
  ProviderName,
  ProviderTestResult,
  ProvidersResponse,
  ResearchActionResult,
  ResearchClaim,
  ResearchClaimCreate,
  ResearchClaimUpdate,
  ResearchConnectorStatusResponse,
  ResearchDossierDetail,
  ResearchDossierList,
  ResearchDossier,
  ResearchExport,
  ResearchReviewRequest,
  ResearchSourceCreate,
  ResearchSourceRecord,
  ResearchSourceUpdate,
  Schedule,
  ScriptActionResult,
  ScriptExport,
  ScriptNarrativeRevision,
  ScriptProject,
  ScriptProjectCreate,
  ScriptProjectDetail,
  ScriptProjectList,
  ScriptResearchRequest,
  ScriptResearchRequestCreate,
  ScriptResearchResolution,
  ScriptRevision,
  ScriptVersion,
  ScoringConfiguration,
  SourceList,
  SystemOverview,
  TaxonomyCategory,
  TaxonomyCategoryInput,
  TaxonomyList,
  TrendList,
  UsageSummary,
} from "@/lib/types";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly statusCode: number,
    readonly payload: ApiErrorPayload,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/backend${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiError("The dashboard could not reach its backend proxy.", 0, {});
  }

  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    payload = {};
  }
  if (!response.ok) {
    const parsed = (payload && typeof payload === "object" ? payload : {}) as ApiErrorPayload;
    const detailMessage = typeof parsed.detail === "string" ? parsed.detail : parsed.detail?.message;
    const message = parsed.error?.message ?? detailMessage ?? parsed.error_message ?? parsed.message ?? "The backend request could not be completed.";
    throw new ApiError(message, response.status, parsed);
  }
  return payload as T;
}

export function getOverview(): Promise<SystemOverview> {
  return request<SystemOverview>("/api/v1/system/overview");
}

export function getProviders(): Promise<ProvidersResponse> {
  return request<ProvidersResponse>("/api/v1/providers");
}

export function getActivity(): Promise<ActivityResponse> {
  return request<ActivityResponse>("/api/v1/system/activity?limit=12");
}

export function getDashboardPipeline(): Promise<DashboardPipeline> {
  return request<DashboardPipeline>("/api/v1/system/dashboard");
}

function createIdempotencyKey(): string {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export function testProvider(provider: ProviderName): Promise<ProviderTestResult> {
  return request<ProviderTestResult>(`/api/v1/providers/test/${provider}`, {
    method: "POST",
    headers: { "Idempotency-Key": createIdempotencyKey() },
  });
}

type QueryValue = string | number | boolean | null | undefined;

function queryString(values: Record<string, QueryValue>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value !== null && value !== undefined && value !== "") query.set(key, String(value));
  }
  const encoded = query.toString();
  return encoded ? `?${encoded}` : "";
}

function mutate<T>(
  path: string,
  method: "POST" | "PUT" | "PATCH" | "DELETE",
  body?: unknown,
): Promise<T> {
  return request<T>(path, {
    method,
    headers: { "Idempotency-Key": createIdempotencyKey() },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
}

export function getIntelligenceStatus(): Promise<ConnectorStatusResponse> {
  return request("/api/v1/intelligence/status");
}

export function getUsageSummary(days = 30): Promise<UsageSummary> {
  return request(`/api/v1/intelligence/usage${queryString({ days })}`);
}

export function getTaxonomy(): Promise<TaxonomyList> {
  return request("/api/v1/intelligence/taxonomy");
}

export function createTaxonomyCategory(payload: TaxonomyCategoryInput): Promise<TaxonomyCategory> {
  return mutate("/api/v1/intelligence/taxonomy", "POST", payload);
}

export function updateTaxonomyCategory(
  slug: string,
  payload: TaxonomyCategoryInput,
): Promise<TaxonomyCategory> {
  return mutate(`/api/v1/intelligence/taxonomy/${encodeURIComponent(slug)}`, "PUT", payload);
}

export function deleteTaxonomyCategory(slug: string): Promise<void> {
  return mutate(`/api/v1/intelligence/taxonomy/${encodeURIComponent(slug)}`, "DELETE");
}

export function getNicheConfiguration(): Promise<NicheConfiguration> {
  return request("/api/v1/intelligence/niche");
}

export function getNichePresets(): Promise<NichePresetList> {
  return request("/api/v1/intelligence/niche/presets");
}

export function switchNiche(payload: {
  preset_slug?: string;
  custom_label?: string;
}): Promise<NicheConfiguration> {
  return mutate("/api/v1/intelligence/niche/switch", "POST", payload);
}

export function updateNicheConfiguration(
  payload: NicheConfigurationUpdate,
): Promise<NicheConfiguration> {
  return mutate("/api/v1/intelligence/niche", "PUT", payload);
}

export function getScoringConfiguration(): Promise<ScoringConfiguration> {
  return request("/api/v1/intelligence/scoring");
}

export function updateScoringConfiguration(payload: {
  weights: Record<string, number>;
  min_data_completeness: number;
}): Promise<ScoringConfiguration> {
  return mutate("/api/v1/intelligence/scoring", "PUT", payload);
}

export function getSchedules(): Promise<Schedule[]> {
  return request("/api/v1/intelligence/schedules");
}

export function updateSchedule(
  scheduleType: string,
  payload: Pick<Schedule, "enabled" | "paused" | "interval_seconds" | "config">,
): Promise<Schedule> {
  return mutate(
    `/api/v1/intelligence/schedules/${encodeURIComponent(scheduleType)}`,
    "PUT",
    payload,
  );
}

export function listSources(options: {
  limit?: number;
  offset?: number;
  manualOnly?: boolean;
} = {}): Promise<SourceList> {
  return request(
    `/api/v1/intelligence/sources${queryString({
      limit: options.limit ?? 50,
      offset: options.offset ?? 0,
      manual_only: options.manualOnly,
    })}`,
  );
}

export function createManualLead(payload: import("@/lib/types").ManualTopicInput): Promise<IntelligenceSource> {
  return mutate("/api/v1/intelligence/sources/leads", "POST", payload);
}

export function listOpportunities(options: {
  limit?: number;
  offset?: number;
  categorySlug?: string;
  rankingEligibleOnly?: boolean;
  runId?: string;
  origin?: "queued" | "discovered";
} = {}): Promise<OpportunityList> {
  return request(
    `/api/v1/intelligence/opportunities${queryString({
      limit: options.limit ?? 50,
      offset: options.offset ?? 0,
      category_slug: options.categorySlug,
      ranking_eligible_only: options.rankingEligibleOnly,
      run_id: options.runId,
      origin: options.origin,
    })}`,
  );
}

/** Approve or reject an opportunity from the radar. Approval makes it ready for research. */
export function decideOpportunity(candidateId: string, decision: "approved" | "rejected"): Promise<Proposal> {
  return mutate(`/api/v1/intelligence/opportunities/${encodeURIComponent(candidateId)}/decision`, "POST", { decision });
}

export function getOpportunity(candidateId: string): Promise<OpportunityDetail> {
  return request(`/api/v1/intelligence/opportunities/${encodeURIComponent(candidateId)}`);
}

export function listSocialTrends(query?: string): Promise<import("@/lib/types").SocialTrendList> {
  return request(`/api/v1/intelligence/trends/social${queryString({ query: query || undefined })}`);
}

export function listTrends(options: {
  limit?: number;
  offset?: number;
  categorySlug?: string;
} = {}): Promise<TrendList> {
  return request(
    `/api/v1/intelligence/trends${queryString({
      limit: options.limit ?? 50,
      offset: options.offset ?? 0,
      category_slug: options.categorySlug,
    })}`,
  );
}

export function enqueueDiscovery(payload: DiscoveryRunRequest): Promise<DiscoveryRun> {
  return mutate("/api/v1/intelligence/discovery/runs", "POST", payload);
}

export function refreshDiscovery(options: { force?: boolean } = {}): Promise<DiscoveryRun> {
  return mutate(
    `/api/v1/intelligence/discovery/refresh${queryString({ force: options.force ?? true })}`,
    "POST",
  );
}

export function listDiscoveryRuns(options: { limit?: number; offset?: number } = {}): Promise<DiscoveryRunList> {
  return request(
    `/api/v1/intelligence/discovery/runs${queryString({
      limit: options.limit ?? 50,
      offset: options.offset ?? 0,
    })}`,
  );
}

export function getDiscoveryRun(runId: string): Promise<DiscoveryRunDetail> {
  return request(`/api/v1/intelligence/discovery/runs/${encodeURIComponent(runId)}`);
}

export function cancelDiscoveryRun(runId: string): Promise<DiscoveryRun> {
  return mutate(`/api/v1/intelligence/discovery/runs/${encodeURIComponent(runId)}/cancel`, "POST");
}

export function listCompetitors(options: { limit?: number; offset?: number } = {}): Promise<CompetitorList> {
  return request(
    `/api/v1/intelligence/competitors${queryString({
      limit: options.limit ?? 50,
      offset: options.offset ?? 0,
    })}`,
  );
}

export function createCompetitor(payload: {
  channel_url: string;
  name?: string;
  category?: string;
  category_slugs?: string[];
  priority?: boolean;
}): Promise<Competitor> {
  return mutate("/api/v1/intelligence/competitors", "POST", payload);
}

export function deleteCompetitor(competitorId: string): Promise<void> {
  return mutate(`/api/v1/intelligence/competitors/${encodeURIComponent(competitorId)}`, "DELETE");
}

export function suggestCompetitors(): Promise<CompetitorSuggestionList> {
  return request("/api/v1/intelligence/competitors/suggestions");
}

export function refreshCompetitor(competitorId: string): Promise<Competitor> {
  return mutate(
    `/api/v1/intelligence/competitors/${encodeURIComponent(competitorId)}/refresh`,
    "POST",
  );
}

export function listCompetitorVideos(
  competitorId: string,
  options: { limit?: number; offset?: number } = {},
): Promise<CompetitorVideosPage> {
  return request(
    `/api/v1/intelligence/competitors/${encodeURIComponent(competitorId)}/videos${queryString({
      limit: options.limit ?? 30,
      offset: options.offset ?? 0,
    })}`,
  );
}

export function getCompetitorAnalysis(competitorId: string): Promise<CompetitorAnalysis> {
  return request(`/api/v1/intelligence/competitors/${encodeURIComponent(competitorId)}/analysis`);
}

export function listProposals(options: {
  limit?: number;
  offset?: number;
  status?: string;
} = {}): Promise<ProposalList> {
  return request(
    `/api/v1/intelligence/proposals${queryString({
      limit: options.limit ?? 50,
      offset: options.offset ?? 0,
      status: options.status,
    })}`,
  );
}

export function generateProposals(payload: {
  candidate_id?: string | null;
  limit?: number;
} = {}): Promise<ProposalList> {
  return mutate("/api/v1/intelligence/proposals/generate", "POST", payload);
}

export function updateProposal(
  proposalId: string,
  payload: { status?: string | null; notes?: string | null; revised_angle?: string | null },
): Promise<Proposal> {
  return mutate(`/api/v1/intelligence/proposals/${encodeURIComponent(proposalId)}`, "PATCH", payload);
}

export function getResearchConnectorStatus(): Promise<ResearchConnectorStatusResponse> {
  return request("/api/v1/research/connectors");
}

export function listResearchDossiers(options: {
  limit?: number;
  offset?: number;
  status?: string;
} = {}): Promise<ResearchDossierList> {
  return request(
    `/api/v1/research/dossiers${queryString({
      limit: options.limit ?? 50,
      offset: options.offset ?? 0,
      status: options.status,
    })}`,
  );
}

export function createResearchDossier(payload: {
  proposal_id: string;
  connectors?: string[];
  allow_model_processing: boolean;
}): Promise<ResearchDossier> {
  return mutate("/api/v1/research/dossiers", "POST", payload);
}

export function getResearchDossier(dossierId: string): Promise<ResearchDossierDetail> {
  return request(`/api/v1/research/dossiers/${encodeURIComponent(dossierId)}`);
}

export function pauseResearchDossier(dossierId: string): Promise<ResearchActionResult> {
  return mutate(`/api/v1/research/dossiers/${encodeURIComponent(dossierId)}/pause`, "POST");
}

export function resumeResearchDossier(dossierId: string): Promise<ResearchActionResult> {
  return mutate(`/api/v1/research/dossiers/${encodeURIComponent(dossierId)}/resume`, "POST");
}

export function deepenResearchDossier(dossierId: string): Promise<ResearchActionResult> {
  return mutate(`/api/v1/research/dossiers/${encodeURIComponent(dossierId)}/deepen`, "POST");
}

export function retryResearchDossier(dossierId: string): Promise<ResearchActionResult> {
  return mutate(`/api/v1/research/dossiers/${encodeURIComponent(dossierId)}/retry`, "POST");
}

export function cancelResearchDossier(dossierId: string): Promise<ResearchActionResult> {
  return mutate(`/api/v1/research/dossiers/${encodeURIComponent(dossierId)}/cancel`, "POST");
}

export function addResearchSource(
  dossierId: string,
  payload: ResearchSourceCreate,
): Promise<ResearchSourceRecord> {
  return mutate(
    `/api/v1/research/dossiers/${encodeURIComponent(dossierId)}/sources`,
    "POST",
    payload,
  );
}

export function updateResearchSource(
  dossierId: string,
  sourceId: string,
  payload: ResearchSourceUpdate,
): Promise<ResearchSourceRecord> {
  return mutate(
    `/api/v1/research/dossiers/${encodeURIComponent(dossierId)}/sources/${encodeURIComponent(sourceId)}`,
    "PATCH",
    payload,
  );
}

export function addResearchClaim(
  dossierId: string,
  payload: ResearchClaimCreate,
): Promise<ResearchClaim> {
  return mutate(`/api/v1/research/dossiers/${encodeURIComponent(dossierId)}/claims`, "POST", payload);
}

export function updateResearchClaim(
  dossierId: string,
  claimId: string,
  payload: ResearchClaimUpdate,
): Promise<ResearchClaim> {
  return mutate(
    `/api/v1/research/dossiers/${encodeURIComponent(dossierId)}/claims/${encodeURIComponent(claimId)}`,
    "PATCH",
    payload,
  );
}

export function reviewResearchDossier(
  dossierId: string,
  payload: ResearchReviewRequest,
): Promise<ResearchActionResult> {
  return mutate(
    `/api/v1/research/dossiers/${encodeURIComponent(dossierId)}/review`,
    "POST",
    payload,
  );
}

export function exportResearchDossier(dossierId: string): Promise<ResearchExport> {
  return request(`/api/v1/research/dossiers/${encodeURIComponent(dossierId)}/export`);
}

export function listScriptProjects(options: {
  limit?: number;
  offset?: number;
  status?: string;
} = {}): Promise<ScriptProjectList> {
  return request(
    `/api/v1/scripts/projects${queryString({
      limit: options.limit ?? 50,
      offset: options.offset ?? 0,
      status: options.status,
    })}`,
  );
}

export function createScriptProject(payload: ScriptProjectCreate): Promise<ScriptProject> {
  return mutate("/api/v1/scripts/projects", "POST", payload);
}

/** Hand in a script written elsewhere; it is reviewed and approved like a generated one. */
export function importScript(payload: {
  proposal_id: string;
  research_dossier_id: string;
  title?: string;
  script_text?: string;
  filename?: string;
  file_base64?: string;
  allow_model_processing: boolean;
}): Promise<ScriptActionResult> {
  return mutate("/api/v1/scripts/projects/import", "POST", payload);
}

export function getScriptProject(projectId: string): Promise<ScriptProjectDetail> {
  return request(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}`);
}

export function startScriptProject(projectId: string): Promise<ScriptActionResult> {
  return mutate(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/start`, "POST");
}

export function approveNarrative(projectId: string, note: string): Promise<ScriptActionResult> {
  return mutate(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/narrative/approve`, "POST", { note });
}

export function reviseNarrative(
  projectId: string,
  payload: ScriptNarrativeRevision,
): Promise<ScriptActionResult> {
  return mutate(
    `/api/v1/scripts/projects/${encodeURIComponent(projectId)}/narrative/revise`,
    "POST",
    payload,
  );
}

export function listScriptVersions(projectId: string): Promise<ScriptVersion[]> {
  return request(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/versions`);
}

export function getScriptVersion(versionId: string): Promise<ScriptVersion> {
  return request(`/api/v1/scripts/versions/${encodeURIComponent(versionId)}`);
}

export function reviseScript(
  projectId: string,
  payload: ScriptRevision,
): Promise<ScriptActionResult> {
  return mutate(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/revise`, "POST", payload);
}

export function getScriptScenes(projectId: string): Promise<Record<string, unknown>> {
  return request(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/scenes`);
}

export function getScriptIntegrity(projectId: string): Promise<Record<string, unknown>> {
  return request(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/integrity`);
}

export function listScriptResearchRequests(projectId: string): Promise<ScriptResearchRequest[]> {
  return request(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/research-requests`);
}

export function createScriptResearchRequest(
  projectId: string,
  payload: ScriptResearchRequestCreate,
): Promise<ScriptResearchRequest> {
  return mutate(
    `/api/v1/scripts/projects/${encodeURIComponent(projectId)}/research-requests`,
    "POST",
    payload,
  );
}

export function resolveScriptResearchRequest(
  projectId: string,
  requestId: string,
  payload: ScriptResearchResolution,
): Promise<ScriptActionResult> {
  return mutate(
    `/api/v1/scripts/projects/${encodeURIComponent(projectId)}/research-requests/${encodeURIComponent(requestId)}/resolve`,
    "POST",
    payload,
  );
}

export function pauseScriptProject(projectId: string): Promise<ScriptActionResult> {
  return mutate(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/pause`, "POST");
}

export function resumeScriptProject(projectId: string): Promise<ScriptActionResult> {
  return mutate(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/resume`, "POST");
}

export function retryScriptProject(projectId: string): Promise<ScriptActionResult> {
  return mutate(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/retry`, "POST");
}

export function cancelScriptProject(projectId: string): Promise<ScriptActionResult> {
  return mutate(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/cancel`, "POST");
}

export function approveScriptProject(projectId: string, note: string, overrideReason = ""): Promise<ScriptActionResult> {
  // An override is sent only with a written reason: the editorial engine did not approve the script.
  const body = overrideReason ? { note, override: true, override_reason: overrideReason } : { note };
  return mutate(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/approve`, "POST", body);
}

export function requestScriptChanges(projectId: string, note: string): Promise<ScriptActionResult> {
  return mutate(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/request-changes`, "POST", { note });
}

export function rejectScriptProject(projectId: string, note: string): Promise<ScriptActionResult> {
  return mutate(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/reject`, "POST", { note });
}

export function exportScriptProject(projectId: string): Promise<ScriptExport> {
  return request(`/api/v1/scripts/projects/${encodeURIComponent(projectId)}/export`);
}
