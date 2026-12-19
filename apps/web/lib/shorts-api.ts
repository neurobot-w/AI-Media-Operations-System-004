import { ApiError } from "@/lib/api";
import type {
  ShortsAdaptation,
  ShortsAsset,
  ShortsCandidate,
  ShortsCaption,
  ShortsPipelineResult,
  ShortsPlatformProfile,
  ShortsProject,
  ShortsQaReport,
  ShortsReadinessItem,
  ShortsRenderJob,
  ShortsRun,
  ShortsStory,
  ShortsStrategy,
} from "@/lib/types";

function makeKey(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

async function shortsRequest<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/backend/api/v1/shorts${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...(init?.method && init.method !== "GET" ? { "Idempotency-Key": makeKey() } : {}),
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiError("The dashboard could not reach its short-form API.", 0, {});
  }
  if (response.headers.get("content-type")?.includes("application/json")) {
    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      payload = {};
    }
    const parsed = (payload && typeof payload === "object" ? payload : {}) as {
      data?: T;
      error?: { message?: string; code?: string };
      detail?: string;
    };
    if (!response.ok || parsed.error) {
      throw new ApiError(
        parsed.error?.message ?? parsed.detail ?? "The short-form request could not be completed.",
        response.status,
        parsed,
      );
    }
    return parsed.data as T;
  }
  if (!response.ok) {
    throw new ApiError("The short-form request could not be completed.", response.status, {});
  }
  return response as unknown as T;
}

function send<T>(path: string, body?: unknown, method = "POST"): Promise<T> {
  return shortsRequest<T>(path, {
    method,
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
}

export function listShortsProjects(): Promise<ShortsProject[]> {
  return shortsRequest<ShortsProject[]>("/projects");
}

export function createShortsProject(input: {
  video_project_id: string;
  title?: string;
  target_platforms?: string[];
  duration_band_seconds?: number[];
  candidate_count?: number;
  caption_style?: string;
}): Promise<ShortsProject> {
  return send<ShortsProject>("/projects", input);
}

export function getShortsProject(id: string): Promise<ShortsProject & { readiness: ShortsReadinessItem[] }> {
  return shortsRequest<ShortsProject & { readiness: ShortsReadinessItem[] }>(`/projects/${id}`);
}

export function getShortsReadiness(id: string): Promise<ShortsReadinessItem[]> {
  return shortsRequest<ShortsReadinessItem[]>(`/projects/${id}/readiness`);
}

export function runDiscovery(id: string): Promise<{ run_id: string; candidates: { id: string; title: string }[] }> {
  return send<{ run_id: string; candidates: { id: string; title: string }[] }>(`/projects/${id}/discovery`);
}

export function listShortsCandidates(id: string): Promise<ShortsCandidate[]> {
  return shortsRequest<ShortsCandidate[]>(`/projects/${id}/candidates`);
}

export function updateShortsCandidate(
  id: string,
  patch: { status?: string; title?: string; hook_concept?: string },
): Promise<{ id: string; status: string; title: string }> {
  return send<{ id: string; status: string; title: string }>(`/candidates/${id}`, patch, "PATCH");
}

export function buildShortsStories(id: string): Promise<Record<string, unknown>> {
  return send<Record<string, unknown>>(`/projects/${id}/stories`);
}

export function getShortsStory(clipId: string): Promise<{ clip_id: string; story: ShortsStory | null }> {
  return shortsRequest<{ clip_id: string; story: ShortsStory | null }>(`/clips/${clipId}/story`);
}

export function updateShortsStory(
  clipId: string,
  content: Record<string, unknown>,
  changeSummary = "manual edit",
): Promise<{ clip_id: string; version: number }> {
  return send<{ clip_id: string; version: number }>(`/clips/${clipId}/story`, {
    content,
    change_summary: changeSummary,
  }, "PUT");
}

export function listShortsProfiles(): Promise<ShortsPlatformProfile[]> {
  return shortsRequest<ShortsPlatformProfile[]>("/platforms/profiles");
}

export function validateShortsPlatform(input: Record<string, unknown>): Promise<{ issues: unknown[] }> {
  return send<{ issues: unknown[] }>("/platforms/validate", input);
}

export function runShortsPlatforms(id: string): Promise<Record<string, ShortsStrategy>> {
  return send<Record<string, ShortsStrategy>>(`/projects/${id}/platforms`);
}

export function runShortsVertical(id: string): Promise<Record<string, ShortsAdaptation>> {
  return send<Record<string, ShortsAdaptation>>(`/projects/${id}/vertical`);
}

export function runShortsCaptions(id: string): Promise<Record<string, unknown>> {
  return send<Record<string, unknown>>(`/projects/${id}/captions`);
}

export function listShortsCaptions(clipId: string): Promise<ShortsCaption[]> {
  return shortsRequest<ShortsCaption[]>(`/clips/${clipId}/captions`);
}

export function enqueueShortsRender(
  id: string,
  input: { label?: string; mode?: string },
): Promise<{ job_id: string; status: string; label: string }> {
  return send<{ job_id: string; status: string; label: string }>(`/projects/${id}/renders`, input);
}

export function getShortsRender(jobId: string): Promise<ShortsRenderJob> {
  return shortsRequest<ShortsRenderJob>(`/renders/${jobId}`);
}

export function retryShortsRender(jobId: string): Promise<{ id: string; status: string }> {
  return send<{ id: string; status: string }>(`/renders/${jobId}/retry`);
}

export function cancelShortsRender(jobId: string): Promise<{ id: string; status: string }> {
  return send<{ id: string; status: string }>(`/renders/${jobId}/cancel`);
}

export function shortsRenderOutputUrl(jobId: string): string {
  return `/api/backend/api/v1/shorts/renders/${jobId}/output`;
}

export function getShortsQa(clipId: string): Promise<ShortsQaReport> {
  return shortsRequest<ShortsQaReport>(`/clips/${clipId}/qa`);
}

export function approveShortsClip(
  clipId: string,
  input: { action: "approve" | "reject" | "request_changes"; note?: string },
): Promise<{ clip_id: string; status: string; action: string }> {
  return send<{ clip_id: string; status: string; action: string }>(`/clips/${clipId}/approval`, {
    ...input,
    note: input.note ?? "",
    checks: {},
  });
}

export function setShortsRights(
  clipId: string,
  input: { action: string; note?: string },
): Promise<{ clip_id: string; rights_status: string }> {
  return send<{ clip_id: string; rights_status: string }>(`/clips/${clipId}/rights`, {
    ...input,
    note: input.note ?? "",
  });
}

export function startShortsPipeline(
  id: string,
  input: { mode?: string; actor?: string } = {},
): Promise<{ project_id: string; run_id: string; status: string }> {
  return send<{ project_id: string; run_id: string; status: string }>(`/projects/${id}/run`, {
    mode: input.mode ?? "clip",
    actor: input.actor ?? "studio",
  });
}

/** Start the pipeline and wait for it: it runs in the background on the server (a whole
 *  video takes minutes), so the run is polled until it finishes. */
export async function runShortsPipeline(
  id: string,
  input: { mode?: string; actor?: string; onProgress?: (run: ShortsRun) => void } = {},
): Promise<ShortsPipelineResult> {
  const started = await startShortsPipeline(id, input);
  for (;;) {
    await new Promise((resolve) => setTimeout(resolve, 3000));
    const run = await getShortsRun(started.run_id);
    input.onProgress?.(run);
    if (run.status === "completed" && run.result) return { project_id: id, ...run.result };
    if (run.status === "failed" || run.status === "cancelled" || run.status === "completed") {
      throw new Error(run.error?.message ?? `The clipping run ${run.status} without a clip.`);
    }
  }
}

export function getShortsRun(runId: string): Promise<ShortsRun> {
  return shortsRequest<ShortsRun>(`/runs/${runId}`);
}

export function listShortsAssets(clipId: string): Promise<ShortsAsset[]> {
  return shortsRequest<ShortsAsset[]>(`/clips/${clipId}/assets`);
}

export interface ShortsClip {
  id: string;
  candidate_id: string;
  title: string;
  status: string;
  duration_seconds: number;
  integrity_status: string;
  created_at: string;
}

export function listShortsClips(projectId: string): Promise<ShortsClip[]> {
  return shortsRequest<ShortsClip[]>(`/projects/${projectId}/clips`);
}

export interface ShortsCaptionStyle {
  key: string;
  label: string;
  about: string;
}

export function listShortsCaptionStyles(): Promise<ShortsCaptionStyle[]> {
  return shortsRequest<ShortsCaptionStyle[]>("/caption-styles");
}

export function setShortsCaptionStyle(projectId: string, captionStyle: string): Promise<ShortsProject> {
  return send<ShortsProject>(`/projects/${projectId}/caption-style`, { caption_style: captionStyle });
}
