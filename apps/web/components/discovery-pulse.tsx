"use client";

import { LoaderCircle, Radar, RefreshCw, TriangleAlert } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { getDiscoveryRun, refreshDiscovery } from "@/lib/api";
import type { DiscoveryRun } from "@/lib/types";

const POLL_MS = 5000;
const ACTIVE = new Set(["queued", "running"]);

function stageLabel(node: string | null): string {
  if (!node) return "Queued for the research worker";
  const labels: Record<string, string> = {
    initialize: "Preparing the niche",
    profile_niche: "Profiling the niche",
    plan_queries: "Planning fresh searches",
    collect_sources: "Searching the web and news",
    cluster_topics: "Grouping stories into topics",
    analyze_trends: "Reading momentum",
    analyze_competitors: "Checking competitors",
    score_opportunities: "Scoring opportunities",
    generate_proposals: "Writing proposals",
    quality_check: "Checking quality",
    finalize: "Finishing up",
  };
  return labels[node] ?? node.replaceAll("_", " ");
}

/**
 * Starts a discovery run for the active niche when the page opens (the API
 * reuses a recent or running one) and on demand, then follows it and reloads
 * the page's lists when fresh opportunities land.
 */
export function DiscoveryPulse() {
  const [run, setRun] = useState<DiscoveryRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const announced = useRef<string | null>(null);

  const start = useCallback(async (force: boolean) => {
    setStarting(true);
    setError(null);
    try {
      setRun(await refreshDiscovery({ force }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not start a discovery run.");
    } finally {
      setStarting(false);
    }
  }, []);

  useEffect(() => {
    const initial = window.setTimeout(() => void start(false), 0);
    const onRefresh = () => void start(true);
    const onNiche = () => {
      announced.current = null;
      void start(false);
    };
    window.addEventListener("discovery-refresh", onRefresh);
    window.addEventListener("niche-switched", onNiche);
    return () => {
      window.clearTimeout(initial);
      window.removeEventListener("discovery-refresh", onRefresh);
      window.removeEventListener("niche-switched", onNiche);
    };
  }, [start]);

  const runId = run?.id;
  const active = run ? ACTIVE.has(run.status) : false;
  useEffect(() => {
    if (!runId || !active) return;
    const timer = window.setInterval(() => {
      void getDiscoveryRun(runId)
        .then((detail) => setRun(detail.run))
        .catch(() => undefined);
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [runId, active]);

  useEffect(() => {
    if (!run || ACTIVE.has(run.status) || announced.current === run.id) return;
    announced.current = run.id;
    window.dispatchEvent(new CustomEvent("intelligence-refresh"));
  }, [run]);

  const failed = run && (run.status === "failed" || run.status === "partial");
  return (
    <section className="discovery-pulse" data-testid="discovery-pulse" data-state={run?.status ?? "idle"}>
      <div className="discovery-pulse-icon">
        {active || starting ? <LoaderCircle className="spin" size={18} /> : failed ? <TriangleAlert size={18} /> : <Radar size={18} />}
      </div>
      <div className="discovery-pulse-copy">
        <strong>
          {error
            ? "Fresh discovery could not start"
            : active || starting
              ? "Searching for new opportunities in this niche"
              : failed
                ? "The last search finished with problems"
                : run
                  ? `Latest search found ${run.opportunities_found} opportunit${run.opportunities_found === 1 ? "y" : "ies"}`
                  : "Fresh discovery"}
        </strong>
        <span>
          {error
            ? error
            : active
              ? `${stageLabel(run?.current_node ?? null)} · ${Math.round((run?.progress ?? 0) * 100)}%`
              : failed
                ? `Errors: ${run?.error_count ?? 0}. Open Discovery Runs for details.`
                : run?.completed_at
                  ? `Finished ${new Date(run.completed_at).toLocaleString()} from ${run.sources_collected} sources.`
                  : "Each search uses different angles, so refreshing brings new stories."}
        </span>
      </div>
      <button
        className="intel-secondary-button"
        data-testid="discovery-refresh"
        disabled={starting || active}
        onClick={() => void start(true)}
        type="button"
      >
        <RefreshCw size={14} /> Find new opportunities
      </button>
    </section>
  );
}
