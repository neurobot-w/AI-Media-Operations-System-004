import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PostizPanel } from "@/components/postiz-panel";

function response(data: unknown, status = 200): Response {
  return new Response(JSON.stringify({ data }), { status, headers: { "content-type": "application/json" } });
}

function setupFetch() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("/postiz/status")) {
      return response({ configured: true, connected: true, api_url: "https://api.postiz.com/public/v1", message: null });
    }
    if (url.includes("/postiz/channels")) {
      return response({
        items: [
          { id: "yt1", name: "Docs Channel", platform: "youtube", picture: null, profile: null, disabled: false, reconnect: false, needs_target: false },
          { id: "li1", name: "Docs Page", platform: "linkedin-page", picture: null, profile: null, disabled: false, reconnect: false, needs_target: false },
        ],
      });
    }
    if (url.includes("/postiz/posts") && init?.method === "POST") {
      return response({ posts: [{ postId: "p1" }], channels: ["Docs Channel"], when: "now", publish_at: "2026-12-17T10:00:00Z" }, 201);
    }
    if (url.includes("/postiz/posts")) {
      return response({
        items: [
          {
            id: "p0",
            content: "Last week's short",
            publish_date: "2026-12-20T10:00:00Z",
            state: "QUEUE",
            url: null,
            error: null,
            channel: { id: "yt1", name: "Docs Channel", platform: "youtube", picture: null },
          },
        ],
      });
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
    return response({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("PostizPanel", () => {
  beforeEach(() => {
    setupFetch();
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("posts the final video to the chosen Postiz channels", async () => {
    const fetchMock = setupFetch();
    render(<PostizPanel />);
    expect(await screen.findByText("The money trail")).toBeInTheDocument();
    expect(await screen.findByText("Last week's short")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /The money trail/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Docs Channel/ }));
    fireEvent.click(screen.getByRole("button", { name: /Post now to 1 channel/ }));
    await waitFor(() => expect(screen.getByText(/Sent to Docs Channel/)).toBeInTheDocument());
    const call = fetchMock.mock.calls.find(([url, init]) => String(url).includes("/postiz/posts") && init?.method === "POST");
    const body = JSON.parse(String(call?.[1]?.body));
    expect(body).toMatchObject({ source_project_id: "vp1", channel_ids: ["yt1"], when: "now", title: "The money trail" });
  });
});
