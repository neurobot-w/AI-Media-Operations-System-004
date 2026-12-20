import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ShortFormStudio from "@/components/short-form-studio";
import type { ClipSource, FinishedClip } from "@/lib/shorts-api";

const film: ClipSource = {
  video_project_id: "video-01",
  title: "The empty lighthouse",
  origin: "studio",
  status: "ready",
  detail: "",
  duration_seconds: 612,
  width: 1920,
  height: 1080,
  short_project_id: null,
  created_at: "2026-12-10T10:00:00Z",
};

const uploaded: ClipSource = {
  ...film,
  video_project_id: "video-02",
  title: "Conference talk",
  origin: "upload",
  status: "preparing",
  detail: "Listening to the video.",
};

const clip: FinishedClip = {
  clip_id: "clip-01",
  job_id: "job-01",
  label: "opportunity-001",
  hook: "Nobody believed the lighthouse was empty.",
  status: "human_review",
  duration_seconds: 42,
  review: "pass",
  review_summary: null,
  video_url: "/api/v1/shorts/renders/job-01/output",
  created_at: "2026-12-10T10:05:00Z",
};

function response(data: unknown, status = 200): Response {
  return new Response(JSON.stringify({ data }), { status, headers: { "Content-Type": "application/json" } });
}

function setupFetch() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("/shorts/sources")) return response([film, uploaded]);
    if (url.includes("/shorts/caption-styles")) {
      return response([
        { key: "auto", label: "Automatic", about: "The system picks." },
        { key: "bold_pop", label: "Bold pop", about: "Big white capitals." },
      ]);
    }
    if (url.includes("/shorts/platforms/profiles")) {
      return response([
        { platform_key: "youtube_shorts", name: "YouTube Shorts" },
        { platform_key: "tiktok", name: "TikTok" },
      ]);
    }
    if (url.includes("/shorts/clip") && init?.method === "POST") {
      return response({ project_id: "short-01", run_id: "run-01", status: "running" }, 202);
    }
    if (url.includes("/shorts/runs/run-01")) {
      return response({ id: "run-01", status: "completed", error: null, progress: { done: 8, total: 8, stage: "Done" } });
    }
    if (url.includes("/shorts/clips/clip-01") && init?.method === "DELETE") {
      return response({ deleted: "clip-01" });
    }
    if (url.includes("/shorts/projects/short-01/results")) {
      return response({ project_id: "short-01", config: {}, clips: [clip, { ...clip, clip_id: "clip-02", job_id: "job-02" }] });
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
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("Short-Form Studio", () => {
  it("lists finished and uploaded videos without asking for an id", async () => {
    render(<ShortFormStudio />);
    expect(await screen.findByText("The empty lighthouse")).toBeInTheDocument();
    expect(screen.getByText("Conference talk")).toBeInTheDocument();
    expect(screen.getByText("Getting ready")).toBeInTheDocument();
    expect(screen.getByText("Upload a video")).toBeInTheDocument();
    expect(screen.queryByText(/Phase 7/)).not.toBeInTheDocument();
    expect(screen.getAllByTestId("clip-source")[0]).toHaveAttribute("aria-pressed", "true");
  });

  it("orders the clips with the chosen options and shows them when done", async () => {
    const fetchMock = setupFetch();
    render(<ShortFormStudio />);
    await screen.findByText("The empty lighthouse");
    fireEvent.click(screen.getByRole("button", { name: "More clips" }));
    fireEvent.click(await screen.findByRole("button", { name: /Bold pop/ }));
    fireEvent.click(screen.getByRole("button", { name: "30–60 s" }));
    fireEvent.click(await screen.findByRole("button", { name: "TikTok" }));
    fireEvent.click(screen.getByRole("button", { name: "Make 4 clips" }));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([url, init]) => String(url).includes("/shorts/clip") && init?.method === "POST");
      expect(call).toBeDefined();
      expect(JSON.parse(String(call?.[1]?.body))).toEqual({
        video_project_id: "video-01",
        clip_count: 4,
        caption_style: "bold_pop",
        min_seconds: 30,
        max_seconds: 60,
        platform: "tiktok",
      });
    });
    expect(await screen.findByTestId("clip-progress")).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByTestId("finished-clip")).toHaveLength(2), { timeout: 8000 });
    expect(screen.getByText("Your 2 clips are ready.")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /Download/ })[0]).toHaveAttribute(
      "href",
      "/api/backend/api/v1/shorts/renders/job-01/output",
    );

    vi.stubGlobal("confirm", () => true);
    fireEvent.click(screen.getByRole("button", { name: "Delete clip 1" }));
    await waitFor(() => expect(screen.getAllByTestId("finished-clip")).toHaveLength(1));
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) => String(url).includes("/shorts/clips/clip-01") && init?.method === "DELETE",
      ),
    ).toBe(true);
    expect(screen.getByText("Clip deleted.")).toBeInTheDocument();
  }, 15000);

  it("will not start on a video that is still being prepared", async () => {
    render(<ShortFormStudio />);
    fireEvent.click(await screen.findByText("Conference talk"));
    expect(screen.getByRole("button", { name: /Make 3 clips/ })).toBeDisabled();
    expect(screen.getByText(/still getting ready/)).toBeInTheDocument();
  });
});
