"use client";

import {
  AlertTriangle,
  ArrowDownToLine,
  ArrowUpFromLine,
  BadgeCheck,
  BookOpen,
  Check,
  ChevronDown,
  CircleHelp,
  Clock3,
  FileCheck2,
  FileText,
  GitBranch,
  History,
  LoaderCircle,
  LockKeyhole,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  X,
} from "lucide-react";
import Link from "next/link";
import { ScriptQuality } from "@/components/script-quality";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent, ReactNode } from "react";

import {
  approveNarrative,
  approveScriptProject,
  cancelScriptProject,
  createScriptProject,
  importScript,
  createScriptResearchRequest,
  exportScriptProject,
  getScriptProject,
  listProposals,
  listResearchDossiers,
  listScriptProjects,
  pauseScriptProject,
  requestScriptChanges,
  resolveScriptResearchRequest,
  resumeScriptProject,
  retryScriptProject,
  reviseNarrative,
  reviseScript,
  startScriptProject,
} from "@/lib/api";
import { ApiError } from "@/lib/api";
import { StudioMeter, StudioSteps, type StudioStep } from "@/components/studio-steps";
import type {
  ScriptActionResult,
  ScriptProject,
  ScriptProjectDetail,
  ScriptResearchRequest,
  ScriptResearchResolutionType,
  ScriptVersion,
} from "@/lib/types";

const processingStatuses = new Set(["queued", "running", "retrying"]);
// Same reading pace the Production Studio uses to check a script's length.
const WORDS_PER_MINUTE = 150;

function scriptSteps(status: string | null): StudioStep[] {
  const order = ["pick", "structure", "narration", "final", "approved"];
  const at = !status || status === "draft"
    ? "pick"
    : status === "awaiting_story_approval"
      ? "structure"
      : status === "awaiting_final_approval" || status === "requires_correction"
        ? "final"
        : status === "approved"
          ? "approved"
          : "narration";
  const blocked = status === "blocked_research" || status === "awaiting_research" || status === "failed";
  const stateOf = (key: string): StudioStep["state"] => {
    const here = order.indexOf(at);
    const mine = order.indexOf(key);
    if (mine < here) return "done";
    if (mine === here) return blocked ? "blocked" : "active";
    return "waiting";
  };
  return [
    { title: "Pick an idea and its research", detail: "Only a dossier marked ready, with sourced claims, can be written from.", state: stateOf("pick") },
    { title: "The story is planned", detail: "The question, the chapters and the hook are worked out for you. Nothing to approve here.", state: stateOf("structure") },
    { title: "Narration is written", detail: "Every line is tied to a claim from the research.", state: stateOf("narration") },
    { title: "Final check and approve", detail: "Length, evidence links and integrity, then send it to the Production Studio.", state: stateOf("final") },
  ];
}
const narrativeApproaches = [
  "chronological",
  "investigative",
  "question_driven",
  "cause_and_effect",
  "turning_point",
  "character_centred",
  "political_institutional",
  "conflict_consequence",
  "comparative",
  "multi_perspective",
];

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "The script request could not be completed. Check the API connection and try again.";
}

function label(value: string): string {
  return value.replaceAll("_", " ");
}

function displayDate(value: string | null | undefined): string {
  if (!value) return "Not recorded";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Not recorded";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(date);
}

function asObject(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function stringValue(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function objectArray(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value) ? value.map(asObject) : [];
}

function statusTone(value: string): "good" | "bad" | "neutral" {
  if (["approved", "completed", "reviewed", "PASS", "PASS_WITH_REQUIRED_QUALIFICATIONS"].includes(value)) return "good";
  if (["failed", "rejected", "cancelled", "blocked_research", "REQUIRES_CORRECTION", "BLOCKED_PENDING_ADDITIONAL_RESEARCH"].includes(value)) return "bad";
  return "neutral";
}

function StatusBadge({ value }: { value: string }) {
  return <span className={`script-status script-status-${statusTone(value)}`}>{label(value)}</span>;
}

function Panel({
  title,
  eyebrow,
  description,
  action,
  children,
  className = "",
}: {
  title: string;
  eyebrow?: string;
  description?: string;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`panel intel-panel script-panel ${className}`}>
      <div className="section-heading intel-panel-heading">
        <div>
          {eyebrow ? <p className="eyebrow">{eyebrow}</p> : null}
          <h2>{title}</h2>
          {description ? <p className="section-description">{description}</p> : null}
        </div>
        {action ? <div className="script-panel-action">{action}</div> : null}
      </div>
      {children}
    </section>
  );
}

function Notice({
  tone = "info",
  children,
}: {
  tone?: "info" | "success" | "error";
  children: ReactNode;
}) {
  const Icon = tone === "error" ? AlertTriangle : tone === "success" ? Check : CircleHelp;
  return (
    <div className={`intel-notice ${tone === "error" ? "intel-notice-error" : tone === "success" ? "intel-notice-success" : ""}`} role={tone === "error" ? "alert" : "status"}>
      <Icon aria-hidden="true" size={15} />
      <span>{children}</span>
    </div>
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

function ProjectCard({
  project,
  selected,
  onSelect,
}: {
  project: ScriptProject;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      aria-current={selected ? "true" : undefined}
      className={`script-project-card ${selected ? "is-selected" : ""}`}
      onClick={onSelect}
      type="button"
    >
      <span className="script-project-card-head">
        <strong>{project.title}</strong>
        <StatusBadge value={project.status} />
      </span>
      <span className="script-project-card-meta">v{project.version_number} · Updated {displayDate(project.updated_at)}</span>
      <span className="script-project-progress"><span style={{ width: `${Math.max(0, Math.min(100, project.progress * 100))}%` }} /></span>
    </button>
  );
}

function StageList({ stages }: { stages: Record<string, string> }) {
  const entries = Object.entries(stages);
  if (!entries.length) return <p className="intel-muted">No workflow checkpoints have been recorded yet.</p>;
  return (
    <div className="script-stage-list">
      {entries.map(([name, value]) => (
        <div className="script-stage-row" key={name}>
          <span className="script-stage-dot" data-status={value} aria-hidden="true" />
          <span>{label(name)}</span>
          <StatusBadge value={value} />
        </div>
      ))}
    </div>
  );
}

function ScriptContent({
  version,
  editable,
  editedBlocks,
  onEdit,
}: {
  version: ScriptVersion;
  editable: boolean;
  editedBlocks: Record<string, string>;
  onEdit: (blockId: string, value: string) => void;
}) {
  return (
    <div className="script-chapter-list">
      {version.chapters.map((chapter) => (
        <article className="script-chapter" key={chapter.id}>
          <div className="script-chapter-heading">
            <div>
              <p className="eyebrow">CHAPTER {String(chapter.order_index + 1).padStart(2, "0")} · {chapter.chapter_key}</p>
              <h3>{chapter.title}</h3>
              <p>{chapter.purpose}</p>
            </div>
            <span className="script-word-count">{chapter.narration_blocks.reduce((total, block) => total + block.word_count, 0)} words</span>
          </div>
          {chapter.opening_question ? <p className="script-opening-question">{chapter.opening_question}</p> : null}
          {chapter.narration_blocks.map((block) => (
            <div className="script-narration-block" id={`block-${block.block_key}`} key={block.id}>
              {editable ? (
                <label className="script-edit-label">
                  <span>Narration · {block.block_key}</span>
                  <textarea
                    aria-label={`Edit narration ${block.block_key}`}
                    maxLength={20000}
                    onChange={(event) => onEdit(block.id, event.target.value)}
                    rows={5}
                    value={editedBlocks[block.id] ?? block.text}
                  />
                </label>
              ) : (
                <p className="script-narration-text">{block.text}</p>
              )}
              {block.delivery_notes ? <p className="script-delivery-note"><span>Delivery</span> {block.delivery_notes}</p> : null}
              <div className="script-reference-list" aria-label="Evidence references">
                {block.claim_ids.length ? block.claim_ids.map((id) => <span className="script-reference" key={id}>Claim {id}</span>) : <span className="script-reference script-reference-warning">No claim link</span>}
                {block.qualifications.map((qualification, index) => <span className="script-qualification" key={`${block.id}-qualification-${index}`}>{qualification}</span>)}
              </div>
            </div>
          ))}
          {chapter.ending ? <p className="script-chapter-ending"><span>Transition</span> {chapter.ending}</p> : null}
        </article>
      ))}
      {!version.chapters.length ? <p className="intel-muted">No narration chapters have been persisted for this version.</p> : null}
    </div>
  );
}

function SceneList({ scenes }: { scenes: ScriptVersion["scenes"] }) {
  if (!scenes.length) return <p className="intel-muted">Scene concepts are added after the narrative checkpoint is approved.</p>;
  return (
    <div className="script-scene-list">
      {scenes.map((scene) => (
        <article className="script-scene-card" key={scene.id}>
          <div className="script-record-heading"><div><span>{scene.chapter_key} · {label(scene.visual_category)}</span><h4>{scene.title}</h4></div><small>{scene.estimated_duration_seconds}s</small></div>
          <p>{scene.purpose}</p>
          <p className="script-visual-concept">{scene.visual_intention}</p>
          {scene.factual_constraints.length ? <ul>{scene.factual_constraints.map((constraint, index) => <li key={`${scene.id}-constraint-${index}`}>{constraint}</li>)}</ul> : null}
          <p className="script-scene-transition">{scene.transition}</p>
        </article>
      ))}
    </div>
  );
}

export default function ScriptStudio() {
  const loadProjects = useCallback(() => listScriptProjects({ limit: 100 }), []);
  const loadProposals = useCallback(() => listProposals({ limit: 100, status: "approved" }), []);
  const loadDossiers = useCallback(() => listResearchDossiers({ limit: 100, status: "reviewed" }), []);
  const projects = useRemote(loadProjects);
  const proposals = useRemote(loadProposals);
  const dossiers = useRemote(loadDossiers);

  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(null);
  const [detailState, setDetailState] = useState<{
    id: string;
    detail?: ScriptProjectDetail;
    error?: string;
    loading?: boolean;
  } | null>(null);
  const [detailRevision, setDetailRevision] = useState(0);
  const [displayVersionId, setDisplayVersionId] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ tone: "success" | "error"; message: string } | null>(null);

  const [selectedProposalId, setSelectedProposalId] = useState("");
  const [selectedDossierId, setSelectedDossierId] = useState("");
  const [projectTitle, setProjectTitle] = useState("");
  const [runtimeMinutes, setRuntimeMinutes] = useState(12);
  const [tone, setTone] = useState<"measured" | "cinematic" | "investigative" | "educational" | "reflective">("measured");
  const [allowModelProcessing, setAllowModelProcessing] = useState(false);
  const [scriptMode, setScriptMode] = useState<"write" | "upload">("write");
  const [ownScript, setOwnScript] = useState("");
  const [ownFile, setOwnFile] = useState<File | null>(null);

  const [narrativeDraft, setNarrativeDraft] = useState({
    versionId: null as string | null,
    centralQuestion: "",
    premise: "",
    thesis: "",
    approach: "question_driven",
    note: "",
  });
  const [approvalNote, setApprovalNote] = useState("");
  const [finalNote, setFinalNote] = useState("");
  const [overrideReason, setOverrideReason] = useState("");
  const [editedBlocks, setEditedBlocks] = useState<Record<string, string>>({});
  const [scriptRevisionNote, setScriptRevisionNote] = useState("Human editorial revision.");
  const [requestText, setRequestText] = useState("");
  const [requestClaimId, setRequestClaimId] = useState("");
  const [requestChapter, setRequestChapter] = useState("");
  const [resolutionTarget, setResolutionTarget] = useState("");
  const [resolutionType, setResolutionType] = useState<ScriptResearchResolutionType>("evidence_added");
  const [resolutionNote, setResolutionNote] = useState("");
  const [relatedClaimIds, setRelatedClaimIds] = useState("");

  const projectItems = useMemo(() => projects.data?.items ?? [], [projects.data]);
  const proposalItems = useMemo(() => proposals.data?.items ?? [], [proposals.data]);
  const dossierItems = useMemo(() => dossiers.data?.items ?? [], [dossiers.data]);
  const resolvedProjectId = selectedProjectId ?? projectItems[0]?.id ?? null;
  const resolvedProposalId = selectedProposalId || proposalItems[0]?.id || "";
  const detail = detailState?.id === resolvedProjectId ? detailState.detail ?? null : null;
  const detailError = detailState?.id === resolvedProjectId ? detailState.error ?? null : null;
  const detailLoading = Boolean(resolvedProjectId && detailState?.id !== resolvedProjectId);
  const project = detail?.project ?? null;
  const activeVersion = detail?.active_version ?? null;
  const displayedVersion = detail?.versions.find((version) => version.id === displayVersionId) ?? activeVersion;
  const displayedIsActive = Boolean(displayedVersion && activeVersion && displayedVersion.id === activeVersion.id);
  const activeArchitecture = asObject(activeVersion?.architecture);
  const activeStoryChapters = objectArray(activeArchitecture.chapters);
  const currentNarrativeDraft = narrativeDraft.versionId === activeVersion?.id
    ? narrativeDraft
    : {
        versionId: activeVersion?.id ?? null,
        centralQuestion: stringValue(activeArchitecture.central_question),
        premise: stringValue(activeArchitecture.premise),
        thesis: stringValue(activeArchitecture.thesis),
        approach: stringValue(activeArchitecture.selected_approach, "question_driven"),
        note: "",
      };
  const projectDossiers = useMemo(
    () => dossierItems.filter((dossier) => dossier.proposal_id === resolvedProposalId && dossier.status === "reviewed" && dossier.review_outcome === "ready_for_future_development" && dossier.readiness.can_approve === true && dossier.latest_run?.status === "completed"),
    [dossierItems, resolvedProposalId],
  );
  const selectedProposal = proposalItems.find((proposal) => proposal.id === resolvedProposalId) ?? null;
  const resolvedDossierId = selectedDossierId || projectDossiers[0]?.id || "";
  const selectedDossier = projectDossiers.find((dossier) => dossier.id === resolvedDossierId) ?? null;
  const latestRun = detail?.latest_run ?? null;
  const openRequests = detail?.research_requests.filter((request) => request.status === "open") ?? [];
  const integrityStatus = stringValue(activeVersion?.integrity_report.status, "not_run");
  const editorialIssues = objectArray(detail?.editorial_review.issues);
  const editorialBlockers = editorialIssues.filter((issue) => ["major", "critical"].includes(stringValue(issue.severity)));
  const integrityPassed = ["PASS", "PASS_WITH_REQUIRED_QUALIFICATIONS"].includes(integrityStatus);
  const quality = activeVersion?.integrity_report.editorial_quality as Record<string, unknown> | undefined;
  const qualityApproved = quality?.approved === true;
  const checksClear = Boolean(project?.status === "awaiting_final_approval" && integrityPassed && !openRequests.length && !editorialBlockers.length && qualityApproved);
  // The reviewer decides: approval is offered for every stopped state, with the
  // reasons the system has concerns listed next to the button.
  const canFinalApprove = Boolean(project && ["awaiting_final_approval", "requires_correction", "awaiting_research", "blocked_research", "failed"].includes(project.status));
  const failureReasons = Object.entries(latestRun?.error_summary ?? {}).flatMap(([stage, value]) => {
    if (stage === "message" && typeof value === "string") return [value];
    if (value && typeof value === "object" && "message" in value) return [`${stage.replaceAll("_", " ")}: ${String((value as { message: unknown }).message)}`];
    return [];
  });
  const approvalConcerns = [
    ...failureReasons,
    ...(project && project.status !== "awaiting_final_approval" && project.status !== "failed" ? [`Status is ${project.status.replaceAll("_", " ")}.`] : []),
    ...(activeVersion && !integrityPassed ? [`Integrity check: ${integrityStatus.replaceAll("_", " ").toLowerCase()}.`] : []),
    ...(openRequests.length ? [`${openRequests.length} supplemental research request(s) still open.`] : []),
    ...(editorialBlockers.length ? [`${editorialBlockers.length} major or critical editorial finding(s).`] : []),
  ];
  const changedBlockRows = useMemo(() => {
    if (!activeVersion) return [];
    return activeVersion.chapters.flatMap((chapter) => chapter.narration_blocks)
      .filter((block) => editedBlocks[block.id] !== undefined && editedBlocks[block.id] !== block.text)
      .map((block) => ({ block_id: block.id, text: editedBlocks[block.id] }));
  }, [activeVersion, editedBlocks]);

  useEffect(() => {
    if (!resolvedProjectId) return;
    let active = true;
    const projectId = resolvedProjectId;
    void getScriptProject(projectId)
      .then((result) => {
        if (active) setDetailState({ id: projectId, detail: result });
      })
      .catch((reason: unknown) => {
        if (active) setDetailState({ id: projectId, error: errorMessage(reason) });
      });
    return () => {
      active = false;
    };
  }, [resolvedProjectId, detailRevision]);

  const currentProjectId = project?.id;
  const currentProjectStatus = project?.status;
  useEffect(() => {
    if (!currentProjectId || !currentProjectStatus || !processingStatuses.has(currentProjectStatus)) return;
    const timer = window.setInterval(() => setDetailRevision((value) => value + 1), 2800);
    return () => window.clearInterval(timer);
  }, [currentProjectId, currentProjectStatus]);

  const refreshDetail = useCallback(() => setDetailRevision((value) => value + 1), []);

  function updateNarrativeField(
    field: "centralQuestion" | "premise" | "thesis" | "approach" | "note",
    value: string,
  ) {
    setNarrativeDraft({
      ...currentNarrativeDraft,
      versionId: activeVersion?.id ?? null,
      [field]: value,
    });
  }

  async function runAction(action: string, operation: () => Promise<ScriptActionResult>) {
    if (!project) return;
    setBusyAction(action);
    setFeedback(null);
    try {
      const result = await operation();
      setFeedback({ tone: "success", message: result.message });
      if (result.project.active_version_id) setDisplayVersionId(result.project.active_version_id);
      projects.refresh();
      refreshDetail();
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  async function handleCreateProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedProposal || !selectedDossier || !allowModelProcessing) return;
    setBusyAction("create");
    setFeedback(null);
    try {
      const created = await createScriptProject({
        proposal_id: selectedProposal.id,
        research_dossier_id: selectedDossier.id,
        title: projectTitle.trim() || selectedProposal.working_title,
        config: {
          target_runtime_minutes: runtimeMinutes,
          preferred_chapter_count: 0,
          tone,
          allow_model_processing: true,
        },
      });
      setFeedback({ tone: "success", message: "Script project created. Model processing has not started; choose Start when ready." });
      setProjectTitle("");
      setSelectedProjectId(created.id);
      projects.refresh();
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  async function handleImportScript(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedProposal || !selectedDossier || (!ownFile && !ownScript.trim())) return;
    setBusyAction("import");
    setFeedback(null);
    try {
      let file: { filename: string; file_base64: string } | null = null;
      if (ownFile) {
        const bytes = new Uint8Array(await ownFile.arrayBuffer());
        let binary = "";
        for (let index = 0; index < bytes.length; index += 0x8000) {
          binary += String.fromCharCode(...bytes.subarray(index, index + 0x8000));
        }
        file = { filename: ownFile.name, file_base64: btoa(binary) };
      }
      const result = await importScript({
        proposal_id: selectedProposal.id,
        research_dossier_id: selectedDossier.id,
        title: projectTitle.trim() || selectedProposal.working_title,
        ...(file ?? { script_text: ownScript }),
        allow_model_processing: allowModelProcessing,
      });
      setFeedback({ tone: "success", message: result.message });
      setOwnScript("");
      setOwnFile(null);
      setProjectTitle("");
      setSelectedProjectId(result.project.id);
      projects.refresh();
      setDetailRevision((value) => value + 1);
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  async function handleNarrativeRevision(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project || !currentNarrativeDraft.note.trim()) return;
    await runAction("narrative-revise", () => reviseNarrative(project.id, {
      central_question: currentNarrativeDraft.centralQuestion.trim() || undefined,
      premise: currentNarrativeDraft.premise.trim() || undefined,
      thesis: currentNarrativeDraft.thesis.trim() || undefined,
      narrative_approach: currentNarrativeDraft.approach,
      revision_note: currentNarrativeDraft.note.trim(),
    }));
  }

  async function handleScriptRevision(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project || !activeVersion || !changedBlockRows.length || !scriptRevisionNote.trim()) return;
    await runAction("script-revise", () => reviseScript(project.id, {
      base_version_id: activeVersion.id,
      changes: changedBlockRows,
      revision_notes: scriptRevisionNote.trim(),
    }));
  }

  async function handleCreateResearchRequest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project || !activeVersion || requestText.trim().length < 8) return;
    setBusyAction("research-request");
    setFeedback(null);
    try {
      await createScriptResearchRequest(project.id, {
        request_text: requestText.trim(),
        claim_id: requestClaimId.trim() || null,
        chapter_key: requestChapter || null,
        version_id: activeVersion.id,
      });
      setRequestText("");
      setRequestClaimId("");
      setRequestChapter("");
      setFeedback({ tone: "success", message: "Supplemental research request recorded. Final approval is blocked until it is resolved." });
      projects.refresh();
      refreshDetail();
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  async function handleResolveResearchRequest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project || !resolutionTarget || resolutionNote.trim().length < 8) return;
    const claimIds = relatedClaimIds.split(/[\s,]+/).map((value) => value.trim()).filter(Boolean);
    if (resolutionType === "evidence_added" && !claimIds.length) return;
    await runAction("research-resolve", () => resolveScriptResearchRequest(project.id, resolutionTarget, {
      resolution_type: resolutionType,
      resolution_note: resolutionNote.trim(),
      related_claim_ids: claimIds,
    }));
    setResolutionTarget("");
    setResolutionNote("");
    setRelatedClaimIds("");
  }

  async function handleExport() {
    if (!project) return;
    setBusyAction("export");
    setFeedback(null);
    try {
      const result = await exportScriptProject(project.id);
      const blob = new Blob([JSON.stringify(result.content, null, 2)], { type: result.media_type || "application/json" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = result.filename;
      anchor.click();
      URL.revokeObjectURL(url);
      setFeedback({ tone: "success", message: "Structured script export downloaded." });
    } catch (reason) {
      setFeedback({ tone: "error", message: errorMessage(reason) });
    } finally {
      setBusyAction(null);
    }
  }

  const submitDisabled = busyAction !== null;
  const targetWords = Math.round((project?.config.target_runtime_minutes ?? 0) * WORDS_PER_MINUTE);

  return (
    <div className="script-studio">
      <StudioSteps label="Script steps" steps={scriptSteps(project?.status ?? null)} />

      {feedback ? <Notice tone={feedback.tone}>{feedback.message}</Notice> : null}

      <div className="script-studio-grid">
        <main className="script-main-column">
          {!resolvedProjectId ? (
            <Panel eyebrow="SCRIPT PROJECT" title="No script project selected" description="Create one from an approved proposal and a ready Phase 3 dossier, or choose an existing project from the list.">
              {projects.error ? <Notice tone="error">{projects.error}</Notice> : null}
              {projects.loading ? <div aria-label="Loading projects" className="intel-loading" role="status"><span /><span /></div> : null}
              {!projects.loading && !projectItems.length ? <p className="intel-muted">Your first project will appear here after creation.</p> : null}
            </Panel>
          ) : null}

          {detailLoading ? (
            <Panel eyebrow="DURABLE WORKFLOW" title="Loading script project"><div aria-label="Loading project" className="intel-loading" role="status"><span /><span /></div></Panel>
          ) : null}
          {detailError ? <Notice tone="error">{detailError}</Notice> : null}

          {project && detail ? (
            <>
              <Panel
                className="script-project-overview"
                eyebrow={`PROJECT · v${project.version_number}`}
                title={project.title}
                description={`Linked proposal ${project.proposal_id} · Research dossier ${project.research_dossier_id}`}
                action={
                  <div className="script-overview-actions">
                    <StatusBadge value={project.status} />
                    <button aria-label="Refresh script project" className="icon-button" disabled={detailLoading} onClick={refreshDetail} type="button"><RefreshCw size={15} /></button>
                    {activeVersion ? <button className="secondary-button" disabled={submitDisabled} onClick={() => void handleExport()} type="button">{busyAction === "export" ? <LoaderCircle className="spin" size={14} /> : <ArrowDownToLine size={14} />} Export JSON</button> : null}
                  </div>
                }
              >
                <div className="script-progress-row">
                  <div aria-label="Workflow progress" className="run-progress-track"><span style={{ width: `${Math.max(0, Math.min(100, project.progress * 100))}%` }} /></div>
                  <span>{Math.round(project.progress * 100)}% · {label(project.current_node ?? "not started")}</span>
                </div>
                {activeVersion && targetWords > 0 ? (
                  <StudioMeter
                    label="Length against the runtime target"
                    note={activeVersion.word_count >= targetWords * 0.4
                      ? `About ${activeVersion.estimated_runtime_minutes.toFixed(1)} min of narration.`
                      : `Only about ${activeVersion.estimated_runtime_minutes.toFixed(1)} min of narration: the Production Studio refuses a script under 40% of its target. Send it back for more research.`}
                    target={targetWords}
                    unit="words"
                    value={activeVersion.word_count}
                  />
                ) : null}
                <div className="script-project-metrics">
                  <div><span>Runtime target</span><strong>{project.config.target_runtime_minutes} min</strong></div>
                  <div><span>Chapters</span><strong>{project.config.preferred_chapter_count > 0 ? project.config.preferred_chapter_count : (activeStoryChapters.length || "Automatic")}</strong></div>
                  <div><span>Model consent</span><strong>{project.config.allow_model_processing ? "Enabled by user" : "Off"}</strong></div>
                  <div><span>Research cut-off</span><strong>{displayDate(project.research_cutoff_at)}</strong></div>
                </div>
                <div className="script-control-row">
                  {(project.status === "draft" || project.status === "blocked_research") ? (
                    <button className="primary-button intel-primary-button" disabled={submitDisabled || !project.config.allow_model_processing || project.research_readiness !== "ready_for_script_development"} onClick={() => void runAction("start", () => startScriptProject(project.id))} type="button">
                      {busyAction === "start" ? <LoaderCircle className="spin" size={14} /> : <Play size={14} />} Start story workflow
                    </button>
                  ) : null}
                  {project.status === "paused" ? <button className="primary-button intel-primary-button" disabled={submitDisabled} onClick={() => void runAction("resume", () => resumeScriptProject(project.id))} type="button"><Play size={14} /> Resume from checkpoint</button> : null}
                  {project.status === "failed" || project.status === "requires_correction" ? <button className="secondary-button" disabled={submitDisabled} onClick={() => void runAction("retry", () => retryScriptProject(project.id))} type="button"><RotateCcw size={14} /> Retry eligible stages</button> : null}
                  {processingStatuses.has(project.status) ? <button className="secondary-button" disabled={submitDisabled} onClick={() => void runAction("pause", () => pauseScriptProject(project.id))} type="button"><Pause size={14} /> Pause</button> : null}
                  {processingStatuses.has(project.status) || project.status === "paused" ? <button className="danger-quiet-button" disabled={submitDisabled} onClick={() => void runAction("cancel", () => cancelScriptProject(project.id))} type="button"><X size={14} /> Cancel</button> : null}
                  {project.status === "awaiting_story_approval" ? <span className="script-checkpoint-hint"><LockKeyhole size={14} /> This older project is paused on its story plan. Approve it once below to continue.</span> : null}
                </div>
              </Panel>

              <Panel eyebrow="PHASE 2 + PHASE 3 GATE" title="Research readiness" description="The proposal approval and reviewed dossier are revalidated before queued runs and at workflow checkpoints.">
                <div className="script-readiness-summary">
                  <StatusBadge value={stringValue(detail.research_readiness.status, project.research_readiness)} />
                  <p>{stringValue(detail.research_readiness.reason, "Readiness details are not available.")}</p>
                </div>
                <div className="script-gate-details">
                  <span>Proposal: {stringValue(detail.research_readiness.proposal_status, "unknown")}</span>
                  <span>Dossier: {stringValue(detail.research_readiness.dossier_status, "unknown")}</span>
                  <span>Review outcome: {stringValue(detail.research_readiness.review_outcome, "unknown")}</span>
                </div>
                {project.research_readiness !== "ready_for_script_development" ? <Notice tone="error">The writing workflow cannot proceed while the research gate is blocked. Resolve the issue in the linked Phase 2/3 workflow, then refresh this project.</Notice> : null}
                <p className="script-truth-notice">Research readiness is a process gate. It does not certify that a source, quotation, claim, or historical interpretation is true.</p>
              </Panel>

              {latestRun ? (
                <Panel eyebrow={`DURABLE RUN · #${latestRun.run_number}`} title="Workflow checkpoints" action={<StatusBadge value={latestRun.status} />}>
                  <div className="script-run-summary">
                    <span><Clock3 size={14} /> Started {displayDate(latestRun.started_at ?? latestRun.created_at)}</span>
                    <span>{latestRun.model_call_count} model calls · {latestRun.input_tokens + latestRun.output_tokens} tokens</span>
                    <span>{latestRun.attempt_count} attempt(s)</span>
                  </div>
                  {failureReasons.length ? <Notice tone="error">{failureReasons.join(" · ")}</Notice> : null}
                  <StageList stages={latestRun.stage_status} />
                </Panel>
              ) : null}

              {project.status === "awaiting_story_approval" && activeVersion ? (
                <Panel eyebrow="STORY PLAN (OLDER PROJECT)" title="Review the story architecture" description="Review the central question, thesis, chapter sequence, and retention plan. Narration generation will remain paused until a human records approval.">
                  <Notice>Approval authorizes bounded chapter-level narration drafting only. It does not authorize media generation or imply that the underlying claims are verified.</Notice>
                  <label className="script-field script-approval-note">Approval note <textarea maxLength={3000} onChange={(event) => setApprovalNote(event.target.value)} placeholder="Record what was reviewed or what limits apply." rows={2} value={approvalNote} /></label>
                  <div className="script-control-row">
                    <button className="primary-button intel-primary-button" disabled={submitDisabled} onClick={() => void runAction("story-approve", () => approveNarrative(project.id, approvalNote.trim()))} type="button">{busyAction === "story-approve" ? <LoaderCircle className="spin" size={14} /> : <BadgeCheck size={14} />} Approve structure and queue narration</button>
                  </div>
                </Panel>
              ) : null}

              {activeVersion ? (
                <Panel eyebrow={`NARRATIVE ARCHITECTURE · v${activeVersion.version_number}`} title={activeVersion.central_question || "Documentary story architecture"} description="The architecture is a human-reviewable proposal. Alternatives and uncertainty are retained with the version.">
                  <div className="script-story-overview">
                    <div><span>Approach</span><strong>{label(activeVersion.narrative_approach)}</strong></div>
                    <div><span>Premise</span><p>{stringValue(activeArchitecture.premise, "Not supplied.")}</p></div>
                    <div><span>Working thesis</span><p>{stringValue(activeArchitecture.thesis, "Not supplied.")}</p></div>
                    <div><span>Opening direction</span><p>{stringValue(activeArchitecture.opening_hook_direction, "Not supplied.")}</p></div>
                    <div><span>Ending concept</span><p>{stringValue(activeArchitecture.ending_concept, "Not supplied.")}</p></div>
                  </div>
                  {activeStoryChapters.length ? <div className="script-outline-list"><h3>Chapter outline</h3>{activeStoryChapters.map((chapter, index) => <article key={stringValue(chapter.chapter_key, String(index))}><span>{String(index + 1).padStart(2, "0")}</span><div><strong>{stringValue(chapter.title, stringValue(chapter.chapter_key, "Chapter"))}</strong><p>{stringValue(chapter.purpose, stringValue(chapter.main_question))}</p></div></article>)}</div> : null}
                  {objectArray(activeArchitecture.alternatives).length ? <details className="script-disclosure"><summary><ChevronDown size={14} /> Alternative approaches and trade-offs</summary><div>{objectArray(activeArchitecture.alternatives).map((alternative, index) => <article key={`${stringValue(alternative.approach)}-${index}`}><strong>{label(stringValue(alternative.approach, "Alternative"))}</strong><p>{stringValue(alternative.rationale)}</p><small>Trade-off: {stringValue(alternative.tradeoff)}</small></article>)}</div></details> : null}
                  {project.status === "awaiting_story_approval" ? (
                    <details className="script-edit-disclosure">
                      <summary><GitBranch size={14} /> Propose a narrative revision</summary>
                      <form className="script-form" onSubmit={(event) => void handleNarrativeRevision(event)}>
                        <label className="script-field">Central question<input maxLength={1000} onChange={(event) => updateNarrativeField("centralQuestion", event.target.value)} value={currentNarrativeDraft.centralQuestion} /></label>
                        <div className="script-form-two-column">
                          <label className="script-field">Premise<textarea maxLength={2000} onChange={(event) => updateNarrativeField("premise", event.target.value)} rows={3} value={currentNarrativeDraft.premise} /></label>
                          <label className="script-field">Thesis<textarea maxLength={2000} onChange={(event) => updateNarrativeField("thesis", event.target.value)} rows={3} value={currentNarrativeDraft.thesis} /></label>
                        </div>
                        <label className="script-field">Narrative approach<select onChange={(event) => updateNarrativeField("approach", event.target.value)} value={currentNarrativeDraft.approach}>{narrativeApproaches.map((approach) => <option key={approach} value={approach}>{label(approach)}</option>)}</select></label>
                        <label className="script-field">Revision note<input maxLength={2000} onChange={(event) => updateNarrativeField("note", event.target.value)} placeholder="Why should the architecture change?" required value={currentNarrativeDraft.note} /></label>
                        <button className="secondary-button" disabled={submitDisabled || !currentNarrativeDraft.note.trim()} type="submit">{busyAction === "narrative-revise" ? <LoaderCircle className="spin" size={14} /> : <GitBranch size={14} />} Create new narrative version</button>
                      </form>
                    </details>
                  ) : null}
                </Panel>
              ) : null}

              {activeVersion ? (
                <Panel eyebrow={`EDITORIAL QUALITY · v${activeVersion.version_number}`} title="Script quality assessment" description="Ten categories weighted to 100. A script is approved at 70 or more, with every minimum met and no critical issue; it is corrected and reassessed up to three times before that.">
                  <ScriptQuality quality={quality} versionNumber={activeVersion.version_number} />
                </Panel>
              ) : null}

              {canFinalApprove ? (
                <Panel eyebrow="YOUR ONE APPROVAL" title="Final editorial approval" description="Review narration, claim links, qualifications, scene concepts, integrity findings, and any open research requests before locking the version.">
                  {checksClear ? <Notice tone="success">Integrity checks and editorial blockers are clear for the final human decision. This process result is not a certification of historical truth.</Notice> : (
                    <div data-testid="approval-concerns">
                      <Notice tone="error">The system flagged these issues. You decide: approve to move to the next phase anyway, retry, or request changes.</Notice>
                      <ul className="script-issue-list">{approvalConcerns.map((reason) => <li key={reason}><span>{reason}</span></li>)}</ul>
                    </div>
                  )}
                  {!qualityApproved ? (
                    <div data-testid="quality-override">
                      <Notice tone="error">{quality ? `${String(quality.status)} (${String(quality.total)}/100). ` : "This version has no editorial assessment. "}Production receives only approved scripts. To send this one anyway, write why below; the reason is kept with the approval.</Notice>
                      <label className="script-field script-approval-note">Override reason <textarea maxLength={1000} onChange={(event) => setOverrideReason(event.target.value)} placeholder="Why this script should go to production without editorial approval (at least ten characters)." rows={2} value={overrideReason} /></label>
                    </div>
                  ) : null}
                  <label className="script-field script-approval-note">Final approval note <textarea maxLength={3000} onChange={(event) => setFinalNote(event.target.value)} placeholder="Record the human editorial decision." rows={2} value={finalNote} /></label>
                  <div className="script-control-row">
                    <button className="primary-button intel-primary-button" disabled={submitDisabled || !canFinalApprove || (!qualityApproved && overrideReason.trim().length < 10)} onClick={() => void runAction("final-approve", () => approveScriptProject(project.id, finalNote.trim(), qualityApproved ? "" : overrideReason.trim()))} type="button">{busyAction === "final-approve" ? <LoaderCircle className="spin" size={14} /> : <BadgeCheck size={14} />} {checksClear ? "Approve immutable script version" : qualityApproved ? "Approve anyway and continue" : "Override and send to production"}</button>
                    <button className="secondary-button" disabled={submitDisabled} onClick={() => void runAction("request-changes", () => requestScriptChanges(project.id, finalNote.trim() || "Editorial revision requested."))} type="button"><GitBranch size={14} /> Request changes</button>
                  </div>
                </Panel>
              ) : null}

              {detail.editorial_review.summary ? (
                <Panel eyebrow="EDITORIAL VOICE REVIEW" title="Spoken-language notes" description={stringValue(detail.editorial_review.analysis_method, "Review") + " · language and pacing support, not a substitute for human editorial judgment."}>
                  <p className="script-review-summary">{stringValue(detail.editorial_review.summary)}</p>
                  {editorialIssues.length ? <ul className="script-issue-list">{editorialIssues.map((issue, index) => <li key={`editorial-${index}`}><StatusBadge value={stringValue(issue.severity, "note")} /><span>{stringValue(issue.finding, stringValue(issue.issue, "Editorial note"))}</span></li>)}</ul> : <p className="intel-muted">No structured editorial issues were returned.</p>}
                </Panel>
              ) : null}

              {activeVersion ? (
                <Panel eyebrow={`NARRATION · v${displayedVersion?.version_number ?? activeVersion.version_number}`} title="Documentary script" description="Each narration block displays its dossier claim references and qualifications. Edits create a new version; approved versions stay immutable." action={<StatusBadge value={displayedVersion?.status ?? activeVersion.status} />}>
                  {detail.versions.length > 1 ? <div className="script-version-picker"><History size={15} /><span>Version history</span>{detail.versions.map((version) => <button aria-pressed={displayedVersion?.id === version.id} className="script-version-chip" key={version.id} onClick={() => setDisplayVersionId(version.id)} type="button">v{version.version_number} · {label(version.status)}</button>)}</div> : null}
                  {displayedVersion ? <div className="script-version-meta"><span>{displayedVersion.word_count.toLocaleString()} words</span><span>~{displayedVersion.estimated_runtime_minutes.toFixed(1)} min</span><span>Hash {displayedVersion.content_hash.slice(0, 16)}…</span><span>Created {displayDate(displayedVersion.created_at)}</span></div> : null}
                  {displayedVersion ? <ScriptContent version={displayedVersion} editable={displayedIsActive && activeVersion.status !== "approved" && ["awaiting_final_approval", "requires_correction", "awaiting_research"].includes(project.status)} editedBlocks={editedBlocks} onEdit={(blockId, value) => setEditedBlocks((current) => ({ ...current, [blockId]: value }))} /> : null}
                  {displayedIsActive && activeVersion.status !== "approved" && ["awaiting_final_approval", "requires_correction", "awaiting_research"].includes(project.status) ? (
                    <details className="script-edit-disclosure">
                      <summary><FileText size={14} /> Create a human-edited revision</summary>
                      <form className="script-form" onSubmit={(event) => void handleScriptRevision(event)}>
                        <label className="script-field">Revision note<input maxLength={3000} onChange={(event) => setScriptRevisionNote(event.target.value)} required value={scriptRevisionNote} /></label>
                        <p className="script-form-note">Only changed blocks are copied into a new version. Existing Phase 3 claim links and qualifications are preserved unless explicitly revalidated by the service.</p>
                        <button className="secondary-button" disabled={submitDisabled || !changedBlockRows.length} type="submit">{busyAction === "script-revise" ? <LoaderCircle className="spin" size={14} /> : <GitBranch size={14} />} Create version from {changedBlockRows.length} edited block{changedBlockRows.length === 1 ? "" : "s"}</button>
                      </form>
                    </details>
                  ) : null}
                </Panel>
              ) : null}

              {activeVersion ? (
                <Panel eyebrow="INTEGRITY + TRACEABILITY" title="Script integrity report" action={<StatusBadge value={integrityStatus} />} description="Automated checks verify workflow rules and linkage only; they cannot authenticate sources or certify historical truth.">
                  <div className="script-project-metrics">
                    <div><span>Blocks linked to claims</span><strong>{String(detail.claim_coverage.blocks_with_claim_references ?? 0)} / {String(detail.claim_coverage.blocks_total ?? 0)}</strong></div>
                    <div><span>Traceability</span><strong>{String(detail.claim_coverage.coverage_percent ?? 0)}%</strong></div>
                    <div><span>Linked claims</span><strong>{String(detail.claim_coverage.linked_claims ?? 0)}</strong></div>
                    <div><span>Material dossier claims</span><strong>{String(detail.claim_coverage.material_claims_in_dossier ?? 0)}</strong></div>
                  </div>
                  {objectArray(activeVersion.integrity_report.issues).length ? <ul className="script-issue-list">{objectArray(activeVersion.integrity_report.issues).map((issue, index) => <li key={`integrity-${index}`}><StatusBadge value={stringValue(issue.severity, "note")} /><span>{stringValue(issue.finding, stringValue(issue.message, "Integrity finding"))}</span>{issue.claim_id ? <code>{String(issue.claim_id)}</code> : null}</li>)}</ul> : <p className="intel-muted">No unresolved integrity issues were recorded.</p>}
                  {objectArray(activeVersion.integrity_report.required_qualifications).length ? <div className="script-qualification-list"><h3>Required qualifications</h3>{objectArray(activeVersion.integrity_report.required_qualifications).map((item, index) => <p key={`qualification-${index}`}>{stringValue(item.text, stringValue(item.qualification, JSON.stringify(item)))}</p>)}</div> : null}
                  <p className="script-truth-notice">{stringValue(activeVersion.integrity_report.disclaimer, "Claim coverage measures traceability, not factual certainty. Human review remains required.")}</p>
                </Panel>
              ) : null}

              {activeVersion ? (
                <Panel eyebrow="TEXTUAL PRODUCTION PLAN" title="Scene and sequence concepts" description="These are written ideas linked to narration—not created or licensed assets. Historical accuracy, rights, and availability must be checked later.">
                  <SceneList scenes={activeVersion.scenes} />
                </Panel>
              ) : null}

              {activeVersion ? (
                <Panel eyebrow="SUPPLEMENTAL EVIDENCE" title="Research requests" description="Open questions pause final approval. Research must be handled in the linked Phase 3 dossier and re-reviewed before new claims are used.">
                  {detail.research_requests.length ? <div className="script-request-list">{detail.research_requests.map((request) => <ResearchRequestCard key={request.id} request={request} selected={resolutionTarget === request.id} onSelect={() => setResolutionTarget(request.id)} />)}</div> : <p className="intel-muted">No supplemental research requests are open.</p>}
                  {resolutionTarget ? (
                    <form className="script-form script-resolution-form" onSubmit={(event) => void handleResolveResearchRequest(event)}>
                      <label className="script-field">Resolution type<select onChange={(event) => setResolutionType(event.target.value as ScriptResearchResolutionType)} value={resolutionType}><option value="evidence_added">Evidence added to reviewed dossier</option><option value="claim_qualified">Claim qualified in a new version</option><option value="claim_removed">Claim and unsupported narration removed</option></select></label>
                      <label className="script-field">Related dossier claim IDs<input onChange={(event) => setRelatedClaimIds(event.target.value)} placeholder="UUIDs separated by spaces or commas" value={relatedClaimIds} /></label>
                      <label className="script-field">Resolution note<textarea maxLength={3000} onChange={(event) => setResolutionNote(event.target.value)} placeholder="Explain the evidence or version change that resolves the request." required rows={2} value={resolutionNote} /></label>
                      {resolutionType === "evidence_added" ? <Link className="script-inline-link" href="/intelligence/research">Open Research Studio to add and review dossier evidence</Link> : null}
                      <button className="secondary-button" disabled={submitDisabled || resolutionNote.trim().length < 8 || (resolutionType === "evidence_added" && !relatedClaimIds.trim())} type="submit">{busyAction === "research-resolve" ? <LoaderCircle className="spin" size={14} /> : <Check size={14} />} Save resolution</button>
                    </form>
                  ) : null}
                  <form className="script-form script-request-form" onSubmit={(event) => void handleCreateResearchRequest(event)}>
                    <label className="script-field">New research question<textarea maxLength={3000} minLength={8} onChange={(event) => setRequestText(event.target.value)} placeholder="What evidence or qualification must be reviewed?" required rows={2} value={requestText} /></label>
                    <div className="script-form-two-column">
                      <label className="script-field">Related claim ID <span>optional</span><input onChange={(event) => setRequestClaimId(event.target.value)} placeholder="Copy a dossier claim ID" value={requestClaimId} /></label>
                      <label className="script-field">Chapter <span>optional</span><select onChange={(event) => setRequestChapter(event.target.value)} value={requestChapter}><option value="">All chapters</option>{activeVersion.chapters.map((chapter) => <option key={chapter.id} value={chapter.chapter_key}>{chapter.title}</option>)}</select></label>
                    </div>
                    <button className="secondary-button" disabled={submitDisabled || requestText.trim().length < 8} type="submit">{busyAction === "research-request" ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />} Record research request</button>
                  </form>
                </Panel>
              ) : null}

              {detail.approvals.length ? (
                <Panel eyebrow="HUMAN DECISIONS" title="Approval and revision history">
                  <div className="script-approval-history">{detail.approvals.map((approval) => <article key={approval.id}><span>{label(approval.checkpoint)} · {label(approval.action)}</span><time>{displayDate(approval.created_at)}</time><p>{approval.note || "No note supplied."}</p></article>)}</div>
                </Panel>
              ) : null}
            </>
          ) : null}
        </main>

        <aside className="script-side-column">
          <Panel eyebrow="PROJECT LIBRARY" title="Script projects" action={<span className="activity-count">{projects.data?.count ?? 0}</span>}>
            {projects.error ? <Notice tone="error">{projects.error}</Notice> : null}
            {projects.loading && !projects.data ? <div aria-label="Loading projects" className="intel-loading" role="status"><span /><span /></div> : null}
            <div className="script-project-list">
              {projectItems.map((item) => <ProjectCard key={item.id} onSelect={() => setSelectedProjectId(item.id)} project={item} selected={item.id === resolvedProjectId} />)}
            </div>
            {!projects.loading && !projectItems.length ? <p className="intel-muted">No script projects yet.</p> : null}
          </Panel>

          <Panel eyebrow="NEW SCRIPT" title={scriptMode === "write" ? "Start from approved research" : "Upload your own script"} description={scriptMode === "write" ? "Choose an approved idea and its reviewed research; the system writes the script." : "Bring a finished script. It is kept as you wrote it, checked against the research, and then approved and produced like any other script."}>
            {proposals.error ? <Notice tone="error">{proposals.error}</Notice> : null}
            {dossiers.error ? <Notice tone="error">{dossiers.error}</Notice> : null}
            <div aria-label="How the script is made" className="script-mode-switch" role="group">
              <button aria-pressed={scriptMode === "write"} onClick={() => setScriptMode("write")} type="button"><Sparkles size={13} /> Write it for me</button>
              <button aria-pressed={scriptMode === "upload"} onClick={() => setScriptMode("upload")} type="button"><ArrowUpFromLine size={13} /> Upload my script</button>
            </div>
            <form className="script-form" onSubmit={(event) => void (scriptMode === "write" ? handleCreateProject(event) : handleImportScript(event))}>
              <label className="script-field">Approved idea<select disabled={proposals.loading || !proposalItems.length} onChange={(event) => { setSelectedProposalId(event.target.value); setSelectedDossierId(""); }} value={resolvedProposalId}><option value="">Choose an approved idea</option>{proposalItems.filter((proposal) => proposal.status === "approved").map((proposal) => <option key={proposal.id} value={proposal.id}>{proposal.working_title}</option>)}</select></label>
              {proposalItems.length === 0 && !proposals.loading ? <p className="script-form-note">Nothing is approved yet. Approve an idea in the <Link href="/intelligence/opportunities">Opportunity Radar</Link> first.</p> : null}
              <label className="script-field">Reviewed research<select disabled={!projectDossiers.length || dossiers.loading} onChange={(event) => setSelectedDossierId(event.target.value)} value={resolvedDossierId}><option value="">Choose the reviewed research</option>{projectDossiers.map((dossier) => <option key={dossier.id} value={dossier.id}>{dossier.title} · {label(dossier.review_outcome ?? "unreviewed")}</option>)}</select></label>
              {!dossiers.loading && resolvedProposalId && !projectDossiers.length ? <p className="script-form-note">No matching dossier currently passes Phase 3 review gates. Open <Link href="/intelligence/research">Research Studio</Link> to review or complete research.</p> : null}
              <label className="script-field">Project title <span>optional</span><input maxLength={500} onChange={(event) => setProjectTitle(event.target.value)} placeholder={selectedProposal?.working_title ?? "Documentary title"} value={projectTitle} /></label>
              {scriptMode === "write" ? (
                <>
              <div className="script-form-two-column">
                <label className="script-field">Target runtime <span>minutes</span><input max={120} min={1} onChange={(event) => setRuntimeMinutes(Number(event.target.value))} type="number" value={runtimeMinutes} /></label>
                <div className="script-field">Chapters<p className="script-form-note">Chosen automatically from the runtime and the evidence.</p></div>
              </div>
              <label className="script-field">Narration tone<select onChange={(event) => setTone(event.target.value as typeof tone)} value={tone}><option value="measured">Measured</option><option value="cinematic">Cinematic (evidence-bound)</option><option value="investigative">Investigative</option><option value="educational">Educational</option><option value="reflective">Reflective</option></select></label>
              <label className="script-model-consent"><input checked={allowModelProcessing} onChange={(event) => setAllowModelProcessing(event.target.checked)} type="checkbox" /><span><strong>Allow model processing for this project</strong><small>Required before project creation. If started, the approved proposal and bounded dossier context may be sent to the configured model provider to draft and review narration. No external processing starts until you press Start.</small></span></label>
              <button className="primary-button intel-primary-button" disabled={submitDisabled || !selectedProposal || !selectedDossier || !allowModelProcessing || proposals.loading || dossiers.loading} type="submit">{busyAction === "create" ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />} Create script project</button>
              <p className="script-form-note"><LockKeyhole size={13} /> Model processing defaults off. Consent is stored per project; human approvals remain separate and required.</p>
                </>
              ) : (
                <>
                  <label className="script-field">Script file <span>.txt, .md or .docx</span><input accept=".txt,.md,.markdown,.docx,text/plain,text/markdown" aria-label="Script file" onChange={(event) => setOwnFile(event.target.files?.[0] ?? null)} type="file" /></label>
                  {ownFile ? <p className="script-form-note">{ownFile.name} will be uploaded. <button className="script-inline-button" onClick={() => setOwnFile(null)} type="button">Remove</button></p> : (
                    <label className="script-field">Or paste the script<textarea aria-label="Paste the script" maxLength={200000} onChange={(event) => setOwnScript(event.target.value)} placeholder={"Paste the narration as it is. Paragraphs and chapter headings are optional."} rows={9} value={ownScript} /></label>
                  )}
                  <p className="script-form-note">Paste it as it is: one long block of text works. A line starting with # (or a line such as “Chapter 2”) starts a new chapter, if you want chapters. Your wording is never rewritten; paragraphs the research cannot back are pointed out for you to check.</p>
                  <label className="script-model-consent"><input checked={allowModelProcessing} onChange={(event) => setAllowModelProcessing(event.target.checked)} type="checkbox" /><span><strong>Let the model help review it</strong><small>Optional. If ticked, your script and the research may be sent to the configured model provider for the editorial and fact review. Without it, the built-in checks run.</small></span></label>
                  <button className="primary-button intel-primary-button" disabled={submitDisabled || !selectedProposal || !selectedDossier || (!ownFile && ownScript.trim().length < 20) || proposals.loading || dossiers.loading} type="submit">{busyAction === "import" ? <LoaderCircle className="spin" size={14} /> : <ArrowUpFromLine size={14} />} Upload and review</button>
                </>
              )}
            </form>
          </Panel>

          <Panel eyebrow="SCOPE BOUNDARY" title="Writing, not production">
            <div className="script-boundary-list"><p><BookOpen size={14} /> Evidence-linked research brief and documentary outline.</p><p><FileCheck2 size={14} /> One approval: the finished script, which sends it to production.</p><p><ShieldAlert size={14} /> Integrity, qualifications, and claim-reference checks.</p><p><Sparkles size={14} /> Scene ideas only—no generated assets or video.</p></div>
            <p className="script-truth-notice">Automated agents provide bounded editorial support. A human editor remains accountable for source authenticity, disputed interpretations, and final approval.</p>
          </Panel>
        </aside>
      </div>
    </div>
  );
}

function ResearchRequestCard({
  request,
  selected,
  onSelect,
}: {
  request: ScriptResearchRequest;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <article className={`script-request-card ${request.status === "open" ? "is-open" : ""}`}>
      <div className="script-record-heading"><div><span>{request.chapter_key ? `Chapter ${request.chapter_key}` : "Project-wide"} · {request.claim_id ? `Claim ${request.claim_id}` : "No claim ID"}</span><strong>{request.request_text}</strong></div><StatusBadge value={request.status} /></div>
      {request.resolution_note ? <p>{request.resolution_type ? `${label(request.resolution_type)} · ` : ""}{request.resolution_note}</p> : null}
      {request.status === "open" ? <button className="script-inline-button" aria-pressed={selected} onClick={onSelect} type="button">{selected ? "Selected for resolution" : "Resolve request"}</button> : null}
    </article>
  );
}
