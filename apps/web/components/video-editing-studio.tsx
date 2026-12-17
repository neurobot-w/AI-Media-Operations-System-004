"use client";

import { VideoSimplePanel } from "@/components/video-simple-panel";
import {
  AlertTriangle,
  Check,
  CircleHelp,
  Film,
  LoaderCircle,
  LockKeyhole,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";

import { ApiError, listScriptProjects } from "@/lib/api";
import { listAudioProjects } from "@/lib/audio-api";
import {
  addVideoClip,
  getVideoTimeline,
  listVideoProjects,
  listVideoScenes,
  cancelVideoRender,
  createVideoApproval,
  createVideoFinding,
  createVideoPackage,
  createVideoProject,
  deleteVideoClip,
  enqueueVideoRender,
  exportVideoSubtitles,
  generateVideoSubtitles,
  getVideoQuality,
  getVideoReadiness,
  getVideoRender,
  getVideoSnapshot,
  getVideoStatus,
  listVideoApprovals,
  listVideoPackages,
  listVideoRenders,
  listVideoVersions,
  patchVideoSubtitleSegment,
  restoreVideoVersion,
  retryVideoRender,
  runVideoAnalysis,
  runVideoAutopilot,
  saveVideoTimeline,
  updateVideoFinding,
  videoPackageFileUrl,
} from "@/lib/video-api";
import { listVisualProjects } from "@/lib/visual-api";
import type {
  ScriptProject,
  VideoAnalysisResult,
  VideoApprovalList,
  VideoPackageList,
  VideoProfile,
  VideoQualityState,
  VideoReadiness,
  VideoRenderDetail,
  VideoRenderJob,
  VideoScene,
  VideoSnapshot,
  VideoStatusResponse,
  VideoSubtitleExport,
  VideoTimelineClip,
  VideoTimelineDocument,
  VideoTimelineState,
  VideoVersionList,
} from "@/lib/types";

type TabKey =
  | "dashboard"
  | "timeline"
  | "scenes"
  | "subtitles"
  | "preview"
  | "rendering"
  | "review"
  | "export";

const TABS: { key: TabKey; label: string }[] = [
  { key: "dashboard", label: "Editing Dashboard" },
  { key: "timeline", label: "Timeline Editor" },
  { key: "scenes", label: "Scenes" },
  { key: "subtitles", label: "Subtitles" },
  { key: "preview", label: "Preview Player" },
  { key: "rendering", label: "Rendering Manager" },
  { key: "review", label: "Final Review" },
  { key: "export", label: "Export Center" },
];

const ACTIVE_JOB_STATUSES = new Set(["queued", "running", "cancelling", "cancel_requested"]);

function framesToSeconds(frames: number, fpsNum: number, fpsDen: number): string {
  return ((frames * fpsDen) / fpsNum).toFixed(2);
}

function Notice({ tone, children }: { tone: "error" | "success" | "info"; children: ReactNode }) {
  return (
    <p
      className={tone === "error" ? "audio-text-button danger" : "audio-muted"}
      role={tone === "error" ? "alert" : "status"}
      style={{ margin: 0, padding: "8px 10px", border: "1px solid #293530", borderRadius: 6 }}
    >
      {children}
    </p>
  );
}

export default function VideoEditingStudio() {
  const [status, setStatus] = useState<VideoStatusResponse | null>(null);
  const [projects, setProjects] = useState<VideoSnapshot["project"][]>([]);
  const [projectId, setProjectId] = useState<string>("");
  const [snapshot, setSnapshot] = useState<VideoSnapshot | null>(null);
  const [timeline, setTimeline] = useState<VideoTimelineState | null>(null);
  const [versions, setVersions] = useState<VideoVersionList | null>(null);
  const [scenes, setScenes] = useState<VideoScene[]>([]);
  const [readiness, setReadiness] = useState<VideoReadiness | null>(null);
  const [quality, setQuality] = useState<VideoQualityState | null>(null);
  const [renders, setRenders] = useState<VideoRenderJob[]>([]);
  const [selectedRender, setSelectedRender] = useState<VideoRenderDetail | null>(null);
  const [packages, setPackages] = useState<VideoPackageList | null>(null);
  const [approvals, setApprovals] = useState<VideoApprovalList | null>(null);
  const [analysis, setAnalysis] = useState<VideoAnalysisResult | null>(null);
  const [subtitleExport, setSubtitleExport] = useState<VideoSubtitleExport | null>(null);
  const [profiles, setProfiles] = useState<VideoProfile[]>([]);
  const [scripts, setScripts] = useState<ScriptProject[]>([]);
  const [visualProjects, setVisualProjects] = useState<{ id: string; title: string }[]>([]);
  const [audioProjects, setAudioProjects] = useState<{ id: string; title: string }[]>([]);

  const [tab, setTab] = useState<TabKey>("dashboard");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [autopilotNotes, setAutopilotNotes] = useState<string[]>([]);
  const [timelineNote, setTimelineNote] = useState("");
  const [draftDoc, setDraftDoc] = useState<VideoTimelineDocument | null>(null);
  const [previewJobId, setPreviewJobId] = useState<string>("");
  const [previewProgress, setPreviewProgress] = useState(0);
  const [previewUrl, setPreviewUrl] = useState<string>("");
  const pollRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const fail = useCallback((err: unknown) => {
    setError(err instanceof ApiError ? err.message : "The video-editing request failed.");
  }, []);

  const loadProjectData = useCallback(async (id: string) => {
    if (!id) return;
    const [snap, tl, vers, sceneRows, ready, qual, rends, pkgs, apprs] = await Promise.all([
      getVideoSnapshot(id),
      getVideoTimeline(id),
      listVideoVersions(id),
      listVideoScenes(id),
      getVideoReadiness(id),
      getVideoQuality(id),
      listVideoRenders(id),
      listVideoPackages(id),
      listVideoApprovals(id),
    ]);
    setSnapshot(snap);
    setTimeline(tl);
    setDraftDoc(tl.document);
    setVersions(vers);
    setScenes(sceneRows.items);
    setReadiness(ready);
    setQuality(qual);
    setRenders(rends.items);
    setPackages(pkgs);
    setApprovals(apprs);
    setProfiles(snap.profiles);
    setAnalysis(snap.agent_analysis);
  }, []);

  const refreshAll = useCallback(async () => {
    setError("");
    setLoading(true);
    try {
      const [statusRow, projectRows, scriptRows, visualRows, audioRows] = await Promise.all([
        getVideoStatus(),
        listVideoProjects(),
        listScriptProjects({ status: "approved", limit: 50 }),
        listVisualProjects(),
        listAudioProjects(),
      ]);
      setStatus(statusRow);
      setProjects(projectRows.items);
      setScripts(Array.isArray(scriptRows) ? scriptRows : (scriptRows as { items: ScriptProject[] }).items ?? []);
      setVisualProjects(
        (visualRows.items ?? []).map((row) => ({ id: row.id, title: row.title })),
      );
      setAudioProjects((audioRows.items ?? []).map((row) => ({ id: row.id, title: row.title })));
      const nextId = projectRows.items.find((row) => row.id === projectId)?.id ?? projectRows.items[0]?.id ?? "";
      setProjectId(nextId);
      if (nextId) await loadProjectData(nextId);
    } catch (err) {
      fail(err);
    } finally {
      setLoading(false);
    }
  }, [fail, loadProjectData, projectId]);

  useEffect(() => {
    const timer = window.setTimeout(() => void refreshAll(), 0);
    return () => {
      window.clearTimeout(timer);
      if (pollRef.current) clearTimeout(pollRef.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const selectProject = async (id: string) => {
    setProjectId(id);
    setDraftDoc(null);
    setSelectedRender(null);
    setSubtitleExport(null);
    setPreviewUrl("");
    setError("");
    try {
      await loadProjectData(id);
    } catch (err) {
      fail(err);
    }
  };

  const run = async (action: () => Promise<void>, success?: string) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
      if (success) setNotice(success);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };

  // ------------------------------------------------------------ project create
  const [newTitle, setNewTitle] = useState("");
  const [newScriptId, setNewScriptId] = useState("");
  const [newVisualId, setNewVisualId] = useState("");
  const [newAudioId, setNewAudioId] = useState("");

  const handleCreateProject = async (event: FormEvent) => {
    event.preventDefault();
    if (!newTitle.trim() || !newScriptId) return;
    await run(async () => {
      const created = await createVideoProject({
        title: newTitle.trim(),
        script_id: newScriptId,
        visual_project_id: newVisualId || null,
        audio_project_id: newAudioId || null,
      });
      setNewTitle("");
      await refreshAll();
      await selectProject(created.id);
    }, "Video project created.");
  };

  // -------------------------------------------------------------- timeline
  const saveTimeline = async () => {
    if (!projectId || !draftDoc) return;
    await run(async () => {
      const result = await saveVideoTimeline(projectId, draftDoc, timelineNote || "Edited in studio");
      setTimelineNote("");
      await loadProjectData(projectId);
      setNotice(`Saved timeline version ${result.version.version_number}.`);
    });
  };

  const editClip = (trackKey: string, clipId: string, patch: Partial<VideoTimelineClip>) => {
    if (!draftDoc) return;
    setDraftDoc({
      ...draftDoc,
      tracks: draftDoc.tracks.map((track) =>
        track.track_key === trackKey
          ? {
              ...track,
              clips: track.clips.map((clip) => (clip.id === clipId ? { ...clip, ...patch } : clip)),
            }
          : track,
      ),
    });
  };

  const handleAddClip = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!projectId) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    await run(async () => {
      await addVideoClip(projectId, {
        track_key: String(data.get("track_key") || "broll"),
        track_kind: String(data.get("track_kind") || "b_roll"),
        track_label: String(data.get("track_label") || "B-Roll"),
        clip: {
          source_kind: String(data.get("source_kind") || "image"),
          source_uri: String(data.get("source_uri") || ""),
          label: String(data.get("label") || "Clip"),
          start_frame: Number(data.get("start_frame") || 0),
          end_frame: Number(data.get("end_frame") || 30),
          source_in_frame: Number(data.get("source_in_frame") || 0),
          source_out_frame: Number(data.get("source_out_frame") || 30),
        },
      });
      form.reset();
      await loadProjectData(projectId);
    }, "Clip added as a new timeline version.");
  };

  const handleDeleteClip = async (clip: VideoTimelineClip) => {
    if (!projectId) return;
    await run(async () => {
      await deleteVideoClip(projectId, clip.id);
      await loadProjectData(projectId);
    }, "Clip removed; a new version was created.");
  };

  const handleRestore = async (versionId: string) => {
    if (!projectId) return;
    await run(async () => {
      await restoreVideoVersion(projectId, versionId);
      await loadProjectData(projectId);
    }, "Version restored as a new immutable version.");
  };

  // ------------------------------------------------------------- subtitles
  const handleGenerateSubtitles = async () => {
    if (!projectId) return;
    await run(async () => {
      const result = await generateVideoSubtitles(projectId);
      await loadProjectData(projectId);
      setNotice(`Generated ${result.segments.length} subtitle segments from narration placement.`);
    });
  };

  const handleSubtitlePatch = async (segmentId: string, patch: Record<string, unknown>) => {
    if (!projectId) return;
    await run(async () => {
      await patchVideoSubtitleSegment(projectId, segmentId, patch);
      await loadProjectData(projectId);
    }, "Subtitle segment updated.");
  };

  const handleExportSubtitles = async () => {
    if (!projectId) return;
    await run(async () => {
      setSubtitleExport(await exportVideoSubtitles(projectId));
    });
  };

  // ---------------------------------------------------------- render queue
  const handleEnqueue = async (scope: string) => {
    if (!projectId) return;
    await run(async () => {
      const result = await enqueueVideoRender(projectId, { scope });
      await loadProjectData(projectId);
      setNotice(
        result.deduplicated
          ? "An active render already covers this scope; showing it."
          : `Render queued (${scope}).`,
      );
      if (scope === "preview") startPreviewPolling(result.job.id);
    });
  };

  const startPreviewPolling = (jobId: string) => {
    setPreviewJobId(jobId);
    setPreviewUrl("");
    setPreviewProgress(0);
    const tick = async () => {
      if (!projectId) return;
      try {
        const detail = await getVideoRender(projectId, jobId);
        setPreviewProgress(detail.job.progress ?? 0);
        if (detail.job.status === "completed") {
          const proxy = detail.outputs.find((row) => row.output_kind === "proxy") ?? detail.outputs[0];
          if (proxy) {
            setPreviewUrl(`/api/backend/api/v1/video/projects/${projectId}/renders/${jobId}/outputs/${proxy.id}`);
          }
          await loadProjectData(projectId);
          return;
        }
        if (!ACTIVE_JOB_STATUSES.has(detail.job.status)) {
          setNotice(`Preview render ${detail.job.status}.`);
          await loadProjectData(projectId);
          return;
        }
      } catch (err) {
        fail(err);
        return;
      }
      pollRef.current = setTimeout(() => void tick(), 1500);
    };
    void tick();
  };

  const handleCancelRender = async (jobId: string) => {
    if (!projectId) return;
    await run(async () => {
      await cancelVideoRender(projectId, jobId);
      await loadProjectData(projectId);
    }, "Cancellation requested.");
  };

  const handleRetryRender = async (jobId: string) => {
    if (!projectId) return;
    await run(async () => {
      await retryVideoRender(projectId, jobId);
      await loadProjectData(projectId);
    }, "Retry queued as a new job.");
  };

  const openRender = async (jobId: string) => {
    if (!projectId) return;
    try {
      setSelectedRender(await getVideoRender(projectId, jobId));
    } catch (err) {
      fail(err);
    }
  };

  // ---------------------------------------------------------------- review
  const handleAnalysis = async () => {
    if (!projectId) return;
    await run(async () => {
      const result = await runVideoAnalysis(projectId);
      await loadProjectData(projectId);
      setAnalysis(result);
    }, "Agent analysis complete.");
  };

  const handleApproval = async (decision: string, note: string) => {
    if (!projectId) return;
    if (!note.trim()) {
      setError("An explicit note is required for every approval decision.");
      return;
    }
    await run(async () => {
      const result = await createVideoApproval(projectId, { decision, note: note.trim() });
      await loadProjectData(projectId);
      setNotice(`Decision recorded: ${result.approval?.decision ?? decision}.`);
    });
  };

  const handleRecordFinding = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!projectId) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    await run(async () => {
      await createVideoFinding(projectId, {
        severity: String(data.get("severity") || "warning"),
        category: String(data.get("category") || "visual"),
        message: String(data.get("message") || ""),
        code: "manual_note",
      });
      form.reset();
      setQuality(await getVideoQuality(projectId));
    }, "Finding recorded.");
  };

  const handleResolveFinding = async (findingId: string) => {
    if (!projectId) return;
    await run(async () => {
      await updateVideoFinding(projectId, findingId, {
        status: "resolved",
        resolution_note: "Resolved from the review centre.",
      });
      setQuality(await getVideoQuality(projectId));
    }, "Finding resolved.");
  };

  // --------------------------------------------------------------- export
  const handleCreatePackage = async () => {
    if (!projectId) return;
    await run(async () => {
      await createVideoPackage(projectId);
      setPackages(await listVideoPackages(projectId));
    }, "Delivery package assembled.");
  };

  const readinessTone = readiness?.status ?? "blocked";
  const renderable = timeline?.renderable ?? false;
  const currentProject = projects.find((row) => row.id === projectId) ?? null;
  const gaps = readiness?.critical_gaps.length ?? 0;
  const healthSteps: { key: string; label: string; value: string; detail: string; tone: "ok" | "warn" | "bad" }[] = [
    {
      key: "renderer",
      label: "Renderer",
      value: status?.worker_enabled ? "Online" : "Offline",
      detail: `${status?.worker_enabled ? "Worker running" : "Worker disabled"} · ${status?.storage_mode ?? "storage unknown"} storage`,
      tone: status?.worker_enabled && status?.status === "ok" ? "ok" : status ? "warn" : "bad",
    },
    {
      key: "timeline",
      label: "Timeline",
      value: timeline?.version ? `Version ${timeline.version.version_number}` : "No cut yet",
      detail: renderable ? `${humanise(timeline?.version?.status ?? "")} · ready to render` : "Not renderable yet",
      tone: renderable ? "ok" : timeline?.version ? "warn" : "bad",
    },
    {
      key: "readiness",
      label: "Inputs",
      value: readiness ? (gaps ? `${gaps} blocker${gaps === 1 ? "" : "s"}` : "All in place") : "Not checked yet",
      detail: readiness
        ? gaps
          ? `Needs ${readiness.critical_gaps.slice(0, 2).map(humanise).join(", ").toLowerCase()}`
          : "Script, visuals and audio approved"
        : "Checked when the video is produced",
      tone: readiness ? (gaps ? "bad" : readinessTone === "ready" ? "ok" : "warn") : "warn",
    },
  ];
  const activeJobs = useMemo(() => renders.filter((row) => ACTIVE_JOB_STATUSES.has(row.status)), [renders]);
  const masterPackage = packages?.items?.[0] ?? null;

  if (loading && !projects.length) {
    return (
      <div className="audio-loading" aria-label="Loading video editing studio">
        <LoaderCircle className="spin" size={18} /> Loading video editing studio…
      </div>
    );
  }

  return (
    <div className="audio-studio">
      <header className="audio-studio-header">
        <div>
          <span className="eyebrow">PHASE 07 · VIDEO EDITING STUDIO</span>
          <h1>Professional Video Editing &amp; Documentary Assembly</h1>
          <p>
            Frame-accurate non-destructive timelines, eight orchestrated editing agents, FFmpeg-first
            rendering with validated outputs, subtitle and delivery packaging, and final approval that
            only a human can give. Publishing and vertical reframing are out of scope.
          </p>
        </div>
        <button className="audio-secondary-button" disabled={busy} onClick={() => void refreshAll()} type="button">
          <RefreshCw size={15} /> Refresh
        </button>
      </header>

      {error ? <Notice tone="error">{error}</Notice> : null}
      {notice ? <Notice tone="success">{notice}</Notice> : null}

      <section className="vp-bar" aria-label="Project selection">
        <label className="vp-bar-project">
          <span className="vp-bar-kicker">Video project</span>
          <select aria-label="Video project" value={projectId} onChange={(e) => void selectProject(e.target.value)}>
            {projects.length === 0 ? <option value="">No video projects yet</option> : null}
            {projects.map((row) => (
              <option key={row.id} value={row.id}>
                {row.title}
              </option>
            ))}
          </select>
          {currentProject ? <span className={`vp-chip is-${stageTone(currentProject.status)}`}>{humanise(currentProject.status)}</span> : null}
        </label>
        <ol className="vp-bar-steps" aria-label="Production health">
          {healthSteps.map((step) => (
            <li className={`vp-step is-${step.tone}`} key={step.key} title={step.detail}>
              <span className="vp-step-dot" aria-hidden="true" />
              <span className="vp-step-text">
                <span className="vp-step-label">{step.label}</span>
                <strong>{step.value}</strong>
                <small>{step.detail}</small>
              </span>
            </li>
          ))}
        </ol>
      </section>

      {!projects.length && !loading ? (
        <section className="audio-panel audio-empty-project">
          <h2>Assemble from approved Phase 4–6 inputs</h2>
          <p>
            A video project links an approved script version with its Phase 5 visual project and
            Phase 6 audio project. Readiness blocks assembly while critical inputs are missing.
          </p>
          <form className="audio-inline-form" onSubmit={handleCreateProject}>
            <label className="audio-field">
              <span>Title</span>
              <input
                aria-label="Project title"
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
                placeholder="Documentary title"
              />
            </label>
            <label className="audio-field">
              <span>Approved script</span>
              <select
                aria-label="Approved script"
                value={newScriptId}
                onChange={(e) => setNewScriptId(e.target.value)}
                required
              >
                <option value="">Choose…</option>
                {scripts.map((script) => (
                  <option key={script.id} value={script.id}>
                    {script.title}
                  </option>
                ))}
              </select>
            </label>
            <label className="audio-field">
              <span>Visual project (Phase 5)</span>
              <select aria-label="Visual project" value={newVisualId} onChange={(e) => setNewVisualId(e.target.value)}>
                <option value="">Auto / none</option>
                {visualProjects.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.title}
                  </option>
                ))}
              </select>
            </label>
            <label className="audio-field">
              <span>Audio project (Phase 6)</span>
              <select aria-label="Audio project" value={newAudioId} onChange={(e) => setNewAudioId(e.target.value)}>
                <option value="">Auto / none</option>
                {audioProjects.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.title}
                  </option>
                ))}
              </select>
            </label>
            <button className="audio-primary-button" disabled={busy} type="submit">
              <Plus size={14} /> Create video project
            </button>
          </form>
        </section>
      ) : null}

      {projectId ? (
        <>
          <VideoSimplePanel
            busy={busy}
            notes={autopilotNotes}
            onDecide={(decision, note) => void handleApproval(decision, note)}
            onProduce={() =>
              void run(async () => {
                    const result = await runVideoAutopilot(projectId);
                    const audio =
                      result.audio_source === "programme_mix"
                        ? "the audio mix"
                        : result.audio_source === "approved_takes"
                          ? "the approved takes, music and effects"
                          : "no audio yet";
                    setAutopilotNotes([
                      `${result.scene_clips} shots, ${result.duration_seconds}s, with ${audio}, ${result.subtitle_segments ?? 0} caption lines and ${result.chapter_dissolves ?? 0} chapter dissolves.`,
                      result.render_scope
                        ? `The ${result.render_scope} render is running. It appears under Renders when done.`
                        : "The render could not start; see the notes below.",
                      ...(result.notes ?? []),
                      ...result.scenes_without_visuals.map((title) => `No visual yet: ${title}`),
                    ]);
                    await loadProjectData(projectId);
                  }, "Video assembled and rendering.")
            }
            projectId={projectId}
            renders={renders}
            status={snapshot?.project.status ?? ""}
            title={snapshot?.project.title ?? "Video"}
          />

          <details className="audio-advanced">
          <summary>Advanced tools: timeline, captions, quality checks, renders, packages</summary>
          <nav className="audio-action-row" aria-label="Studio sections" style={{ flexWrap: "wrap" }}>
            {TABS.map((item) => (
              <button
                key={item.key}
                className={tab === item.key ? "audio-primary-button" : "audio-secondary-button"}
                onClick={() => setTab(item.key)}
                type="button"
              >
                {item.label}
              </button>
            ))}
          </nav>


          {/* ------------------------------------------------------ dashboard */}
          {tab === "dashboard" ? (
            <section className="audio-panel" aria-labelledby="video-dashboard-heading">
              <div className="audio-panel-heading">
                <span className="eyebrow">EDITING DASHBOARD</span>
                <h2 id="video-dashboard-heading">Readiness, agent analysis, and blockers</h2>
              </div>
              <div className="audio-review-checks">
                {(readiness?.checks ?? []).map((check) => (
                  <div className="audio-check" key={check.id}>
                    {check.status === "passed" ? (
                      <Check size={14} />
                    ) : check.status === "warning" ? (
                      <AlertTriangle size={14} />
                    ) : (
                      <CircleHelp size={14} />
                    )}
                    <div>
                      <strong>{check.label}</strong>
                      <small>
                        {check.status}
                        {check.blocking ? " · blocking" : ""} — {check.detail}
                      </small>
                    </div>
                  </div>
                ))}
              </div>
              {readiness && readiness.critical_gaps.length ? (
                <Notice tone="error">
                  Blocked on: {readiness.critical_gaps.join(", ")}
                </Notice>
              ) : (
                <Notice tone="info">No critical readiness gaps.</Notice>
              )}
              <div className="audio-action-row">
                <button className="audio-primary-button" disabled={busy} onClick={() => void handleAnalysis()} type="button">
                  <Sparkles size={14} /> Run eight-agent analysis
                </button>
              </div>
              {analysis ? (
                <div className="audio-record-list" aria-label="Agent results">
                  {Object.entries(analysis.agents ?? {}).map(([key, agent]) => (
                    <div className="audio-record-row" key={key}>
                      <div className="audio-record-main">
                        <strong>{key}</strong>
                        <small>
                          {agent.status} — {agent.summary}
                        </small>
                      </div>
                      <span className="audio-count-pill">{agent.findings?.length ?? 0} findings</span>
                    </div>
                  ))}
                  <div className="audio-record-row">
                    <div className="audio-record-main">
                      <strong>analysis_status</strong>
                      <small>
                        {analysis.status ?? "unknown"}
                        {analysis.blocked_reason ? ` — ${analysis.blocked_reason}` : ""}
                      </small>
                    </div>
                  </div>
                </div>
              ) : (
                <p className="audio-muted">No agent analysis has been run for this project yet.</p>
              )}
            </section>
          ) : null}

          {/* ------------------------------------------------------- timeline */}
          {tab === "timeline" ? (
            <section className="audio-panel audio-timeline-panel" aria-labelledby="video-timeline-heading">
              <div className="audio-panel-heading">
                <span className="eyebrow">TIMELINE EDITOR</span>
                <h2 id="video-timeline-heading">
                  v{timeline?.version?.version_number ?? "—"} ·{" "}
                  {renderable ? "renderable" : "validation issues present"}
                </h2>
              </div>
              <p className="audio-muted">
                Positions are output frames at {draftDoc?.fps_num ?? 30}/{draftDoc?.fps_den ?? 1} fps ·{" "}
                {draftDoc?.width ?? 0}×{draftDoc?.height ?? 0}. Every save creates a new immutable
                version; nothing is overwritten.
              </p>
              {(timeline?.findings ?? []).length ? (
                <div className="audio-record-list">
                  {timeline?.findings.map((finding, index) => (
                    <div className="audio-record-row" key={`${finding.code}-${index}`}>
                      <div className="audio-record-main">
                        <strong>{finding.code}</strong>
                        <small>
                          {finding.severity} — {finding.message}
                        </small>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <Notice tone="info">Timeline compiles without findings.</Notice>
              )}

              {(draftDoc?.tracks ?? []).map((track) => (
                <div key={track.track_key} style={{ marginTop: 14 }}>
                  <div className="audio-panel-heading">
                    <span className="eyebrow">
                      {track.kind.toUpperCase()} TRACK · {track.label}
                    </span>
                  </div>
                  <div className="audio-record-list">
                    {track.clips.map((clip) => (
                      <div className="audio-record-row" key={clip.id}>
                        <div className="audio-record-main">
                          <strong>{clip.label || clip.id.slice(0, 8)}</strong>
                          <small>
                            {clip.start_frame}→{clip.end_frame} frames (
                            {framesToSeconds(clip.start_frame, draftDoc?.fps_num ?? 30, draftDoc?.fps_den ?? 1)}s–
                            {framesToSeconds(clip.end_frame, draftDoc?.fps_num ?? 30, draftDoc?.fps_den ?? 1)}s) ·{" "}
                            {clip.source_kind} · in {clip.source_in_frame}–{clip.source_out_frame}
                            {Object.keys(clip.transition_out ?? {}).length
                              ? ` · out ${String(clip.transition_out.kind ?? "transition")}`
                              : ""}
                          </small>
                          <div className="audio-action-row" style={{ marginTop: 6 }}>
                            <input
                              aria-label={`Label for ${clip.label || clip.id}`}
                              value={clip.label}
                              onChange={(e) => editClip(track.track_key, clip.id, { label: e.target.value })}
                            />
                            <input
                              aria-label={`Start frame for ${clip.label || clip.id}`}
                              type="number"
                              value={clip.start_frame}
                              onChange={(e) =>
                                editClip(track.track_key, clip.id, { start_frame: Number(e.target.value) })
                              }
                            />
                            <input
                              aria-label={`End frame for ${clip.label || clip.id}`}
                              type="number"
                              value={clip.end_frame}
                              onChange={(e) =>
                                editClip(track.track_key, clip.id, { end_frame: Number(e.target.value) })
                              }
                            />
                            <button
                              className="audio-text-button danger"
                              disabled={busy}
                              onClick={() => void handleDeleteClip(clip)}
                              type="button"
                            >
                              Delete
                            </button>
                          </div>
                        </div>
                      </div>
                    ))}
                    {track.clips.length === 0 ? <p className="audio-muted">No clips on this track.</p> : null}
                  </div>
                </div>
              ))}

              <form className="audio-inline-form" onSubmit={handleAddClip} style={{ marginTop: 14 }}>
                <label className="audio-field">
                  <span>Track key</span>
                  <input name="track_key" defaultValue="broll" aria-label="Track key" />
                </label>
                <label className="audio-field">
                  <span>Label</span>
                  <input name="label" defaultValue="B-roll insert" aria-label="Clip label" />
                </label>
                <label className="audio-field">
                  <span>Source URI</span>
                  <input name="source_uri" placeholder="asset://uuid" aria-label="Clip source URI" required />
                </label>
                <label className="audio-field">
                  <span>Start frame</span>
                  <input name="start_frame" type="number" defaultValue={0} aria-label="Start frame" />
                </label>
                <label className="audio-field">
                  <span>End frame</span>
                  <input name="end_frame" type="number" defaultValue={30} aria-label="End frame" />
                </label>
                <button className="audio-secondary-button" disabled={busy} type="submit">
                  <Plus size={14} /> Add clip
                </button>
              </form>

              <div className="audio-action-row" style={{ marginTop: 14 }}>
                <label className="audio-field" style={{ flex: "1 1 320px" }}>
                  <span>Version note</span>
                  <input
                    value={timelineNote}
                    onChange={(e) => setTimelineNote(e.target.value)}
                    placeholder="What changed in this edit?"
                    aria-label="Version note"
                  />
                </label>
                <button
                  className="audio-primary-button"
                  disabled={busy || !draftDoc}
                  onClick={() => void saveTimeline()}
                  type="button"
                >
                  <ShieldCheck size={14} /> Save timeline (new version)
                </button>
              </div>

              <div className="audio-record-list" aria-label="Timeline versions">
                <div className="audio-panel-heading">
                  <span className="eyebrow">VERSIONS &amp; REVISIONS</span>
                </div>
                {(versions?.items ?? []).map((version) => (
                  <div className="audio-record-row" key={version.id}>
                    <div className="audio-record-main">
                      <strong>
                        v{version.version_number} · {version.status}
                      </strong>
                      <small>
                        {version.note || "no note"} · {version.duration_frames} frames ·{" "}
                        {version.created_at ?? ""}
                      </small>
                    </div>
                    <div className="audio-record-actions">
                      {version.id !== timeline?.version?.id ? (
                        <button
                          className="audio-text-button"
                          disabled={busy}
                          onClick={() => void handleRestore(version.id)}
                          type="button"
                        >
                          Restore
                        </button>
                      ) : (
                        <span className="audio-count-pill">current</span>
                      )}
                    </div>
                  </div>
                ))}
                {(versions?.revisions ?? []).slice(0, 8).map((revision) => (
                  <div className="audio-record-row" key={revision.id}>
                    <div className="audio-record-main">
                      <strong>{revision.kind}</strong>
                      <small>
                        {revision.summary} · {revision.changed_by ?? "system"} · {revision.created_at ?? ""}
                      </small>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {/* --------------------------------------------------------- scenes */}
          {tab === "scenes" ? (
            <section className="audio-panel" aria-labelledby="video-scenes-heading">
              <div className="audio-panel-heading">
                <span className="eyebrow">SCENE EDITOR</span>
                <h2 id="video-scenes-heading">{scenes.length} script scenes</h2>
              </div>
              <div className="audio-record-list">
                {scenes.map((scene) => (
                  <div className="audio-record-row" key={scene.id}>
                    <div className="audio-record-main">
                      <strong>
                        {scene.order_index + 1}. {scene.title}
                      </strong>
                      <small>
                        {scene.scene_key} · {scene.visual_category ?? "uncategorised"} ·{" "}
                        {scene.estimated_duration_seconds ?? "?"}s
                      </small>
                    </div>
                    <div className="audio-record-actions">
                      <span className="audio-count-pill">{scene.has_media ? "media ready" : "no media"}</span>
                      <span className="audio-count-pill">{scene.on_timeline ? "on timeline" : "not placed"}</span>
                    </div>
                  </div>
                ))}
                {!scenes.length ? <p className="audio-muted">No linked script scenes found.</p> : null}
              </div>
            </section>
          ) : null}

          {/* ------------------------------------------------------ subtitles */}
          {tab === "subtitles" ? (
            <section className="audio-panel" aria-labelledby="video-subs-heading">
              <div className="audio-panel-heading">
                <span className="eyebrow">SUBTITLE EDITOR</span>
                <h2 id="video-subs-heading">
                  {(snapshot?.subtitles.segments ?? []).length} segments from real alignment data
                </h2>
              </div>
              <div className="audio-action-row">
                <button
                  className="audio-primary-button"
                  disabled={busy}
                  onClick={() => void handleGenerateSubtitles()}
                  type="button"
                >
                  <Sparkles size={14} /> Generate from narration
                </button>
                <button
                  className="audio-secondary-button"
                  disabled={busy}
                  onClick={() => void handleExportSubtitles()}
                  type="button"
                >
                  <Film size={14} /> Export SRT / VTT
                </button>
              </div>
              <div className="audio-record-list">
                {(snapshot?.subtitles.segments ?? []).map((segment) => (
                  <div className="audio-record-row" key={segment.id}>
                    <div className="audio-record-main">
                      <strong>
                        {segment.start_frame}→{segment.end_frame}
                      </strong>
                      <small>{segment.text}</small>
                      <div className="audio-action-row" style={{ marginTop: 6 }}>
                        <input
                          aria-label={`Subtitle text ${segment.id}`}
                          defaultValue={segment.text}
                          key={`${segment.id}-${segment.text}`}
                          onBlur={(e) => {
                            if (e.target.value !== segment.text) {
                              void handleSubtitlePatch(segment.id, { text: e.target.value });
                            }
                          }}
                        />
                      </div>
                    </div>
                    <span className="audio-count-pill">{segment.source ?? "edited"}</span>
                  </div>
                ))}
                {!snapshot?.subtitles.segments.length ? (
                  <p className="audio-muted">No subtitle segments yet — generate them from narration placement.</p>
                ) : null}
              </div>
              {subtitleExport ? (
                <details open>
                  <summary>SRT export ({subtitleExport.segment_count} segments)</summary>
                  <pre>{subtitleExport.srt}</pre>
                  <summary>VTT export</summary>
                  <pre>{subtitleExport.vtt}</pre>
                </details>
              ) : null}
            </section>
          ) : null}

          {/* -------------------------------------------------------- preview */}
          {tab === "preview" ? (
            <section className="audio-panel" aria-labelledby="video-preview-heading">
              <div className="audio-panel-heading">
                <span className="eyebrow">PREVIEW PLAYER</span>
                <h2 id="video-preview-heading">Proxy preview renders</h2>
              </div>
              <p className="audio-muted">
                A preview is a real proxy-quality render through the same validated FFmpeg pipeline.
                Nothing plays until a render has actually completed.
              </p>
              <div className="audio-action-row">
                <button
                  className="audio-primary-button"
                  disabled={busy || activeJobs.length > 0}
                  onClick={() => void handleEnqueue("preview")}
                  type="button"
                >
                  <Play size={14} /> Render preview
                </button>
                {previewJobId ? (
                  <span className="audio-count-pill">
                    job {previewJobId.slice(0, 8)} · {Math.round(previewProgress * 100)}%
                  </span>
                ) : null}
              </div>
              {previewUrl ? (
                <video
                  aria-label="Rendered preview player"
                  controls
                  src={previewUrl}
                  style={{ width: "100%", marginTop: 12, borderRadius: 8, border: "1px solid #293530" }}
                />
              ) : (
                <p className="audio-muted">
                  {previewJobId ? "Render in progress — the player appears when it completes." : "No preview rendered yet."}
                </p>
              )}
              <div className="audio-record-list">
                {renders
                  .filter((row) => row.scope === "preview")
                  .slice(0, 5)
                  .map((row) => (
                    <div className="audio-record-row" key={row.id}>
                      <div className="audio-record-main">
                        <strong>preview · {row.status}</strong>
                        <small>{Math.round((row.progress ?? 0) * 100)}% · {row.created_at ?? ""}</small>
                      </div>
                      <div className="audio-record-actions">
                        {ACTIVE_JOB_STATUSES.has(row.status) ? (
                          <button
                            className="audio-text-button danger"
                            disabled={busy}
                            onClick={() => void handleCancelRender(row.id)}
                            type="button"
                          >
                            Cancel
                          </button>
                        ) : (
                          <button
                            className="audio-text-button"
                            disabled={busy}
                            onClick={() => void startPreviewPolling(row.id)}
                            type="button"
                          >
                            Play
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
              </div>
            </section>
          ) : null}

          {/* ------------------------------------------------------ rendering */}
          {tab === "rendering" ? (
            <section className="audio-panel audio-jobs-panel" aria-labelledby="video-render-heading">
              <div className="audio-panel-heading">
                <span className="eyebrow">RENDERING MANAGER</span>
                <h2 id="video-render-heading">Queue, cancel, retry, validate</h2>
              </div>
              <div className="audio-record-list">
                {(profiles.length ? profiles : snapshot?.profiles ?? []).map((profile) => (
                  <div className="audio-record-row" key={profile.key}>
                    <div className="audio-record-main">
                      <strong>
                        {profile.name} · {profile.scope}
                      </strong>
                      <small>
                        {profile.width}×{profile.height} @ {profile.fps_num}/{profile.fps_den} ·{" "}
                        {profile.video_codec} CRF {profile.crf ?? "—"} · {profile.preset ?? "—"}
                        {profile.burn_subtitles ? " · burn-in subtitles" : ""}
                      </small>
                    </div>
                    <span className="audio-count-pill">{profile.is_default ? "default" : "custom"}</span>
                  </div>
                ))}
              </div>
              <div className="audio-action-row">
                <button
                  className="audio-primary-button"
                  disabled={busy || !renderable}
                  onClick={() => void handleEnqueue("review")}
                  type="button"
                >
                  <SlidersHorizontal size={14} /> Queue review render
                </button>
                <button
                  className="audio-primary-button"
                  disabled={busy || !renderable}
                  onClick={() => void handleEnqueue("final")}
                  type="button"
                >
                  <Film size={14} /> Queue final YouTube 1080p
                </button>
                {!renderable ? (
                  <span className="audio-muted">Timeline must validate before review/final renders.</span>
                ) : null}
              </div>
              <div className="audio-record-list" aria-label="Render jobs">
                {renders.map((row) => (
                  <div className="audio-record-row" key={row.id}>
                    <div className="audio-record-main">
                      <strong>
                        {row.scope} · {row.status}
                      </strong>
                      <small>
                        {Math.round((row.progress ?? 0) * 100)}% · attempt {row.attempts}/{row.max_attempts}
                        {row.error_code ? ` · ${row.error_code}` : ""} · {row.created_at ?? ""}
                      </small>
                      <div
                        role="progressbar"
                        aria-label={`Progress for ${row.scope} render`}
                        aria-valuenow={Math.round((row.progress ?? 0) * 100)}
                        aria-valuemin={0}
                        aria-valuemax={100}
                        style={{
                          height: 6,
                          marginTop: 6,
                          borderRadius: 3,
                          background: "#0d1311",
                          border: "1px solid #29342f",
                        }}
                      >
                        <div
                          style={{
                            width: `${Math.round((row.progress ?? 0) * 100)}%`,
                            height: "100%",
                            background: "#3f7d55",
                            borderRadius: 3,
                          }}
                        />
                      </div>
                    </div>
                    <div className="audio-record-actions">
                      <button className="audio-text-button" disabled={busy} onClick={() => void openRender(row.id)} type="button">
                        Details
                      </button>
                      {ACTIVE_JOB_STATUSES.has(row.status) ? (
                        <button
                          className="audio-text-button danger"
                          disabled={busy || row.cancel_requested}
                          onClick={() => void handleCancelRender(row.id)}
                          type="button"
                        >
                          {row.cancel_requested ? "Cancelling…" : "Cancel"}
                        </button>
                      ) : null}
                      {row.status === "failed" ? (
                        <button
                          className="audio-text-button"
                          disabled={busy}
                          onClick={() => void handleRetryRender(row.id)}
                          type="button"
                        >
                          Retry
                        </button>
                      ) : null}
                    </div>
                  </div>
                ))}
                {!renders.length ? <p className="audio-muted">No render jobs yet.</p> : null}
              </div>
              {selectedRender ? (
                <div style={{ marginTop: 14 }}>
                  <div className="audio-panel-heading">
                    <span className="eyebrow">
                      JOB {selectedRender.job.id.slice(0, 8)} · {selectedRender.job.status}
                    </span>
                  </div>
                  <div className="audio-record-list">
                    {selectedRender.outputs.map((output) => (
                      <div className="audio-record-row" key={output.id}>
                        <div className="audio-record-main">
                          <strong>
                            {output.output_kind} · {output.width ?? "?"}×{output.height ?? "?"} ·{" "}
                            {output.video_codec ?? "?"}
                          </strong>
                          <small>
                            {output.validated ? "validated" : "unvalidated"} ·{" "}
                            {(output.size_bytes / 1_048_576).toFixed(1)} MB · sha256{" "}
                            {output.sha256 ? `${output.sha256.slice(0, 12)}…` : "—"}
                          </small>
                        </div>
                        <div className="audio-record-actions">
                          <span className="audio-count-pill">{output.validated ? <Check size={12} /> : <AlertTriangle size={12} />} {output.validated ? "ok" : "check"}</span>
                          <a
                            className="audio-text-button"
                            href={`/api/backend/api/v1/video/projects/${projectId}/renders/${selectedRender.job.id}/outputs/${output.id}`}
                          >
                            Download
                          </a>
                        </div>
                      </div>
                    ))}
                    {!selectedRender.outputs.length ? (
                      <p className="audio-muted">No outputs stored for this job.</p>
                    ) : null}
                  </div>
                </div>
              ) : null}
            </section>
          ) : null}

          {/* --------------------------------------------------------- review */}
          {tab === "review" ? (
            <section className="audio-panel audio-final-panel" aria-labelledby="video-review-heading">
              <div className="audio-panel-heading">
                <span className="eyebrow">FINAL REVIEW CENTRE</span>
                <h2 id="video-review-heading">Automated checks never approve — humans do</h2>
              </div>
              <div className="audio-review-summary">
                <div className="audio-stat-card">
                  <span className="eyebrow">QA REPORT</span>
                  <strong>{quality?.latest ? String(quality.latest.status ?? "—") : "none yet"}</strong>
                  <small>{quality?.latest ? `score ${String(quality.latest.score ?? "—")}` : "run a final render first"}</small>
                </div>
                <div className="audio-stat-card">
                  <span className="eyebrow">FINDINGS</span>
                  <strong>{quality?.findings.length ?? 0}</strong>
                  <small>open + resolved across the project</small>
                </div>
                <div className="audio-stat-card">
                  <span className="eyebrow">APPROVALS</span>
                  <strong>{approvals?.total ?? 0}</strong>
                  <small>explicit human decisions recorded</small>
                </div>
              </div>
              <div className="audio-record-list">
                {(quality?.findings ?? []).map((finding) => (
                  <div className="audio-record-row" key={finding.id}>
                    <div className="audio-record-main">
                      <strong>
                        {finding.severity} · {finding.code}
                      </strong>
                      <small>
                        {finding.message} · {finding.status}
                      </small>
                    </div>
                    <div className="audio-record-actions">
                      {finding.status !== "resolved" ? (
                        <button
                          className="audio-text-button"
                          disabled={busy}
                          onClick={() => void handleResolveFinding(finding.id)}
                          type="button"
                        >
                          Resolve
                        </button>
                      ) : (
                        <span className="audio-count-pill">resolved</span>
                      )}
                    </div>
                  </div>
                ))}
                {!quality?.findings.length ? <p className="audio-muted">No QC findings recorded.</p> : null}
              </div>
              <form className="audio-inline-form" onSubmit={handleRecordFinding}>
                <label className="audio-field">
                  <span>Severity</span>
                  <select name="severity" defaultValue="warning" aria-label="Finding severity">
                    <option value="info">info</option>
                    <option value="warning">warning</option>
                    <option value="critical">critical</option>
                  </select>
                </label>
                <label className="audio-field">
                  <span>Category</span>
                  <select name="category" defaultValue="visual" aria-label="Finding category">
                    <option value="visual">visual</option>
                    <option value="audio">audio</option>
                    <option value="subtitle">subtitle</option>
                    <option value="continuity">continuity</option>
                    <option value="other">other</option>
                  </select>
                </label>
                <label className="audio-field" style={{ flex: "1 1 320px" }}>
                  <span>Observation</span>
                  <input name="message" required placeholder="What did you notice?" aria-label="Finding message" />
                </label>
                <button className="audio-secondary-button" disabled={busy} type="submit">
                  <Plus size={14} /> Record finding
                </button>
              </form>
              <ApprovalForm onDecide={handleApproval} busy={busy} />
              <div className="audio-record-list">
                {(approvals?.items ?? []).map((approval) => (
                  <div className="audio-record-row" key={approval.id}>
                    <div className="audio-record-main">
                      <strong>{approval.decision}</strong>
                      <small>
                        {approval.note ?? "no note"} · {approval.human_approved_by ?? "unknown reviewer"} ·{" "}
                        {approval.created_at ?? ""}
                      </small>
                    </div>
                    <span className="audio-count-pill">
                      {approval.decision === "approved" ? <LockKeyhole size={12} /> : <CircleHelp size={12} />} human
                    </span>
                  </div>
                ))}
                {!approvals?.items.length ? <p className="audio-muted">No approval decisions yet.</p> : null}
              </div>
            </section>
          ) : null}

          {/* --------------------------------------------------------- export */}
          {tab === "export" ? (
            <section className="audio-panel" aria-labelledby="video-export-heading">
              <div className="audio-panel-heading">
                <span className="eyebrow">EXPORT CENTRE</span>
                <h2 id="video-export-heading">Delivery packages</h2>
              </div>
              <p className="audio-muted">
                A package bundles the validated master MP4, SRT/VTT subtitles, chapter markers,
                metadata, timeline JSON, manifest, and the QC report. Approval remains a separate,
                explicit human step.
              </p>
              <div className="audio-action-row">
                <button
                  className="audio-primary-button"
                  disabled={busy}
                  onClick={() => void handleCreatePackage()}
                  type="button"
                >
                  <ShieldCheck size={14} /> Assemble package from latest completed render
                </button>
              </div>
              <div className="audio-record-list">
                {(packages?.items ?? []).map((pkg) => (
                  <div className="audio-record-row" key={pkg.id}>
                    <div className="audio-record-main">
                      <strong>
                        {pkg.package_name} · {pkg.status}
                      </strong>
                      <small>{pkg.created_at ?? ""}</small>
                      <div className="audio-action-row" style={{ marginTop: 6, flexWrap: "wrap" }}>
                        {(Array.isArray(pkg.manifest?.files)
                          ? (pkg.manifest.files as { filename: string }[])
                          : []
                        ).map((file) => (
                          <a
                            key={file.filename}
                            className="audio-text-button"
                            href={videoPackageFileUrl(projectId, pkg.id, file.filename)}
                          >
                            {file.filename}
                          </a>
                        ))}
                      </div>
                    </div>
                    <span className="audio-count-pill">
                      {(pkg.manifest?.files as unknown[] | undefined)?.length ?? 0} files
                    </span>
                  </div>
                ))}
                {!packages?.items.length ? (
                  <p className="audio-muted">No delivery packages yet — complete a final render first.</p>
                ) : null}
              </div>
              {masterPackage ? (
                <details open>
                  <summary>Manifest</summary>
                  <pre>{JSON.stringify(masterPackage.manifest, null, 2)}</pre>
                </details>
              ) : null}
            </section>
          ) : null}
          </details>
        </>
      ) : null}

      <p className="audio-scope-note">
        <Film size={13} /> PHASE 7 SCOPE · NON-DESTRUCTIVE EDITING, FFmpeg-FIRST VALIDATED RENDERS,
        HUMAN FINAL APPROVAL · NO PUBLISHING, UPLOADS, ANALYTICS, OR VERTICAL REFRAMING
      </p>
    </div>
  );
}

function ApprovalForm({
  onDecide,
  busy,
}: {
  onDecide: (decision: string, note: string) => Promise<void>;
  busy: boolean;
}) {
  const [decision, setDecision] = useState("approved");
  const [note, setNote] = useState("");
  return (
    <form
      className="audio-inline-form"
      onSubmit={(event) => {
        event.preventDefault();
        void onDecide(decision, note);
      }}
    >
      <label className="audio-field">
        <span>Decision</span>
        <select
          aria-label="Approval decision"
          value={decision}
          onChange={(event) => setDecision(event.target.value)}
        >
          <option value="approved">Approve (final, human)</option>
          <option value="changes_requested">Request changes</option>
          <option value="rejected">Reject</option>
        </select>
      </label>
      <label className="audio-field" style={{ flex: "1 1 340px" }}>
        <span>Explicit note (required)</span>
        <input
          aria-label="Approval note"
          value={note}
          onChange={(event) => setNote(event.target.value)}
          placeholder="Why this decision — automated checks alone never approve"
        />
      </label>
      <button className="audio-primary-button" disabled={busy} type="submit">
        <ShieldCheck size={14} /> Record decision
      </button>
    </form>
  );
}

function humanise(value: string): string {
  const text = value.replace(/_/g, " ").trim();
  return text ? text[0].toUpperCase() + text.slice(1) : "";
}

function stageTone(status: string): "ok" | "warn" | "bad" {
  if (/fail|error|reject|blocked/.test(status)) return "bad";
  if (/render|queued|progress|draft|pending/.test(status)) return "warn";
  return "ok";
}
