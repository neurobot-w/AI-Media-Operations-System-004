import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PublishQueuePanel } from "@/components/publish-queue-panel";

function response(data: unknown, status = 200): Response {
  return new Response(JSON.stringify({ data }), { status, headers: { "content-type": "application/json" } });
}

const queued = {
  id: "q1",
  platform: "youtube",
  platform_name: "YouTube",
  upload_url: "https://studio.youtube.com/",
  source_type: "longform",
  source_project_id: "vp1",
  source_clip_id: null,
  title: "The money trail",
  caption: "The money trail",
  thumbnail_name: null,
  publish_at: "2026-12-01T10:00:00Z",
  status: "ready",
  posted_url: null,
  posted_at: null,
  media_url: "/api/v1/publishing/planner/q1/media",
};

function setupFetch() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("/planner/platforms")) {
      return response({
        items: [
          { key: "youtube", name: "YouTube", upload_url: "https://studio.youtube.com/" },
          { key: "tiktok", name: "TikTok", upload_url: "https://www.tiktok.com/tiktokstudio/upload" },
        ],
      });
    }
    if (url.endsWith("/publishing/planner") && init?.method === "POST") {
      return response({ items: [queued] }, 201);
    }
    if (url.endsWith("/publishing/planner")) {
      return response({ items: [queued], ready: 1, scheduled: 0 });
    }
    if (url.includes("/publishing/content")) {
      return response({
        items: [
          {
            source_type: "longform",
            source_project_id: "vp1",
            source_clip_id: null,
            content_type: "documentary",
            title: "The money trail",
            approved: true,
            media_key: "video/vp1/master.mp4",
            duration_seconds: 57,
          },
        ],
      });
    }
    if (url.includes("/video/projects/vp1/presentation")) {
      return new Response(JSON.stringify({}), { status: 200, headers: { "content-type": "application/json" } });
    }
    return response({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("PublishQueuePanel", () => {
  beforeEach(() => {
    setupFetch();
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("shows a due post as ready with its download and upload links", async () => {
    render(<PublishQueuePanel />);
    expect(await screen.findByText("Ready to post")).toBeTruthy();
    expect(screen.getByText("Open YouTube").closest("a")?.getAttribute("href")).toBe("https://studio.youtube.com/");
    expect(screen.getByText("Video").closest("a")?.getAttribute("href")).toContain("/publishing/planner/q1/media");
  });

  it("adds the final video to the queue for the chosen platform", async () => {
    const fetchMock = setupFetch();
    render(<PublishQueuePanel />);
    fireEvent.click(await screen.findByRole("radio", { name: /The money trail/ }));
    await waitFor(() => expect((screen.getByRole("checkbox", { name: /YouTube/ }) as HTMLInputElement).checked).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: /Add to the schedule/ }));
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([url, init]) => String(url).endsWith("/publishing/planner") && init?.method === "POST");
      expect(call).toBeTruthy();
      const body = JSON.parse(String(call?.[1]?.body));
      expect(body.platforms).toEqual(["youtube"]);
      expect(body.source_project_id).toBe("vp1");
      expect(body.publish_at).toBeTruthy();
    });
  });
});
