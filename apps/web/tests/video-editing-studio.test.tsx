import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import VideoEditingStudio from "@/components/video-editing-studio";
import type {
  ScriptProject,
  VideoProject,
  VideoReadiness,
  VideoSnapshot,
  VideoStatusResponse,
} from "@/lib/types";

const project: VideoProject = {
  id: "video-project-01",
  title: "The Bounded Record",
  status: "draft",
  script_id: "script-project-01",
  script_version_id: "script-version-01",
  visual_project_id: "visual-project-01",
  audio_project_id: "audio-project-01",
  owner_id: null,
  active_timeline_version_id: "timeline-version-01",
  assembly_plan: {},
  readiness_report: null,
  output_profile: { profile_key: "youtube_1080p" },
  project_metadata: {},
  last_error: null,
  created_at: "2026-12-10T10:00:00Z",
  updated_at: "2026-12-10T10:00:00Z",
};

const status: VideoStatusResponse = {
  status: "ok",
  capabilities: { ffmpeg: true, ffprobe: true },
  worker_enabled: true,
  storage_mode: "local",
};

const readiness: VideoReadiness = {
  project_id: project.id,
  status: "ready_with_warnings",
  checks: [
    { id: "script", label: "Approved script", status: "passed", detail: "v1 approved.", blocking: true },
    { id: "timeline", label: "Timeline validation", status: "passed", detail: "Renderable.", blocking: true },
    { id: "font", label: "On-screen text font", status: "warning", detail: "No font configured.", blocking: false },
  ],
  critical_gaps: [],
  warning_count: 1,
  checked_at: "2026-12-10T10:05:00Z",
};

const timelineDocument = {
  fps_num: 30,
  fps_den: 1,
  width: 1920,
  height: 1080,
  duration_frames: 245,
  tracks: [
    {
      track_key: "main",
      kind: "video",
      label: "Main",
      order_index: 0,
      muted: false,
      locked: false,
      clips: [
        {
          id: "clip-01",
          track_key: "main",
          kind: "video",
          source_kind: "video",
          source_uri: "asset://asset-01",
          source_asset_id: "asset-01",
          label: "Scene 1",
          start_frame: 0,
          end_frame: 90,
          source_in_frame: 0,
          source_out_frame: 90,
          playback_rate: 1,
          opacity: 1,
          transform: {},
          effects: [],
          transition_in: {},
          transition_out: { kind: "dissolve", duration_frames: 15 },
          audio_gain_db: 0,
          audio_fade_in_ms: 0,
          audio_fade_out_ms: 0,
          scene_id: null,
          chapter_id: null,
          narration_id: null,
          cue_id: null,
          metadata: {},
        },
      ],
    },
  ],
  subtitles: [],
  chapters: [],
};

const snapshot: VideoSnapshot = {
  project,
  readiness,
  timeline: {
    project,
    version: {
      id: "timeline-version-01",
      version_number: 3,
      status: "validated",
      fps_num: 30,
      fps_den: 1,
      time_base_num: 1,
      time_base_den: 30,
      width: 1920,
      height: 1080,
      duration_frames: 245,
      source_hash: "a".repeat(64),
      created_by: "api_user",
      note: "assembly",
      parent_version_id: null,
      created_at: "2026-12-10T10:10:00Z",
    },
    document: timelineDocument,
    findings: [],
    renderable: true,
  },
  scenes: {
    items: [
      {
        id: "scene-01",
        scene_key: "scene-01",
        title: "A dated document",
        order_index: 0,
        estimated_duration_seconds: 3,
        visual_category: "archival_document",
        visual_asset_id: "asset-01",
        visual_asset_type: "scene_clip",
        has_media: true,
        on_timeline: true,
      },
    ],
    total: 1,
  },
  subtitles: { segments: [], fps_num: 30, fps_den: 1, validation: null },
  renders: {
    items: [
      {
        id: "render-job-01",
        video_project_id: project.id,
        timeline_version_id: "timeline-version-01",
        scope: "final",
        status: "completed",
        progress: 1,
        attempts: 1,
        max_attempts: 2,
        cancel_requested: false,
        worker_id: "worker-01",
        error_code: null,
        error_report: null,
        config: {},
        idempotency_key: null,
        requested_by: "api_user",
        created_at: "2026-12-10T10:15:00Z",
        started_at: "2026-12-10T10:15:05Z",
        completed_at: "2026-12-10T10:16:00Z",
      },
    ],
    total: 1,
  },
  quality: {
    reports: [],
    findings: [
      {
        id: "finding-01",
        qa_report_id: null,
        video_project_id: project.id,
        severity: "warning",
        category: "visual",
        code: "manual_note",
        message: "Scene 2 title card needs one more beat.",
        start_frame: 75,
        end_frame: 165,
        evidence: null,
        finding_type: "manual",
        raised_by: "api_user",
        status: "open",
        created_at: "2026-12-10T10:17:00Z",
      },
    ],
    latest: { status: "passed", score: 0.92 },
  },
  packages: { items: [], total: 0 },
  approvals: { items: [], total: 0 },
  profiles: [
    {
      key: "youtube_1080p",
      name: "YouTube 1080p (final delivery)",
      scope: "final",
      width: 1920,
      height: 1080,
      fps_num: 30,
      fps_den: 1,
      video_codec: "libx264",
      audio_codec: "aac",
      container: "mp4",
      crf: 20,
      preset: "medium",
      burn_subtitles: false,
      is_default: true,
    },
  ],
  agent_analysis: null,
  capabilities: { ffmpeg: true },
};

const script: ScriptProject = {
  id: "script-project-01",
  proposal_id: "proposal-01",
  research_dossier_id: "dossier-01",
  title: "The Bounded Record",
  status: "approved",
  current_node: "completed",
  progress: 1,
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
    allow_model_processing: false,
  },
  research_readiness: "ready_for_script_development",
  research_cutoff_at: "2026-12-10T08:00:00Z",
  active_run_id: null,
  active_version_id: "script-version-01",
  version_number: 1,
  integrity_status: "PASS",
  created_at: "2026-12-10T08:00:00Z",
  updated_at: "2026-12-10T08:00:00Z",
};

function response(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function setupFetch(options?: { projectsExist?: boolean }) {
  const projectCreated = Boolean(options?.projectsExist);
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";

    if (url.includes("/api/v1/video/status")) return response(status);
    if (url.includes("/api/v1/video/projects") && url.includes("/timeline") && method === "PUT") {
      return response({ version: { ...snapshot.timeline.version, version_number: 4 }, findings: [], renderable: true });
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/timeline/versions/") && method === "POST") {
      return response({ version: snapshot.timeline.version, findings: [], renderable: true });
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/timeline/versions")) {
      return response({ items: [snapshot.timeline.version!], total: 1, revisions: [] });
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/timeline")) {
      return response(snapshot.timeline);
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/snapshot")) return response(snapshot);
    if (url.includes("/api/v1/video/projects") && url.includes("/readiness")) return response(readiness);
    if (url.includes("/api/v1/video/projects") && url.includes("/scenes")) return response(snapshot.scenes);
    if (url.includes("/api/v1/video/projects") && url.includes("/quality/findings") && method === "POST") {
      return response({ finding: {} }, 201);
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/quality")) return response(snapshot.quality);
    if (url.includes("/api/v1/video/projects") && url.includes("/renders") && method === "POST") {
      return response({ job: { ...snapshot.renders.items[0], id: "render-job-02", status: "queued", progress: 0 } }, 202);
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/renders")) {
      return response({ items: snapshot.renders.items, total: 1 });
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/deliverables") && method === "POST") {
      return response({ package: {} }, 201);
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/deliverables")) {
      return response(snapshot.packages);
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/approvals") && method === "POST") {
      const body = JSON.parse(String(init?.body ?? "{}")) as { note?: string; decision?: string };
      if (!body.note?.trim()) {
        return response({ error: { code: "note_required", message: "An explicit note is required." } }, 400);
      }
      return response({ approval: { decision: body.decision ?? "approved" }, project_status: "approved" }, 201);
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/approvals")) {
      return response(snapshot.approvals);
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/subtitles/generate") && method === "POST") {
      return response({ segments: [], sources: {}, version: snapshot.timeline.version });
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/analysis") && method === "POST") {
      return response({
        project_id: project.id,
        status: "passed",
        blocked_reason: "",
        agents: {
          editorial_assembly_director: {
            agent_id: "editorial_assembly_director",
            status: "passed",
            summary: "Assembly matches the approved script.",
            findings: [],
          },
        },
        findings: [],
        summary: { agents_run: 8 },
        analysed_at: "2026-12-10T10:20:00Z",
      });
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/clips") && method === "POST") {
      return response({ clip: {}, version: snapshot.timeline.version }, 201);
    }
    if (url.includes("/api/v1/video/projects") && url.includes("/clips")) {
      return response({ items: [], total: 0, version: snapshot.timeline.version });
    }
    if (url.includes("/api/v1/video/projects") && method === "POST") return response(project, 201);
    if (url.includes("/api/v1/video/projects")) {
      return response({
        items: projectCreated ? [project] : [project],
        total: 1,
        limit: 100,
        offset: 0,
      });
    }
    if (url.includes("/api/v1/scripts/projects")) return response({ items: [script], count: 1 });
    if (url.includes("/api/v1/visual/projects")) return response({ items: [{ id: "visual-project-01", title: "Visuals" }] });
    if (url.includes("/api/v1/audio/projects")) return response({ items: [{ id: "audio-project-01", title: "Audio" }] });
    return response({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

beforeEach(() => {
  setupFetch({ projectsExist: true });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Phase 7 Video Editing Studio", () => {
  it("loads the editing dashboard with readiness checks and agent analysis", async () => {
    render(<VideoEditingStudio />);
    expect(await screen.findByText("Professional Video Editing & Documentary Assembly")).toBeInTheDocument();
    expect(await screen.findByText("Approved script")).toBeInTheDocument();
    expect(screen.queryByText(/Blocked on:/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /Run eight-agent analysis/i }));
    expect(await screen.findByText("editorial_assembly_director")).toBeInTheDocument();
    expect(await screen.findByText(/Assembly matches the approved script/i)).toBeInTheDocument();
  });

  it("edits the timeline and persists a new immutable version on save", async () => {
    render(<VideoEditingStudio />);
    await screen.findByText("Professional Video Editing & Documentary Assembly");
    fireEvent.click(screen.getByRole("button", { name: "Timeline Editor" }));

    expect(await screen.findByText("Scene 1")).toBeInTheDocument();
    expect((await screen.findAllByText(/renderable/)).length).toBeGreaterThan(0);

    const label = await screen.findByLabelText("Label for Scene 1");
    fireEvent.change(label, { target: { value: "Scene 1 renamed" } });
    fireEvent.change(screen.getByLabelText("Version note"), {
      target: { value: "renamed opening scene" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save timeline/i }));

    await waitFor(() => {
      const putCall = fetchMockCalls().find(
        ([url, init]) => String(url).includes("/timeline") && init?.method === "PUT",
      );
      expect(putCall).toBeTruthy();
      const body = JSON.parse(String(putCall![1]?.body ?? "{}")) as {
        note: string;
        document: { tracks: { clips: { label: string }[] }[] };
      };
      expect(body.note).toBe("renamed opening scene");
      expect(body.document.tracks[0].clips[0].label).toBe("Scene 1 renamed");
    });
    expect(await screen.findByText(/Saved timeline version 4/)).toBeInTheDocument();
  });

  it("queues a final render from the rendering manager", async () => {
    render(<VideoEditingStudio />);
    await screen.findByText("Professional Video Editing & Documentary Assembly");
    fireEvent.click(screen.getByRole("button", { name: "Rendering Manager" }));

    expect((await screen.findAllByText(/YouTube 1080p/)).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: /Queue final YouTube 1080p/i }));
    expect(await screen.findByText(/Render queued \(final\)/)).toBeInTheDocument();
    expect(await screen.findByRole("progressbar", { name: /Progress for final render/i })).toBeInTheDocument();
  });

  it("requires an explicit human note before recording an approval", async () => {
    render(<VideoEditingStudio />);
    await screen.findByText("Professional Video Editing & Documentary Assembly");
    fireEvent.click(screen.getByRole("button", { name: "Final Review" }));

    expect(await screen.findByText(/Automated checks never approve/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Record decision/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/explicit note is required/i);
  });

  it("shows scenes with media and timeline placement status", async () => {
    render(<VideoEditingStudio />);
    await screen.findByText("Professional Video Editing & Documentary Assembly");
    fireEvent.click(screen.getByRole("button", { name: "Scenes" }));

    expect(await screen.findByText(/A dated document/)).toBeInTheDocument();
    expect(await screen.findByText("media ready")).toBeInTheDocument();
    expect(await screen.findByText("on timeline")).toBeInTheDocument();
  });
});

function fetchMockCalls(): [RequestInfo | URL, RequestInit | undefined][] {
  const mock = globalThis.fetch as unknown as { mock: { calls: [RequestInfo | URL, RequestInit | undefined][] } };
  return mock.mock.calls;
}
