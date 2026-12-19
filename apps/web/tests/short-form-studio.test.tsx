import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ShortFormStudio from "@/components/short-form-studio";
import type { ShortsClip } from "@/lib/shorts-api";
import type {
  ShortsCandidate,
  ShortsPipelineResult,
  ShortsProject,
  ShortsQaReport,
  ShortsReadinessItem,
  ShortsStory,
} from "@/lib/types";

const project: ShortsProject = {
  id: "shorts-project-01",
  video_project_id: "video-project-01",
  title: "Vertical cut",
  status: "human_review",
  config: { target_platforms: ["youtube_shorts"], duration_band_seconds: [15, 60] },
  created_by: "studio",
  created_at: "2026-12-10T10:00:00Z",
  updated_at: "2026-12-10T10:00:00Z",
};

const readiness: ShortsReadinessItem[] = [
  { id: "source_documentary", label: "Approved Phase 7 documentary", status: "ready", detail: "completed", blocking: false },
  { id: "approved_timeline", label: "Approved timeline version", status: "ready", detail: "revision 2", blocking: false },
  { id: "subtitles", label: "Real subtitle segments", status: "ready", detail: "1 track(s)", blocking: false },
  { id: "platform_profiles", label: "Platform profiles", status: "ready", detail: "youtube_shorts", blocking: false },
];

const candidate: ShortsCandidate = {
  id: "candidate-01",
  title: "opportunity-001",
  status: "candidate",
  score: 0.712,
  scores: { hook: 0.66, completeness: 0.95 },
  rationale: ["hook: leads with a concrete number/date [w=0.2 -> 0.132]"],
  claim_ids: ["claim-01"],
  hook_concept: "On 28 June 1914, a single decision changed everything.",
  start_frame: 0,
  end_frame: 179,
  duration_seconds: 6,
  chapter_title: "chapter one",
  boundary: "chapter",
} as unknown as ShortsCandidate;

const clip: ShortsClip = {
  id: "clip-01",
  candidate_id: "candidate-01",
  title: "opportunity-001",
  status: "human_review",
  duration_seconds: 6,
  integrity_status: "pending",
  created_at: "2026-12-10T10:10:00Z",
};

const story: ShortsStory = {
  version: 1,
  structure: {
    beats: [
      { key: "hook", text: "On 28 June 1914, a single decision changed everything.", sentence_indexes: [0], claim_ids: ["claim-01"] },
      { key: "ending", text: "The record stays clear.", sentence_indexes: [3], claim_ids: [] },
    ],
  },
  hooks: [
    { text: "On 28 June 1914, a single decision changed everything.", source: "sentence:0", quote_verified: true },
    { text: "Here's the thing: The record stays clear.", source: "sentence:3+frame:1", quote_verified: true },
  ],
  selected_hook_id: "hook-0",
  narration_text: "On 28 June 1914...",
  narration_sentences: [
    { text: "On 28 June 1914, a single decision changed everything.", source_sentence_index: 0, beat: "hook", claim_ids: ["claim-01"], source: "transcript_sentence" },
  ],
  traceability: { claim_ids: ["claim-01"] },
  runtime_target_band: "15-60s",
  status: "draft",
};

const pipeline: ShortsPipelineResult = {
  project_id: project.id,
  chosen_label: "opportunity-001",
  candidates: ["opportunity-001"],
  qa: {
    "opportunity-001": {
      verdict: "human_review",
      findings: [{ code: "rights_review", severity: "warning", category: "rights", message: "rights status 'review_required' needs review" }],
      checks: { hooks: 5 },
      blocking: 0,
    },
  },
  renders: {
    "opportunity-001": {
      video_path: "/tmp/out/output.mp4",
      probe: {
        video: { codec: "h264", width: 1080, height: 1920, fps: 30, duration_seconds: 6 },
        audio: { codec: "aac" },
      },
      decode: {},
      warnings: [],
    },
  },
};

const qaReport: ShortsQaReport = {
  report: {
    id: "qa-01",
    status: "human_review",
    score: 0.85,
    summary: "0 blocking finding(s); verdict human_review",
    checks: { hooks: 5 },
    reviewer_type: "agent",
    created_at: "2026-12-10T10:20:00Z",
  },
  findings: [
    { code: "rights_review", severity: "warning", category: "rights", message: "rights status needs review" },
  ],
};

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify({ data }), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function errorResponse(message: string, status: number): Response {
  return new Response(JSON.stringify({ error: { code: "blocked", message } }), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function stubFetch(): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (url.includes("/shorts/platforms/profiles")) {
      return jsonResponse([
        {
          platform_key: "youtube_shorts",
          name: "YouTube Shorts",
          spec: {},
          documentation_url: "https://support.google.com/youtube/answer/15424877",
          last_verified: "2026-12-10",
          spec_version: 1,
          is_builtin: true,
          warnings: [],
        },
      ]);
    }
    if (url.includes("/readiness")) return jsonResponse(readiness);
    if (url.includes("/candidates")) return jsonResponse([candidate]);
    if (url.includes("/clips/clip-01/story")) return jsonResponse({ clip_id: "clip-01", story });
    if (url.includes("/clips/clip-01/qa")) return jsonResponse(qaReport);
    if (url.includes("/clips/clip-01/approval")) {
      return jsonResponse({ clip_id: "clip-01", status: "approved", action: "approve" });
    }
    if (url.includes("/clips/clip-01/captions")) {
      return jsonResponse([
        { id: "cap-1", start_frame: 0, end_frame: 44, text: "Hello", source: "approved_subtitle", order_index: 0 },
      ]);
    }
    if (url.includes("/clips/clip-01/assets")) return jsonResponse([]);
    if (url.endsWith("/clips")) return jsonResponse([clip]);
    if (url.includes("/runs/run-1")) {
      const { project_id: _projectId, ...result } = pipeline;
      void _projectId;
      return jsonResponse({
        id: "run-1", status: "completed", config: {}, weights: {}, candidate_count: 1, error: null,
        created_at: "2026-12-19T00:00:00Z", completed_at: "2026-12-19T00:01:00Z", nodes: [], result,
      });
    }
    if (url.includes("/run")) return jsonResponse({ project_id: project.id, run_id: "run-1", status: "running" }, 202);
    if (method === "POST" && url.endsWith("/shorts/projects")) return jsonResponse(project, 201);
    if (url.endsWith("/shorts/projects")) return jsonResponse([project]);
    return errorResponse(`Unhandled ${method} ${url}`, 500);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("ShortFormStudio", () => {
  beforeEach(() => {
    stubFetch();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("exposes all nine screens and loads readiness + profiles", async () => {
    render(<ShortFormStudio />);
    expect(screen.getByTestId("short-form-studio")).toBeInTheDocument();
    for (const label of [
      "Dashboard",
      "Discovery",
      "Story Editor",
      "Vertical Editor",
      "Variant Manager",
      "Subtitle Editor",
      "Render Manager",
      "Final Review",
      "Library",
    ]) {
      expect(screen.getByRole("tab", { name: new RegExp(label) })).toBeInTheDocument();
    }
    await waitFor(() => expect(screen.getByTestId("readiness-source_documentary")).toBeInTheDocument());
    expect(screen.getByText("YouTube Shorts")).toBeInTheDocument();
    expect(screen.getByText(/verified 2026-12-10/)).toBeInTheDocument();
  });

  it("shows scored candidates with explanations on the discovery tab", async () => {
    render(<ShortFormStudio />);
    await waitFor(() => expect(screen.getByTestId("readiness-subtitles")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("tab", { name: /Discovery/ }));
    await waitFor(() => expect(screen.getByTestId("candidate-row")).toBeInTheDocument());
    expect(screen.getByText("opportunity-001")).toBeInTheDocument();
    expect(screen.getByText(/0\.712/)).toBeInTheDocument();
    expect(screen.getByText(/Top scoring explanation/)).toBeInTheDocument();
    expect(screen.getByText(/leads with a concrete number\/date/)).toBeInTheDocument();
  });

  it("runs the pipeline and reports the real vertical probe", { timeout: 10000 }, async () => {
    render(<ShortFormStudio />);
    await waitFor(() => expect(screen.getByTestId("readiness-platform_profiles")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Run full pipeline/ }));
    // The run is started in the background and polled every 3 seconds.
    await waitFor(() => expect(screen.getByTestId("pipeline-summary")).toBeInTheDocument(), { timeout: 6000 });
    expect(screen.getByText(/1080×1920 h264/)).toBeInTheDocument();
    expect(screen.getByText(/QA opportunity-001/)).toBeInTheDocument();
    expect(screen.getByText(/human review/)).toBeInTheDocument();
  });

  it("loads story structure, verified hooks, and narration traceability", async () => {
    render(<ShortFormStudio />);
    await waitFor(() => expect(screen.getByTestId("readiness-subtitles")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("tab", { name: /Story Editor/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: /Load story/ })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Load story/ }));
    await waitFor(() => expect(screen.getByTestId("story-detail")).toBeInTheDocument());
    expect(screen.getByText(/Mini-documentary structure/)).toBeInTheDocument();
    expect(screen.getAllByText(/verbatim ✓/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/sentence #0 · transcript_sentence/)).toBeInTheDocument();
    expect(screen.getByText(/claims claim-01/)).toBeInTheDocument();
  });

  it("surfaces blocked readiness as an honest error instead of claiming success", async () => {
    const mock = globalThis.fetch as unknown as { mock: { calls: unknown[] } };
    mock.mock.calls.length = 0;
    const original = globalThis.fetch as unknown as typeof fetch;
    vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/run")) {
        return errorResponse("Readiness blocked: subtitles", 409);
      }
      return original(input, init);
    });
    render(<ShortFormStudio />);
    await waitFor(() => expect(screen.getByTestId("readiness-subtitles")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Run full pipeline/ }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("Readiness blocked: subtitles"),
    );
    expect(screen.queryByTestId("pipeline-summary")).not.toBeInTheDocument();
  });
});
