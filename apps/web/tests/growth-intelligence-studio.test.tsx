import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import GrowthIntelligenceStudio from "@/components/growth-intelligence-studio";
import IntelligenceConsole from "@/components/intelligence-console";
import type {
  AnalyticsReport,
  Baseline,
  ContentPerformance,
  CreativePattern,
  Diagnostic,
  Experiment,
  Learning,
  Recommendation,
} from "@/lib/analytics-api";

function response(data: unknown, status = 200): Response {
  return new Response(JSON.stringify({ data }), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const metric = {
  metric_key: "yt_views",
  platform: "youtube",
  category: "observed",
  unit: "count",
  display_name: "Views",
  description: "Video plays",
  source_url: "https://developers.google.com/youtube/analytics/metrics",
  last_verified: "2026-12-11",
  availability: "available",
  reporting_delay_hours: 48,
  derivation: null,
  notes: null,
};

const unavailableMetric = {
  ...metric,
  metric_key: "ig_retention_curve",
  platform: "instagram",
  display_name: "Retention curve",
  availability: "unavailable",
  source_url: "https://developers.facebook.com/docs/instagram-platform/insights/",
};

const platformsPayload = {
  platforms: ["youtube", "instagram", "tiktok"],
  metrics: [metric, unavailableMetric],
  capabilities: [
    {
      platform: "tiktok",
      capability_key: "research_api",
      supported: false,
      detail: "FORBIDDEN by NEURO policy",
      source_url: "https://developers.tiktok.com/docs/en/research-api-overview",
      last_verified: "2026-12-11",
      constraints: { policy: "forbidden" },
    },
    {
      platform: "youtube",
      capability_key: "audience_retention_report",
      supported: true,
      detail: "single-video retention report",
      source_url: "https://developers.google.com/youtube/analytics/channel_reports",
      last_verified: "2026-12-11",
      constraints: {},
    },
  ],
  research_api_forbidden: true,
};

const contentRows: ContentPerformance[] = [
  {
    platform: "youtube",
    content_ref: "yt-long-1",
    account_ref: "channel-1",
    window: "7d",
    views: 400,
    engagement: 52,
    engagement_rate: 13,
    metrics: { yt_views: 400 },
    quality_warnings: [],
    updated_at: "2026-12-11T00:00:00Z",
  },
  {
    platform: "instagram",
    content_ref: "ig-reel-1",
    account_ref: null,
    window: "7d",
    views: 700,
    engagement: 127,
    engagement_rate: 18.1,
    metrics: { ig_views: 700 },
    quality_warnings: [{ metric: "ig_reach", state: "estimate" }],
    updated_at: "2026-12-11T00:00:00Z",
  },
  {
    platform: "tiktok",
    content_ref: "tt-video-1",
    account_ref: null,
    window: "7d",
    views: 1500,
    engagement: 295,
    engagement_rate: null,
    metrics: { tt_views: 1500 },
    quality_warnings: [],
    updated_at: "2026-12-11T00:00:00Z",
  },
];

const diagnostics: Diagnostic[] = [
  {
    id: "diag-1",
    target_type: "content",
    target_ref: "yt-long-1",
    platform: "youtube",
    metric_key: "yt_views",
    observed_value: 400,
    baseline_median: 900,
    delta_pct: -55.6,
    classification: "well_below_baseline",
    confidence: 0.72,
    hypotheses: [
      {
        title: "Packaging underperformed the channel norm",
        detail: "Views are below the platform median (n=3).",
        alternatives: ["Publish-time audience availability differed"],
        confidence: 0.72,
        association_only: true,
      },
    ],
    evidence: [{ observed: 400, baseline_median: 900 }],
    agent_version: "1.0.0",
    created_at: "2026-12-11T00:00:00Z",
  },
];

const baselines: Baseline[] = [
  {
    id: "base-1",
    scope: "platform",
    scope_value: "",
    platform: "youtube",
    metric_key: "yt_views",
    window: "7d",
    sample_size: 2,
    min_sample: 5,
    min_sample_met: false,
    median: null,
    p25: null,
    p75: null,
    mean: null,
    stddev: null,
    age_window_hours: 48,
    normalisation_version: "1.0.0",
    computed_at: "2026-12-11T00:00:00Z",
  },
];

const patterns: CreativePattern[] = [
  {
    id: "pat-1",
    platform: "youtube",
    pattern_key: "has_question_in_title=True|views",
    feature_key: "has_question_in_title",
    feature_value: true,
    direction: "above",
    metric_key: "views",
    delta_pct: 22.4,
    sample_size: 4,
    min_sample: 5,
    min_sample_met: false,
    association_only: true,
    evidence: { note: "Association only — differing medians do not establish causation." },
    computed_at: "2026-12-11T00:00:00Z",
  },
];

const experiments: Experiment[] = [
  {
    id: "exp-1",
    name: "Packaging test",
    hypothesis: "B lifts views",
    objective: "packaging",
    platform: "youtube",
    design: "observational",
    status: "awaiting_approval",
    variant_a: { title: "question" },
    variant_b: { title: "number" },
    measurement_plan: {},
    approval_actor: null,
    approval_at: null,
    created_by: "tester",
    created_at: "2026-12-11T00:00:00Z",
    started_at: null,
    ended_at: null,
    notes: null,
    interpretation_constraints: {
      causal_claims_allowed: false,
      guarantees_allowed: false,
      requires_approval_to_start: true,
    },
  },
];

const recommendations: Recommendation[] = [
  {
    id: "rec-1",
    objective: "Improve distribution",
    platform: "youtube",
    recommendation: "Run a packaging test on yt-long-1.",
    rationale: [{ diagnostic_id: "diag-1", delta_pct: -55.6 }],
    risks: "Brand consistency may suffer.",
    confidence: 0.72,
    measurement_plan: { no_guarantee: "No outcome is guaranteed." },
    status: "proposed",
    source_agent: "growth_strategy",
    created_at: "2026-12-11T00:00:00Z",
    decided_at: null,
    decided_by: null,
    no_guarantee: true,
  },
];

const learnings: Learning[] = [
  {
    id: "lrn-1",
    learning_key: "open.hook",
    version: 1,
    title: "Front-load the hook",
    statement: "Open within 3 seconds.",
    lifecycle_state: "active",
    evidence: [],
    applies_to: [4],
    parent_id: null,
    superseded_by: null,
    created_at: "2026-12-11T00:00:00Z",
    updated_at: "2026-12-11T00:00:00Z",
  },
];

const report: AnalyticsReport = {
  id: "rep-1",
  title: "Growth report 7d",
  window: "7d",
  window_start: "2026-12-04T00:00:00Z",
  window_end: "2026-12-11T00:00:00Z",
  generated_at: "2026-12-11T00:00:00Z",
  generated_by: "reporting_agent",
  section_count: 8,
  section_keys: [
    "executive_summary",
    "reach_and_views",
    "engagement",
    "audience_and_retention",
    "content_and_creative",
    "experiments",
    "strategy_and_learning",
    "data_quality_and_provenance",
  ],
  provenance: { normalisation_version: "1.0.0" },
  sections: [
    { key: "executive_summary", title: "Executive summary", body: { window: "7d" } },
    { key: "reach_and_views", title: "Reach & views", body: {} },
    { key: "engagement", title: "Engagement", body: {} },
    { key: "audience_and_retention", title: "Audience & retention", body: {} },
    { key: "content_and_creative", title: "Content & creative", body: {} },
    { key: "experiments", title: "Experiments", body: {} },
    { key: "strategy_and_learning", title: "Strategy & learning", body: {} },
    {
      key: "data_quality_and_provenance",
      title: "Data quality & provenance",
      body: {},
    },
  ],
  sections_valid: true,
};

const syncRun = {
  id: "run-1",
  platform: "youtube",
  account_ref: null,
  status: "succeeded",
  trigger: "manual",
  window_start: "2026-12-04T00:00:00Z",
  window_end: "2026-12-11T00:00:00Z",
  started_at: "2026-12-11T00:00:00Z",
  finished_at: "2026-12-11T00:01:00Z",
  items_collected: 33,
  items_normalised: 31,
  items_skipped: 2,
  warnings: [],
  error_summary: null,
};

const retentionOk = {
  status: "ok",
  platform: "youtube",
  content_ref: "yt-long-1",
  curve_points: 10,
  scenes: [
    {
      scene_id: "s1",
      scene_key: "scene-1",
      order_index: 0,
      title: "Opening",
      duration_seconds: 300,
      ratio_start: 0,
      ratio_end: 0.5,
      point_count: 5,
      avg_watch_ratio: 0.82,
      avg_relative_performance: 0.55,
      drop_within_scene_pct: 12.5,
      narration: [{ block_id: "n1", block_key: "nb-1", excerpt: "…" }],
    },
    {
      scene_id: "s2",
      scene_key: "scene-2",
      order_index: 1,
      title: "Turn",
      duration_seconds: 300,
      ratio_start: 0.5,
      ratio_end: 1,
      point_count: 5,
      avg_watch_ratio: 0.51,
      avg_relative_performance: 0.41,
      drop_within_scene_pct: 41.2,
      narration: [],
    },
  ],
  biggest_drop_scene_id: "s2",
  biggest_drop_pct: 41.2,
  note: "correlational, not causal",
};

function route(url: string): Response {
  if (url.includes("/platforms")) return response(platformsPayload);
  if (url.includes("/accounts")) return response({ items: [] });
  if (url.includes("/sync/runs")) return response({ items: [syncRun] });
  if (url.includes("/sync/run")) return response(syncRun, 201);
  if (url.includes("/retention")) return response(retentionOk);
  if (url.includes("/diagnostics")) return response({ items: diagnostics });
  if (url.includes("/baselines")) return response({ items: baselines });
  if (url.includes("/creative/patterns")) return response({ items: patterns, causality_note: "associations" });
  if (url.includes("/creative/features"))
    return response({
      items: [
        {
          platform: "youtube",
          content_ref: "yt-long-1",
          feature_key: "has_question_in_title",
          feature_value: false,
          source: "observed",
          captured_at: "2026-12-11T00:00:00Z",
        },
      ],
    });
  if (url.includes("/experiments")) return response({ items: experiments });
  if (url.includes("/strategy/recommendations"))
    return response({ items: recommendations });
  if (url.includes("/learning/feedback")) {
    const isPhase4 = url.endsWith("/learning/feedback/4");
    return response({
      items: isPhase4
        ? [
        {
          phase: 4,
          target: "script_generation",
          learning_id: "lrn-1",
          learning_key: "open.hook",
          version: 1,
          proposal: { statement: "Open within 3 seconds.", title: "Hook", evidence: [] },
          requires_approval: true,
          reversible: true,
          revert_action: "reverse",
          applied: false,
          note: "human applies",
        },
      ]
        : [],
    });
  }
  if (url.includes("/learning"))
    return response({
      items: learnings,
      lifecycle_states: [
        "draft",
        "proposed",
        "under_review",
        "approved",
        "active",
        "superseded",
        "deprecated",
        "reversed",
      ],
    });
  if (url.includes("/reports/generate")) return response(report, 201);
  if (/\/reports\/rep-/.test(url)) return response(report);
  if (url.includes("/reports")) return response({ items: [report] });
  if (url.includes("/alerts/configs"))
    return response({
      items: [
        {
          id: "alc-1",
          name: "Views floor",
          metric_key: "yt_views",
          platform: "youtube",
          account_ref: null,
          direction: "below",
          threshold: 100,
          window: "7d",
          cooldown_minutes: 360,
          enabled: true,
          last_fired_at: null,
          created_at: "2026-12-11T00:00:00Z",
        },
      ],
    });
  if (url.includes("/alerts/history"))
    return response({
      items: [
        {
          id: "alh-1",
          config_id: "alc-1",
          fired_at: "2026-12-11T01:00:00Z",
          value: 42,
          message: "Views floor: yt_views=42 crossed below threshold 100",
          resolved_at: null,
        },
      ],
    });
  if (url.includes("/alerts/digest"))
    return response({
      generated_at: "2026-12-11T02:00:00Z",
      window_hours: 24,
      enabled_configs: 1,
      alerts: [
        {
          history_id: "alh-1",
          config_name: "Views floor",
          metric_key: "yt_views",
          value: 42,
          message: "crossed below",
          fired_at: "2026-12-11T01:00:00Z",
          resolved: false,
        },
      ],
      note: "Digest groups existing firings; it never creates new alerts.",
    });
  if (url.includes("/alerts/evaluate")) return response({ fired: [], count: 0 }, 201);
  if (url.includes("/quality"))
    return response({ items: [], note: "missing values recorded, never zeros" });
  if (url.includes("/observations")) return response({ items: [] });
  if (url.includes("/content")) {
    const platformMatch = url.match(/platform=([a-z]+)/);
    const items = platformMatch
      ? contentRows.filter((row) => row.platform === platformMatch[1])
      : contentRows;
    return response({ items });
  }
  return response({});
}

const fetchMock = vi.fn(async (input: RequestInfo | URL) =>
  route(String(input)),
);

describe("GrowthIntelligenceStudio", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    fetchMock.mockClear();
  });

  it("renders all eleven screens as tabs", async () => {
    render(<GrowthIntelligenceStudio />);
    expect(
      screen.getByTestId("growth-intelligence-studio"),
    ).toBeInTheDocument();
    const keys = [
      "overview",
      "platforms",
      "longform",
      "shortform",
      "audience",
      "library",
      "creative",
      "experiments",
      "strategy",
      "learning",
      "reports",
    ];
    for (const key of keys) {
      expect(screen.getByTestId(`growth-tab-${key}`)).toBeInTheDocument();
    }
    await waitFor(() =>
      expect(screen.getByTestId("growth-stat-content-tracked")).toBeInTheDocument(),
    );
  });

  it("overview shows stats and honours the window selector", async () => {
    render(<GrowthIntelligenceStudio />);
    await waitFor(() =>
      expect(screen.getByTestId("growth-stat-content-tracked")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("growth-stat-below-baseline")).toHaveTextContent("1");
    expect(screen.getByTestId("growth-stat-failed-runs")).toHaveTextContent("0");
    fetchMock.mockClear();
    fireEvent.change(screen.getByTestId("growth-window-select"), {
      target: { value: "28d" },
    });
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some((call) => String(call[0]).includes("window=28d")),
      ).toBe(true),
    );
  });

  it("platforms screen separates platforms and flags unavailable metrics", async () => {
    render(<GrowthIntelligenceStudio />);
    fireEvent.click(screen.getByTestId("growth-tab-platforms"));
    await waitFor(() =>
      expect(screen.getByTestId("growth-platform-youtube")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("growth-platform-instagram")).toBeInTheDocument();
    expect(screen.getByTestId("growth-platform-tiktok")).toBeInTheDocument();
    expect(screen.getByTestId("growth-research-forbidden")).toHaveTextContent(
      "forbidden",
    );
    expect(screen.getByTestId("growth-avail-ig_retention_curve")).toHaveTextContent(
      "unavailable",
    );
    expect(screen.getByTestId("growth-avail-yt_views")).toHaveTextContent(
      "available",
    );
    expect(
      screen.getByTestId("growth-cap-research_api"),
    ).toHaveTextContent("not available");
  });

  it("long-form screen shows views and honest classification", async () => {
    render(<GrowthIntelligenceStudio />);
    fireEvent.click(screen.getByTestId("growth-tab-longform"));
    await waitFor(() =>
      expect(screen.getByTestId("growth-longform-table")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("growth-views-yt-long-1")).toHaveTextContent("400");
    expect(screen.getByTestId("growth-longform-table")).toHaveTextContent(
      "well_below_baseline",
    );
  });

  it("short-form screen lists platforms separately", async () => {
    render(<GrowthIntelligenceStudio />);
    fireEvent.click(screen.getByTestId("growth-tab-shortform"));
    await waitFor(() =>
      expect(screen.getByTestId("growth-shortform-table")).toBeInTheDocument(),
    );
    const table = screen.getByTestId("growth-shortform-table");
    expect(within(table).getByText("instagram")).toBeInTheDocument();
    expect(within(table).getByText("tiktok")).toBeInTheDocument();
    expect(screen.getByTestId("growth-run-sync-tiktok")).toBeInTheDocument();
  });

  it("audience screen maps retention to scenes with drop attribution", async () => {
    render(<GrowthIntelligenceStudio />);
    fireEvent.click(screen.getByTestId("growth-tab-audience"));
    await waitFor(() =>
      expect(screen.getByTestId("growth-retention-select")).toBeInTheDocument(),
    );
    fireEvent.change(screen.getByTestId("growth-retention-select"), {
      target: { value: "youtube:yt-long-1" },
    });
    fireEvent.click(screen.getByTestId("growth-retention-load"));
    await waitFor(() =>
      expect(screen.getByTestId("growth-retention-result")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("growth-scene-scene-2")).toHaveTextContent("41.2%");
    expect(
      screen.getByTestId("growth-retention-result"),
    ).toHaveTextContent("correlational, not causal");
  });

  it("library screen shows baselines gated by minimum sample", async () => {
    render(<GrowthIntelligenceStudio />);
    fireEvent.click(screen.getByTestId("growth-tab-library"));
    await waitFor(() =>
      expect(screen.getByTestId("growth-baselines-table")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("growth-baselines-table")).toHaveTextContent(
      "below min 5 — unpublished",
    );
    expect(screen.getByTestId("growth-library-table")).toBeInTheDocument();
  });

  it("creative screen labels patterns association-only", async () => {
    render(<GrowthIntelligenceStudio />);
    fireEvent.click(screen.getByTestId("growth-tab-creative"));
    await waitFor(() =>
      expect(screen.getByTestId("growth-patterns-table")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("growth-creative-disclaimer")).toHaveTextContent(
      "associations only",
    );
    expect(screen.getByTestId("growth-patterns-table")).toHaveTextContent(
      "association only",
    );
    expect(screen.getByTestId("growth-capture-features")).toBeInTheDocument();
  });

  it("experimentation enforces the human approval gate in the UI", async () => {
    render(<GrowthIntelligenceStudio />);
    fireEvent.click(screen.getByTestId("growth-tab-experiments"));
    await waitFor(() =>
      expect(screen.getByTestId("growth-experiments-table")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("growth-experiment-exp-1")).toHaveTextContent(
      "awaiting_approval",
    );
    // no Start button before approval — only Submit/Approve/Reject
    expect(screen.getByTestId("growth-exp-approve-exp-1")).toBeInTheDocument();
    expect(screen.queryByTestId("growth-exp-start-exp-1")).toBeNull();
    expect(screen.getByTestId("growth-experiment-design")).toBeInTheDocument();
  });

  it("strategy screen shows no-guarantee recommendations with decisions", async () => {
    render(<GrowthIntelligenceStudio />);
    fireEvent.click(screen.getByTestId("growth-tab-strategy"));
    await waitFor(() =>
      expect(
        screen.getByTestId("growth-recommendation-rec-1"),
      ).toBeInTheDocument(),
    );
    const card = screen.getByTestId("growth-recommendation-rec-1");
    expect(card).toHaveTextContent("no guarantee");
    expect(card).toHaveTextContent("Risks:");
    expect(screen.getByTestId("growth-rec-accept-rec-1")).toBeInTheDocument();
    expect(screen.getByTestId("growth-generate-recommendations")).toBeInTheDocument();
  });

  it("learning center exposes the lifecycle and gated feedback patches", async () => {
    render(<GrowthIntelligenceStudio />);
    fireEvent.click(screen.getByTestId("growth-tab-learning"));
    await waitFor(() =>
      expect(screen.getByTestId("growth-learnings-table")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("growth-learning-lrn-1")).toHaveTextContent("active");
    expect(screen.getByTestId("growth-screen-learning")).toHaveTextContent(
      "draft → proposed → under_review → approved → active → superseded → deprecated → reversed",
    );
    expect(screen.getByTestId("growth-feedback-table")).toHaveTextContent(
      "script_generation",
    );
    expect(screen.getByTestId("growth-patch-apply-lrn-1")).toBeInTheDocument();
    expect(
      screen.getByTestId("growth-learning-reverse-lrn-1"),
    ).toBeInTheDocument();
  });

  it("reports screen validates 8 sections and manages alerts", async () => {
    render(<GrowthIntelligenceStudio />);
    fireEvent.click(screen.getByTestId("growth-tab-reports"));
    await waitFor(() =>
      expect(screen.getByTestId("growth-reports-table")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("growth-reports-table")).toHaveTextContent("8/8");
    fireEvent.click(screen.getByTestId("growth-report-open-rep-1"));
    await waitFor(() =>
      expect(screen.getByTestId("growth-report-detail")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("growth-report-detail")).toHaveTextContent(
      "8-section structure valid",
    );
    expect(screen.getByTestId("growth-alerts-table")).toHaveTextContent("Views floor");
    expect(screen.getByTestId("growth-alert-history")).toHaveTextContent(
      "crossed below threshold",
    );
    expect(screen.getByTestId("growth-digest")).toHaveTextContent(
      "never creates new alerts",
    );
    expect(screen.getByTestId("growth-alert-form")).toBeInTheDocument();
  });

  it("shows a structured error when the API fails", async () => {
    fetchMock.mockImplementationOnce(
      async () =>
        new Response(
          JSON.stringify({
            error: { code: "invalid_window", message: "window must be one of 24h" },
          }),
          { status: 400, headers: { "content-type": "application/json" } },
        ),
    );
    render(<GrowthIntelligenceStudio />);
    await waitFor(() =>
      expect(screen.getByTestId("growth-error")).toHaveTextContent(
        "window must be one of 24h",
      ),
    );
  });
});

describe("IntelligenceConsole growth wiring", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    fetchMock.mockClear();
  });

  it("renders the Growth Intelligence Studio from the console", async () => {
    render(<IntelligenceConsole section="growth" />);
    expect(
      screen.getByTestId("growth-intelligence-studio"),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByTestId("growth-stat-content-tracked")).toBeInTheDocument(),
    );
  });
});
