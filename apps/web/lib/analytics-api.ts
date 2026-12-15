import { ApiError } from "@/lib/api";

// ---------------------------------------------------------------------------
// Types mirroring /api/v1/analytics responses (Phase 10)
// ---------------------------------------------------------------------------

export type AnalyticsPlatform = "youtube" | "instagram" | "tiktok";

export const SNAPSHOT_WINDOWS = [
  "24h",
  "48h",
  "7d",
  "28d",
  "90d",
  "lifetime",
] as const;
export type SnapshotWindow = (typeof SNAPSHOT_WINDOWS)[number];

export const METRIC_CATEGORIES = [
  "observed",
  "estimate",
  "derived",
  "statistical",
  "ai_assessment",
  "unavailable",
] as const;
export type MetricCategory = (typeof METRIC_CATEGORIES)[number];

export interface MetricDefinition {
  metric_key: string;
  platform: string;
  category: MetricCategory;
  unit: string;
  display_name: string;
  description: string;
  source_url: string;
  last_verified: string | null;
  availability: "available" | "limited" | "unavailable" | "deprecated";
  reporting_delay_hours: number | null;
  derivation: string | null;
  notes: string | null;
}

export interface PlatformCapability {
  platform: string;
  capability_key: string;
  supported: boolean;
  detail: string;
  source_url: string;
  last_verified: string | null;
  constraints: Record<string, unknown>;
}

export interface PlatformsResponse {
  platforms: string[];
  metrics: MetricDefinition[];
  capabilities: PlatformCapability[];
  research_api_forbidden: boolean;
}

export interface ContentPerformance {
  platform: AnalyticsPlatform;
  content_ref: string;
  account_ref: string | null;
  window: string;
  views: number | null;
  engagement: number | null;
  engagement_rate: number | null;
  metrics: Record<string, number>;
  quality_warnings: unknown[];
  updated_at: string;
}

export interface Diagnostic {
  id: string;
  target_type: string;
  target_ref: string;
  platform: string;
  metric_key: string;
  observed_value: number;
  baseline_median: number | null;
  delta_pct: number | null;
  classification: string;
  confidence: number;
  hypotheses: Array<{
    title: string;
    detail: string;
    alternatives: string[];
    confidence: number;
    association_only: boolean;
    evidence?: unknown;
  }>;
  evidence: unknown[];
  agent_version: string;
  created_at: string;
}

export interface Baseline {
  id: string;
  scope: string;
  scope_value: string;
  platform: string;
  metric_key: string;
  window: string;
  sample_size: number;
  min_sample: number;
  min_sample_met: boolean;
  median: number | null;
  p25: number | null;
  p75: number | null;
  mean: number | null;
  stddev: number | null;
  age_window_hours: number;
  normalisation_version: string;
  computed_at: string;
}

export interface CreativeFeature {
  platform: string;
  content_ref: string;
  feature_key: string;
  feature_value: unknown;
  source: string;
  captured_at: string;
}

export interface CreativePattern {
  id: string;
  platform: string;
  pattern_key: string;
  feature_key: string;
  feature_value: unknown;
  direction: string;
  metric_key: string;
  delta_pct: number;
  sample_size: number;
  min_sample: number;
  min_sample_met: boolean;
  association_only: boolean;
  evidence: Record<string, unknown>;
  computed_at: string;
}

export interface Experiment {
  id: string;
  name: string;
  hypothesis: string;
  objective: string;
  platform: string | null;
  design: "controlled" | "observational";
  status: string;
  variant_a: Record<string, unknown>;
  variant_b: Record<string, unknown> | null;
  measurement_plan: Record<string, unknown>;
  approval_actor: string | null;
  approval_at: string | null;
  created_by: string;
  created_at: string;
  started_at: string | null;
  ended_at: string | null;
  notes: string | null;
  interpretation_constraints: {
    causal_claims_allowed: boolean;
    guarantees_allowed: boolean;
    requires_approval_to_start: boolean;
  };
  results?: Array<{
    metric_key: string;
    variant: string;
    value: number;
    sample_size: number;
    ci_low: number | null;
    ci_high: number | null;
    p_value: number | null;
    significant: boolean | null;
    method: string;
    notes: string | null;
  }>;
}

export interface Recommendation {
  id: string;
  objective: string;
  platform: string | null;
  recommendation: string;
  rationale: unknown[];
  risks: string;
  confidence: number;
  measurement_plan: Record<string, unknown>;
  status: string;
  source_agent: string;
  created_at: string;
  decided_at: string | null;
  decided_by: string | null;
  no_guarantee: boolean;
}

export interface Learning {
  id: string;
  learning_key: string;
  version: number;
  title: string;
  statement: string;
  lifecycle_state: string;
  evidence: unknown[];
  applies_to: number[];
  parent_id: string | null;
  superseded_by: string | null;
  created_at: string;
  updated_at: string;
  approvals?: Array<{
    action: string;
    actor: string;
    reason: string;
    version: number;
    payload: Record<string, unknown>;
    created_at: string;
  }>;
}

export interface FeedbackPatch {
  phase: number;
  target: string;
  learning_id: string;
  learning_key: string;
  version: number;
  proposal: { statement: string; title: string; evidence: unknown[] };
  requires_approval: boolean;
  reversible: boolean;
  revert_action: string;
  applied: boolean;
  note: string;
}

export interface AnalyticsReport {
  id: string;
  title: string;
  window: string;
  window_start: string | null;
  window_end: string | null;
  generated_at: string;
  generated_by: string;
  section_count: number;
  section_keys: string[];
  provenance: Record<string, unknown>;
  sections?: Array<{ key: string; title: string; body: Record<string, unknown> }>;
  sections_valid?: boolean;
}

export interface AlertConfig {
  id: string;
  name: string;
  metric_key: string;
  platform: string | null;
  account_ref: string | null;
  direction: string;
  threshold: number;
  window: string;
  cooldown_minutes: number;
  enabled: boolean;
  last_fired_at: string | null;
  created_at: string;
}

export interface AlertHistoryItem {
  id: string;
  config_id: string;
  fired_at: string;
  value: number | null;
  message: string;
  resolved_at: string | null;
}

export interface Digest {
  generated_at: string;
  window_hours: number;
  enabled_configs: number;
  alerts: Array<{
    history_id: string;
    config_name: string | null;
    metric_key: string | null;
    value: number | null;
    message: string;
    fired_at: string;
    resolved: boolean;
  }>;
  note: string;
}

export interface SyncRun {
  id: string;
  platform: string;
  account_ref: string | null;
  status: string;
  trigger: string;
  window_start: string | null;
  window_end: string | null;
  started_at: string;
  finished_at: string | null;
  items_collected: number;
  items_normalised: number;
  items_skipped: number;
  warnings: unknown[];
  error_summary: string | null;
}

export interface RetentionMapping {
  status: string;
  reason?: string;
  platform: string;
  content_ref: string;
  curve_points?: number;
  scenes: Array<{
    scene_id: string;
    scene_key: string;
    order_index: number;
    title: string;
    duration_seconds: number;
    ratio_start: number;
    ratio_end: number;
    point_count?: number;
    avg_watch_ratio: number | null;
    avg_relative_performance: number | null;
    drop_within_scene_pct: number | null;
    narration: Array<{ block_id: string; block_key: string; excerpt: string }>;
  }>;
  biggest_drop_scene_id?: string | null;
  biggest_drop_pct?: number | null;
  note?: string;
}

export interface QualityItem {
  id: string;
  scope_type: string;
  scope_ref: string;
  issue_type: string;
  severity: string;
  detail: string;
  raised_at: string;
  resolved_at: string | null;
}

export interface AnalyticsAccount {
  id: string;
  platform: string;
  display_name: string;
  status: string;
  connected: boolean;
}

// ---------------------------------------------------------------------------
// Request plumbing (mirrors publishing-api: backend proxy + envelope)
// ---------------------------------------------------------------------------

function makeKey(): string {
  return (
    globalThis.crypto?.randomUUID?.() ??
    `${Date.now()}-${Math.random().toString(36).slice(2)}`
  );
}

async function analyticsRequest<T>(
  path: string,
  init?: RequestInit,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/backend/api/v1/analytics${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...(init?.method && init.method !== "GET"
          ? { "Idempotency-Key": makeKey() }
          : {}),
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiError("The studio could not reach the analytics API.", 0, {});
  }
  if (response.headers.get("content-type")?.includes("application/json")) {
    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      payload = {};
    }
    const parsed = (payload && typeof payload === "object" ? payload : {}) as {
      data?: T;
      error?: { message?: string; code?: string };
      detail?: string;
    };
    if (!response.ok || parsed.error) {
      throw new ApiError(
        parsed.error?.message ??
          parsed.detail ??
          "The analytics request could not be completed.",
        response.status,
        parsed,
      );
    }
    return parsed.data as T;
  }
  if (!response.ok) {
    throw new ApiError(
      "The analytics request could not be completed.",
      response.status,
      {},
    );
  }
  return undefined as T;
}

function jsonInit(method: string, body?: unknown): RequestInit {
  return {
    method,
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  };
}

function qs(params: Record<string, string | number | undefined>): string {
  const entries = Object.entries(params).filter(
    ([, v]) => v !== undefined && v !== "",
  );
  if (!entries.length) return "";
  return `?${entries
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
    .join("&")}`;
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

export const analyticsApi = {
  platforms: () => analyticsRequest<PlatformsResponse>("/platforms"),

  accounts: () =>
    analyticsRequest<{ items: AnalyticsAccount[] }>("/accounts"),

  syncRun: (input: {
    platform: AnalyticsPlatform;
    account_ref?: string;
    backfill?: boolean;
  }) =>
    analyticsRequest<SyncRun>(
      "/sync/run",
      jsonInit("POST", input),
    ),

  syncRuns: (platform?: string) =>
    analyticsRequest<{ items: SyncRun[] }>(
      `/sync/runs${qs({ platform })}`,
    ),

  content: (params: { window?: string; platform?: string; sort?: string } = {}) =>
    analyticsRequest<{ items: ContentPerformance[] }>(
      `/content${qs({ window: params.window ?? "7d", platform: params.platform, sort: params.sort })}`,
    ),

  contentDetail: (platform: string, contentRef: string) =>
    analyticsRequest<{
      performance: ContentPerformance | null;
      features: CreativeFeature[];
      diagnostics: Diagnostic[];
    }>(`/content/${platform}/${encodeURIComponent(contentRef)}`),

  retention: (platform: string, contentRef: string) =>
    analyticsRequest<RetentionMapping>(
      `/content/${platform}/${encodeURIComponent(contentRef)}/retention`,
    ),

  diagnose: (
    platform: string,
    contentRef: string,
    metricKeys: string[],
  ) =>
    analyticsRequest<{ items: Diagnostic[] }>(
      `/content/${platform}/${encodeURIComponent(contentRef)}/diagnose`,
      jsonInit("POST", { metric_keys: metricKeys }),
    ),

  diagnostics: (params: { platform?: string; target_ref?: string } = {}) =>
    analyticsRequest<{ items: Diagnostic[] }>(
      `/diagnostics${qs(params)}`,
    ),

  baselines: (params: { platform?: string; metric_key?: string } = {}) =>
    analyticsRequest<{ items: Baseline[] }>(`/baselines${qs(params)}`),

  recomputeBaselines: (platform: AnalyticsPlatform) =>
    analyticsRequest<{ items: Baseline[] }>(
      "/baselines/recompute",
      jsonInit("POST", { platform }),
    ),

  creativeFeatures: (params: { platform?: string; content_ref?: string } = {}) =>
    analyticsRequest<{ items: CreativeFeature[] }>(
      `/creative/features${qs(params)}`,
    ),

  creativePatterns: (params: { platform?: string; metric_key?: string } = {}) =>
    analyticsRequest<{
      items: CreativePattern[];
      causality_note: string;
    }>(`/creative/patterns${qs(params)}`),

  computePatterns: (platform: AnalyticsPlatform, metricKey: string) =>
    analyticsRequest<{ items: CreativePattern[] }>(
      "/creative/patterns/compute",
      jsonInit("POST", { platform, metric_key: metricKey }),
    ),

  captureFeatures: (platform: AnalyticsPlatform) =>
    analyticsRequest<{ captured: number; contents: number }>(
      "/creative/capture",
      jsonInit("POST", { platform }),
    ),

  experiments: (params: { status?: string; platform?: string } = {}) =>
    analyticsRequest<{ items: Experiment[] }>(`/experiments${qs(params)}`),

  experiment: (id: string) =>
    analyticsRequest<Experiment>(`/experiments/${id}`),

  createExperiment: (input: {
    name: string;
    hypothesis: string;
    objective?: string;
    design?: "controlled" | "observational";
    platform?: string;
  }) =>
    analyticsRequest<Experiment>(
      "/experiments",
      jsonInit("POST", input),
    ),

  experimentAction: (
    id: string,
    action:
      | "submit"
      | "approve"
      | "reject"
      | "start"
      | "pause"
      | "complete",
    body: Record<string, unknown> = {},
  ) =>
    analyticsRequest<Experiment>(
      `/experiments/${id}/${action}`,
      jsonInit("POST", body),
    ),

  evaluateExperiment: (
    id: string,
    input: {
      metric_key: string;
      values_a: number[];
      values_b: number[];
      proportion?: boolean;
    },
  ) =>
    analyticsRequest<{ items: Array<Record<string, unknown>> }>(
      `/experiments/${id}/evaluate`,
      jsonInit("POST", input),
    ),

  recommendations: (params: { status?: string } = {}) =>
    analyticsRequest<{ items: Recommendation[] }>(
      `/strategy/recommendations${qs(params)}`,
    ),

  generateRecommendations: (objective?: string) =>
    analyticsRequest<{ items: Recommendation[] }>(
      "/strategy/generate",
      jsonInit("POST", objective ? { objective } : {}),
    ),

  decideRecommendation: (
    id: string,
    action: "accepted" | "rejected",
    actor: string,
  ) =>
    analyticsRequest<Recommendation>(
      `/strategy/recommendations/${id}/decide`,
      jsonInit("POST", { action, actor }),
    ),

  learnings: (params: { state?: string } = {}) =>
    analyticsRequest<{
      items: Learning[];
      lifecycle_states: string[];
    }>(`/learning${qs(params)}`),

  learning: (id: string) =>
    analyticsRequest<Learning>(`/learning/${id}`),

  proposeLearning: (input: {
    learning_key: string;
    title: string;
    statement: string;
    evidence?: unknown[];
    applies_to?: number[];
  }) =>
    analyticsRequest<Learning>(
      "/learning/propose",
      jsonInit("POST", input),
    ),

  learningAction: (
    id: string,
    action: string,
    reason = "",
    actor?: string,
  ) =>
    analyticsRequest<Learning>(
      `/learning/${id}/act`,
      jsonInit("POST", { action, reason, ...(actor ? { actor } : {}) }),
    ),

  learningFeedback: (phase: number) =>
    analyticsRequest<{ items: FeedbackPatch[][] }>(
      `/learning/feedback/${phase}`,
    ).then((r) => ({ items: r.items as unknown as FeedbackPatch[] })),

  patchDecision: (
    id: string,
    phase: number,
    applied: boolean,
    actor: string,
    reason = "",
  ) =>
    analyticsRequest<{ learning_id: string; action: string }>(
      `/learning/${id}/patch-decision`,
      jsonInit("POST", { phase, applied, actor, reason }),
    ),

  generateReport: (window: string) =>
    analyticsRequest<AnalyticsReport>(
      "/reports/generate",
      jsonInit("POST", { window }),
    ),

  reports: () =>
    analyticsRequest<{ items: AnalyticsReport[] }>("/reports"),

  report: (id: string) =>
    analyticsRequest<AnalyticsReport>(`/reports/${id}`),

  alertConfigs: () =>
    analyticsRequest<{ items: AlertConfig[] }>("/alerts/configs"),

  createAlertConfig: (input: {
    name: string;
    metric_key: string;
    threshold: number;
    direction?: "above" | "below";
    platform?: string;
    window?: string;
  }) =>
    analyticsRequest<AlertConfig>(
      "/alerts/configs",
      jsonInit("POST", input),
    ),

  setAlertEnabled: (id: string, enabled: boolean) =>
    analyticsRequest<AlertConfig>(
      `/alerts/configs/${id}/enabled`,
      jsonInit("POST", { enabled }),
    ),

  alertHistory: () =>
    analyticsRequest<{ items: AlertHistoryItem[] }>("/alerts/history"),

  evaluateAlerts: () =>
    analyticsRequest<{ fired: string[]; count: number }>(
      "/alerts/evaluate",
      jsonInit("POST", {}),
    ),

  alertDigest: (hours = 24) =>
    analyticsRequest<Digest>(`/alerts/digest${qs({ hours })}`),

  quality: () =>
    analyticsRequest<{ items: QualityItem[]; note: string }>(
      "/quality",
    ),

  observations: (params: { platform?: string; content_ref?: string } = {}) =>
    analyticsRequest<{
      items: Array<{
        platform: string;
        content_ref: string;
        metric_key: string;
        value: number;
        quality: string;
        warnings: unknown[];
        comparability_group: string | null;
        normalisation_version: string;
      }>;
    }>(`/observations${qs(params)}`),
};

// ---------------------------------------------------------------------------
// Display helpers (honest states — no fabricated numbers)
// ---------------------------------------------------------------------------

export function availabilityTone(
  availability: string,
): "ok" | "warn" | "bad" | "neutral" {
  if (availability === "available") return "ok";
  if (availability === "limited") return "warn";
  if (availability === "deprecated" || availability === "unavailable")
    return "bad";
  return "neutral";
}

export function classificationTone(
  classification: string,
): "ok" | "warn" | "bad" | "neutral" {
  if (classification.includes("well_below") || classification.includes("below"))
    return "bad";
  if (classification.includes("well_above") || classification.includes("above"))
    return "ok";
  if (classification === "insufficient_data") return "neutral";
  return "neutral";
}

export function formatMetric(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  if (Number.isInteger(value)) return value.toLocaleString("en-US");
  return value.toFixed(2);
}

export function formatPct(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return `${value >= 0 ? "+" : ""}${value.toFixed(1)}%`;
}

export const LEARNING_STATES = [
  "draft",
  "proposed",
  "under_review",
  "approved",
  "active",
  "superseded",
  "deprecated",
  "reversed",
] as const;
