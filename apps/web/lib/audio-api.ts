import type {
  AudioAsset,
  AudioCue,
  AudioJob,
  AudioNarration,
  AudioProject,
  AudioProjectList,
  AudioProjectSnapshot,
  AudioPronunciation,
  AudioQualityReview,
  AudioRightsRecord,
  AudioStatusResponse,
  AudioStyle,
  AudioTimelineEntry,
  AudioVoiceAudition,
  AudioVoiceCandidate,
  AudioVoiceProfile,
} from "@/lib/types";

import { ApiError } from "@/lib/api";

function makeKey(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

async function audioRequest<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/backend/api/v1/audio${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...(init?.method && init.method !== "GET" ? { "Idempotency-Key": makeKey() } : {}),
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiError("The dashboard could not reach its audio-production API.", 0, {});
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
      parsed.error?.message ?? detail ?? "The audio-production request could not be completed.",
      response.status,
      parsed,
    );
  }
  return payload as T;
}

function send<T>(path: string, body?: unknown): Promise<T> {
  return audioRequest<T>(path, {
    method: "POST",
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
}

export function getAudioStatus(): Promise<AudioStatusResponse> {
  return audioRequest("/status");
}

export function listAudioProjects(): Promise<AudioProjectList> {
  return audioRequest("/projects?limit=100");
}

export function createAudioProject(payload: {
  script_project_id: string;
  visual_project_id?: string;
  title?: string;
}): Promise<AudioProject> {
  return send("/projects", payload);
}

export function getAudioProject(projectId: string): Promise<AudioProjectSnapshot> {
  return audioRequest(`/projects/${encodeURIComponent(projectId)}`);
}

export function createAudioStyle(
  projectId: string,
  preferences: Record<string, unknown>,
  revisionNote = "",
): Promise<AudioStyle> {
  return send(`/projects/${encodeURIComponent(projectId)}/style`, {
    preferences,
    revision_note: revisionNote,
  });
}

export function approveAudioStyle(projectId: string, note: string): Promise<AudioStyle> {
  return send(`/projects/${encodeURIComponent(projectId)}/style/approve`, { approved: true, note });
}

export function listProviderVoices(
  providerName: string,
  language = "en",
): Promise<{ provider: string; voices: Array<Record<string, unknown>>; human_audition_required: boolean }> {
  return audioRequest(
    `/providers/${encodeURIComponent(providerName)}/voices?language=${encodeURIComponent(language)}`,
  );
}

export function addVoiceProfile(projectId: string, payload: AudioVoiceCandidate): Promise<AudioVoiceProfile> {
  return send(`/projects/${encodeURIComponent(projectId)}/voices`, payload);
}

export function requestVoiceAudition(
  projectId: string,
  payload: {
    provider: string;
    voice_id: string;
    language?: string;
    accent?: string;
    passage?: string;
    confirm_unknown_cost: boolean;
  },
): Promise<{ audition: AudioVoiceAudition; job: AudioJob }> {
  return send(`/projects/${encodeURIComponent(projectId)}/voices/auditions`, payload);
}

export function prepareNarration(projectId: string, narrationId: string): Promise<Record<string, unknown>> {
  return send(
    `/projects/${encodeURIComponent(projectId)}/narrations/${encodeURIComponent(narrationId)}/prepare`,
  );
}

export function suggestPronunciations(
  projectId: string,
  narrationId: string,
  language = "en",
): Promise<{ items: Array<Record<string, unknown>>; human_confirmation_required: boolean }> {
  return audioRequest(
    `/projects/${encodeURIComponent(projectId)}/narrations/${encodeURIComponent(narrationId)}/pronunciation-suggestions?language=${encodeURIComponent(language)}`,
  );
}

export function generateNarration(
  projectId: string,
  narrationId: string,
  payload: {
    voice_profile_id: string;
    instructions?: string;
    language?: string;
    force_regenerate?: boolean;
    confirm_unknown_cost: boolean;
  },
): Promise<AudioJob> {
  return send(
    `/projects/${encodeURIComponent(projectId)}/narrations/${encodeURIComponent(narrationId)}/generate`,
    payload,
  );
}

export function reviewNarration(
  projectId: string,
  narrationId: string,
  approved: boolean,
  note: string,
): Promise<AudioNarration> {
  return send(
    `/projects/${encodeURIComponent(projectId)}/narrations/${encodeURIComponent(narrationId)}/review`,
    { approved, note },
  );
}

export function listPronunciations(projectId: string): Promise<AudioPronunciation[]> {
  return audioRequest(`/projects/${encodeURIComponent(projectId)}/pronunciations`);
}

export function addPronunciation(
  projectId: string,
  payload: { term: string; pronunciation: string; phonetic_spelling?: string; ipa?: string; language?: string; notes?: string },
): Promise<AudioPronunciation> {
  return send(`/projects/${encodeURIComponent(projectId)}/pronunciations`, payload);
}

export function reviewPronunciation(
  projectId: string,
  pronunciationId: string,
  approved: boolean,
): Promise<AudioPronunciation> {
  return send(
    `/projects/${encodeURIComponent(projectId)}/pronunciations/${encodeURIComponent(pronunciationId)}/review`,
    { approved },
  );
}

export function planAudioCues(projectId: string): Promise<AudioCue[]> {
  return send(`/projects/${encodeURIComponent(projectId)}/cues/plan`);
}

export function createAudioCue(
  projectId: string,
  payload: {
    cue_type: "music" | "sound_effect" | "ambience" | "transition";
    description: string;
    scene_id?: string | null;
    prompt?: string;
    start_seconds?: number;
    duration_seconds?: number;
    provider?: string | null;
  },
): Promise<AudioCue> {
  return send(`/projects/${encodeURIComponent(projectId)}/cues`, payload);
}

export function updateAudioCue(
  projectId: string,
  cueId: string,
  payload: Record<string, unknown>,
): Promise<AudioCue> {
  return audioRequest(
    `/projects/${encodeURIComponent(projectId)}/cues/${encodeURIComponent(cueId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export function generateAudioCue(
  projectId: string,
  cueId: string,
  confirmUnknownCost: boolean,
): Promise<AudioJob> {
  return send(`/projects/${encodeURIComponent(projectId)}/cues/${encodeURIComponent(cueId)}/generate`, {
    confirm_unknown_cost: confirmUnknownCost,
  });
}

export function reviewAudioCue(
  projectId: string,
  cueId: string,
  approved: boolean,
  note: string,
): Promise<AudioCue> {
  return send(`/projects/${encodeURIComponent(projectId)}/cues/${encodeURIComponent(cueId)}/review`, {
    approved,
    note,
  });
}

export function getAudioTimeline(projectId: string): Promise<AudioTimelineEntry[]> {
  return audioRequest(`/projects/${encodeURIComponent(projectId)}/timeline`);
}

export function createRightsRecord(
  projectId: string,
  payload: {
    asset_type: string;
    use_type: string;
    rights_holder: string;
    license_name: string;
    evidence_reference: string;
    terms: Record<string, unknown>;
    source_url?: string | null;
    asset_id?: string | null;
    voice_profile_id?: string | null;
    verification_notes?: string;
  },
): Promise<AudioRightsRecord> {
  return send(`/projects/${encodeURIComponent(projectId)}/rights`, payload);
}

export function reviewRightsRecord(
  projectId: string,
  rightsRecordId: string,
  approved: boolean,
  note: string,
): Promise<AudioRightsRecord> {
  return send(
    `/projects/${encodeURIComponent(projectId)}/rights/${encodeURIComponent(rightsRecordId)}/review`,
    { approved, note },
  );
}

export function approveAssetRights(
  projectId: string,
  assetId: string,
  rightsRecordId: string,
): Promise<AudioAsset> {
  return send(
    `/projects/${encodeURIComponent(projectId)}/assets/${encodeURIComponent(assetId)}/rights`,
    { rights_record_id: rightsRecordId },
  );
}

export async function uploadAudioAsset(
  projectId: string,
  file: File,
  assetType = "narration",
): Promise<{ asset: AudioAsset }> {
  let response: Response;
  try {
    response = await fetch(
      `/api/backend/api/v1/audio/projects/${encodeURIComponent(projectId)}/assets`,
      {
        method: "POST",
        cache: "no-store",
        headers: {
          "X-Audio-Type": assetType,
          "X-Audio-Filename": file.name,
          "Content-Type": file.type || "application/octet-stream",
          "Idempotency-Key": makeKey(),
        },
        body: file,
      },
    );
  } catch {
    throw new ApiError("The dashboard could not reach its audio-production API.", 0, {});
  }
  const payload = (await response.json().catch(() => ({}))) as {
    asset?: AudioAsset;
    detail?: string | { message?: string };
  };
  if (!response.ok) {
    const detail = typeof payload.detail === "string" ? payload.detail : payload.detail?.message;
    throw new ApiError(detail ?? "The audio upload could not be completed.", response.status, payload);
  }
  return { asset: payload.asset as AudioAsset };
}

export function audioAssetFileUrl(assetId: string): string {
  return `/api/backend/api/v1/audio/assets/${encodeURIComponent(assetId)}/file`;
}

export function updateAudioMixSettings(
  projectId: string,
  payload: {
    sample_rate: 44100 | 48000 | 96000;
    bit_depth: 16 | 24;
    target_loudness_lufs: number;
    true_peak_dbtp: number;
    loudness_range_lu: number;
    mp3_bitrate: "96k" | "128k" | "192k" | "256k" | "320k";
  },
): Promise<AudioProject> {
  return audioRequest(`/projects/${encodeURIComponent(projectId)}/mix-settings`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function requestAudioMix(projectId: string): Promise<AudioJob> {
  return send(`/projects/${encodeURIComponent(projectId)}/mix`);
}

export function reviewAudioMaster(
  projectId: string,
  payload: { approved: boolean; note: string; required_checks?: Record<string, boolean> },
): Promise<AudioQualityReview> {
  return send(`/projects/${encodeURIComponent(projectId)}/review`, payload);
}

export function listAudioJobs(projectId: string): Promise<AudioJob[]> {
  return audioRequest(`/projects/${encodeURIComponent(projectId)}/jobs?limit=100`);
}

export function cancelAudioJob(projectId: string, jobId: string): Promise<{ id: string; status: string; cancel_requested: boolean }> {
  return send(
    `/projects/${encodeURIComponent(projectId)}/jobs/${encodeURIComponent(jobId)}/cancel`,
  );
}

export type AudioAutopilotResult = {
  project_id: string;
  narrator: string;
  voice_profile_id: string | null;
  narration_blocks: number;
  narration_jobs_queued: number;
  cue_jobs_queued: number;
  notes: string[];
};

export type AudioApproveAllResult = {
  approved_narrations: number;
  approved_cues: number;
  timeline: { narration_seconds: number; narration_entries: number; music_entries: number };
  mix_job_id: string | null;
  skipped: string[];
};

export type HouseVoiceState = {
  voice: {
    id: string;
    name: string;
    provider: string;
    cloned: boolean;
    clone_status: string;
    clone_error: string | null;
    sample_duration_seconds: number | null;
    has_sample: boolean;
    consent_attested_at: string | null;
    updated_at: string | null;
  } | null;
  cloning_available: boolean;
};

export type AudioVoiceLibrary = {
  saved: Array<{
    id: string;
    name: string;
    is_default: boolean;
    sample_duration_seconds: number | null;
    has_sample: boolean;
    created_at: string | null;
  }>;
  builtin: Array<{ id: string; name: string }>;
  clone_engine: string | null;
  cloning_available: boolean;
  builtin_available: boolean;
};

export function runAudioAutopilot(
  projectId: string,
  options: { voice?: string; newMusic?: boolean; note?: string } = {},
): Promise<AudioAutopilotResult> {
  const query = new URLSearchParams();
  if (options.voice) query.set("voice", options.voice);
  if (options.newMusic) query.set("new_music", "true");
  if (options.note) query.set("note", options.note.slice(0, 500));
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return send(`/projects/${encodeURIComponent(projectId)}/autopilot${suffix}`);
}

export function approveAllAudio(
  projectId: string,
  note = "",
  finalize = false,
): Promise<AudioApproveAllResult> {
  return send(`/projects/${encodeURIComponent(projectId)}/approve-all`, {
    note,
    mix: true,
    finalize,
  });
}

export function getVoiceLibrary(): Promise<AudioVoiceLibrary> {
  return audioRequest("/voices");
}

export function voicePreviewUrl(voice: string): string {
  return `/api/backend/api/v1/audio/voices/preview?voice=${encodeURIComponent(voice)}`;
}

export function setDefaultHouseVoice(voiceId: string): Promise<AudioVoiceLibrary> {
  return send(`/house-voice/${encodeURIComponent(voiceId)}/default`);
}

export function deleteHouseVoice(voiceId: string): Promise<AudioVoiceLibrary> {
  return audioRequest(`/house-voice/${encodeURIComponent(voiceId)}`, { method: "DELETE" });
}

export function getHouseVoice(): Promise<HouseVoiceState> {
  return audioRequest("/house-voice");
}

export function cloneHouseVoice(): Promise<HouseVoiceState> {
  return send("/house-voice/clone");
}

export const houseVoiceSampleUrl = "/api/backend/api/v1/audio/house-voice/sample";

async function postAudioBlob<T>(path: string, blob: Blob, headers: Record<string, string>): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/backend/api/v1/audio${path}`, {
      method: "POST",
      cache: "no-store",
      headers: {
        "Content-Type": blob.type || "audio/webm",
        "Idempotency-Key": makeKey(),
        ...headers,
      },
      body: blob,
    });
  } catch {
    throw new ApiError("The dashboard could not reach its audio-production API.", 0, {});
  }
  const payload = (await response.json().catch(() => ({}))) as T & {
    detail?: string | { message?: string };
    error?: { message?: string };
  };
  if (!response.ok) {
    const raw = payload.detail as unknown;
    const detail =
      typeof raw === "string"
        ? raw
        : Array.isArray(raw)
          ? raw.map((item) => String((item as { msg?: string }).msg ?? "")).filter(Boolean).join("; ")
          : ((raw as { message?: string } | undefined)?.message ?? payload.error?.message);
    throw new ApiError(
      detail || `The recording could not be saved (HTTP ${response.status}).`,
      response.status,
      payload,
    );
  }
  return payload;
}

function extensionFor(blob: Blob): string {
  if (blob.type.includes("ogg")) return "ogg";
  if (blob.type.includes("mp4") || blob.type.includes("aac")) return "m4a";
  if (blob.type.includes("wav")) return "wav";
  if (blob.type.includes("mpeg")) return "mp3";
  return "webm";
}

export function saveHouseVoice(
  blob: Blob,
  options: { name: string; consent: boolean; clone: boolean; filename?: string },
): Promise<HouseVoiceState> {
  return postAudioBlob("/house-voice", blob, {
    "X-Audio-Filename": options.filename ?? `voice-sample.${extensionFor(blob)}`,
    "X-Voice-Name": options.name,
    "X-Voice-Consent": String(options.consent),
    "X-Voice-Clone": String(options.clone),
  });
}

export function recordNarrationTake(
  projectId: string,
  blob: Blob,
  options: { narrationId?: string | null; enhance?: boolean; filename?: string } = {},
): Promise<{
  narration_id: string;
  asset_id: string;
  duration_seconds: number | null;
  enhancement: string;
  full_take: boolean;
  blocks_covered_by_full_take: number;
}> {
  const query = new URLSearchParams();
  if (options.narrationId) query.set("narration_id", options.narrationId);
  query.set("enhance", String(options.enhance ?? true));
  return postAudioBlob(
    `/projects/${encodeURIComponent(projectId)}/narrations/record?${query.toString()}`,
    blob,
    { "X-Audio-Filename": options.filename ?? `take.${extensionFor(blob)}` },
  );
}
