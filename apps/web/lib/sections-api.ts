import { ApiError } from "@/lib/api";

// Types mirroring /api/v1/sections responses.

export interface Finding {
  code: string;
  severity: "fail" | "warn" | string;
  area: string;
  message: string;
  fix: string;
  /** A revision request that fixes this finding, when one exists. */
  repair?: { instruction: string; scope: string };
}

export type QaState = "PASS" | "WARNING" | "NEEDS_REPAIR" | "BLOCKED" | "HUMAN_REVIEW_REQUIRED";

export interface Direction {
  intent: string;
  treatment: string;
  reason: string;
  emphasis: number;
  camera: string;
  camera_easing: string;
  camera_reason: string;
  transition: string;
  transition_reason: string;
  layers: string[];
}

export interface SceneSpec {
  renderer: string;
  start_frame: number;
  end_frame: number;
  frames: number;
  camera: { move: string; easing: string; own: boolean; start: { zoom: number; cx: number; cy: number }; end: { zoom: number; cx: number; cy: number } };
  transition_in: { kind: string; frames: number; reason: string };
  audio_cues: { frame: number; sfx: string; event: string }[];
  layers: string[];
  text_on_screen: boolean;
}

export interface BriefSetting {
  value: unknown;
  basis: "OBSERVED" | "INFERRED" | "DEFAULT" | "EDITED" | string;
  source: string;
}

export interface FilmBrief {
  title: string;
  settings: Record<string, BriefSetting>;
  rules: string[];
  basis_counts: Record<string, number>;
  method: string;
}

export interface SectionRow {
  id: string;
  index: number;
  number: number;
  start_frame: number;
  end_frame: number;
  frames: number;
  start_seconds: number;
  end_seconds: number;
  status: string;
  stage: string;
  progress: number;
  current_version: number;
  approved_version: number | null;
  locked: boolean;
  is_last: boolean;
  continuity_stale: boolean;
  pending_instructions: string;
  attempt_count: number;
  max_attempts: number;
  next_attempt_at: string | null;
  worker: string | null;
  error_message: string | null;
}

export interface Shot {
  shot_id: string;
  number: number;
  kind: string;
  start_frame: number;
  end_frame: number;
  frames: number;
  start_seconds: number;
  end_seconds: number;
  script_context: Record<string, unknown>;
  narration: string;
  word_timing: string;
  visual_concept: string;
  asset_requirement: unknown;
  search_plan: unknown;
  assets: { asset_id: string; title: string; provider: string; licence_name?: string }[];
  composition: unknown;
  camera: unknown;
  motion_graphics: unknown;
  lighting: unknown;
  colour_grade: unknown;
  sound_effects: unknown;
  transition_in: string;
  transition_out: string;
  evidence: unknown;
  rights: unknown;
  three_d_requested?: unknown;
  direction?: Direction;
  scene_spec?: SceneSpec | null;
}

export interface SectionAsset {
  asset_id: string;
  segment?: number;
  media_kind: string;
  asset_type: string;
  provider: string;
  title: string;
  creator?: string;
  source_url: string;
  licence_name: string;
  licence_url?: string;
  attribution?: string;
  rights_status: string;
  commercial_use: string;
  verification_status: string;
  verification_notes?: string;
  selected: boolean;
  rejected_reason: string;
  storage_key?: string;
  sha256?: string;
  width?: number;
  height?: number;
  render?: Record<string, unknown>;
}

export interface SectionVersion {
  id: string;
  version: number;
  status: string;
  instructions: string;
  preview_key: string | null;
  stems: Record<string, string>;
  quality: {
    passed?: boolean;
    score?: number;
    fail_count?: number;
    warn_count?: number;
    findings?: Finding[];
    qa?: { state: QaState; because: string[] };
    creative?: {
      text_share: number;
      real_picture_share: number;
      distinct_treatments: number;
      most_used_treatment: { kind: string; share: number };
      camera_moves: Record<string, number>;
      transitions: Record<string, number>;
      plan_repairs: number;
    };
    plan_repairs?: { shot: number; problem: string; action: string }[];
    style?: { profile?: string; dimensions?: { dimension: string; status: string; note: string; fix: string }[]; note?: string } | null;
  };
  storyboard?: {
    shots: Shot[];
    directives?: { understood?: string[]; not_interpreted?: string };
    frames: number;
    fps: number;
    scene_plan?: { valid: boolean; problems: string[]; shots: number; schema: string };
    repairs?: { shot: number; problem: string; action: string }[];
  };
  assets?: SectionAsset[];
  audio_cues?: {
    music?: Record<string, unknown>[];
    sfx?: Record<string, unknown>[];
    sfx_not_placed?: Record<string, unknown>[];
    ambience?: Record<string, unknown>[];
    levels?: Record<string, unknown>;
    narration?: { voice?: Record<string, unknown> };
  };
  continuity?: Record<string, unknown>;
  continuity_in?: Record<string, unknown>;
}

export interface SectionDetail extends SectionRow {
  versions: SectionVersion[];
  current: SectionVersion | null;
}

export interface PackageThumbnail {
  name: string;
  format: "long" | "short" | string;
  text: string;
  width: number;
  height: number;
  key: string;
}

export interface ProductionPackage {
  created_at?: string;
  error?: string;
  rebuilding?: boolean;
  thumbnails?: PackageThumbnail[];
  captions?: {
    long?: { titles?: string[]; description?: string; tags?: string[]; hashtags?: string[]; sourcing_note?: string };
    shorts?: { captions?: string[] };
  };
  chapters?: { title: string; start_seconds: number }[];
  caption_files?: { srt: string; vtt: string; cues: number; timing: string };
  chosen?: { title?: string; thumbnail_long?: string; thumbnail_short?: string };
  handoff?: {
    video_project_id: string;
    short_form_project_id?: string;
    registered_at: string;
    subtitle_segments: number;
  };
  basis?: string;
}

export interface MaterialRanked {
  sentence: number;
  text: string;
  fits: boolean;
  looks_like: number | null;
  says_so: number;
  why: string;
}

export interface Material {
  id: string;
  added_in_section: number | null;
  filename: string;
  media_kind: "image" | "video" | string;
  key: string;
  size_bytes: number;
  width: number | null;
  height: number | null;
  duration_seconds: number | null;
  note: string;
  rights_statement: string;
  credit: string;
  status: "analysing" | "understanding" | "ready" | "failed" | "withdrawn" | string;
  understanding: {
    kind?: string;
    text_on_screen?: string;
    speech?: string;
    methods?: string[];
    missing?: string[];
  };
  placement: {
    decision?: "placed" | "not_placed";
    sentence?: number | null;
    sentence_text?: string;
    reason?: string;
    method?: string;
    section?: number | null;
    section_id?: string | null;
    next?: string;
    needs_rebuild?: boolean;
    ranked?: MaterialRanked[];
  };
  error_message: string | null;
  created_at: string | null;
}

export interface Production {
  package?: ProductionPackage;
  video_project_id?: string | null;
  handed_off?: boolean;
  id: string;
  title: string;
  status: string;
  section_seconds: number;
  section_frames: number;
  fps: number;
  estimated_sections: number;
  estimated_seconds: number;
  duration_seconds: number | null;
  sections_created: number;
  sections_approved: number;
  final_key: string | null;
  deliverable: boolean;
  error_message: string | null;
  voice?: { provider?: string; voice_id?: string; source?: string };
  style_profile?: { id: string; name: string; version: number } | null;
  story?: {
    genre?: string;
    genre_label?: string;
    hook?: string;
    arc?: string;
    outro?: string;
    removed?: { index: number | null; text: string; reason: string }[];
  };
  final_report?: {
    passed?: boolean;
    findings?: Finding[];
    measurements?: Record<string, unknown>;
    qa?: { state: QaState; because: string[] };
  };
  creative_brief?: {
    film_brief?: FilmBrief;
    film_subject?: { people?: string[]; organisations?: string[]; places?: string[]; era?: number | null; basis?: string };
    reference_basis?: string;
  };
  sections?: SectionRow[];
  events?: { action: string; section: number | null; version: number | null; note: string; actor: string; at: string }[];
}

export interface Comparison {
  a: { version: number; preview_key: string | null; instructions: string };
  b: { version: number; preview_key: string | null; instructions: string };
  changes: string[];
  assets_added: string[];
  assets_removed: string[];
}

export interface SectionDiagnostics {
  worker: { online: boolean; message: string; workers: { worker_id: string; last_seen_at: string | null }[] };
  queue: { waiting: number; working: number; awaiting_review: number; failed: number; waiting_for_worker: boolean };
  blender: { installed: boolean; version: string | null; templates: string[] };
  narration: {
    default: { provider: string; voice_id: string; source: string };
    engines: { provider: string; configured: boolean; voices: { voice_id: string; label: string }[] }[];
  };
  providers: { provider: string; status: string; note: string }[];
  storage: { free_bytes: number; total_bytes: number; low_space: boolean };
}

const BASE = "/api/backend/api/v1/sections";

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      ...init,
      cache: "no-store",
      headers: { ...(init?.body ? { "Content-Type": "application/json" } : {}), ...init?.headers },
    });
  } catch {
    throw new ApiError("The dashboard could not reach the production API.", 0, {});
  }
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
    throw new ApiError(payload.error?.message ?? detail ?? "The request could not be completed.", response.status, {});
  }
  return payload as T;
}

const post = <T,>(path: string, body: unknown = {}) => call<T>(path, { method: "POST", body: JSON.stringify(body) });

export function sectionFileUrl(key: string): string {
  return `${BASE}/files/${key.split("/").map(encodeURIComponent).join("/")}`;
}

export const sectionsApi = {
  diagnostics: () => call<SectionDiagnostics>("/diagnostics"),
  scripts: () => call<{ scripts: { version_id: string; title: string; version_number: number }[] }>("/scripts"),
  productions: () => call<{ productions: Production[] }>("/productions"),
  production: (id: string) => call<Production>(`/productions/${id}`),
  create: (body: {
    title: string;
    script_text?: string;
    script_version_id?: string;
    section_seconds: number;
    voice?: { provider: string; voice_id: string };
    creative_brief?: Record<string, unknown>;
    accept_unverified_script?: boolean;
  }) => post<Production>("/productions", body),
  section: (id: string) => call<SectionDetail>(`/sections/${id}`),
  compare: (id: string, a: number, b: number) => call<Comparison>(`/sections/${id}/compare?a=${a}&b=${b}`),
  approve: (id: string, acknowledge: boolean, note = "") =>
    post<SectionDetail>(`/sections/${id}/approve`, { note, acknowledge_failures: acknowledge }),
  revise: (id: string, instructions: string, overrides: Record<string, unknown> = {}) =>
    post<SectionDetail>(`/sections/${id}/revision`, { instructions, overrides }),
  retry: (id: string) => post<SectionDetail>(`/sections/${id}/retry`),
  cancel: (id: string) => post<SectionDetail>(`/sections/${id}/cancel`),
  approveFinal: (id: string, acknowledge: boolean) =>
    post<Production>(`/productions/${id}/approve-final`, { note: "", acknowledge_failures: acknowledge }),
  assemble: (id: string) => post<Production>(`/productions/${id}/assemble`),
  cleanup: (id: string) => post<{ versions_removed: number; bytes_freed: number }>(`/productions/${id}/cleanup`),
  rebuildPackage: (id: string) => post<Production>(`/productions/${id}/package`),
  choosePackage: (id: string, choice: { title?: string; thumbnail_long?: string; thumbnail_short?: string }) =>
    post<Production>(`/productions/${id}/package/choice`, choice),
  materials: (id: string) => call<Material[]>(`/productions/${id}/materials`),
  // The file is the request body; what you say about it travels in headers.
  addMaterial: (
    id: string,
    file: File,
    about: { note: string; rights: string; credit: string; section?: number },
  ) =>
    call<Material>(`/productions/${id}/materials`, {
      method: "POST",
      body: file,
      headers: {
        "Content-Type": file.type || "application/octet-stream",
        "X-Material-Filename": encodeURIComponent(file.name),
        "X-Material-Note": encodeURIComponent(about.note),
        "X-Material-Rights": encodeURIComponent(about.rights),
        "X-Material-Credit": encodeURIComponent(about.credit),
        ...(about.section ? { "X-Material-Section": String(about.section) } : {}),
      },
    }),
  deleteMaterial: (id: string) => call<{ id: string; status: string }>(`/materials/${id}`, { method: "DELETE" }),
  audition: (voice: { provider: string; voice_id: string }) =>
    post<{ id: string; status: string; key?: string; error?: string }>("/voices/audition", { voice }),
  auditionStatus: (id: string) => call<{ id: string; status: string; key?: string; error?: string }>(`/voices/audition/${id}`),
};
