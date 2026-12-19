"use client";

import {
  AlertTriangle,
  Check,
  Film,
  LoaderCircle,
  Play,
  Plus,
  RefreshCw,
  Scissors,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

import { ApiError } from "@/lib/api";
import {
  approveShortsClip,
  cancelShortsRender,
  createShortsProject,
  listShortsCaptionStyles,
  setShortsCaptionStyle,
  type ShortsCaptionStyle,
  enqueueShortsRender,
  getShortsQa,
  getShortsReadiness,
  getShortsRender,
  getShortsStory,
  listShortsAssets,
  listShortsCandidates,
  listShortsCaptions,
  listShortsClips,
  listShortsProjects,
  retryShortsRender,
  runDiscovery,
  runShortsCaptions,
  runShortsPipeline,
  runShortsPlatforms,
  runShortsVertical,
  setShortsRights,
  updateShortsStory,
} from "@/lib/shorts-api";
import type {
  ShortsAdaptation,
  ShortsAsset,
  ShortsCandidate,
  ShortsCaption,
  ShortsPipelineResult,
  ShortsProject,
  ShortsQaReport,
  ShortsReadinessItem,
  ShortsRenderJob,
  ShortsStory,
  ShortsStrategy,
} from "@/lib/types";
import type { ShortsPlatformProfile } from "@/lib/types";
import type { ShortsClip } from "@/lib/shorts-api";
import { listShortsProfiles } from "@/lib/shorts-api";

type TabKey =
  | "dashboard"
  | "discovery"
  | "story"
  | "vertical"
  | "variants"
  | "subtitles"
  | "render"
  | "review"
  | "library";

const TABS: { key: TabKey; label: string; icon: typeof Scissors }[] = [
  { key: "dashboard", label: "Dashboard", icon: Sparkles },
  { key: "discovery", label: "Discovery", icon: Scissors },
  { key: "story", label: "Story Editor", icon: Film },
  { key: "vertical", label: "Vertical Editor", icon: Play },
  { key: "variants", label: "Variant Manager", icon: ShieldCheck },
  { key: "subtitles", label: "Subtitle Editor", icon: Film },
  { key: "render", label: "Render Manager", icon: RefreshCw },
  { key: "review", label: "Final Review", icon: Check },
  { key: "library", label: "Library", icon: Sparkles },
];

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "The request could not be completed. Check the service status and try again.";
}

function StatusPill({ status }: { status: string }) {
  const tone =
    status === "ready" || status === "completed" || status === "approved" || status === "pass"
      ? "ok"
      : status === "failed" || status === "rejected" || status === "needs_correction"
        ? "bad"
        : "warn";
  return (
    <span className={`audio-status-pill status-${tone}`} data-testid="status-pill">
      {status.replace(/_/g, " ")}
    </span>
  );
}

export default function ShortFormStudio() {
  const [tab, setTab] = useState<TabKey>("dashboard");
  const [projects, setProjects] = useState<ShortsProject[]>([]);
  const [projectId, setProjectId] = useState<string | null>(null);
  const [readiness, setReadiness] = useState<ShortsReadinessItem[]>([]);
  const [candidates, setCandidates] = useState<ShortsCandidate[]>([]);
  const [clips, setClips] = useState<ShortsClip[]>([]);
  const [clipId, setClipId] = useState<string | null>(null);
  const [story, setStory] = useState<ShortsStory | null>(null);
  const [strategies, setStrategies] = useState<Record<string, ShortsStrategy> | null>(null);
  const [adaptations, setAdaptations] = useState<Record<string, ShortsAdaptation> | null>(null);
  const [captions, setCaptions] = useState<ShortsCaption[]>([]);
  const [job, setJob] = useState<ShortsRenderJob | null>(null);
  const [qa, setQa] = useState<ShortsQaReport | null>(null);
  const [assets, setAssets] = useState<ShortsAsset[]>([]);
  const [profiles, setProfiles] = useState<ShortsPlatformProfile[]>([]);
  const [pipeline, setPipeline] = useState<ShortsPipelineResult | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [createForm, setCreateForm] = useState({ video_project_id: "", title: "" });
  const [renderMode, setRenderMode] = useState("clip");
  const [captionStyles, setCaptionStyles] = useState<ShortsCaptionStyle[]>([]);

  useEffect(() => {
    let cancelled = false;
    void listShortsCaptionStyles()
      .then((rows) => {
        if (!cancelled) setCaptionStyles(rows);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);
  const [reviewNote, setReviewNote] = useState("");
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const run = useCallback(async (label: string, action: () => Promise<void>) => {
    setBusy(label);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }, []);

  const loadProjects = useCallback(async () => {
    const items = await listShortsProjects();
    setProjects(items);
    setProjectId((current) => current ?? items[0]?.id ?? null);
  }, []);

  const refreshProjectData = useCallback(
    async (id: string) => {
      const [ready, rows, clipRows] = await Promise.all([
        getShortsReadiness(id),
        listShortsCandidates(id),
        listShortsClips(id),
      ]);
      setReadiness(ready);
      setCandidates(rows);
      setClips(clipRows);
      if (!clipId && clipRows[0]) setClipId(clipRows[0].id);
    },
    [clipId],
  );

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const items = await listShortsProjects();
        if (!active) return;
        setProjects(items);
        setProjectId((current) => current ?? items[0]?.id ?? null);
        const profileRows = await listShortsProfiles();
        if (active) setProfiles(profileRows);
      } catch (err) {
        if (active) setError(errorMessage(err));
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!projectId) return;
    let active = true;
    (async () => {
      try {
        const [ready, rows, clipRows] = await Promise.all([
          getShortsReadiness(projectId),
          listShortsCandidates(projectId),
          listShortsClips(projectId),
        ]);
        if (!active) return;
        setReadiness(ready);
        setCandidates(rows);
        setClips(clipRows);
        setClipId((current) => current ?? clipRows[0]?.id ?? null);
      } catch (err) {
        if (active) setError(errorMessage(err));
      }
    })();
    return () => {
      active = false;
    };
  }, [projectId]);

  useEffect(() => {
    if (!job || (job.status !== "running" && job.status !== "queued")) return;
    pollRef.current = setInterval(() => {
      getShortsRender(job.id)
        .then((next) => setJob(next))
        .catch(() => undefined);
    }, 2000);
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [job]);

  async function handleCreate(event: FormEvent) {
    event.preventDefault();
    if (!createForm.video_project_id.trim()) {
      setError("A completed Phase 7 video project id is required.");
      return;
    }
    await run("create", async () => {
      const created = await createShortsProject({
        video_project_id: createForm.video_project_id.trim(),
        title: createForm.title.trim() || undefined,
        target_platforms: ["youtube_shorts", "instagram_reels", "tiktok"],
      });
      setCreateForm({ video_project_id: "", title: "" });
      await loadProjects();
      setProjectId(created.id);
      setNotice("Short-form project created from the approved documentary.");
    });
  }

  async function loadStoryFor(clip: string) {
    await run("story", async () => {
      const result = await getShortsStory(clip);
      setStory(result.story);
    });
  }

  const selectedClip = clips.find((row) => row.id === clipId) ?? null;
  const blockingReadiness = readiness.filter((item) => item.blocking);

  return (
    <div className="audio-studio" data-testid="short-form-studio">
      <section className="audio-panel audio-project-toolbar" aria-label="Project selection">
        <div className="audio-field">
          <label htmlFor="shorts-project">Short-form project</label>
          <select
            id="shorts-project"
            value={projectId ?? ""}
            onChange={(event) => setProjectId(event.target.value || null)}
          >
            {projects.length === 0 ? <option value="">No projects yet</option> : null}
            {projects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.title} · {project.status}
              </option>
            ))}
          </select>
        </div>
        {projectId && captionStyles.length > 0 ? (
          <div className="audio-field">
            <label htmlFor="shorts-caption-style">Caption style</label>
            <select
              id="shorts-caption-style"
              disabled={busy !== null}
              value={projects.find((project) => project.id === projectId)?.config.caption_style ?? "auto"}
              onChange={(event) => {
                const next = event.target.value;
                void run("caption-style", async () => {
                  const updated = await setShortsCaptionStyle(projectId, next);
                  setProjects((rows) => rows.map((row) => (row.id === updated.id ? { ...row, config: updated.config } : row)));
                  setNotice(
                    next === "auto"
                      ? "Captions: the system picks the style for each clip from its words. Render again to see it."
                      : "Caption style saved. Render again to see it.",
                  );
                });
              }}
            >
              {captionStyles.map((style) => (
                <option key={style.key} title={style.about} value={style.key}>
                  {style.label}
                </option>
              ))}
            </select>
          </div>
        ) : null}
        <form className="audio-inline-form" onSubmit={handleCreate}>
          <div className="audio-field">
            <label htmlFor="shorts-source">Phase 7 video project id</label>
            <input
              id="shorts-source"
              value={createForm.video_project_id}
              onChange={(event) => setCreateForm({ ...createForm, video_project_id: event.target.value })}
              placeholder="video-project-uuid"
            />
          </div>
          <div className="audio-field">
            <label htmlFor="shorts-title">Title</label>
            <input
              id="shorts-title"
              value={createForm.title}
              onChange={(event) => setCreateForm({ ...createForm, title: event.target.value })}
              placeholder="Vertical cut"
            />
          </div>
          <button className="audio-primary-button" type="submit" disabled={busy !== null}>
            <Plus size={14} /> Create
          </button>
        </form>
      </section>

      {error ? (
        <p className="audio-error-banner" role="alert">
          <AlertTriangle size={14} /> {error}
        </p>
      ) : null}
      {notice ? (
        <p className="audio-success-banner" role="status">
          <Check size={14} /> {notice}
        </p>
      ) : null}
      {busy ? (
        <p className="audio-busy" role="status">
          <LoaderCircle size={14} className="spin" /> Working: {busy}
        </p>
      ) : null}

      <div className="audio-tab-bar" role="tablist" aria-label="Short-form sections">
        {TABS.map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={tab === item.key}
              className={tab === item.key ? "audio-primary-button" : "audio-secondary-button"}
              onClick={() => setTab(item.key)}
            >
              <Icon size={14} /> {item.label}
            </button>
          );
        })}
      </div>

      {!projectId ? (
        <section className="audio-panel audio-empty-project">
          <p>Create a short-form project from a completed Phase 7 documentary to begin.</p>
        </section>
      ) : null}

      {projectId && tab === "dashboard" ? (
        <section className="audio-panel" aria-labelledby="shorts-dashboard-heading">
          <div className="audio-panel-heading">
            <h2 id="shorts-dashboard-heading">Production dashboard</h2>
            <button
              type="button"
              className="audio-secondary-button"
              onClick={() => run("refresh", () => refreshProjectData(projectId))}
            >
              <RefreshCw size={14} /> Refresh readiness
            </button>
          </div>
          <ul className="audio-check-list">
            {readiness.map((item) => (
              <li key={item.id} data-testid={`readiness-${item.id}`}>
                <strong>{item.label}</strong>
                <StatusPill status={item.status} />
                <span>
                  {item.detail}
                  {item.blocking ? " · blocking" : ""}
                </span>
              </li>
            ))}
          </ul>
          <div className="audio-inline-form">
            <div className="audio-field">
              <label htmlFor="shorts-mode">Pipeline render mode</label>
              <select id="shorts-mode" value={renderMode} onChange={(event) => setRenderMode(event.target.value)}>
                <option value="preview">preview</option>
                <option value="clip">clip</option>
                <option value="platform_final">platform_final</option>
              </select>
            </div>
            <button
              type="button"
              className="audio-primary-button"
              disabled={busy !== null || blockingReadiness.length > 0}
              onClick={() =>
                run("pipeline", async () => {
                  const result = await runShortsPipeline(projectId, {
                    mode: renderMode,
                    onProgress: () =>
                      setNotice("Clipping the video in the background. A whole video takes a few minutes."),
                  });
                  setPipeline(result);
                  await refreshProjectData(projectId);
                  setNotice(`Pipeline completed for ${result.candidates.length} candidate(s).`);
                })
              }
            >
              <Sparkles size={14} /> Run full pipeline
            </button>
          </div>
          {blockingReadiness.length > 0 ? (
            <p className="audio-warning-text">
              Readiness is blocked on: {blockingReadiness.map((item) => item.id).join(", ")}. Complete the Phase 7
              documentary first.
            </p>
          ) : null}
          {pipeline ? (
            <div className="audio-summary-block" data-testid="pipeline-summary">
              <h3>Pipeline result</h3>
              <p>
                Chosen candidate: <strong>{pipeline.chosen_label ?? "none"}</strong>
              </p>
              {Object.entries(pipeline.renders).map(([label, outcome]) => (
                <p key={label}>
                  {label}: {outcome.probe.video.width}×{outcome.probe.video.height} {outcome.probe.video.codec} ·{" "}
                  {outcome.probe.video.duration_seconds.toFixed(1)}s
                  {outcome.warnings.length ? ` · ${outcome.warnings.join("; ")}` : ""}
                </p>
              ))}
              {Object.entries(pipeline.qa).map(([label, result]) => (
                <p key={label}>
                  QA {label}: <StatusPill status={result.verdict} /> ({result.blocking} blocking)
                </p>
              ))}
            </div>
          ) : null}
          <div className="audio-summary-block">
            <h3>Configured platform profiles</h3>
            <ul className="audio-check-list">
              {profiles.map((profile) => (
                <li key={profile.platform_key}>
                  <strong>{profile.name}</strong>
                  <span>
                    v{profile.spec_version} · verified {profile.last_verified} ·{" "}
                    <a href={profile.documentation_url} target="_blank" rel="noreferrer">
                      source
                    </a>
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </section>
      ) : null}

      {projectId && tab === "discovery" ? (
        <section className="audio-panel" aria-labelledby="shorts-discovery-heading">
          <div className="audio-panel-heading">
            <h2 id="shorts-discovery-heading">Opportunity discovery</h2>
            <button
              type="button"
              className="audio-secondary-button"
              disabled={busy !== null}
              onClick={() =>
                run("discovery", async () => {
                  await runDiscovery(projectId);
                  await refreshProjectData(projectId);
                  setNotice("Discovery run completed.");
                })
              }
            >
              <Scissors size={14} /> Run discovery
            </button>
          </div>
          {candidates.length === 0 ? (
            <p className="audio-muted">No candidates yet. Run the full pipeline or discovery.</p>
          ) : (
            <table className="audio-data-table">
              <thead>
                <tr>
                  <th>Candidate</th>
                  <th>Score</th>
                  <th>Chapter</th>
                  <th>Boundary</th>
                  <th>Seconds</th>
                  <th>Claims</th>
                </tr>
              </thead>
              <tbody>
                {candidates.map((row) => (
                  <tr key={row.id} data-testid="candidate-row">
                    <td>{row.title}</td>
                    <td>{row.score.toFixed(3)}</td>
                    <td>{row.chapter || "—"}</td>
                    <td>{row.boundary}</td>
                    <td>{row.duration_seconds.toFixed(1)}</td>
                    <td>{row.claim_ids.length}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {candidates[0] ? (
            <div className="audio-summary-block">
              <h3>Top scoring explanation — {candidates[0].title}</h3>
              <ul className="audio-check-list">
                {candidates[0].rationale.map((line) => (
                  <li key={line}>
                    <span>{line}</span>
                  </li>
                ))}
              </ul>
              <p className="audio-muted">Hook seed: {candidates[0].hook_concept || "—"}</p>
            </div>
          ) : null}
        </section>
      ) : null}

      {projectId && tab === "story" ? (
        <section className="audio-panel" aria-labelledby="shorts-story-heading">
          <div className="audio-panel-heading">
            <h2 id="shorts-story-heading">Story editor</h2>
            <div className="audio-inline-form">
              <div className="audio-field">
                <label htmlFor="story-clip">Clip</label>
                <select
                  id="story-clip"
                  value={clipId ?? ""}
                  onChange={(event) => {
                    setClipId(event.target.value || null);
                    setStory(null);
                  }}
                >
                  {clips.length === 0 ? <option value="">No clips yet</option> : null}
                  {clips.map((clip) => (
                    <option key={clip.id} value={clip.id}>
                      {clip.title} · {clip.status}
                    </option>
                  ))}
                </select>
              </div>
              <button
                type="button"
                className="audio-secondary-button"
                disabled={!clipId || busy !== null}
                onClick={() => clipId && loadStoryFor(clipId)}
              >
                <RefreshCw size={14} /> Load story
              </button>
            </div>
          </div>
          {clips.length === 0 ? (
            <p className="audio-muted">Run the pipeline first — clips are created by the editorial agent.</p>
          ) : null}
          {story ? (
            <div className="audio-summary-block" data-testid="story-detail">
              <h3>Mini-documentary structure (v{story.version})</h3>
              <ol className="audio-beat-list">
                {(story.structure.beats ?? []).map((beat) => (
                  <li key={beat.key}>
                    <strong>{beat.key}</strong> — {beat.text}
                    {beat.claim_ids.length ? <em> · claims: {beat.claim_ids.join(", ")}</em> : null}
                  </li>
                ))}
              </ol>
              <h3>Hook alternatives ({story.hooks.length})</h3>
              <ul className="audio-check-list">
                {story.hooks.map((hook, index) => (
                  <li key={`${hook.source}-${index}`}>
                    <span>{hook.text}</span>
                    <small>
                      {hook.source} · {hook.quote_verified ? "verbatim ✓" : "unverified"}
                    </small>
                  </li>
                ))}
              </ul>
              <h3>Narration traceability</h3>
              <ul className="audio-check-list">
                {story.narration_sentences.slice(0, 12).map((unit, index) => (
                  <li key={`${unit.source_sentence_index}-${index}`}>
                    <span>
                      [{unit.beat}] {unit.text}
                    </span>
                    <small>
                      sentence #{unit.source_sentence_index} · {unit.source}
                      {unit.claim_ids.length ? ` · claims ${unit.claim_ids.join(", ")}` : ""}
                    </small>
                  </li>
                ))}
              </ul>
              <button
                type="button"
                className="audio-secondary-button"
                disabled={busy !== null}
                onClick={() =>
                  run("story-save", async () => {
                    if (!clipId) return;
                    const result = await updateShortsStory(
                      clipId,
                      {
                        structure: story.structure,
                        hooks: story.hooks,
                        selected_hook_id: story.selected_hook_id,
                        narration_text: story.narration_text,
                        narration_sentences: story.narration_sentences,
                        traceability: story.traceability,
                        runtime_target_band: story.runtime_target_band,
                      },
                      "studio review save",
                    );
                    setNotice(`Story revision v${result.version} saved (edits create new revisions).`);
                  })
                }
              >
                <Plus size={14} /> Save as new revision
              </button>
            </div>
          ) : null}
        </section>
      ) : null}

      {projectId && tab === "vertical" ? (
        <section className="audio-panel" aria-labelledby="shorts-vertical-heading">
          <div className="audio-panel-heading">
            <h2 id="shorts-vertical-heading">Vertical visual adaptation</h2>
            <button
              type="button"
              className="audio-secondary-button"
              disabled={busy !== null || candidates.length === 0}
              onClick={() =>
                run("vertical", async () => {
                  const result = await runShortsVertical(projectId);
                  setAdaptations(result);
                  setNotice("Layout analysis complete.");
                })
              }
            >
              <Play size={14} /> Analyse & plan
            </button>
          </div>
          {!adaptations ? (
            <p className="audio-muted">Runs frame analysis on the source documentary and records the strategy.</p>
          ) : (
            Object.entries(adaptations).map(([label, plan]) => (
              <div className="audio-summary-block" key={label} data-testid="adaptation-card">
                <h3>
                  {label} → <StatusPill status={plan.strategy} />
                </h3>
                <p>{plan.reason}</p>
                <p className="audio-muted">
                  layout: {plan.analysis.kind} (confidence {plan.analysis.confidence}) ·{" "}
                  {plan.analysis.focal_keyframes.length} focal keyframes · {plan.analysis.labels.length} label cells
                  {plan.analysis.letterbox.length ? ` · letterbox ${plan.analysis.letterbox.join("/")}` : ""}
                </p>
                <ul className="audio-check-list">
                  {plan.analysis.reasons.map((reason) => (
                    <li key={reason}>
                      <span>{reason}</span>
                    </li>
                  ))}
                </ul>
              </div>
            ))
          )}
        </section>
      ) : null}

      {projectId && tab === "variants" ? (
        <section className="audio-panel" aria-labelledby="shorts-variants-heading">
          <div className="audio-panel-heading">
            <h2 id="shorts-variants-heading">Platform variants</h2>
            <button
              type="button"
              className="audio-secondary-button"
              disabled={busy !== null || candidates.length === 0}
              onClick={() =>
                run("platforms", async () => {
                  const result = await runShortsPlatforms(projectId);
                  setStrategies(result);
                  setNotice("Platform strategy computed for every candidate.");
                })
              }
            >
              <ShieldCheck size={14} /> Validate platforms
            </button>
          </div>
          {!strategies ? (
            <p className="audio-muted">Validates duration/aspect/fps/title rules and builds per-platform copy.</p>
          ) : (
            Object.entries(strategies).map(([label, strategy]) => (
              <div className="audio-summary-block" key={label} data-testid="strategy-card">
                <h3>
                  {label} · {strategy.blocking === 0 ? "no blocking issues" : `${strategy.blocking} blocking`}
                </h3>
                {strategy.copies.map((copy) => (
                  <div key={copy.platform_key}>
                    <p>
                      <strong>{copy.platform_key}</strong>: {copy.title}
                    </p>
                    <p className="audio-muted">{copy.caption}</p>
                    <p className="audio-muted">
                      {copy.hashtags.join(" ")} · CTA: {copy.cta}
                      {copy.reuse_reason ? ` · shared master: ${copy.reuse_reason}` : ""}
                    </p>
                  </div>
                ))}
                <ul className="audio-check-list">
                  {strategy.issues.map((issue) => (
                    <li key={`${issue.code}-${issue.profile_key}`}>
                      <StatusPill status={issue.severity} />
                      <span>
                        [{issue.profile_key}] {issue.code}: {issue.detail}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ))
          )}
        </section>
      ) : null}

      {projectId && tab === "subtitles" ? (
        <section className="audio-panel" aria-labelledby="shorts-subs-heading">
          <div className="audio-panel-heading">
            <h2 id="shorts-subs-heading">Subtitle editor</h2>
            <div className="audio-inline-form">
              <button
                type="button"
                className="audio-secondary-button"
                disabled={busy !== null}
                onClick={() =>
                  run("captions", async () => {
                    await runShortsCaptions(projectId);
                    if (clipId) {
                      const rows = await listShortsCaptions(clipId);
                      setCaptions(rows);
                    }
                    setNotice("Captions derived from real approved subtitle timings.");
                  })
                }
              >
                <Film size={14} /> Build captions
              </button>
              <button
                type="button"
                className="audio-secondary-button"
                disabled={!clipId || busy !== null}
                onClick={() =>
                  clipId &&
                  run("captions-load", async () => {
                    const rows = await listShortsCaptions(clipId);
                    setCaptions(rows);
                  })
                }
              >
                <RefreshCw size={14} /> Load for clip
              </button>
            </div>
          </div>
          {captions.length === 0 ? (
            <p className="audio-muted">No caption cues loaded. Timestamps always come from real narration segments.</p>
          ) : (
            <table className="audio-data-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Start frame</th>
                  <th>End frame</th>
                  <th>Source</th>
                  <th>Text</th>
                </tr>
              </thead>
              <tbody>
                {captions.map((cue, index) => (
                  <tr key={`${cue.start_frame}-${index}`} data-testid="caption-row">
                    <td>{index + 1}</td>
                    <td>{cue.start_frame}</td>
                    <td>{cue.end_frame}</td>
                    <td>{cue.source}</td>
                    <td>{cue.text}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      ) : null}

      {projectId && tab === "render" ? (
        <section className="audio-panel" aria-labelledby="shorts-render-heading">
          <div className="audio-panel-heading">
            <h2 id="shorts-render-heading">Render manager</h2>
            <button
              type="button"
              className="audio-primary-button"
              disabled={busy !== null || candidates.length === 0}
              onClick={() =>
                run("enqueue", async () => {
                  const result = await enqueueShortsRender(projectId, {
                    label: candidates[0]?.title,
                    mode: renderMode,
                  });
                  const next = await getShortsRender(result.job_id);
                  setJob(next);
                  setNotice(`Render queued for ${result.label}.`);
                })
              }
            >
              <Play size={14} /> Enqueue {renderMode} render
            </button>
          </div>
          {!job ? (
            <p className="audio-muted">Renders produce a real ffprobe-validated 1080×1920 MP4.</p>
          ) : (
            <div className="audio-summary-block" data-testid="render-job">
              <h3>
                Job {job.config.label ?? ""} · <StatusPill status={job.status} />
              </h3>
              <p>
                Progress {Math.round(job.progress * 100)}% · attempts {job.attempts}/{job.max_attempts}
                {job.error_code ? ` · ${job.error_code}: ${job.error_message}` : ""}
              </p>
              <div className="audio-inline-form">
                <button
                  type="button"
                  className="audio-secondary-button"
                  disabled={busy !== null || job.status === "completed"}
                  onClick={() =>
                    run("retry", async () => {
                      await retryShortsRender(job.id);
                      setJob(await getShortsRender(job.id));
                    })
                  }
                >
                  Retry
                </button>
                <button
                  type="button"
                  className="audio-secondary-button"
                  disabled={busy !== null || job.status === "completed"}
                  onClick={() =>
                    run("cancel", async () => {
                      await cancelShortsRender(job.id);
                      setJob(await getShortsRender(job.id));
                    })
                  }
                >
                  Cancel
                </button>
                {job.status === "completed" ? (
                  <a
                    className="audio-primary-button"
                    href={`/api/backend/api/v1/shorts/renders/${job.id}/output`}
                    download
                  >
                    <Play size={14} /> Download vertical MP4
                  </a>
                ) : null}
              </div>
            </div>
          )}
        </section>
      ) : null}

      {projectId && tab === "review" ? (
        <section className="audio-panel" aria-labelledby="shorts-review-heading">
          <div className="audio-panel-heading">
            <h2 id="shorts-review-heading">Final review</h2>
            <div className="audio-inline-form">
              <div className="audio-field">
                <label htmlFor="review-clip">Clip</label>
                <select id="review-clip" value={clipId ?? ""} onChange={(event) => setClipId(event.target.value || null)}>
                  {clips.map((clip) => (
                    <option key={clip.id} value={clip.id}>
                      {clip.title} · {clip.status}
                    </option>
                  ))}
                </select>
              </div>
              <button
                type="button"
                className="audio-secondary-button"
                disabled={!clipId || busy !== null}
                onClick={() =>
                  clipId &&
                  run("qa", async () => {
                    const result = await getShortsQa(clipId);
                    setQa(result);
                  })
                }
              >
                <ShieldCheck size={14} /> Load QA report
              </button>
            </div>
          </div>
          {qa?.report ? (
            <div className="audio-summary-block" data-testid="qa-report">
              <h3>
                Verdict <StatusPill status={qa.report.status} /> · score {qa.report.score}
              </h3>
              <p>{qa.report.summary}</p>
              <ul className="audio-check-list">
                {qa.findings.map((finding) => (
                  <li key={`${finding.code}-${finding.message}`}>
                    <StatusPill status={finding.severity} />
                    <span>
                      [{finding.category}] {finding.code}: {finding.message}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="audio-muted">QA covers story, claim integrity, visual/audio QC, rights, and platform rules.</p>
          )}
          <div className="audio-inline-form">
            <div className="audio-field">
              <label htmlFor="review-note">Human review note</label>
              <input
                id="review-note"
                value={reviewNote}
                onChange={(event) => setReviewNote(event.target.value)}
                placeholder="Explicit approval note (required to approve)"
              />
            </div>
            <button
              type="button"
              className="audio-primary-button"
              disabled={!clipId || busy !== null}
              onClick={() =>
                clipId &&
                run("approve", async () => {
                  const result = await approveShortsClip(clipId, {
                    action: "approve",
                    note: reviewNote,
                  });
                  setNotice(`Clip marked ${result.status} by explicit human approval.`);
                  await refreshProjectData(projectId);
                })
              }
            >
              <Check size={14} /> Approve (human)
            </button>
            <button
              type="button"
              className="audio-secondary-button"
              disabled={!clipId || busy !== null}
              onClick={() =>
                clipId &&
                run("reject", async () => {
                  const result = await approveShortsClip(clipId, {
                    action: "reject",
                    note: reviewNote || "Rejected in studio review.",
                  });
                  setNotice(`Clip marked ${result.status}.`);
                  await refreshProjectData(projectId);
                })
              }
            >
              <AlertTriangle size={14} /> Reject
            </button>
            <button
              type="button"
              className="audio-secondary-button"
              disabled={!clipId || busy !== null}
              onClick={() =>
                clipId &&
                run("rights", async () => {
                  const result = await setShortsRights(clipId, {
                    action: "owned",
                    note: reviewNote || "Rights confirmed by reviewer.",
                  });
                  setNotice(`Rights status: ${result.rights_status}.`);
                })
              }
            >
              <ShieldCheck size={14} /> Mark rights: owned
            </button>
          </div>
          {selectedClip ? (
            <p className="audio-muted">
              Clip status: <StatusPill status={selectedClip.status} /> · integrity: {selectedClip.integrity_status}
            </p>
          ) : null}
        </section>
      ) : null}

      {projectId && tab === "library" ? (
        <section className="audio-panel" aria-labelledby="shorts-library-heading">
          <div className="audio-panel-heading">
            <h2 id="shorts-library-heading">Clip library</h2>
            <button
              type="button"
              className="audio-secondary-button"
              disabled={busy !== null}
              onClick={() => run("library", () => refreshProjectData(projectId))}
            >
              <RefreshCw size={14} /> Refresh
            </button>
          </div>
          {clips.length === 0 ? (
            <p className="audio-muted">No clips yet.</p>
          ) : (
            <table className="audio-data-table">
              <thead>
                <tr>
                  <th>Clip</th>
                  <th>Status</th>
                  <th>Seconds</th>
                  <th>Assets</th>
                </tr>
              </thead>
              <tbody>
                {clips.map((clip) => (
                  <tr key={clip.id} data-testid="library-row">
                    <td>{clip.title}</td>
                    <td>
                      <StatusPill status={clip.status} />
                    </td>
                    <td>{clip.duration_seconds.toFixed(1)}</td>
                    <td>
                      <button
                        type="button"
                        className="audio-secondary-button"
                        disabled={busy !== null}
                        onClick={() =>
                          run("assets", async () => {
                            setClipId(clip.id);
                            const rows = await listShortsAssets(clip.id);
                            setAssets(rows);
                          })
                        }
                      >
                        Load assets
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {assets.length > 0 ? (
            <ul className="audio-check-list" data-testid="asset-list">
              {assets.map((asset) => (
                <li key={asset.id}>
                  <strong>{asset.kind}</strong>
                  <StatusPill status={asset.validated ? "ready" : "pending"} />
                  <span>
                    {asset.content_type} · {asset.size_bytes} bytes
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
