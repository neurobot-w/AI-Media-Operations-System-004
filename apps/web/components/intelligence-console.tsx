"use client";

import { SidebarHotzone, SidebarToggle, useSidebarPinned } from "@/components/sidebar-toggle";
import NicheSwitcher from "@/components/niche-switcher";
import ProviderControls from "@/components/provider-controls";
import { DiscoveryPulse } from "@/components/discovery-pulse";
import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  AudioLines,
  BadgeCheck,
  BarChart3,
  CalendarClock,
  Check,
  ChevronRight,
  CircleHelp,
  Database,
  ExternalLink,
  FileCheck2,
  Filter,
  Film,
  Clapperboard,
  BookOpen,
  Gauge,
  Globe2,
  LoaderCircle,
  LockKeyhole,
  Orbit,
  Play,
  Plus,
  RefreshCw,
  Scissors,
  Search,
  Trash2,
  Send,
  Settings2,
  ShieldCheck,
  Sparkles,
  Tag,
  TrendingUp,
  Users,
  X,
  HardDrive,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import type { FormEvent, ReactNode } from "react";

import {
  ApiError,
  cancelDiscoveryRun,
  createCompetitor,
  deleteCompetitor,
  suggestCompetitors,
  createManualLead,
  createTaxonomyCategory,
  enqueueDiscovery,
  generateProposals,
  getCompetitorAnalysis,
  getDiscoveryRun,
  getIntelligenceStatus,
  getNicheConfiguration,
  getOpportunity,
  getScoringConfiguration,
  getSchedules,
  getTaxonomy,
  getUsageSummary,
  listCompetitorVideos,
  listCompetitors,
  listDiscoveryRuns,
  listOpportunities,
  listProposals,
  listSocialTrends,
  listTrends,
  refreshCompetitor,
  updateNicheConfiguration,
  updateProposal,
  updateSchedule,
  updateScoringConfiguration,
  updateTaxonomyCategory,
} from "@/lib/api";
import AudioProductionStudio from "@/components/audio-production-studio";
import ResearchStudio from "@/components/research-studio";
import ScriptStudio from "@/components/script-studio";
import { PublishQueuePanel } from "@/components/publish-queue-panel";
import { ReferenceStudio } from "@/components/reference-studio";
import { SectionProductionStudio } from "@/components/section-production-studio";
import { StorageStudio } from "@/components/storage-studio";
import PublishingStudio from "@/components/publishing-studio";
import GrowthIntelligenceStudio from "@/components/growth-intelligence-studio";
import ShortFormStudio from "@/components/short-form-studio";
import VideoEditingStudio from "@/components/video-editing-studio";
import VisualProductionStudio from "@/components/visual-production-studio";
import type {
  Competitor,
  CompetitorAnalysis,
  CompetitorSuggestionList,
  CompetitorVideo,
  DiscoveryRun,
  DiscoveryRunDetail,
  DimensionScore,
  NicheConfigurationUpdate,
  OpportunityDetail,
  Proposal,
  Schedule,
  TaxonomyCategory,
  TaxonomyCategoryInput,
  TrendItem,
} from "@/lib/types";

const navigation = [
  { section: "opportunities", name: "Opportunity Radar", icon: Search },
  { section: "competitors", name: "Competitor Observatory", icon: Users },
  { section: "trends", name: "Trend Explorer", icon: BarChart3 },
  { section: "proposals", name: "Proposal Review", icon: FileCheck2 },
  { section: "research", name: "Research Studio", icon: ShieldCheck },
  { section: "scripts", name: "Script Studio", icon: BookOpen },
  { section: "production", name: "Production Studio", icon: Film },
  { section: "shorts", name: "Short-Form Studio", icon: Scissors },
  { section: "publishing", name: "Publishing Studio", icon: Send },
  { section: "growth", name: "Growth Intelligence Studio", icon: TrendingUp },
  { section: "reference", name: "Reference Studio", icon: Clapperboard },
  { section: "storage", name: "Storage", icon: HardDrive },
  { section: "runs", name: "Discovery Runs", icon: Activity },
  { section: "settings", name: "Intelligence Settings", icon: Settings2 },
] as const;

// The Production Studio does the work of these three at once. They are no longer in the
// navigation; their pages stay reachable (the Production Studio links to them) because
// films made in them before still live there.
const earlierStudios = [
  { section: "visuals", name: "Visual Production Studio", icon: Film },
  { section: "audio", name: "Audio Production Studio", icon: AudioLines },
  { section: "video", name: "Video Editing Studio", icon: Play },
] as const;

type IntelligenceSection = (typeof navigation | typeof earlierStudios)[number]["section"];

const sectionMeta: Record<IntelligenceSection, { title: string; description: string }> = {
  opportunities: {
    title: "Opportunity Radar",
    description: "Review evidence-linked research opportunities and queue a discovery run.",
  },
  competitors: {
    title: "Competitor Observatory",
    description: "Track public channel and video metadata for a bounded competitor sample.",
  },
  trends: {
    title: "Trend Explorer",
    description: "Inspect persisted observations, time windows, and explicit data limitations.",
  },
  proposals: {
    title: "Proposal Review",
    description: "Develop documentary research briefs and keep every approval under human control.",
  },
  research: {
    title: "Research Studio",
    description: "Build bounded, provenance-aware dossiers from human-approved Phase 2 proposals.",
  },
  scripts: {
    title: "Script Studio",
    description: "Develop evidence-linked documentary narration with durable checkpoints and required human approvals.",
  },
  visuals: {
    title: "Visual Production Studio",
    description: "Plan rights-aware visual assets and scene-level previews from approved Phase 4 scripts.",
  },
  audio: {
    title: "Audio Production Studio",
    description:
      "Prepare narration, audition voices, and master a loudness-controlled programme with human review at every step.",
  },
  video: {
    title: "Video Editing Studio",
    description:
      "Assemble frame-accurate documentary timelines, render with validated FFmpeg pipelines, and keep final approval strictly human.",
  },
  shorts: {
    title: "Short-Form Production Studio",
    description:
      "Discover, script, adapt, render, and review vertical cuts of completed documentaries — publishing stays out of scope.",
  },
  storage: {
    title: "Storage",
    description:
      "See what fills the disk and delete old visuals, audio, final videos, scripts and dossiers to make room for the next production.",
  },
  production: {
    title: "Production Studio",
    description:
      "Pictures, sound and editing in one place: produce the documentary one section at a time, approve each one, then take the finished film with its thumbnails, titles and captions on to short-form and publishing.",
  },
  reference: {
    title: "Reference Studio",
    description:
      "Analyse a reference documentary frame by frame, review what was measured, and approve the style profile that directs visuals, captions, pacing and QC.",
  },
  growth: {
    title: "Growth Intelligence Studio",
    description:
      "Analyse platform performance with governed metrics, baselines, evidence-backed diagnostics, approval-gated experiments and reversible learnings — unavailable data is shown honestly, never as zero.",
  },
  publishing: {
    title: "Publishing & Distribution Studio",
    description:
      "Plan when the final video and its shorts go out on each platform, with the thumbnail and caption ready to post. No outside service or key.",
  },
  runs: {
    title: "Discovery Runs",
    description: "Monitor queued work, persisted stages, cancellation, and safe error summaries.",
  },
  settings: {
    title: "Intelligence Settings",
    description: "Configure the research niche, scoring method, schedules, and connector boundaries.",
  },
};

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "The request could not be completed. Check the service status and try again.";
}

function useRemote<T>(loader: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [settledRevision, setSettledRevision] = useState(-1);
  const [revision, setRevision] = useState(0);
  const loading = settledRevision !== revision;

  useEffect(() => {
    let active = true;
    void loader()
      .then((result) => {
        if (active) {
          setData(result);
          setError(null);
        }
      })
      .catch((reason: unknown) => {
        if (active) setError(errorMessage(reason));
      })
      .finally(() => {
        if (active) setSettledRevision(revision);
      });
    return () => {
      active = false;
    };
  }, [loader, revision]);

  const refresh = useCallback(() => setRevision((value) => value + 1), []);

  useEffect(() => {
    const refreshFromShell = () => refresh();
    window.addEventListener("intelligence-refresh", refreshFromShell);
    return () => window.removeEventListener("intelligence-refresh", refreshFromShell);
  }, [refresh]);

  return { data, error, loading, refresh };
}

function formatDate(value: string | null | undefined): string {
  if (!value) return "Not available";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Not available";
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

function formatCount(value: number | null | undefined): string {
  return value === null || value === undefined || !Number.isFinite(value)
    ? "Not available"
    : new Intl.NumberFormat().format(value);
}

function formatScore(value: number | null | undefined): string {
  return value === null || value === undefined ? "Not scored" : `${Math.round(value)} / 100`;
}

function numberValue(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function stringValue(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function statusLabel(value: string): string {
  return value.replaceAll("_", " ");
}

function ActiveNicheBadge() {
  const [label, setLabel] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    const load = () => {
      void getNicheConfiguration()
        .then((config) => { if (active) setLabel(config.niche_label); })
        .catch(() => undefined);
    };
    load();
    window.addEventListener("niche-switched", load);
    return () => { active = false; window.removeEventListener("niche-switched", load); };
  }, []);
  if (!label) return null;
  return (
    <span className="niche-scope-badge" data-testid="niche-scope-badge" title="Every section shows data for this niche only">
      <span className="niche-scope-dot" />Niche · {label}
    </span>
  );
}

function AppShell({
  section,
  children,
  onRefresh,
  refreshing = false,
}: {
  section: IntelligenceSection;
  children: ReactNode;
  onRefresh?: () => void;
  refreshing?: boolean;
}) {
  const [navPinned, toggleNav] = useSidebarPinned();
  const meta = sectionMeta[section];
  const isVideo = section === "video";
  const isShorts = section === "shorts";
  const isAudio = section === "audio";
  const isScripts = section === "scripts";
  const isResearch = section === "research";
  const phaseMark = isShorts
    ? "PHASE 08 · SHORT-FORM PRODUCTION"
    : isVideo
      ? "PHASE 07 · VIDEO EDITING"
    : isAudio
      ? "PHASE 06 · AUDIO PRODUCTION"
    : isScripts
      ? "PHASE 04 · DOCUMENTARY WRITING"
      : isResearch
        ? "PHASE 03 · RESEARCH"
        : "PHASE 02 · INTELLIGENCE";
  const environmentTag = isShorts
    ? "PHASE 08 SHORT-FORM"
    : isVideo
      ? "PHASE 07 VIDEO EDITING"
    : isAudio
      ? "PHASE 06 AUDIO PRODUCTION"
    : isScripts
      ? "PHASE 04 DOCUMENTARY WRITING"
      : isResearch
        ? "PHASE 03 RESEARCH"
        : "INTELLIGENCE DEPARTMENT";
  const departmentEyebrow = isShorts
    ? "SHORT-FORM CONTENT DEPARTMENT"
    : isVideo
      ? "VIDEO EDITING DEPARTMENT"
    : isAudio
      ? "AUDIO PRODUCTION DEPARTMENT"
    : isScripts
      ? "DOCUMENTARY WRITING DEPARTMENT"
      : isResearch
        ? "RESEARCH DEPARTMENT"
        : "INTELLIGENCE DEPARTMENT";
  const reviewState = isShorts
    ? "Human approval required"
    : isVideo
      ? "Human approval required"
    : isAudio
      ? "Human listening required"
    : isScripts
      ? "Human approvals required"
      : "Human-reviewed research";
  const footerScope = isShorts
    ? "PHASE 08 · NO PUBLISHING, UPLOADING, OR SCHEDULING"
    : isVideo
      ? "PHASE 07 · NO PUBLISHING, UPLOADS, OR VERTICAL REFRAMING"
    : isAudio
      ? "PHASE 06 · GENERATION IS OPT-IN AND RIGHTS-GATED"
    : isScripts
      ? "PHASE 04 · NO MEDIA GENERATION OR PUBLISHING"
      : isResearch
        ? "PHASE 03 · NO SCRIPT OR MEDIA PRODUCTION"
        : "PHASE 02 · NOT PRODUCTION AUTHORIZATION";
  return (
    <div className={`dashboard-shell intelligence-shell ${navPinned ? "nav-pinned" : "nav-hidden"}`}>
      <SidebarHotzone />
      <aside className="sidebar">
        <div className="brand-lockup">
          <div className="brand-mark"><Orbit size={22} strokeWidth={1.65} /></div>
          <div className="brand-copy"><span>NEURO</span><small>DOCUMENTARY AI</small></div>
        </div>
        <div className="sidebar-divider" />
        <p className="nav-section-label">WORKSPACE</p>
        <nav aria-label="Main navigation" className="main-navigation">
          <Link className="nav-link" href="/">
            <Gauge size={17} strokeWidth={1.8} /><span>Mission Control</span>
          </Link>
        </nav>
        <p className="nav-section-label intel-nav-label">INTELLIGENCE</p>
        <nav aria-label="Intelligence navigation" className="main-navigation">
          {navigation.map((item) => {
            const Icon = item.icon;
            const active = item.section === section;
            return (
              <Link
                aria-current={active ? "page" : undefined}
                className={`nav-link ${active ? "nav-link-current" : ""}`}
                href={`/intelligence/${item.section}`}
                key={item.section}
              >
                <Icon size={17} strokeWidth={1.8} />
                <span>{item.name}</span>
                {active ? <span className="nav-active-line" /> : null}
              </Link>
            );
          })}
        </nav>
        <div className="sidebar-bottom">
          <div className="phase-mark"><span className="phase-dot" /><span>{phaseMark}</span></div>
          <div className="sidebar-version">Evidence first · human reviewed</div>
        </div>
      </aside>

      <main className="main-content intelligence-main">
        <header className="topbar">
          <SidebarToggle onToggle={toggleNav} pinned={navPinned} />
          <div className="breadcrumb">
            <Link href="/">Workspace</Link><ChevronRight size={14} /><strong>{meta.title}</strong>
          </div>
          <div className="topbar-actions">
            <ActiveNicheBadge />
            <span className="environment-tag"><span />{environmentTag}</span>
            {onRefresh ? (
              <button
                aria-label={`Refresh ${meta.title.toLowerCase()}`}
                className="icon-button refresh-button"
                disabled={refreshing}
                onClick={onRefresh}
                type="button"
              >
                <RefreshCw className={refreshing ? "spin" : ""} size={16} />
              </button>
            ) : null}
          </div>
        </header>
        <div className="page-content">
          <section className="page-heading intelligence-page-heading">
            <div>
              <p className="eyebrow">{departmentEyebrow} <span className="eyebrow-rule" /></p>
              <h1>{meta.title}</h1>
              <p className="page-subtitle">{meta.description}</p>
            </div>
            <div className="platform-state platform-ready">
              <span className="status-dot is-good" aria-hidden="true" />
              <span>{reviewState}</span>
            </div>
          </section>
          {children}
          <footer className="page-footer intelligence-footer">
            <span>PUBLIC / USER-SUPPLIED EVIDENCE ONLY</span>
            <span>ESTIMATES ARE LABELED · UNKNOWN IS NOT ZERO</span>
            <span>{footerScope}</span>
          </footer>
        </div>
      </main>
    </div>
  );
}

function Panel({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <section className={`panel intel-panel ${className}`}>{children}</section>;
}

function PanelHeading({
  eyebrow,
  title,
  description,
  action,
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="section-heading intel-panel-heading">
      <div>
        {eyebrow ? <p className="eyebrow">{eyebrow}</p> : null}
        <h2>{title}</h2>
        {description ? <p className="section-description">{description}</p> : null}
      </div>
      {action ? <div className="intel-heading-action">{action}</div> : null}
    </div>
  );
}

function Notice({
  message,
  tone = "info",
  onDismiss,
}: {
  message: string;
  tone?: "info" | "success" | "error";
  onDismiss?: () => void;
}) {
  const Icon = tone === "error" ? AlertTriangle : tone === "success" ? Check : CircleHelp;
  return (
    <div className={`intel-notice intel-notice-${tone}`} role={tone === "error" ? "alert" : "status"}>
      <Icon size={16} />
      <span>{message}</span>
      {onDismiss ? (
        <button aria-label="Dismiss message" className="intel-dismiss" onClick={onDismiss} type="button">
          <X size={15} />
        </button>
      ) : null}
    </div>
  );
}

function EmptyState({
  title,
  description,
  icon: Icon = CircleHelp,
}: {
  title: string;
  description: string;
  icon?: typeof CircleHelp;
}) {
  return (
    <div className="intel-empty">
      <span><Icon size={19} /></span>
      <strong>{title}</strong>
      <p>{description}</p>
    </div>
  );
}

function StatusPill({ value }: { value: string }) {
  const tone = ["completed", "approved", "available", "success", "saved"].includes(value)
    ? "good"
    : ["failed", "rejected", "unavailable", "cancelled"].includes(value)
      ? "bad"
      : "neutral";
  return <span className={`intel-pill intel-pill-${tone}`}>{statusLabel(value)}</span>;
}

function LoadingRows({ count = 3 }: { count?: number }) {
  return (
    <div aria-label="Loading" className="intel-loading" role="status">
      {Array.from({ length: count }, (_, index) => <span key={index} />)}
    </div>
  );
}

function SourceLinks({ sources }: { sources: Array<{ id: string; title: string; publisher: string; source_type: string; original_url: string | null; excerpt?: string | null; is_manual?: boolean }> }) {
  if (!sources.length) {
    return <p className="intel-muted">No persisted sources are linked to this item yet.</p>;
  }
  return (
    <ul className="intel-source-list">
      {sources.map((source) => (
        <li key={source.id}>
          <div>
            <strong>{source.title}</strong>
            <span>{source.publisher || "Publisher not recorded"} · {statusLabel(source.source_type)}{source.is_manual ? " · user supplied" : ""}</span>
            {source.excerpt ? <p>{source.excerpt}</p> : null}
          </div>
          {source.original_url ? (
            <a aria-label={`Open source: ${source.title}`} href={source.original_url} rel="noreferrer" target="_blank">
              <ExternalLink size={14} />
            </a>
          ) : <span className="intel-no-url">No URL</span>}
        </li>
      ))}
    </ul>
  );
}

function OpportunityRadar() {
  const [categorySlug, setCategorySlug] = useState("");
  const [eligibleOnly, setEligibleOnly] = useState(false);
  const loadOpportunities = useCallback(
    () => listOpportunities({
      limit: 50,
      categorySlug: categorySlug || undefined,
      rankingEligibleOnly: eligibleOnly,
    }),
    [categorySlug, eligibleOnly],
  );
  const opportunities = useRemote(loadOpportunities);
  const loadTaxonomy = useCallback(() => getTaxonomy(), []);
  const taxonomy = useRemote(loadTaxonomy);
  const [leadTitle, setLeadTitle] = useState("");
  const [leadAngle, setLeadAngle] = useState("");
  const [leadSourceUrl, setLeadSourceUrl] = useState("");
  const [eventDate, setEventDate] = useState("");
  const [query, setQuery] = useState("");
  const [includeYoutube, setIncludeYoutube] = useState(false);
  const [includeCompetitors, setIncludeCompetitors] = useState(true);
  const [includeProposals, setIncludeProposals] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState<{ tone: "success" | "error"; message: string } | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detailResult, setDetailResult] = useState<{
    id: string;
    data?: OpportunityDetail;
    error?: string;
  } | null>(null);
  const detail = detailResult?.id === selectedId ? detailResult.data ?? null : null;
  const detailError = detailResult?.id === selectedId ? detailResult.error ?? null : null;
  const detailLoading = selectedId !== null && detailResult?.id !== selectedId;

  useEffect(() => {
    if (!selectedId) return;
    let active = true;
    void getOpportunity(selectedId)
      .then((result) => { if (active) setDetailResult({ id: selectedId, data: result }); })
      .catch((reason: unknown) => {
        if (active) setDetailResult({ id: selectedId, error: errorMessage(reason) });
      });
    return () => { active = false; };
  }, [selectedId]);

  async function handleQueueRun(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const title = leadTitle.trim();
    const explicitQuery = query.trim();
    if (!title && !explicitQuery) {
      setFeedback({ tone: "error", message: "Add a research lead or an explicit search query before queueing a run." });
      return;
    }
    setSubmitting(true);
    setFeedback(null);
    try {
      const result = await enqueueDiscovery({
        manual_topics: title
          ? [{
              title,
              category_slug: categorySlug || undefined,
              angle: leadAngle.trim() || undefined,
              source_url: leadSourceUrl.trim() || undefined,
              event_date: eventDate ? new Date(`${eventDate}T00:00:00Z`).toISOString() : undefined,
            }]
          : [],
        explicit_queries: explicitQuery ? [explicitQuery] : [],
        include_youtube_signals: includeYoutube,
        include_competitor_analysis: includeCompetitors,
        include_proposals: includeProposals,
      });
      setFeedback({
        tone: "success",
        message: `Discovery run ${result.id} is ${statusLabel(result.status)}. Open Discovery Runs to monitor persisted progress.`,
      });
      opportunities.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setSubmitting(false);
    }
  }

  function toggleDetails(id: string) {
    setSelectedId((current) => current === id ? null : id);
  }

  return (
    <div className="intel-page-grid">
      <div className="intel-main-column">
        {opportunities.error ? <Notice message={opportunities.error} tone="error" onDismiss={opportunities.refresh} /> : null}
        {feedback ? <Notice message={feedback.message} tone={feedback.tone} onDismiss={() => setFeedback(null)} /> : null}
        <Panel>
          <PanelHeading
            eyebrow="RANKED RESEARCH CANDIDATES"
            title="Evidence-linked opportunities"
            description="Scores are decision support, not view forecasts. Ineligible or unknown dimensions remain visible rather than being treated as zero."
            action={(
              <div className="intel-filter-row">
                <label className="intel-select-label">
                  <Filter size={14} />
                  <span className="sr-only">Filter by category</span>
                  <select aria-label="Filter by category" onChange={(event) => setCategorySlug(event.target.value)} value={categorySlug}>
                    <option value="">All categories</option>
                    {(taxonomy.data?.items ?? []).filter((item) => item.enabled).map((item) => (
                      <option key={item.slug} value={item.slug}>{item.name}</option>
                    ))}
                  </select>
                </label>
                <label className="intel-checkbox-label">
                  <input checked={eligibleOnly} onChange={(event) => setEligibleOnly(event.target.checked)} type="checkbox" />
                  Eligible only
                </label>
              </div>
            )}
          />
          {opportunities.loading && !opportunities.data ? <LoadingRows /> : null}
          {!opportunities.loading && opportunities.data?.items.length === 0 ? (
            <EmptyState
              icon={Search}
              title="No opportunity records match this view"
              description="Queue a discovery run with a topic or query. Results may be limited by connector configuration and available evidence."
            />
          ) : null}
          <div className="opportunity-list">
            {(opportunities.data?.items ?? []).map((item) => {
              const category = taxonomy.data?.items.find((value) => value.slug === item.category_slug);
              const isOpen = selectedId === item.id;
              return (
                <article className={`opportunity-card ${isOpen ? "opportunity-card-open" : ""}`} key={item.id}>
                  <div className="opportunity-card-main">
                    <div className="opportunity-card-copy">
                      <div className="intel-meta-line">
                        <span className="intel-category"><Tag size={12} />{category?.name ?? item.category_slug ?? "Uncategorised"}</span>
                        <span>{item.evidence_count} linked source{item.evidence_count === 1 ? "" : "s"}</span>
                        <span>{formatDate(item.discovered_at)}</span>
                      </div>
                      <h3>{item.working_title}</h3>
                      <p>{item.story_angle || item.rationale || "No angle has been recorded yet."}</p>
                      <div className="intel-tag-row">
                        <StatusPill value={item.momentum_status} />
                        <span className="intel-tag">{statusLabel(item.confidence)} confidence</span>
                        <span className="intel-tag">{Math.round(item.data_completeness * 100)}% data completeness</span>
                        {item.trend_types.slice(0, 3).map((trend) => <span className="intel-tag intel-tag-green" key={trend}>{statusLabel(trend)}</span>)}
                      </div>
                    </div>
                    <div className="opportunity-score">
                      <strong>{formatScore(item.score)}</strong>
                      <span>{item.ranking_eligible ? "Ranking eligible" : "Evidence threshold not met"}</span>
                      <button aria-expanded={isOpen} className="intel-text-button" onClick={() => toggleDetails(item.id)} type="button">
                        {isOpen ? "Hide evidence" : "View evidence"}<ArrowRight size={13} />
                      </button>
                    </div>
                  </div>
                  {isOpen ? (
                    <div className="opportunity-detail">
                      {detailLoading ? <LoadingRows count={2} /> : null}
                      {detailError ? <Notice message={detailError} tone="error" /> : null}
                      {detail?.id === item.id ? (
                        <>
                          <div className="detail-summary-grid">
                            <div><span>Run state</span><strong>{statusLabel(detail.run_status)}</strong></div>
                            <div><span>Duplicate cluster</span><strong>{detail.duplicate_cluster.candidate_count} related candidate{detail.duplicate_cluster.candidate_count === 1 ? "" : "s"}</strong></div>
                            <div><span>Event date</span><strong>{detail.event_date ? formatDate(detail.event_date) : "Not recorded"}</strong></div>
                          </div>
                          {detail.rationale ? <p className="intel-detail-copy">{detail.rationale}</p> : null}
                          <h4>Scoring dimensions</h4>
                          <div className="dimension-grid">
                            {Object.entries(detail.dimensions).map(([name, dimension]) => (
                              <DimensionCard dimension={dimension} key={name} name={name} />
                            ))}
                          </div>
                          <h4>Source provenance</h4>
                          <SourceLinks sources={detail.sources} />
                        </>
                      ) : null}
                    </div>
                  ) : null}
                </article>
              );
            })}
          </div>
        </Panel>
      </div>

      <div className="intel-side-column">
        <Panel className="intel-sticky-panel">
          <PanelHeading eyebrow="USER-INITIATED" title="Queue discovery" description="A run can use the supplied lead, explicit query, and enabled public-data connectors." />
          <form className="intel-form" onSubmit={(event) => void handleQueueRun(event)}>
            <label>
              Research lead <span>optional if a query is provided</span>
              <input maxLength={500} onChange={(event) => setLeadTitle(event.target.value)} placeholder="e.g. How the Suez Canal reshaped trade routes" value={leadTitle} />
            </label>
            <label>
              Category
              <select onChange={(event) => setCategorySlug(event.target.value)} value={categorySlug}>
                <option value="">Auto-classify</option>
                {(taxonomy.data?.items ?? []).filter((item) => item.enabled).map((item) => (
                  <option key={item.slug} value={item.slug}>{item.name}</option>
                ))}
              </select>
            </label>
            <label>
              Story angle <span>optional</span>
              <textarea maxLength={1200} onChange={(event) => setLeadAngle(event.target.value)} placeholder="What question should research investigate?" rows={3} value={leadAngle} />
            </label>
            <label>
              User-supplied source URL <span>optional, treated as unverified input</span>
              <input maxLength={2000} onChange={(event) => setLeadSourceUrl(event.target.value)} placeholder="https://…" type="url" value={leadSourceUrl} />
            </label>
            <label>
              Explicit search query <span>optional</span>
              <input maxLength={500} onChange={(event) => setQuery(event.target.value)} placeholder="e.g. Suez Canal archival trade records" value={query} />
            </label>
            <label>
              Event date <span>optional context, not verification</span>
              <input onChange={(event) => setEventDate(event.target.value)} type="date" value={eventDate} />
            </label>
            <div className="intel-checkbox-stack">
              <label className="intel-checkbox-label"><input checked={includeYoutube} onChange={(event) => setIncludeYoutube(event.target.checked)} type="checkbox" /> Include YouTube public metadata</label>
              <label className="intel-checkbox-label"><input checked={includeCompetitors} onChange={(event) => setIncludeCompetitors(event.target.checked)} type="checkbox" /> Compare tracked competitors</label>
              <label className="intel-checkbox-label"><input checked={includeProposals} onChange={(event) => setIncludeProposals(event.target.checked)} type="checkbox" /> Draft a proposal in this run</label>
            </div>
            <p className="intel-form-note"><LockKeyhole size={13} />Queueing may use configured external providers and quotas. Proposal drafting uses the configured language model.</p>
            <button className="primary-button intel-primary-button" disabled={submitting} type="submit">
              {submitting ? <LoaderCircle className="spin" size={15} /> : <Play size={15} />}
              {submitting ? "Queueing run…" : "Queue research run"}
            </button>
          </form>
        </Panel>
        <div className="intel-boundary-note">
          <ShieldCheck size={15} />
          <span>Search snippets, platform metadata, and manual leads are not primary-source verification. Validate claims before editorial use.</span>
        </div>
      </div>
    </div>
  );
}

function DimensionCard({ name, dimension }: { name: string; dimension: DimensionScore }) {
  return (
    <div className="dimension-card">
      <div><strong>{statusLabel(name)}</strong><span>{dimension.weight}% weight</span></div>
      <p>{dimension.value === null ? "Unknown" : `${Math.round(dimension.value)} / 100`} · {statusLabel(dimension.basis)}</p>
      <small>{dimension.reason}</small>
    </div>
  );
}

function CompetitorObservatory() {
  const loadCompetitors = useCallback(() => listCompetitors({ limit: 100 }), []);
  const competitors = useRemote(loadCompetitors);
  const [channelUrl, setChannelUrl] = useState("");
  const [channelName, setChannelName] = useState("");
  const [category, setCategory] = useState("");
  const [priority, setPriority] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ tone: "success" | "error"; message: string } | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [suggestions, setSuggestions] = useState<CompetitorSuggestionList | null>(null);
  const [suggesting, setSuggesting] = useState(false);
  const [addingUrl, setAddingUrl] = useState<string | null>(null);
  const [detailResult, setDetailResult] = useState<{
    id: string;
    videos?: CompetitorVideo[];
    analysis?: CompetitorAnalysis;
    error?: string;
  } | null>(null);
  const detailLoading = selectedId !== null && detailResult?.id !== selectedId;
  const detailError = detailResult?.id === selectedId ? detailResult.error ?? null : null;
  const videos = detailResult?.id === selectedId ? detailResult.videos ?? [] : [];
  const analysis = detailResult?.id === selectedId ? detailResult.analysis ?? null : null;

  useEffect(() => {
    if (!selectedId) return;
    let active = true;
    void Promise.all([
      listCompetitorVideos(selectedId, { limit: 30 }),
      getCompetitorAnalysis(selectedId),
    ])
      .then(([videoPage, analysisResult]) => {
        if (active) setDetailResult({ id: selectedId, videos: videoPage.items, analysis: analysisResult });
      })
      .catch((reason: unknown) => {
        if (active) setDetailResult({ id: selectedId, error: errorMessage(reason) });
      });
    return () => { active = false; };
  }, [selectedId]);

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setFeedback(null);
    try {
      const result = await createCompetitor({
        channel_url: channelUrl.trim(),
        name: channelName.trim() || undefined,
        category: category.trim() || suggestions?.niche_label || "Uncategorised",
        priority,
      });
      setChannelUrl("");
      setChannelName("");
      setPriority(false);
      setFeedback({ tone: "success", message: `${result.name} was added to the tracked watchlist.` });
      competitors.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setSubmitting(false);
    }
  }

  async function handleRemove(competitorId: string, name: string) {
    if (!window.confirm(`Stop tracking ${name}? Its stored video sample is removed too.`)) return;
    setBusyId(competitorId);
    setFeedback(null);
    try {
      await deleteCompetitor(competitorId);
      if (selectedId === competitorId) setSelectedId(null);
      setFeedback({ tone: "success", message: `${name} was removed from the watchlist.` });
      competitors.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setBusyId(null);
    }
  }

  async function handleSuggest() {
    setSuggesting(true);
    setFeedback(null);
    try {
      setSuggestions(await suggestCompetitors());
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setSuggesting(false);
    }
  }

  async function handleAddSuggestion(url: string, name: string) {
    setAddingUrl(url);
    setFeedback(null);
    try {
      await createCompetitor({ channel_url: url, name, category: suggestions?.niche_label ?? "Uncategorised" });
      setSuggestions((current) => current ? { ...current, items: current.items.filter((item) => item.channel_url !== url) } : current);
      setFeedback({ tone: "success", message: `${name} was added to the watchlist.` });
      competitors.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setAddingUrl(null);
    }
  }

  async function handleRefresh(competitorId: string) {
    setBusyId(competitorId);
    setFeedback(null);
    try {
      const result = await refreshCompetitor(competitorId);
      setFeedback({ tone: "success", message: `Public metadata refreshed for ${result.name}.` });
      competitors.refresh();
      if (selectedId === competitorId) setSelectedId(null);
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="intel-page-grid">
      <div className="intel-main-column">
        {competitors.error ? <Notice message={competitors.error} tone="error" onDismiss={competitors.refresh} /> : null}
        {feedback ? <Notice message={feedback.message} tone={feedback.tone} onDismiss={() => setFeedback(null)} /> : null}
        <Panel>
          <PanelHeading
            eyebrow="TRACKED CHANNELS"
            title="Competitor watchlist"
            description="Only public channel and video fields returned by the official API are shown. Missing metrics stay unavailable."
            action={<span className="activity-count">{competitors.data?.count ?? 0}</span>}
          />
          {competitors.loading && !competitors.data ? <LoadingRows /> : null}
          {!competitors.loading && competitors.data?.items.length === 0 ? (
            <EmptyState icon={Users} title="No tracked channels in this niche yet" description="Find channels for the active niche, or add a public YouTube channel URL yourself." />
          ) : null}
          <div className="competitor-list">
            {(competitors.data?.items ?? []).map((competitor) => (
              <CompetitorCard
                competitor={competitor}
                detailOpen={selectedId === competitor.id}
                key={competitor.id}
                onDetails={() => setSelectedId((current) => current === competitor.id ? null : competitor.id)}
                onRefresh={() => void handleRefresh(competitor.id)}
                onRemove={() => void handleRemove(competitor.id, competitor.name)}
                refreshing={busyId === competitor.id}
              />
            ))}
          </div>
          {selectedId ? (
            <div className="competitor-detail">
              {detailLoading ? <LoadingRows count={2} /> : null}
              {detailError ? <Notice message={detailError} tone="error" /> : null}
              {analysis ? (
                <>
                  <div className="detail-heading-row">
                    <div><p className="eyebrow">PUBLIC SAMPLE ANALYSIS</p><h3>{analysis.sample_size} tracked video records</h3></div>
                    <StatusPill value={analysis.sample_size ? "available" : "insufficient_history"} />
                  </div>
                  <div className="metric-strip">
                    <Metric label="Median views" value={formatCount(analysis.median_views)} />
                    <Metric label="Median likes" value={formatCount(analysis.median_likes)} />
                    <Metric label="Median comments" value={formatCount(analysis.median_comments)} />
                  </div>
                  {analysis.repeated_subjects.length ? <TagList title="Repeated subjects in tracked sample" values={analysis.repeated_subjects} /> : null}
                  {analysis.differentiation_angles.length ? <TagList title="Potential research differentiation" values={analysis.differentiation_angles} /> : null}
                  <h4>Tracked videos</h4>
                  <VideoTable videos={videos} />
                  <p className="intel-disclaimer">Public metadata sample only. View-age rates are estimates; no private audience analytics or platform-wide market coverage is available.</p>
                </>
              ) : null}
            </div>
          ) : null}
        </Panel>
      </div>
      <div className="intel-side-column">
        <Panel>
          <PanelHeading eyebrow="NICHE DISCOVERY" title="Find competitors in this niche" description="Searches recent YouTube uploads for the active niche and groups them by channel." />
          <button className="primary-button intel-primary-button" data-testid="suggest-competitors" disabled={suggesting} onClick={() => void handleSuggest()} type="button">
            {suggesting ? <LoaderCircle className="spin" size={15} /> : <Search size={15} />}
            {suggesting ? "Searching…" : "Find niche competitors"}
          </button>
          {suggestions?.message ? <p className="intel-muted suggestion-message">{suggestions.message}</p> : null}
          {suggestions?.items.length ? (
            <ul className="competitor-suggestions">
              {suggestions.items.map((item) => (
                <li key={item.channel_id}>
                  <div>
                    <strong>{item.name}</strong>
                    <span className="intel-muted">{item.matched_videos} matching uploads · {formatCount(item.subscriber_count)} subscribers</span>
                  </div>
                  <button className="intel-secondary-button" disabled={addingUrl === item.channel_url} onClick={() => void handleAddSuggestion(item.channel_url, item.name)} type="button">
                    {addingUrl === item.channel_url ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />}Track
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </Panel>
        <Panel>
          <PanelHeading eyebrow="WATCHLIST MANAGEMENT" title="Add a competitor" description="Add a public channel URL; metadata refresh is a separate action." />
          <form className="intel-form" onSubmit={(event) => void handleCreate(event)}>
            <label>Public YouTube channel URL<input autoComplete="url" onChange={(event) => setChannelUrl(event.target.value)} placeholder="https://www.youtube.com/@channel" required type="url" value={channelUrl} /></label>
            <label>Display name <span>optional</span><input maxLength={300} onChange={(event) => setChannelName(event.target.value)} placeholder="Channel name" value={channelName} /></label>
            <label>Research category <span>optional</span><input maxLength={120} onChange={(event) => setCategory(event.target.value)} placeholder="Defaults to the active niche" value={category} /></label>
            <label className="intel-checkbox-label"><input checked={priority} onChange={(event) => setPriority(event.target.checked)} type="checkbox" /> Mark as a priority channel</label>
            <button className="primary-button intel-primary-button" disabled={submitting} type="submit">
              {submitting ? <LoaderCircle className="spin" size={15} /> : <Plus size={15} />}
              {submitting ? "Adding channel…" : "Add to watchlist"}
            </button>
          </form>
        </Panel>
        <Panel className="intel-boundary-panel">
          <PanelHeading eyebrow="DATA BOUNDARY" title="What these indicators mean" />
          <ul className="intel-bullet-list">
            <li>Public API fields only; missing view, like, or comment counts are not inferred.</li>
            <li>Per-day rates are derived from public counts and publication dates, not creator analytics.</li>
            <li>Competitor absence in this sample is not evidence of a platform-wide content gap.</li>
          </ul>
        </Panel>
      </div>
    </div>
  );
}

function CompetitorCard({
  competitor,
  detailOpen,
  refreshing,
  onRefresh,
  onRemove,
  onDetails,
}: {
  competitor: Competitor;
  detailOpen: boolean;
  refreshing: boolean;
  onRefresh: () => void;
  onRemove: () => void;
  onDetails: () => void;
}) {
  return (
    <article className="competitor-card">
      <div className="competitor-card-main">
        <div className="competitor-avatar"><Globe2 size={18} /></div>
        <div className="competitor-copy">
          <div className="competitor-title-row"><h3>{competitor.name}</h3>{competitor.priority ? <span className="intel-tag intel-tag-gold">Priority</span> : null}<StatusPill value={competitor.connector_status} /></div>
          <a className="intel-channel-link" href={competitor.channel_url} rel="noreferrer" target="_blank">{competitor.channel_url}<ExternalLink size={12} /></a>
          <div className="competitor-metrics">
            <span>{formatCount(competitor.tracked_video_count)} tracked videos</span>
            <span>{formatCount(competitor.public_subscriber_count)} public subscribers</span>
            <span>{formatCount(competitor.public_view_count)} public views</span>
          </div>
          <span className="intel-muted">Last refreshed {formatDate(competitor.last_refreshed_at)}</span>
          {competitor.last_refresh_error ? <span className="competitor-error">{competitor.last_refresh_error}</span> : null}
        </div>
        <div className="competitor-actions">
          <button className="intel-secondary-button" disabled={refreshing} onClick={onRefresh} type="button">
            {refreshing ? <LoaderCircle className="spin" size={14} /> : <RefreshCw size={14} />}
            Refresh
          </button>
          <button aria-label={`Remove ${competitor.name}`} className="intel-secondary-button competitor-remove-button" data-testid="remove-competitor" disabled={refreshing} onClick={onRemove} type="button">
            <Trash2 size={14} />Remove
          </button>
          <button aria-expanded={detailOpen} className="intel-text-button" onClick={onDetails} type="button">
            {detailOpen ? "Hide sample" : "View sample"}<ArrowRight size={13} />
          </button>
        </div>
      </div>
    </article>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return <div className="metric-card"><span>{label}</span><strong>{value}</strong></div>;
}

function TagList({ title, values }: { title: string; values: string[] }) {
  return (
    <div className="intel-taglist">{title ? <h4>{title}</h4> : null}<div>{values.map((value) => <span className="intel-tag" key={value}>{value}</span>)}</div></div>
  );
}

function VideoTable({ videos }: { videos: CompetitorVideo[] }) {
  if (!videos.length) {
    return <EmptyState icon={Database} title="No tracked videos in this sample" description="Refresh the channel when a compatible YouTube Data API key is configured." />;
  }
  return (
    <div className="intel-table-wrap">
      <table className="intel-table">
        <thead><tr><th>Video</th><th>Published</th><th>Public views</th><th>Views / day estimate</th></tr></thead>
        <tbody>
          {videos.map((video) => (
            <tr key={video.id}>
              <td><a href={video.video_url} rel="noreferrer" target="_blank">{video.title}<ExternalLink size={11} /></a></td>
              <td>{video.published_at ? formatDate(video.published_at) : "Not supplied"}</td>
              <td>{formatCount(video.view_count)}</td>
              <td>{video.views_per_day_estimate === null ? "Not available" : formatCount(video.views_per_day_estimate)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function TrendExplorer() {
  const [categorySlug, setCategorySlug] = useState("");
  const loadTrends = useCallback(
    () => listTrends({ limit: 50, categorySlug: categorySlug || undefined }),
    [categorySlug],
  );
  const trends = useRemote(loadTrends);
  const loadTaxonomy = useCallback(() => getTaxonomy(), []);
  const taxonomy = useRemote(loadTaxonomy);
  const items = trends.data?.items ?? [];
  return (
    <div className="intel-page-single">
      {trends.error ? <Notice message={trends.error} tone="error" onDismiss={trends.refresh} /> : null}
      <SocialTrending />
      <Panel>
        <PanelHeading
          eyebrow="PERSISTED OBSERVATIONS"
          title="Trend signals"
          description="Momentum reflects observations available to this system. It does not represent audience size or platform-wide interest."
          action={(
            <label className="intel-select-label">
              <Filter size={14} /><span className="sr-only">Filter trends by category</span>
              <select aria-label="Filter trends by category" onChange={(event) => setCategorySlug(event.target.value)} value={categorySlug}>
                <option value="">All categories</option>
                {(taxonomy.data?.items ?? []).filter((item) => item.enabled).map((item) => <option key={item.slug} value={item.slug}>{item.name}</option>)}
              </select>
            </label>
          )}
        />
        <div className="intel-info-banner"><CircleHelp size={15} /><span>First-run results are marked “insufficient history.” An unobserved topic is not evidence of low interest.</span></div>
        {trends.loading && !trends.data ? <LoadingRows /> : null}
        {!trends.loading && !items.length ? <EmptyState icon={BarChart3} title="No comparable trend records yet" description="Run discovery to persist source observations. Trend comparisons become meaningful only when observations exist across the configured windows." /> : null}
        <div className="trend-grid">
          {items.map((item) => <TrendCard item={item} key={item.topic.id} />)}
        </div>
      </Panel>
    </div>
  );
}

const PLATFORM_LABELS: Record<string, string> = {
  google_news: "Google News",
  bluesky: "Bluesky",
  mastodon: "Mastodon",
  hackernews: "Hacker News",
  lemmy: "Lemmy",
  x: "X",
};

function SocialTrending() {
  const [draft, setDraft] = useState("");
  const [query, setQuery] = useState("");
  const [platform, setPlatform] = useState("");
  const [savedUrl, setSavedUrl] = useState<Record<string, "saving" | "saved" | "error">>({});
  const loadSocial = useCallback(() => listSocialTrends(query), [query]);
  const social = useRemote(loadSocial);
  const data = social.data;
  const items = (data?.items ?? []).filter((item) => !platform || item.platform === platform);
  const xMissing = data?.platforms.some((item) => item.platform === "x" && !item.configured);

  async function saveTopic(url: string, title: string, author: string) {
    setSavedUrl((current) => ({ ...current, [url]: "saving" }));
    try {
      await createManualLead({ title: title.slice(0, 300), source_url: url, publisher: author, excerpt: title });
      setSavedUrl((current) => ({ ...current, [url]: "saved" }));
    } catch {
      setSavedUrl((current) => ({ ...current, [url]: "error" }));
    }
  }

  return (
    <Panel>
      <PanelHeading
        eyebrow="LIVE FROM SOCIAL PLATFORMS"
        title={`Trending now in ${data?.niche_label ?? "your niche"}`}
        description="The most-engaged posts and headlines from the last 7 days, with each platform's own interaction counts."
        action={(
          <form
            className="social-trend-search"
            onSubmit={(event) => { event.preventDefault(); setQuery(draft.trim()); }}
          >
            <input aria-label="Search social platforms" onChange={(event) => setDraft(event.target.value)} placeholder={data?.query ?? "Search a topic"} value={draft} />
            <button className="intel-button intel-button-secondary" type="submit">Search</button>
          </form>
        )}
      />
      <div className="intel-tag-row social-trend-platforms">
        <button className={`intel-tag ${platform === "" ? "intel-tag-green" : ""}`} onClick={() => setPlatform("")} type="button">All</button>
        {(data?.platforms ?? []).filter((item) => item.configured).map((item) => (
          <button className={`intel-tag ${platform === item.platform ? "intel-tag-green" : ""}`} key={item.platform} onClick={() => setPlatform(item.platform)} type="button">
            {item.label} · {item.posts}
          </button>
        ))}
      </div>
      {xMissing ? <div className="intel-info-banner"><CircleHelp size={15} /><span>X (Twitter) is not connected. X has no free search, so it needs an API bearer token saved as X_BEARER_TOKEN.</span></div> : null}
      {social.error ? <Notice message={social.error} tone="error" onDismiss={social.refresh} /> : null}
      {social.loading && !data ? <LoadingRows /> : null}
      {!social.loading && data && !items.length ? <EmptyState icon={BarChart3} title="Nothing found on these platforms" description="Try a shorter search, such as one or two words." /> : null}
      <ol className="social-trend-list">
        {items.map((item) => (
          <li key={item.url}>
            <span className={`social-trend-platform social-trend-${item.platform}`}>{PLATFORM_LABELS[item.platform] ?? item.platform}</span>
            <div className="social-trend-body">
              <a href={item.url} rel="noreferrer" target="_blank">{item.title}</a>
              <small>
                {item.author}
                {item.platform === "google_news"
                  ? ` · #${String(item.metrics.rank ?? "")} of ${String(item.metrics.articles_7d ?? "")} articles this week`
                  : ` · ${formatCount(item.engagement)} interactions (${Object.entries(item.metrics).filter(([, value]) => typeof value === "number").map(([key, value]) => `${formatCount(value as number)} ${key}`).join(", ")})`}
              </small>
            </div>
            <button className="intel-button intel-button-secondary" disabled={savedUrl[item.url] === "saving" || savedUrl[item.url] === "saved"} onClick={() => void saveTopic(item.url, item.title, item.author)} type="button">
              {savedUrl[item.url] === "saved" ? "Added" : savedUrl[item.url] === "error" ? "Retry" : "Use as topic"}
            </button>
          </li>
        ))}
      </ol>
    </Panel>
  );
}

function marketFigures(metrics: Record<string, unknown>): { label: string; value: string }[] {
  const figures = (metrics.market_figures ?? null) as Record<string, unknown> | null;
  if (!figures) return [];
  const rows: { label: string; value: string }[] = [];
  const news = numberValue(figures.news_articles_7d);
  if (news !== null) rows.push({ label: "News articles, 7 days", value: formatCount(news) });
  const views = numberValue(figures.youtube_median_views);
  if (views !== null) rows.push({ label: "Median YouTube views", value: formatCount(views) });
  const recent = numberValue(figures.youtube_recent_uploads_30d);
  if (recent !== null && numberValue(figures.youtube_results) !== null) rows.push({ label: "New YouTube uploads, 30 days", value: formatCount(recent) });
  const wiki = numberValue(figures.wikipedia_daily_views_30d);
  if (wiki !== null) rows.push({ label: "Wikipedia views a day", value: formatCount(Math.round(wiki)) });
  return rows;
}

function TrendCard({ item }: { item: TrendItem }) {
  const topic = item.topic;
  const metrics = topic.trend_metrics;
  const recent = numberValue(metrics.recent_7d);
  const previous = numberValue(metrics.previous_7d);
  return (
    <article className="trend-card">
      <div className="trend-card-header">
        <div><span className="intel-kicker">{topic.category_slug ?? "Uncategorised"}</span><h3>{topic.working_title}</h3></div>
        <StatusPill value={topic.momentum_status} />
      </div>
      <p>{topic.story_angle || topic.rationale || "No trend interpretation has been recorded."}</p>
      <div className="trend-metrics">
        <Metric label="Recent window" value={recent === null ? "Not available" : formatCount(recent)} />
        <Metric label="Previous window" value={previous === null ? "Not available" : formatCount(previous)} />
        <Metric label="Linked sources" value={formatCount(item.sources.length)} />
        {marketFigures(metrics).map((row) => <Metric key={row.label} label={row.label} value={row.value} />)}
      </div>
      <div className="intel-tag-row">
        {topic.trend_types.length ? topic.trend_types.map((type) => <span className="intel-tag intel-tag-green" key={type}>{statusLabel(type)}</span>) : <span className="intel-tag">No classified trend type</span>}
      </div>
      <details className="trend-evidence">
        <summary>View evidence and limitations</summary>
        <SourceLinks sources={item.sources} />
        <p>Method: {stringValue(metrics.method) ?? "not recorded"}. Metrics are counts from persisted source observations, not unique people or total market demand.</p>
      </details>
    </article>
  );
}

function ProposalReview() {
  const [statusFilter, setStatusFilter] = useState("");
  const loadProposals = useCallback(
    () => listProposals({ limit: 50, status: statusFilter || undefined }),
    [statusFilter],
  );
  const proposals = useRemote(loadProposals);
  const [limit, setLimit] = useState(5);
  const [generating, setGenerating] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ tone: "success" | "error"; message: string } | null>(null);
  const [drafts, setDrafts] = useState<Record<string, { notes: string; angle: string }>>({});

  async function handleGenerate() {
    setGenerating(true);
    setFeedback(null);
    try {
      const result = await generateProposals({ limit });
      setFeedback({ tone: "success", message: `${result.count} proposal${result.count === 1 ? "" : "s"} returned. Review evidence and assumptions before approval.` });
      proposals.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setGenerating(false);
    }
  }

  function editDraft(proposal: Proposal, field: "notes" | "angle", value: string) {
    const current = drafts[proposal.id] ?? {
      notes: proposal.notes ?? "",
      angle: proposal.content.recommended_angle ?? "",
    };
    setDrafts((values) => ({ ...values, [proposal.id]: { ...current, [field]: value } }));
  }

  async function saveProposal(proposal: Proposal, status?: string) {
    const draft = drafts[proposal.id] ?? {
      notes: proposal.notes ?? "",
      angle: proposal.content.recommended_angle ?? "",
    };
    setBusyId(proposal.id);
    setFeedback(null);
    try {
      await updateProposal(proposal.id, {
        status,
        notes: draft.notes.trim() || null,
        revised_angle: draft.angle.trim().length >= 10 ? draft.angle.trim() : undefined,
      });
      setFeedback({
        tone: "success",
        message: status === "approved"
          ? "Proposal marked approved for editorial review. This does not authorize production or publication."
          : status
            ? `Proposal marked ${status}.`
            : "Proposal edits saved.",
      });
      proposals.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="intel-page-single">
      {proposals.error ? <Notice message={proposals.error} tone="error" onDismiss={proposals.refresh} /> : null}
      {feedback ? <Notice message={feedback.message} tone={feedback.tone} onDismiss={() => setFeedback(null)} /> : null}
      <Panel>
        <PanelHeading
          eyebrow="EDITORIAL REVIEW QUEUE"
          title="Research proposals"
          description="Drafting may call the configured language model. Proposals are research outlines—not scripts, claims, or production authorization."
          action={(
            <div className="proposal-toolbar">
              <label className="intel-select-label"><Filter size={14} /><span className="sr-only">Filter proposal status</span><select aria-label="Filter proposal status" onChange={(event) => setStatusFilter(event.target.value)} value={statusFilter}><option value="">All statuses</option><option value="draft">Draft</option><option value="saved">Saved</option><option value="approved">Approved</option><option value="rejected">Rejected</option></select></label>
              <label className="proposal-limit">Draft up to <input aria-label="Proposal generation limit" max={20} min={1} onChange={(event) => setLimit(Number(event.target.value))} type="number" value={limit} /></label>
              <button className="primary-button intel-primary-button" disabled={generating} onClick={() => void handleGenerate()} type="button">
                {generating ? <LoaderCircle className="spin" size={15} /> : <Sparkles size={15} />}
                {generating ? "Drafting…" : "Generate proposals"}
              </button>
            </div>
          )}
        />
        <div className="intel-info-banner"><LockKeyhole size={15} /><span>Model output is unverified. Check linked sources, assumptions, disputed points, and caution claims before using a proposal.</span></div>
        {proposals.loading && !proposals.data ? <LoadingRows /> : null}
        {!proposals.loading && proposals.data?.items.length === 0 ? <EmptyState icon={FileCheck2} title="No proposals in this view" description="Generate a small batch from scored opportunities, or change the status filter." /> : null}
        <div className="proposal-list">
          {(proposals.data?.items ?? []).map((proposal) => {
            const content = proposal.content;
            const draft = drafts[proposal.id] ?? {
              notes: proposal.notes ?? "",
              angle: content.recommended_angle ?? "",
            };
            return (
              <article className="proposal-card" key={proposal.id}>
                <div className="proposal-card-header">
                  <div><span className="intel-kicker">{content.category ?? "Documentary research"} · {proposal.generation_method}</span><h3>{proposal.working_title}</h3></div>
                  <StatusPill value={proposal.status} />
                </div>
                <p className="proposal-central-question">{content.central_question ?? "No central question supplied."}</p>
                <div className="proposal-content-grid">
                  <div><span>Core premise</span><p>{content.core_premise ?? "Not supplied."}</p></div>
                  <div><span>Educational value</span><p>{content.educational_value ?? "Not supplied."}</p></div>
                  <div><span>Audience and timing</span><p>{content.intended_audience ?? "Audience not specified."} · {content.time_horizon ?? "Horizon unknown"}</p></div>
                </div>
                {content.research_plan ? (
                  <details className="proposal-details">
                    <summary>Research plan, risks, and assumptions</summary>
                    <h4>Questions to investigate</h4><TagList title="" values={content.research_plan.questions_to_investigate ?? []} />
                    {content.research_plan.disputed_points?.length ? <TagList title="Disputed points" values={content.research_plan.disputed_points} /> : null}
                    {content.research_plan.caution_claims?.length ? <TagList title="Claims requiring caution" values={content.research_plan.caution_claims} /> : null}
                    {content.assumptions?.length ? <TagList title="Assumptions" values={content.assumptions} /> : null}
                    {content.risks?.length ? <TagList title="Risks" values={content.risks} /> : null}
                  </details>
                ) : null}
                <details className="proposal-details">
                  <summary>Linked source records ({proposal.sources.length})</summary>
                  <SourceLinks sources={proposal.sources} />
                </details>
                <div className="proposal-edit-grid">
                  <label>Recommended angle<input maxLength={1200} onChange={(event) => editDraft(proposal, "angle", event.target.value)} value={draft.angle} /></label>
                  <label>Editorial notes<textarea maxLength={3000} onChange={(event) => editDraft(proposal, "notes", event.target.value)} rows={2} value={draft.notes} /></label>
                </div>
                <div className="proposal-actions">
                  <span>Score {formatScore(proposal.opportunity_score)} · {statusLabel(proposal.confidence)} confidence</span>
                  <div>
                    {proposal.status === "approved" ? <Link className="intel-secondary-button" href="/intelligence/research">Open Phase 3 research <ArrowRight size={12} /></Link> : null}
                    <button className="intel-secondary-button" disabled={busyId === proposal.id} onClick={() => void saveProposal(proposal)} type="button">Save edits</button>
                    <button className="intel-secondary-button" disabled={busyId === proposal.id} onClick={() => void saveProposal(proposal, "saved")} type="button">Save</button>
                    <button className="intel-secondary-button" disabled={busyId === proposal.id} onClick={() => void saveProposal(proposal, "rejected")} type="button">Reject</button>
                    <button className="intel-approve-button" disabled={busyId === proposal.id} onClick={() => void saveProposal(proposal, "approved")} type="button">
                      {busyId === proposal.id ? <LoaderCircle className="spin" size={13} /> : <BadgeCheck size={13} />}Approve
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      </Panel>
    </div>
  );
}

function DiscoveryRuns() {
  const loadRuns = useCallback(() => listDiscoveryRuns({ limit: 50 }), []);
  const runs = useRemote(loadRuns);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [detailResult, setDetailResult] = useState<{
    id: string;
    data?: DiscoveryRunDetail;
    error?: string;
  } | null>(null);
  const detail = detailResult?.id === detailId ? detailResult.data ?? null : null;
  const detailError = detailResult?.id === detailId ? detailResult.error ?? null : null;
  const detailLoading = detailId !== null && detailResult?.id !== detailId;
  const [actionError, setActionError] = useState<string | null>(null);

  const activeRuns = (runs.data?.items ?? []).some((run) => ["queued", "running", "retrying", "cancelling"].includes(run.status));
  useEffect(() => {
    if (!activeRuns) return;
    const timer = window.setInterval(runs.refresh, 5000);
    return () => window.clearInterval(timer);
  }, [activeRuns, runs.refresh]);

  useEffect(() => {
    if (!detailId) return;
    let active = true;
    void getDiscoveryRun(detailId)
      .then((result) => { if (active) setDetailResult({ id: detailId, data: result }); })
      .catch((reason: unknown) => {
        if (active) setDetailResult({ id: detailId, error: errorMessage(reason) });
      });
    return () => { active = false; };
  }, [detailId]);

  async function handleCancel(run: DiscoveryRun) {
    setBusyId(run.id);
    setActionError(null);
    try {
      await cancelDiscoveryRun(run.id);
      runs.refresh();
    } catch (reason) {
      setActionError(errorMessage(reason));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="intel-page-single">
      {runs.error ? <Notice message={runs.error} tone="error" onDismiss={runs.refresh} /> : null}
      {actionError ? <Notice message={actionError} tone="error" onDismiss={() => setActionError(null)} /> : null}
      <Panel>
        <PanelHeading eyebrow="DURABLE JOB QUEUE" title="Run history" description="Stages are persisted by the application. Active runs refresh automatically while this page is open." action={<span className="activity-count">{runs.data?.count ?? 0}</span>} />
        {runs.loading && !runs.data ? <LoadingRows /> : null}
        {!runs.loading && runs.data?.items.length === 0 ? <EmptyState icon={Activity} title="No discovery runs yet" description="Queue a research run from Opportunity Radar. Each stage reports its own persisted status." /> : null}
        <div className="run-list">
          {(runs.data?.items ?? []).map((run) => {
            const canCancel = ["queued", "running", "retrying"].includes(run.status);
            const open = detailId === run.id;
            const progress = Math.min(100, Math.max(0, run.progress));
            return (
              <article className="run-card" key={run.id}>
                <div className="run-card-header">
                  <div><div className="intel-meta-line"><StatusPill value={run.status} /><span>{run.triggered_by.replaceAll("_", " ")}</span><span>{formatDate(run.created_at)}</span></div><h3>Discovery run</h3><code>{run.id}</code></div>
                  <div className="run-actions">
                    <button aria-expanded={open} className="intel-secondary-button" onClick={() => setDetailId((current) => current === run.id ? null : run.id)} type="button">{open ? "Hide details" : "View details"}</button>
                    {canCancel ? <button className="intel-danger-button" disabled={busyId === run.id} onClick={() => void handleCancel(run)} type="button">{busyId === run.id ? <LoaderCircle className="spin" size={13} /> : <X size={13} />}Cancel</button> : null}
                  </div>
                </div>
                <div aria-label={`Run progress ${progress}%`} aria-valuemax={100} aria-valuemin={0} aria-valuenow={progress} className="run-progress-track" role="progressbar"><span style={{ width: `${progress}%` }} /></div>
                <div className="run-stats">
                  <Metric label="Current stage" value={run.current_node ? statusLabel(run.current_node) : "Not started"} />
                  <Metric label="Sources" value={formatCount(run.sources_collected)} />
                  <Metric label="Opportunities" value={formatCount(run.opportunities_found)} />
                  <Metric label="Errors" value={formatCount(run.error_count)} />
                </div>
                {open ? (
                  <div className="run-detail">
                    {detailError ? <Notice message={detailError} tone="error" /> : null}
                    {detail?.run.id === run.id ? (
                      <>
                        <div className="run-stage-list"><h4>Persisted stages</h4>{Object.entries(detail.run.stage_status).map(([name, status]) => <div key={name}><span>{statusLabel(name)}</span><StatusPill value={status} /></div>)}</div>
                        <h4>Run warnings and errors</h4>
                        <pre>{JSON.stringify({ warnings: detail.state.warnings ?? [], errors: detail.state.errors ?? run.error_summary }, null, 2)}</pre>
                      </>
                    ) : detailLoading ? <LoadingRows count={1} /> : null}
                  </div>
                ) : null}
              </article>
            );
          })}
        </div>
      </Panel>
    </div>
  );
}

function IntelligenceSettings() {
  const loadNiche = useCallback(() => getNicheConfiguration(), []);
  const niche = useRemote(loadNiche);
  const loadScoring = useCallback(() => getScoringConfiguration(), []);
  const scoring = useRemote(loadScoring);
  const loadSchedules = useCallback(() => getSchedules(), []);
  const schedules = useRemote(loadSchedules);
  const loadTaxonomy = useCallback(() => getTaxonomy(), []);
  const taxonomy = useRemote(loadTaxonomy);
  const loadConnectors = useCallback(() => getIntelligenceStatus(), []);
  const connectors = useRemote(loadConnectors);
  const loadUsage = useCallback(() => getUsageSummary(30), []);
  const usage = useRemote(loadUsage);
  const [nicheDraft, setNicheDraft] = useState<NicheConfigurationUpdate | null>(null);
  const [regionsOverride, setRegionsOverride] = useState<string | null>(null);
  const [windowsOverride, setWindowsOverride] = useState<string | null>(null);
  const [scoringDraft, setScoringDraft] = useState<{
    weights: Record<string, number>;
    min_data_completeness: number;
  } | null>(null);
  const [scheduleDrafts, setScheduleDrafts] = useState<Record<string, Schedule>>({});
  const [saving, setSaving] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ tone: "success" | "error"; message: string } | null>(null);
  const [taxonomyDraft, setTaxonomyDraft] = useState({ slug: "", name: "", category_type: "main" as "main" | "subcategory", parent_slug: "", description: "", keywords: "", evergreen_potential: "", emerging: false });
  const baseNicheDraft: NicheConfigurationUpdate | null = niche.data
    ? {
        target_audience: niche.data.target_audience,
        target_regions: niche.data.target_regions,
        discovery_windows_days: niche.data.discovery_windows_days,
        discovery_batch_size: niche.data.discovery_batch_size,
        min_data_completeness: niche.data.min_data_completeness,
        source_retention_days: niche.data.source_retention_days,
        youtube_retention_days: niche.data.youtube_retention_days,
      }
    : null;
  const activeNicheDraft = nicheDraft ?? baseNicheDraft;
  const regionsText = regionsOverride ?? niche.data?.target_regions.join(", ") ?? "";
  const windowsText = windowsOverride ?? niche.data?.discovery_windows_days.join(", ") ?? "7, 14, 30, 90";
  const activeScoringDraft = scoringDraft ?? (scoring.data
    ? { weights: scoring.data.weights, min_data_completeness: scoring.data.min_data_completeness }
    : null);

  function patchNiche<K extends keyof NicheConfigurationUpdate>(key: K, value: NicheConfigurationUpdate[K]) {
    setNicheDraft((current) => {
      const base = current ?? baseNicheDraft;
      return base ? { ...base, [key]: value } : null;
    });
  }

  async function saveNiche(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeNicheDraft) return;
    const windows = windowsText.split(",").map((value) => Number(value.trim())).filter((value) => Number.isInteger(value) && value > 0);
    const regions = regionsText.split(",").map((value) => value.trim()).filter(Boolean);
    if (windows.length < 2 || new Set(windows).size !== windows.length) {
      setFeedback({ tone: "error", message: "Enter at least two distinct positive discovery windows, separated by commas." });
      return;
    }
    setSaving("niche");
    setFeedback(null);
    try {
      const result = await updateNicheConfiguration({ ...activeNicheDraft, target_regions: regions, discovery_windows_days: windows });
      setNicheDraft(null);
      setRegionsOverride(null);
      setWindowsOverride(null);
      niche.refresh();
      setFeedback({ tone: "success", message: `Research niche saved. Source excerpts expire after ${result.source_retention_days} days.` });
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setSaving(null);
    }
  }

  async function saveScoring(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeScoringDraft) return;
    const total = Object.values(activeScoringDraft.weights).reduce((sum, value) => sum + value, 0);
    if (Math.abs(total - 100) > 0.001) {
      setFeedback({ tone: "error", message: `Scoring weights currently total ${total.toFixed(1)}. Adjust them to total exactly 100 before saving.` });
      return;
    }
    setSaving("scoring");
    setFeedback(null);
    try {
      await updateScoringConfiguration({
        weights: activeScoringDraft.weights,
        min_data_completeness: activeScoringDraft.min_data_completeness,
      });
      setScoringDraft(null);
      scoring.refresh();
      setFeedback({ tone: "success", message: "Scoring configuration saved. Existing opportunities were queued for rescoring." });
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setSaving(null);
    }
  }

  async function saveSchedule(schedule: Schedule) {
    setSaving(schedule.id);
    setFeedback(null);
    try {
      const updated = await updateSchedule(schedule.schedule_type, {
        enabled: schedule.enabled,
        paused: schedule.paused,
        interval_seconds: schedule.interval_seconds,
        config: schedule.config,
      });
      setScheduleDrafts((current) => ({ ...current, [updated.id]: updated }));
      schedules.refresh();
      setFeedback({ tone: "success", message: `${statusLabel(schedule.schedule_type)} schedule saved.` });
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setSaving(null);
    }
  }

  async function addCategory(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const categoryInput: TaxonomyCategoryInput = {
      slug: taxonomyDraft.slug.trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, ""),
      name: taxonomyDraft.name.trim(),
      category_type: taxonomyDraft.category_type,
      parent_slug: taxonomyDraft.category_type === "subcategory" ? taxonomyDraft.parent_slug || null : null,
      description: taxonomyDraft.description.trim(),
      keywords: taxonomyDraft.keywords.split(",").map((value) => value.trim()).filter(Boolean),
      evergreen_potential: taxonomyDraft.evergreen_potential ? Number(taxonomyDraft.evergreen_potential) : null,
      emerging: taxonomyDraft.emerging,
      enabled: true,
    };
    setSaving("taxonomy");
    setFeedback(null);
    try {
      const result = await createTaxonomyCategory(categoryInput);
      taxonomy.refresh();
      niche.refresh();
      setTaxonomyDraft({ slug: "", name: "", category_type: "main", parent_slug: "", description: "", keywords: "", evergreen_potential: "", emerging: false });
      setFeedback({ tone: "success", message: `Taxonomy category “${result.name}” created.` });
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setSaving(null);
    }
  }

  async function toggleCategory(category: TaxonomyCategory) {
    const payload: TaxonomyCategoryInput = {
      slug: category.slug,
      name: category.name,
      category_type: category.category_type,
      parent_slug: category.parent_slug,
      description: category.description,
      keywords: category.keywords,
      evergreen_potential: category.evergreen_potential,
      emerging: category.emerging,
      enabled: !category.enabled,
    };
    setSaving(`category-${category.slug}`);
    setFeedback(null);
    try {
      await updateTaxonomyCategory(category.slug, payload);
      taxonomy.refresh();
      niche.refresh();
      setFeedback({ tone: "success", message: `${category.name} ${category.enabled ? "disabled" : "enabled"}.` });
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setSaving(null);
    }
  }

  return (
    <div className="intel-page-single intel-settings-page">
      {feedback ? <Notice message={feedback.message} tone={feedback.tone} onDismiss={() => setFeedback(null)} /> : null}
      <Panel>
        <PanelHeading eyebrow="ACTIVE NICHE" title="Switch niche" description={`Currently: ${niche.data?.niche_label ?? "…"}. Research, proposals and editing style follow the niche you pick; the narrator voice stays the same.`} />
        <NicheSwitcher onSwitched={() => { setNicheDraft(null); setRegionsOverride(null); niche.refresh(); taxonomy.refresh(); }} />
      </Panel>
      <ProviderControls />
      <div className="settings-grid">
        <Panel>
          <PanelHeading eyebrow="RESEARCH SCOPE" title="Niche configuration" description="These settings are snapshotted into each queued run." />
          {niche.error ? <Notice message={niche.error} tone="error" onDismiss={niche.refresh} /> : null}
          {niche.loading && !activeNicheDraft ? <LoadingRows count={2} /> : null}
          {activeNicheDraft ? (
            <form className="intel-form" onSubmit={(event) => void saveNiche(event)}>
              <label>Target audience<textarea maxLength={1000} onChange={(event) => patchNiche("target_audience", event.target.value)} rows={3} value={activeNicheDraft.target_audience} /></label>
              <label>Target regions <span>comma separated</span><input onChange={(event) => setRegionsOverride(event.target.value)} value={regionsText} /></label>
              <label>Discovery windows in days <span>comma separated, 2–8 unique values</span><input onChange={(event) => setWindowsOverride(event.target.value)} value={windowsText} /></label>
              <div className="intel-form-two-col">
                <label>Batch size<input max={20} min={1} onChange={(event) => patchNiche("discovery_batch_size", Number(event.target.value))} type="number" value={activeNicheDraft.discovery_batch_size} /></label>
                <label>Minimum data completeness<input max={1} min={0.1} onChange={(event) => patchNiche("min_data_completeness", Number(event.target.value))} step={0.05} type="number" value={activeNicheDraft.min_data_completeness} /></label>
                <label>Source excerpt retention (days)<input max={365} min={1} onChange={(event) => patchNiche("source_retention_days", Number(event.target.value))} type="number" value={activeNicheDraft.source_retention_days} /></label>
                <label>YouTube metadata retention (days)<input max={30} min={1} onChange={(event) => patchNiche("youtube_retention_days", Number(event.target.value))} type="number" value={activeNicheDraft.youtube_retention_days} /></label>
              </div>
              <button className="primary-button intel-primary-button" disabled={saving === "niche"} type="submit">{saving === "niche" ? <LoaderCircle className="spin" size={14} /> : <Check size={14} />}Save niche settings</button>
            </form>
          ) : null}
        </Panel>

        <Panel>
          <PanelHeading eyebrow="TRANSPARENT ARITHMETIC" title="Opportunity scoring weights" description="Weights must total 100. Unknown dimensions are excluded from the normalized score." />
          {scoring.error ? <Notice message={scoring.error} tone="error" onDismiss={scoring.refresh} /> : null}
          {scoring.loading && !activeScoringDraft ? <LoadingRows count={2} /> : null}
          {activeScoringDraft ? (
            <form className="intel-form" onSubmit={(event) => void saveScoring(event)}>
              <div className="weight-list">
                {Object.entries(activeScoringDraft.weights).map(([key, value]) => (
                  <label className="weight-row" key={key}>
                    <span>{statusLabel(key)}</span>
                    <input
                      max={100}
                      min={0}
                      onChange={(event) => setScoringDraft((current) => {
                        const base = current ?? (scoring.data ? {
                          weights: scoring.data.weights,
                          min_data_completeness: scoring.data.min_data_completeness,
                        } : null);
                        return base ? {
                          ...base,
                          weights: { ...base.weights, [key]: Number(event.target.value) },
                        } : null;
                      })}
                      type="number"
                      value={value}
                    />
                    <span>%</span>
                  </label>
                ))}
              </div>
              <div className={`weight-total ${Math.abs(Object.values(activeScoringDraft.weights).reduce((sum, value) => sum + value, 0) - 100) < 0.001 ? "weight-total-valid" : "weight-total-invalid"}`}>
                Total {Object.values(activeScoringDraft.weights).reduce((sum, value) => sum + value, 0).toFixed(1)}%
                <span>{Object.values(activeScoringDraft.weights).reduce((sum, value) => sum + value, 0) === 100 ? "Valid" : "Must equal 100%"}</span>
              </div>
              <label>Minimum data completeness<input max={1} min={0.1} onChange={(event) => setScoringDraft((current) => {
                const base = current ?? (scoring.data ? {
                  weights: scoring.data.weights,
                  min_data_completeness: scoring.data.min_data_completeness,
                } : null);
                return base ? { ...base, min_data_completeness: Number(event.target.value) } : null;
              })} step={0.05} type="number" value={activeScoringDraft.min_data_completeness} /></label>
              <button className="primary-button intel-primary-button" disabled={saving === "scoring"} type="submit">{saving === "scoring" ? <LoaderCircle className="spin" size={14} /> : <Check size={14} />}Save scoring method</button>
              {scoring.data ? <p className="intel-form-note">Method {scoring.data.methodology_version} · config version {scoring.data.version}. Default weights: {Object.entries(scoring.data.default_weights).map(([key, value]) => `${statusLabel(key)} ${value}%`).join(" · ")}</p> : null}
            </form>
          ) : null}
        </Panel>

        <Panel className="settings-wide-panel">
          <PanelHeading eyebrow="EDITABLE TAXONOMY" title="Research categories" description="Categories guide classification only; they are not market-size estimates." action={<span className="activity-count">{taxonomy.data?.count ?? 0}</span>} />
          {taxonomy.error ? <Notice message={taxonomy.error} tone="error" onDismiss={taxonomy.refresh} /> : null}
          {taxonomy.loading && !taxonomy.data ? <LoadingRows count={2} /> : null}
          <div className="taxonomy-grid">
            {(taxonomy.data?.items ?? []).map((categoryItem) => (
              <article className="taxonomy-card" key={categoryItem.slug}>
                <div><span className="intel-kicker">{statusLabel(categoryItem.category_type)}{categoryItem.parent_slug ? ` · ${categoryItem.parent_slug}` : ""}</span><h3>{categoryItem.name}</h3></div>
                <p>{categoryItem.description || "No description."}</p>
                <div className="intel-tag-row">{categoryItem.keywords.slice(0, 5).map((keyword) => <span className="intel-tag" key={keyword}>{keyword}</span>)}</div>
                <div className="taxonomy-card-footer"><StatusPill value={categoryItem.enabled ? "available" : "disabled"} /><button className="intel-text-button" disabled={saving === `category-${categoryItem.slug}`} onClick={() => void toggleCategory(categoryItem)} type="button">{categoryItem.enabled ? "Disable" : "Enable"}<ArrowRight size={13} /></button></div>
              </article>
            ))}
          </div>
          <details className="taxonomy-create">
            <summary><Plus size={14} />Create category</summary>
            <form className="intel-form taxonomy-form" onSubmit={(event) => void addCategory(event)}>
              <div className="intel-form-two-col">
                <label>Slug<input maxLength={100} onChange={(event) => setTaxonomyDraft((draft) => ({ ...draft, slug: event.target.value }))} placeholder="historical-trade" required value={taxonomyDraft.slug} /></label>
                <label>Name<input maxLength={160} onChange={(event) => setTaxonomyDraft((draft) => ({ ...draft, name: event.target.value }))} required value={taxonomyDraft.name} /></label>
                <label>Category type<select onChange={(event) => setTaxonomyDraft((draft) => ({ ...draft, category_type: event.target.value as "main" | "subcategory" }))} value={taxonomyDraft.category_type}><option value="main">Main category</option><option value="subcategory">Subcategory</option></select></label>
                {taxonomyDraft.category_type === "subcategory" ? <label>Parent category<select onChange={(event) => setTaxonomyDraft((draft) => ({ ...draft, parent_slug: event.target.value }))} required value={taxonomyDraft.parent_slug}><option value="">Select a parent</option>{(taxonomy.data?.items ?? []).filter((item) => item.category_type === "main" && item.enabled).map((item) => <option key={item.slug} value={item.slug}>{item.name}</option>)}</select></label> : null}
                <label>Evergreen potential (optional)<input max={100} min={0} onChange={(event) => setTaxonomyDraft((draft) => ({ ...draft, evergreen_potential: event.target.value }))} type="number" value={taxonomyDraft.evergreen_potential} /></label>
                <label>Keywords <span>comma separated</span><input onChange={(event) => setTaxonomyDraft((draft) => ({ ...draft, keywords: event.target.value }))} value={taxonomyDraft.keywords} /></label>
              </div>
              <label>Description<textarea maxLength={1200} onChange={(event) => setTaxonomyDraft((draft) => ({ ...draft, description: event.target.value }))} rows={2} value={taxonomyDraft.description} /></label>
              <label className="intel-checkbox-label"><input checked={taxonomyDraft.emerging} onChange={(event) => setTaxonomyDraft((draft) => ({ ...draft, emerging: event.target.checked }))} type="checkbox" /> Mark as emerging category</label>
              <button className="primary-button intel-primary-button" disabled={saving === "taxonomy"} type="submit">{saving === "taxonomy" ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />}Add category</button>
            </form>
          </details>
        </Panel>

        <Panel className="settings-wide-panel">
          <PanelHeading eyebrow="PERSISTENT WORKER" title="Discovery schedules" description="Minimum intervals are enforced by the API. Paused schedules remain configured but are not claimed." />
          {schedules.error ? <Notice message={schedules.error} tone="error" onDismiss={schedules.refresh} /> : null}
          {schedules.loading && !schedules.data ? <LoadingRows count={2} /> : null}
          <div className="schedule-grid">
            {(schedules.data ?? []).map((item) => {
              const schedule = scheduleDrafts[item.id] ?? item;
              return (
                <article className="schedule-card" key={item.id}>
                  <div className="schedule-card-heading"><div><span className="intel-kicker">{statusLabel(schedule.schedule_type)}</span><h3>{schedule.enabled && !schedule.paused ? "Enabled" : schedule.paused ? "Paused" : "Disabled"}</h3></div><CalendarClock size={18} /></div>
                  <label className="intel-checkbox-label"><input checked={schedule.enabled} onChange={(event) => setScheduleDrafts((current) => ({ ...current, [schedule.id]: { ...schedule, enabled: event.target.checked } }))} type="checkbox" /> Enable schedule</label>
                  <label className="intel-checkbox-label"><input checked={schedule.paused} onChange={(event) => setScheduleDrafts((current) => ({ ...current, [schedule.id]: { ...schedule, paused: event.target.checked } }))} type="checkbox" /> Pause execution</label>
                  <label>Interval (hours)<input min={Math.ceil(schedule.min_interval_seconds / 3600)} onChange={(event) => setScheduleDrafts((current) => ({ ...current, [schedule.id]: { ...schedule, interval_seconds: Number(event.target.value) * 3600 } }))} type="number" value={Math.round(schedule.interval_seconds / 3600)} /></label>
                  <p className="intel-muted">Minimum interval: {Math.ceil(schedule.min_interval_seconds / 3600)} hour(s) · next run {formatDate(schedule.next_run_at)}</p>
                  <button className="intel-secondary-button" disabled={saving === schedule.id} onClick={() => void saveSchedule(schedule)} type="button">{saving === schedule.id ? <LoaderCircle className="spin" size={14} /> : <Check size={14} />}Save schedule</button>
                </article>
              );
            })}
          </div>
        </Panel>

        <div className="settings-bottom-grid">
          <Panel>
            <PanelHeading eyebrow="CONNECTOR BOUNDARIES" title="Configured data providers" description="Configured does not mean live-tested. Disabled platforms are shown honestly." />
            {connectors.error ? <Notice message={connectors.error} tone="error" onDismiss={connectors.refresh} /> : null}
            {connectors.loading && !connectors.data ? <LoadingRows count={2} /> : null}
            <div className="connector-list">
              {(connectors.data?.items ?? []).map((item) => (
                <div className="connector-row" key={item.name}>
                  <div><strong>{item.name.replaceAll("_", " ")}</strong><span>{item.platform.replaceAll("_", " ")} · {item.configured ? "Configured" : "Not configured"}</span></div>
                  <StatusPill value={item.status} />
                </div>
              ))}
            </div>
            {connectors.data ? <p className="intel-form-note">Cache available: {String(connectors.data.cache.available ?? false)} · Redis ready: {String(connectors.data.cache.redis_ready ?? false)}. Optional integrations remain unavailable until supported access is configured.</p> : null}
          </Panel>
          <Panel>
            <PanelHeading eyebrow="OBSERVED USAGE" title="Provider usage (30 days)" description="Cost is unknown without configured provider pricing." />
            {usage.error ? <Notice message={usage.error} tone="error" onDismiss={usage.refresh} /> : null}
            {usage.loading && !usage.data ? <LoadingRows count={2} /> : null}
            <div className="usage-list">
              {Object.entries(usage.data?.providers ?? {}).map(([provider, values]) => (
                <div className="usage-row" key={provider}>
                  <strong>{provider.replaceAll("_", " ")}</strong>
                  <span>{formatCount(values.requests)} requests</span>
                  <span>{formatCount(values.input_tokens_observed + values.output_tokens_observed)} observed tokens</span>
                  <span>{formatCount(values.quota_units_observed_or_configured)} quota units</span>
                </div>
              ))}
              {usage.data && !Object.keys(usage.data.providers).length ? <p className="intel-muted">No usage events recorded for this window.</p> : null}
            </div>
            <p className="intel-form-note">Provider charges are not estimated here; consult provider billing and quota dashboards.</p>
          </Panel>
        </div>
      </div>
    </div>
  );
}

export default function IntelligenceConsole({ section }: { section: string }) {
  if (![...navigation, ...earlierStudios].some((item) => item.section === section)) return null;
  const currentSection = section as IntelligenceSection;
  const refreshableSections: IntelligenceSection[] = ["opportunities", "competitors", "trends", "proposals", "scripts", "runs"];
  const discoverySections: IntelligenceSection[] = ["opportunities", "trends", "proposals"];
  const showsDiscovery = discoverySections.includes(currentSection);
  const refresh = () => {
    window.dispatchEvent(new CustomEvent("intelligence-refresh"));
    if (showsDiscovery) window.dispatchEvent(new CustomEvent("discovery-refresh"));
  };
  return (
    <AppShell section={currentSection} onRefresh={refreshableSections.includes(currentSection) ? refresh : undefined}>
      {showsDiscovery ? <DiscoveryPulse /> : null}
      {currentSection === "opportunities" ? <OpportunityRadar /> : null}
      {currentSection === "competitors" ? <CompetitorObservatory /> : null}
      {currentSection === "trends" ? <TrendExplorer /> : null}
      {currentSection === "proposals" ? <ProposalReview /> : null}
      {currentSection === "research" ? <ResearchStudio /> : null}
      {currentSection === "scripts" ? <ScriptStudio /> : null}
      {currentSection === "visuals" ? <VisualProductionStudio /> : null}
      {currentSection === "audio" ? <AudioProductionStudio /> : null}
      {currentSection === "video" ? <VideoEditingStudio /> : null}
      {currentSection === "shorts" ? <ShortFormStudio /> : null}
      {currentSection === "publishing" ? (
        <>
          <PublishQueuePanel />
          <details className="audio-advanced">
            <summary>Automatic upload: connect a channel with the platform&apos;s own free sign-in</summary>
            <PublishingStudio />
          </details>
        </>
      ) : null}
      {currentSection === "growth" ? <GrowthIntelligenceStudio /> : null}
      {currentSection === "production" ? <SectionProductionStudio /> : null}
      {currentSection === "reference" ? <ReferenceStudio /> : null}
      {currentSection === "storage" ? <StorageStudio /> : null}
      {currentSection === "runs" ? <DiscoveryRuns /> : null}
      {currentSection === "settings" ? <IntelligenceSettings /> : null}
    </AppShell>
  );
}
