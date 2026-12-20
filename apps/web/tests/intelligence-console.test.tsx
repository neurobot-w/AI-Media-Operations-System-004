import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import IntelligenceConsole from "@/components/intelligence-console";
import type {
  Opportunity,
  OpportunityDetail,
  Proposal,
  TaxonomyList,
} from "@/lib/types";

const opportunity: Opportunity = {
  id: "candidate-01",
  run_id: "run-01",
  cluster_id: "cluster-01",
  working_title: "How a canal reshaped global trade routes",
  category_slug: "global-history",
  subcategory: null,
  related_subjects: ["maritime trade"],
  trend_types: ["evergreen"],
  story_angle: "Investigate archival evidence and competing interpretations.",
  rationale: "A manual research lead; evidence is not independently verified.",
  evergreen_potential: 72,
  event_date: null,
  timeliness: "unknown",
  qualitative_interest: "unknown",
  momentum_status: "insufficient_history",
  trend_metrics: {},
  evidence_count: 1,
  discovered_at: "2026-12-10T08:00:00Z",
  score: null,
  scoring_version: null,
  methodology_version: "score-v1",
  confidence: "low",
  data_completeness: 0.25,
  ranking_eligible: false,
  dimensions: {},
  origin: "auto",
  proposal_id: null,
  decision: "undecided",
};

const source = {
  id: "source-01",
  title: "Public archive catalogue entry",
  original_url: "https://archives.example.org/catalogue/1",
  publisher: "National Archive",
  author: null,
  publication_date: null,
  event_date: null,
  retrieved_at: "2026-12-10T08:00:00Z",
  source_type: "manual_lead",
  platform: "manual",
  provider: "manual_research",
  excerpt: "A user-submitted research lead, not independently verified.",
  content_identifier: null,
  reliability_assessment: "unverified_manual_input",
  availability_status: "available",
  is_manual: true,
  retention_expires_at: "2027-01-08T08:00:00Z",
};

const opportunityDetail: OpportunityDetail = {
  ...opportunity,
  sources: [source],
  duplicate_cluster: {
    id: "cluster-01",
    label: "Canal history",
    related_subjects: ["maritime trade"],
    candidate_count: 1,
  },
  run_status: "completed",
};

const taxonomy: TaxonomyList = {
  count: 1,
  items: [
    {
      id: "category-01",
      slug: "global-history",
      name: "Global history",
      category_type: "main",
      parent_slug: null,
      description: "Historical topics across regions.",
      keywords: ["history"],
      evergreen_potential: 80,
      emerging: false,
      enabled: true,
    },
  ],
};

const proposal: Proposal = {
  id: "proposal-01",
  candidate_id: "candidate-01",
  run_id: "run-01",
  working_title: "A research proposal about trade routes",
  status: "draft",
  content: {
    central_question: "How did the canal change regional trade?",
    core_premise: "The documentary would test competing explanations using archival evidence.",
    intended_audience: "Curious adults interested in history.",
    educational_value: "Compare historical evidence and its limits.",
    time_horizon: "evergreen",
    recommended_angle: "Compare claims with primary records and specialist research.",
    category: "Global history",
    research_plan: {
      questions_to_investigate: ["Which archives document the trade shift?"],
      potential_primary_sources: [],
      potential_academic_sources: [],
      government_institutional_sources: [],
      historical_archives: [],
      disputed_points: [],
      caution_claims: [],
      evidence_ids: [],
    },
    risks: ["Avoid attributing causation to one event without evidence."],
    assumptions: [],
  },
  generation_method: "evidence_rules",
  opportunity_score: null,
  confidence: "low",
  notes: null,
  sources: [source],
  created_at: "2026-12-10T08:00:00Z",
  updated_at: "2026-12-10T08:00:00Z",
};

function response(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function setupFetch() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("/intelligence/taxonomy")) return response(taxonomy);
    if (url.includes("/intelligence/opportunities/candidate-01")) return response(opportunityDetail);
    if (url.includes("/intelligence/opportunities?")) {
      return response({ items: [opportunity], count: 1, limit: 50, offset: 0 });
    }
    if (url.includes("/intelligence/discovery/runs") && init?.method === "POST") {
      return response({
        id: "run-new",
        status: "queued",
        triggered_by: "manual",
        current_node: null,
        progress: 0,
        stage_status: {},
        sources_collected: 0,
        opportunities_found: 0,
        error_count: 0,
        error_summary: {},
        attempt_count: 0,
        max_attempts: 2,
        created_at: "2026-12-10T08:00:00Z",
        started_at: null,
        completed_at: null,
      }, 202);
    }
    if (url.includes("/intelligence/opportunities/candidate-01/decision") && init?.method === "POST") {
      return response({ ...proposal, status: "approved" });
    }
    if (url.includes("/intelligence/proposals")) {
      return response({ items: [proposal], count: 1, limit: 50, offset: 0 });
    }
    return response({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/intelligence/opportunities",
}));

beforeEach(() => {
  push.mockClear();
  setupFetch();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Phase 2 intelligence console", () => {
  it("shows opportunity evidence and limitations from the API", async () => {
    render(<IntelligenceConsole section="opportunities" />);

    expect(await screen.findByText("How a canal reshaped global trade routes")).toBeInTheDocument();
    expect(screen.getByText("Evidence threshold not met")).toBeInTheDocument();
    expect(screen.getByText("Not scored")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "View evidence" }));
    expect(await screen.findByText("Public archive catalogue entry")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open source: Public archive catalogue entry" })).toHaveAttribute(
      "href",
      source.original_url,
    );
    expect(screen.getByText("A user-submitted research lead, not independently verified.")).toBeInTheDocument();
  });

  it("queues a user-initiated research run with explicit options", async () => {
    const fetchMock = setupFetch();
    render(<IntelligenceConsole section="opportunities" />);
    fireEvent.change(await screen.findByPlaceholderText("e.g. How the Suez Canal reshaped trade routes"), {
      target: { value: "Canal trade histories" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Queue research run" }));

    expect(await screen.findByText(/Your discovery is queued/)).toBeInTheDocument();
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([url, init]) =>
        String(url).includes("/intelligence/discovery/runs") && init?.method === "POST",
      );
      expect(call).toBeDefined();
      const body = JSON.parse(String(call?.[1]?.body)) as Record<string, unknown>;
      expect(body).toMatchObject({
        manual_topics: [{ title: "Canal trade histories" }],
        include_youtube_signals: false,
        include_competitor_analysis: true,
        include_proposals: false,
      });
    });
  });

  it("approves an opportunity in the radar and goes straight to research", async () => {
    const fetchMock = setupFetch();
    render(<IntelligenceConsole section="opportunities" />);
    expect(await screen.findByText("How a canal reshaped global trade routes")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([url, init]) =>
        String(url).includes("/intelligence/opportunities/candidate-01/decision") && init?.method === "POST",
      );
      expect(call).toBeDefined();
      expect(JSON.parse(String(call?.[1]?.body))).toEqual({ decision: "approved" });
    });
    await waitFor(() => expect(push).toHaveBeenCalledWith("/intelligence/research"));
  });

  it("lists what the user queued under Queued discoveries", async () => {
    const fetchMock = setupFetch();
    render(<IntelligenceConsole section="opportunities" />);
    const queuedTab = await screen.findByRole("button", { name: /Queued discoveries/ });
    // The main list leaves the user's own topics out; they live under Queued discoveries.
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).includes("origin=discovered")),
      ).toBe(true);
    });
    fireEvent.click(queuedTab);

    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).includes("origin=queued")),
      ).toBe(true);
    });
    expect(screen.queryByRole("link", { name: /Proposal Review/ })).not.toBeInTheDocument();
  });
});
