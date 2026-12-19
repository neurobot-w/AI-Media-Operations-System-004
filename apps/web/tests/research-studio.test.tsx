import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ResearchStudio from "@/components/research-studio";
import type {
  Proposal,
  ResearchConnectorStatusResponse,
  ResearchDossier,
  ResearchDossierDetail,
} from "@/lib/types";

const approvedProposal: Proposal = {
  id: "proposal-approved-01",
  candidate_id: "candidate-01",
  run_id: "run-01",
  working_title: "A human-approved history proposal",
  status: "approved",
  content: {
    central_question: "Which archival records describe the event?",
    recommended_angle: "Compare archival records with later scholarship.",
    research_plan: {
      questions_to_investigate: ["Which archival records describe the event?"],
      potential_primary_sources: [],
      potential_academic_sources: [],
      government_institutional_sources: [],
      historical_archives: [],
      disputed_points: [],
      caution_claims: [],
      evidence_ids: [],
    },
  },
  generation_method: "evidence_rules",
  opportunity_score: null,
  confidence: "low",
  notes: null,
  sources: [],
  created_at: "2026-12-10T08:00:00Z",
  updated_at: "2026-12-10T08:00:00Z",
};

const connectors: ResearchConnectorStatusResponse = {
  items: [
    {
      name: "openalex",
      status: "configured_not_live_tested",
      configured: true,
      selected: false,
      description: "Open scholarly catalog metadata; no full-text rights are implied.",
      data_types: ["work metadata"],
    },
    {
      name: "library_of_congress",
      status: "configured_not_live_tested",
      configured: true,
      selected: false,
      description: "Public catalog records; metadata is not proof of claims or reuse rights.",
      data_types: ["catalog records"],
    },
  ],
  limits: {
    max_queries: 8,
    max_sources: 30,
    max_external_requests: 12,
    max_model_calls: 6,
    model_output_token_budget: 3000,
    max_agent_output_tokens: 600,
  },
  notice: "External research and model usage are bounded and opt-in.",
};

const dossier: ResearchDossier = {
  id: "dossier-01",
  proposal_id: approvedProposal.id,
  title: approvedProposal.working_title,
  status: "queued",
  connector_selection: ["openalex"],
  allow_model_processing: false,
  current_node: "initialize",
  progress: 0,
  readiness: {},
  gaps: [],
  cost_controls: { max_external_requests: 12, max_model_calls: 6 },
  review_outcome: null,
  review_note: null,
  reviewed_at: null,
  latest_run: {
    id: "research-run-01",
    status: "queued",
    current_node: "initialize",
    progress: 0,
    stage_status: {},
    attempt_count: 0,
    external_request_count: 0,
    model_call_count: 0,
    input_tokens: 0,
    output_tokens: 0,
    error_summary: {},
    created_at: "2026-12-10T08:00:00Z",
    started_at: null,
    completed_at: null,
  },
  created_at: "2026-12-10T08:00:00Z",
  updated_at: "2026-12-10T08:00:00Z",
};

const dossierDetail: ResearchDossierDetail = {
  dossier,
  proposal: {
    id: approvedProposal.id,
    working_title: approvedProposal.working_title,
    status: "approved",
    central_question: approvedProposal.content.central_question ?? null,
    recommended_angle: approvedProposal.content.recommended_angle ?? null,
    research_questions: ["Which archival records describe the event?"],
    disputed_points: [],
    caution_claims: [],
  },
  sources: [],
  citations: [],
  claims: [],
  chronology: [],
  agents: [],
  reviews: [],
};

function response(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function setupFetch() {
  let created = false;
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("/api/v1/research/connectors")) return response(connectors);
    if (url.includes("/api/v1/intelligence/proposals")) {
      return response({ items: [approvedProposal], count: 1, limit: 100, offset: 0 });
    }
    if (url.includes("/api/v1/research/dossiers/") && !url.endsWith("/export")) {
      return response(dossierDetail);
    }
    if (url.includes("/api/v1/research/dossiers") && init?.method === "POST") {
      created = true;
      return response(dossier, 202);
    }
    if (url.includes("/api/v1/research/dossiers")) {
      return response({ items: created ? [dossier] : [], count: created ? 1 : 0, limit: 100, offset: 0 });
    }
    return response({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

beforeEach(() => {
  setupFetch();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Phase 3 Research Studio", () => {
  it("only queues a bounded dossier from an approved proposal after choosing a connector", async () => {
    const fetchMock = setupFetch();
    render(<ResearchStudio />);

    expect(await screen.findByText("A human-approved history proposal")).toBeInTheDocument();
    expect(screen.getByText(/does not create scripts, media, or production tasks/)).toBeInTheDocument();
    const queueButton = screen.getByRole("button", { name: /Start research/i });
    // Wikipedia is always read, so research can start without ticking another source.
    expect(queueButton).toBeEnabled();

    fireEvent.click(screen.getByRole("checkbox", { name: /OpenAlex scholarly catalog/i }));
    expect(queueButton).toBeEnabled();
    fireEvent.click(queueButton);

    expect(await screen.findByText(/Phase 3 dossier queued from the human-approved Phase 2 proposal/i)).toBeInTheDocument();
    await waitFor(() => {
      const createCall = fetchMock.mock.calls.find(([url, init]) =>
        String(url).includes("/api/v1/research/dossiers") && init?.method === "POST",
      );
      expect(createCall).toBeDefined();
      expect(JSON.parse(String(createCall?.[1]?.body))).toEqual({
        proposal_id: approvedProposal.id,
        connectors: ["openalex"],
        allow_model_processing: false,
      });
    });
    expect(await screen.findByText(/Linked proposal · approved/)).toBeInTheDocument();
  });
});
