// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => ({ value: "session" }) }),
}));
vi.mock("@/lib/auth", () => ({
  SESSION_COOKIE_NAME: "neuro_dashboard_session",
  isDashboardSessionValid: () => true,
}));

import { GET } from "@/app/api/backend/[...path]/route";

function call(path: string[], search = "") {
  const request = { headers: new Headers(), method: "GET", nextUrl: { search } } as never;
  return GET(request, { params: Promise.resolve({ path }) });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("backend proxy", () => {
  it("passes thumbnail file names with a dot and keeps the download header", async () => {
    const fetchMock = vi.fn(async () =>
      new Response("png", {
        headers: {
          "content-type": "image/png",
          "content-disposition": 'attachment; filename="thumbnail-long-1.png"',
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const response = await call(
      ["api", "v1", "video", "projects", "p1", "presentation", "thumbnail-long-1.png"],
      "?download=1",
    );
    expect(response.status).toBe(200);
    expect(response.headers.get("content-disposition")).toContain("thumbnail-long-1.png");
    const upstream = String((fetchMock.mock.calls[0] as unknown[])[0]);
    expect(upstream).toContain("/presentation/thumbnail-long-1.png?download=1");
  });

  it("still refuses dot-only segments", async () => {
    vi.stubGlobal("fetch", vi.fn());
    const response = await call(["api", "v1", "..", "secret"]);
    expect(response.status).toBe(404);
  });
});
