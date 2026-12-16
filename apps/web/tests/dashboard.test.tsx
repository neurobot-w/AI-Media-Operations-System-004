import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import Dashboard from "@/components/dashboard";
import ProviderControls from "@/components/provider-controls";
import type { ActivityResponse, DashboardPipeline, ProvidersResponse, SystemOverview } from "@/lib/types";

const overview: SystemOverview = {
  platform: "Neuro Documentary AI",
  version: "0.1.0",
  status: "ready",
  backend: { status: "available" },
  database: { status: "available" },
  redis: { status: "available" },
  uptime_seconds: 120,
  latest_workflow: null,
};

const providers: ProvidersResponse = {
  primary_provider: "openai",
  fallback_provider: "ollama",
  fallback_enabled: true,
  last_test_provider: null,
  last_test_request_at: null,
  providers: [
    {
      provider: "openai",
      role: "primary",
      configuration_status: "configured",
      availability_status: "not_tested",
      model: "configured-openai-model",
      last_checked_at: null,
      last_successful_check_at: null,
      last_error_category: null,
      last_error: null,
    },
    {
      provider: "ollama",
      role: "fallback",
      configuration_status: "not_configured",
      availability_status: "not_configured",
      model: null,
      last_checked_at: null,
      last_successful_check_at: null,
      last_error_category: null,
      last_error: null,
    },
  ],
};

const dashboardPipeline: DashboardPipeline = {
  niche: {
    target_audience: "Curious adults interested in history, geopolitics and world affairs",
    category_names: ["Geopolitics", "World Affairs"],
    regions: ["Global"],
    updated_at: "2026-12-10T08:00:00Z",
  },
  stages: [
    { key: "proposals", label: "Proposals", total: 3, by_status: { proposed: 2, approved: 1 }, href: "/intelligence/proposals" },
    { key: "research", label: "Research", total: 1, by_status: { ready_for_review: 1 }, href: "/intelligence/research" },
    { key: "scripts", label: "Scripts", total: 0, by_status: {}, href: "/intelligence/scripts" },
    { key: "visuals", label: "Visuals", total: 0, by_status: {}, href: "/intelligence/visuals" },
    { key: "audio", label: "Audio", total: 0, by_status: {}, href: "/intelligence/audio" },
    { key: "video", label: "Video", total: 0, by_status: {}, href: "/intelligence/video" },
    { key: "shorts", label: "Shorts", total: 0, by_status: {}, href: "/intelligence/shorts" },
    { key: "publishing", label: "Publishing", total: 0, by_status: {}, href: null },
  ],
};

const activity: ActivityResponse = {
  count: 1,
  items: [
    {
      id: "event-1",
      kind: "ai_request",
      type: "provider_test",
      status: "success",
      provider: "openai",
      model: "configured-openai-model",
      fallback_used: false,
      duration_ms: 45,
      error_category: null,
      created_at: "2026-12-10T08:00:00Z",
    },
  ],
};

function response(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function setupFetch(options?: { failOverview?: boolean }) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("system/overview")) {
      return options?.failOverview ? response({ error: { message: "Database is not ready." } }, 503) : response(overview);
    }
    if (url.includes("/providers/test/openai")) {
      return response({
        provider: "openai",
        model: "configured-openai-model",
        status: "success",
        duration_ms: 45,
        fallback_used: false,
        response_preview: "READY",
        error_category: null,
        message: "Provider test completed successfully.",
        tested_at: "2026-12-10T08:01:00Z",
      });
    }
    if (url.includes("/providers/test/ollama")) {
      return response({
        provider: "ollama",
        model: null,
        status: "failed",
        duration_ms: 0,
        fallback_used: false,
        response_preview: null,
        error_category: "not_configured",
        message: "Provider is not configured.",
        tested_at: "2026-12-10T08:01:00Z",
      }, 503);
    }
    if (url.includes("/providers")) return response(providers);
    if (url.includes("system/activity")) return response(activity);
    if (url.includes("system/dashboard")) return response(dashboardPipeline);
    return response({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

beforeEach(() => {
  setupFetch();
});

describe("system dashboard", () => {
  it("renders pipeline, attention queue and recent activity without provider or workflow controls", async () => {
    render(<Dashboard />);

    expect(await screen.findByText("All systems operational")).toBeInTheDocument();
    expect(await screen.findByText("Production overview")).toBeInTheDocument();
    expect(screen.getByTestId("niche-chip")).toHaveTextContent("Geopolitics · World Affairs");
    expect(screen.getByText("Waiting on review")).toBeInTheDocument();
    expect(screen.getByTestId("attention-count")).toHaveTextContent("3");
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("4");
    expect(screen.getAllByText("Proposals").length).toBeGreaterThan(0);
    expect(screen.getByText("provider test")).toBeInTheDocument();
    expect(screen.getByText("openai / configured-openai-model")).toBeInTheDocument();
    expect(screen.queryByTestId("provider-openai")).not.toBeInTheDocument();
    expect(screen.queryByText(/run foundation test/i)).not.toBeInTheDocument();
  });

  it("inspects a stage when its node is selected", async () => {
    render(<Dashboard />);
    const track = await screen.findByTestId("pipeline-track");
    fireEvent.click(within(track).getByRole("button", { name: /research/i }));
    const inspector = screen.getByTestId("stage-inspector");
    expect(within(inspector).getByRole("heading", { name: "Research" })).toBeInTheDocument();
    expect(within(inspector).getByText("ready for review")).toBeInTheDocument();
  });

  it("filters recent activity to issues", async () => {
    render(<Dashboard />);
    expect(await screen.findByText("provider test")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Issues" }));
    expect(screen.queryByText("provider test")).not.toBeInTheDocument();
    expect(screen.getByText("No matching activity")).toBeInTheDocument();
  });

  it("shows an honest error state when system information cannot be loaded", async () => {
    setupFetch({ failOverview: true });
    render(<Dashboard />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Database is not ready.");
    expect(screen.getByTestId("platform-state")).toHaveTextContent("System status unavailable");
  });
});

describe("provider controls in settings", () => {
  it("runs a manual provider request and refreshes provider state", async () => {
    const fetchMock = setupFetch();
    render(<ProviderControls />);
    const providerCard = await screen.findByTestId("provider-openai");
    expect(within(providerCard).getByText("configured-openai-model")).toBeInTheDocument();
    fireEvent.click(within(providerCard).getByRole("button", { name: /send test request/i }));

    expect(await screen.findByText(/test succeeded in 45 ms · “ready”/i)).toBeInTheDocument();
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/backend/api/v1/providers/test/openai",
        expect.objectContaining({
          method: "POST",
          headers: expect.objectContaining({ "Idempotency-Key": expect.any(String) }),
        }),
      );
    });
  });
});
