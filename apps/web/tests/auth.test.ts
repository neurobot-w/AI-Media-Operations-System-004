import { afterEach, describe, expect, it, vi } from "vitest";

import {
  createDashboardSession,
  dashboardAuthConfigured,
  dashboardAuthRequired,
  isDashboardSessionValid,
  isTrustedOrigin,
  passwordMatches,
} from "@/lib/auth";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("dashboard session protection", () => {
  it("signs, verifies, expires, and rejects a modified session cookie", () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("DASHBOARD_ACCESS_PASSWORD", "strong-password");
    vi.stubEnv("SESSION_SECRET", "s".repeat(48));
    const now = 1_800_000_000;
    const session = createDashboardSession(now);

    expect(dashboardAuthRequired()).toBe(true);
    expect(dashboardAuthConfigured()).toBe(true);
    expect(isDashboardSessionValid(session, now + 5)).toBe(true);
    expect(isDashboardSessionValid(session, now + 8 * 60 * 60)).toBe(false);
    expect(isDashboardSessionValid(`${session}x`, now + 5)).toBe(false);
    expect(passwordMatches("strong-password")).toBe(true);
    expect(passwordMatches("wrong-password")).toBe(false);
  });

  it("fails closed when production credentials are missing", () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("DASHBOARD_ACCESS_PASSWORD", "");
    vi.stubEnv("SESSION_SECRET", "");

    expect(dashboardAuthRequired()).toBe(true);
    expect(dashboardAuthConfigured()).toBe(false);
    expect(isDashboardSessionValid(undefined)).toBe(false);
  });
});

describe("login origin checks", () => {
  it("accepts same-host origins and requests without an origin", () => {
    expect(isTrustedOrigin("http://localhost:3000", "localhost:3000")).toBe(true);
    expect(isTrustedOrigin("https://app.example.railway.app", "app.example.railway.app")).toBe(
      true,
    );
    expect(isTrustedOrigin(null, "localhost:3000")).toBe(true);
  });

  it("rejects cross-host origins, port mismatches, malformed URLs, and missing hosts", () => {
    expect(isTrustedOrigin("http://evil.example", "localhost:3000")).toBe(false);
    expect(isTrustedOrigin("http://localhost:3001", "localhost:3000")).toBe(false);
    expect(isTrustedOrigin("not-a-url", "localhost:3000")).toBe(false);
    expect(isTrustedOrigin("http://localhost:3000", null)).toBe(false);
  });
});
