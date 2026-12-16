"use client";

import Image from "next/image";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import {
  AlertTriangle,
  Check,
  CircleHelp,
  Film,
  Layers3,
  LoaderCircle,
  Map,
  Play,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
} from "lucide-react";

import {
  ApiError,
  listScriptProjects,
} from "@/lib/api";
import type { ScriptProject } from "@/lib/types";
import {
  approveGeneratedVisuals,
  runVisualAutopilot,
  approveVisualProject,
  approveVisualStyle,
  cancelVisualRenderJob,
  createVisualProject,
  generateVisualAnimation2D,
  generateVisualAnimation3D,
  generateVisualImage,
  generateVisualMap,
  generateDataVisualization,
  generateVisualStyle,
  getVisualProject,
  getVisualProjectQuality,
  getVisualProviders,
  getVisualStyle,
  listVisualAssets,
  listVisualProjects,
  listVisualRenderJobs,
  listVisualScenes,
  planVisualProject,
  planVisualScene,
  reviewVisualAsset,
  reviewVisualAssetRights,
  retryVisualRenderJob,
  searchVisualArchival,
  visualAssetFileUrl,
} from "@/lib/visual-api";
import type {
  VisualAsset,
  VisualProject,
  VisualProjectQuality,
  VisualProvidersResponse,
  VisualRenderJob,
  VisualScene,
  VisualStyleVersion,
} from "@/lib/types";

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "The visual-production request could not be completed.";
}

function displayStatus(status: string | null | undefined): string {
  return (status ?? "unknown").replaceAll("_", " ");
}

function isActiveJob(status: string): boolean {
  return ["queued", "retrying", "running", "cancel_requested"].includes(status);
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

function formatTimestamp(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString();
}

export default function VisualProductionStudio() {
  const [scripts, setScripts] = useState<ScriptProject[]>([]);
  const [projects, setProjects] = useState<VisualProject[]>([]);
  const [projectId, setProjectId] = useState("");
  const [project, setProject] = useState<VisualProject | null>(null);
  const [styles, setStyles] = useState<VisualStyleVersion[]>([]);
  const [scenes, setScenes] = useState<VisualScene[]>([]);
  const [assets, setAssets] = useState<VisualAsset[]>([]);
  const [jobs, setJobs] = useState<VisualRenderJob[]>([]);
  const [quality, setQuality] = useState<VisualProjectQuality | null>(null);
  const [providers, setProviders] = useState<VisualProvidersResponse | null>(null);
  const [selectedScriptId, setSelectedScriptId] = useState("");
  const [selectedSceneId, setSelectedSceneId] = useState("");
  const [archiveQuery, setArchiveQuery] = useState("");
  const [archiveProvider, setArchiveProvider] = useState<"wikimedia_commons" | "smithsonian_open_access">("wikimedia_commons");
  const [assetRights, setAssetRights] = useState<Record<string, string>>({});
  const [assetNotes, setAssetNotes] = useState<Record<string, string>>({});
  const [imageDirection, setImageDirection] = useState("");
  const [confirmImageCost, setConfirmImageCost] = useState(false);
  const [motionTitle, setMotionTitle] = useState("");
  const [motionSource, setMotionSource] = useState("");
  const [motionTemplate, setMotionTemplate] = useState<"title_card" | "timeline" | "diagram">("title_card");
  const [motionEventsText, setMotionEventsText] = useState("");
  const [mapSource, setMapSource] = useState("");
  const [mapDate, setMapDate] = useState("");
  const [mapBoundary, setMapBoundary] = useState("");
  const [mapPointsText, setMapPointsText] = useState("");
  const [chartSource, setChartSource] = useState("");
  const [chartDateContext, setChartDateContext] = useState("");
  const [chartValuesText, setChartValuesText] = useState("");
  const [reconstructionBasis, setReconstructionBasis] = useState("");
  const [reconstructionLimits, setReconstructionLimits] = useState("");
  const [reconstructionSource, setReconstructionSource] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [autopilotNotes, setAutopilotNotes] = useState<string[]>([]);

  const refreshProjects = useCallback(async () => {
    const [scriptResponse, visualResponse, providerResponse] = await Promise.all([
      listScriptProjects({ limit: 100, status: "approved" }),
      listVisualProjects(),
      getVisualProviders(),
    ]);
    setScripts(scriptResponse.items);
    setProjects(visualResponse.items);
    setProviders(providerResponse);
    setProjectId((current) => current || visualResponse.items[0]?.id || "");
    setSelectedScriptId((current) => current || scriptResponse.items[0]?.id || "");
  }, []);

  const refreshProject = useCallback(async (currentProjectId: string) => {
    if (!currentProjectId) return;
    const [projectResponse, styleResponse, sceneResponse, assetResponse, jobResponse, qualityResponse] = await Promise.all([
      getVisualProject(currentProjectId),
      getVisualStyle(currentProjectId),
      listVisualScenes(currentProjectId),
      listVisualAssets(currentProjectId),
      listVisualRenderJobs(currentProjectId),
      getVisualProjectQuality(currentProjectId),
    ]);
    setProject(projectResponse);
    setStyles(styleResponse.versions);
    setScenes(sceneResponse.items);
    setAssets(assetResponse.items);
    setJobs(jobResponse.items);
    setQuality(qualityResponse);
    setSelectedSceneId((current) => current || sceneResponse.items[0]?.id || "");
  }, []);

  const refreshAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      await refreshProjects();
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setLoading(false);
    }
  }, [refreshProjects]);

  useEffect(() => {
    const timer = window.setTimeout(() => void refreshAll(), 0);
    return () => window.clearTimeout(timer);
  }, [refreshAll]);

  useEffect(() => {
    if (!projectId) return;
    const timer = window.setTimeout(() => {
      setError(null);
      void refreshProject(projectId).catch((reason: unknown) => setError(errorText(reason)));
    }, 0);
    return () => window.clearTimeout(timer);
  }, [projectId, refreshProject]);

  useEffect(() => {
    if (!projectId || !jobs.some((job) => isActiveJob(job.status))) return;
    const timer = window.setInterval(() => {
      void refreshProject(projectId).catch((reason: unknown) => setError(errorText(reason)));
    }, 4000);
    return () => window.clearInterval(timer);
  }, [jobs, projectId, refreshProject]);

  const activeStyle = useMemo(
    () => styles.find((style) => style.id === project?.active_style_version_id) ?? null,
    [project?.active_style_version_id, styles],
  );
  const styleBible = asRecord(activeStyle?.style_bible);
  const palette = asRecord(styleBible.palette);
  const imageProvider = providers?.items.find((item) => item.provider === "openai_images");
  const blenderProvider = providers?.items.find((item) => item.provider === "blender_cli");
  const smithsonianProvider = providers?.items.find((item) => item.provider === "smithsonian_open_access");
  const selectedScene = scenes.find((scene) => scene.id === selectedSceneId) ?? scenes[0] ?? null;
  const sourceReferences = selectedScene?.source_references ?? [];
  const sourceFor = (value: string) =>
    sourceReferences.find((reference) => reference.source_reference === value) ??
    sourceReferences[0] ??
    null;
  const motionSourceOption = sourceFor(motionSource);
  const mapSourceOption = sourceFor(mapSource);
  const chartSourceOption = sourceFor(chartSource);
  const reconstructionSourceOption = sourceFor(reconstructionSource);
  const continuity = quality?.continuity ?? null;
  const approvedRights = new Set([
    "public_domain",
    "cc0",
    "cc_by",
    "cc_by_sa",
    "licensed_permission",
    "original_work",
    "provider_terms_reviewed",
  ]);
  const approvedSceneIds = new Set(
    assets
      .filter(
        (asset) =>
          asset.approval_status === "approved" &&
          asset.status === "approved" &&
          approvedRights.has(asset.rights_status),
      )
      .map((asset) => asset.script_scene_id)
      .filter((sceneId): sceneId is string => Boolean(sceneId)),
  );
  const finalReady = Boolean(
    activeStyle?.status === "approved" &&
      scenes.length > 0 &&
      scenes.every((scene) => approvedSceneIds.has(scene.id)) &&
      continuity?.status !== "blocked" &&
      continuity?.critical_finding_count === 0,
  );

  async function runAction(action: () => Promise<unknown>, successMessage: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(successMessage);
      if (projectId) await refreshProject(projectId);
      await refreshProjects();
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const script = scripts.find((item) => item.id === selectedScriptId);
    if (!script?.active_version_id) {
      setError("Choose a script project with an active approved version.");
      return;
    }
    await runAction(async () => {
      const created = await createVisualProject({
        script_project_id: script.id,
        script_version_id: script.active_version_id ?? undefined,
      });
      setProjectId(created.id);
    }, "Visual project created from the approved Phase 4 script.");
  }

  async function handleGenerateStyle() {
    if (!project) return;
    await runAction(
      () => generateVisualStyle(project.id),
      "Style bible generated as a draft. Review and approve it before planning production assets.",
    );
  }

  async function handleApproveStyle() {
    if (!project) return;
    await runAction(
      () => approveVisualStyle(project.id, "Reviewed in Visual Production Studio."),
      "Style version approved. Scene planning is now available.",
    );
  }

  async function handlePlanProject() {
    if (!project) return;
    await runAction(
      () => planVisualProject(project.id),
      "LangGraph scene planning finished. Review each method and its source requirements.",
    );
  }

  async function handlePlanScene(scene: VisualScene) {
    if (!project) return;
    await runAction(
      () => planVisualScene(project.id, scene.id),
      `Asset brief created for ${scene.scene_key}.`,
    );
  }

  async function handleImageGeneration(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project || !selectedScene) return;
    await runAction(
      () => generateVisualImage({
        visual_project_id: project.id,
        scene_id: selectedScene.id,
        user_direction: imageDirection,
        size: "1536x1024",
        quality: "low",
        output_format: "png",
        confirm_cost: confirmImageCost,
      }),
      "Image preview queued. Provider billing may apply; review the resulting asset and rights before approval.",
    );
  }

  async function handleArchivalSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project || !selectedScene) return;
    await runAction(
      () => searchVisualArchival({
        visual_project_id: project.id,
        scene_id: selectedScene.id,
        query: archiveQuery,
        provider: archiveProvider,
        limit: 8,
      }),
      "Archival candidates saved. Item-level rights remain unapproved until reviewed.",
    );
  }

  async function handle2DRender(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project || !selectedScene) return;
    const events = motionEventsText
      .split("\n")
      .map((line) => line.split("|"))
      .filter((parts) => parts.length >= 2)
      .map(([date, ...label]) => ({ date: date.trim(), label: label.join("|").trim() }))
      .filter((item) => item.date && item.label);
    await runAction(
      () => generateVisualAnimation2D({
        visual_project_id: project.id,
        scene_id: selectedScene.id,
        template: motionTemplate,
        title: motionTitle || selectedScene.title,
        subtitle: selectedScene.visual_intention,
        source_reference: motionSourceOption?.source_reference ?? "",
        events,
        width: 960,
        height: 540,
        frame_rate: 12,
        duration_seconds: 4,
      }),
      "2D scene preview queued in the isolated visual worker.",
    );
  }

  async function handleMapRender(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project || !selectedScene) return;
    const points = mapPointsText
      .split("\n")
      .map((line) => line.split(","))
      .filter((values) => values.length === 2)
      .map(([longitude, latitude]) => ({ longitude: Number(longitude), latitude: Number(latitude) }))
      .filter((point) => Number.isFinite(point.longitude) && Number.isFinite(point.latitude));
    await runAction(
      () => generateVisualMap({
        visual_project_id: project.id,
        scene_id: selectedScene.id,
        title: selectedScene.title,
        subtitle: selectedScene.visual_intention,
        source_reference: mapSourceOption?.source_reference ?? "",
        date_context: mapDate,
        boundary_status: mapBoundary,
        points,
        width: 960,
        height: 540,
        frame_rate: 12,
        duration_seconds: 4,
      }),
      "Sourced route-map preview queued. The preview does not include unsourced political boundaries.",
    );
  }

  async function handleChartRender(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project || !selectedScene) return;
    const values = chartValuesText
      .split("\n")
      .map((line) => line.split("|"))
      .filter((parts) => parts.length >= 2)
      .map(([label, value]) => ({ label: label.trim(), value: Number(value) }))
      .filter((item) => item.label && Number.isFinite(item.value));
    await runAction(
      () => generateDataVisualization({
        visual_project_id: project.id,
        scene_id: selectedScene.id,
        title: selectedScene.title,
        subtitle: selectedScene.visual_intention,
        source_reference: chartSourceOption?.source_reference ?? "",
        date_context: chartDateContext,
        values,
        width: 960,
        height: 540,
        frame_rate: 12,
        duration_seconds: 4,
      }),
      "Cited data-visualization preview queued. Verify every transcription against its Phase 3 source.",
    );
  }

  async function handle3DRender(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project || !selectedScene) return;
    await runAction(
      () => generateVisualAnimation3D({
        visual_project_id: project.id,
        scene_id: selectedScene.id,
        preset: "blockout_city",
        title: selectedScene.title,
        source_reference: reconstructionSourceOption?.source_reference ?? "",
        reconstruction_basis: reconstructionBasis,
        uncertainty_notes: reconstructionLimits,
        objects: [
          { kind: "cube", position: [0, 0, 0.5], scale: [1.2, 1.2, 1], color: [0.35, 0.45, 0.5, 1] },
          { kind: "cube", position: [1.5, 0, 0.3], scale: [0.7, 0.7, 0.6], color: [0.78, 0.52, 0.32, 1] },
          { kind: "plane", position: [0, 0, -0.1], scale: [5, 4, 1], color: [0.12, 0.18, 0.2, 1] },
        ],
        width: 640,
        height: 360,
        frame_rate: 12,
        duration_seconds: 4,
      }),
      "Blender render queued. The worker will report failure explicitly if Blender is unavailable.",
    );
  }

  async function handleRightsReview(asset: VisualAsset) {
    const rights = assetRights[asset.id] || "provider_terms_reviewed";
    const note = assetNotes[asset.id] || "Reviewed against the linked file-level rights record.";
    await runAction(
      () => reviewVisualAssetRights(asset.id, {
        rights_status: rights,
        license_name: rights === "provider_terms_reviewed" ? "Provider terms reviewed by human" : rights,
        license_url: undefined,
        attribution_text: asset.source_url ? `${asset.title} · ${asset.source_url}` : "",
        note,
      }),
      "Rights review saved. Approval remains a separate human decision.",
    );
  }

  async function handleAssetReview(asset: VisualAsset, action: "approve" | "reject") {
    await runAction(
      () => reviewVisualAsset(asset.id, action, action === "approve" ? "Reviewed for scene use." : "Rejected after visual review."),
      `Asset ${action === "approve" ? "approved" : "rejected"}.`,
    );
  }

  if (loading) {
    return <div className="visual-loading"><LoaderCircle className="spin" size={18} /> Loading visual-production records…</div>;
  }

  return (
    <div className="visual-studio">
      <header className="visual-studio-header">
        <div>
          <span className="eyebrow">PHASE 05 · VISUAL PRODUCTION</span>
          <h1>Visual Production Studio</h1>
          <p>Turn approved Phase 4 scenes into source-aware visual briefs, reviewed assets, and isolated scene previews.</p>
        </div>
        <button className="visual-secondary-button" disabled={busy} onClick={() => void refreshAll()} type="button">
          <RefreshCw size={15} /> Refresh
        </button>
      </header>

      {error ? <div className="visual-alert visual-alert-error" role="alert"><AlertTriangle size={16} />{error}</div> : null}
      {notice ? <div className="visual-alert visual-alert-success" role="status"><Check size={16} />{notice}</div> : null}

      {!projects.length ? (
        <section className="visual-panel visual-empty-project">
          <h2>Start from an approved script</h2>
          <p>Visual projects can only be created from a human-approved active Phase 4 script version.</p>
          {!scripts.length ? <p className="visual-muted">No approved scripts are available yet.</p> : null}
          <form className="visual-inline-form" onSubmit={(event) => void handleCreateProject(event)}>
            <select aria-label="Approved script" value={selectedScriptId} onChange={(event) => setSelectedScriptId(event.target.value)}>
              {scripts.map((script) => <option key={script.id} value={script.id}>{script.title} · v{script.version_number}</option>)}
            </select>
            <button className="visual-primary-button" disabled={busy || !scripts.length} type="submit">Create visual project</button>
          </form>
        </section>
      ) : (
        <>
          <section className="visual-overview-grid">
            <article className="visual-stat-card"><span>Scenes</span><strong>{project?.scene_count ?? 0}</strong></article>
            <article className="visual-stat-card"><span>Assets</span><strong>{project?.asset_count ?? 0}</strong></article>
            <article className="visual-stat-card"><span>Awaiting review</span><strong>{project?.awaiting_review_count ?? 0}</strong></article>
            <article className="visual-stat-card"><span>Render jobs</span><strong>{project?.queued_render_count ?? 0}</strong></article>
            <article className="visual-stat-card"><span>Render failures</span><strong>{project?.failed_render_count ?? 0}</strong></article>
          </section>

          <section className="visual-panel visual-project-toolbar">
            <label className="visual-field">
              <span>Documentary visual project</span>
              <select value={projectId} onChange={(event) => { setProjectId(event.target.value); setSelectedSceneId(""); }}>
                {projects.map((item) => <option key={item.id} value={item.id}>{item.title} · {displayStatus(item.status)}</option>)}
              </select>
            </label>
            <span className={`visual-status visual-status-${project?.status ?? "unknown"}`}>{displayStatus(project?.status)}</span>
            <button className="visual-secondary-button" disabled={busy || !project} onClick={() => void handlePlanProject()} type="button">
              <Layers3 size={15} /> Plan all scenes
            </button>
          {scripts.length ? (
            <form className="visual-inline-form visual-create-another" onSubmit={(event) => void handleCreateProject(event)}>
              <select aria-label="Script to add" value={selectedScriptId} onChange={(event) => setSelectedScriptId(event.target.value)}>
                {scripts.map((script) => <option key={script.id} value={script.id}>{script.title} · v{script.version_number}</option>)}
              </select>
              <button className="visual-secondary-button" disabled={busy} type="submit">Add script</button>
            </form>
          ) : null}
          </section>

          {project ? (
            <section className="visual-panel studio-autopilot">
              <div>
                <span className="eyebrow">AUTOPILOT</span>
                <h2>Let the studio produce the visuals</h2>
                <p>
                  Sets up the look if it is missing, renders an animated title card for every scene
                  from its narration, and finds a licensed archival still for each one. Review the
                  results below, replace or add anything, then approve them in one go.
                </p>
              </div>
              <div className="studio-autopilot-actions">
                <button
                  className="visual-primary-button"
                  disabled={busy}
                  onClick={() =>
                    void runAction(async () => {
                      const result = await runVisualAutopilot(project.id);
                      setAutopilotNotes([
                        `${result.scene_count} scenes: ${result.render_jobs_queued} animated cards queued, ${result.archival_stills_added} archival stills added.${result.style_auto_approved ? " Style bible created and approved." : ""}`,
                        ...result.notes,
                      ]);
                    }, "Visuals are being produced for every scene. Cards render in the background.")
                  }
                  type="button"
                >
                  <Sparkles size={15} /> Auto-produce visuals
                </button>
                <button
                  className="visual-secondary-button"
                  disabled={busy}
                  onClick={() =>
                    void runAction(async () => {
                      const result = await approveGeneratedVisuals(project.id);
                      setAutopilotNotes([
                        `Approved ${result.approved} visuals.`,
                        ...result.skipped.map((item) => `Skipped ${item.id.slice(0, 8)}: ${item.reason}`),
                      ]);
                    }, "Approved the generated visuals.")
                  }
                  type="button"
                >
                  <Check size={15} /> Approve all generated
                </button>
              </div>
              {autopilotNotes.length ? (
                <ul className="studio-autopilot-notes">
                  {autopilotNotes.slice(0, 12).map((note) => (
                    <li key={note}>{note}</li>
                  ))}
                </ul>
              ) : null}
            </section>
          ) : null}

          {project ? (
            <div className="visual-layout-grid">
              <section className="visual-panel visual-style-panel">
                <div className="visual-panel-heading">
                  <div><span className="eyebrow">GATE 1</span><h2>Style Bible</h2></div>
                  <span className={`visual-status visual-status-${activeStyle?.status ?? "missing"}`}>{displayStatus(activeStyle?.status ?? "not generated")}</span>
                </div>
                {activeStyle ? (
                  <>
                    <p>{String(styleBible.visual_concept ?? "")}</p>
                    <div className="visual-palette">
                      {Object.entries(palette).map(([name, value]) => (
                        <span key={name} title={`${name}: ${String(value)}`}>
                          <i style={{ backgroundColor: String(value) }} />{name}
                        </span>
                      ))}
                    </div>
                    <details>
                      <summary>View style rules and continuity notes</summary>
                      <pre>{JSON.stringify(styleBible, null, 2)}</pre>
                    </details>
                  </>
                ) : <p className="visual-muted">No style version exists. Generate a project-specific draft for human review.</p>}
                <div className="visual-action-row">
                  <button className="visual-primary-button" disabled={busy} onClick={() => void handleGenerateStyle()} type="button">
                    <Sparkles size={15} /> {activeStyle ? "Generate revised version" : "Generate style bible"}
                  </button>
                  {activeStyle?.status === "draft" ? (
                    <button className="visual-secondary-button" disabled={busy} onClick={() => void handleApproveStyle()} type="button">
                      <Check size={15} /> Approve style
                    </button>
                  ) : null}
                </div>
              </section>

              <section className="visual-panel visual-gates-panel">
                <div className="visual-panel-heading"><div><span className="eyebrow">GATE 2</span><h2>Production readiness</h2></div><ShieldCheck size={20} /></div>
                <ul className="visual-gate-list">
                  <li><span className={activeStyle?.status === "approved" ? "gate-pass" : "gate-wait"} />Style approval required before production</li>
                  <li><span className={scenes.length > 0 ? "gate-pass" : "gate-wait"} />{scenes.length} script scenes linked</li>
                  <li><span className={assets.every((asset) => asset.rights_status !== "unknown") ? "gate-pass" : "gate-wait"} />Rights metadata remains item-specific</li>
                  <li><span className={assets.some((asset) => asset.qa_status !== "not_run") ? "gate-pass" : "gate-wait"} />Automated technical checks do not replace human visual review</li>
                </ul>
                <div className="visual-provider-strip">
                  {(providers?.items ?? []).filter((provider) => ["openai_images", "pillow_motion_graphics", "blender_cli", "manim_cli"].includes(provider.provider)).map((provider) => (
                    <span key={provider.provider} className={`visual-provider-chip ${provider.configured ? "configured" : "unavailable"}`}>
                      {provider.provider.replaceAll("_", " ")} · {displayStatus(provider.status)}
                    </span>
                  ))}
                </div>
                <button className="visual-secondary-button" disabled={busy || activeStyle?.status !== "approved"} onClick={() => void handlePlanProject()} type="button">
                  Plan scene assets
                </button>
              </section>

              <section className="visual-panel visual-scenes-panel">
                <div className="visual-panel-heading">
                  <div><span className="eyebrow">SCENE-TO-ASSET PLAN</span><h2>Scene production board</h2></div>
                  <span className="visual-count-pill">{scenes.length} scenes</span>
                </div>
                {!scenes.length ? <p className="visual-muted">No Phase 4 scenes are present in this approved script version.</p> : (
                  <div className="visual-scene-list">
                    {scenes.map((scene) => {
                      const plan = asRecord(scene.recommended_plan);
                      return (
                        <article className={`visual-scene-card ${selectedSceneId === scene.id ? "selected" : ""}`} key={scene.id}>
                          <button className="visual-scene-select" onClick={() => setSelectedSceneId(scene.id)} type="button">
                            <span className="visual-scene-kicker">{scene.scene_key} · {scene.chapter_key}</span>
                            <strong>{scene.title}</strong>
                            <span>{scene.purpose}</span>
                          </button>
                          <div className="visual-scene-method">
                            <b>{String(plan.production_method ?? "method pending").replaceAll("_", " ")}</b>
                            <span>{String(plan.reason ?? "")}</span>
                            <small>{scene.claim_ids.length} linked claim reference(s) · {scene.estimated_duration_seconds}s</small>
                          </div>
                          <div className="visual-scene-footer">
                            <span>{scene.assets.length} asset record(s)</span>
                            <button className="visual-text-button" disabled={busy || activeStyle?.status !== "approved"} onClick={() => void handlePlanScene(scene)} type="button">Create brief</button>
                          </div>
                          {scene.factual_constraints.length ? <details><summary>Historical constraints</summary><ul>{scene.factual_constraints.map((item, index) => <li key={`${scene.id}-${index}`}>{item}</li>)}</ul></details> : null}
                          {scene.source_references.length ? <details><summary>Phase 3 source citations ({scene.source_references.length})</summary><ul>{scene.source_references.map((reference) => <li key={reference.source_reference}><b>{reference.publisher} · {reference.title}</b>{reference.event_date ? ` · ${reference.event_date.slice(0, 10)}` : " · date not recorded"}{reference.url ? <a href={reference.url} rel="noreferrer" target="_blank">Open source</a> : null}<small>{reference.quote || reference.reference}</small></li>)}</ul></details> : <small className="visual-muted">No linked Phase 3 citations for this scene; cited map, chart, and timeline renders are blocked.</small>}
                        </article>
                      );
                    })}
                  </div>
                )}
              </section>

              <section className="visual-panel visual-tools-panel">
                <div className="visual-panel-heading"><div><span className="eyebrow">SCENE PREVIEWS</span><h2>Queue production</h2></div><Film size={19} /></div>
                <label className="visual-field"><span>Active scene</span>
                  <select value={selectedScene?.id ?? ""} onChange={(event) => setSelectedSceneId(event.target.value)}>
                    {scenes.map((scene) => <option key={scene.id} value={scene.id}>{scene.scene_key} · {scene.title}</option>)}
                  </select>
                </label>
                {selectedScene ? (
                  <div className="visual-production-tools">
                    <form className="visual-tool-card" onSubmit={(event) => void handle2DRender(event)}>
                      <h3><Layers3 size={15} />2D motion graphic</h3>
                      <label className="visual-field"><span>Template</span><select value={motionTemplate} onChange={(event) => setMotionTemplate(event.target.value as typeof motionTemplate)}><option value="title_card">Animated title / concept card</option><option value="timeline">Sourced timeline</option><option value="diagram">Process diagram</option></select></label>
                      <label className="visual-field"><span>Title</span><input value={motionTitle} onChange={(event) => setMotionTitle(event.target.value)} placeholder={selectedScene.title} /></label>
                      {motionTemplate !== "title_card" ? (
                        <>
                          {motionTemplate === "timeline" ? <label className="visual-field"><span>Phase 3 citation</span><select required value={motionSourceOption?.source_reference ?? ""} onChange={(event) => setMotionSource(event.target.value)}><option value="">Select a citation linked to this scene</option>{sourceReferences.map((reference) => <option key={reference.source_reference} value={reference.source_reference}>{reference.publisher} · {reference.title}{reference.event_date ? ` · ${reference.event_date.slice(0, 10)}` : ""}</option>)}</select></label> : null}
                          <label className="visual-field"><span>Events / steps (one per line: date | label)</span><textarea value={motionEventsText} onChange={(event) => setMotionEventsText(event.target.value)} rows={3} /></label>
                        </>
                      ) : null}
                      <button className="visual-primary-button" disabled={busy || activeStyle?.status !== "approved" || !scenes.length} type="submit"><Play size={14} />Queue 2D preview</button>
                    </form>

                    <form className="visual-tool-card" onSubmit={(event) => void handleMapRender(event)}>
                      <h3><Map size={15} />Sourced route map</h3>
                      <label className="visual-field"><span>Phase 3 citation</span><select required value={mapSourceOption?.source_reference ?? ""} onChange={(event) => setMapSource(event.target.value)}><option value="">Select a citation linked to this scene</option>{sourceReferences.map((reference) => <option key={reference.source_reference} value={reference.source_reference}>{reference.publisher} · {reference.title}{reference.event_date ? ` · ${reference.event_date.slice(0, 10)}` : ""}</option>)}</select></label>
                      <label className="visual-field"><span>Date context</span><input required value={mapDate} onChange={(event) => setMapDate(event.target.value)} placeholder="Historical period / date" /></label>
                      <label className="visual-field"><span>Boundary status note</span><input required value={mapBoundary} onChange={(event) => setMapBoundary(event.target.value)} placeholder="No boundary layer unless sourced" /></label>
                      <label className="visual-field"><span>Coordinates (longitude,latitude; one per line)</span><textarea required rows={2} value={mapPointsText} onChange={(event) => setMapPointsText(event.target.value)} /></label>
                      <button className="visual-primary-button" disabled={busy || activeStyle?.status !== "approved"} type="submit"><Map size={14} />Queue route-map preview</button>
                    </form>

                    <form className="visual-tool-card" onSubmit={(event) => void handleChartRender(event)}>
                      <h3><Layers3 size={15} />Data visualization</h3>
                      <label className="visual-field"><span>Phase 3 citation</span><select required value={chartSourceOption?.source_reference ?? ""} onChange={(event) => setChartSource(event.target.value)}><option value="">Select a citation linked to this scene</option>{sourceReferences.map((reference) => <option key={reference.source_reference} value={reference.source_reference}>{reference.publisher} · {reference.title}{reference.event_date ? ` · ${reference.event_date.slice(0, 10)}` : ""}</option>)}</select></label>
                      <label className="visual-field"><span>Data period / date context</span><input required minLength={2} value={chartDateContext} onChange={(event) => setChartDateContext(event.target.value)} placeholder="Period represented by these values" /></label>
                      <label className="visual-field"><span>Values transcribed from that source (label | value)</span><textarea required rows={3} value={chartValuesText} onChange={(event) => setChartValuesText(event.target.value)} placeholder={"1950 | 1.2\n1960 | 1.8"} /></label>
                      <button className="visual-primary-button" disabled={busy || activeStyle?.status !== "approved" || !sourceReferences.length} type="submit"><Layers3 size={14} />Queue chart preview</button>
                      <small className="visual-muted">Values are user-entered and not independently checked. Compare each value to the cited record before approval.</small>
                    </form>

                    <form className="visual-tool-card" onSubmit={(event) => void handleImageGeneration(event)}>
                      <h3><Sparkles size={15} />AI illustration preview</h3>
                      <label className="visual-field"><span>Scene-specific direction</span><textarea value={imageDirection} onChange={(event) => setImageDirection(event.target.value)} rows={3} placeholder="Avoid unsupported faces, symbols, borders, or archival claims." /></label>
                      <label className="visual-check"><input type="checkbox" checked={confirmImageCost} onChange={(event) => setConfirmImageCost(event.target.checked)} />I understand this may incur separate provider API charges.</label>
                      <button className="visual-primary-button" disabled={busy || activeStyle?.status !== "approved" || !imageProvider?.configured || !confirmImageCost} type="submit"><Sparkles size={14} />Queue image generation</button>
                      {!imageProvider?.configured ? <small className="visual-muted">Configure and enable a separate image API key and model ID first.</small> : null}
                    </form>

                    <form className="visual-tool-card" onSubmit={(event) => void handle3DRender(event)}>
                      <h3><Film size={15} />Blender reconstruction preview</h3>
                      <label className="visual-field"><span>Phase 3 citation</span><select required value={reconstructionSourceOption?.source_reference ?? ""} onChange={(event) => setReconstructionSource(event.target.value)}><option value="">Select a citation linked to this scene</option>{sourceReferences.map((reference) => <option key={reference.source_reference} value={reference.source_reference}>{reference.publisher} · {reference.title}{reference.event_date ? ` · ${reference.event_date.slice(0, 10)}` : ""}</option>)}</select></label>
                      <label className="visual-field"><span>Reconstruction basis</span><textarea required minLength={10} value={reconstructionBasis} onChange={(event) => setReconstructionBasis(event.target.value)} rows={2} /></label>
                      <label className="visual-field"><span>Uncertainty / artistic assumptions</span><textarea required minLength={10} value={reconstructionLimits} onChange={(event) => setReconstructionLimits(event.target.value)} rows={2} /></label>
                      <button className="visual-primary-button" disabled={busy || activeStyle?.status !== "approved" || !blenderProvider?.configured} type="submit"><Film size={14} />Queue Blender preview</button>
                      {!blenderProvider?.configured ? <small className="visual-muted">Blender executable is not installed in the current worker environment.</small> : null}
                    </form>

                    <form className="visual-tool-card" onSubmit={(event) => void handleArchivalSearch(event)}>
                      <h3><Search size={15} />Archival research</h3>
                      <label className="visual-field"><span>Catalog</span><select value={archiveProvider} onChange={(event) => setArchiveProvider(event.target.value as typeof archiveProvider)}><option value="wikimedia_commons">Wikimedia Commons</option><option value="smithsonian_open_access" disabled={!smithsonianProvider?.configured}>Smithsonian Open Access</option></select></label>
                      <label className="visual-field"><span>Search query</span><input value={archiveQuery} onChange={(event) => setArchiveQuery(event.target.value)} required minLength={2} placeholder="Historical subject, place, or object" /></label>
                      <button className="visual-secondary-button" disabled={busy || activeStyle?.status !== "approved"} type="submit"><Search size={14} />Search catalog</button>
                      <small className="visual-muted">Candidates are metadata-only; file-level licence and attribution must be verified.</small>
                    </form>
                  </div>
                ) : <p className="visual-muted">Select a scene after loading a script production plan.</p>}
              </section>

              <section className="visual-panel visual-assets-panel">
                <div className="visual-panel-heading"><div><span className="eyebrow">GATE 3</span><h2>Asset library & technical QA</h2></div><ShieldCheck size={19} /></div>
                {!assets.length ? <p className="visual-muted">No asset records yet. Plan scenes, search archives, or queue a preview.</p> : (
                  <div className="visual-asset-grid">
                    {assets.map((asset) => (
                      <article className="visual-asset-card" key={asset.id}>
                        {asset.storage_key && asset.content_type?.startsWith("image/") ? (
                          <Image src={visualAssetFileUrl(asset.id)} alt={asset.title} width={480} height={270} unoptimized />
                        ) : asset.storage_key && asset.content_type?.startsWith("video/") ? (
                          <video controls playsInline preload="metadata" src={visualAssetFileUrl(asset.id)} aria-label={`Scene preview: ${asset.title}`} />
                        ) : (
                          <div className="visual-asset-placeholder"><Film size={24} /><span>{asset.storage_key ? asset.content_type : "No rendered preview"}</span></div>
                        )}
                        <div className="visual-asset-card-content">
                          <strong>{asset.title}</strong>
                          <span>{asset.production_method.replaceAll("_", " ")} · {displayStatus(asset.status)}</span>
                          <span>Rights: {displayStatus(asset.rights_status)} · QA: {displayStatus(asset.qa_status)}</span>
                          {asset.source_url ? <a href={asset.source_url} rel="noreferrer" target="_blank">Open source record</a> : null}
                          {asset.status === "candidate" || asset.rights_status.includes("review") || asset.rights_status === "unknown" ? (
                            <div className="visual-rights-review">
                              <select aria-label={`Rights status for ${asset.title}`} value={assetRights[asset.id] ?? "provider_terms_reviewed"} onChange={(event) => setAssetRights((current) => ({ ...current, [asset.id]: event.target.value }))}>
                                <option value="provider_terms_reviewed">Provider terms reviewed</option>
                                <option value="licensed_permission">Licensed permission</option>
                                <option value="public_domain">Public domain</option>
                                <option value="cc0">CC0</option>
                                <option value="cc_by">CC BY</option>
                                <option value="cc_by_sa">CC BY-SA</option>
                                <option value="restricted">Restricted</option>
                                <option value="unknown">Unknown / unresolved</option>
                              </select>
                              <input aria-label={`Rights evidence note for ${asset.title}`} value={assetNotes[asset.id] ?? ""} onChange={(event) => setAssetNotes((current) => ({ ...current, [asset.id]: event.target.value }))} placeholder="Evidence and reviewer note (12+ chars)" />
                              <button className="visual-text-button" disabled={busy} onClick={() => void handleRightsReview(asset)} type="button">Save rights review</button>
                            </div>
                          ) : null}
                          <div className="visual-asset-actions">
                            {asset.status === "draft" && asset.approval_status !== "approved" ? (
                              <>
                                <button className="visual-text-button" disabled={busy} onClick={() => void handleAssetReview(asset, "approve")} type="button">Approve asset</button>
                                <button className="visual-text-button danger" disabled={busy} onClick={() => void handleAssetReview(asset, "reject")} type="button">Reject</button>
                              </>
                            ) : null}
                            <span>{asset.file_size_bytes ? `${Math.round(asset.file_size_bytes / 1024)} KB` : "metadata only"}</span>
                          </div>
                          {asset.asset_metadata.technical_qa ? (
                            <details><summary>Technical QA report</summary><pre>{JSON.stringify(asset.asset_metadata.technical_qa, null, 2)}</pre></details>
                          ) : null}
                        </div>
                      </article>
                    ))}
                  </div>
                )}
              </section>

              <section className="visual-panel visual-jobs-panel">
                <div className="visual-panel-heading"><div><span className="eyebrow">RENDER MANAGER</span><h2>Persistent jobs</h2></div><span className="visual-count-pill">{jobs.length} jobs</span></div>
                {!jobs.length ? <p className="visual-muted">No render jobs queued.</p> : (
                  <div className="visual-job-list">
                    {jobs.map((job) => (
                      <article className="visual-job-row" key={job.id}>
                        <span className={`visual-job-indicator ${job.status}`} />
                        <div><strong>{job.job_type.replaceAll("_", " ")} · {job.renderer}</strong><small>{job.id.slice(0, 12)} · attempt {job.attempt_count}/{job.max_attempts} · {formatTimestamp(job.created_at)}</small>{job.error_message ? <small className="visual-error-text">{job.error_message}</small> : null}</div>
                        <span className={`visual-status visual-status-${job.status}`}>{displayStatus(job.status)}{isActiveJob(job.status) ? ` · ${Math.round(job.progress * 100)}%` : ""}</span>
                        {isActiveJob(job.status) ? <button className="visual-text-button" disabled={busy} onClick={() => void runAction(() => cancelVisualRenderJob(job.id), "Cancellation requested.")} type="button">Cancel</button> : null}
                        {job.status === "failed" || job.status === "cancelled" ? <button className="visual-text-button" disabled={busy} onClick={() => void runAction(() => retryVisualRenderJob(job.id), "Retry queued.")} type="button">Retry</button> : null}
                      </article>
                    ))}
                  </div>
                )}
              </section>

              <section className="visual-panel visual-final-panel">
                <div><span className="eyebrow">FINAL HUMAN REVIEW</span><h2>Scene package approval</h2></div>
                <div className="visual-continuity-summary">
                  <span className={`visual-status visual-status-${continuity?.status ?? "pending"}`}>
                    Continuity: {displayStatus(continuity?.status ?? "checking")}
                  </span>
                  <span>{continuity?.critical_finding_count ?? "—"} critical metadata findings</span>
                  <small>Style, scene, claim, rights, and citation links are checked. Historical truth and aesthetics remain human-reviewed.</small>
                  {continuity?.findings?.length ? (
                    <ul>{continuity.findings.map((finding, index) => (
                      <li key={`${String(finding.code ?? "finding")}-${index}`}>{String(finding.code ?? "Continuity finding").replaceAll("_", " ")}</li>
                    ))}</ul>
                  ) : null}
                </div>
                {finalReady ? <p>Every scene has an approved, rights-cleared asset and continuity is clear. Approval does not certify historical truth.</p> : (
                  <p data-testid="visual-approval-concerns">The system flagged gaps: {[
                    scenes.filter((scene) => !approvedSceneIds.has(scene.id)).length ? `${scenes.filter((scene) => !approvedSceneIds.has(scene.id)).length} of ${scenes.length} scenes have no approved asset` : null,
                    continuity?.status === "blocked" ? "continuity is blocked" : null,
                  ].filter(Boolean).join("; ") || "checks are incomplete"}. You can still approve and move on; the gaps are recorded with the approval.</p>
                )}
                <button className="visual-primary-button" disabled={busy || activeStyle?.status !== "approved" || !scenes.length} onClick={() => void runAction(() => approveVisualProject(project.id, "Scene visual package reviewed."), "Visual package approved. Scene assets remain separate; no documentary assembly or publishing occurred.")} type="button">
                  <Check size={15} /> {finalReady ? "Approve visual package" : "Approve anyway and continue"}
                </button>
              </section>
            </div>
          ) : null}
        </>
      )}

      <footer className="visual-scope-note"><CircleHelp size={15} />Phase 5 stops at approved visual assets and scene-level previews. No voice, music, full-video assembly, short-form editing, publishing, or analytics is included.</footer>
    </div>
  );
}
