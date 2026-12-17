"use client";

import { SidebarHotzone, SidebarToggle, useSidebarPinned } from "@/components/sidebar-toggle";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  AudioLines,
  BadgeCheck,
  BarChart3,
  BookOpen,
  CheckCircle2,
  CircleHelp,
  Cpu,
  Database,
  Film,
  Gauge,
  Globe2,
  Lightbulb,
  Orbit,
  Play,
  Radar,
  RefreshCw,
  Scissors,
  Search,
  Send,
  Server,
  Settings2,
  ShieldCheck,
  Sparkles,
  Users,
  Zap,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { CSSProperties } from "react";

import NicheSwitcher from "@/components/niche-switcher";
import { ApiError, getActivity, getDashboardPipeline, getOverview } from "@/lib/api";
import type { ActivityItem, DashboardPipeline, PipelineStage, SystemOverview } from "@/lib/types";

const navigation = [
  { name: "Mission Control", icon: Gauge, href: "/", current: true },
  { name: "Opportunity Radar", icon: Search, href: "/intelligence/opportunities" },
  { name: "Competitor Observatory", icon: Users, href: "/intelligence/competitors" },
  { name: "Trend Explorer", icon: BarChart3, href: "/intelligence/trends" },
  { name: "Proposal Review", icon: BadgeCheck, href: "/intelligence/proposals" },
  { name: "Research Studio", icon: Globe2, href: "/intelligence/research" },
  { name: "Script Studio", icon: BookOpen, href: "/intelligence/scripts" },
  { name: "Visual Production", icon: Film, href: "/intelligence/visuals" },
  { name: "Audio Production", icon: AudioLines, href: "/intelligence/audio" },
  { name: "Video Editing", icon: Play, href: "/intelligence/video" },
  { name: "Short-Form Studio", icon: Scissors, href: "/intelligence/shorts" },
  { name: "Discovery Runs", icon: Activity, href: "/intelligence/runs" },
  { name: "Settings", icon: Settings2, href: "/intelligence/settings" },
];

const STAGE_ICONS: Record<string, typeof Search> = {
  proposals: Lightbulb,
  research: Globe2,
  scripts: BookOpen,
  visuals: Film,
  audio: AudioLines,
  video: Play,
  shorts: Scissors,
  publishing: Send,
};

const STAGE_HINTS: Record<string, string> = {
  proposals: "Ideas found by discovery runs for this niche, waiting for a go or no-go.",
  research: "Evidence dossiers. Gates are advice; you decide when a dossier is ready.",
  scripts: "Story structure and narration drafts, approved for production by you.",
  visuals: "Scene plans and generated or sourced imagery for each approved script.",
  audio: "Narration, music and mastering with the same narrator voice across niches.",
  video: "The edit: timeline, captions and the final rendered documentary.",
  shorts: "Vertical cut-downs made from approved long-form edits.",
  publishing: "Posting to platforms stays manual for now.",
};

const ATTENTION_PATTERN = /(await|review|approv|proposed|pending|needs)/;
const DONE_PATTERN = /(approved|rejected|completed|published|archived|reviewed|rendered|mastered|final)/;
const IN_FLIGHT_PATTERN = /(queued|running|processing|active|generating|rendering|draft)/;

type RequestState<T> = { data: T | null; error: string | null };
type ActivityFilter = "all" | "ai" | "system" | "issues";

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "The request could not be completed. Try again when the service is ready.";
}

function statusText(value: string | null | undefined): string {
  if (!value) return "Unknown";
  return value.replaceAll("_", " ");
}

function relativeTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  const seconds = Math.round((Date.now() - date.getTime()) / 1000);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" }).format(date);
}

function formatUptime(seconds: number | undefined): string {
  if (seconds === undefined) return "—";
  if (seconds < 3600) return `${Math.max(1, Math.round(seconds / 60))}m`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
  return `${Math.floor(seconds / 86400)}d ${Math.floor((seconds % 86400) / 3600)}h`;
}

function sumMatching(stage: PipelineStage, pattern: RegExp, exclude?: RegExp): number {
  return Object.entries(stage.by_status).reduce(
    (sum, [key, value]) => sum + (pattern.test(key) && !(exclude && exclude.test(key)) ? value : 0),
    0,
  );
}

function stageAttention(stage: PipelineStage): { count: number; statuses: string[] } {
  const statuses = Object.keys(stage.by_status).filter(
    (key) => ATTENTION_PATTERN.test(key) && !DONE_PATTERN.test(key),
  );
  return { count: statuses.reduce((sum, key) => sum + (stage.by_status[key] ?? 0), 0), statuses };
}

function stageStats(stage: PipelineStage) {
  const done = sumMatching(stage, DONE_PATTERN);
  const attention = stageAttention(stage).count;
  const inFlight = sumMatching(stage, IN_FLIGHT_PATTERN, DONE_PATTERN);
  const completion = stage.total ? Math.round((done / stage.total) * 100) : 0;
  return { done, attention, inFlight, completion };
}

function HealthOrb({ label, status, icon: Icon }: { label: string; status: string | undefined; icon: typeof Server }) {
  const good = status === "available";
  return (
    <div className={`mc-orb ${good ? "is-good" : status ? "is-bad" : ""}`}>
      <span className="mc-orb-ring"><Icon size={15} /></span>
      <span className="mc-orb-copy"><small>{label}</small><strong>{status ? (good ? "Online" : "Down") : "…"}</strong></span>
    </div>
  );
}

function ActivityRow({ item }: { item: ActivityItem }) {
  const good = item.status === "success" || item.status === "available";
  const failed = item.status === "failed" || Boolean(item.error_category);
  const Icon = item.kind === "ai_request" ? Sparkles : ShieldCheck;
  return (
    <li className={`mc-event ${failed ? "is-failed" : good ? "is-good" : ""}`}>
      <span className="mc-event-node"><Icon size={13} /></span>
      <div className="mc-event-body">
        <strong>{item.type.replaceAll("_", " ").replaceAll(".", " · ")}</strong>
        <span>
          {item.provider ? `${item.provider}${item.model ? ` / ${item.model}` : ""}` : item.kind === "audit_event" ? "System event" : "AI request"}
          {item.fallback_used ? " · fallback used" : ""}
        </span>
      </div>
      <div className="mc-event-meta">
        <span className="mc-event-status">{statusText(item.status)}</span>
        <time dateTime={item.created_at}>{relativeTime(item.created_at)}</time>
      </div>
    </li>
  );
}

export default function Dashboard() {
  const [navPinned, toggleNav] = useSidebarPinned();
  const [overview, setOverview] = useState<RequestState<SystemOverview>>({ data: null, error: null });
  const [pipelineState, setPipelineState] = useState<RequestState<DashboardPipeline>>({ data: null, error: null });
  const [activity, setActivity] = useState<RequestState<ActivityItem[]>>({ data: null, error: null });
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [nicheOpen, setNicheOpen] = useState(false);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [filter, setFilter] = useState<ActivityFilter>("all");

  const apply = useCallback((results: [PromiseSettledResult<SystemOverview>, PromiseSettledResult<DashboardPipeline>, PromiseSettledResult<{ items: ActivityItem[] }>]) => {
    const [overviewResult, pipelineResult, activityResult] = results;
    setOverview((current) => overviewResult.status === "fulfilled"
      ? { data: overviewResult.value, error: null }
      : { data: current.data, error: errorMessage(overviewResult.reason) });
    setPipelineState((current) => pipelineResult.status === "fulfilled"
      ? { data: pipelineResult.value, error: null }
      : { data: current.data, error: errorMessage(pipelineResult.reason) });
    setActivity((current) => activityResult.status === "fulfilled"
      ? { data: activityResult.value.items, error: null }
      : { data: current.data, error: errorMessage(activityResult.reason) });
    setLoading(false);
    setRefreshing(false);
  }, []);

  const load = useCallback(() => Promise.allSettled([getOverview(), getDashboardPipeline(), getActivity()]), []);

  const refresh = useCallback(async () => {
    setRefreshing(true);
    apply(await load());
  }, [apply, load]);

  useEffect(() => {
    let mounted = true;
    void load().then((results) => { if (mounted) apply(results); });
    const timer = window.setInterval(() => { void load().then((results) => { if (mounted) apply(results); }); }, 30000);
    return () => { mounted = false; window.clearInterval(timer); };
  }, [apply, load]);

  const system = overview.data;
  const status = system?.status;
  const pipeline = pipelineState.data;
  const niche = pipeline?.niche ?? null;
  const stages = useMemo(() => pipeline?.stages ?? [], [pipeline]);
  const productionStages = stages.filter((stage) => stage.key !== "publishing");

  const totals = useMemo(() => {
    return stages.reduce(
      (acc, stage) => {
        const stats = stageStats(stage);
        return {
          total: acc.total + stage.total,
          inFlight: acc.inFlight + stats.inFlight,
          attention: acc.attention + stats.attention,
          done: acc.done + stats.done,
        };
      },
      { total: 0, inFlight: 0, attention: 0, done: 0 },
    );
  }, [stages]);

  const queue = stages
    .map((stage) => ({ stage, ...stageAttention(stage) }))
    .filter((item) => item.count > 0);
  const bottleneck = productionStages.reduce<PipelineStage | null>((worst, stage) => {
    const count = stageAttention(stage).count;
    return count > 0 && (!worst || count > stageAttention(worst).count) ? stage : worst;
  }, null);
  const selected = stages.find((stage) => stage.key === selectedKey) ?? bottleneck ?? stages[0] ?? null;
  const selectedStats = selected ? stageStats(selected) : null;
  const selectedMax = selected ? Math.max(1, ...Object.values(selected.by_status)) : 1;
  const throughput = totals.total ? Math.round((totals.done / totals.total) * 100) : 0;

  const events = (activity.data ?? []).filter((item) => {
    if (filter === "ai") return item.kind === "ai_request";
    if (filter === "system") return item.kind === "audit_event";
    if (filter === "issues") return item.status === "failed" || Boolean(item.error_category);
    return true;
  });

  const nicheChip = niche
    ? niche.category_names.length
      ? `${niche.category_names.slice(0, 3).join(" · ")}${niche.category_names.length > 3 ? ` +${niche.category_names.length - 3}` : ""}`
      : niche.target_audience
    : null;

  return (
    <div className={`dashboard-shell mc-shell ${navPinned ? "nav-pinned" : "nav-hidden"}`}>
      <SidebarHotzone />
      <aside className="sidebar">
        <div className="brand-lockup">
          <div className="brand-mark"><Orbit size={22} strokeWidth={1.65} /></div>
          <div className="brand-copy"><span>NEURO</span><small>CONTENT AI</small></div>
        </div>
        <div className="sidebar-divider" />
        <p className="nav-section-label">WORKSPACE</p>
        <nav aria-label="Main navigation" className="main-navigation">
          {navigation.map((item) => {
            const Icon = item.icon;
            return (
              <Link
                aria-current={item.current ? "page" : undefined}
                className={`nav-link ${item.current ? "nav-link-current" : ""}`}
                href={item.href}
                key={item.name}
              >
                <Icon size={17} strokeWidth={1.8} /><span>{item.name}</span>
                {item.current ? <span className="nav-active-line" /> : null}
              </Link>
            );
          })}
        </nav>
        <div className="sidebar-bottom">
          <div className="phase-mark"><span className="phase-dot" /><span>RESEARCH → VIDEO LIVE</span></div>
          <div className="sidebar-version">{system ? `v${system.version}` : "Mission control"}</div>
        </div>
      </aside>

      <main className="main-content mc-main" id="overview">
        <header className="topbar">
          <SidebarToggle onToggle={toggleNav} pinned={navPinned} />
          <div className="topbar-focus">
            <span className="topbar-focus-label">CURRENT NICHE</span>
            {nicheChip ? (
              <span className="niche-chip" data-testid="niche-chip" title={niche?.target_audience}>{nicheChip}</span>
            ) : (
              <span className="niche-chip niche-chip-empty">No niche configured</span>
            )}
          </div>
          <div className="topbar-actions">
            <span className={`topbar-status ${status === "ready" ? "is-ready" : status === "degraded" ? "is-degraded" : ""}`} data-testid="platform-state">
              <span className={`status-dot ${status === "ready" ? "is-good" : status === "degraded" ? "is-bad" : ""}`} aria-hidden="true" />
              <span>{status ? (status === "ready" ? "All systems operational" : "System degraded") : loading ? "Checking system" : "System status unavailable"}</span>
            </span>
            <button aria-label="Refresh dashboard data" className="icon-button refresh-button" disabled={refreshing} onClick={() => void refresh()} type="button">
              <RefreshCw className={refreshing ? "spin" : ""} size={16} />
            </button>
          </div>
        </header>

        <div className="page-content mc-content">
          <section className="mc-hero" aria-label="Mission control">
            <div className="mc-hero-grid" aria-hidden="true" />
            <div className="mc-hero-copy">
              <p className="eyebrow">MISSION CONTROL <span className="eyebrow-rule" /></p>
              <h1>Production overview</h1>
              <p className="page-subtitle">Every stage from discovery to final cut, scoped to the niche you are working in.</p>
              <div className="mc-hero-actions">
                <button className="mc-niche-button" data-testid="niche-toggle" onClick={() => setNicheOpen((open) => !open)} type="button">
                  <Radar size={16} />
                  <span><small>ACTIVE NICHE</small><strong>{niche?.label ?? "Not set"}</strong></span>
                  <span className="mc-niche-action">{nicheOpen ? "Close" : "Switch"}</span>
                </button>
                <Link className="mc-ghost-button" href="/intelligence/opportunities"><Zap size={15} />Find opportunities</Link>
              </div>
            </div>
            <div className="mc-hero-gauge" aria-label={`Pipeline completion ${throughput}%`}>
              <div className="mc-gauge" style={{ "--mc-pct": `${throughput * 3.6}deg` } as CSSProperties}>
                <div className="mc-gauge-inner">
                  <strong>{throughput}<small>%</small></strong>
                  <span>items completed</span>
                </div>
              </div>
              <div className="mc-orbs">
                <HealthOrb icon={Server} label="API" status={system?.backend.status} />
                <HealthOrb icon={Database} label="Database" status={system?.database.status} />
                <HealthOrb icon={Cpu} label="Queue" status={system?.redis.status} />
                <div className="mc-uptime"><small>Uptime</small><strong>{formatUptime(system?.uptime_seconds)}</strong></div>
              </div>
            </div>
          </section>

          {nicheOpen ? (
            <section className="panel niche-drawer" aria-label="Switch niche">
              <p className="section-description">Pick a niche. Opportunities, competitors, trends, proposals and research all follow it. The narrator voice never changes.</p>
              <NicheSwitcher onSwitched={() => void refresh()} />
            </section>
          ) : null}

          {overview.error && !system ? (
            <div className="notice notice-error" role="alert"><AlertTriangle size={17} /><span>{overview.error}</span></div>
          ) : null}

          <section className="mc-kpis" aria-label="Key figures">
            <div className="mc-kpi"><span>IN PIPELINE</span><strong data-testid="kpi-total">{totals.total}</strong><em>items across {stages.length} stages</em></div>
            <div className="mc-kpi is-flow"><span>IN MOTION</span><strong>{totals.inFlight}</strong><em>queued, drafting or rendering</em></div>
            <div className={`mc-kpi ${totals.attention ? "is-alert" : ""}`}><span>NEEDS YOU</span><strong>{totals.attention}</strong><em>{bottleneck ? `most in ${bottleneck.label}` : "nothing waiting"}</em></div>
            <div className="mc-kpi is-done"><span>COMPLETED</span><strong>{totals.done}</strong><em>approved or finished</em></div>
          </section>

          <section className="panel mc-track-panel" aria-labelledby="track-heading">
            <div className="section-heading section-heading-compact">
              <div>
                <p className="eyebrow">PRODUCTION TRACK</p>
                <h2 id="track-heading">Discovery to final cut</h2>
              </div>
              <span className="mc-track-hint">Select a stage to inspect it</span>
            </div>
            {pipelineState.error && !pipeline ? (
              <div className="inline-error" role="alert"><AlertTriangle size={15} />{pipelineState.error}</div>
            ) : null}
            <ol className="mc-track" data-testid="pipeline-track">
              {stages.map((stage, index) => {
                const Icon = STAGE_ICONS[stage.key] ?? Sparkles;
                const stats = stageStats(stage);
                const isSelected = selected?.key === stage.key;
                const manual = stage.key === "publishing";
                return (
                  <li className="mc-track-step" key={stage.key}>
                    <button
                      aria-pressed={isSelected}
                      className={`mc-node ${isSelected ? "is-selected" : ""} ${stats.attention ? "has-alert" : ""} ${stats.inFlight ? "has-flow" : ""} ${manual ? "is-manual" : ""}`}
                      onClick={() => setSelectedKey(stage.key)}
                      type="button"
                    >
                      <span className="mc-node-ring" style={{ "--mc-pct": `${stats.completion * 3.6}deg` } as CSSProperties}>
                        <span className="mc-node-core"><Icon size={18} /></span>
                      </span>
                      <span className="mc-node-index">{String(index + 1).padStart(2, "0")}</span>
                      <span className="mc-node-label">{stage.label}</span>
                      <strong className="mc-node-total">{stage.total}</strong>
                      {stats.attention ? <span className="mc-node-badge">{stats.attention}</span> : null}
                    </button>
                    {index < stages.length - 1 ? <span className={`mc-link ${stats.inFlight || stats.done ? "is-live" : ""}`} aria-hidden="true"><i /></span> : null}
                  </li>
                );
              })}
              {!pipeline && loading ? <div className="pipeline-loading" aria-label="Loading pipeline"><span /><span /><span /></div> : null}
            </ol>

            {selected && selectedStats ? (
              <div className="mc-inspector" data-testid="stage-inspector">
                <div className="mc-inspector-head">
                  <div>
                    <p className="eyebrow">STAGE {String(stages.indexOf(selected) + 1).padStart(2, "0")}</p>
                    <h3>{selected.label}</h3>
                    <p>{STAGE_HINTS[selected.key] ?? ""}</p>
                  </div>
                  {selected.href ? (
                    <Link className="mc-open-stage" href={selected.href}>Open {selected.label}<ArrowRight size={14} /></Link>
                  ) : <span className="mc-manual-tag">Manual</span>}
                </div>
                <div className="mc-inspector-stats">
                  <div><small>Total</small><strong>{selected.total}</strong></div>
                  <div><small>In motion</small><strong>{selectedStats.inFlight}</strong></div>
                  <div><small>Needs you</small><strong>{selectedStats.attention}</strong></div>
                  <div><small>Completed</small><strong>{selectedStats.completion}%</strong></div>
                </div>
                {Object.keys(selected.by_status).length ? (
                  <ul className="mc-status-bars">
                    {Object.entries(selected.by_status).sort((a, b) => b[1] - a[1]).map(([key, value]) => (
                      <li key={key}>
                        <span>{statusText(key)}</span>
                        <span className="mc-bar"><i className={DONE_PATTERN.test(key) ? "is-done" : ATTENTION_PATTERN.test(key) ? "is-alert" : "is-flow"} style={{ width: `${Math.max(4, (value / selectedMax) * 100)}%` }} /></span>
                        <strong>{value}</strong>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="mc-empty-line">Nothing in this stage yet.</p>
                )}
              </div>
            ) : null}
          </section>

          <div className="mc-lower">
            <section className="panel mc-queue" aria-label="Needs your attention">
              <div className="section-heading section-heading-compact">
                <div>
                  <p className="eyebrow">NEXT ACTIONS</p>
                  <h2>Waiting on review</h2>
                </div>
                <span className={`attention-count ${totals.attention ? "" : "is-zero"}`} data-testid="attention-count">{totals.attention}</span>
              </div>
              {queue.length ? (
                <ul className="mc-queue-list">
                  {queue.map(({ stage, count, statuses }) => {
                    const Icon = STAGE_ICONS[stage.key] ?? Sparkles;
                    const body = (
                      <>
                        <span className="mc-queue-icon"><Icon size={16} /></span>
                        <span className="mc-queue-copy"><strong>{stage.label}</strong><small>{statuses.map(statusText).join(" · ")}</small></span>
                        <span className="mc-queue-count">{count}</span>
                        {stage.href ? <ArrowRight className="button-arrow" size={14} /> : null}
                      </>
                    );
                    return (
                      <li key={stage.key}>
                        {stage.href ? <Link className="mc-queue-item" href={stage.href}>{body}</Link> : <div className="mc-queue-item">{body}</div>}
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <div className="mc-empty"><CheckCircle2 size={22} /><strong>You are all caught up</strong><span>Run discovery to bring in new ideas for {niche?.label ?? "your niche"}.</span><Link className="mc-ghost-button" href="/intelligence/opportunities"><Zap size={14} />Open Opportunity Radar</Link></div>
              )}
            </section>

            <section className="panel mc-activity" aria-labelledby="activity-heading">
              <div className="section-heading section-heading-compact">
                <div>
                  <p className="eyebrow">LIVE FEED</p>
                  <h2 id="activity-heading">Recent activity</h2>
                </div>
                <div className="mc-filters" role="tablist" aria-label="Filter activity">
                  {(["all", "ai", "system", "issues"] as ActivityFilter[]).map((key) => (
                    <button aria-selected={filter === key} className={filter === key ? "is-active" : ""} key={key} onClick={() => setFilter(key)} role="tab" type="button">
                      {key === "all" ? "All" : key === "ai" ? "AI" : key === "system" ? "System" : "Issues"}
                    </button>
                  ))}
                </div>
              </div>
              {activity.error && !activity.data ? (
                <div className="activity-empty activity-empty-error"><CircleHelp size={20} /><strong>Activity unavailable</strong><span>{activity.error}</span></div>
              ) : loading && !activity.data ? (
                <div className="activity-loading" aria-label="Loading activity"><span /><span /><span /></div>
              ) : events.length ? (
                <ol className="mc-timeline">{events.map((item) => <ActivityRow item={item} key={item.id} />)}</ol>
              ) : (
                <div className="activity-empty"><Activity size={21} /><strong>No matching activity</strong><span>AI requests and system events appear here as the pipeline runs.</span></div>
              )}
              <div className="activity-footnote"><ShieldCheck size={14} /><span>Operational metadata only · prompt and response bodies are excluded.</span></div>
            </section>
          </div>

          <footer className="page-footer"><span>NEURO CONTENT AI</span><span>{niche?.label ?? "No niche"}</span><span>Human-approved at every stage</span></footer>
        </div>
      </main>
    </div>
  );
}
