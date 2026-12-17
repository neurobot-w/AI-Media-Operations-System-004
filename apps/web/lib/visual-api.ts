import type {
  VisualAsset,
  VisualAssetList,
  VisualImageGenerationInput,
  VisualProject,
  VisualProjectList,
  VisualProjectQuality,
  VisualProvidersResponse,
  VisualRenderJob,
  VisualRenderJobList,
  VisualRightsReviewInput,
  VisualSceneList,
  VisualStyleResponse,
  VisualStyleVersion,
} from "@/lib/types";

import { ApiError } from "@/lib/api";

function makeKey(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

async function visualRequest<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/backend/api/v1/visual${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...(init?.method && init.method !== "GET" ? { "Idempotency-Key": makeKey() } : {}),
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiError("The dashboard could not reach its visual-production API.", 0, {});
  }
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    payload = {};
  }
  if (!response.ok) {
    const parsed = (payload && typeof payload === "object" ? payload : {}) as {
      detail?: string | { message?: string };
      error?: { message?: string };
    };
    const detail = typeof parsed.detail === "string" ? parsed.detail : parsed.detail?.message;
    throw new ApiError(
      parsed.error?.message ?? detail ?? "The visual-production request could not be completed.",
      response.status,
      parsed,
    );
  }
  return payload as T;
}

function send<T>(path: string, body?: unknown): Promise<T> {
  return visualRequest<T>(path, {
    method: "POST",
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
}

export function listVisualProjects(): Promise<VisualProjectList> {
  return visualRequest("/projects?limit=100");
}

export function createVisualProject(payload: {
  script_project_id: string;
  script_version_id?: string;
  title?: string;
}): Promise<VisualProject> {
  return send("/projects", payload);
}

export function getVisualProject(projectId: string): Promise<VisualProject> {
  return visualRequest(`/projects/${encodeURIComponent(projectId)}`);
}

export function getVisualStyle(projectId: string): Promise<VisualStyleResponse> {
  return visualRequest(`/projects/${encodeURIComponent(projectId)}/style`);
}

export function generateVisualStyle(
  projectId: string,
  preferences: Record<string, unknown> = {},
  revisionNote = "",
): Promise<VisualStyleVersion> {
  return send(`/projects/${encodeURIComponent(projectId)}/style/generate`, {
    preferences,
    revision_note: revisionNote,
  });
}

export function reviseVisualStyle(
  projectId: string,
  preferences: Record<string, unknown>,
  revisionNote: string,
): Promise<VisualStyleVersion> {
  return send(`/projects/${encodeURIComponent(projectId)}/style/revise`, {
    preferences,
    revision_note: revisionNote,
  });
}

export function approveVisualStyle(projectId: string, note: string): Promise<VisualStyleVersion> {
  return send(`/projects/${encodeURIComponent(projectId)}/style/approve`, { note });
}

export function planVisualProject(projectId: string): Promise<Record<string, unknown>> {
  return send(`/projects/${encodeURIComponent(projectId)}/plan`);
}

export function listVisualScenes(projectId: string): Promise<VisualSceneList> {
  return visualRequest(`/projects/${encodeURIComponent(projectId)}/scenes`);
}

export function planVisualScene(
  projectId: string,
  sceneId: string,
  methodOverride?: string,
): Promise<VisualAsset> {
  return send(
    `/scenes/${encodeURIComponent(sceneId)}/plan?visual_project_id=${encodeURIComponent(projectId)}`,
    { method_override: methodOverride ?? null, note: "" },
  );
}

export function listVisualAssets(
  projectId: string,
  options: { limit?: number; offset?: number; status?: string } = {},
): Promise<VisualAssetList> {
  const query = new URLSearchParams({ limit: String(options.limit ?? 100), offset: String(options.offset ?? 0) });
  if (options.status) query.set("status", options.status);
  return visualRequest(`/projects/${encodeURIComponent(projectId)}/assets?${query}`);
}

export function getVisualProviders(): Promise<VisualProvidersResponse> {
  return visualRequest("/providers");
}

export function getVisualProjectQuality(projectId: string): Promise<VisualProjectQuality> {
  return visualRequest(`/projects/${encodeURIComponent(projectId)}/quality`);
}

export function generateVisualImage(payload: VisualImageGenerationInput): Promise<VisualRenderJob> {
  return send("/assets/generate-image", payload);
}

export function searchVisualArchival(payload: {
  visual_project_id: string;
  scene_id: string;
  query: string;
  provider: "wikimedia_commons" | "smithsonian_open_access";
  limit: number;
}): Promise<VisualAsset[]> {
  return send("/assets/research-archival", payload);
}

export function generateVisualMap(payload: {
  visual_project_id: string;
  scene_id: string;
  title: string;
  subtitle?: string;
  source_reference: string;
  date_context: string;
  boundary_status: string;
  points: Array<{ longitude: number; latitude: number }>;
  width?: number;
  height?: number;
  frame_rate?: number;
  duration_seconds?: number;
}): Promise<VisualRenderJob> {
  return send("/maps/generate", payload);
}

export function generateDataVisualization(payload: {
  visual_project_id: string;
  scene_id: string;
  title: string;
  subtitle?: string;
  source_reference: string;
  date_context: string;
  values: Array<{ label: string; value: number }>;
  width?: number;
  height?: number;
  frame_rate?: number;
  duration_seconds?: number;
}): Promise<VisualRenderJob> {
  return send("/visualizations/generate", payload);
}

export function generateVisualAnimation2D(payload: {
  visual_project_id: string;
  scene_id: string;
  template: "timeline" | "diagram" | "title_card";
  title: string;
  subtitle?: string;
  source_reference?: string;
  events?: Array<{ label: string; date: string }>;
  width?: number;
  height?: number;
  frame_rate?: number;
  duration_seconds?: number;
}): Promise<VisualRenderJob> {
  return send("/animations/2d", payload);
}

export function generateVisualAnimation3D(payload: {
  visual_project_id: string;
  scene_id: string;
  preset: "blockout_city" | "artifact_turntable" | "terrain_flyover" | "camera_pan";
  title: string;
  source_reference: string;
  reconstruction_basis: string;
  uncertainty_notes: string;
  objects: Array<{
    kind: "cube" | "cylinder" | "sphere" | "plane";
    position: [number, number, number];
    scale: [number, number, number];
    color: [number, number, number, number];
  }>;
  width?: number;
  height?: number;
  frame_rate?: number;
  duration_seconds?: number;
}): Promise<VisualRenderJob> {
  return send("/animations/3d", payload);
}

export function listVisualRenderJobs(projectId?: string): Promise<VisualRenderJobList> {
  const query = projectId ? `?visual_project_id=${encodeURIComponent(projectId)}&limit=100` : "?limit=100";
  return visualRequest(`/render-jobs${query}`);
}

export function createVisualRenderJob(assetId: string): Promise<VisualRenderJob> {
  return send("/render-jobs", { asset_id: assetId, action: "render_preview" });
}

export function cancelVisualRenderJob(jobId: string): Promise<VisualRenderJob> {
  return send(`/render-jobs/${encodeURIComponent(jobId)}/cancel`);
}

export function retryVisualRenderJob(jobId: string): Promise<VisualRenderJob> {
  return send(`/render-jobs/${encodeURIComponent(jobId)}/retry`);
}

export function reviewVisualAssetRights(
  assetId: string,
  payload: VisualRightsReviewInput,
): Promise<VisualAsset> {
  return send(`/assets/${encodeURIComponent(assetId)}/rights-review`, payload);
}

export function reviewVisualAsset(
  assetId: string,
  action: "approve" | "reject" | "request_changes",
  note: string,
): Promise<VisualAsset> {
  return send(`/assets/${encodeURIComponent(assetId)}/review`, { action, note });
}

export function getVisualAssetQuality(assetId: string): Promise<Record<string, unknown>> {
  return visualRequest(`/assets/${encodeURIComponent(assetId)}/quality`);
}

export function approveVisualProject(projectId: string, note: string): Promise<VisualProject> {
  return send(`/projects/${encodeURIComponent(projectId)}/approve`, { note });
}

export function visualAssetFileUrl(assetId: string): string {
  return `/api/backend/api/v1/visual/assets/${encodeURIComponent(assetId)}/file`;
}

export type VisualAutopilotResult = {
  project_id: string;
  scene_count: number;
  render_jobs_queued: number;
  archival_stills_added: number;
  generated_images?: number;
  style_auto_approved: boolean;
  notes: string[];
};

export function runVisualAutopilot(projectId: string): Promise<VisualAutopilotResult> {
  return send(`/projects/${encodeURIComponent(projectId)}/autopilot`);
}

export function approveGeneratedVisuals(
  projectId: string,
  note = "",
): Promise<{ approved: number; skipped: { id: string; reason: string }[] }> {
  return send(`/projects/${encodeURIComponent(projectId)}/assets/approve-generated`, { note });
}
