import type {
  VideoAnalysisResult,
  VideoApproval,
  VideoApprovalList,
  VideoClipMutationResult,
  VideoPackage,
  VideoPackageList,
  VideoProfile,
  VideoProject,
  VideoProjectList,
  VideoQualityState,
  VideoReadiness,
  VideoRenderDetail,
  VideoRenderEnqueueResult,
  VideoRenderList,
  VideoScene,
  VideoSnapshot,
  VideoStatusResponse,
  VideoSubtitleExport,
  VideoSubtitleGenerateResult,
  VideoSubtitleSegment,
  VideoSubtitlesState,
  VideoTimelineDocument,
  VideoTimelineSaveResult,
  VideoTimelineState,
  VideoVersionList,
} from "@/lib/types";

import { ApiError } from "@/lib/api";

function makeKey(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

async function videoRequest<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/backend/api/v1/video${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...(init?.method && init.method !== "GET" ? { "Idempotency-Key": makeKey() } : {}),
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiError("The dashboard could not reach its video-editing API.", 0, {});
  }
  if (response.headers.get("content-type")?.includes("application/json")) {
    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      payload = {};
    }
    if (!response.ok) {
      const parsed = (payload && typeof payload === "object" ? payload : {}) as {
        detail?: string | { message?: string; code?: string };
        error?: { message?: string; code?: string };
      };
      const detail = typeof parsed.detail === "string" ? parsed.detail : parsed.detail?.message;
      throw new ApiError(
        parsed.error?.message ?? detail ?? "The video-editing request could not be completed.",
        response.status,
        parsed,
      );
    }
    return payload as T;
  }
  if (!response.ok) {
    throw new ApiError("The video-editing request could not be completed.", response.status, {});
  }
  return response as unknown as T;
}

function send<T>(path: string, body?: unknown): Promise<T> {
  return videoRequest<T>(path, {
    method: "POST",
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
}

export function getVideoStatus(): Promise<VideoStatusResponse> {
  return videoRequest("/status");
}

export function listVideoProjects(): Promise<VideoProjectList> {
  return videoRequest("/projects?limit=100");
}

export function createVideoProject(payload: {
  title: string;
  script_id: string;
  visual_project_id?: string | null;
  audio_project_id?: string | null;
  target_duration_seconds?: number | null;
}): Promise<VideoProject> {
  return send<VideoProject>("/projects", payload);
}

export function getVideoProject(projectId: string): Promise<VideoProject> {
  return videoRequest(`/projects/${projectId}`);
}

export function getVideoSnapshot(projectId: string): Promise<VideoSnapshot> {
  return videoRequest(`/projects/${projectId}/snapshot`);
}

export function getVideoReadiness(projectId: string): Promise<VideoReadiness> {
  return videoRequest(`/projects/${projectId}/readiness`);
}

export function getVideoTimeline(projectId: string): Promise<VideoTimelineState> {
  return videoRequest(`/projects/${projectId}/timeline`);
}

export function saveVideoTimeline(
  projectId: string,
  document: VideoTimelineDocument,
  note = "",
): Promise<VideoTimelineSaveResult> {
  return videoRequest<VideoTimelineSaveResult>(`/projects/${projectId}/timeline`, {
    method: "PUT",
    body: JSON.stringify({ document, note }),
  });
}

export function listVideoVersions(projectId: string): Promise<VideoVersionList> {
  return videoRequest(`/projects/${projectId}/timeline/versions`);
}

export function restoreVideoVersion(
  projectId: string,
  versionId: string,
): Promise<VideoTimelineSaveResult> {
  return send<VideoTimelineSaveResult>(
    `/projects/${projectId}/timeline/versions/${versionId}/restore`,
  );
}

export function listVideoScenes(projectId: string): Promise<{ items: VideoScene[]; total: number }> {
  return videoRequest(`/projects/${projectId}/scenes`);
}

export function listVideoClips(
  projectId: string,
): Promise<{ items: VideoClipMutationResult["clip"][]; total: number; version: unknown }> {
  return videoRequest(`/projects/${projectId}/clips`);
}

export function addVideoClip(
  projectId: string,
  payload: {
    track_key: string;
    track_kind: string;
    track_label?: string;
    clip: Partial<VideoClipMutationResult["clip"]> & { id?: string };
  },
): Promise<VideoClipMutationResult> {
  return send<VideoClipMutationResult>(`/projects/${projectId}/clips`, payload);
}

export function patchVideoClip(
  projectId: string,
  clipId: string,
  clip: Record<string, unknown>,
): Promise<VideoClipMutationResult> {
  return videoRequest<VideoClipMutationResult>(`/projects/${projectId}/clips/${clipId}`, {
    method: "PATCH",
    body: JSON.stringify({ clip }),
  });
}

export function deleteVideoClip(projectId: string, clipId: string): Promise<VideoClipMutationResult> {
  return videoRequest<VideoClipMutationResult>(`/projects/${projectId}/clips/${clipId}`, {
    method: "DELETE",
  });
}

export function getVideoSubtitles(projectId: string): Promise<VideoSubtitlesState> {
  return videoRequest(`/projects/${projectId}/subtitles`);
}

export function generateVideoSubtitles(projectId: string): Promise<VideoSubtitleGenerateResult> {
  return send<VideoSubtitleGenerateResult>(`/projects/${projectId}/subtitles/generate`);
}

export function patchVideoSubtitleSegment(
  projectId: string,
  segmentId: string,
  segment: Partial<VideoSubtitleSegment>,
): Promise<{ segment: VideoSubtitleSegment; version: unknown }> {
  return videoRequest(`/projects/${projectId}/subtitles/segments/${segmentId}`, {
    method: "PATCH",
    body: JSON.stringify({ segment }),
  });
}

export function exportVideoSubtitles(projectId: string): Promise<VideoSubtitleExport> {
  return videoRequest(`/projects/${projectId}/subtitles/export`);
}

export function listVideoProfiles(): Promise<VideoProfile[]> {
  return videoRequest("/profiles");
}

export function listVideoRenders(projectId: string): Promise<VideoRenderList> {
  return videoRequest(`/projects/${projectId}/renders`);
}

export function enqueueVideoRender(
  projectId: string,
  payload: { scope: string; profile_key?: string; frame_range?: [number, number] },
): Promise<VideoRenderEnqueueResult> {
  return send<VideoRenderEnqueueResult>(`/projects/${projectId}/renders`, payload);
}

export function getVideoRender(projectId: string, jobId: string): Promise<VideoRenderDetail> {
  return videoRequest(`/projects/${projectId}/renders/${jobId}`);
}

export function cancelVideoRender(projectId: string, jobId: string): Promise<{ job: unknown }> {
  return send(`/projects/${projectId}/renders/${jobId}/cancel`);
}

export function retryVideoRender(projectId: string, jobId: string): Promise<VideoRenderEnqueueResult> {
  return send<VideoRenderEnqueueResult>(`/projects/${projectId}/renders/${jobId}/retry`);
}

export function getVideoQuality(projectId: string): Promise<VideoQualityState> {
  return videoRequest(`/projects/${projectId}/quality`);
}

export function createVideoFinding(
  projectId: string,
  payload: {
    severity: string;
    category: string;
    code?: string;
    message: string;
    start_frame?: number | null;
    end_frame?: number | null;
  },
): Promise<{ finding: unknown }> {
  return send(`/projects/${projectId}/quality/findings`, payload);
}

export function updateVideoFinding(
  projectId: string,
  findingId: string,
  payload: { status: string; resolution_note?: string },
): Promise<{ finding: unknown }> {
  return videoRequest(`/projects/${projectId}/quality/findings/${findingId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function listVideoPackages(projectId: string): Promise<VideoPackageList> {
  return videoRequest(`/projects/${projectId}/deliverables`);
}

export function createVideoPackage(
  projectId: string,
  renderJobId?: string,
): Promise<{ package: VideoPackage }> {
  return send(`/projects/${projectId}/deliverables`, {
    ...(renderJobId ? { render_job_id: renderJobId } : {}),
  });
}

export function videoPackageFileUrl(projectId: string, packageId: string, filename: string): string {
  return `/api/backend/api/v1/video/projects/${projectId}/deliverables/${packageId}/files/${encodeURIComponent(filename)}`;
}

export function listVideoApprovals(projectId: string): Promise<VideoApprovalList> {
  return videoRequest(`/projects/${projectId}/approvals`);
}

export function createVideoApproval(
  projectId: string,
  payload: { decision: string; note: string },
): Promise<{ approval: VideoApproval; project_status: string }> {
  return send(`/projects/${projectId}/approvals`, payload);
}

export function runVideoAnalysis(projectId: string): Promise<VideoAnalysisResult> {
  return send<VideoAnalysisResult>(`/projects/${projectId}/analysis`);
}

export function getVideoProjectPreviewUrl(projectId: string): string {
  return `/api/backend/api/v1/video/projects/${projectId}/preview`;
}

export type VideoAutopilotResult = {
  project_id: string;
  version_id: string;
  scene_clips: number;
  duration_seconds: number;
  audio_source: "programme_mix" | "approved_takes" | "none";
  scenes_without_visuals: string[];
  renderable: boolean;
  chapter_dissolves?: number;
  subtitle_segments?: number;
  render_scope?: "final" | "preview" | null;
  render_job_id?: string;
  notes?: string[];
};

export function runVideoAutopilot(projectId: string): Promise<VideoAutopilotResult> {
  return send(`/projects/${encodeURIComponent(projectId)}/autopilot?produce=true`);
}

// Thumbnails and upload captions offered after the final render.

export interface VideoPresentationThumbnail {
  name: string;
  format: "long" | "short";
  text: string;
  width: number;
  height: number;
}

export interface VideoPresentation {
  render_job_id?: string;
  created_at?: string;
  thumbnails?: VideoPresentationThumbnail[];
  captions?: {
    long: {
      titles: string[];
      description: string;
      hashtags: string[];
      tags?: string[];
      search_queries?: string[];
      description_issues?: string[];
    };
    shorts: {
      captions: string[];
      items?: { caption: string; first_line: string; on_screen_text: string; loop_line: string; issues: string[] }[];
    };
  };
  chosen?: Partial<Record<"long_thumbnail" | "short_thumbnail" | "title" | "short_caption", string>>;
}

export function getVideoPresentation(projectId: string): Promise<VideoPresentation> {
  return videoRequest<VideoPresentation>(`/projects/${projectId}/presentation`);
}

export function buildVideoPresentation(projectId: string): Promise<VideoPresentation> {
  return videoRequest<VideoPresentation>(`/projects/${projectId}/presentation`, { method: "POST" });
}

export function chooseVideoPresentation(
  projectId: string,
  choice: Partial<Record<"long_thumbnail" | "short_thumbnail" | "title" | "short_caption", string>>,
): Promise<VideoPresentation> {
  return videoRequest<VideoPresentation>(`/projects/${projectId}/presentation/choice`, {
    method: "POST",
    body: JSON.stringify(choice),
  });
}

export function videoPresentationFileUrl(
  projectId: string,
  name: string,
  stamp = "",
  download = false,
): string {
  const params = new URLSearchParams();
  if (stamp) params.set("v", stamp);
  if (download) params.set("download", "1");
  const query = params.size ? `?${params.toString()}` : "";
  return `/api/backend/api/v1/video/projects/${projectId}/presentation/${encodeURIComponent(name)}${query}`;
}
