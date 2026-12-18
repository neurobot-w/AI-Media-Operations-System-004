import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";

import IntelligenceConsole from "@/components/intelligence-console";
import { dashboardAuthRequired, isDashboardSessionValid, SESSION_COOKIE_NAME } from "@/lib/auth";

export const dynamic = "force-dynamic";

const sections = new Set([
  "opportunities",
  "competitors",
  "trends",
  "proposals",
  "research",
  "scripts",
  "visuals",
  "audio",
  "video",
  "shorts",
  "publishing",
  "growth",
  "sections",
  "reference",
  "storage",
  "runs",
  "settings",
]);

export default async function IntelligenceSectionPage({
  params,
}: {
  params: Promise<{ section: string }>;
}) {
  const { section } = await params;
  if (!sections.has(section)) notFound();

  if (dashboardAuthRequired()) {
    const cookieStore = await cookies();
    if (!isDashboardSessionValid(cookieStore.get(SESSION_COOKIE_NAME)?.value)) {
      redirect("/login");
    }
  }

  return <IntelligenceConsole section={section} />;
}
