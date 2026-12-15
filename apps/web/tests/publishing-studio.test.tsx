import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import IntelligenceConsole from "@/components/intelligence-console";
import PublishingStudio from "@/components/publishing-studio";
import type {
  ContentItem,
  Dashboard,
  PlatformProfile,
  PublishingAccount,
  PublishingPackage,
  PublishingSettingsInfo,
  Publication,
} from "@/lib/publishing-api";

function response(data: unknown, status = 200): Response {
  return new Response(JSON.stringify({ data }), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const dashboard: Dashboard = {
  states: { PUBLISHED: 1, UPLOAD_QUEUED: 2, SCHEDULED_IN_NEURO: 1 },
  accounts: { youtube: 1 },
  package_count: 3,
  recent: [
    {
      id: "pub-01",
      package_id: "pkg-01",
      account_id: "acc-01",
      platform: "youtube",
      content_type: "documentary",
      state: "PUBLISHED",
      privacy: "public",
      scheduled_at: null,
      timezone: "Africa/Nairobi",
      remote_id: "yt-123",
      remote_url: "https://www.youtube.com/watch?v=yt-123",
      approval_required: true,
      approved_at: "2026-12-10T10:00:00Z",
      attempts: 1,
      last_error_code: null,
      last_error: null,
      compliance_status: "approved",
      planning_notes: ["strategy=single_publication"],
      platform_metadata: {},
      disclosures: {},
      available_at: null,
      updated_at: "2026-12-10T12:00:00Z",
    },
  ],
  queue_depth: 3,
};

const account: PublishingAccount = {
  id: "acc-01",
  platform: "youtube",
  platform_account_id: "channel-01",
  display_name: "Documentary Channel",
  account_type: "channel",
  granted_scopes: ["https://www.googleapis.com/auth/youtube.upload"],
  missing_scopes: [],
  token_status: "authenticated",
  token_expires_at: "2026-12-11T10:00:00Z",
  refresh_state: "refreshable",
  connected_at: "2026-12-10T09:00:00Z",
  last_success_at: null,
  last_error: null,
  revocation_state: "active",
  is_default: true,
  automation_enabled: false,
  publishing_eligible: true,
};

const profile: PlatformProfile = {
  platform: "youtube",
  content_types: ["documentary", "short"],
  spec: {
    limits: { title_max_chars: 100, description_max_bytes: 5000 },
    disclosure_field: "status.containsSyntheticMedia",
  },
  last_verified: "2026-12-10T00:00:00Z",
  source_url: "https://developers.google.com/youtube/v3/docs/videos/insert",
};

const contentItem: ContentItem = {
  source_type: "longform",
  source_project_id: "video-project-01",
  source_clip_id: null,
  content_type: "documentary",
  title: "Approved documentary",
  approved: true,
  media_key: "final/master.mp4",
  duration_seconds: 12,
};

const pkg: PublishingPackage = {
  id: "pkg-01",
  source_type: "longform",
  source_project_id: "video-project-01",
  source_clip_id: null,
  content_type: "documentary",
  title: "Approved documentary",
  description: "A documentary.",
  media_key: "final/master.mp4",
  status: "draft",
  compliance: {},
  rights: { status: "owned" },
  disclosures: { ai_content_decision: "unresolved", made_for_kids: null },
  platform_metadata: { youtube: { title: "Approved documentary", privacy: "private" } },
  created_by: "tester",
  created_at: "2026-12-10T10:00:00Z",
  approved_by: null,
  approved_at: null,
};

const draftPublication: Publication = {
  id: "pub-02",
  package_id: "pkg-01",
  account_id: "acc-01",
  platform: "youtube",
  content_type: "documentary",
  state: "APPROVED",
  privacy: "private",
  scheduled_at: null,
  timezone: "Africa/Nairobi",
  remote_id: null,
  remote_url: null,
  approval_required: true,
  approved_at: "2026-12-10T11:00:00Z",
  attempts: 0,
  last_error_code: null,
  last_error: null,
  compliance_status: "pending",
  planning_notes: ["human approval required before execution"],
  platform_metadata: {},
  disclosures: {},
  available_at: null,
  updated_at: "2026-12-10T11:00:00Z",
};

const settingsInfo: PublishingSettingsInfo = {
  default_timezone: "Africa/Nairobi",
  global_pause: false,
  automation_enabled: false,
  posting_frequency_per_day: 1,
  max_publications_per_day: 10,
  status_poll_seconds: 30,
  worker_poll_seconds: 3,
  worker_enabled: false,
  media_url_ttl_seconds: 600,
};

function setupFetch() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("/publishing/dashboard")) return response(dashboard);
    if (url.includes("/publishing/accounts/connect")) {
      return response({
        authorize_url: "https://accounts.google.com/o/oauth2/v2/auth?state=x",
        state: "x",
        redirect_uri: "http://localhost/api/v1/publishing/oauth/youtube/callback",
      }, 201);
    }
    if (url.includes("/publishing/accounts")) return response({ items: [account] });
    if (url.includes("/publishing/platforms")) return response({ items: [profile] });
    if (url.includes("/publishing/content")) return response({ items: [contentItem] });
    if (url.includes("/publishing/packages/pkg-01")) {
      return response({ ...pkg, publications: [draftPublication] });
    }
    if (url.includes("/publishing/packages")) return response({ items: [pkg] });
    if (url.includes("/publishing/publications/pub-02/publish")) {
      return response({
        publication: { ...draftPublication, state: "UPLOAD_QUEUED" },
        pipeline: {
          compliance: { status: "approved", issues: [] },
          gate: { passed: true, reason: "" },
          queued: true,
        },
      });
    }
    if (url.includes("/publishing/publications/pub-02/approve")) {
      return response({ ...draftPublication, state: "APPROVED" });
    }
    if (url.includes("/publishing/publications")) {
      return response({ items: [draftPublication] });
    }
    if (url.includes("/publishing/queue")) return response({ items: [draftPublication] });
    if (url.includes("/publishing/history")) return response({ items: [] });
    if (url.includes("/publishing/calendar")) {
      return response({
        timezone: "Africa/Nairobi",
        start: "2026-12-01",
        end: "2026-12-31",
        items: [],
      });
    }
    if (url.includes("/publishing/settings")) {
      if (init?.method === "PATCH") return response(settingsInfo);
      return response(settingsInfo);
    }
    if (url.includes("/publishing/notifications")) return response({ items: [] });
    return response({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("PublishingStudio", () => {
  beforeEach(() => {
    setupFetch();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("exposes all nine screens and loads the real dashboard", async () => {
    render(<PublishingStudio />);
    expect(screen.getByTestId("publishing-studio")).toBeInTheDocument();
    for (const label of [
      "Dashboard",
      "Accounts",
      "Calendar",
      "Packaging",
      "Approvals",
      "Queue",
      "History",
      "Automation",
      "Notifications",
    ]) {
      expect(screen.getByRole("tab", { name: new RegExp(label) })).toBeInTheDocument();
    }
    await waitFor(() =>
      expect(screen.getByText("Queued / scheduled")).toBeInTheDocument(),
    );
    // Real counts only — values come straight from the API payload.
    expect(screen.getByTestId("stat-queue")).toHaveTextContent("3");
    expect(screen.getByTestId("stat-published")).toHaveTextContent("1");
    expect(screen.getByTestId("stat-accounts")).toHaveTextContent("1");
    expect(screen.getByText("Published (confirmed)")).toBeInTheDocument();
  });

  it("lists connected accounts and verified platform requirements", async () => {
    render(<PublishingStudio />);
    fireEvent.click(screen.getByRole("tab", { name: /Accounts/ }));
    await waitFor(() => expect(screen.getByText("Documentary Channel (default)")).toBeInTheDocument());
    expect(screen.getByText("authenticated")).toBeInTheDocument();
    expect(screen.getByText(/Connect youtube/)).toBeInTheDocument();
    expect(screen.getByText(/Connect instagram/)).toBeInTheDocument();
    expect(screen.getByText(/Connect tiktok/)).toBeInTheDocument();
    // Honesty: every platform profile shows its source URL + verification date.
    expect(screen.getByRole("link", { name: /docs/ })).toHaveAttribute(
      "href",
      "https://developers.google.com/youtube/v3/docs/videos/insert",
    );
    expect(screen.getByText(/verified 2026-12-10/)).toBeInTheDocument();
  });

  it("requests an official OAuth URL when connecting an account", async () => {
    const fetchMock = setupFetch();
    render(<PublishingStudio />);
    fireEvent.click(screen.getByRole("tab", { name: /Accounts/ }));
    await waitFor(() => expect(screen.getByText("Documentary Channel (default)")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Connect youtube/ }));
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([url, init]) =>
        String(url).includes("/accounts/connect") && init?.method === "POST",
      );
      expect(call).toBeTruthy();
    });
  });

  it("prepares a package and requires disclosure + approval before queueing", async () => {
    render(<PublishingStudio />);
    fireEvent.click(screen.getByRole("tab", { name: /Packaging/ }));
    await waitFor(() => expect(screen.getAllByText("Approved documentary").length).toBeGreaterThan(0));

    fireEvent.click(screen.getByRole("button", { name: /Open/ }));
    await waitFor(() =>
      expect(screen.getByTestId("package-detail")).toBeInTheDocument(),
    );
    const detail = within(screen.getByTestId("package-detail"));
    // Unresolved disclosure blocks publishing (honest default).
    expect(detail.getByLabelText(/Decision \(required\)/)).toHaveValue("unresolved");
    expect(detail.getByRole("button", { name: /Plan publications/ })).toBeDisabled();

    // Approve & queue runs the pipeline and reports the real gate result.
    fireEvent.click(screen.getByRole("button", { name: /Approve & queue/ }));
    await waitFor(() =>
      expect(screen.getByText(/Queued\. Compliance: approved/)).toBeInTheDocument(),
    );
  });

  it("shows automation controls with worker status and pause default", async () => {
    render(<PublishingStudio />);
    fireEvent.click(screen.getByRole("tab", { name: /Automation/ }));
    await waitFor(() =>
      expect(screen.getByLabelText("Global pause")).toHaveValue("false"),
    );
    expect(screen.getByLabelText("Global automation")).toHaveValue("false");
    expect(
      screen.getByText(/enable PUBLISHING_WORKER_ENABLED to execute queued jobs/),
    ).toBeInTheDocument();
  });

  it("lists publications awaiting human approval with explicit actions", async () => {
    render(<PublishingStudio />);
    fireEvent.click(screen.getByRole("tab", { name: /Approvals/ }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Approve & queue/ })).toBeInTheDocument(),
    );
    expect(screen.getByRole("button", { name: /Schedule/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Cancel/ })).toBeInTheDocument();
  });

  it("mounts from the intelligence console navigation", async () => {
    render(<IntelligenceConsole section="publishing" />);
    expect(screen.getByTestId("publishing-studio")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Publishing Studio/ })).toBeInTheDocument();
  });
});
