"use client";

import { Check, Clapperboard, LoaderCircle, Play, RefreshCw, RotateCcw, Square, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { UploadPackage, YourMaterial } from "@/components/production-handoff";
import { ApiError } from "@/lib/api";
import {
  sectionFileUrl,
  sectionsApi,
  type Comparison,
  type Finding,
  type QaState,
  type Production,
  type SectionDetail,
  type SectionDiagnostics,
  type SectionRow,
} from "@/lib/sections-api";

function message(reason: unknown): string {
  return reason instanceof Error ? reason.message : "Something went wrong. Try again.";
}

const STATUS: Record<string, string> = {
  planned: "Planned",
  researching: "Researching",
  sourcing_assets: "Sourcing assets",
  generating_assets: "Generating assets",
  generating_narration: "Generating narration",
  designing_audio: "Designing audio",
  composing: "Composing",
  rendering_preview: "Rendering preview",
  automated_quality_check: "Automated quality check",
  awaiting_human_review: "Awaiting your review",
  approved: "Approved",
  revision_requested: "Revision requested",
  render_failed: "Render failed",
  asset_failed: "Asset search failed",
  audio_failed: "Audio failed",
  cancelled: "Cancelled",
};
const WAITING = new Set(["planned", "revision_requested"]);
const FAILED = new Set(["render_failed", "asset_failed", "audio_failed", "cancelled"]);
const SETTLED = new Set(["awaiting_human_review", "approved", ...FAILED]);
const LENGTHS = [10, 15, 20, 30];

function show(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) return value.map(show).join("; ") || "—";
  return Object.entries(value as Record<string, unknown>)
    .filter(([, v]) => v !== null && v !== "" && !(Array.isArray(v) && v.length === 0))
    .map(([k, v]) => `${k.replaceAll("_", " ")}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
    .join(" · ");
}

const QA_LABEL: Record<QaState, string> = {
  PASS: "Pass",
  WARNING: "Warning",
  NEEDS_REPAIR: "Needs repair",
  BLOCKED: "Blocked",
  HUMAN_REVIEW_REQUIRED: "Needs your judgement",
};

function QaBadge({ qa }: { qa?: { state: QaState; because: string[] } }) {
  if (!qa) return null;
  return (
    <span className={`sec-qa sec-qa-${qa.state.toLowerCase()}`} title={qa.because.join(", ")}>
      {QA_LABEL[qa.state] ?? qa.state}
    </span>
  );
}

function shown(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "—";
  if (typeof value === "object") {
    return Object.entries(value as Record<string, unknown>)
      .map(([key, entry]) => `${key} ${typeof entry === "number" ? Math.round(entry * 1000) / 1000 : String(entry)}`)
      .join(" · ");
  }
  return String(value);
}

function Findings({ items, onRepair, busy }: { items: Finding[]; onRepair?: (finding: Finding) => void; busy?: boolean }) {
  if (items.length === 0) return <p className="audio-muted">No problems found.</p>;
  return (
    <ul className="sec-findings">
      {items.map((finding, index) => (
        <li className={finding.severity === "fail" ? "is-fail" : "is-warn"} key={`${finding.code}-${index}`}>
          <strong>
            {finding.severity === "fail" ? "Fails" : "Warning"} · {finding.area}
          </strong>
          <span>{finding.message}</span>
          <em>Fix: {finding.fix}</em>
          {finding.repair && onRepair ? (
            <button className="audio-secondary-button sec-repair" disabled={busy} onClick={() => onRepair(finding)} type="button">
              <RotateCcw size={11} /> Repair: “{finding.repair.instruction}” ({finding.repair.scope} only)
            </button>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/**
 * Production Studio: the documentary is built one section at a time. Each section is
 * researched, sourced, voiced, scored and rendered, then waits here for a person. Approving a
 * section locks it and starts the next one; requesting a revision makes a new version.
 */
export function SectionProductionStudio() {
  const [productions, setProductions] = useState<Production[]>([]);
  const [scripts, setScripts] = useState<{ version_id: string; title: string; version_number: number }[]>([]);
  const [diagnostics, setDiagnostics] = useState<SectionDiagnostics | null>(null);
  const [production, setProduction] = useState<Production | null>(null);
  const [section, setSection] = useState<SectionDetail | null>(null);
  const [comparison, setComparison] = useState<Comparison | null>(null);
  const [tab, setTab] = useState<"storyboard" | "assets" | "audio" | "quality" | "continuity">("storyboard");
  const [title, setTitle] = useState("");
  const [scriptId, setScriptId] = useState("");
  const [scriptText, setScriptText] = useState("");
  const [seconds, setSeconds] = useState(20);
  const [custom, setCustom] = useState(false);
  const [voice, setVoice] = useState("");
  const [sample, setSample] = useState<string | null>(null);
  const [instructions, setInstructions] = useState("");
  const [acknowledge, setAcknowledge] = useState(false);
  const [unverified, setUnverified] = useState<string | null>(null);
  const [acceptUnverified, setAcceptUnverified] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const productionId = production?.id ?? "";
  const sectionId = section?.id ?? "";

  const refresh = useCallback(async () => {
    try {
      const [list, diag] = await Promise.all([sectionsApi.productions(), sectionsApi.diagnostics().catch(() => null)]);
      setProductions(list.productions);
      setDiagnostics(diag);
      if (productionId) {
        const next = await sectionsApi.production(productionId);
        setProduction(next);
        if (sectionId) setSection(await sectionsApi.section(sectionId));
      }
    } catch (reason) {
      setError(message(reason));
    }
  }, [productionId, sectionId]);

  useEffect(() => {
    const first = window.setTimeout(() => {
      void refresh();
      void sectionsApi.scripts().then((found) => setScripts(found.scripts)).catch(() => undefined);
    }, 0);
    return () => window.clearTimeout(first);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const moving =
    production !== null &&
    (["assembling", "assembling_running"].includes(production.status) ||
      (production.sections ?? []).some((row) => !SETTLED.has(row.status)));
  useEffect(() => {
    if (!moving) return;
    const tick = window.setInterval(() => void refresh(), 2500);
    return () => window.clearInterval(tick);
  }, [moving, refresh]);

  // Guards against a second click landing before the busy state renders (two productions).
  const acting = useRef(false);
  async function act(label: string, work: () => Promise<unknown>, success?: string) {
    if (acting.current) return;
    acting.current = true;
    setBusy(label);
    setError(null);
    setDone(null);
    try {
      await work();
      if (success) setDone(success);
      await refresh();
    } catch (reason) {
      setError(message(reason));
    } finally {
      acting.current = false;
      setBusy(null);
    }
  }

  async function open(id: string) {
    setSection(null);
    setComparison(null);
    try {
      const next = await sectionsApi.production(id);
      setProduction(next);
      const rows = next.sections ?? [];
      const focus = rows.find((row) => !row.locked) ?? rows[rows.length - 1];
      if (focus) setSection(await sectionsApi.section(focus.id));
    } catch (reason) {
      setError(message(reason));
    }
  }

  async function openSection(row: SectionRow) {
    setComparison(null);
    setInstructions("");
    setAcknowledge(false);
    try {
      setSection(await sectionsApi.section(row.id));
    } catch (reason) {
      setError(message(reason));
    }
  }

  async function create() {
    await act("Creating", async () => {
      const [provider, voiceId] = voice.split("::");
      let made: Production;
      try {
        made = await sectionsApi.create({
          title,
          ...(scriptId ? { script_version_id: scriptId } : { script_text: scriptText }),
          section_seconds: seconds,
          ...(voiceId ? { voice: { provider, voice_id: voiceId } } : {}),
          ...(acceptUnverified ? { accept_unverified_script: true } : {}),
        });
      } catch (reason) {
        // The script's research check did not pass: say so and offer the explicit override.
        if (reason instanceof ApiError && reason.statusCode === 409) setUnverified(reason.message);
        throw reason;
      }
      setUnverified(null);
      setAcceptUnverified(false);
      setScriptText("");
      await open(made.id);
    }, "Production created. Section 1 is being produced.");
  }

  async function audition() {
    const [provider, voiceId] = (voice || `${diagnostics?.narration.default.provider}::${diagnostics?.narration.default.voice_id}`).split("::");
    setSample(null);
    await act("Auditioning", async () => {
      let state = await sectionsApi.audition({ provider, voice_id: voiceId });
      for (let tries = 0; tries < 60 && state.status === "running"; tries += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 1500));
        state = await sectionsApi.auditionStatus(state.id);
      }
      if (state.status !== "ready" || !state.key) throw new Error(state.error ?? "The voice sample was not ready in time.");
      setSample(sectionFileUrl(state.key));
    });
  }

  const current = section?.current ?? null;
  const failing = current?.quality.passed === false;
  const waitingForWorker = diagnostics !== null && !diagnostics.worker.online;
  const finalFailing = production?.final_report?.passed === false;

  return (
    <section className="audio-panel pq-panel sec-studio" aria-label="Production Studio">
      <header className="pq-head">
        <div>
          <h2>Production Studio</h2>
          <p className="audio-muted">
            Pictures, narration, music, sound and editing are made together, one section at a time. Nothing after a
            section is made until you approve it. The finished film then goes on to short-form and publishing.
          </p>
        </div>
        <button className="audio-secondary-button" onClick={() => void refresh()} type="button">
          <RefreshCw size={14} /> Refresh
        </button>
      </header>

      {error ? <p className="audio-error-banner" role="alert">{error}</p> : null}
      {done ? <p className="audio-success-banner" role="status">{done}</p> : null}
      {waitingForWorker ? (
        <p className="audio-error-banner" role="status">
          No production worker is running. Sections stay queued until one starts.
        </p>
      ) : null}

      <div className="pq-grid sec-top">
        <div className="pq-step">
          <h3>New production</h3>
          <label className="audio-field">
            <span>Approved script</span>
            <select
              onChange={(event) => {
                setScriptId(event.target.value);
                setUnverified(null);
                setAcceptUnverified(false);
              }}
              value={scriptId}
            >
              <option value="">Paste a script instead</option>
              {scripts.map((script) => (
                <option key={script.version_id} value={script.version_id}>
                  {script.title} (v{script.version_number})
                </option>
              ))}
            </select>
          </label>
          {scriptId ? null : (
            <>
              <label className="audio-field">
                <span>Title</span>
                <input maxLength={300} onChange={(event) => setTitle(event.target.value)} value={title} />
              </label>
              <label className="audio-field">
                <span>Narration script</span>
                <textarea onChange={(event) => setScriptText(event.target.value)} rows={5} value={scriptText} />
              </label>
            </>
          )}
          <div className="ref-row">
            <label className="audio-field">
              <span>Section length</span>
              <select
                onChange={(event) => {
                  if (event.target.value === "custom") setCustom(true);
                  else {
                    setCustom(false);
                    setSeconds(Number(event.target.value));
                  }
                }}
                value={custom ? "custom" : String(seconds)}
              >
                {LENGTHS.map((length) => (
                  <option key={length} value={length}>
                    {length} seconds ({length * 30} frames)
                  </option>
                ))}
                <option value="custom">Custom</option>
              </select>
            </label>
            {custom ? (
              <label className="audio-field">
                <span>Seconds</span>
                <input max={120} min={5} onChange={(event) => setSeconds(Number(event.target.value))} type="number" value={seconds} />
              </label>
            ) : null}
          </div>
          <div className="ref-row">
            <label className="audio-field">
              <span>Narration voice</span>
              <select onChange={(event) => setVoice(event.target.value)} value={voice}>
                <option value="">
                  Default{diagnostics ? ` — ${diagnostics.narration.default.voice_id} (${diagnostics.narration.default.provider})` : ""}
                </option>
                {(diagnostics?.narration.engines ?? [])
                  .filter((engine) => engine.configured)
                  .flatMap((engine) =>
                    engine.voices.map((entry) => (
                      <option key={`${engine.provider}::${entry.voice_id}`} value={`${engine.provider}::${entry.voice_id}`}>
                        {entry.label} ({engine.provider})
                      </option>
                    )),
                  )}
              </select>
            </label>
            <button className="audio-secondary-button" disabled={busy !== null} onClick={() => void audition()} type="button">
              {busy === "Auditioning" ? <LoaderCircle className="spin" size={12} /> : <Play size={12} />} Audition
            </button>
          </div>
          {sample ? <audio className="sec-audio" controls src={sample} /> : null}
          {unverified ? (
            <div className="sec-unverified">
              <p>{unverified}</p>
              <label className="ref-check">
                <input checked={acceptUnverified} onChange={(event) => setAcceptUnverified(event.target.checked)} type="checkbox" />
                <span>Produce it anyway. Every section will carry a warning that its facts are not verified.</span>
              </label>
            </div>
          ) : null}
          <button
            className="audio-primary-button"
            disabled={busy !== null || (!scriptId && scriptText.trim().length < 40) || (unverified !== null && !acceptUnverified)}
            onClick={() => void create()}
            type="button"
          >
            <Clapperboard size={14} /> Start production
          </button>
        </div>

        <div className="pq-step">
          <h3>Productions</h3>
          {productions.length === 0 ? <p className="audio-muted">No production yet.</p> : null}
          <div className="pq-content-list">
            {productions.map((row) => (
              <div className={`pq-option ref-job ${row.id === productionId ? "is-on" : ""}`} key={row.id}>
                <button className="ref-link" onClick={() => void open(row.id)} type="button">
                  {row.title}
                </button>
                <span className="pq-state">
                  {row.sections_approved} of {row.duration_seconds === null ? "about " : ""}
                  {row.estimated_sections} approved
                </span>
              </div>
            ))}
          </div>
          {diagnostics ? (
            <dl className="ref-diag sec-diag">
              <dt>Worker</dt>
              <dd className={diagnostics.worker.online ? "ref-ok" : "ref-bad"}>{diagnostics.worker.online ? "Online" : "Offline"}</dd>
              <dt>Queue</dt>
              <dd>
                {diagnostics.queue.waiting} waiting, {diagnostics.queue.working} working, {diagnostics.queue.awaiting_review} for review,{" "}
                {diagnostics.queue.failed} failed
              </dd>
              <dt>Blender 3D</dt>
              <dd className={diagnostics.blender.installed ? "ref-ok" : "ref-bad"}>
                {diagnostics.blender.installed ? diagnostics.blender.version ?? "Installed" : "Not installed — 3D shots fall back to 2D and are reported"}
              </dd>
              <dt>Sources</dt>
              <dd>
                {diagnostics.providers.filter((p) => p.status === "active").map((p) => p.provider).join(", ") || "none"}
              </dd>
              <dt>Not available</dt>
              <dd className="audio-muted">
                {diagnostics.providers.filter((p) => p.status !== "active").map((p) => `${p.provider} (${p.note})`).join("; ") || "—"}
              </dd>
            </dl>
          ) : null}
        </div>
      </div>

      {production ? (
        <div className="sec-body">
          {production.story?.genre_label || production.story?.removed?.length ? (
            <p className="sec-story">
              {production.story?.genre_label ? (
                <>
                  <strong>{production.story.genre_label}</strong>
                  {production.story.hook ? ` · opens with ${production.story.hook.replaceAll("_", " ")}` : ""}
                  {production.story.arc ? ` · ${production.story.arc.replaceAll("_", " ")}` : ""}
                  {production.story.outro ? ` · ends on ${production.story.outro.replaceAll("_", " ")}` : ""}
                </>
              ) : null}
              {production.story?.removed?.length ? (
                <span title={production.story.removed.map((row) => `${row.text} (${row.reason})`).join("\n")}>
                  {" "}
                  · {production.story.removed.length} script line{production.story.removed.length === 1 ? "" : "s"} not narrated
                  (template text or repeats)
                </span>
              ) : null}
            </p>
          ) : null}
          {production.creative_brief?.film_brief ? (
            <details className="sec-brief">
              <summary>
                <strong>Direction</strong> · reference {shown(production.creative_brief.film_brief.settings.reference?.value)}
                <span className="audio-muted"> ({production.creative_brief.reference_basis})</span>
                {Object.entries(production.creative_brief.film_brief.basis_counts).map(([basis, count]) => (
                  <span className={`sec-basis sec-basis-${basis.toLowerCase()}`} key={basis}>
                    {count} {basis.toLowerCase()}
                  </span>
                ))}
              </summary>
              <p className="audio-muted">
                Observed = measured on the saved reference. Inferred = worked out from the script or from looking at the reference. Default
                = house value, not measured. Edited = set by a person.
              </p>
              {production.creative_brief.film_subject ? (
                <p className="sec-story">
                  <strong>The film is about</strong>{" "}
                  {[
                    ...(production.creative_brief.film_subject.people ?? []),
                    ...(production.creative_brief.film_subject.organisations ?? []),
                    ...(production.creative_brief.film_subject.places ?? []),
                  ].join(", ") || "no named person or place found in the script"}
                  {production.creative_brief.film_subject.era ? ` · around ${production.creative_brief.film_subject.era}` : ""}. Picture
                  searches start from these names.
                </p>
              ) : null}
              <table className="sec-brief-table">
                <tbody>
                  {Object.entries(production.creative_brief.film_brief.settings).map(([key, row]) => (
                    <tr key={key}>
                      <th scope="row">{key.replaceAll("_", " ").replaceAll(".", " · ")}</th>
                      <td>{shown(row.value)}</td>
                      <td>
                        <span className={`sec-basis sec-basis-${row.basis.toLowerCase()}`}>{row.basis.toLowerCase()}</span>
                      </td>
                      <td className="audio-muted">{row.source}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <ul className="sec-rules">
                {production.creative_brief.film_brief.rules.map((rule) => (
                  <li key={rule}>{rule}</li>
                ))}
              </ul>
            </details>
          ) : null}
          <div className="sec-strip" role="tablist">
            {(production.sections ?? []).map((row) => (
              <button
                aria-selected={row.id === sectionId}
                className={`sec-chip sec-${row.status} ${row.id === sectionId ? "is-on" : ""}`}
                key={row.id}
                onClick={() => void openSection(row)}
                role="tab"
                type="button"
              >
                <strong>{String(row.number).padStart(3, "0")}</strong>
                <span>{STATUS[row.status] ?? row.status}</span>
              </button>
            ))}
            {Array.from({ length: Math.max(production.estimated_sections - (production.sections?.length ?? 0), 0) }).map((_, index) => (
              <span className="sec-chip sec-locked-out" key={`later-${index}`}>
                <strong>{String((production.sections?.length ?? 0) + index + 1).padStart(3, "0")}</strong>
                <span>Waits for approval</span>
              </span>
            ))}
          </div>

          {section ? (
            <div className="sec-main">
              <div className="sec-player">
                <h3>
                  Section {String(section.number).padStart(3, "0")} · frames {section.start_frame}–{section.end_frame - 1} ·{" "}
                  {section.start_seconds.toFixed(2)}–{section.end_seconds.toFixed(2)} s
                  {section.current_version ? ` · version ${section.current_version}` : ""}
                </h3>
                {current?.preview_key ? (
                  <video className="sec-video" controls key={current.preview_key} src={sectionFileUrl(current.preview_key)} />
                ) : (
                  <div className="sec-video sec-empty">No preview yet</div>
                )}
                {!SETTLED.has(section.status) ? (
                  <div className="sec-progress" role="status">
                    <span>
                      {WAITING.has(section.status) && waitingForWorker
                        ? "Waiting for a worker"
                        : `${STATUS[section.status] ?? section.status} · ${Math.round(section.progress * 100)}%`}
                    </span>
                    <progress max={1} value={section.progress} />
                    <span className="audio-muted">{section.stage}</span>
                    <button className="audio-secondary-button" onClick={() => void act("Cancelling", () => sectionsApi.cancel(section.id))} type="button">
                      <Square size={12} /> Cancel
                    </button>
                  </div>
                ) : null}
                {FAILED.has(section.status) ? (
                  <div className="sec-progress">
                    <span className="ref-bad">{section.error_message ?? STATUS[section.status]}</span>
                    <span className="audio-muted">
                      Attempt {section.attempt_count} of {section.max_attempts}
                      {section.next_attempt_at ? "; it will be retried automatically" : ""}.
                    </span>
                    <button className="audio-secondary-button" onClick={() => void act("Retrying", () => sectionsApi.retry(section.id))} type="button">
                      <RotateCcw size={12} /> Retry now
                    </button>
                  </div>
                ) : null}
                {section.continuity_stale ? (
                  <p className="pq-warn">An earlier section changed after this one was made. Request a revision to match it.</p>
                ) : null}

                {section.status === "awaiting_human_review" || section.status === "approved" ? (
                  <div className="sec-decide">
                    {section.status === "awaiting_human_review" ? (
                      <>
                        {failing ? (
                          <label className="ref-check">
                            <input checked={acknowledge} onChange={(event) => setAcknowledge(event.target.checked)} type="checkbox" />
                            <span>Approve despite {current?.quality.fail_count} failing check(s)</span>
                          </label>
                        ) : null}
                        <button
                          className="audio-primary-button sec-approve"
                          disabled={busy !== null || (failing && !acknowledge)}
                          onClick={() =>
                            void act(
                              "Approving",
                              () => sectionsApi.approve(section.id, acknowledge),
                              section.is_last ? "Approved. The film is being assembled." : "Approved and locked. The next section has started.",
                            )
                          }
                          type="button"
                        >
                          <Check size={14} /> APPROVE SECTION
                        </button>
                      </>
                    ) : (
                      <p className="ref-ok">Approved and locked (version {section.approved_version}).</p>
                    )}
                    <label className="audio-field">
                      <span>What should change?</span>
                      <textarea
                        onChange={(event) => setInstructions(event.target.value)}
                        placeholder="For example: no music here, replace the pictures, slower pacing, no 3D"
                        rows={2}
                        value={instructions}
                      />
                    </label>
                    <button
                      className="audio-secondary-button"
                      disabled={busy !== null || instructions.trim().length < 3}
                      onClick={() =>
                        void act("Revising", async () => {
                          await sectionsApi.revise(section.id, instructions);
                          setInstructions("");
                        }, "Revision requested. A new version is being made; the old one is kept.")
                      }
                      type="button"
                    >
                      <RotateCcw size={12} /> REQUEST REVISION
                    </button>
                  </div>
                ) : null}

                {section.versions.length > 1 ? (
                  <div className="sec-versions">
                    <span className="audio-muted">Versions:</span>
                    {section.versions.map((entry) => (
                      <button
                        className="audio-secondary-button"
                        disabled={entry.version === section.current_version}
                        key={entry.version}
                        onClick={() =>
                          void act("Comparing", async () => setComparison(await sectionsApi.compare(section.id, entry.version, section.current_version)))
                        }
                        type="button"
                      >
                        Compare v{entry.version} with v{section.current_version}
                      </button>
                    ))}
                  </div>
                ) : null}
                {comparison ? (
                  <div className="sec-compare">
                    {[comparison.a, comparison.b].map((side) => (
                      <figure key={side.version}>
                        <figcaption>
                          Version {side.version}
                          {side.instructions ? ` — “${side.instructions}”` : ""}
                        </figcaption>
                        {side.preview_key ? <video className="sec-video" controls src={sectionFileUrl(side.preview_key)} /> : null}
                      </figure>
                    ))}
                    <ul>
                      {comparison.changes.map((change) => (
                        <li key={change}>{change}</li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </div>

              <div className="sec-detail">
                <div className="sec-tabs" role="tablist">
                  {(["storyboard", "assets", "audio", "quality", "continuity"] as const).map((name) => (
                    <button aria-selected={tab === name} className={tab === name ? "is-on" : ""} key={name} onClick={() => setTab(name)} role="tab" type="button">
                      {name === "quality" && current?.quality.fail_count ? `quality (${current.quality.fail_count})` : name}
                    </button>
                  ))}
                </div>
                {!current ? <p className="audio-muted">This section has no rendered version yet.</p> : null}

                {current && tab === "storyboard" ? (
                  <div className="sec-scroll">
                    {current.storyboard?.directives?.understood?.length ? (
                      <p className="audio-muted">Applied from your instructions: {current.storyboard.directives.understood.join("; ")}.</p>
                    ) : null}
                    {current.storyboard?.directives?.not_interpreted ? (
                      <p className="pq-warn">Not understood, so not applied: “{current.storyboard.directives.not_interpreted}”.</p>
                    ) : null}
                    {current.storyboard?.scene_plan ? (
                      <p className={current.storyboard.scene_plan.valid ? "ref-ok" : "ref-bad"}>
                        Shot plan {current.storyboard.scene_plan.valid ? "checked" : "does not hold"}: {current.storyboard.scene_plan.shots}{" "}
                        shots, every frame accounted for ({current.storyboard.scene_plan.schema}).
                        {current.storyboard.scene_plan.problems.length ? ` ${current.storyboard.scene_plan.problems.join("; ")}` : ""}
                      </p>
                    ) : null}
                    {(current.storyboard?.shots ?? []).map((shot) => (
                      <details className="sec-shot" key={shot.shot_id}>
                        <summary>
                          <strong>{shot.shot_id}</strong> {shot.kind} · frames {shot.start_frame}–{shot.end_frame - 1} ({shot.frames}) ·{" "}
                          {shot.start_seconds.toFixed(2)}–{shot.end_seconds.toFixed(2)} s
                          {shot.scene_spec ? <span className="sec-basis">{shot.scene_spec.renderer}</span> : null}
                          <span className="audio-muted"> {shot.narration}</span>
                        </summary>
                        <dl>
                          {shot.direction ? (
                            <>
                              <dt>Director</dt>
                              <dd>
                                {shot.direction.intent}: {shot.direction.reason || shot.direction.treatment} · emphasis{" "}
                                {shot.direction.emphasis}
                              </dd>
                              <dt>Camera move</dt>
                              <dd>
                                {shot.direction.camera.replaceAll("_", " ")}
                                {shot.direction.camera_easing ? ` (${shot.direction.camera_easing.replaceAll("_", " ")})` : ""} —{" "}
                                {shot.direction.camera_reason}
                              </dd>
                              <dt>Cut in</dt>
                              <dd>
                                {shot.direction.transition.replaceAll("_", " ")}
                                {shot.scene_spec?.transition_in.frames ? `, ${shot.scene_spec.transition_in.frames} frames` : ""} —{" "}
                                {shot.direction.transition_reason}
                              </dd>
                              {shot.scene_spec?.audio_cues.length ? (
                                <>
                                  <dt>Sound on frames</dt>
                                  <dd>{shot.scene_spec.audio_cues.map((cue) => `${cue.sfx} @${cue.frame}`).join(", ")}</dd>
                                </>
                              ) : null}
                            </>
                          ) : null}
                          <dt>Visual concept</dt><dd>{show(shot.visual_concept)}</dd>
                          <dt>Script context</dt><dd>{show(shot.script_context)}</dd>
                          <dt>Narration timing</dt><dd>{shot.word_timing}</dd>
                          <dt>Asset needed</dt><dd>{show(shot.asset_requirement)}</dd>
                          <dt>Search plan</dt><dd>{show(shot.search_plan)}</dd>
                          <dt>Assets shown</dt><dd>{shot.assets.map((asset) => `${asset.title} (${asset.provider})`).join("; ") || "Generated graphic"}</dd>
                          <dt>Composition</dt><dd>{show(shot.composition)}</dd>
                          <dt>Camera</dt><dd>{show(shot.camera)}</dd>
                          <dt>Motion graphics</dt><dd>{show(shot.motion_graphics)}</dd>
                          <dt>Lighting</dt><dd>{show(shot.lighting)}</dd>
                          <dt>Grade</dt><dd>{show(shot.colour_grade)}</dd>
                          <dt>Sound effects</dt><dd>{show(shot.sound_effects)}</dd>
                          <dt>Transitions</dt><dd>in {shot.transition_in} · out {shot.transition_out}</dd>
                          <dt>Evidence</dt><dd>{show(shot.evidence)}</dd>
                          <dt>Rights</dt><dd>{show(shot.rights)}</dd>
                        </dl>
                      </details>
                    ))}
                  </div>
                ) : null}

                {current && tab === "assets" ? (
                  <div className="sec-scroll">
                    <p className="audio-muted">To replace a picture, request a revision saying “replace the pictures”.</p>
                    {(current.assets ?? []).map((asset) => (
                      <div className={`sec-asset ${asset.selected ? "is-used" : ""}`} key={asset.asset_id}>
                        {asset.storage_key && asset.media_kind === "image" ? (
                          // eslint-disable-next-line @next/next/no-img-element
                          <img alt="" src={sectionFileUrl(asset.storage_key)} />
                        ) : (
                          <span className="sec-thumb">{asset.media_kind}</span>
                        )}
                        <div>
                          <strong>{asset.title || asset.asset_id}</strong>
                          <span className={asset.selected ? "ref-ok" : "audio-muted"}>
                            {asset.selected ? "Used" : `Not used — ${asset.rejected_reason || "ranked lower"}`}
                          </span>
                          <span>
                            {asset.asset_type.replaceAll("_", " ")} · {asset.provider} · {asset.licence_name || "no licence stated"} · commercial use{" "}
                            {asset.commercial_use}
                          </span>
                          <span>Identity: {asset.verification_status.replaceAll("_", " ")}</span>
                          {asset.source_url ? (
                            <a href={asset.source_url} rel="noreferrer" target="_blank">
                              Source record
                            </a>
                          ) : null}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : null}

                {current && tab === "audio" ? (
                  <div className="sec-scroll">
                    <dl className="ref-diag">
                      <dt>Voice</dt><dd>{show(current.audio_cues?.narration?.voice)}</dd>
                      <dt>Levels</dt><dd>{show(current.audio_cues?.levels)}</dd>
                      <dt>Music</dt><dd>{(current.audio_cues?.music ?? []).map(show).join(" | ") || "Silence in this section"}</dd>
                      <dt>Effects placed</dt><dd>{(current.audio_cues?.sfx ?? []).map(show).join(" | ") || "None"}</dd>
                      <dt>Effects left out</dt><dd>{(current.audio_cues?.sfx_not_placed ?? []).map(show).join(" | ") || "None"}</dd>
                      <dt>Ambience</dt><dd>{(current.audio_cues?.ambience ?? []).map(show).join(" | ") || "None"}</dd>
                    </dl>
                    {(["narration", "music", "sfx", "ambience", "mix"] as const).map((stem) =>
                      current.stems[stem] ? (
                        <label className="audio-field" key={stem}>
                          <span>{stem}</span>
                          <audio className="sec-audio" controls preload="none" src={sectionFileUrl(current.stems[stem])} />
                        </label>
                      ) : null,
                    )}
                  </div>
                ) : null}

                {current && tab === "quality" ? (
                  <div className="sec-scroll">
                    <p className={current.quality.passed ? "ref-ok" : "ref-bad"}>
                      <QaBadge qa={current.quality.qa} /> {current.quality.passed ? "Passed" : "Has failing checks"} · score{" "}
                      {current.quality.score ?? "—"} · {current.quality.fail_count ?? 0} failing, {current.quality.warn_count ?? 0} warnings
                    </p>
                    {current.quality.creative ? (
                      <p className="audio-muted">
                        Words on screen {Math.round(current.quality.creative.text_share * 100)}% of the time (limit 40%) · real pictures{" "}
                        {Math.round(current.quality.creative.real_picture_share * 100)}% · {current.quality.creative.distinct_treatments}{" "}
                        different treatments · camera {shown(current.quality.creative.camera_moves)} · cuts{" "}
                        {shown(current.quality.creative.transitions)}
                      </p>
                    ) : null}
                    {current.quality.plan_repairs?.length ? (
                      <>
                        <h4>Repaired before rendering</h4>
                        <ul className="sec-rules">
                          {current.quality.plan_repairs.map((row, index) => (
                            <li key={`${row.shot}-${index}`}>
                              Shot {row.shot}: {row.action} ({row.problem.replaceAll("_", " ")})
                            </li>
                          ))}
                        </ul>
                      </>
                    ) : null}
                    <Findings
                      busy={busy !== null || section.locked}
                      items={current.quality.findings ?? []}
                      onRepair={(finding) =>
                        void act(
                          "Revising",
                          () => sectionsApi.revise(section.id, finding.repair?.instruction ?? ""),
                          "Repair requested. Only this section is made again; the old version is kept.",
                        )
                      }
                    />
                    {current.quality.style ? (
                      <>
                        <h4>Against the style profile {current.quality.style.profile}</h4>
                        <ul className="sec-findings">
                          {(current.quality.style.dimensions ?? []).map((row) => (
                            <li className={row.status === "ok" ? "" : "is-warn"} key={row.dimension}>
                              <strong>{row.dimension}</strong>
                              <span>{row.note}</span>
                              {row.status === "ok" ? null : <em>Fix: {row.fix}</em>}
                            </li>
                          ))}
                        </ul>
                        <p className="audio-muted">{current.quality.style.note}</p>
                      </>
                    ) : (
                      <p className="audio-muted">No approved style profile is attached, so style was not compared.</p>
                    )}
                  </div>
                ) : null}

                {current && tab === "continuity" ? (
                  <div className="sec-scroll">
                    <h4>Carried in from the previous section</h4>
                    <dl className="ref-diag">
                      {Object.entries(current.continuity_in ?? {}).length === 0 ? <dd>This is the first section.</dd> : null}
                      {Object.entries(current.continuity_in ?? {}).map(([key, value]) => (
                        <div className="ref-diag-row" key={key}>
                          <dt>{key.replaceAll("_", " ")}</dt>
                          <dd>{show(value)}</dd>
                        </div>
                      ))}
                    </dl>
                    <h4>Saved for the next section</h4>
                    <div className="sec-frames">
                      {((current.continuity?.final_frames as string[] | undefined) ?? []).map((key) => (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img alt="Final frame" key={key} src={sectionFileUrl(key)} />
                      ))}
                    </div>
                    <dl className="ref-diag">
                      {Object.entries(current.continuity ?? {}).map(([key, value]) => (
                        <div className="ref-diag-row" key={key}>
                          <dt>{key.replaceAll("_", " ")}</dt>
                          <dd>{show(value)}</dd>
                        </div>
                      ))}
                    </dl>
                  </div>
                ) : null}
              </div>
            </div>
          ) : null}

          <YourMaterial
            onRebuild={(id) =>
              act(
                "Revising",
                () => sectionsApi.revise(id, "Use my added material."),
                "A new version is being made with your material; the old one is kept.",
              )
            }
            production={production}
            section={section}
          />

          <div className="sec-final">
            <h3>Finished documentary</h3>
            {production.status === "in_production" ? (
              <p className="audio-muted">
                {production.sections_approved} section(s) approved. The film is assembled when every section is approved.
              </p>
            ) : null}
            {["assembling", "assembling_running"].includes(production.status) ? (
              <p role="status">
                <LoaderCircle className="spin" size={14} /> Joining the approved sections and mastering the sound.
              </p>
            ) : null}
            {production.status === "assembly_failed" ? (
              <p className="ref-bad">
                Assembly failed: {production.error_message}{" "}
                <button className="audio-secondary-button" onClick={() => void act("Assembling", () => sectionsApi.assemble(production.id))} type="button">
                  Try again
                </button>
              </p>
            ) : null}
            {production.final_key && ["awaiting_final_approval", "approved"].includes(production.status) ? (
              <>
                <video className="sec-video sec-final-video" controls src={sectionFileUrl(production.final_key)} />
                <Findings items={production.final_report?.findings ?? []} />
                <UploadPackage onChange={refresh} production={production} />
                {production.status === "approved" ? (
                  <p className="ref-ok">
                    Approved for delivery. <a href={sectionFileUrl(production.final_key)}>Download the film</a>
                  </p>
                ) : (
                  <div className="sec-decide">
                    {finalFailing ? (
                      <label className="ref-check">
                        <input checked={acknowledge} onChange={(event) => setAcknowledge(event.target.checked)} type="checkbox" />
                        <span>Approve despite failing checks</span>
                      </label>
                    ) : null}
                    <button
                      className="audio-primary-button sec-approve"
                      disabled={busy !== null || (finalFailing && !acknowledge)}
                      onClick={() => void act("Approving", () => sectionsApi.approveFinal(production.id, acknowledge), "The documentary is approved. It is now in the Short-Form Studio and the Publishing Studio.")}
                      type="button"
                    >
                      <Check size={14} /> APPROVE FINAL DOCUMENTARY
                    </button>
                  </div>
                )}
              </>
            ) : null}
            <button
              className="audio-secondary-button"
              disabled={busy !== null}
              onClick={() =>
                void act("Cleaning", async () => {
                  const swept = await sectionsApi.cleanup(production.id);
                  setDone(`Removed ${swept.versions_removed} superseded version(s), ${(swept.bytes_freed / 1e6).toFixed(1)} MB. Approved versions are kept.`);
                })
              }
              type="button"
            >
              <Trash2 size={12} /> Remove superseded versions
            </button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
