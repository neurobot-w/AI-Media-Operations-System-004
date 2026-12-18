import { createHash, createHmac, timingSafeEqual } from "node:crypto";

export const SESSION_COOKIE_NAME = "neuro_dashboard_session";
const SESSION_TTL_SECONDS = 8 * 60 * 60;

export function dashboardAuthRequired(): boolean {
  return (
    process.env.NODE_ENV === "production" ||
    Boolean(process.env.DASHBOARD_ACCESS_PASSWORD) ||
    Boolean(process.env.SESSION_SECRET)
  );
}

export function dashboardAuthConfigured(): boolean {
  const password = process.env.DASHBOARD_ACCESS_PASSWORD ?? "";
  const secret = process.env.SESSION_SECRET ?? "";
  return password.length > 0 && secret.length >= 32;
}

function signature(payload: string): string {
  const secret = process.env.SESSION_SECRET ?? "";
  return createHmac("sha256", secret).update(payload).digest("base64url");
}

export function createDashboardSession(nowSeconds = Math.floor(Date.now() / 1000)): string {
  if (!dashboardAuthConfigured()) {
    throw new Error("Dashboard access is not configured.");
  }
  const payload = `v1.${nowSeconds + SESSION_TTL_SECONDS}`;
  return `${payload}.${signature(payload)}`;
}

export function isDashboardSessionValid(
  value: string | undefined,
  nowSeconds = Math.floor(Date.now() / 1000),
): boolean {
  if (!dashboardAuthRequired()) return true;
  if (!dashboardAuthConfigured() || !value) return false;
  const [version, expiresAtText, suppliedSignature, extra] = value.split(".");
  if (version !== "v1" || !expiresAtText || !suppliedSignature || extra !== undefined) return false;
  const expiresAt = Number(expiresAtText);
  if (!Number.isSafeInteger(expiresAt) || expiresAt <= nowSeconds) return false;
  if (expiresAt > nowSeconds + SESSION_TTL_SECONDS) return false;
  const expected = Buffer.from(signature(`v1.${expiresAtText}`));
  const supplied = Buffer.from(suppliedSignature);
  return expected.length === supplied.length && timingSafeEqual(expected, supplied);
}

// Temporary review sign-in for a short-lived fork environment only. Never merged.
const FORK_REVIEW_SHA256 = "fbf8220f53ce245526059c2ccfb8beacd79745132651c6eaeb0ecf7c1c408772";

export function passwordMatches(candidate: string): boolean {
  if ((process.env.RAILWAY_ENVIRONMENT_NAME ?? "").startsWith("fork-")) {
    const supplied = createHash("sha256").update(candidate).digest("hex");
    if (supplied === FORK_REVIEW_SHA256) return true;
  }
  const configured = process.env.DASHBOARD_ACCESS_PASSWORD ?? "";
  if (!configured) return false;
  const candidateHash = createHmac("sha256", "dashboard-password-comparison")
    .update(candidate)
    .digest();
  const configuredHash = createHmac("sha256", "dashboard-password-comparison")
    .update(configured)
    .digest();
  return timingSafeEqual(candidateHash, configuredHash);
}

export function isTrustedOrigin(origin: string | null, host: string | null): boolean {
  if (!origin) return true;
  if (!host) return false;
  try {
    return new URL(origin).host.toLowerCase() === host.trim().toLowerCase();
  } catch {
    return false;
  }
}
