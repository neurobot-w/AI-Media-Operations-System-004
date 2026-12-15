"use client";

import {
  Activity,
  AlertTriangle,
  BarChart3,
  Beaker,
  BookOpen,
  FlaskConical,
  Lightbulb,
  LineChart,
  ListChecks,
  LoaderCircle,
  Play,
  RefreshCw,
  Sparkles,
  Target,
  Trophy,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { ApiError } from "@/lib/api";
import {
  LEARNING_STATES,
  SNAPSHOT_WINDOWS,
  analyticsApi,
  availabilityTone,
  classificationTone,
  formatMetric,
  formatPct,
} from "@/lib/analytics-api";
import type {
  AnalyticsAccount,
  AnalyticsReport,
  Baseline,
  ContentPerformance,
  CreativeFeature,
  CreativePattern,
  Diagnostic,
  Digest,
  Experiment,
  FeedbackPatch,
  Learning,
  PlatformsResponse,
  QualityItem,
  Recommendation,
  RetentionMapping,
  SnapshotWindow,
  SyncRun,
} from "@/lib/analytics-api";

type TabKey =
  | "overview"
  | "platforms"
  | "longform"
  | "shortform"
  | "audience"
  | "library"
  | "creative"
  | "experiments"
  | "strategy"
  | "learning"
  | "reports";

const TABS: { key: TabKey; label: string; icon: typeof Activity }[] = [
  { key: "overview", label: "Growth Overview", icon: Sparkles },
  { key: "platforms", label: "Platforms", icon: BarChart3 },
  { key: "longform", label: "Long-form", icon: Play },
  { key: "shortform", label: "Short-form", icon: Activity },
  { key: "audience", label: "Audience & Retention", icon: LineChart },
  { key: "library", label: "Content Library", icon: ListChecks },
  { key: "creative", label: "Creative Intelligence", icon: Lightbulb },
  { key: "experiments", label: "Experimentation", icon: FlaskConical },
  { key: "strategy", label: "Growth Strategy", icon: Target },
  { key: "learning", label: "Learning Center", icon: BookOpen },
  { key: "reports", label: "Reports & Alerts", icon: Trophy },
];

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "The request could not be completed. Check the service status.";
}

function ToneSpan({
  tone,
  children,
  testId,
}: {
  tone: "ok" | "warn" | "bad" | "neutral";
  children: React.ReactNode;
  testId?: string;
}) {
  const color =
    tone === "ok"
      ? "var(--ok, #2e7d32)"
      : tone === "warn"
        ? "var(--warn, #ed6c02)"
        : tone === "bad"
          ? "var(--bad, #d32f2f)"
          : "var(--muted, #666)";
  return (
    <span
      data-testid={testId}
      style={{
        color,
        fontWeight: 600,
        fontSize: "0.78rem",
        textTransform: "uppercase",
        letterSpacing: "0.04em",
      }}
    >
      {children}
    </span>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return (
    <p style={{ color: "var(--muted, #777)", fontSize: "0.9rem" }}>
      {children}
    </p>
  );
}

export default function GrowthIntelligenceStudio() {
  const [tab, setTab] = useState<TabKey>("overview");
  const [window, setWindow] = useState<SnapshotWindow>("7d");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // shared datasets
  const [platforms, setPlatforms] = useState<PlatformsResponse | null>(null);
  const [accounts, setAccounts] = useState<AnalyticsAccount[]>([]);
  const [content, setContent] = useState<ContentPerformance[]>([]);
  const [diagnostics, setDiagnostics] = useState<Diagnostic[]>([]);
  const [baselines, setBaselines] = useState<Baseline[]>([]);
  const [features, setFeatures] = useState<CreativeFeature[]>([]);
  const [patterns, setPatterns] = useState<CreativePattern[]>([]);
  const [experiments, setExperiments] = useState<Experiment[]>([]);
  const [recommendations, setRecommendations] = useState<Recommendation[]>([]);
  const [learnings, setLearnings] = useState<Learning[]>([]);
  const [lifecycleStates, setLifecycleStates] = useState<string[]>([
    ...LEARNING_STATES,
  ]);
  const [reports, setReports] = useState<AnalyticsReport[]>([]);
  const [activeReport, setActiveReport] = useState<AnalyticsReport | null>(
    null,
  );
  const [alertConfigs, setAlertConfigs] = useState<
    Array<Record<string, unknown>>
  >([]);
  const [alertHistory, setAlertHistory] = useState<
    Array<Record<string, unknown>>
  >([]);
  const [digest, setDigest] = useState<Digest | null>(null);
  const [quality, setQuality] = useState<QualityItem[]>([]);
  const [syncRuns, setSyncRuns] = useState<SyncRun[]>([]);
  const [retention, setRetention] = useState<RetentionMapping | null>(null);
  const [retentionContent, setRetentionContent] = useState<string>("");
  const [feedback, setFeedback] = useState<FeedbackPatch[]>([]);

  // forms
  const [actor, setActor] = useState("console-user");
  const [newExperiment, setNewExperiment] = useState({
    name: "",
    hypothesis: "",
    design: "observational" as "controlled" | "observational",
  });
  const [newAlert, setNewAlert] = useState({
    name: "",
    metric_key: "",
    threshold: "",
    direction: "below" as "above" | "below",
  });
  const [newLearning, setNewLearning] = useState({
    learning_key: "",
    title: "",
    statement: "",
  });

  const loadTab = useCallback(
    async (target: TabKey, win: SnapshotWindow) => {
      setLoading(true);
      setError(null);
      setNotice(null);
      try {
        switch (target) {
          case "overview": {
            const [contentRes, diagRes, recs, runs, qual] = await Promise.all([
              analyticsApi.content({ window: win }),
              analyticsApi.diagnostics(),
              analyticsApi.recommendations(),
              analyticsApi.syncRuns(),
              analyticsApi.quality(),
            ]);
            setContent(contentRes.items);
            setDiagnostics(diagRes.items);
            setRecommendations(recs.items);
            setSyncRuns(runs.items);
            setQuality(qual.items);
            break;
          }
          case "platforms": {
            const [plat, accs] = await Promise.all([
              analyticsApi.platforms(),
              analyticsApi.accounts(),
            ]);
            setPlatforms(plat);
            setAccounts(accs.items);
            break;
          }
          case "longform": {
            const res = await analyticsApi.content({
              window: win,
              platform: "youtube",
            });
            setContent(res.items);
            const diag = await analyticsApi.diagnostics({
              platform: "youtube",
            });
            setDiagnostics(diag.items);
            break;
          }
          case "shortform": {
            const [yt, ig, tt] = await Promise.all([
              analyticsApi.content({ window: win, platform: "youtube" }),
              analyticsApi.content({ window: win, platform: "instagram" }),
              analyticsApi.content({ window: win, platform: "tiktok" }),
            ]);
            setContent([...yt.items, ...ig.items, ...tt.items]);
            break;
          }
          case "audience": {
            const res = await analyticsApi.content({ window: win });
            setContent(res.items);
            setRetention(null);
            break;
          }
          case "library": {
            const res = await analyticsApi.content({ window: win });
            setContent(res.items);
            const bases = await analyticsApi.baselines();
            setBaselines(bases.items);
            break;
          }
          case "creative": {
            const [feat, pat] = await Promise.all([
              analyticsApi.creativeFeatures(),
              analyticsApi.creativePatterns(),
            ]);
            setFeatures(feat.items);
            setPatterns(pat.items);
            break;
          }
          case "experiments": {
            const res = await analyticsApi.experiments();
            setExperiments(res.items);
            break;
          }
          case "strategy": {
            const res = await analyticsApi.recommendations();
            setRecommendations(res.items);
            break;
          }
          case "learning": {
            const res = await analyticsApi.learnings();
            setLearnings(res.items);
            setLifecycleStates(res.lifecycle_states);
            const patches: FeedbackPatch[] = [];
            for (const phase of [4, 5, 6, 8, 9, 2]) {
              const r = await analyticsApi.learningFeedback(phase);
              patches.push(...r.items);
            }
            setFeedback(patches);
            break;
          }
          case "reports": {
            const [rep, configs, hist, d] = await Promise.all([
              analyticsApi.reports(),
              analyticsApi.alertConfigs(),
              analyticsApi.alertHistory(),
              analyticsApi.alertDigest(24),
            ]);
            setReports(rep.items);
            setAlertConfigs(configs.items as unknown as Array<Record<string, unknown>>);
            setAlertHistory(hist.items as unknown as Array<Record<string, unknown>>);
            setDigest(d);
            break;
          }
        }
      } catch (err) {
        setError(errorMessage(err));
      } finally {
        setLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    let active = true;
    void (async () => {
      if (!active) return;
      await loadTab(tab, window);
    })();
    return () => {
      active = false;
    };
  }, [tab, window, loadTab]);

  async function run(label: string, action: () => Promise<unknown>): Promise<string | null> {
    try {
      await action();
      setNotice(label);
      return null;
    } catch (err) {
      const message = errorMessage(err);
      setError(message);
      return message;
    }
  }

  // ── derived helpers ─────────────────────────────────────────────────
  const longFormItems = content.filter(
    (c) => c.platform === "youtube" && (c.metrics["tt_duration_seconds"] ?? 0) >= 0 && !isProbablyShort(c),
  );
  const shortFormItems = content.filter(
    (c) => c.platform !== "youtube" || isProbablyShort(c),
  );

  function isProbablyShort(row: ContentPerformance): boolean {
    const dur =
      (row.metrics["yt_average_view_duration_seconds"] as number | undefined) ??
      null;
    // shorts: low average view duration OR unknown (kept honest below)
    return dur !== null && dur < 90;
  }

  const stats = {
    contentTracked: content.length,
    belowBaseline: diagnostics.filter((d) =>
      d.classification.includes("below"),
    ).length,
    aboveBaseline: diagnostics.filter((d) =>
      d.classification.includes("above"),
    ).length,
    openRecommendations: recommendations.filter((r) => r.status === "proposed")
      .length,
    activeExperiments: experiments.filter((e) => e.status === "running").length,
    failedRuns: syncRuns.filter((r) => r.status === "failed").length,
    qualityEvents: quality.length,
  };

  return (
    <section
      data-testid="growth-intelligence-studio"
      className="panel"
      aria-label="Growth Intelligence Studio"
    >
      <header
        style={{
          display: "flex",
          flexWrap: "wrap",
          gap: "0.75rem",
          alignItems: "center",
          justifyContent: "space-between",
          marginBottom: "0.75rem",
        }}
      >
        <h2 style={{ margin: 0, fontSize: "1.15rem" }}>
          Growth Intelligence Studio
        </h2>
        <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
          <label
            htmlFor="growth-window"
            style={{ fontSize: "0.8rem", color: "var(--muted, #777)" }}
          >
            Window
          </label>
          <select
            id="growth-window"
            data-testid="growth-window-select"
            className="audio-secondary-button"
            value={window}
            onChange={(e) => setWindow(e.target.value as SnapshotWindow)}
          >
            {SNAPSHOT_WINDOWS.map((w) => (
              <option key={w} value={w}>
                {w}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="audio-secondary-button"
            onClick={() => void loadTab(tab, window)}
            aria-label="Refresh"
          >
            <RefreshCw size={14} aria-hidden="true" /> Refresh
          </button>
        </div>
      </header>

      <div
        className="audio-tab-bar"
        role="tablist"
        aria-label="Growth intelligence sections"
      >
        {TABS.map((item) => (
          <button
            key={item.key}
            type="button"
            role="tab"
            data-testid={`growth-tab-${item.key}`}
            aria-selected={tab === item.key}
            className={
              tab === item.key
                ? "audio-primary-button"
                : "audio-secondary-button"
            }
            onClick={() => setTab(item.key)}
          >
            <item.icon size={14} aria-hidden="true" /> {item.label}
          </button>
        ))}
      </div>

      {error ? (
        <p
          role="alert"
          data-testid="growth-error"
          style={{ color: "var(--bad, #d32f2f)" }}
        >
          {error}
        </p>
      ) : null}
      {notice ? (
        <p
          role="status"
          data-testid="growth-notice"
          style={{ color: "var(--ok, #2e7d32)" }}
        >
          {notice}
        </p>
      ) : null}
      {loading ? (
        <p aria-live="polite" data-testid="growth-loading">
          <LoaderCircle size={14} aria-hidden="true" aria-label="Loading" />{" "}
          Loading…
        </p>
      ) : null}

      {/* ── 1. Growth overview ─────────────────────────────────────── */}
      {tab === "overview" ? (
        <div data-testid="growth-screen-overview">
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
              gap: "0.6rem",
              marginBottom: "1rem",
            }}
          >
            {[
              ["content-tracked", "Content tracked", stats.contentTracked],
              ["below-baseline", "Below baseline", stats.belowBaseline],
              ["above-baseline", "Above baseline", stats.aboveBaseline],
              ["open-recs", "Open recommendations", stats.openRecommendations],
              ["active-experiments", "Active experiments", stats.activeExperiments],
              ["failed-runs", "Failed sync runs", stats.failedRuns],
              ["quality-events", "Data quality events", stats.qualityEvents],
            ].map(([key, label, value]) => (
              <div
                key={String(key)}
                data-testid={`growth-stat-${key}`}
                className="panel"
                style={{ padding: "0.6rem" }}
              >
                <div style={{ fontSize: "0.75rem", color: "var(--muted, #777)" }}>
                  {label}
                </div>
                <div style={{ fontSize: "1.4rem", fontWeight: 700 }}>
                  {String(value)}
                </div>
              </div>
            ))}
          </div>
          <p style={{ fontSize: "0.82rem", color: "var(--muted, #777)" }}>
            Windows are reporting windows (24h–lifetime). Numbers describe what
            the platforms reported — no growth is promised.
          </p>
          <h3 style={{ fontSize: "0.95rem" }}>Recent sync runs</h3>
          {syncRuns.length === 0 ? (
            <Empty>
              No sync runs yet. Run a collection from a platform account with
              analytics scopes.
            </Empty>
          ) : (
            <table className="audio-data-table" data-testid="growth-sync-runs">
              <thead>
                <tr>
                  <th>Platform</th>
                  <th>Status</th>
                  <th>Collected</th>
                  <th>Normalised</th>
                  <th>Started</th>
                </tr>
              </thead>
              <tbody>
                {syncRuns.slice(0, 8).map((run) => (
                  <tr key={run.id}>
                    <td>{run.platform}</td>
                    <td>
                      <ToneSpan
                        tone={
                          run.status === "succeeded"
                            ? "ok"
                            : run.status === "failed"
                              ? "bad"
                              : "warn"
                        }
                      >
                        {run.status}
                      </ToneSpan>
                    </td>
                    <td>{run.items_collected}</td>
                    <td>{run.items_normalised}</td>
                    <td>{new Date(run.started_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      ) : null}

      {/* ── 2. Platforms (per-platform, shown separately) ──────────── */}
      {tab === "platforms" ? (
        <div data-testid="growth-screen-platforms">
          {platforms?.research_api_forbidden ? (
            <p
              data-testid="growth-research-forbidden"
              style={{
                color: "var(--warn, #ed6c02)",
                fontSize: "0.85rem",
                fontWeight: 600,
              }}
            >
              TikTok Research API: forbidden by policy — never requested.
            </p>
          ) : null}
          {(["youtube", "instagram", "tiktok"] as const).map((plat) => {
            const metrics = (platforms?.metrics ?? []).filter(
              (m) => m.platform === plat || m.platform === "all",
            );
            const caps = (platforms?.capabilities ?? []).filter(
              (c) => c.platform === plat,
            );
            return (
              <div
                key={plat}
                data-testid={`growth-platform-${plat}`}
                style={{ marginBottom: "1.25rem" }}
              >
                <h3 style={{ fontSize: "0.98rem", textTransform: "capitalize" }}>
                  {plat}
                  <span style={{ fontWeight: 400, fontSize: "0.8rem" }}>
                    {" "}
                    — {accounts.filter((a) => a.platform === plat).length}{" "}
                    connected account(s)
                  </span>
                </h3>
                <div
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    gap: "0.4rem",
                    marginBottom: "0.5rem",
                  }}
                >
                  {caps.map((cap) => (
                    <span
                      key={cap.capability_key}
                      data-testid={`growth-cap-${cap.capability_key}`}
                      title={cap.detail}
                      style={{
                        border: "1px solid var(--border, #ddd)",
                        borderRadius: "6px",
                        padding: "0.15rem 0.45rem",
                        fontSize: "0.72rem",
                      }}
                    >
                      {cap.capability_key.replace(/_/g, " ")}:{" "}
                      <ToneSpan tone={cap.supported ? "ok" : "bad"}>
                        {cap.supported ? "supported" : "not available"}
                      </ToneSpan>
                    </span>
                  ))}
                </div>
                <table
                  className="audio-data-table"
                  data-testid={`growth-platform-metrics-${plat}`}
                >
                  <thead>
                    <tr>
                      <th>Metric</th>
                      <th>Category</th>
                      <th>Availability</th>
                      <th>Delay</th>
                      <th>Source</th>
                    </tr>
                  </thead>
                  <tbody>
                    {metrics.map((m) => (
                      <tr key={m.metric_key}>
                        <td>{m.display_name}</td>
                        <td>{m.category}</td>
                        <td>
                          <ToneSpan
                            tone={availabilityTone(m.availability)}
                            testId={`growth-avail-${m.metric_key}`}
                          >
                            {m.availability}
                          </ToneSpan>
                        </td>
                        <td>
                          {m.reporting_delay_hours !== null
                            ? `${m.reporting_delay_hours}h`
                            : "—"}
                        </td>
                        <td>
                          {m.source_url ? (
                            <a
                              href={m.source_url}
                              target="_blank"
                              rel="noreferrer"
                            >
                              docs
                            </a>
                          ) : m.derivation ? (
                            <span title={m.derivation}>derived formula</span>
                          ) : (
                            "—"
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          })}
        </div>
      ) : null}

      {/* ── 3. Long-form ───────────────────────────────────────────── */}
      {tab === "longform" ? (
        <div data-testid="growth-screen-longform">
          <p style={{ fontSize: "0.82rem", color: "var(--muted, #777)" }}>
            YouTube long-form performance for the selected window
            ({window}), with baseline comparisons per content item.
          </p>
          {longFormItems.length === 0 ? (
            <Empty>
              No long-form performance rows yet — connect a YouTube account and
              run a sync.
            </Empty>
          ) : (
            <table className="audio-data-table" data-testid="growth-longform-table">
              <thead>
                <tr>
                  <th>Content</th>
                  <th>Views</th>
                  <th>Engagement rate</th>
                  <th>Classification</th>
                </tr>
              </thead>
              <tbody>
                {longFormItems.map((row) => {
                  const diag = diagnostics.find(
                    (d) => d.target_ref === row.content_ref,
                  );
                  return (
                    <tr key={`${row.platform}-${row.content_ref}`}>
                      <td title={row.content_ref}>{row.content_ref}</td>
                      <td data-testid={`growth-views-${row.content_ref}`}>
                        {formatMetric(row.views)}
                      </td>
                      <td>{formatMetric(row.engagement_rate)}</td>
                      <td>
                        {diag ? (
                          <ToneSpan
                            tone={classificationTone(diag.classification)}
                          >
                            {diag.classification}
                          </ToneSpan>
                        ) : (
                          <ToneSpan tone="neutral">not diagnosed</ToneSpan>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
          <div style={{ marginTop: "0.75rem" }}>
            <button
              type="button"
              className="audio-primary-button"
              data-testid="growth-run-sync-youtube"
              onClick={() =>
                void run("YouTube sync queued", async () => {
                  await analyticsApi.syncRun({ platform: "youtube" });
                  await loadTab("longform", window);
                })
              }
            >
              <Play size={14} aria-hidden="true" /> Run YouTube sync (read-only)
            </button>
          </div>
        </div>
      ) : null}

      {/* ── 4. Short-form ──────────────────────────────────────────── */}
      {tab === "shortform" ? (
        <div data-testid="growth-screen-shortform">
          <p style={{ fontSize: "0.82rem", color: "var(--muted, #777)" }}>
            Shorts, Reels and TikTok videos — platforms are listed separately
            and never summed into a single cross-platform total.
          </p>
          {shortFormItems.length === 0 ? (
            <Empty>No short-form performance rows yet.</Empty>
          ) : (
            <table className="audio-data-table" data-testid="growth-shortform-table">
              <thead>
                <tr>
                  <th>Platform</th>
                  <th>Content</th>
                  <th>Views</th>
                  <th>Engagement</th>
                </tr>
              </thead>
              <tbody>
                {shortFormItems.map((row) => (
                  <tr key={`${row.platform}-${row.content_ref}`}>
                    <td style={{ textTransform: "capitalize" }}>
                      {row.platform}
                    </td>
                    <td title={row.content_ref}>{row.content_ref}</td>
                    <td>{formatMetric(row.views)}</td>
                    <td>{formatMetric(row.engagement)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div style={{ marginTop: "0.75rem", display: "flex", gap: "0.5rem" }}>
            <button
              type="button"
              className="audio-secondary-button"
              data-testid="growth-run-sync-instagram"
              onClick={() =>
                void run("Instagram sync queued", async () => {
                  await analyticsApi.syncRun({ platform: "instagram" });
                  await loadTab("shortform", window);
                })
              }
            >
              Sync Instagram (read-only)
            </button>
            <button
              type="button"
              className="audio-secondary-button"
              data-testid="growth-run-sync-tiktok"
              onClick={() =>
                void run("TikTok sync queued", async () => {
                  await analyticsApi.syncRun({ platform: "tiktok" });
                  await loadTab("shortform", window);
                })
              }
            >
              Sync TikTok (read-only)
            </button>
          </div>
        </div>
      ) : null}

      {/* ── 5. Audience & retention ────────────────────────────────── */}
      {tab === "audience" ? (
        <div data-testid="growth-screen-audience">
          <div
            style={{
              display: "flex",
              gap: "0.5rem",
              alignItems: "center",
              marginBottom: "0.75rem",
            }}
          >
            <label htmlFor="growth-retention-content" style={{ fontSize: "0.82rem" }}>
              Content
            </label>
            <select
              id="growth-retention-content"
              data-testid="growth-retention-select"
              className="audio-secondary-button"
              value={retentionContent}
              onChange={(e) => setRetentionContent(e.target.value)}
            >
              <option value="">Select content…</option>
              {content.map((row) => (
                <option
                  key={`${row.platform}:${row.content_ref}`}
                  value={`${row.platform}:${row.content_ref}`}
                >
                  [{row.platform}] {row.content_ref}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="audio-primary-button"
              data-testid="growth-retention-load"
              disabled={!retentionContent}
              onClick={() =>
                void run("Retention loaded", async () => {
                  const [plat, ref] = retentionContent.split(":");
                  const mapping = await analyticsApi.retention(plat, ref);
                  setRetention(mapping);
                })
              }
            >
              Load retention
            </button>
          </div>
          {retention && retention.status !== "ok" ? (
            <p
              data-testid="growth-retention-unavailable"
              style={{ color: "var(--warn, #ed6c02)", fontSize: "0.88rem" }}
            >
              Retention unavailable for this content:{" "}
              {retention.reason ?? retention.status}. Platforms without a
              retention curve (Instagram, TikTok) are shown honestly instead of
              estimated.
            </p>
          ) : null}
          {retention && retention.status === "ok" ? (
            <div data-testid="growth-retention-result">
              <p style={{ fontSize: "0.85rem" }}>
                {retention.curve_points} curve points · biggest drop{" "}
                <strong>{retention.biggest_drop_pct ?? "—"}%</strong> ·{" "}
                {retention.note}
              </p>
              <table className="audio-data-table">
                <thead>
                  <tr>
                    <th>Scene</th>
                    <th>Range</th>
                    <th>Avg watch ratio</th>
                    <th>Relative perf.</th>
                    <th>Drop in scene</th>
                    <th>Narration blocks</th>
                  </tr>
                </thead>
                <tbody>
                  {retention.scenes.map((scene) => (
                    <tr
                      key={scene.scene_id}
                      data-testid={`growth-scene-${scene.scene_key}`}
                    >
                      <td>{scene.title}</td>
                      <td>
                        {(scene.ratio_start * 100).toFixed(0)}%–
                        {(scene.ratio_end * 100).toFixed(0)}%
                      </td>
                      <td>{formatMetric(scene.avg_watch_ratio)}</td>
                      <td>{formatMetric(scene.avg_relative_performance)}</td>
                      <td>
                        {scene.drop_within_scene_pct !== null ? (
                          <ToneSpan
                            tone={
                              scene.drop_within_scene_pct > 30 ? "bad" : "ok"
                            }
                          >
                            {scene.drop_within_scene_pct}%
                          </ToneSpan>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td>{scene.narration.length}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* ── 6. Content library ─────────────────────────────────────── */}
      {tab === "library" ? (
        <div data-testid="growth-screen-library">
          <table className="audio-data-table" data-testid="growth-library-table">
            <thead>
              <tr>
                <th>Platform</th>
                <th>Content</th>
                <th>Views</th>
                <th>Engagement rate</th>
                <th>Warnings</th>
              </tr>
            </thead>
            <tbody>
              {content.map((row) => (
                <tr key={`${row.platform}-${row.content_ref}`}>
                  <td style={{ textTransform: "capitalize" }}>{row.platform}</td>
                  <td title={row.content_ref}>{row.content_ref}</td>
                  <td>{formatMetric(row.views)}</td>
                  <td>{formatMetric(row.engagement_rate)}</td>
                  <td>
                    {row.quality_warnings.length > 0 ? (
                      <ToneSpan tone="warn">
                        {row.quality_warnings.length} warning(s)
                      </ToneSpan>
                    ) : (
                      <ToneSpan tone="ok">none</ToneSpan>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {content.length === 0 ? (
            <Empty>No content rows for window {window}.</Empty>
          ) : null}
          <h3 style={{ fontSize: "0.95rem" }}>Baselines</h3>
          <table className="audio-data-table" data-testid="growth-baselines-table">
            <thead>
              <tr>
                <th>Scope</th>
                <th>Metric</th>
                <th>Sample</th>
                <th>Median</th>
                <th>Gate</th>
              </tr>
            </thead>
            <tbody>
              {baselines.map((b) => (
                <tr key={b.id}>
                  <td>
                    {b.scope}
                    {b.scope_value ? `:${b.scope_value}` : ""}
                  </td>
                  <td>{b.metric_key}</td>
                  <td>{b.sample_size}</td>
                  <td>{formatMetric(b.median)}</td>
                  <td>
                    <ToneSpan tone={b.min_sample_met ? "ok" : "neutral"}>
                      {b.min_sample_met
                        ? `≥ ${b.min_sample}`
                        : `below min ${b.min_sample} — unpublished`}
                    </ToneSpan>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {baselines.length === 0 ? (
            <Empty>
              No baselines computed yet (min sample not reached or no sync).
            </Empty>
          ) : null}
        </div>
      ) : null}

      {/* ── 7. Creative intelligence ───────────────────────────────── */}
      {tab === "creative" ? (
        <div data-testid="growth-screen-creative">
          <p
            data-testid="growth-creative-disclaimer"
            style={{
              color: "var(--warn, #ed6c02)",
              fontSize: "0.84rem",
              fontWeight: 600,
            }}
          >
            Patterns are associations only — never proven causes. NEURO never
            rewrites your creative automatically.
          </p>
          <div style={{ display: "flex", gap: "0.5rem", marginBottom: "0.75rem" }}>
            <button
              type="button"
              className="audio-secondary-button"
              data-testid="growth-capture-features"
              onClick={() =>
                void run("Features captured", async () => {
                  await analyticsApi.captureFeatures("youtube");
                  await loadTab("creative", window);
                })
              }
            >
              Capture features (YouTube)
            </button>
            <button
              type="button"
              className="audio-secondary-button"
              data-testid="growth-compute-patterns"
              onClick={() =>
                void run("Patterns computed", async () => {
                  await analyticsApi.computePatterns(
                    "youtube",
                    "engagement_rate_percent",
                  );
                  await loadTab("creative", window);
                })
              }
            >
              Compute patterns
            </button>
          </div>
          <table className="audio-data-table" data-testid="growth-features-table">
            <thead>
              <tr>
                <th>Content</th>
                <th>Feature</th>
                <th>Value</th>
              </tr>
            </thead>
            <tbody>
              {features.slice(0, 25).map((f, i) => (
                <tr key={`${f.content_ref}-${f.feature_key}-${i}`}>
                  <td title={f.content_ref}>{f.content_ref}</td>
                  <td>{f.feature_key}</td>
                  <td>{String(f.feature_value)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {features.length === 0 ? (
            <Empty>No features captured yet.</Empty>
          ) : null}
          <h3 style={{ fontSize: "0.95rem" }}>Patterns</h3>
          <table className="audio-data-table" data-testid="growth-patterns-table">
            <thead>
              <tr>
                <th>Pattern</th>
                <th>Δ vs rest</th>
                <th>Sample</th>
                <th>Label</th>
              </tr>
            </thead>
            <tbody>
              {patterns.map((p) => (
                <tr key={p.id}>
                  <td>{p.pattern_key}</td>
                  <td>{formatPct(p.delta_pct)}</td>
                  <td>
                    {p.sample_size} (min {p.min_sample})
                  </td>
                  <td>
                    <ToneSpan tone={p.min_sample_met ? "warn" : "neutral"}>
                      {p.association_only ? "association only" : "unlabelled"}
                    </ToneSpan>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {patterns.length === 0 ? (
            <Empty>No patterns yet — need features + performance rows.</Empty>
          ) : null}
        </div>
      ) : null}

      {/* ── 8. Experimentation center ──────────────────────────────── */}
      {tab === "experiments" ? (
        <div data-testid="growth-screen-experiments">
          <form
            data-testid="growth-experiment-form"
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: "0.5rem",
              marginBottom: "1rem",
              alignItems: "flex-end",
            }}
            onSubmit={(e) => {
              e.preventDefault();
              void run("Experiment created", async () => {
                await analyticsApi.createExperiment({
                  name: newExperiment.name,
                  hypothesis: newExperiment.hypothesis,
                  design: newExperiment.design,
                });
                setNewExperiment({
                  name: "",
                  hypothesis: "",
                  design: "observational",
                });
                await loadTab("experiments", window);
              });
            }}
          >
            <label style={{ fontSize: "0.8rem" }}>
              Name
              <input
                data-testid="growth-experiment-name"
                required
                value={newExperiment.name}
                onChange={(e) =>
                  setNewExperiment({ ...newExperiment, name: e.target.value })
                }
                style={{ display: "block", padding: "0.3rem" }}
              />
            </label>
            <label style={{ fontSize: "0.8rem", minWidth: "240px" }}>
              Hypothesis
              <input
                data-testid="growth-experiment-hypothesis"
                required
                value={newExperiment.hypothesis}
                onChange={(e) =>
                  setNewExperiment({
                    ...newExperiment,
                    hypothesis: e.target.value,
                  })
                }
                style={{ display: "block", padding: "0.3rem", width: "100%" }}
              />
            </label>
            <label style={{ fontSize: "0.8rem" }}>
              Design
              <select
                data-testid="growth-experiment-design"
                value={newExperiment.design}
                onChange={(e) =>
                  setNewExperiment({
                    ...newExperiment,
                    design: e.target.value as "controlled" | "observational",
                  })
                }
                style={{ display: "block", padding: "0.3rem" }}
              >
                <option value="observational">observational</option>
                <option value="controlled">controlled</option>
              </select>
            </label>
            <button type="submit" className="audio-primary-button">
              Create
            </button>
          </form>
          <table className="audio-data-table" data-testid="growth-experiments-table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Design</th>
                <th>Status</th>
                <th>Approval</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {experiments.map((exp) => (
                <tr key={exp.id} data-testid={`growth-experiment-${exp.id}`}>
                  <td>{exp.name}</td>
                  <td>
                    <ToneSpan
                      tone={exp.design === "controlled" ? "ok" : "neutral"}
                    >
                      {exp.design}
                    </ToneSpan>
                  </td>
                  <td>{exp.status}</td>
                  <td>{exp.approval_actor ?? "—"}</td>
                  <td style={{ display: "flex", gap: "0.3rem", flexWrap: "wrap" }}>
                    {exp.status === "draft" ? (
                      <button
                        type="button"
                        className="audio-secondary-button"
                        data-testid={`growth-exp-submit-${exp.id}`}
                        onClick={() =>
                          void run("Submitted for approval", async () => {
                            await analyticsApi.experimentAction(
                              exp.id,
                              "submit",
                            );
                            await loadTab("experiments", window);
                          })
                        }
                      >
                        Submit
                      </button>
                    ) : null}
                    {exp.status === "awaiting_approval" ? (
                      <>
                        <button
                          type="button"
                          className="audio-primary-button"
                          data-testid={`growth-exp-approve-${exp.id}`}
                          onClick={() =>
                            void run("Approved", async () => {
                              await analyticsApi.experimentAction(
                                exp.id,
                                "approve",
                                { actor },
                              );
                              await loadTab("experiments", window);
                            })
                          }
                        >
                          Approve as {actor}
                        </button>
                        <button
                          type="button"
                          className="audio-secondary-button"
                          onClick={() =>
                            void run("Rejected", async () => {
                              await analyticsApi.experimentAction(
                                exp.id,
                                "reject",
                                { actor, reason: "rejected from studio" },
                              );
                              await loadTab("experiments", window);
                            })
                          }
                        >
                          Reject
                        </button>
                      </>
                    ) : null}
                    {exp.status === "approved" ? (
                      <button
                        type="button"
                        className="audio-primary-button"
                        data-testid={`growth-exp-start-${exp.id}`}
                        onClick={() =>
                          void run("Started", async () => {
                            await analyticsApi.experimentAction(exp.id, "start");
                            await loadTab("experiments", window);
                          })
                        }
                      >
                        Start
                      </button>
                    ) : null}
                    {exp.status === "running" ? (
                      <>
                        <button
                          type="button"
                          className="audio-secondary-button"
                          data-testid={`growth-exp-evaluate-${exp.id}`}
                          onClick={() =>
                            void run("Evaluated (synthetic samples)", async () => {
                              await analyticsApi.evaluateExperiment(exp.id, {
                                metric_key: "views",
                                values_a: [100, 110, 105],
                                values_b: [140, 150, 145],
                              });
                              await loadTab("experiments", window);
                            })
                          }
                        >
                          Evaluate
                        </button>
                        <button
                          type="button"
                          className="audio-secondary-button"
                          onClick={() =>
                            void run("Completed", async () => {
                              await analyticsApi.experimentAction(
                                exp.id,
                                "complete",
                              );
                              await loadTab("experiments", window);
                            })
                          }
                        >
                          Complete
                        </button>
                      </>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {experiments.length === 0 ? (
            <Empty>No experiments yet — create one above.</Empty>
          ) : null}
          <p style={{ fontSize: "0.8rem", color: "var(--muted, #777)" }}>
            Starting requires human approval. Observational studies label their
            results as associations; no outcome is guaranteed.
          </p>
        </div>
      ) : null}

      {/* ── 9. Growth strategy ─────────────────────────────────────── */}
      {tab === "strategy" ? (
        <div data-testid="growth-screen-strategy">
          <div
            style={{
              display: "flex",
              gap: "0.5rem",
              alignItems: "center",
              marginBottom: "0.75rem",
            }}
          >
            <label htmlFor="growth-actor" style={{ fontSize: "0.8rem" }}>
              Actor
            </label>
            <input
              id="growth-actor"
              data-testid="growth-actor-input"
              value={actor}
              onChange={(e) => setActor(e.target.value)}
              style={{ padding: "0.3rem" }}
            />
            <button
              type="button"
              className="audio-primary-button"
              data-testid="growth-generate-recommendations"
              onClick={() =>
                void run("Recommendations generated", async () => {
                  await analyticsApi.generateRecommendations();
                  await loadTab("strategy", window);
                })
              }
            >
              <Target size={14} aria-hidden="true" /> Generate from evidence
            </button>
          </div>
          {recommendations.map((rec) => (
            <article
              key={rec.id}
              data-testid={`growth-recommendation-${rec.id}`}
              className="panel"
              style={{ padding: "0.7rem", marginBottom: "0.6rem" }}
            >
              <header
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  gap: "0.5rem",
                }}
              >
                <strong>{rec.objective}</strong>
                <ToneSpan
                  tone={
                    rec.status === "accepted"
                      ? "ok"
                      : rec.status === "rejected"
                        ? "bad"
                        : "neutral"
                  }
                >
                  {rec.status}
                </ToneSpan>
              </header>
              <p style={{ margin: "0.35rem 0", fontSize: "0.9rem" }}>
                {rec.recommendation}
              </p>
              <p style={{ fontSize: "0.8rem", color: "var(--muted, #777)" }}>
                Risks: {rec.risks} · Confidence {rec.confidence} ·{" "}
                {(rec.measurement_plan as { no_guarantee?: string })
                  ?.no_guarantee
                  ? "no guarantee — measured after review window"
                  : "measured after review window"}
              </p>
              {rec.status === "proposed" ? (
                <div style={{ display: "flex", gap: "0.4rem" }}>
                  <button
                    type="button"
                    className="audio-secondary-button"
                    data-testid={`growth-rec-accept-${rec.id}`}
                    onClick={() =>
                      void run("Recommendation accepted", async () => {
                        await analyticsApi.decideRecommendation(
                          rec.id,
                          "accepted",
                          actor,
                        );
                        await loadTab("strategy", window);
                      })
                    }
                  >
                    Accept
                  </button>
                  <button
                    type="button"
                    className="audio-secondary-button"
                    data-testid={`growth-rec-reject-${rec.id}`}
                    onClick={() =>
                      void run("Recommendation rejected", async () => {
                        await analyticsApi.decideRecommendation(
                          rec.id,
                          "rejected",
                          actor,
                        );
                        await loadTab("strategy", window);
                      })
                    }
                  >
                    Reject
                  </button>
                </div>
              ) : null}
            </article>
          ))}
          {recommendations.length === 0 ? (
            <Empty>
              No recommendations yet — they appear once diagnostics find
              meaningful deviations from baseline.
            </Empty>
          ) : null}
        </div>
      ) : null}

      {/* ── 10. Learning center ────────────────────────────────────── */}
      {tab === "learning" ? (
        <div data-testid="growth-screen-learning">
          <form
            data-testid="growth-learning-form"
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: "0.5rem",
              marginBottom: "0.9rem",
              alignItems: "flex-end",
            }}
            onSubmit={(e) => {
              e.preventDefault();
              void run("Learning proposed (draft)", async () => {
                await analyticsApi.proposeLearning({
                  learning_key: newLearning.learning_key,
                  title: newLearning.title,
                  statement: newLearning.statement,
                  applies_to: [4],
                });
                setNewLearning({ learning_key: "", title: "", statement: "" });
                await loadTab("learning", window);
              });
            }}
          >
            <label style={{ fontSize: "0.8rem" }}>
              Key
              <input
                data-testid="growth-learning-key"
                required
                value={newLearning.learning_key}
                onChange={(e) =>
                  setNewLearning({
                    ...newLearning,
                    learning_key: e.target.value,
                  })
                }
                style={{ display: "block", padding: "0.3rem" }}
              />
            </label>
            <label style={{ fontSize: "0.8rem" }}>
              Title
              <input
                data-testid="growth-learning-title"
                required
                value={newLearning.title}
                onChange={(e) =>
                  setNewLearning({ ...newLearning, title: e.target.value })
                }
                style={{ display: "block", padding: "0.3rem" }}
              />
            </label>
            <label style={{ fontSize: "0.8rem", minWidth: "220px" }}>
              Statement
              <input
                data-testid="growth-learning-statement"
                required
                value={newLearning.statement}
                onChange={(e) =>
                  setNewLearning({
                    ...newLearning,
                    statement: e.target.value,
                  })
                }
                style={{ display: "block", padding: "0.3rem", width: "100%" }}
              />
            </label>
            <button type="submit" className="audio-primary-button">
              Propose
            </button>
          </form>
          <p style={{ fontSize: "0.8rem", color: "var(--muted, #777)" }}>
            Lifecycle: {lifecycleStates.join(" → ")} — every transition is
            versioned, audited and reversible. Feedback to other phases is
            approval-gated; prompts are never rewritten silently.
          </p>
          <table className="audio-data-table" data-testid="growth-learnings-table">
            <thead>
              <tr>
                <th>Key</th>
                <th>Title</th>
                <th>Ver.</th>
                <th>State</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {learnings.map((lrn) => (
                <tr key={lrn.id} data-testid={`growth-learning-${lrn.id}`}>
                  <td>{lrn.learning_key}</td>
                  <td>{lrn.title}</td>
                  <td>v{lrn.version}</td>
                  <td>
                    <ToneSpan
                      tone={
                        lrn.lifecycle_state === "active"
                          ? "ok"
                          : lrn.lifecycle_state === "reversed" ||
                              lrn.lifecycle_state === "deprecated"
                            ? "bad"
                            : "neutral"
                      }
                    >
                      {lrn.lifecycle_state}
                    </ToneSpan>
                  </td>
                  <td style={{ display: "flex", gap: "0.3rem", flexWrap: "wrap" }}>
                    {(
                      [
                        ["propose", "Propose"],
                        ["start_review", "Review"],
                        ["approve", "Approve"],
                        ["activate", "Activate"],
                        ["reverse", "Reverse"],
                      ] as const
                    ).map(([action, label]) => (
                      <button
                        key={action}
                        type="button"
                        className="audio-secondary-button"
                        data-testid={`growth-learning-${action}-${lrn.id}`}
                        onClick={() =>
                          void run(`Learning ${action} recorded`, async () => {
                            await analyticsApi.learningAction(
                              lrn.id,
                              action,
                              "",
                              actor,
                            );
                            await loadTab("learning", window);
                          })
                        }
                      >
                        {label}
                      </button>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {learnings.length === 0 ? (
            <Empty>No learnings yet.</Empty>
          ) : null}
          <h3 style={{ fontSize: "0.95rem" }}>Approval-gated feedback patches</h3>
          <table
            className="audio-data-table"
            data-testid="growth-feedback-table"
          >
            <thead>
              <tr>
                <th>Phase</th>
                <th>Target</th>
                <th>Statement</th>
                <th>Decision</th>
              </tr>
            </thead>
            <tbody>
              {feedback.map((patch) => (
                <tr key={`${patch.learning_id}-${patch.phase}`}>
                  <td>{patch.phase}</td>
                  <td>{patch.target}</td>
                  <td>{patch.proposal.statement}</td>
                  <td>
                    <button
                      type="button"
                      className="audio-secondary-button"
                      data-testid={`growth-patch-apply-${patch.learning_id}`}
                      onClick={() =>
                        void run("Patch decision recorded", async () => {
                          await analyticsApi.patchDecision(
                            patch.learning_id,
                            patch.phase,
                            true,
                            actor,
                          );
                          await loadTab("learning", window);
                        })
                      }
                    >
                      Apply (human)
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {feedback.length === 0 ? (
            <Empty>No active learnings with feedback patches.</Empty>
          ) : null}
        </div>
      ) : null}

      {/* ── 11. Reports & alerts ───────────────────────────────────── */}
      {tab === "reports" ? (
        <div data-testid="growth-screen-reports">
          <div style={{ display: "flex", gap: "0.5rem", marginBottom: "0.75rem" }}>
            <button
              type="button"
              className="audio-primary-button"
              data-testid="growth-generate-report"
              onClick={() =>
                void run("Report generated", async () => {
                  const report = await analyticsApi.generateReport(window);
                  setActiveReport(report);
                  await loadTab("reports", window);
                })
              }
            >
              Generate {window} report
            </button>
            <button
              type="button"
              className="audio-secondary-button"
              data-testid="growth-evaluate-alerts"
              onClick={() =>
                void run("Alerts evaluated", async () => {
                  await analyticsApi.evaluateAlerts();
                  await loadTab("reports", window);
                })
              }
            >
              Evaluate alerts now
            </button>
          </div>
          <table className="audio-data-table" data-testid="growth-reports-table">
            <thead>
              <tr>
                <th>Title</th>
                <th>Window</th>
                <th>Sections</th>
                <th>Generated</th>
              </tr>
            </thead>
            <tbody>
              {reports.map((rep) => (
                <tr key={rep.id}>
                  <td>
                    <button
                      type="button"
                      className="audio-secondary-button"
                      data-testid={`growth-report-open-${rep.id}`}
                      onClick={() =>
                        void run("Report loaded", async () => {
                          setActiveReport(await analyticsApi.report(rep.id));
                        })
                      }
                    >
                      {rep.title}
                    </button>
                  </td>
                  <td>{rep.window}</td>
                  <td>
                    <ToneSpan tone={rep.section_count === 8 ? "ok" : "bad"}>
                      {rep.section_count}/8
                    </ToneSpan>
                  </td>
                  <td>{new Date(rep.generated_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {reports.length === 0 ? (
            <Empty>No reports yet.</Empty>
          ) : null}
          {activeReport ? (
            <div
              data-testid="growth-report-detail"
              className="panel"
              style={{ padding: "0.7rem", marginTop: "0.7rem" }}
            >
              <h3 style={{ fontSize: "0.98rem" }}>{activeReport.title}</h3>
              <p style={{ fontSize: "0.8rem", color: "var(--muted, #777)" }}>
                Sections: {activeReport.section_keys?.join(", ")} ·{" "}
                {activeReport.sections_valid
                  ? "8-section structure valid"
                  : "structure check failed"}
              </p>
              {(activeReport.sections ?? []).map((section) => (
                <details key={section.key} style={{ marginBottom: "0.35rem" }}>
                  <summary style={{ fontWeight: 600, fontSize: "0.88rem" }}>
                    {section.title}
                  </summary>
                  <pre
                    style={{
                      fontSize: "0.75rem",
                      whiteSpace: "pre-wrap",
                      margin: "0.3rem 0",
                    }}
                  >
                    {JSON.stringify(section.body, null, 2)}
                  </pre>
                </details>
              ))}
            </div>
          ) : null}

          <h3 style={{ fontSize: "0.95rem" }}>Alert configurations</h3>
          <form
            data-testid="growth-alert-form"
            style={{
              display: "flex",
              gap: "0.5rem",
              flexWrap: "wrap",
              alignItems: "flex-end",
              marginBottom: "0.6rem",
            }}
            onSubmit={(e) => {
              e.preventDefault();
              void run("Alert config created", async () => {
                await analyticsApi.createAlertConfig({
                  name: newAlert.name,
                  metric_key: newAlert.metric_key,
                  threshold: Number(newAlert.threshold),
                  direction: newAlert.direction,
                });
                setNewAlert({
                  name: "",
                  metric_key: "",
                  threshold: "",
                  direction: "below",
                });
                await loadTab("reports", window);
              });
            }}
          >
            <label style={{ fontSize: "0.8rem" }}>
              Name
              <input
                data-testid="growth-alert-name"
                required
                value={newAlert.name}
                onChange={(e) =>
                  setNewAlert({ ...newAlert, name: e.target.value })
                }
                style={{ display: "block", padding: "0.3rem" }}
              />
            </label>
            <label style={{ fontSize: "0.8rem" }}>
              Metric
              <input
                data-testid="growth-alert-metric"
                required
                value={newAlert.metric_key}
                onChange={(e) =>
                  setNewAlert({ ...newAlert, metric_key: e.target.value })
                }
                style={{ display: "block", padding: "0.3rem" }}
              />
            </label>
            <label style={{ fontSize: "0.8rem" }}>
              Threshold
              <input
                data-testid="growth-alert-threshold"
                required
                type="number"
                value={newAlert.threshold}
                onChange={(e) =>
                  setNewAlert({ ...newAlert, threshold: e.target.value })
                }
                style={{ display: "block", padding: "0.3rem", width: "9rem" }}
              />
            </label>
            <label style={{ fontSize: "0.8rem" }}>
              Direction
              <select
                value={newAlert.direction}
                onChange={(e) =>
                  setNewAlert({
                    ...newAlert,
                    direction: e.target.value as "above" | "below",
                  })
                }
                style={{ display: "block", padding: "0.3rem" }}
              >
                <option value="below">below</option>
                <option value="above">above</option>
              </select>
            </label>
            <button type="submit" className="audio-primary-button">
              Create alert
            </button>
          </form>
          <table className="audio-data-table" data-testid="growth-alerts-table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Metric</th>
                <th>Rule</th>
                <th>Cooldown</th>
                <th>Enabled</th>
              </tr>
            </thead>
            <tbody>
              {alertConfigs.map((cfg) => (
                <tr key={String(cfg.id)}>
                  <td>{String(cfg.name)}</td>
                  <td>{String(cfg.metric_key)}</td>
                  <td>
                    {String(cfg.direction)} {String(cfg.threshold)} (
                    {String(cfg.window)})
                  </td>
                  <td>{String(cfg.cooldown_minutes)}m</td>
                  <td>
                    <button
                      type="button"
                      className="audio-secondary-button"
                      data-testid={`growth-alert-toggle-${String(cfg.id)}`}
                      onClick={() =>
                        void run("Alert toggled", async () => {
                          await analyticsApi.setAlertEnabled(
                            String(cfg.id),
                            !cfg.enabled,
                          );
                          await loadTab("reports", window);
                        })
                      }
                    >
                      {cfg.enabled ? "disable" : "enable"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <h3 style={{ fontSize: "0.95rem" }}>Recent alert firings</h3>
          <table className="audio-data-table" data-testid="growth-alert-history">
            <thead>
              <tr>
                <th>Fired</th>
                <th>Value</th>
                <th>Message</th>
              </tr>
            </thead>
            <tbody>
              {alertHistory.map((h) => (
                <tr key={String(h.id)}>
                  <td>{new Date(String(h.fired_at)).toLocaleString()}</td>
                  <td>{formatMetric(h.value as number | null)}</td>
                  <td>{String(h.message)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {digest ? (
            <p
              data-testid="growth-digest"
              style={{ fontSize: "0.82rem", color: "var(--muted, #777)" }}
            >
              Digest ({digest.window_hours}h): {digest.alerts.length} alert(s) ·{" "}
              {digest.enabled_configs} enabled config(s) · {digest.note}
            </p>
          ) : null}
        </div>
      ) : null}

      <footer
        data-testid="growth-governance-footer"
        style={{
          marginTop: "1.25rem",
          paddingTop: "0.6rem",
          borderTop: "1px solid var(--border, #ddd)",
          fontSize: "0.78rem",
          color: "var(--muted, #777)",
          display: "flex",
          gap: "1rem",
          flexWrap: "wrap",
        }}
      >
        <span>
          <AlertTriangle size={12} aria-hidden="true" /> Missing data is shown
          as unavailable — never as zero.
        </span>
        <span>
          <Beaker size={12} aria-hidden="true" /> Correlations are labelled
          association-only.
        </span>
        <span>
          <ListChecks size={12} aria-hidden="true" /> All approvals require a
          named human actor.
        </span>
      </footer>
    </section>
  );
}
