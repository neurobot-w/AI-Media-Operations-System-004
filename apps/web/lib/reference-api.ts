import { ApiError } from "@/lib/api";

// Types mirroring /api/v1/reference responses.

export interface ReferenceVideo {
  id: string;
  title: string;
  source_url: string | null;
  input_kind: string;
  sha256: string;
  size_bytes: number;
  probe: {
    duration_seconds?: number;
    video?: { width?: number; height?: number; fps?: number; codec?: string };
    audio?: { codec?: string; sample_rate?: number; channels?: number } | null;
  };
  url_offset_seconds: number;
  created_at: string | null;
}

export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export interface AnalysisJob {
  id: string;
  reference_video_id: string;
  status: JobStatus;
  /** analysis_queued | analysis_running | completed | analysis_failed | cancelled | retry_pending */
  state: string;
  locked_by: string | null;
  next_attempt_at: string | null;
  stage: string;
  progress: number;
  start_seconds: number;
  end_seconds: number | null;
  summary: Record<string, unknown> & { profile_id?: string; frames_decoded?: number; shots?: number };
  attempt_count: number;
  max_attempts: number;
  cancel_requested: boolean;
  error_category: string | null;
  error_message: string | null;
  created_at: string | null;
  completed_at: string | null;
}

export interface Shot {
  shot_id: string;
  start: number;
  end: number;
  duration: number;
  frames: number;
  transition_in: string;
  ground: string;
  framing: string;
  detail: string;
  camera: string;
  caption_share: number;
  monochrome_share: number;
}

export interface TextEvent {
  id: string;
  text: string;
  text_status: string;
  start: number;
  end: number;
  category: string;
  horizontal: string;
  vertical: string;
  confidence: number;
}

export interface Artifacts {
  files: string[];
  contact_sheets: string[];
  manifest: Record<string, unknown> & { limitations?: string[]; frames_decoded?: number; input_kind?: string };
}

export interface StyleProfileSummary {
  id: string;
  name: string;
  version: number;
  status: "draft" | "approved" | "archived";
  is_default: boolean;
  parent_id: string | null;
  analysis_job_id: string | null;
  notes: string;
  approved_at: string | null;
  created_at: string | null;
  profile?: Record<string, unknown>;
}

export interface ProfileComparison {
  a: StyleProfileSummary;
  b: StyleProfileSummary;
  changed: { path: string; a: unknown; b: unknown }[];
  style_distance: {
    overall: number | null;
    dimensions: { dimension: string; score: number | null; target: unknown; observed: unknown; advice?: string }[];
  } | null;
}

export interface ProjectAssignment {
  visual_project_id: string;
  assigned: StyleProfileSummary | null;
  overrides: Record<string, unknown>;
  effective: string;
}

export interface ReferenceDiagnostics {
  worker: {
    online: boolean;
    enabled_in_api: boolean;
    last_heartbeat: string | null;
    workers: { worker_id: string; online: boolean; last_heartbeat: string | null; current_job_id: string | null }[];
    message: string;
  };
  queue: { queued: number; running: number; failed: number; waiting_for_worker: boolean; current: AnalysisJob | null };
  last_success: AnalysisJob | null;
  last_failure: AnalysisJob | null;
  storage: { kind: string; root: string; writable: boolean; free_bytes: number; total_bytes: number; low_space: boolean };
  tools: Record<string, { available: boolean; version?: string; engine?: string }>;
  stages: { key: string; label: string; weight: number }[];
}

const BASE = "/api/backend/api/v1/reference";

function makeKey(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

async function parse<T>(response: Response, fallback: string): Promise<T> {
  if (response.status === 204) return undefined as T;
  const payload = (await response.json().catch(() => ({}))) as {
    detail?: string | { message?: string } | { msg?: string }[];
    error?: { message?: string };
  };
  if (!response.ok) {
    const detail =
      typeof payload.detail === "string"
        ? payload.detail
        : Array.isArray(payload.detail)
          ? payload.detail[0]?.msg
          : payload.detail?.message;
    throw new ApiError(payload.error?.message ?? detail ?? fallback, response.status, {});
  }
  return payload as T;
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...(init?.method && init.method !== "GET" ? { "Idempotency-Key": makeKey() } : {}),
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiError("The dashboard could not reach the reference API.", 0, {});
  }
  return parse<T>(response, "The reference request could not be completed.");
}

export function referenceFileUrl(jobId: string, name: string): string {
  return `${BASE}/analyses/${encodeURIComponent(jobId)}/files/${name.split("/").map(encodeURIComponent).join("/")}`;
}

export const referenceApi = {
  /** Upload with real byte progress (fetch cannot report it), finalised once by its idempotency key. */
  upload(
    file: File,
    meta: { title: string; sourceUrl: string; urlOffset: number },
    onProgress?: (fraction: number) => void,
  ): Promise<ReferenceVideo> {
    return new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      request.open("POST", `${BASE}/videos`);
      request.setRequestHeader("Content-Type", file.type || "video/mp4");
      request.setRequestHeader("X-Reference-Filename", encodeURIComponent(file.name));
      request.setRequestHeader("X-Reference-Title", encodeURIComponent(meta.title || file.name));
      if (meta.sourceUrl) request.setRequestHeader("X-Reference-Source-Url", meta.sourceUrl);
      request.setRequestHeader("X-Reference-Url-Offset", String(meta.urlOffset || 0));
      request.setRequestHeader("Idempotency-Key", makeKey());
      request.upload.onprogress = (event) => {
        if (event.lengthComputable && onProgress) onProgress(event.loaded / event.total);
      };
      request.onerror = () => reject(new ApiError("The upload did not reach the reference API.", 0, {}));
      request.onload = () => {
        let payload: { detail?: string | { message?: string }; error?: { message?: string } } = {};
        try {
          payload = JSON.parse(request.responseText || "{}");
        } catch {
          payload = {};
        }
        if (request.status >= 200 && request.status < 300) {
          resolve(payload as unknown as ReferenceVideo);
          return;
        }
        const detail = typeof payload.detail === "string" ? payload.detail : payload.detail?.message;
        reject(new ApiError(payload.error?.message ?? detail ?? "The reference upload failed.", request.status, {}));
      };
      request.send(file);
    });
  },
  diagnostics: () => call<ReferenceDiagnostics>("/diagnostics"),
  buildBible: (profileIds: string[], name: string) =>
    call<StyleProfileSummary>("/style-bible", { method: "POST", body: JSON.stringify({ profile_ids: profileIds, name }) }),
  bible: (id: string) => call<{ markdown: string }>(`/profiles/${encodeURIComponent(id)}/bible`),
  videos: () => call<{ items: ReferenceVideo[] }>("/videos"),
  analyse: (videoId: string, body: { start_seconds: number; end_seconds: number | null; ocr: boolean; transcript: boolean }) =>
    call<AnalysisJob>(`/videos/${encodeURIComponent(videoId)}/analyses`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  jobs: () => call<{ items: AnalysisJob[] }>("/analyses"),
  cancel: (jobId: string) => call<AnalysisJob>(`/analyses/${encodeURIComponent(jobId)}/cancel`, { method: "POST" }),
  retry: (jobId: string) => call<AnalysisJob>(`/analyses/${encodeURIComponent(jobId)}/retry`, { method: "POST" }),
  artifacts: (jobId: string) => call<Artifacts>(`/analyses/${encodeURIComponent(jobId)}/artifacts`),
  shots: (jobId: string) => call<{ items: Shot[] }>(`/analyses/${encodeURIComponent(jobId)}/shots`),
  text: (jobId: string) =>
    call<{ items: TextEvent[]; total: number }>(`/analyses/${encodeURIComponent(jobId)}/text?limit=200`),
  profiles: () => call<{ items: StyleProfileSummary[] }>("/profiles"),
  profile: (id: string) => call<StyleProfileSummary>(`/profiles/${encodeURIComponent(id)}`),
  seedBundled: () => call<{ created: StyleProfileSummary[] }>("/profiles/bundled", { method: "POST" }),
  revise: (id: string, changes: Record<string, unknown>, notes: string) =>
    call<StyleProfileSummary>(`/profiles/${encodeURIComponent(id)}/revisions`, {
      method: "POST",
      body: JSON.stringify({ changes, notes }),
    }),
  approve: (id: string) => call<StyleProfileSummary>(`/profiles/${encodeURIComponent(id)}/approve`, { method: "POST" }),
  makeDefault: (id: string) =>
    call<StyleProfileSummary>(`/profiles/${encodeURIComponent(id)}/default`, { method: "POST" }),
  compare: (a: string, b: string) =>
    call<ProfileComparison>(`/profiles/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`),
  assignment: (projectId: string) => call<ProjectAssignment>(`/projects/${encodeURIComponent(projectId)}/profile`),
  assign: (projectId: string, styleProfileId: string | null, overrides: Record<string, unknown>) =>
    call<unknown>(`/projects/${encodeURIComponent(projectId)}/profile`, {
      method: "PUT",
      body: JSON.stringify({ style_profile_id: styleProfileId, overrides }),
    }),
};
