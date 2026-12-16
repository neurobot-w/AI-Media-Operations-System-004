"use client";

import { Activity, AlertTriangle, ArrowDownRight, ArrowRight, Check, LoaderCircle, Orbit, Sparkles, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { ApiError, getProviders, testProvider } from "@/lib/api";
import type { ProviderName, ProviderStatus, ProviderTestResult, ProvidersResponse } from "@/lib/types";

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "The request could not be completed. Try again when the service is ready.";
}

function formatTime(value: string | null | undefined): string {
  if (!value) return "Not checked";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Not checked";
  return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(date);
}

function formatDuration(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return value < 1000 ? `${Math.round(value)} ms` : `${(value / 1000).toFixed(1)} s`;
}

function StatusDot({ status }: { status: string | null | undefined }) {
  const good = status === "available" || status === "ready" || status === "success";
  const bad = status === "unavailable" || status === "configuration_error" || status === "failed";
  return <span className={`status-dot ${good ? "is-good" : ""} ${bad ? "is-bad" : ""}`} aria-hidden="true" />;
}

const LABELS: Record<ProviderName, string> = { openai: "OpenAI", gemini: "Gemini", ollama: "Ollama" };

function ProviderCard({
  provider,
  routing,
  latestTest,
  busy,
  feedback,
  onTest,
}: {
  provider: ProviderStatus;
  routing: ProvidersResponse;
  latestTest: ProviderTestResult | null;
  busy: boolean;
  feedback: { provider: ProviderName; message: string } | null;
  onTest: (name: ProviderName) => void;
}) {
  const name = provider.provider;
  const isPrimary = name === routing.primary_provider;
  const isSecondary = name === routing.secondary_provider;
  const isFallback = name === routing.fallback_provider;
  const configured = provider.configuration_status === "configured";
  const availability = provider.availability_status;
  const Icon = name === "ollama" ? Orbit : Sparkles;
  const testResult = latestTest?.provider === name ? latestTest : null;

  return (
    <article className="provider-card" data-testid={`provider-${name}`}>
      <div className="provider-card-heading">
        <div className={`provider-logo provider-logo-${name}`}><Icon size={19} strokeWidth={1.7} /></div>
        <div className="provider-title-wrap">
          <div className="provider-title-line">
            <h3>{LABELS[name] ?? name}</h3>
            {isPrimary ? <span className="role-badge primary-badge">Primary</span> : null}
            {isSecondary ? <span className="role-badge">Secondary</span> : null}
            {isFallback ? <span className="role-badge fallback-badge">Fallback</span> : null}
            {!isPrimary && !isSecondary && !isFallback ? <span className="role-badge">Standby</span> : null}
          </div>
          <p>{configured ? "Credentials and model are configured" : "Configuration required before requests can run"}</p>
        </div>
        <StatusDot status={availability} />
      </div>
      <div className="provider-model-row">
        <span className="muted-label">Configured model</span>
        <code>{provider.model || "Not configured"}</code>
      </div>
      <div className="provider-state-row">
        <span className="provider-state-label"><StatusDot status={availability} /><span className="capitalize">{availability.replaceAll("_", " ")}</span></span>
        <span className="muted-label">Checked {formatTime(provider.last_checked_at)}</span>
      </div>
      {provider.last_error ? <div className="provider-error" role="status"><AlertTriangle size={14} />{provider.last_error}</div> : null}
      {testResult ? (
        <div className={`provider-result ${testResult.status === "success" ? "result-success" : "result-error"}`} role="status">
          {testResult.status === "success" ? <Check size={14} /> : <X size={14} />}
          <span>{testResult.status === "success" ? `Test succeeded in ${formatDuration(testResult.duration_ms)}${testResult.response_preview ? ` · “${testResult.response_preview}”` : ""}` : testResult.message}</span>
        </div>
      ) : null}
      {feedback?.provider === name && !testResult ? <div className="provider-error" role="status">{feedback.message}</div> : null}
      <button className="provider-test-button" disabled={busy} onClick={() => onTest(name)} type="button">
        {busy ? <LoaderCircle className="spin" size={15} /> : <Activity size={15} />}
        {busy ? "Testing provider…" : "Send test request"}
        {!busy ? <ArrowRight size={14} className="button-arrow" /> : null}
      </button>
    </article>
  );
}

export default function ProviderControls() {
  const [providers, setProviders] = useState<ProvidersResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState<ProviderName | null>(null);
  const [latestTest, setLatestTest] = useState<ProviderTestResult | null>(null);
  const [feedback, setFeedback] = useState<{ provider: ProviderName; message: string } | null>(null);

  const load = useCallback(async () => {
    try {
      setProviders(await getProviders());
      setLoadError(null);
    } catch (error) {
      setLoadError(errorMessage(error));
    }
  }, []);

  useEffect(() => {
    let mounted = true;
    void getProviders()
      .then((result) => { if (mounted) setProviders(result); })
      .catch((error: unknown) => { if (mounted) setLoadError(errorMessage(error)); });
    return () => { mounted = false; };
  }, []);

  async function handleTest(provider: ProviderName) {
    setBusy(provider);
    setLatestTest(null);
    setFeedback(null);
    try {
      const result = await testProvider(provider);
      setLatestTest(result);
      if (result.status === "failed") setFeedback({ provider, message: result.message });
    } catch (error) {
      setFeedback({ provider, message: errorMessage(error) });
    } finally {
      setBusy(null);
      await load();
    }
  }

  return (
    <section className="panel provider-panel" aria-labelledby="provider-heading" data-testid="provider-controls">
      <div className="section-heading">
        <div>
          <p className="eyebrow">MODEL OPERATIONS</p>
          <h2 id="provider-heading">AI provider control</h2>
          <p className="section-description">Provider availability is only confirmed after a manual test request.</p>
        </div>
        <div className="route-chip"><span className="route-dot" />{providers ? `${providers.primary_provider}${providers.secondary_provider ? ` → ${providers.secondary_provider}` : ""} → ${providers.fallback_provider ?? "no fallback"}` : "Routing data unavailable"}</div>
      </div>
      {loadError && !providers ? <div className="inline-error" role="alert"><AlertTriangle size={15} />{loadError}</div> : null}
      <div className="provider-grid">
        {(providers?.providers ?? []).map((provider) => (
          <ProviderCard
            busy={busy === provider.provider}
            feedback={feedback}
            key={provider.provider}
            latestTest={latestTest}
            onTest={(name) => void handleTest(name)}
            provider={provider}
            routing={providers as ProvidersResponse}
          />
        ))}
      </div>
      <div className="provider-panel-footer">
        <div className="fallback-note"><ArrowDownRight size={15} /><span>{providers ? `Fallback ${providers.fallback_enabled ? "enabled" : "disabled"}. Authentication and invalid-request errors do not silently switch providers.` : "Routing policy is unavailable until the backend responds."}</span></div>
        <span className="provider-tested">Last test: {providers?.last_test_provider ? `${providers.last_test_provider} · ${formatTime(providers.last_test_request_at)}` : "No test request recorded"}</span>
      </div>
    </section>
  );
}
