"use client";

import {
  AlertTriangle,
  Archive,
  ArrowDownToLine,
  Check,
  ChevronRight,
  CircleHelp,
  FilePlus2,
  LoaderCircle,
  Pause,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent, ReactNode } from "react";

import {
  addResearchClaim,
  addResearchSource,
  cancelResearchDossier,
  createResearchDossier,
  exportResearchDossier,
  getResearchConnectorStatus,
  getResearchDossier,
  listProposals,
  updateProposal,
  listResearchDossiers,
  pauseResearchDossier,
  resumeResearchDossier,
  retryResearchDossier,
  deepenResearchDossier,
  reviewResearchDossier,
  updateResearchClaim,
  updateResearchSource,
} from "@/lib/api";
import { ApiError } from "@/lib/api";
import { StudioMeter, StudioSteps, type StudioStepState } from "@/components/studio-steps";
import type {
  Proposal,
  ResearchClaim,
  ResearchConnectorName,
  ResearchDossierDetail,
  ResearchReadinessGate,
  ResearchSourceRecord,
} from "@/lib/types";

const connectorNames: Record<ResearchConnectorName, string> = {
  wikipedia: "Wikipedia (full text, always on)",
  existing_search: "Web search (news sites and your source sites, full page text)",
  youtube: "YouTube (video titles and descriptions)",
  openalex: "OpenAlex scholarly catalog",
  library_of_congress: "Library of Congress",
  smithsonian: "Smithsonian Open Access",
};

const activeStatuses = ["queued", "running", "retrying"];
// Same floor as the API (research_service.MIN_SCRIPT_CLAIMS).
const MIN_SCRIPT_CLAIMS = 6;
const lockedStatuses = ["queued", "running", "retrying", "cancelled", "rejected"];

function messageFor(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "The research request could not be completed. Check the API and try again.";
}

function label(value: string): string {
  return value.replaceAll("_", " ");
}

function displayDate(value: string | null | undefined): string {
  if (!value) return "Date not recorded";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Date not recorded";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(date);
}

function StatusBadge({ value }: { value: string }) {
  const tone = ["completed", "reviewed", "ready", "eligible_for_human_review"].includes(value)
    ? "good"
    : ["failed", "cancelled", "rejected", "blocked"].includes(value)
      ? "bad"
      : "neutral";
  return <span className={`intel-pill intel-pill-${tone}`}>{label(value)}</span>;
}

function Notice({
  children,
  tone = "info",
}: {
  children: ReactNode;
  tone?: "info" | "success" | "error";
}) {
  const Icon = tone === "error" ? AlertTriangle : tone === "success" ? Check : CircleHelp;
  return (
    <div className={`intel-notice ${tone === "error" ? "intel-notice-error" : tone === "success" ? "intel-notice-success" : ""}`} role={tone === "error" ? "alert" : "status"}>
      <Icon aria-hidden="true" size={15} />
      <span>{children}</span>
    </div>
  );
}

function Panel({
  title,
  eyebrow,
  description,
  children,
  action,
}: {
  title: string;
  eyebrow?: string;
  description?: string;
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <section className="panel intel-panel research-panel">
      <div className="section-heading intel-panel-heading">
        <div>
          {eyebrow ? <p className="eyebrow">{eyebrow}</p> : null}
          <h2>{title}</h2>
          {description ? <p className="section-description">{description}</p> : null}
        </div>
        {action ? <div className="intel-heading-action">{action}</div> : null}
      </div>
      {children}
    </section>
  );
}

function useRemote<T>(loader: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [settledRevision, setSettledRevision] = useState(-1);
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
        if (active) setError(messageFor(reason));
      })
      .finally(() => {
        if (active) setSettledRevision(revision);
      });
    return () => {
      active = false;
    };
  }, [loader, revision]);
  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  return { data, error, loading, refresh };
}

function ErrorOrLoading({ error, loading }: { error: string | null; loading: boolean }) {
  if (error) return <Notice tone="error">{error}</Notice>;
  if (loading) return <div aria-label="Loading" className="intel-loading" role="status"><span /><span /></div>;
  return null;
}

export default function ResearchStudio() {
  const loadDossiers = useCallback(() => listResearchDossiers({ limit: 100 }), []);
  const dossiers = useRemote(loadDossiers);
  const loadProposals = useCallback(() => listProposals({ limit: 100, status: "approved" }), []);
  const proposals = useRemote(loadProposals);
  const loadConnectors = useCallback(() => getResearchConnectorStatus(), []);
  const connectors = useRemote(loadConnectors);

  const [selectedDossierId, setSelectedDossierId] = useState<string | null>(null);
  const [detailResult, setDetailResult] = useState<{
    id: string;
    data?: ResearchDossierDetail;
    error?: string;
  } | null>(null);
  const [detailRevision, setDetailRevision] = useState(0);
  // null = automatic: every source that is set up is read. A list is the reader's own choice.
  const [sourceChoice, setSourceChoice] = useState<ResearchConnectorName[] | null>(null);
  const [allowModelProcessing, setAllowModelProcessing] = useState(true);
  const readySources = (connectors.data?.items ?? []).filter((item) => item.configured).map((item) => item.name);
  const selectedConnectors = sourceChoice ?? readySources;
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ tone: "success" | "error"; message: string } | null>(null);
  const [draftSource, setDraftSource] = useState({
    title: "",
    url: "",
    publisher: "",
    published_at: "",
    event_date: "",
    source_type: "unverified",
    excerpt: "",
    fetch_public_url: false,
  });
  const [draftClaim, setDraftClaim] = useState({
    text: "",
    source_id: "",
    quote: "",
    locator: "",
    relationship: "context" as "supports" | "refutes" | "context",
    confidence: "low" as "low" | "medium" | "high",
    claim_type: "historical_fact" as "source_assertion" | "historical_fact" | "interpretation" | "date",
  });
  const [sourceDrafts, setSourceDrafts] = useState<Record<string, { group: string; rationale: string }>>({});
  const [claimDrafts, setClaimDrafts] = useState<Record<string, { atomicity: string; review: string; note: string }>>({});
  const [reviewDraft, setReviewDraft] = useState({
    outcome: "needs_more_research" as "ready_for_future_development" | "needs_more_research" | "rejected",
    note: "",
    sensitiveAcknowledgement: false,
  });
  const dossierItems = useMemo(() => dossiers.data?.items ?? [], [dossiers.data]);
  const detail = detailResult?.id === selectedDossierId ? detailResult.data ?? null : null;
  const detailError = detailResult?.id === selectedDossierId ? detailResult.error ?? null : null;
  const detailLoading = Boolean(selectedDossierId && detailResult?.id !== selectedDossierId);
  const dossierByProposal = useMemo(
    () => new Map(dossierItems.map((dossier) => [dossier.proposal_id, dossier])),
    [dossierItems],
  );
  const selectedDossier =
    detail?.dossier.id === selectedDossierId
      ? detail.dossier
      : dossierItems.find((dossier) => dossier.id === selectedDossierId) ?? null;
  const shouldPoll = Boolean(selectedDossier && activeStatuses.includes(selectedDossier.status));

  useEffect(() => {
    if (!selectedDossierId) return;
    let active = true;
    const load = async () => {
      try {
        const result = await getResearchDossier(selectedDossierId);
        if (active) setDetailResult({ id: selectedDossierId, data: result });
      } catch (reason) {
        if (active) setDetailResult({ id: selectedDossierId, error: messageFor(reason) });
      }
    };
    void load();
    const timer = shouldPoll ? window.setInterval(() => void load(), 4000) : null;
    return () => {
      active = false;
      if (timer !== null) window.clearInterval(timer);
    };
  }, [selectedDossierId, shouldPoll, detailRevision]);

  async function archiveProposal(proposal: Proposal) {
    setBusyAction(`archive:${proposal.id}`);
    try {
      await updateProposal(proposal.id, { status: "archived" });
      setFeedback({ tone: "success", message: `“${proposal.working_title}” was removed from Research. You can approve it again from the Opportunity Radar.` });
      proposals.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: messageFor(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  async function createDossier(proposal: Proposal) {
    setBusyAction(`create:${proposal.id}`);
    setFeedback(null);
    try {
      const dossier = await createResearchDossier({
        proposal_id: proposal.id,
        ...(sourceChoice ? { connectors: sourceChoice } : {}),
        allow_model_processing: allowModelProcessing,
      });
      setSelectedDossierId(dossier.id);
      setFeedback({ tone: "success", message: "Research started for the opportunity you approved. No production work was started." });
      dossiers.refresh();
      setDetailRevision((value) => value + 1);
    } catch (reason) {
      setFeedback({ tone: "error", message: messageFor(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  async function runControl(action: "pause" | "resume" | "retry" | "cancel" | "deepen") {
    if (!selectedDossierId) return;
    setBusyAction(action);
    setFeedback(null);
    try {
      const operation = {
        pause: pauseResearchDossier,
        resume: resumeResearchDossier,
        retry: retryResearchDossier,
        deepen: deepenResearchDossier,
        cancel: cancelResearchDossier,
      }[action];
      const result = await operation(selectedDossierId);
      setFeedback({ tone: "success", message: result.message });
      dossiers.refresh();
      setDetailRevision((value) => value + 1);
    } catch (reason) {
      setFeedback({ tone: "error", message: messageFor(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  function toggleConnector(name: ResearchConnectorName) {
    setSourceChoice((current) => {
      const now = current ?? readySources;
      return now.includes(name) ? now.filter((item) => item !== name) : [...now, name];
    });
  }

  async function submitSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedDossierId) return;
    setBusyAction("source");
    setFeedback(null);
    try {
      await addResearchSource(selectedDossierId, {
        title: draftSource.title.trim(),
        url: draftSource.url.trim() || null,
        publisher: draftSource.publisher.trim() || "User-provided",
        published_at: draftSource.published_at ? new Date(draftSource.published_at).toISOString() : null,
        event_date: draftSource.event_date ? new Date(draftSource.event_date).toISOString() : null,
        source_type: draftSource.source_type,
        excerpt: draftSource.excerpt,
        fetch_public_url: draftSource.fetch_public_url,
      });
      setDraftSource({ title: "", url: "", publisher: "", published_at: "", event_date: "", source_type: "unverified", excerpt: "", fetch_public_url: false });
      setFeedback({ tone: "success", message: "Source record added. A citation still needs an exact quotation and locator before it can support a claim." });
      setDetailRevision((value) => value + 1);
      dossiers.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: messageFor(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  async function submitClaim(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedDossierId) return;
    setBusyAction("claim");
    setFeedback(null);
    try {
      const citations = draftClaim.source_id
        ? [{
            source_id: draftClaim.source_id,
            quote: draftClaim.quote.trim(),
            locator: draftClaim.locator.trim(),
            relationship: draftClaim.relationship,
            confidence: draftClaim.confidence,
            rationale: "Human-entered source relationship; citation presence does not prove historical truth.",
          }]
        : [];
      await addResearchClaim(selectedDossierId, {
        text: draftClaim.text.trim(),
        claim_type: draftClaim.claim_type,
        is_material: true,
        scope_note: "Human-entered research claim; review scope, date basis and attribution.",
        citations,
      });
      setDraftClaim({ text: "", source_id: "", quote: "", locator: "", relationship: "context", confidence: "low", claim_type: "historical_fact" });
      setFeedback({ tone: "success", message: "Claim saved to the ledger. It remains unreviewed until a human assesses its scope and evidence." });
      setDetailRevision((value) => value + 1);
      dossiers.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: messageFor(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  async function saveSourceIndependence(source: ResearchSourceRecord) {
    if (!selectedDossierId) return;
    const draft = sourceDrafts[source.id] ?? {
      group: source.independence_group,
      rationale: source.independence_rationale,
    };
    setBusyAction(`source:${source.id}`);
    try {
      await updateResearchSource(selectedDossierId, source.id, {
        independence_group: draft.group.trim(),
        independence_rationale: draft.rationale.trim(),
      });
      setFeedback({ tone: "success", message: "Source independence classification saved as a human-set grouping; ownership and syndication are not inferred." });
      setDetailRevision((value) => value + 1);
      dossiers.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: messageFor(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  async function saveClaimReview(claim: ResearchClaim) {
    if (!selectedDossierId) return;
    const draft = claimDrafts[claim.id] ?? {
      atomicity: claim.atomicity_status,
      review: claim.review_status,
      note: claim.review_note ?? "",
    };
    setBusyAction(`claim:${claim.id}`);
    try {
      await updateResearchClaim(selectedDossierId, claim.id, {
        atomicity_status: draft.atomicity as "candidate" | "atomic" | "compound",
        review_status: draft.review as "unreviewed" | "in_review" | "contested" | "resolved" | "excluded",
        review_note: draft.note,
      });
      setFeedback({ tone: "success", message: "Human claim review saved. This status records editorial review only." });
      setDetailRevision((value) => value + 1);
      dossiers.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: messageFor(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  async function submitReview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedDossierId) return;
    setBusyAction("review");
    setFeedback(null);
    try {
      const result = await reviewResearchDossier(selectedDossierId, {
        outcome: reviewDraft.outcome,
        note: reviewDraft.note,
        sensitive_handling_acknowledged: reviewDraft.sensitiveAcknowledgement,
      });
      setFeedback({ tone: "success", message: result.message });
      setDetailRevision((value) => value + 1);
      dossiers.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: messageFor(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  async function downloadExport() {
    if (!selectedDossierId) return;
    setBusyAction("export");
    try {
      const file = await exportResearchDossier(selectedDossierId);
      const url = URL.createObjectURL(new Blob([file.markdown], { type: file.media_type }));
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = file.filename;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setFeedback({ tone: "success", message: "Markdown dossier export downloaded." });
    } catch (reason) {
      setFeedback({ tone: "error", message: messageFor(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  const connectorItems = connectors.data?.items ?? [];
  const approvedProposals = proposals.data?.items ?? [];
  const readiness = detail?.dossier.readiness;
  const gates = readiness?.gates ?? [];
  const editingLocked = selectedDossier ? lockedStatuses.includes(selectedDossier.status) : true;
  const sourceById = useMemo(() => new Map((detail?.sources ?? []).map((source) => [source.id, source])), [detail?.sources]);
  const citationById = useMemo(() => new Map((detail?.citations ?? []).map((citation) => [citation.id, citation])), [detail?.citations]);

  return (
    <div className="research-studio">
      {feedback ? <Notice tone={feedback.tone}>{feedback.message}</Notice> : null}

      <StudioSteps
        label="Research steps"
        steps={[
          {
            title: "Pick an approved idea",
            detail: `${approvedProposals.length} approved idea${approvedProposals.length === 1 ? "" : "s"} waiting.`,
            state: (dossierItems.length ? "done" : approvedProposals.length ? "active" : "blocked") as StudioStepState,
          },
          {
            title: "Gather evidence",
            detail: "Wikipedia, archives and search are read; facts become claims with a source.",
            state: (!dossierItems.length ? "waiting" : detail && activeStatuses.includes(detail.dossier.status) ? "active" : "done") as StudioStepState,
          },
          {
            title: "Check the claims",
            detail: `A script needs at least ${MIN_SCRIPT_CLAIMS} sourced claims${detail ? `; this dossier has ${detail.claims.length}` : ""}.`,
            state: (!detail ? "waiting" : detail.claims.length >= MIN_SCRIPT_CLAIMS ? "done" : activeStatuses.includes(detail.dossier.status) ? "waiting" : "blocked") as StudioStepState,
          },
          {
            title: "Mark it ready for a script",
            detail: "Then open the Script Studio. This studio does not create scripts, media, or production tasks.",
            state: (detail && detail.claims.length >= MIN_SCRIPT_CLAIMS ? "active" : "waiting") as StudioStepState,
          },
        ]}
      />

      <Panel
        eyebrow="STEP 1 · PICK AN IDEA"
        title="Start research"
        description="Every source that is set up is read automatically, and the model sorts the evidence. Press Start research on an approved idea."
        action={<span className="activity-count">{approvedProposals.length} approved</span>}
      >
        <ErrorOrLoading error={proposals.error} loading={proposals.loading} />
        {connectors.error ? <Notice tone="error">{connectors.error}</Notice> : null}
        {connectors.data ? (
          <>
            <details className="research-provider-selection research-sources-disclosure">
              <summary>
                <span className="intel-kicker">SOURCES</span>
                <strong>{sourceChoice ? "Your choice" : "Automatic"}: Wikipedia + {selectedConnectors.filter((name) => name !== "wikipedia").length} more</strong>
                <span className="intel-muted">Request cap: {connectors.data.limits.max_external_requests ?? "not reported"}</span>
              </summary>
              <div className="research-connector-grid">
                {connectorItems.map((connector) => (
                  <label className={`research-connector-option ${connector.configured ? "" : "is-disabled"}`} key={connector.name}>
                    <input
                      checked={connector.name === "wikipedia" || selectedConnectors.includes(connector.name)}
                      disabled={!connector.configured || connector.name === "wikipedia"}
                      onChange={() => toggleConnector(connector.name)}
                      type="checkbox"
                    />
                    <span><strong>{connectorNames[connector.name]}</strong><small>{connector.configured ? connector.description : `${connector.status.replaceAll("_", " ")} — unavailable for selection.`}</small></span>
                    <StatusBadge value={connector.status} />
                  </label>
                ))}
              </div>
              <label className="research-model-consent">
                <input checked={allowModelProcessing} onChange={(event) => setAllowModelProcessing(event.target.checked)} type="checkbox" />
                <span><strong>Allow model processing</strong><small>On by default. Sends the approved idea and bounded excerpts to the configured model so it can pick out and cross-check claims. Turn it off to collect sources with rules only.</small></span>
              </label>
              <p className="intel-muted">Reads: {["wikipedia" as ResearchConnectorName, ...selectedConnectors.filter((name) => name !== "wikipedia")].map((name) => connectorNames[name]).join(", ")}. {connectors.data.notice}</p>
            </details>
            {approvedProposals.length === 0 && !proposals.loading ? (
              <div className="intel-empty"><span><Archive size={18} /></span><strong>Nothing approved yet</strong><p>Approve an opportunity in the Opportunity Radar and it appears here, ready for research.</p></div>
            ) : (
              <div className="research-approved-list">
                {approvedProposals.map((proposal) => {
                  const existing = dossierByProposal.get(proposal.id);
                  return (
                    <article className="research-approved-card" key={proposal.id}>
                      <div className="research-approved-copy">
                        <div className="intel-meta-line"><StatusBadge value="approved" /><span>Approved in the Opportunity Radar</span></div>
                        <h3>{proposal.working_title}</h3>
                        <p>{proposal.content.central_question || "No central research question was supplied."}</p>
                      </div>
                      {existing ? (
                        <button className="intel-secondary-button" onClick={() => setSelectedDossierId(existing.id)} type="button">
                          Open dossier <ChevronRight size={13} />
                        </button>
                      ) : (
                        <div className="research-card-actions">
                        <button
                          className="intel-secondary-button"
                          disabled={busyAction !== null}
                          onClick={() => void archiveProposal(proposal)}
                          title="Remove it from this list. You can approve it again from the Opportunity Radar."
                          type="button"
                        >
                          Remove
                        </button>
                        <button
                          className="intel-approve-button"
                          disabled={busyAction === `create:${proposal.id}`}
                          onClick={() => void createDossier(proposal)}
                          type="button"
                        >
                          {busyAction === `create:${proposal.id}` ? <LoaderCircle className="spin" size={13} /> : <FilePlus2 size={14} />}
                          Start research
                        </button>
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>
            )}
          </>
        ) : null}
      </Panel>

      <Panel
        eyebrow="STEP 2 · EVIDENCE"
        title="Dossiers"
        description="Open one to see what was found, the claims a script can cite, and what is still missing."
        action={<button className="intel-secondary-button" onClick={() => { dossiers.refresh(); if (selectedDossierId) setDetailRevision((value) => value + 1); }} type="button"><RefreshCw size={13} /> Refresh</button>}
      >
        <ErrorOrLoading error={dossiers.error} loading={dossiers.loading} />
        {dossiers.data?.items.length === 0 ? <p className="intel-muted">No dossiers yet. Start one from an approved opportunity above.</p> : null}
        {dossierItems.length > 0 ? (
          <label className="research-dossier-selector">
            <span>Selected dossier</span>
            <select aria-label="Select research dossier" onChange={(event) => setSelectedDossierId(event.target.value || null)} value={selectedDossierId ?? ""}>
              <option value="">Choose a dossier…</option>
              {dossierItems.map((dossier) => <option key={dossier.id} value={dossier.id}>{dossier.title} · {label(dossier.status)}</option>)}
            </select>
          </label>
        ) : null}
        {detailError ? <Notice tone="error">{detailError}</Notice> : null}
        {detailLoading && !detail ? <div aria-label="Loading dossier" className="intel-loading" role="status"><span /><span /></div> : null}
        {detail && detail.dossier.id === selectedDossierId ? (
          <div className="research-detail">
            <div className="research-detail-header">
              <div><div className="intel-meta-line"><StatusBadge value={detail.dossier.status} /><span>Linked proposal · {detail.proposal.status}</span><span>{displayDate(detail.dossier.updated_at)}</span></div><h3>{detail.dossier.title}</h3><p>{detail.proposal.central_question || "No central question recorded."}</p></div>
              <div className="research-detail-actions">
                {activeStatuses.includes(detail.dossier.status) ? (
                  <>
                    {detail.dossier.status !== "queued" ? <button className="intel-secondary-button" disabled={Boolean(busyAction)} onClick={() => void runControl("pause")} type="button"><Pause size={13} /> Pause</button> : null}
                    <button className="intel-danger-button" disabled={Boolean(busyAction)} onClick={() => void runControl("cancel")} type="button"><X size={13} /> Cancel</button>
                  </>
                ) : null}
                {detail.dossier.status === "paused" ? <button className="intel-approve-button" disabled={Boolean(busyAction)} onClick={() => void runControl("resume")} type="button"><Play size={13} /> Resume</button> : null}
                {detail.dossier.status === "failed" ? <button className="intel-approve-button" disabled={Boolean(busyAction)} onClick={() => void runControl("retry")} type="button"><RefreshCw size={13} /> Retry</button> : null}
                {!activeStatuses.includes(detail.dossier.status) && !["paused", "cancelled", "rejected"].includes(detail.dossier.status) ? <button className="intel-secondary-button" disabled={Boolean(busyAction)} onClick={() => void runControl("deepen")} title="Read every source again in full, stay on one case and look for a second source for each claim" type="button"><RefreshCw size={13} /> Research again</button> : null}
                <button className="intel-secondary-button" disabled={Boolean(busyAction)} onClick={() => void downloadExport()} type="button"><ArrowDownToLine size={13} /> Export</button>
              </div>
            </div>

            <div className="research-progress-row">
              <div className="run-progress-track" role="progressbar" aria-label={`Dossier progress ${Math.round(detail.dossier.progress * 100)}%`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(detail.dossier.progress * 100)}><span style={{ width: `${Math.min(100, Math.max(0, detail.dossier.progress * 100))}%` }} /></div>
              <span>{Math.round(detail.dossier.progress * 100)}% · {detail.dossier.current_node ? label(detail.dossier.current_node) : "waiting"}</span>
            </div>
            <div className="research-metrics">
              <div><span>Sources</span><strong>{detail.sources.length}</strong></div>
              <div><span>Claims</span><strong>{detail.claims.length}</strong></div>
              <div><span>External requests</span><strong>{detail.dossier.latest_run?.external_request_count ?? 0} / {String(detail.dossier.cost_controls.max_external_requests ?? "—")}</strong></div>
              <div><span>Model calls</span><strong>{detail.dossier.latest_run?.model_call_count ?? 0} / {String(detail.dossier.cost_controls.max_model_calls ?? "—")}</strong></div>
            </div>

            <StudioMeter
              label="Evidence for a script"
              note={detail.claims.length >= MIN_SCRIPT_CLAIMS
                ? "Enough sourced claims to write from. Review them, then mark the dossier ready below."
                : "Too few sourced claims to write a full film. Add a source or a claim below, or retry the research."}
              target={MIN_SCRIPT_CLAIMS}
              unit="claims"
              value={detail.claims.length}
            />

            {detail.dossier.latest_run?.error_summary && Object.keys(detail.dossier.latest_run.error_summary).length > 0 ? (
              <details className="research-disclosure"><summary>Run warnings and errors</summary><pre>{JSON.stringify(detail.dossier.latest_run.error_summary, null, 2)}</pre></details>
            ) : null}

            <section className="research-subsection">
              <div className="research-section-heading"><div><span className="intel-kicker">PROVENANCE REGISTER</span><h4>Sources ({detail.sources.length})</h4></div><span className="intel-muted">Score is a triage rubric, not truth.</span></div>
              {detail.sources.length === 0 ? <p className="intel-muted">No source records have been collected or attached.</p> : (
                <div className="research-source-list">
                  {detail.sources.map((source) => {
                    const draft = sourceDrafts[source.id] ?? { group: source.independence_group, rationale: source.independence_rationale };
                    return (
                      <article className="research-record-card" key={source.id}>
                        <div className="research-record-header"><div><h5>{source.title}</h5><p>{source.publisher}{source.author ? ` · ${source.author}` : ""} · {source.provider} · {label(source.access_level)}</p></div><StatusBadge value={source.source_type} /></div>
                        {source.url ? <a className="research-source-url" href={source.url} rel="noreferrer" target="_blank">{source.url}</a> : null}
                        <div className="research-record-meta"><span>Published: {displayDate(source.published_at)}</span><span>Event date: {displayDate(source.event_date)}</span><span>Evaluation: {Math.round(source.evaluation_score)}/100</span>{source.evaluation?.off_case ? <span title="This source does not name the case the dossier is about. It stays on file and is not written from.">Another case — set aside</span> : null}<span>License: {source.license_name || "Not recorded; check the item-level terms"}</span></div>
                        {source.excerpt ? <blockquote>{source.excerpt}</blockquote> : <p className="intel-muted">No excerpt stored. Catalog metadata alone is a lead, not a quotation.</p>}
                        <details className="research-independence-edit"><summary>Review source independence grouping</summary>
                          <div className="research-inline-form"><label>Human-set group<input maxLength={300} onChange={(event) => setSourceDrafts((current) => ({ ...current, [source.id]: { ...draft, group: event.target.value } }))} value={draft.group} /></label><label>Reason / lineage note<input maxLength={600} onChange={(event) => setSourceDrafts((current) => ({ ...current, [source.id]: { ...draft, rationale: event.target.value } }))} value={draft.rationale} /></label><button className="intel-secondary-button" disabled={editingLocked || busyAction === `source:${source.id}`} onClick={() => void saveSourceIndependence(source)} type="button">Save grouping</button></div>
                        </details>
                      </article>
                    );
                  })}
                </div>
              )}
            </section>

            <div className="research-two-column">
              <section className="research-subsection">
                <div className="research-section-heading"><div><span className="intel-kicker">CLAIM / CITATION LEDGER</span><h4>Claims ({detail.claims.length})</h4></div></div>
                {detail.claims.length === 0 ? <p className="intel-muted">No claims are recorded. Claims should be atomic, scoped, and tied to exact source quotations.</p> : (
                  <div className="research-claim-list">
                    {detail.claims.map((claim) => {
                      const draft = claimDrafts[claim.id] ?? { atomicity: claim.atomicity_status, review: claim.review_status, note: claim.review_note ?? "" };
                      return (
                        <article className="research-record-card" key={claim.id}>
                          <div className="research-record-header"><h5>{claim.text}</h5><StatusBadge value={claim.review_status} /></div>
                          <div className="research-meta-tags"><span>{label(claim.claim_type)}</span><span>{claim.created_by === "agent" ? "Agent-suggested" : "Human-entered"}</span><span>{claim.is_material ? "Material" : "Non-material"}</span></div>
                          <label className="research-claim-note">Scope note<p>{claim.scope_note || "No scope note."}</p></label>
                          {claim.evidence.length ? <div className="research-evidence-list">{claim.evidence.map((evidence) => {
                            const citation = citationById.get(evidence.citation_id);
                            const source = sourceById.get(evidence.source_id);
                            return <div className="research-evidence-item" key={evidence.id}><div><strong>{source?.title ?? "Source not found"}</strong><span>{label(evidence.relationship)} · {evidence.confidence} confidence · {citation?.quote_verified ? "exact quote matched stored excerpt" : "quote not verified against excerpt"}</span></div>{citation ? <blockquote>“{citation.quote}”<small>{citation.locator || "No locator recorded"}</small></blockquote> : null}<p>{evidence.rationale}</p></div>;
                          })}</div> : <p className="research-gap-note">No citation is linked to this claim.</p>}
                          <div className="research-inline-form research-claim-review"><label>Atomicity<select onChange={(event) => setClaimDrafts((current) => ({ ...current, [claim.id]: { ...draft, atomicity: event.target.value } }))} value={draft.atomicity}><option value="candidate">Candidate</option><option value="atomic">Atomic</option><option value="compound">Compound</option></select></label><label>Human review status<select onChange={(event) => setClaimDrafts((current) => ({ ...current, [claim.id]: { ...draft, review: event.target.value } }))} value={draft.review}><option value="unreviewed">Unreviewed</option><option value="in_review">In review</option><option value="contested">Contested</option><option value="resolved">Resolved (editorial status only)</option><option value="excluded">Excluded</option></select></label><label>Review note<input maxLength={2000} onChange={(event) => setClaimDrafts((current) => ({ ...current, [claim.id]: { ...draft, note: event.target.value } }))} value={draft.note} /></label><button className="intel-secondary-button" disabled={editingLocked || busyAction === `claim:${claim.id}`} onClick={() => void saveClaimReview(claim)} type="button">Save claim review</button></div>
                        </article>
                      );
                    })}
                  </div>
                )}
              </section>

              <section className="research-subsection">
                <div className="research-section-heading"><div><span className="intel-kicker">DATE BASIS IS EXPLICIT</span><h4>Chronology ({detail.chronology.length})</h4></div></div>
                {detail.chronology.length === 0 ? <p className="intel-muted">No chronology entries. Publication date is not the event date.</p> : (
                  <ol className="research-chronology">{detail.chronology.map((entry) => <li key={entry.id}><strong>{entry.date_label}</strong><p>{entry.description}</p><span>{label(entry.date_basis)} · {sourceById.get(entry.source_id)?.title ?? "Unknown source"}</span></li>)}</ol>
                )}
                <div className="research-agent-list"><div className="research-section-heading"><div><span className="intel-kicker">SPECIALIST PASSES</span><h4>Research agents ({detail.agents.length})</h4></div></div>
                  {detail.agents.length === 0 ? <p className="intel-muted">Agent runs will appear after the worker reaches those checkpoints.</p> : detail.agents.map((agent) => <details className="research-agent-row" key={agent.id}><summary><span>{label(agent.agent_name)}</span><StatusBadge value={agent.status} /><small>{agent.analysis_method} · {agent.input_tokens + agent.output_tokens} tokens observed</small></summary><p>{String(agent.output.summary ?? "No summary recorded.")}</p>{agent.warning_codes.length ? <p className="intel-muted">Warnings: {agent.warning_codes.map(label).join(", ")}</p> : null}</details>)}
                </div>
              </section>
            </div>

            <details className="research-disclosure research-add-evidence">
            <summary>Add your own source or claim</summary>
            <div className="research-edit-grid">
              <section className="research-subsection">
                <div className="research-section-heading"><div><span className="intel-kicker">HUMAN-SUPPLIED PROVENANCE</span><h4><Plus size={14} /> Attach source</h4></div></div>
                <form className="research-form" onSubmit={(event) => void submitSource(event)}>
                  <label>Source title<input maxLength={1000} minLength={3} onChange={(event) => setDraftSource((current) => ({ ...current, title: event.target.value }))} required value={draftSource.title} /></label>
                  <div className="research-form-row"><label>Public URL<input onChange={(event) => setDraftSource((current) => ({ ...current, url: event.target.value }))} placeholder="https://…" type="url" value={draftSource.url} /></label><label>Publisher / institution<input maxLength={300} onChange={(event) => setDraftSource((current) => ({ ...current, publisher: event.target.value }))} value={draftSource.publisher} /></label></div>
                  <div className="research-form-row"><label>Publication date<input onChange={(event) => setDraftSource((current) => ({ ...current, published_at: event.target.value }))} type="date" value={draftSource.published_at} /></label><label>Event date (if known)<input onChange={(event) => setDraftSource((current) => ({ ...current, event_date: event.target.value }))} type="date" value={draftSource.event_date} /></label></div>
                  <label>Source type<select onChange={(event) => setDraftSource((current) => ({ ...current, source_type: event.target.value }))} value={draftSource.source_type}><option value="unverified">Unverified lead</option><option value="primary_source">Primary source</option><option value="government_institutional">Government / institution</option><option value="academic">Academic</option><option value="reputable_news">News reporting</option><option value="specialist_publication">Specialist publication</option><option value="commentary">Commentary</option><option value="social_media">Social media</option></select></label>
                  <label>Bounded excerpt<textarea maxLength={5000} onChange={(event) => setDraftSource((current) => ({ ...current, excerpt: event.target.value }))} rows={4} value={draftSource.excerpt} /></label>
                  <label className="research-checkbox"><input checked={draftSource.fetch_public_url} onChange={(event) => setDraftSource((current) => ({ ...current, fetch_public_url: event.target.checked }))} type="checkbox" /><span>Fetch a public HTML, text, or bounded PDF excerpt from this URL. No paywall or access-control bypass is attempted.</span></label>
                  <button className="intel-approve-button" disabled={editingLocked || busyAction === "source"} type="submit">{busyAction === "source" ? <LoaderCircle className="spin" size={13} /> : <Plus size={13} />} Attach source</button>
                </form>
              </section>

              <section className="research-subsection">
                <div className="research-section-heading"><div><span className="intel-kicker">CLAIM / CITATION LEDGER</span><h4><Plus size={14} /> Add a claim</h4></div></div>
                <form className="research-form" onSubmit={(event) => void submitClaim(event)}>
                  <label>Atomic claim text<textarea maxLength={800} minLength={8} onChange={(event) => setDraftClaim((current) => ({ ...current, text: event.target.value }))} required rows={3} value={draftClaim.text} /></label>
                  <label>Claim type<select onChange={(event) => setDraftClaim((current) => ({ ...current, claim_type: event.target.value as typeof current.claim_type }))} value={draftClaim.claim_type}><option value="historical_fact">Historical claim (unverified)</option><option value="source_assertion">Source assertion</option><option value="interpretation">Interpretation</option><option value="date">Date</option></select></label>
                  <label>Link a source<select onChange={(event) => setDraftClaim((current) => ({ ...current, source_id: event.target.value }))} value={draftClaim.source_id}><option value="">No source yet</option>{detail.sources.map((source) => <option key={source.id} value={source.id}>{source.title}</option>)}</select></label>
                  {draftClaim.source_id ? <>
                    <label>Exact quotation from stored excerpt/title<textarea maxLength={1200} minLength={8} onChange={(event) => setDraftClaim((current) => ({ ...current, quote: event.target.value }))} required rows={3} value={draftClaim.quote} /></label>
                    <label>Locator (page, paragraph, catalog ID)<input maxLength={300} minLength={2} onChange={(event) => setDraftClaim((current) => ({ ...current, locator: event.target.value }))} required value={draftClaim.locator} /></label>
                    <div className="research-form-row"><label>Relationship<select onChange={(event) => setDraftClaim((current) => ({ ...current, relationship: event.target.value as typeof current.relationship }))} value={draftClaim.relationship}><option value="context">Context</option><option value="supports">Supports</option><option value="refutes">Refutes</option></select></label><label>Confidence (editorial)<select onChange={(event) => setDraftClaim((current) => ({ ...current, confidence: event.target.value as typeof current.confidence }))} value={draftClaim.confidence}><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label></div>
                  </> : <p className="intel-muted">A claim without evidence remains an explicit gap; it cannot clear citation or corroboration gates.</p>}
                  <button className="intel-approve-button" disabled={editingLocked || busyAction === "claim"} type="submit">{busyAction === "claim" ? <LoaderCircle className="spin" size={13} /> : <Plus size={13} />} Save claim</button>
                </form>
              </section>
            </div>
            </details>

            <section className="research-subsection research-readiness">
              <div className="research-section-heading"><div><span className="intel-kicker">PROCESS GATES ONLY</span><h4><ShieldCheck size={15} /> Readiness and human review</h4></div><StatusBadge value={readiness?.status ?? "not computed"} /></div>
              <Notice>These checks are advisory. You decide: choose “Ready for future development” to approve this dossier for scripting even when some checks show warnings.</Notice>
              {gates.length ? <div className="research-gate-list">{gates.map((gate: ResearchReadinessGate) => <div className="research-gate-row" key={gate.key}><StatusBadge value={gate.status} /><div><strong>{label(gate.key)}</strong><p>{gate.reason}</p>{gate.key === "sensitive_topic_handling" && gate.status !== "pass" ? <label className="research-checkbox research-gate-ack" data-testid="sensitive-ack"><input checked={reviewDraft.sensitiveAcknowledgement} onChange={(event) => setReviewDraft((current) => ({ ...current, sensitiveAcknowledgement: event.target.checked }))} type="checkbox" /><span>I have reviewed how this sensitive topic and the people affected are handled. Saved with the next human review.</span></label> : null}</div>{gate.status === "warning" ? <span className="research-blocking">Advisory: you can still approve</span> : null}</div>)}</div> : <p className="intel-muted">Readiness gates will be populated after the workflow checkpoint.</p>}
              {!["queued", "running"].includes(detail.dossier.status) ? (
                <form className="research-review-form" onSubmit={(event) => void submitReview(event)}>
                  <label>Human review outcome<select onChange={(event) => setReviewDraft((current) => ({ ...current, outcome: event.target.value as typeof current.outcome }))} value={reviewDraft.outcome}><option value="needs_more_research">Needs more research</option><option value="rejected">Reject dossier</option><option value="ready_for_future_development">Ready for future development (approve for scripting)</option></select></label>
                  <label>Reviewer note<textarea maxLength={3000} onChange={(event) => setReviewDraft((current) => ({ ...current, note: event.target.value }))} rows={3} value={reviewDraft.note} /></label>
                  <button className="intel-approve-button" disabled={busyAction === "review"} type="submit">{busyAction === "review" ? <LoaderCircle className="spin" size={13} /> : <Check size={13} />} Record human review</button>
                </form>
              ) : <p className="intel-muted">Human review unlocks after the durable research workflow finishes.</p>}
              <div className="research-review-history">
                <h5>Human review history</h5>
                {detail.reviews.length ? detail.reviews.map((review) => (
                  <article key={review.id}>
                    <div><StatusBadge value={review.outcome} /><span>{displayDate(review.created_at)} · {review.reviewer_label}</span></div>
                    <p>{review.note || "No reviewer note supplied."}</p>
                    {review.sensitive_handling_acknowledged ? <small>Sensitive-topic acknowledgement recorded.</small> : null}
                  </article>
                )) : <p className="intel-muted">No human review has been recorded yet.</p>}
              </div>
            </section>
          </div>
        ) : null}
      </Panel>
    </div>
  );
}
