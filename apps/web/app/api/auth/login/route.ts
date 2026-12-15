import { cookies } from "next/headers";
import { NextRequest, NextResponse } from "next/server";

import {
  createDashboardSession,
  dashboardAuthConfigured,
  dashboardAuthRequired,
  isTrustedOrigin,
  passwordMatches,
  SESSION_COOKIE_NAME,
} from "@/lib/auth";

export const runtime = "nodejs";

export async function POST(request: NextRequest): Promise<NextResponse> {
  const origin = request.headers.get("origin");
  const host = request.headers.get("host") ?? request.nextUrl.host;
  if (!isTrustedOrigin(origin, host)) {
    return NextResponse.json({ error: "Request origin was rejected." }, { status: 403 });
  }

  if (!dashboardAuthRequired()) {
    return NextResponse.json({ authenticated: true });
  }
  if (!dashboardAuthConfigured()) {
    return NextResponse.json(
      { error: "Dashboard access is not configured on this deployment." },
      { status: 503 },
    );
  }

  let password: unknown;
  try {
    const body: unknown = await request.json();
    password = typeof body === "object" && body !== null && "password" in body
      ? (body as { password?: unknown }).password
      : undefined;
  } catch {
    return NextResponse.json({ error: "Provide a valid password." }, { status: 400 });
  }
  if (typeof password !== "string" || password.length > 512 || !passwordMatches(password)) {
    return NextResponse.json({ error: "The password was not accepted." }, { status: 401 });
  }

  const session = createDashboardSession();
  const secure = process.env.NODE_ENV === "production";
  const cookieStore = await cookies();
  cookieStore.set(SESSION_COOKIE_NAME, session, {
    httpOnly: true,
    secure,
    sameSite: "strict",
    path: "/",
    maxAge: 8 * 60 * 60,
  });
  return NextResponse.json({ authenticated: true });
}
