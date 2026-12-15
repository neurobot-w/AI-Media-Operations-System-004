import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import Dashboard from "@/components/dashboard";
import { dashboardAuthRequired, isDashboardSessionValid, SESSION_COOKIE_NAME } from "@/lib/auth";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  if (dashboardAuthRequired()) {
    const cookieStore = await cookies();
    if (!isDashboardSessionValid(cookieStore.get(SESSION_COOKIE_NAME)?.value)) {
      redirect("/login");
    }
  }
  return <Dashboard />;
}
