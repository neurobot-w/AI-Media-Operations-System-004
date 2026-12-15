import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { isDashboardSessionValid, SESSION_COOKIE_NAME } from "@/lib/auth";
import LoginForm from "@/components/login-form";

export const dynamic = "force-dynamic";

export default async function LoginPage() {
  const cookieStore = await cookies();
  if (isDashboardSessionValid(cookieStore.get(SESSION_COOKIE_NAME)?.value)) {
    redirect("/");
  }
  return <LoginForm />;
}
