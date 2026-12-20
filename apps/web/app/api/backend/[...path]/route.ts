import { cookies } from "next/headers";
import { NextRequest, NextResponse } from "next/server";

import { isDashboardSessionValid, SESSION_COOKIE_NAME } from "@/lib/auth";

export const runtime = "nodejs";
export const maxDuration = 900;

type RouteContext = { params: Promise<{ path: string[] }> };

function error(status: number, code: string, message: string): NextResponse {
  return NextResponse.json({ error: { code, message } }, { status });
}

async function proxy(request: NextRequest, context: RouteContext): Promise<Response> {
  const cookieStore = await cookies();
  if (!isDashboardSessionValid(cookieStore.get(SESSION_COOKIE_NAME)?.value)) {
    return error(401, "dashboard_auth_required", "Sign in to access system operations.");
  }

  const { path } = await context.params;
  if (
    path.length < 3 ||
    path[0] !== "api" ||
    path[1] !== "v1" ||
    // Dots are allowed (file names such as thumbnail-long-1.png) but never a
    // segment made only of dots, so the path cannot climb out of /api/v1.
    path.some((segment) => !/^[a-zA-Z0-9_.-]+$/.test(segment) || /^\.+$/.test(segment))
  ) {
    return error(404, "route_not_found", "The requested backend route is not available.");
  }

  const backendUrl =
    process.env.BACKEND_API_URL ||
    (process.env.NODE_ENV === "production" ? "" : "http://127.0.0.1:8000");
  if (!backendUrl) {
    return error(503, "backend_not_configured", "The backend service URL is not configured.");
  }
  if (process.env.NODE_ENV === "production" && !process.env.ADMIN_API_TOKEN) {
    return error(503, "admin_protection_not_configured", "Backend administrative protection is not configured.");
  }

  let upstream: URL;
  try {
    const base = new URL(backendUrl);
    upstream = new URL(path.map(encodeURIComponent).join("/"), `${base.origin}/`);
    upstream.search = request.nextUrl.search;
  } catch {
    return error(503, "backend_not_configured", "The backend service URL is invalid.");
  }

  const headers = new Headers();
  const accept = request.headers.get("accept");
  const contentType = request.headers.get("content-type");
  const requestId = request.headers.get("x-request-id");
  const idempotencyKey = request.headers.get("idempotency-key");
  if (accept) headers.set("accept", accept);
  if (contentType) headers.set("content-type", contentType);
  if (requestId) headers.set("x-request-id", requestId);
  if (idempotencyKey) headers.set("idempotency-key", idempotencyKey);
  // Audio uploads describe themselves in headers (filename, voice name, consent, clone);
  // dropping them made every voice save look like "no consent" to the API.
  for (const name of [
    "x-audio-filename",
    "x-voice-name",
    "x-voice-consent",
    "x-voice-clone",
    "x-reference-filename",
    "x-reference-title",
    "x-reference-source-url",
    "x-reference-url-offset",
    "x-shorts-filename",
    "x-shorts-title",
    "x-material-filename",
    "x-material-note",
    "x-material-rights",
    "x-material-credit",
    "x-material-section",
  ]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  // Players seek with Range requests; without this a preview cannot be scrubbed.
  const range = request.headers.get("range");
  if (range && request.method === "GET") headers.set("range", range);
  if (process.env.ADMIN_API_TOKEN) headers.set("x-admin-token", process.env.ADMIN_API_TOKEN);

  // Reference videos can be hundreds of megabytes: stream them through instead of
  // buffering, and give the upload time to finish.
  // Uploads are passed through as a stream, never buffered here.
  const streamed =
    request.method === "POST" &&
    (path.join("/") === "api/v1/reference/videos" ||
      path.join("/") === "api/v1/shorts/sources/upload" ||
      (path.at(-1) === "materials" && path.join("/").startsWith("api/v1/sections/productions/")));
  // Rendered previews, stems and films are read for as long as they play.
  const media = request.method === "GET" && path.includes("files");
  try {
    const upstreamResponse = await fetch(upstream, {
      method: request.method,
      headers,
      body:
        request.method === "GET" || request.method === "HEAD"
          ? undefined
          : streamed
            ? request.body
            : await request.arrayBuffer(),
      ...(streamed ? { duplex: "half" } : {}),
      cache: "no-store",
      redirect: "manual",
      // Autopilot calls plan a whole phase (search, download, queue renders) before they
      // answer; cutting them at 20 s left half-built visual projects behind.
      signal: AbortSignal.timeout(
        streamed || media ? 900_000 : path.at(-1) === "autopilot" ? 180_000 : 20_000,
      ),
    } as RequestInit);
    const responseHeaders = new Headers();
    for (const name of [
      "content-type",
      "cache-control",
      "content-disposition",
      "content-length",
      "content-range",
      "accept-ranges",
      "x-request-id",
      "retry-after",
    ]) {
      const value = upstreamResponse.headers.get(name);
      if (value) responseHeaders.set(name, value);
    }
    return new Response(upstreamResponse.body, {
      status: upstreamResponse.status,
      headers: responseHeaders,
    });
  } catch {
    return error(503, "backend_unavailable", "The backend could not be reached. Check its readiness and try again.");
  }
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
