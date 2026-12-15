import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AudioProductionStudio from "@/components/audio-production-studio";
import type {
  AudioJob,
  AudioNarration,
  AudioProject,
  AudioProjectSnapshot,
  AudioStatusResponse,
  AudioStyle,
  AudioVoiceProfile,
  ScriptProject,
} from "@/lib/types";

const script: ScriptProject = {
  id: "script-project-01",
  proposal_id: "proposal-01",
  research_dossier_id: "dossier-01",
  title: "The Documentary Question",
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

const audioProject: AudioProject = {
  id: "audio-project-01",
  script_project_id: script.id,
  script_version_id: "script-version-01",
  visual_project_id: null,
  owner_id: null,
  title: "The Documentary Question",
  status: "draft",
  active_style_version_id: "audio-style-01",
  selected_voice_profile_id: null,
  master_asset_id: null,
  settings: {
    sample_rate: 48000,
    bit_depth: 24,
    target_loudness_lufs: -16,
    true_peak_dbtp: -1.5,
    loudness_range_lu: 11,
    mp3_bitrate: "192k",
  },
  project_metadata: { phase: 6 },
  mix_metadata: {},
  timeline_version: 0,
  max_project_cost_usd: null,
  last_error: null,
  created_at: "2026-12-10T09:00:00Z",
  updated_at: "2026-12-10T09:00:00Z",
};

const voiceProfile: AudioVoiceProfile = {
  id: "voice-profile-01",
  audio_project_id: audioProject.id,
  version_number: 1,
  status: "active",
  provider: "openai_tts",
  voice_id: "alloy",
  model_id: "gpt-4o-mini-tts",
  name: "Alloy",
  language: "en",
  accent: "unspecified",
  age_range: "",
  gender_description: "",
  direction: "Measured documentary delivery.",
  provenance: "provider_voice",
  rights_status: "unverified",
  consent_documented: false,
  likeness_rights_documented: false,
  rights_details: {},
  voice_parameters: {},
  intended_platforms: [],
  is_cloned: false,
  license_plan: "unknown",
  created_at: "2026-12-10T09:05:00Z",
  approved_at: null,
  updated_at: "2026-12-10T09:05:00Z",
};

const narration: AudioNarration = {
  id: "narration-01",
  audio_project_id: audioProject.id,
  source_narration_block_id: "narration-block-01",
  chapter_id: "script-chapter-01",
  chapter_number: 1,
  block_number: 1,
  scene_id: null,
  text: "On 28 June 1914, the record described a documented event.",
  delivery_notes: "Measured and clear.",
  prepared_text: "On the twenty-eighth of June, nineteen fourteen, the record described an event.",
  source_asset_ids: [],
  sequence_order: 0,
  status: "draft",
  generation_attempts: 0,
  generated_asset_id: null,
  approved_asset_id: null,
  voice_profile_id: null,
  provider: null,
  model_id: null,
  duration_seconds: null,
  alignment_data: [],
  preparation_metadata: {},
  generation_metadata: {},
  last_error_code: null,
  reviewed_by: null,
  reviewed_at: null,
  review_notes: "",
  created_at: "2026-12-10T09:00:00Z",
  updated_at: "2026-12-10T09:00:00Z",
};

const style: AudioStyle = {
  id: "audio-style-01",
  audio_project_id: audioProject.id,
  version_number: 1,
  status: "draft",
  style_bible: { originality_note: "Original sound; do not copy existing productions." },
  revision_note: "",
  style_hash: "a".repeat(64),
  created_at: "2026-12-10T09:02:00Z",
  approved_at: null,
};

const queuedJob: AudioJob = {
  id: "audio-job-01",
  audio_project_id: audioProject.id,
  job_type: "narration_generation",
  status: "queued",
  result: {},
  idempotency_key: null,
  requested_by: null,
  priority: 0,
  attempts: 0,
  max_attempts: 2,
  scheduled_at: "2026-12-10T09:10:00Z",
  worker_id: null,
  heartbeat_at: null,
  locked_until: null,
  cancel_requested: false,
  error_code: null,
  error_message: null,
  estimated_cost_usd: null,
  actual_cost_usd: null,
  created_at: "2026-12-10T09:10:00Z",
  started_at: null,
  completed_at: null,
  updated_at: "2026-12-10T09:10:00Z",
};

const audioStatus: AudioStatusResponse = {
  providers: {
    openai_tts: {
      configured: true,
      model_id: "gpt-4o-mini-tts",
      capabilities: { tts: true },
      health_status: "configured_not_live_tested",
      last_success_at: null,
      last_error_category: null,
      live_tested: false,
    },
  },
  processing: { ffmpeg: true },
  generation_enabled: true,
  worker_enabled: true,
  max_duration_seconds: 7200,
  commercial_approval_requires_rights_evidence: true,
  unknown_provider_cost_confirmation_required: true,
};

function makeSnapshot(withTimeline: boolean): AudioProjectSnapshot {
  return {
    project: audioProject,
    narrations: [narration],
    timeline: withTimeline
      ? [
          {
            id: "timeline-01",
            audio_project_id: audioProject.id,
            audio_asset_id: "asset-01",
            narration_id: narration.id,
            cue_id: null,
            track_type: "narration",
            start_seconds: 0,
            end_seconds: 12,
            gain_db: 0,
            pan: 0,
            fade_in_seconds: 0.2,
            fade_out_seconds: 0.3,
            position: 0,
            status: "active",
            metadata_json: {},
            created_at: "2026-12-10T09:20:00Z",
            updated_at: "2026-12-10T09:20:00Z",
          },
        ]
      : [],
    cues: [],
    assets: [],
    voice_profiles: [voiceProfile],
    pronunciations: [],
    rights_records: [],
    jobs: [],
    stems: [],
    styles: [style],
    quality_reviews: [],
    phase_integration: { phase4_narration_block_count: 1 },
  };
}

function response(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function setupFetch(options?: { projectsExist?: boolean; withTimeline?: boolean }) {
  let projectCreated = Boolean(options?.projectsExist);
  const snapshot = makeSnapshot(Boolean(options?.withTimeline));
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (url.includes("/api/v1/audio/status")) return response(audioStatus);
    if (url.includes("/api/v1/scripts/projects")) {
      return response({ items: [script], count: 1, limit: 100, offset: 0 });
    }
    if (url.includes("/api/v1/audio/projects/") && method === "POST") {
      if (url.includes("/style/approve")) {
        return response({ ...style, status: "approved", approved_at: "2026-12-10T09:30:00Z" });
      }
      if (url.endsWith("/style")) return response(style, 201);
      if (url.includes("/generate")) return response(queuedJob, 202);
      if (url.includes("/prepare")) return response({ status: "prepared" });
      if (url.includes("/mix")) return response({ ...queuedJob, job_type: "mix" }, 202);
      return response(queuedJob, 202);
    }
    if (url.includes("/api/v1/audio/projects/") && method === "GET") {
      return response(snapshot);
    }
    if (url.includes("/api/v1/audio/projects") && method === "POST") {
      projectCreated = true;
      return response(audioProject, 201);
    }
    if (url.includes("/api/v1/audio/projects")) {
      return response({
        items: projectCreated ? [audioProject] : [],
        total: projectCreated ? 1 : 0,
      });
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

describe("Phase 6 Audio Production Studio", () => {
  it("creates an audio project from an approved script and shows the gated board", async () => {
    const fetchMock = setupFetch();
    render(<AudioProductionStudio />);

    expect(await screen.findByText("Start from an approved script")).toBeInTheDocument();
    expect(
      screen.getByText(/can only be created from a human-approved active Phase 4 script/i),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Create audio project" }));

    await waitFor(() => {
      const createCall = fetchMock.mock.calls.find(
        ([url, init]) => String(url).endsWith("/api/v1/audio/projects") && init?.method === "POST",
      );
      expect(createCall).toBeDefined();
      expect(JSON.parse(String(createCall?.[1]?.body))).toEqual({
        script_project_id: script.id,
      });
    });

    expect(await screen.findByText("Sound style bible")).toBeInTheDocument();
    expect(screen.getByText("Voice casting & audition")).toBeInTheDocument();
    expect(screen.getByText("Programme master approval")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /queue mix/i })).toBeDisabled();
    expect(
      screen.getByText(/The audio worker is disabled in this environment|No audio jobs queued/i),
    ).toBeInTheDocument();
  });

  it("keeps narration generation behind voice selection and unknown-cost confirmation", async () => {
    const fetchMock = setupFetch({ projectsExist: true });
    render(<AudioProductionStudio />);

    const row = (await screen.findByText("Chapter 1 · block 1")).closest("article");
    expect(row).not.toBeNull();
    const generateButton = within(row as HTMLElement).getByRole("button", { name: "Generate" });
    expect(generateButton).toBeDisabled();

    fireEvent.change(screen.getByLabelText(/Active voice profile/i), {
      target: { value: voiceProfile.id },
    });
    expect(generateButton).toBeDisabled();

    fireEvent.click(screen.getByLabelText(/narration generation may incur/i));
    expect(generateButton).toBeEnabled();

    fireEvent.click(generateButton);

    await waitFor(() => {
      const generateCall = fetchMock.mock.calls.find(([url]) =>
        String(url).includes("/narrations/narration-01/generate"),
      );
      expect(generateCall).toBeDefined();
      expect(JSON.parse(String(generateCall?.[1]?.body))).toEqual(
        expect.objectContaining({
          voice_profile_id: voiceProfile.id,
          confirm_unknown_cost: true,
          force_regenerate: false,
        }),
      );
    });
    expect(
      await screen.findByText(/Narration generation queued/i),
    ).toBeInTheDocument();
  });

  it("parses free-text style preferences and approves only a draft style", async () => {
    const fetchMock = setupFetch({ projectsExist: true, withTimeline: true });
    render(<AudioProductionStudio />);

    expect(await screen.findByRole("button", { name: /Approve style/i })).toBeEnabled();
    expect(screen.getByRole("button", { name: /queue mix/i })).toBeEnabled();

    fireEvent.change(screen.getByLabelText(/Style preferences/i), {
      target: { value: "Restrained documentary sound" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate revised draft/i }));

    await waitFor(() => {
      const styleCall = fetchMock.mock.calls.find(
        ([url, init]) => String(url).endsWith("/style") && init?.method === "POST",
      );
      expect(styleCall).toBeDefined();
      expect(JSON.parse(String(styleCall?.[1]?.body))).toEqual(
        expect.objectContaining({
          preferences: { operator_note: "Restrained documentary sound" },
        }),
      );
    });

    expect(await screen.findByText(/Sound style draft generated/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Approve style/i }));
    await waitFor(() => {
      const approveCall = fetchMock.mock.calls.find(([url]) =>
        String(url).includes("/style/approve"),
      );
      expect(approveCall).toBeDefined();
      expect(JSON.parse(String(approveCall?.[1]?.body))).toEqual(
        expect.objectContaining({ approved: true }),
      );
    });
    expect(await screen.findByText(/Sound style approved/i)).toBeInTheDocument();
  });
});
