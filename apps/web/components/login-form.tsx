"use client";

import { FormEvent, useState } from "react";
import { ArrowRight, Fingerprint, Orbit } from "lucide-react";
import { useRouter } from "next/navigation";

export default function LoginForm() {
  const router = useRouter();
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      const payload = (await response.json()) as { error?: string };
      if (!response.ok) {
        setError(payload.error ?? "Access could not be verified.");
        return;
      }
      router.replace("/");
    } catch {
      setError("The sign-in request could not be completed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login-shell">
      <section className="login-card" aria-labelledby="login-heading">
        <div className="login-brand-mark"><Orbit size={25} strokeWidth={1.7} /></div>
        <p className="eyebrow">NEURO / DOCUMENTARY AI</p>
        <h1 id="login-heading">Private system access</h1>
        <p className="login-copy">Sign in with the dashboard access password configured by your system administrator.</p>
        <form onSubmit={submit} className="login-form">
          <label htmlFor="dashboard-password">Access password</label>
          <div className="password-field">
            <Fingerprint size={17} aria-hidden="true" />
            <input
              autoComplete="current-password"
              id="dashboard-password"
              name="password"
              onChange={(event) => setPassword(event.target.value)}
              required
              type="password"
              value={password}
            />
          </div>
          {error ? <p className="login-error" role="alert">{error}</p> : null}
          <button className="login-submit" disabled={busy} type="submit">
            {busy ? "Verifying access…" : "Enter dashboard"}
            <ArrowRight size={17} />
          </button>
        </form>
        <p className="login-footnote">Session access is signed, time-limited and stored in an HTTP-only cookie.</p>
      </section>
    </main>
  );
}
