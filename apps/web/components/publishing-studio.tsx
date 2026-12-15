"use client";

import {
  Activity,
  AlertTriangle,
  Bell,
  CalendarDays,
  Check,
  ExternalLink,
  Link2,
  LoaderCircle,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Send,
  Settings2,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "@/lib/api";
import {
  STATE_LABELS,
  publishingApi,
  stateTone,
} from "@/lib/publishing-api";
import type {
  CalendarDay,
  ContentItem,
  Dashboard,
  Notification,
  PlatformProfile,
  PublishingAccount,
  PublishingPackage,
  PublishingSettingsInfo,
  Publication,
  PublicationDetail,
} from "@/lib/publishing-api";

type TabKey =
  | "dashboard"
  | "accounts"
  | "calendar"
  | "packages"
  | "approvals"
  | "queue"
  | "history"
  | "automation"
  | "notifications";

const TABS: { key: TabKey; label: string; icon: typeof Send }[] = [
  { key: "dashboard", label: "Dashboard", icon: Sparkles },
  { key: "accounts", label: "Accounts", icon: Link2 },
  { key: "calendar", label: "Calendar", icon: CalendarDays },
  { key: "packages", label: "Packaging", icon: Plus },
  { key: "approvals", label: "Approvals", icon: ShieldCheck },
  { key: "queue", label: "Queue", icon: Activity },
  { key: "history", label: "History", icon: ExternalLink },
  { key: "automation", label: "Automation", icon: Settings2 },
  { key: "notifications", label: "Notifications", icon: Bell },
];

const AI_DECISIONS = [
  { value: "unresolved", label: "Unresolved (blocks publishing)" },
  { value: "not_applicable", label: "Not applicable" },
  { value: "disclosure_required", label: "Disclosure required (will be submitted)" },
  { value: "disclosure_reviewed", label: "Disclosure reviewed" },
  { value: "disclosure_submitted", label: "Disclosure submitted on platform" },
  { value: "manual_platform_action_required", label: "Manual platform action required" },
];

const RIGHT_STATUSES = [
  "pending_review",
  "owned",
  "licensed",
  "public_domain",
  "review_required",
  "infringing",
  "unknown",
];

const STRATEGIES = [
  { value: "single_publication", label: "Single publication" },
  { value: "longform_first", label: "Long-form first" },
  { value: "clip_followup", label: "Clip follow-up (parent must be live)" },
  { value: "cross_platform_clips", label: "Cross-platform clips" },
  { value: "campaign_sequence", label: "Campaign sequence" },
];

function StatePill({ state }: { state: string }) {
  return (
    <span className={`audio-status-pill status-${stateTone(state)}`} data-testid="pub-state-pill">
      {STATE_LABELS[state] ?? state}
    </span>
  );
}

function errText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "The request could not be completed.";
}

function addMonths(cursor: Date, delta: number): Date {
  return new Date(cursor.getFullYear(), cursor.getMonth() + delta, 1);
}

function calendarRange(
  cursor: Date,
  view: "day" | "week" | "month",
): { start: Date; end: Date } {
  if (view === "day") {
    return { start: cursor, end: cursor };
  }
  if (view === "week") {
    const weekday = (cursor.getDay() + 6) % 7; // Monday-first weeks
    const start = new Date(cursor.getFullYear(), cursor.getMonth(), cursor.getDate() - weekday);
    const end = new Date(start.getFullYear(), start.getMonth(), start.getDate() + 6);
    return { start, end };
  }
  return {
    start: new Date(cursor.getFullYear(), cursor.getMonth(), 1),
    end: new Date(cursor.getFullYear(), cursor.getMonth() + 1, 0),
  };
}

function isoDate(d: Date): string {
  const m = `${d.getMonth() + 1}`.padStart(2, "0");
  const day = `${d.getDate()}`.padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

export default function PublishingStudio() {
  const [tab, setTab] = useState<TabKey>("dashboard");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [accounts, setAccounts] = useState<PublishingAccount[]>([]);
  const [profiles, setProfiles] = useState<PlatformProfile[]>([]);
  const [content, setContent] = useState<ContentItem[]>([]);
  const [packages, setPackages] = useState<PublishingPackage[]>([]);
  const [selectedPackage, setSelectedPackage] = useState<
    (PublishingPackage & { publications: Publication[] }) | null
  >(null);
  const [publications, setPublications] = useState<Publication[]>([]);
  const [queue, setQueue] = useState<Publication[]>([]);
  const [history, setHistory] = useState<Publication[]>([]);
  const [calendar, setCalendar] = useState<CalendarDay | null>(null);
  const [calendarView, setCalendarView] = useState<"day" | "week" | "month">("month");
  const [calendarCursor, setCalendarCursor] = useState<Date>(() => {
    const now = new Date();
    return new Date(now.getFullYear(), now.getMonth(), 1);
  });
  const [settings, setSettings] = useState<PublishingSettingsInfo | null>(null);
  const [notifications, setNotifications] = useState<Notification[]>([]);
  const [detail, setDetail] = useState<PublicationDetail | null>(null);

  // Per-package editors
  const [metaPlatform, setMetaPlatform] = useState("youtube");
  const [metaText, setMetaText] = useState("");
  const [metaIssues, setMetaIssues] = useState<{ code: string; message: string }[]>([]);
  const [planTargets, setPlanTargets] = useState<Record<string, boolean>>({});
  const [planStrategy, setPlanStrategy] = useState("single_publication");
  const [scheduleDraft, setScheduleDraft] = useState<Record<string, string>>({});

  const showMessage = useCallback((message: string, kind: "error" | "success") => {
    setError(kind === "error" ? message : null);
    setSuccess(kind === "success" ? message : null);
  }, []);

  const refreshAccounts = useCallback(async () => {
    const result = await publishingApi.listAccounts();
    setAccounts(result.items);
  }, []);

  const refreshDashboard = useCallback(async () => {
    setDashboard(await publishingApi.dashboard());
  }, []);

  const loadSeq = useRef(0);

  const loadTab = useCallback(
    async (target: TabKey) => {
      await Promise.resolve(); // yield: keeps effect call sites free of sync setState
      const seq = ++loadSeq.current;
      const stale = () => seq !== loadSeq.current;
      setBusy(`Loading ${target}`);
      setError(null);
      try {
        switch (target) {
          case "dashboard":
            await refreshDashboard();
            if (stale()) return;
            await refreshAccounts();
            break;
          case "accounts": {
            const [acc, prof] = await Promise.all([
              publishingApi.listAccounts(),
              publishingApi.platforms(),
            ]);
            if (stale()) return;
            setAccounts(acc.items);
            setProfiles(prof.items);
            break;
          }
          case "calendar": {
            const { start, end } = calendarRange(calendarCursor, calendarView);
            const cal = await publishingApi.calendar(
              isoDate(start),
              isoDate(end),
              settings?.default_timezone,
            );
            if (stale()) return;
            setCalendar(cal);
            break;
          }
          case "packages": {
            const [pkgs, contentResult, acc] = await Promise.all([
              publishingApi.listPackages(),
              publishingApi.listContent(),
              publishingApi.listAccounts(),
            ]);
            if (stale()) return;
            setPackages(pkgs.items);
            setContent(contentResult.items);
            setAccounts(acc.items);
            break;
          }
          case "approvals": {
            const result = await publishingApi.listPublications({ limit: 100 });
            if (stale()) return;
            setPublications(result.items);
            break;
          }
          case "queue": {
            const result = await publishingApi.queue();
            if (stale()) return;
            setQueue(result.items);
            break;
          }
          case "history": {
            const result = await publishingApi.history(100);
            if (stale()) return;
            setHistory(result.items);
            break;
          }
          case "automation": {
            const result = await publishingApi.getSettings();
            if (stale()) return;
            setSettings(result);
            break;
          }
          case "notifications": {
            const result = await publishingApi.notifications(100);
            if (stale()) return;
            setNotifications(result.items);
            break;
          }
        }
      } catch (loadError) {
        if (!stale()) showMessage(errText(loadError), "error");
      } finally {
        if (!stale()) setBusy(null);
      }
    },
    [calendarCursor, calendarView, refreshAccounts, refreshDashboard, settings, showMessage],
  );

  useEffect(() => {
    let active = true;
    void (async () => {
      await Promise.resolve();
      if (!active) return;
      await loadTab(tab);
    })();
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, calendarView]);

  // OAuth return banner (?publishing=connected&platform=...&status=...)
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("publishing") !== "connected") return;
    const platform = params.get("platform") ?? "";
    const status = params.get("status") ?? "";
    let active = true;
    void (async () => {
      await Promise.resolve();
      if (!active) return;
      showMessage(
        `Connected to ${platform} (status: ${status || "unknown"}).`,
        "success",
      );
      window.history.replaceState({}, "", window.location.pathname);
      await refreshAccounts();
    })();
    return () => {
      active = false;
    };
  }, [refreshAccounts, showMessage]);

  /** Runs an action; the action may return a success message, or null when it
   * already surfaced its own success/error message. */
  async function run(label: string, action: () => Promise<string | null | void>) {
    setBusy(label);
    setError(null);
    setSuccess(null);
    try {
      const message = await action();
      if (message === null) return;
      setSuccess(message ?? `${label}: done.`);
    } catch (actionError) {
      showMessage(errText(actionError), "error");
    } finally {
      setBusy(null);
    }
  }

  // ---------------------------------------------------------------- actions
  async function handleConnect(platform: string) {
    await run(`Connecting to ${platform}`, async () => {
      const result = await publishingApi.connect(platform, platform === "tiktok");
      // Official OAuth only — navigate to the provider's own domain.
      window.location.assign(result.authorize_url);
      return null;
    });
  }

  async function handlePrepare(source: ContentItem) {
    await run("Preparing package", async () => {
      await publishingApi.preparePackage({
        source_type: source.source_type,
        source_project_id: source.source_project_id,
        source_clip_id: source.source_clip_id,
      });
      const pkgs = await publishingApi.listPackages();
      setPackages(pkgs.items);
    });
  }

  async function openPackage(id: string) {
    await run("Opening package", async () => {
      const pkg = await publishingApi.getPackage(id);
      setSelectedPackage(pkg);
      const platform = Object.keys(pkg.platform_metadata ?? {})[0] ?? "youtube";
      setMetaPlatform(platform);
      setMetaText(JSON.stringify(pkg.platform_metadata?.[platform] ?? {}, null, 2));
      setMetaIssues([]);
      const targets: Record<string, boolean> = {};
      for (const account of accounts) targets[account.id] = false;
      setPlanTargets(targets);
    });
  }

  async function saveDisclosures(patch: Record<string, unknown>) {
    if (!selectedPackage) return;
    await run("Saving disclosures", async () => {
      const updated = await publishingApi.updateDisclosures(
        selectedPackage.id,
        patch as Parameters<typeof publishingApi.updateDisclosures>[1],
      );
      setSelectedPackage({ ...selectedPackage, ...updated });
    });
  }

  async function saveRights(patch: Record<string, unknown>) {
    if (!selectedPackage) return;
    await run("Saving rights", async () => {
      const updated = await publishingApi.updateRights(
        selectedPackage.id,
        patch as Parameters<typeof publishingApi.updateRights>[1],
      );
      setSelectedPackage({ ...selectedPackage, ...updated });
    });
  }

  async function saveMetadata() {
    if (!selectedPackage) return;
    await run("Validating metadata", async () => {
      let parsed: Record<string, unknown>;
      try {
        parsed = JSON.parse(metaText) as Record<string, unknown>;
      } catch {
        throw new Error("Metadata must be valid JSON.");
      }
      const result = await publishingApi.updateMetadata(
        selectedPackage.id,
        metaPlatform,
        parsed,
      );
      setSelectedPackage({ ...selectedPackage, ...result.package });
      setMetaIssues(result.issues);
      if (result.issues.length > 0) {
        showMessage(
          `${result.issues.length} metadata issue(s) must be fixed before publishing.`,
          "error",
        );
        return null;
      }
      return "Metadata is valid for this platform.";
    });
  }

  async function handlePlan() {
    if (!selectedPackage) return;
    const targets = accounts
      .filter((account) => planTargets[account.id] && account.publishing_eligible)
      .map((account) => ({ platform: account.platform, account_id: account.id }));
    if (targets.length === 0) {
      showMessage("Select at least one eligible account as a target.", "error");
      return;
    }
    await run("Planning distribution", async () => {
      const result = await publishingApi.planPackage(selectedPackage.id, {
        targets,
        strategy: planStrategy,
      });
      const pkg = await publishingApi.getPackage(selectedPackage.id);
      setSelectedPackage(pkg);
      setSuccess(
        `Planned ${result.items.length} publication(s). Approve each one before queueing.`,
      );
      setError(null);
    });
  }

  async function handleApproveAndQueue(publication: Publication) {
    await run("Approving and queueing", async () => {
      await publishingApi.approvePublication(publication.id);
      const result = await publishingApi.publishPublication(publication.id);
      const gate = result.pipeline.gate;
      const compliance = result.pipeline.compliance?.status ?? "unknown";
      if (selectedPackage) {
        setSelectedPackage(await publishingApi.getPackage(selectedPackage.id));
      }
      const pubs = await publishingApi.listPublications({ limit: 100 });
      setPublications(pubs.items);
      if (gate?.passed && result.pipeline.queued) {
        return `Queued. Compliance: ${compliance}. The worker executes only after this human approval.`;
      }
      showMessage(
        `Not queued — ${gate?.reason ?? result.pipeline.error ?? `compliance ${compliance}`}`,
        "error",
      );
      return null;
    });
  }

  async function handleSchedule(publication: Publication) {
    const local = scheduleDraft[publication.id];
    if (!local) {
      showMessage("Pick a local date and time first.", "error");
      return;
    }
    await run("Scheduling", async () => {
      const updated = await publishingApi.schedulePublication(
        publication.id,
        local,
        settings?.default_timezone ?? calendar?.timezone,
      );
      const pubs = await publishingApi.listPublications({ limit: 100 });
      setPublications(pubs.items);
      return `Scheduled for ${updated.scheduled_at} UTC (stored UTC, shown in ${
        updated.timezone
      }).`;
    });
  }

  async function handleCancel(publication: Publication) {
    await run("Cancelling", async () => {
      await publishingApi.cancelPublication(publication.id);
      const pubs = await publishingApi.listPublications({ limit: 100 });
      setPublications(pubs.items);
      setQueue((await publishingApi.queue()).items);
    });
  }

  async function handleRetry(publication: Publication) {
    await run("Retrying", async () => {
      const updated = await publishingApi.retryPublication(publication.id);
      setQueue((await publishingApi.queue()).items);
      setHistory((await publishingApi.history(100)).items);
      return updated.remote_id
        ? "Retrying by reconciling with the existing remote post (no duplicate)."
        : "Re-queued for a fresh attempt.";
    });
  }

  async function openDetail(publication: Publication) {
    await run("Loading publication", async () => {
      setDetail(await publishingApi.getPublication(publication.id));
    });
  }

  async function saveSettings(patch: Record<string, unknown>) {
    await run("Saving settings", async () => {
      const updated = await publishingApi.updateSettings(
        patch as Parameters<typeof publishingApi.updateSettings>[0],
      );
      setSettings({ ...(settings ?? ({} as PublishingSettingsInfo)), ...updated });
    });
  }

  async function toggleAccountAutomation(account: PublishingAccount) {
    await run("Updating automation", async () => {
      await publishingApi.updateAccount(account.id, {
        automation_enabled: !account.automation_enabled,
        automation_mode: !account.automation_enabled ? "approval" : "manual",
      });
      await refreshAccounts();
    });
  }

  // ----------------------------------------------------------------- render
  const eligibleAccounts = accounts.filter((a) => a.publishing_eligible);

  return (
    <div className="audio-studio" data-testid="publishing-studio">
      <section className="audio-panel audio-project-toolbar" aria-label="Publishing status">
        <div className="audio-field">
          <span className="audio-muted">Human approval is required before every publish.</span>
        </div>
        <button
          className="audio-secondary-button"
          type="button"
          onClick={() => loadTab(tab)}
          disabled={busy !== null}
        >
          <RefreshCw size={13} /> Refresh
        </button>
        {busy ? (
          <p className="audio-busy" role="status">
            <LoaderCircle size={14} className="spin" /> {busy}
          </p>
        ) : null}
        {error ? (
          <p className="audio-error-banner" role="alert">
            <AlertTriangle size={13} /> {error}
          </p>
        ) : null}
        {success ? (
          <p className="audio-success-banner" role="status">
            <Check size={13} /> {success}
          </p>
        ) : null}
      </section>

      <div className="audio-tab-bar" role="tablist" aria-label="Publishing sections">
        {TABS.map((item) => (
          <button
            key={item.key}
            type="button"
            role="tab"
            aria-selected={tab === item.key}
            className={tab === item.key ? "audio-primary-button" : "audio-secondary-button"}
            onClick={() => setTab(item.key)}
          >
            <item.icon size={13} /> {item.label}
          </button>
        ))}
      </div>

      {/* ------------------------------------------------------------ dashboard */}
      {tab === "dashboard" ? (
        <section className="audio-panel" aria-labelledby="publishing-dashboard-heading">
          <div className="audio-panel-heading">
            <h2 id="publishing-dashboard-heading">Distribution overview</h2>
            <span className="audio-muted">Real states from the publication store</span>
          </div>
          <div className="publishing-stats">
            <div className="publishing-stat">
              <span className="publishing-stat-value" data-testid="stat-queue">{dashboard?.queue_depth ?? 0}</span>
              <span className="audio-muted">Queued / scheduled</span>
            </div>
            <div className="publishing-stat">
              <span className="publishing-stat-value" data-testid="stat-published">
                {(dashboard?.states?.PUBLISHED ?? 0) as number}
              </span>
              <span className="audio-muted">Published (confirmed)</span>
            </div>
            <div className="publishing-stat">
              <span className="publishing-stat-value" data-testid="stat-packages">{dashboard?.package_count ?? 0}</span>
              <span className="audio-muted">Packages</span>
            </div>
            <div className="publishing-stat">
              <span className="publishing-stat-value" data-testid="stat-accounts">
                {Object.values(dashboard?.accounts ?? {}).reduce((a, b) => a + b, 0)}
              </span>
              <span className="audio-muted">Connected accounts</span>
            </div>
          </div>
          <h3>Publication states</h3>
          <ul className="audio-check-list">
            {Object.entries(dashboard?.states ?? {}).map(([state, count]) => (
              <li key={state}>
                <StatePill state={state} /> <strong>{count}</strong>
              </li>
            ))}
            {Object.keys(dashboard?.states ?? {}).length === 0 ? (
              <li className="audio-muted">No publications yet.</li>
            ) : null}
          </ul>
          <h3>Recent publications</h3>
          <table className="audio-data-table">
            <thead>
              <tr>
                <th>Title target</th>
                <th>Platform</th>
                <th>State</th>
                <th>Updated</th>
              </tr>
            </thead>
            <tbody>
              {(dashboard?.recent ?? []).map((publication) => (
                <tr key={publication.id}>
                  <td>{publication.content_type}</td>
                  <td>{publication.platform}</td>
                  <td>
                    <StatePill state={publication.state} />
                  </td>
                  <td>{publication.updated_at ?? "—"}</td>
                </tr>
              ))}
              {(dashboard?.recent ?? []).length === 0 ? (
                <tr>
                  <td colSpan={4} className="audio-muted">
                    Nothing published or queued yet.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </section>
      ) : null}

      {/* ------------------------------------------------------------- accounts */}
      {tab === "accounts" ? (
        <section className="audio-panel" aria-labelledby="publishing-accounts-heading">
          <div className="audio-panel-heading">
            <h2 id="publishing-accounts-heading">Account connection center</h2>
            <span className="audio-muted">Official OAuth only — tokens are encrypted at rest</span>
          </div>
          <div className="publishing-connect-row">
            {(["youtube", "instagram", "tiktok"] as const).map((platform) => (
              <button
                key={platform}
                type="button"
                className="audio-primary-button"
                onClick={() => handleConnect(platform)}
                disabled={busy !== null}
              >
                <Link2 size={13} /> Connect {platform}
              </button>
            ))}
          </div>
          <table className="audio-data-table">
            <thead>
              <tr>
                <th>Account</th>
                <th>Platform</th>
                <th>Status</th>
                <th>Missing scopes</th>
                <th>Automation</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {accounts.map((account) => (
                <tr key={account.id}>
                  <td>
                    {account.display_name || account.platform_account_id}
                    {account.is_default ? " (default)" : ""}
                  </td>
                  <td>{account.platform}</td>
                  <td>
                    <span
                      className={`audio-status-pill status-${
                        account.publishing_eligible ? "ok" : "warn"
                      }`}
                    >
                      {account.token_status}
                    </span>
                    {account.last_error ? (
                      <span className="audio-muted"> {account.last_error}</span>
                    ) : null}
                  </td>
                  <td>{account.missing_scopes.length > 0 ? account.missing_scopes.join(", ") : "—"}</td>
                  <td>{account.automation_enabled ? "enabled" : "disabled (default)"}</td>
                  <td>
                    <button
                      type="button"
                      className="audio-secondary-button"
                      onClick={() =>
                        run("Testing connection", async () => {
                          const result = await publishingApi.testAccount(account.id);
                          await refreshAccounts();
                          if (result.ok) return `Connection verified: ${result.message}`;
                          showMessage(result.message, "error");
                          return null;
                        })
                      }
                      disabled={busy !== null}
                    >
                      Test
                    </button>{" "}
                    <button
                      type="button"
                      className="audio-secondary-button"
                      onClick={() => toggleAccountAutomation(account)}
                      disabled={busy !== null}
                    >
                      {account.automation_enabled ? "Disable auto" : "Enable auto"}
                    </button>{" "}
                    <button
                      type="button"
                      className="audio-secondary-button"
                      onClick={() =>
                        run("Revoking", async () => {
                          await publishingApi.disconnectAccount(account.id);
                          await refreshAccounts();
                        })
                      }
                      disabled={busy !== null}
                    >
                      <X size={12} /> Revoke
                    </button>
                  </td>
                </tr>
              ))}
              {accounts.length === 0 ? (
                <tr>
                  <td colSpan={6} className="audio-muted">
                    No accounts connected yet.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>

          <h3>Platform requirements &amp; verified limits</h3>
          <table className="audio-data-table">
            <thead>
              <tr>
                <th>Platform</th>
                <th>Content types</th>
                <th>Spec highlights</th>
                <th>Source (verified)</th>
              </tr>
            </thead>
            <tbody>
              {profiles.map((profile) => (
                <tr key={profile.platform}>
                  <td>{profile.platform}</td>
                  <td>{profile.content_types.join(", ")}</td>
                  <td className="audio-muted">
                    {Object.entries(profile.spec)
                      .filter(([key]) => ["limits", "quota", "disclosure_field", "schedule"].includes(key))
                      .map(([key, value]) => `${key}: ${JSON.stringify(value)}`)
                      .join(" · ")}
                  </td>
                  <td>
                    <a href={profile.source_url} target="_blank" rel="noreferrer">
                      docs{" "}
                    </a>
                    <span className="audio-muted">
                      {profile.last_verified ? `verified ${profile.last_verified.slice(0, 10)}` : ""}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ) : null}

      {/* ------------------------------------------------------------- calendar */}
      {tab === "calendar" ? (
        <section className="audio-panel" aria-labelledby="publishing-calendar-heading">
          <div className="audio-panel-heading">
            <h2 id="publishing-calendar-heading">
              Publishing calendar ({calendar?.timezone ?? settings?.default_timezone ?? "Africa/Nairobi"})
            </h2>
            <div className="publishing-connect-row">
              <button
                type="button"
                className={calendarView === "day" ? "audio-primary-button" : "audio-secondary-button"}
                onClick={() => setCalendarView("day")}
              >
                Day
              </button>
              <button
                type="button"
                className={calendarView === "week" ? "audio-primary-button" : "audio-secondary-button"}
                onClick={() => setCalendarView("week")}
              >
                Week
              </button>
              <button
                type="button"
                className={calendarView === "month" ? "audio-primary-button" : "audio-secondary-button"}
                onClick={() => setCalendarView("month")}
              >
                Month
              </button>
              <button
                type="button"
                className="audio-secondary-button"
                aria-label="Previous period"
                onClick={() => {
                  const step =
                    calendarView === "month"
                      ? addMonths(calendarCursor, -1)
                      : new Date(
                          calendarCursor.getFullYear(),
                          calendarCursor.getMonth(),
                          calendarCursor.getDate() - (calendarView === "day" ? 1 : 7),
                        );
                  setCalendarCursor(step);
                  void loadTab("calendar");
                }}
              >
                ←
              </button>
              <button
                type="button"
                className="audio-secondary-button"
                aria-label="Next period"
                onClick={() => {
                  const step =
                    calendarView === "month"
                      ? addMonths(calendarCursor, 1)
                      : new Date(
                          calendarCursor.getFullYear(),
                          calendarCursor.getMonth(),
                          calendarCursor.getDate() + (calendarView === "day" ? 1 : 7),
                        );
                  setCalendarCursor(step);
                  void loadTab("calendar");
                }}
              >
                →
              </button>
            </div>
          </div>
          <p className="audio-muted">
            {calendarView} view · {calendar?.start ?? ""} → {calendar?.end ?? ""} · times are stored
            in UTC and displayed in your timezone. Scheduling happens inside NEURO;
            platform-side scheduling is shown as a separate state.
          </p>
          <table className="audio-data-table">
            <thead>
              <tr>
                <th>Local time</th>
                <th>Platform</th>
                <th>State</th>
                <th>Content</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {(calendar?.items ?? []).map((item) => (
                <tr key={item.id}>
                  <td>{item.scheduled_local ?? "—"}</td>
                  <td>{item.platform}</td>
                  <td>
                    <StatePill state={item.state} />
                  </td>
                  <td>{item.content_type}</td>
                  <td>
                    <button
                      type="button"
                      className="audio-secondary-button"
                      onClick={() => openDetail(item)}
                    >
                      Detail
                    </button>
                  </td>
                </tr>
              ))}
              {(calendar?.items ?? []).length === 0 ? (
                <tr>
                  <td colSpan={5} className="audio-muted">
                    Nothing scheduled in this month.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </section>
      ) : null}

      {/* ------------------------------------------------------------- packages */}
      {tab === "packages" ? (
        <section className="audio-panel" aria-labelledby="publishing-packages-heading">
          <div className="audio-panel-heading">
            <h2 id="publishing-packages-heading">Content packaging studio</h2>
            <span className="audio-muted">Sources: approved Phase 7/8 deliverables</span>
          </div>

          <h3>Prepare from approved content</h3>
          <table className="audio-data-table">
            <thead>
              <tr>
                <th>Title</th>
                <th>Type</th>
                <th>Approved</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {content.map((item) => (
                <tr key={`${item.source_type}:${item.source_project_id}:${item.source_clip_id ?? ""}`}>
                  <td>{item.title}</td>
                  <td>{item.content_type}</td>
                  <td>{item.approved ? "yes" : "no"}</td>
                  <td>
                    <button
                      type="button"
                      className="audio-primary-button"
                      onClick={() => handlePrepare(item)}
                      disabled={busy !== null || !item.approved}
                    >
                      <Plus size={12} /> Prepare
                    </button>
                  </td>
                </tr>
              ))}
              {content.length === 0 ? (
                <tr>
                  <td colSpan={4} className="audio-muted">
                    No approved content available yet.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>

          <h3>Packages</h3>
          <table className="audio-data-table">
            <thead>
              <tr>
                <th>Title</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {packages.map((pkg) => (
                <tr key={pkg.id}>
                  <td>{pkg.title}</td>
                  <td>
                    <span
                      className={`audio-status-pill status-${
                        pkg.status === "approved"
                          ? "ok"
                          : pkg.status === "rejected"
                            ? "bad"
                            : "warn"
                      }`}
                    >
                      {pkg.status}
                    </span>
                  </td>
                  <td>
                    <button
                      type="button"
                      className="audio-secondary-button"
                      onClick={() => openPackage(pkg.id)}
                      disabled={busy !== null}
                    >
                      Open
                    </button>
                  </td>
                </tr>
              ))}
              {packages.length === 0 ? (
                <tr>
                  <td colSpan={3} className="audio-muted">
                    No packages yet — prepare one from approved content above.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>

          {selectedPackage ? (
            <div className="audio-summary-block" data-testid="package-detail">
              <h3>{selectedPackage.title}</h3>
              <p className="audio-muted">
                Package status: <strong>{selectedPackage.status}</strong>
                {selectedPackage.approved_by ? ` · approved by ${selectedPackage.approved_by}` : ""}
              </p>

              <h4>AI / altered content disclosure</h4>
              <div className="audio-inline-form">
                <div className="audio-field">
                  <label htmlFor="ai-decision">Decision (required)</label>
                  <select
                    id="ai-decision"
                    value={String(
                      (selectedPackage.disclosures as Record<string, unknown> | null)
                        ?.ai_content_decision ?? "unresolved",
                    )}
                    onChange={(event) => saveDisclosures({ ai_content_decision: event.target.value })}
                  >
                    {AI_DECISIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="audio-field">
                  <label htmlFor="made-for-kids">Made for kids (YouTube, human choice)</label>
                  <select
                    id="made-for-kids"
                    value={String(
                      (selectedPackage.disclosures as Record<string, unknown> | null)
                        ?.made_for_kids ?? "",
                    )}
                    onChange={(event) =>
                      saveDisclosures({
                        made_for_kids:
                          event.target.value === "" ? null : event.target.value === "true",
                      })
                    }
                  >
                    <option value="">Not set</option>
                    <option value="false">Not made for kids</option>
                    <option value="true">Made for kids</option>
                  </select>
                </div>
                <div className="audio-field">
                  <label htmlFor="paid-partnership">Paid partnership / commercial</label>
                  <select
                    id="paid-partnership"
                    value={
                      (selectedPackage.disclosures as Record<string, unknown> | null)
                        ?.paid_partnership
                        ? "true"
                        : "false"
                    }
                    onChange={(event) =>
                      saveDisclosures({
                        paid_partnership: event.target.value === "true",
                        ...(event.target.value === "false"
                          ? { commercial_confirmed: false }
                          : {}),
                      })
                    }
                  >
                    <option value="false">No</option>
                    <option value="true">Yes</option>
                  </select>
                </div>
                {(selectedPackage.disclosures as Record<string, unknown> | null)
                  ?.paid_partnership ? (
                  <div className="audio-field">
                    <label htmlFor="commercial-confirm">Human confirmation</label>
                    <select
                      id="commercial-confirm"
                      value={
                        (selectedPackage.disclosures as Record<string, unknown> | null)
                          ?.commercial_confirmed
                          ? "true"
                          : "false"
                      }
                      onChange={(event) =>
                        saveDisclosures({ commercial_confirmed: event.target.value === "true" })
                      }
                    >
                      <option value="false">Not confirmed</option>
                      <option value="true">Confirmed by me</option>
                    </select>
                  </div>
                ) : null}
              </div>

              <h4>Rights</h4>
              <div className="audio-inline-form">
                <div className="audio-field">
                  <label htmlFor="rights-status">Rights status</label>
                  <select
                    id="rights-status"
                    value={String(
                      (selectedPackage.rights as Record<string, unknown> | null)?.status ??
                        "pending_review",
                    )}
                    onChange={(event) => saveRights({ status: event.target.value })}
                  >
                    {RIGHT_STATUSES.map((status) => (
                      <option key={status} value={status}>
                        {status}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="audio-field">
                  <label htmlFor="attribution-included">Attributions included</label>
                  <select
                    id="attribution-included"
                    value={
                      (selectedPackage.rights as Record<string, unknown> | null)
                        ?.attribution_included
                        ? "true"
                        : "false"
                    }
                    onChange={(event) =>
                      saveRights({ attribution_included: event.target.value === "true" })
                    }
                  >
                    <option value="false">No</option>
                    <option value="true">Yes</option>
                  </select>
                </div>
              </div>

              <h4>Platform metadata</h4>
              <div className="audio-inline-form">
                <div className="audio-field">
                  <label htmlFor="meta-platform">Platform</label>
                  <select
                    id="meta-platform"
                    value={metaPlatform}
                    onChange={(event) => {
                      const next = event.target.value;
                      setMetaPlatform(next);
                      setMetaText(
                        JSON.stringify(
                          selectedPackage.platform_metadata?.[next] ?? {},
                          null,
                          2,
                        ),
                      );
                      setMetaIssues([]);
                    }}
                  >
                    <option value="youtube">YouTube</option>
                    <option value="instagram">Instagram</option>
                    <option value="tiktok">TikTok</option>
                  </select>
                </div>
              </div>
              <textarea
                className="publishing-meta-editor"
                aria-label={`Metadata JSON for ${metaPlatform}`}
                value={metaText}
                onChange={(event) => setMetaText(event.target.value)}
                rows={8}
              />
              <button
                type="button"
                className="audio-secondary-button"
                onClick={saveMetadata}
                disabled={busy !== null}
              >
                <ShieldCheck size={13} /> Validate &amp; save
              </button>
              {metaIssues.length > 0 ? (
                <ul className="audio-check-list" data-testid="metadata-issues">
                  {metaIssues.map((issue) => (
                    <li key={issue.code}>
                      <AlertTriangle size={12} /> {issue.message}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="audio-muted">No metadata issues recorded.</p>
              )}

              <h4>Compliance snapshot</h4>
              <pre className="publishing-json-view">
                {JSON.stringify(selectedPackage.compliance ?? {}, null, 2)}
              </pre>

              <div className="audio-inline-form">
                <button
                  type="button"
                  className="audio-primary-button"
                  onClick={() =>
                    run("Approving package", async () => {
                      await publishingApi.approvePackage(selectedPackage.id);
                      setSelectedPackage(await publishingApi.getPackage(selectedPackage.id));
                    })
                  }
                  disabled={busy !== null || selectedPackage.status === "approved"}
                >
                  <Check size={13} /> Approve package
                </button>
                <button
                  type="button"
                  className="audio-secondary-button"
                  onClick={() =>
                    run("Rejecting package", async () => {
                      await publishingApi.rejectPackage(selectedPackage.id);
                      setSelectedPackage(await publishingApi.getPackage(selectedPackage.id));
                    })
                  }
                  disabled={busy !== null || selectedPackage.status === "rejected"}
                >
                  <X size={13} /> Reject
                </button>
              </div>

              <h4>Plan distribution</h4>
              <div className="audio-inline-form">
                <div className="audio-field">
                  <label htmlFor="plan-strategy">Strategy</label>
                  <select
                    id="plan-strategy"
                    value={planStrategy}
                    onChange={(event) => setPlanStrategy(event.target.value)}
                  >
                    {STRATEGIES.map((strategy) => (
                      <option key={strategy.value} value={strategy.value}>
                        {strategy.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <ul className="audio-check-list">
                {eligibleAccounts.map((account) => (
                  <li key={account.id}>
                    <label>
                      <input
                        type="checkbox"
                        checked={Boolean(planTargets[account.id])}
                        onChange={(event) =>
                          setPlanTargets({
                            ...planTargets,
                            [account.id]: event.target.checked,
                          })
                        }
                      />{" "}
                      {account.platform} — {account.display_name || account.platform_account_id}
                    </label>
                  </li>
                ))}
                {eligibleAccounts.length === 0 ? (
                  <li className="audio-muted">
                    No eligible connected accounts. Connect one in the Accounts tab.
                  </li>
                ) : null}
              </ul>
              <button
                type="button"
                className="audio-primary-button"
                onClick={handlePlan}
                disabled={busy !== null || selectedPackage.status !== "approved"}
              >
                <Send size={13} /> Plan publications
              </button>
              {selectedPackage.status !== "approved" ? (
                <p className="audio-warning-text">
                  Approve the package (and resolve compliance) before planning.
                </p>
              ) : null}

              <h4>Publications from this package</h4>
              <table className="audio-data-table">
                <thead>
                  <tr>
                    <th>Platform</th>
                    <th>State</th>
                    <th>Schedule (local)</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {(selectedPackage.publications ?? []).map((publication) => (
                    <tr key={publication.id}>
                      <td>{publication.platform}</td>
                      <td>
                        <StatePill state={publication.state} />
                      </td>
                      <td>
                        <input
                          type="datetime-local"
                          aria-label="Local schedule"
                          value={scheduleDraft[publication.id] ?? ""}
                          onChange={(event) =>
                            setScheduleDraft({
                              ...scheduleDraft,
                              [publication.id]: event.target.value,
                            })
                          }
                        />
                      </td>
                      <td>
                        {["DRAFT", "READY_FOR_REVIEW", "BLOCKED", "APPROVED"].includes(
                          publication.state,
                        ) ? (
                          <>
                            <button
                              type="button"
                              className="audio-primary-button"
                              onClick={() => handleApproveAndQueue(publication)}
                              disabled={busy !== null}
                            >
                              <Play size={12} /> Approve &amp; queue
                            </button>{" "}
                            <button
                              type="button"
                              className="audio-secondary-button"
                              onClick={() => handleSchedule(publication)}
                              disabled={busy !== null}
                            >
                              <CalendarDays size={12} /> Schedule
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            className="audio-secondary-button"
                            onClick={() => openDetail(publication)}
                          >
                            Detail
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                  {(selectedPackage.publications ?? []).length === 0 ? (
                    <tr>
                      <td colSpan={4} className="audio-muted">
                        No publications planned yet.
                      </td>
                    </tr>
                  ) : null}
                </tbody>
              </table>
            </div>
          ) : null}
        </section>
      ) : null}

      {/* ------------------------------------------------------------ approvals */}
      {tab === "approvals" ? (
        <section className="audio-panel" aria-labelledby="publishing-approvals-heading">
          <div className="audio-panel-heading">
            <h2 id="publishing-approvals-heading">Approval center</h2>
            <span className="audio-muted">
              Nothing publishes without an explicit human action here
            </span>
          </div>
          <table className="audio-data-table">
            <thead>
              <tr>
                <th>Platform</th>
                <th>State</th>
                <th>Compliance</th>
                <th>Schedule</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {publications
                .filter((publication) =>
                  ["DRAFT", "READY_FOR_REVIEW", "BLOCKED", "APPROVED", "SCHEDULED_IN_NEURO"].includes(
                    publication.state,
                  ),
                )
                .map((publication) => (
                  <tr key={publication.id}>
                    <td>{publication.platform}</td>
                    <td>
                      <StatePill state={publication.state} />
                    </td>
                    <td>{publication.compliance_status}</td>
                    <td>
                      <input
                        type="datetime-local"
                        aria-label="Local schedule"
                        value={scheduleDraft[publication.id] ?? ""}
                        onChange={(event) =>
                          setScheduleDraft({
                            ...scheduleDraft,
                            [publication.id]: event.target.value,
                          })
                        }
                      />
                    </td>
                    <td>
                      <button
                        type="button"
                        className="audio-primary-button"
                        onClick={() => handleApproveAndQueue(publication)}
                        disabled={busy !== null}
                      >
                        <Play size={12} /> Approve &amp; queue
                      </button>{" "}
                      <button
                        type="button"
                        className="audio-secondary-button"
                        onClick={() => handleSchedule(publication)}
                        disabled={busy !== null || !scheduleDraft[publication.id]}
                      >
                        <CalendarDays size={12} /> Schedule
                      </button>{" "}
                      <button
                        type="button"
                        className="audio-secondary-button"
                        onClick={() => handleCancel(publication)}
                        disabled={busy !== null}
                      >
                        <X size={12} /> Cancel
                      </button>{" "}
                      <button
                        type="button"
                        className="audio-secondary-button"
                        onClick={() => openDetail(publication)}
                      >
                        Detail
                      </button>
                    </td>
                  </tr>
                ))}
              {publications.filter((publication) =>
                ["DRAFT", "READY_FOR_REVIEW", "BLOCKED", "APPROVED", "SCHEDULED_IN_NEURO"].includes(
                  publication.state,
                ),
              ).length === 0 ? (
                <tr>
                  <td colSpan={5} className="audio-muted">
                    No publications awaiting action.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>

          {detail ? (
            <div className="audio-summary-block" data-testid="publication-detail">
              <h3>Publication detail</h3>
              <p>
                <StatePill state={detail.state} />{" "}
                {detail.remote_url ? (
                  <a href={detail.remote_url} target="_blank" rel="noreferrer">
                    <ExternalLink size={12} /> view on platform
                  </a>
                ) : (
                  <span className="audio-muted">No remote URL until the platform confirms.</span>
                )}
              </p>
              <h4>Planning notes</h4>
              <ul className="audio-check-list">
                {detail.planning_notes.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
              <h4>State history</h4>
              <table className="audio-data-table">
                <thead>
                  <tr>
                    <th>From</th>
                    <th>To</th>
                    <th>Reason</th>
                    <th>Actor</th>
                    <th>At</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.history.map((entry, index) => (
                    <tr key={`${entry.to_state}-${index}`}>
                      <td>{entry.from_state}</td>
                      <td>{entry.to_state}</td>
                      <td>{entry.reason}</td>
                      <td>{entry.actor}</td>
                      <td>{entry.at ?? ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <h4>Attempts</h4>
              <table className="audio-data-table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>State</th>
                    <th>Remote id</th>
                    <th>Error</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.attempts.map((attempt) => (
                    <tr key={attempt.attempt_no}>
                      <td>{attempt.attempt_no}</td>
                      <td>{attempt.state}</td>
                      <td>{attempt.remote_id ?? "—"}</td>
                      <td>{attempt.error_code ?? "—"}</td>
                    </tr>
                  ))}
                  {detail.attempts.length === 0 ? (
                    <tr>
                      <td colSpan={4} className="audio-muted">
                        No execution attempts yet.
                      </td>
                    </tr>
                  ) : null}
                </tbody>
              </table>
            </div>
          ) : null}
        </section>
      ) : null}

      {/* ---------------------------------------------------------------- queue */}
      {tab === "queue" ? (
        <section className="audio-panel" aria-labelledby="publishing-queue-heading">
          <div className="audio-panel-heading">
            <h2 id="publishing-queue-heading">Execution queue</h2>
            <span className="audio-muted">Durable jobs claimed by the publishing worker</span>
          </div>
          <table className="audio-data-table">
            <thead>
              <tr>
                <th>Platform</th>
                <th>State</th>
                <th>Available at (UTC)</th>
                <th>Attempts</th>
                <th>Last error</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {queue.map((publication) => (
                <tr key={publication.id}>
                  <td>{publication.platform}</td>
                  <td>
                    <StatePill state={publication.state} />
                  </td>
                  <td>{publication.available_at ?? "now"}</td>
                  <td>{publication.attempts}</td>
                  <td>
                    {publication.last_error_code ?? "—"}
                    {publication.last_error ? (
                      <span className="audio-muted"> {publication.last_error}</span>
                    ) : null}
                  </td>
                  <td>
                    <button
                      type="button"
                      className="audio-secondary-button"
                      onClick={() => handleCancel(publication)}
                      disabled={busy !== null}
                    >
                      <X size={12} /> Cancel
                    </button>{" "}
                    <button
                      type="button"
                      className="audio-secondary-button"
                      onClick={() => handleRetry(publication)}
                      disabled={busy !== null}
                    >
                      <RefreshCw size={12} /> Retry
                    </button>
                  </td>
                </tr>
              ))}
              {queue.length === 0 ? (
                <tr>
                  <td colSpan={6} className="audio-muted">
                    Queue is empty.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </section>
      ) : null}

      {/* -------------------------------------------------------------- history */}
      {tab === "history" ? (
        <section className="audio-panel" aria-labelledby="publishing-history-heading">
          <div className="audio-panel-heading">
            <h2 id="publishing-history-heading">Publication history</h2>
            <span className="audio-muted">Only platform-confirmed results are marked published</span>
          </div>
          <table className="audio-data-table">
            <thead>
              <tr>
                <th>Platform</th>
                <th>Final state</th>
                <th>Remote</th>
                <th>Updated</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {history.map((publication) => (
                <tr key={publication.id}>
                  <td>{publication.platform}</td>
                  <td>
                    <StatePill state={publication.state} />
                  </td>
                  <td>
                    {publication.remote_url ? (
                      <a href={publication.remote_url} target="_blank" rel="noreferrer">
                        <ExternalLink size={12} /> open
                      </a>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td>{publication.updated_at ?? "—"}</td>
                  <td>
                    <button
                      type="button"
                      className="audio-secondary-button"
                      onClick={() => openDetail(publication)}
                    >
                      Detail
                    </button>
                    {["FAILED", "REQUIRES_MANUAL_ACTION"].includes(publication.state) ? (
                      <>
                        {" "}
                        <button
                          type="button"
                          className="audio-secondary-button"
                          onClick={() => handleRetry(publication)}
                          disabled={busy !== null}
                        >
                          <RefreshCw size={12} /> Retry
                        </button>
                      </>
                    ) : null}
                  </td>
                </tr>
              ))}
              {history.length === 0 ? (
                <tr>
                  <td colSpan={5} className="audio-muted">
                    No finished publications yet.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </section>
      ) : null}

      {/* ------------------------------------------------------------ automation */}
      {tab === "automation" ? (
        <section className="audio-panel" aria-labelledby="publishing-automation-heading">
          <div className="audio-panel-heading">
            <h2 id="publishing-automation-heading">Automation &amp; scheduling controls</h2>
            <span className="audio-muted">
              Automated publishing is disabled by default and never bypasses approval
            </span>
          </div>
          <div className="audio-inline-form">
            <div className="audio-field">
              <label htmlFor="global-pause">Global pause</label>
              <select
                id="global-pause"
                value={settings?.global_pause ? "true" : "false"}
                onChange={(event) => saveSettings({ global_pause: event.target.value === "true" })}
              >
                <option value="false">Running (jobs may execute)</option>
                <option value="true">Paused (no new uploads)</option>
              </select>
            </div>
            <div className="audio-field">
              <label htmlFor="automation-enabled">Global automation</label>
              <select
                id="automation-enabled"
                value={settings?.automation_enabled ? "true" : "false"}
                onChange={(event) =>
                  saveSettings({ automation_enabled: event.target.value === "true" })
                }
              >
                <option value="false">Disabled (default)</option>
                <option value="true">Enabled (per-account gates still apply)</option>
              </select>
            </div>
            <div className="audio-field">
              <label htmlFor="default-tz">Default timezone (IANA)</label>
              <input
                id="default-tz"
                value={settings?.default_timezone ?? ""}
                onChange={(event) => setSettings({ ...(settings as PublishingSettingsInfo), default_timezone: event.target.value })}
                onBlur={(event) => saveSettings({ default_timezone: event.target.value })}
              />
            </div>
            <div className="audio-field">
              <label htmlFor="posting-frequency">Posting frequency (per day)</label>
              <input
                id="posting-frequency"
                type="number"
                min={0.1}
                step={0.1}
                value={settings?.posting_frequency_per_day ?? 1}
                onChange={(event) =>
                  setSettings({
                    ...(settings as PublishingSettingsInfo),
                    posting_frequency_per_day: Number(event.target.value),
                  })
                }
                onBlur={(event) =>
                  saveSettings({ posting_frequency_per_day: Number(event.target.value) })
                }
              />
            </div>
          </div>
          <ul className="audio-check-list">
            <li>
              Publishing worker:{" "}
              {settings?.worker_enabled ? (
                <span className="status-success">enabled (poll every {settings.worker_poll_seconds}s)</span>
              ) : (
                <span>disabled — enable PUBLISHING_WORKER_ENABLED to execute queued jobs</span>
              )}
            </li>
            <li>Status poll interval: {settings?.status_poll_seconds ?? "—"}s</li>
            <li>Signed media URL TTL: {settings?.media_url_ttl_seconds ?? "—"}s</li>
            <li>Daily platform cap: {settings?.max_publications_per_day ?? "—"}</li>
            <li>
              Human approval, compliance, and rights gates are always enforced — automation only
              controls when an already-approved job may execute.
            </li>
          </ul>
          {settings?.global_pause ? (
            <p className="audio-warning-text">
              <Pause size={13} /> Global pause is active: queued jobs will not execute.
            </p>
          ) : null}
        </section>
      ) : null}

      {/* --------------------------------------------------------- notifications */}
      {tab === "notifications" ? (
        <section className="audio-panel" aria-labelledby="publishing-notifications-heading">
          <div className="audio-panel-heading">
            <h2 id="publishing-notifications-heading">Notification center</h2>
            <span className="audio-muted">Deduplicated events — failures, creator actions, results</span>
          </div>
          <ul className="audio-check-list">
            {notifications.map((notification) => (
              <li key={notification.id}>
                <span
                  className={`audio-status-pill status-${
                    notification.severity === "error"
                      ? "bad"
                      : notification.severity === "success"
                        ? "ok"
                        : "warn"
                  }`}
                >
                  {notification.kind}
                </span>{" "}
                <strong>{notification.title}</strong> — {notification.body}
                <span className="audio-muted"> {notification.created_at ?? ""}</span>
                {!notification.read ? (
                  <>
                    {" "}
                    <button
                      type="button"
                      className="audio-secondary-button"
                      onClick={() =>
                        run("Marking read", async () => {
                          await publishingApi.markNotificationRead(notification.id);
                          setNotifications((await publishingApi.notifications(100)).items);
                        })
                      }
                    >
                      <Check size={12} /> Mark read
                    </button>
                  </>
                ) : null}
              </li>
            ))}
            {notifications.length === 0 ? (
              <li className="audio-muted">No notifications.</li>
            ) : null}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
