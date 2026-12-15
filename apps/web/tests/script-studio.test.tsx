import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ScriptStudio from "@/components/script-studio";
import * as api from "@/lib/api";
import type {
  Proposal,
  ResearchDossier,
  ScriptActionResult,
  ScriptProject,
  ScriptProjectDetail,
  ScriptVersion,
} from "@/lib/types";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    approveNarrative: vi.fn(),
    approveScriptProject: vi.fn(),
    cancelScriptProject: vi.fn(),
    createScriptProject: vi.fn(),
    createScriptResearchRequest: vi.fn(),
    exportScriptProject: vi.fn(),
    getScriptProject: vi.fn(),
    listProposals: vi.fn(),
    listResearchDossiers: vi.fn(),
    listScriptProjects: vi.fn(),
    pauseScriptProject: vi.fn(),
    requestScriptChanges: vi.fn(),
    resolveScriptResearchRequest: vi.fn(),
    resumeScriptProject: vi.fn(),
    retryScriptProject: vi.fn(),
    reviseNarrative: vi.fn(),
    reviseScript: vi.fn(),
    startScriptProject: vi.fn(),
  };
});

const proposal: Proposal = {
  id: "proposal-ready-01",
  candidate_id: "candidate-01",
  run_id: "discovery-run-01",
  working_title: "The Documentary Question",
  status: "approved",
  content: {
    central_question: "What does the reviewed record show?",
    recommended_angle: "Separate the cited record from interpretation.",
  },
  generation_method: "evidence_rules",
  opportunity_score: null,
  confidence: "low",
  notes: null,
  sources: [],
  created_at: "2026-12-10T08:00:00Z",
  updated_at: "2026-12-10T08:00:00Z",
};

const dossier: ResearchDossier = {
  id: "dossier-ready-01",
  proposal_id: proposal.id,
  title: proposal.working_title,
  status: "reviewed",
  connector_selection: [],
  allow_model_processing: false,
  current_node: "completed",
  progress: 1,
  readiness: { can_approve: true, limitations: ["Not a certification of historical truth."] },
  gaps: [],
  cost_controls: {},
  review_outcome: "ready_for_future_development",
  review_note: "Ready for writing; this does not certify truth.",
  reviewed_at: "2026-12-10T08:00:00Z",
  latest_run: {
    id: "research-run-01",
    status: "completed",
    current_node: "completed",
    progress: 1,
    stage_status: {},
    attempt_count: 1,
    external_request_count: 0,
    model_call_count: 0,
    input_tokens: 0,
    output_tokens: 0,
    error_summary: {},
    created_at: "2026-12-10T07:00:00Z",
    started_at: "2026-12-10T07:00:00Z",
    completed_at: "2026-12-10T08:00:00Z",
  },
  created_at: "2026-12-10T07:00:00Z",
  updated_at: "2026-12-10T08:00:00Z",
};

function makeProject(status = "draft", activeVersionId: string | null = null): ScriptProject {
  return {
    id: "script-project-01",
    proposal_id: proposal.id,
    research_dossier_id: dossier.id,
    title: proposal.working_title,
    status,
    current_node: status === "draft" ? null : status,
    progress: status === "draft" ? 0 : 0.5,
    config: {
      target_runtime_minutes: 12,
      narrative_preference: "auto",
      complexity: "balanced",
      audience_familiarity: "new_to_subject",
      tone: "measured",
      detail_level: "balanced",
      target_audience: "General adult audience",
      historical_scope: "",
      geographic_scope: "",
      preferred_chapter_count: 6,
      language: "English",
      words_per_minute: 135,
      allow_model_processing: true,
    },
    research_readiness: "ready_for_script_development",
    research_cutoff_at: "2026-12-10T08:00:00Z",
    active_run_id: "script-run-01",
    active_version_id: activeVersionId,
    version_number: activeVersionId ? 1 : 0,
    integrity_status: activeVersionId ? "PASS" : "not_run",
    created_at: "2026-12-10T08:30:00Z",
    updated_at: "2026-12-10T08:30:00Z",
  };
}

function makeVersion(): ScriptVersion {
  return {
    id: "script-version-01",
    project_id: "script-project-01",
    version_number: 1,
    status: "draft",
    title: proposal.working_title,
    central_question: "What does the reviewed record show?",
    narrative_approach: "question_driven",
    intended_runtime_minutes: 12,
    word_count: 76,
    estimated_runtime_minutes: 0.6,
    narrative_brief: {},
    architecture: {
      selected_approach: "question_driven",
      central_question: "What does the reviewed record show?",
      premise: "Read the file within its limits.",
      thesis: "The record supports a narrow, qualified account.",
      opening_hook_direction: "Begin with the central question.",
      ending_concept: "Return to what remains uncertain.",
      alternatives: [],
      chapters: [
        {
          chapter_key: "chapter-01",
          title: "The record",
          purpose: "Explain what the reviewed record can support.",
          main_question: "What does this record show?",
        },
      ],
    },
    retention_blueprint: {},
    integrity_report: {
      status: "PASS_WITH_REQUIRED_QUALIFICATIONS",
      issues: [],
      required_qualifications: [],
      disclaimer: "Coverage measures traceability, not truth.",
    },
    revision_notes: null,
    content_hash: "abcdef0123456789abcdef0123456789",
    created_at: "2026-12-10T08:45:00Z",
    approved_at: null,
    chapters: [
      {
        id: "script-chapter-01",
        chapter_key: "chapter-01",
        order_index: 0,
        title: "The record",
        purpose: "Explain what the reviewed record can support.",
        opening_question: "What does this record show?",
        ending: "Return to the question.",
        estimated_duration_seconds: 35,
        word_allocation: 76,
        scene_ids: [],
        narration_blocks: [
          {
            id: "narration-block-01",
            block_key: "chapter-01:block-01",
            order_index: 0,
            text: "The reviewed record provides a bounded starting point. Its contents must be distinguished from interpretation, and its limits remain part of the story.",
            delivery_notes: "Measured pace.",
            scene_ids: [],
            word_count: 23,
            claim_ids: ["claim-001"],
            qualifications: ["The source does not establish historical truth by itself."],
          },
        ],
        claim_ids: ["claim-001"],
      },
    ],
    scenes: [],
  };
}

function makeDetail(status: string, withVersion = false): ScriptProjectDetail {
  const version = withVersion ? makeVersion() : null;
  const project = makeProject(status, version?.id ?? null);
  return {
    project,
    proposal: { id: proposal.id, working_title: proposal.working_title, status: "approved", content: proposal.content },
    research_readiness: {
      status: "ready_for_script_development",
      reason: "Ready for script development.",
      proposal_status: "approved",
      dossier_status: "reviewed",
      review_outcome: "ready_for_future_development",
    },
    latest_run: null,
    active_version: version,
    versions: version ? [version] : [],
    agents: [],
    approvals: [],
    research_requests: [],
    editorial_review: { summary: "Narration reviewed for clarity.", issues: [] },
    claim_coverage: {
      blocks_total: version ? 1 : 0,
      blocks_with_claim_references: version ? 1 : 0,
      material_claims_in_dossier: 1,
      linked_claims: 1,
      coverage_percent: version ? 100 : 0,
    },
  };
}

function actionResult(status: string, withVersion = false): ScriptActionResult {
  return { project: makeProject(status, withVersion ? "script-version-01" : null), message: `Project ${status}.` };
}

function setupApi() {
  let projectCreated = false;
  let workflowStatus = "draft";
  let hasVersion = false;
  vi.mocked(api.listScriptProjects).mockImplementation(async () => ({
    items: projectCreated ? [makeProject(workflowStatus, hasVersion ? "script-version-01" : null)] : [],
    count: projectCreated ? 1 : 0,
    limit: 100,
    offset: 0,
  }));
  vi.mocked(api.listProposals).mockResolvedValue({ items: [proposal], count: 1, limit: 100, offset: 0 });
  vi.mocked(api.listResearchDossiers).mockResolvedValue({ items: [dossier], count: 1, limit: 100, offset: 0 });
  vi.mocked(api.getScriptProject).mockImplementation(async () => makeDetail(workflowStatus, hasVersion));
  vi.mocked(api.createScriptProject).mockImplementation(async () => {
    projectCreated = true;
    workflowStatus = "draft";
    return makeProject("draft");
  });
  vi.mocked(api.startScriptProject).mockImplementation(async () => {
    workflowStatus = "awaiting_story_approval";
    hasVersion = true;
    return actionResult(workflowStatus, true);
  });
  vi.mocked(api.approveNarrative).mockImplementation(async () => {
    workflowStatus = "awaiting_final_approval";
    hasVersion = true;
    return actionResult(workflowStatus, true);
  });
  vi.mocked(api.approveScriptProject).mockImplementation(async () => {
    workflowStatus = "approved";
    return actionResult(workflowStatus, true);
  });
  return { state: () => ({ projectCreated, workflowStatus, hasVersion }) };
}

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  cleanup();
});

describe("Phase 4 Script Studio", () => {
  it("keeps model processing off until the user explicitly opts in", async () => {
    setupApi();
    render(<ScriptStudio />);

    const consent = await screen.findByRole("checkbox", { name: /allow model processing for this project/i });
    const createButton = screen.getByRole("button", { name: /create script project/i });
    expect(consent).not.toBeChecked();
    expect(createButton).toBeDisabled();
    fireEvent.click(consent);
    await waitFor(() => expect(createButton).toBeEnabled());
    fireEvent.click(createButton);

    await waitFor(() => expect(api.createScriptProject).toHaveBeenCalledTimes(1));
    expect(vi.mocked(api.createScriptProject).mock.calls[0][0]).toMatchObject({
      proposal_id: proposal.id,
      research_dossier_id: dossier.id,
      config: { allow_model_processing: true },
    });
    expect(await screen.findByRole("button", { name: /start story workflow/i })).toBeInTheDocument();
  });

  it("holds narration behind story approval and final approval behind integrity review", async () => {
    const harness = setupApi();
    render(<ScriptStudio />);

    fireEvent.click(await screen.findByRole("checkbox", { name: /allow model processing for this project/i }));
    fireEvent.click(screen.getByRole("button", { name: /create script project/i }));
    fireEvent.click(await screen.findByRole("button", { name: /start story workflow/i }));

    expect(await screen.findByText(/human story-structure approval is required before narration/i)).toBeInTheDocument();
    const storyApproval = await screen.findByRole("button", { name: /approve structure and queue narration/i });
    expect(storyApproval).toBeInTheDocument();
    fireEvent.click(storyApproval);

    expect(await screen.findByRole("heading", { name: /final editorial approval/i })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: /documentary script/i })).toBeInTheDocument();
    expect(screen.getByText(/Claim claim-001/i)).toBeInTheDocument();
    expect(screen.getByText(/source does not establish historical truth/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /approve immutable script version/i })).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: /approve immutable script version/i }));
    await waitFor(() => expect(api.approveScriptProject).toHaveBeenCalledWith("script-project-01", ""));
    await waitFor(() => expect(harness.state().workflowStatus).toBe("approved"));
  });
});
