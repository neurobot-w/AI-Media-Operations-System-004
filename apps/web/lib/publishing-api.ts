import { ApiError } from "@/lib/api";

// ---------------------------------------------------------------------------
// Types mirroring /api/v1/publishing responses
// ---------------------------------------------------------------------------

export type PublishingPlatform = "youtube" | "instagram" | "tiktok";

export type PublicationState =
  | "DRAFT"
  | "READY_FOR_REVIEW"
  | "BLOCKED"
  | "APPROVED"
  | "SCHEDULED_IN_NEURO"
  | "UPLOAD_QUEUED"
  | "UPLOADING"
  | "UPLOADED_TO_PLATFORM"
  | "PLATFORM_PROCESSING"
  | "AWAITING_CREATOR_COMPLETION"
  | "SCHEDULED_BY_PLATFORM"
  | "PUBLISHED"
  | "FAILED"
  | "REJECTED"
  | "CANCELLED"
  | "REQUIRES_MANUAL_ACTION";

export interface Dashboard {
  states: Record<string, number>;
  accounts: Record<string, number>;
  package_count: number;
  recent: Publication[];
  queue_depth: number;
}

export interface ContentItem {
  source_type: "longform" | "short";
  source_project_id: string;
  source_clip_id: string | null;
  content_type: string;
  title: string;
  approved: boolean;
  media_key: string;
  duration_seconds: number | null;
}

export interface PublishingPackage {
  id: string;
  source_type: string;
  source_project_id: string;
  source_clip_id: string | null;
  content_type: string;
  title: string;
  description: string;
  media_key: string;
  status: string;
  compliance: Record<string, unknown> | null;
  rights: Record<string, unknown> | null;
  disclosures: Record<string, unknown> | null;
  platform_metadata: Record<string, Record<string, unknown>> | null;
  created_by: string | null;
  created_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
}

export interface Publication {
  id: string;
  package_id: string;
  account_id: string;
  platform: PublishingPlatform;
  content_type: string;
  state: PublicationState;
  privacy: string;
  scheduled_at: string | null;
  timezone: string;
  remote_id: string | null;
  remote_url: string | null;
  approval_required: boolean;
  approved_at: string | null;
  attempts: number;
  last_error_code: string | null;
  last_error: string | null;
  compliance_status: string;
  planning_notes: string[];
  platform_metadata: Record<string, unknown> | null;
  disclosures: Record<string, unknown> | null;
  available_at: string | null;
  updated_at: string | null;
}

export interface PublicationAttempt {
  attempt_no: number;
  state: string;
  operation: string;
  started_at: string | null;
  ended_at: string | null;
  remote_id: string | null;
  error_code: string | null;
  error_message: string | null;
  retryable: boolean;
}

/** Detail view replaces the numeric `attempts` counter with the audit list. */
export interface PublicationDetail extends Omit<Publication, "attempts"> {
  history: {
    from_state: string;
    to_state: string;
    reason: string;
    actor: string;
    at: string | null;
  }[];
  attempts: PublicationAttempt[];
}

export interface PublishingAccount {
  id: string;
  platform: PublishingPlatform;
  platform_account_id: string;
  display_name: string;
  account_type: string;
  granted_scopes: string[];
  missing_scopes: string[];
  token_status: string;
  token_expires_at: string | null;
  refresh_state: string;
  connected_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
  revocation_state: string;
  is_default: boolean;
  automation_enabled: boolean;
  publishing_eligible: boolean;
}

export interface PlatformProfile {
  platform: PublishingPlatform;
  content_types: string[];
  spec: Record<string, unknown>;
  last_verified: string | null;
  source_url: string;
}

export interface PlatformLimits {
  platform: PublishingPlatform;
  account_id: string;
  quota: Record<string, unknown>;
  published_last_24h: number;
  account_automation_max_per_day: number | null;
  source_url: string | null;
  last_verified: string | null;
}

export interface CalendarDay {
  timezone: string;
  start: string;
  end: string;
  items: (Publication & { scheduled_local: string | null })[];
}

export interface PublishingSettingsInfo {
  default_timezone: string;
  global_pause: boolean;
  automation_enabled: boolean;
  posting_frequency_per_day: number;
  max_publications_per_day: number;
  status_poll_seconds: number;
  worker_poll_seconds: number;
  worker_enabled: boolean;
  media_url_ttl_seconds: number;
}

export interface Notification {
  id: string;
  kind: string;
  severity: string;
  title: string;
  body: string;
  publication_id: string | null;
  account_id: string | null;
  read: boolean;
  created_at: string | null;
}

export interface PipelineResult {
  compliance?: { status: string; issues?: { code: string; severity: string; message: string }[] };
  metadata_issues?: { code: string; message: string }[];
  gate?: { passed: boolean; reason?: string };
  queued?: boolean;
  error?: string;
}

// ---------------------------------------------------------------------------
// Request plumbing (mirrors shorts-api: backend proxy + admin token injection)
// ---------------------------------------------------------------------------

function makeKey(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

async function publishingRequest<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/backend/api/v1/publishing${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...(init?.method && init.method !== "GET" ? { "Idempotency-Key": makeKey() } : {}),
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiError("The studio could not reach the publishing API.", 0, {});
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
        parsed.error?.message ?? parsed.detail ?? "The publishing request could not be completed.",
        response.status,
        parsed,
      );
    }
    return parsed.data as T;
  }
  if (!response.ok) {
    throw new ApiError("The publishing request could not be completed.", response.status, {});
  }
  return undefined as T;
}

function jsonInit(method: string, body?: unknown): RequestInit {
  return {
    method,
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  };
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

export const publishingApi = {
  dashboard: () => publishingRequest<Dashboard>("/dashboard"),

  listContent: () => publishingRequest<{ items: ContentItem[] }>("/content"),
  preparePackage: (input: { source_type: string; source_project_id: string; source_clip_id?: string | null }) =>
    publishingRequest<PublishingPackage>("/content/prepare", jsonInit("POST", input)),

  listPackages: () => publishingRequest<{ items: PublishingPackage[] }>("/packages"),
  getPackage: (id: string) =>
    publishingRequest<PublishingPackage & { publications: Publication[] }>(`/packages/${id}`),
  updateDisclosures: (
    id: string,
    body: {
      ai_content_decision?: string;
      paid_partnership?: boolean;
      commercial_confirmed?: boolean;
      made_for_kids?: boolean | null;
      notes?: string;
    },
  ) => publishingRequest<PublishingPackage>(`/packages/${id}/disclosures`, jsonInit("PATCH", body)),
  updateRights: (
    id: string,
    body: {
      status: string;
      required_attributions?: string[];
      attribution_included?: boolean;
      platform_restrictions?: Record<string, string>;
      sources?: Record<string, unknown>[];
    },
  ) => publishingRequest<PublishingPackage>(`/packages/${id}/rights`, jsonInit("PATCH", body)),
  updateMetadata: (id: string, platform: string, metadata: Record<string, unknown>) =>
    publishingRequest<{ package: PublishingPackage; issues: { code: string; message: string }[] }>(
      `/packages/${id}/metadata`,
      jsonInit("PATCH", { platform, metadata }),
    ),
  approvePackage: (id: string) =>
    publishingRequest<PublishingPackage>(`/packages/${id}/approve`, jsonInit("POST")),
  rejectPackage: (id: string) =>
    publishingRequest<PublishingPackage>(`/packages/${id}/reject`, jsonInit("POST")),
  planPackage: (
    id: string,
    body: {
      targets: { platform: string; account_id: string }[];
      strategy?: string;
    },
  ) =>
    publishingRequest<{ items: Publication[] }>(`/packages/${id}/plan`, jsonInit("POST", body)),

  listPublications: (params: { state?: string; platform?: string; limit?: number } = {}) => {
    const query = new URLSearchParams();
    if (params.state) query.set("state", params.state);
    if (params.platform) query.set("platform", params.platform);
    if (params.limit) query.set("limit", String(params.limit));
    const suffix = query.toString() ? `?${query.toString()}` : "";
    return publishingRequest<{ items: Publication[] }>(`/publications${suffix}`);
  },
  getPublication: (id: string) => publishingRequest<PublicationDetail>(`/publications/${id}`),
  approvePublication: (id: string) =>
    publishingRequest<Publication>(`/publications/${id}/approve`, jsonInit("POST")),
  schedulePublication: (id: string, scheduledLocal: string, timezone?: string) =>
    publishingRequest<Publication>(`/publications/${id}/schedule`, jsonInit("PUT", {
      scheduled_local: scheduledLocal,
      ...(timezone ? { timezone } : {}),
    })),
  publishPublication: (id: string) =>
    publishingRequest<{ publication: Publication; pipeline: PipelineResult }>(
      `/publications/${id}/publish`,
      jsonInit("POST"),
    ),
  cancelPublication: (id: string) =>
    publishingRequest<Publication>(`/publications/${id}/cancel`, jsonInit("POST")),
  retryPublication: (id: string) =>
    publishingRequest<Publication>(`/publications/${id}/retry`, jsonInit("POST")),

  calendar: (start: string, end: string, tz?: string) => {
    const query = new URLSearchParams({ start, end });
    if (tz) query.set("tz", tz);
    return publishingRequest<CalendarDay>(`/calendar?${query.toString()}`);
  },
  queue: () => publishingRequest<{ items: Publication[] }>("/queue"),
  history: (limit = 50) => publishingRequest<{ items: Publication[] }>(`/history?limit=${limit}`),

  platforms: () => publishingRequest<{ items: PlatformProfile[] }>("/platforms"),
  accountLimits: (accountId: string) =>
    publishingRequest<PlatformLimits>(`/platforms/limits/${accountId}`),

  listAccounts: () => publishingRequest<{ items: PublishingAccount[] }>("/accounts"),
  connect: (platform: string, pkce = false) =>
    publishingRequest<{ authorize_url: string; state: string; redirect_uri: string }>(
      "/accounts/connect",
      jsonInit("POST", { platform, pkce }),
    ),
  testAccount: (id: string) =>
    publishingRequest<{ ok: boolean; message: string; status?: string }>(
      `/accounts/${id}/test`,
      jsonInit("POST"),
    ),
  disconnectAccount: (id: string) =>
    publishingRequest<{ id: string; status: string }>(`/accounts/${id}/disconnect`, jsonInit("POST")),
  updateAccount: (
    id: string,
    body: {
      automation_enabled?: boolean;
      automation_mode?: string;
      automation_config?: Record<string, unknown>;
      is_default?: boolean;
    },
  ) => publishingRequest<PublishingAccount>(`/accounts/${id}`, jsonInit("PATCH", body)),

  getSettings: () => publishingRequest<PublishingSettingsInfo>("/settings"),
  updateSettings: (body: Partial<{
    default_timezone: string;
    global_pause: boolean;
    posting_frequency_per_day: number;
    automation_enabled: boolean;
  }>) => publishingRequest<PublishingSettingsInfo>("/settings", jsonInit("PATCH", body)),

  notifications: (limit = 50) =>
    publishingRequest<{ items: Notification[] }>(`/notifications?limit=${limit}`),
  markNotificationRead: (id: string) =>
    publishingRequest<Notification>(`/notifications/${id}/read`, jsonInit("POST")),
};

// ---------------------------------------------------------------------------
// Shared display helpers (no invented metrics — Phase 10 owns analytics)
// ---------------------------------------------------------------------------

export const STATE_LABELS: Record<string, string> = {
  DRAFT: "Draft",
  READY_FOR_REVIEW: "Awaiting review",
  BLOCKED: "Blocked",
  APPROVED: "Approved",
  SCHEDULED_IN_NEURO: "Scheduled in NEURO",
  UPLOAD_QUEUED: "Upload queued",
  UPLOADING: "Uploading",
  UPLOADED_TO_PLATFORM: "Uploaded",
  PLATFORM_PROCESSING: "Platform processing",
  AWAITING_CREATOR_COMPLETION: "Awaiting creator",
  SCHEDULED_BY_PLATFORM: "Scheduled on platform",
  PUBLISHED: "Published",
  FAILED: "Failed",
  REJECTED: "Rejected",
  CANCELLED: "Cancelled",
  REQUIRES_MANUAL_ACTION: "Manual action required",
};

/** Maps a publication state onto the existing status-pill tone classes. */
export function stateTone(state: string): "ok" | "warn" | "bad" | "neutral" {
  switch (state) {
    case "PUBLISHED":
      return "ok";
    case "FAILED":
    case "REQUIRES_MANUAL_ACTION":
    case "BLOCKED":
    case "REJECTED":
      return "bad";
    case "SCHEDULED_IN_NEURO":
    case "SCHEDULED_BY_PLATFORM":
    case "UPLOAD_QUEUED":
    case "UPLOADING":
    case "UPLOADED_TO_PLATFORM":
    case "PLATFORM_PROCESSING":
    case "AWAITING_CREATOR_COMPLETION":
    case "APPROVED":
      return "warn";
    case "CANCELLED":
      return "neutral";
    default:
      return "warn";
  }
}

// ---------------------------------------------------------------------------
// Postiz: posting and scheduling to every connected social channel
// ---------------------------------------------------------------------------

export interface PostizStatus {
  configured: boolean;
  connected: boolean;
  api_url: string;
  message: string | null;
}

export interface PostizChannel {
  id: string;
  name: string;
  platform: string;
  picture: string | null;
  profile: string | null;
  disabled: boolean;
  reconnect: boolean;
  needs_target: boolean;
}

export interface PostizPost {
  id: string;
  content: string;
  publish_date: string | null;
  state: string;
  url: string | null;
  error: string | null;
  channel: { id: string | null; name: string | null; platform: string | null; picture: string | null };
}

export interface PostizPostInput {
  source_type: "longform" | "short";
  source_project_id: string;
  source_clip_id: string | null;
  channel_ids: string[];
  caption: string;
  title: string;
  when: "now" | "schedule" | "draft";
  publish_at: string | null;
  made_with_ai: boolean;
}

export const postizApi = {
  status: () => publishingRequest<PostizStatus>("/postiz/status"),
  channels: () => publishingRequest<{ items: PostizChannel[] }>("/postiz/channels"),
  connect: (platform: string, redirectUrl: string) =>
    publishingRequest<{ url: string }>(
      "/postiz/connect",
      jsonInit("POST", { platform, redirect_url: redirectUrl }),
    ),
  posts: () => publishingRequest<{ items: PostizPost[] }>("/postiz/posts?days_back=7&days_ahead=60"),
  createPost: (input: PostizPostInput) =>
    publishingRequest<{ posts: { postId: string }[]; channels: string[]; when: string; publish_at: string }>(
      "/postiz/posts",
      jsonInit("POST", input),
    ),
  deletePost: (id: string) =>
    publishingRequest<{ deleted: string }>(`/postiz/posts/${encodeURIComponent(id)}`, { method: "DELETE" }),
};
