"use client";

import { Check, Clapperboard, LoaderCircle, RefreshCw, RotateCcw, Square, Star, Upload } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  referenceApi,
  referenceFileUrl,
  type AnalysisJob,
  type Artifacts,
  type ProfileComparison,
  type ProjectAssignment,
  type ReferenceDiagnostics,
  type Shot,
  type StyleProfileSummary,
  type TextEvent,
} from "@/lib/reference-api";

function message(reason: unknown): string {
  return reason instanceof Error ? reason.message : "Something went wrong. Try again.";
}

function clock(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds - m * 60;
  return `${String(m).padStart(2, "0")}:${s.toFixed(3).padStart(6, "0")}`;
}

const ACTIVE = new Set(["queued", "running"]);

const STATE_LABEL: Record<string, string> = {
  analysis_queued: "Queued for analysis",
  analysis_running: "Analysing",
  completed: "Completed",
  analysis_failed: "Analysis failed",
  cancelled: "Cancelled",
  retry_pending: "Waiting to retry",
};

function ago(iso: string | null): string {
  if (!iso) return "never";
  const seconds = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
  if (seconds < 90) return `${seconds} s ago`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`;
  return new Date(iso).toLocaleString();
}

function gigabytes(bytes: number): string {
  return `${(bytes / 1e9).toFixed(1)} GB`;
}

/**
 * Reference Studio: upload a reference documentary, analyse an interval frame by frame,
 * read what was measured (shots, on-screen text, artifacts, limitations), and turn it into
 * a versioned style profile that drives production once it is approved. The reference is
 * studied, never used as footage.
 */
export function ReferenceStudio() {
  const [jobs, setJobs] = useState<AnalysisJob[]>([]);
  const [videos, setVideos] = useState<Record<string, string>>({});
  const [profiles, setProfiles] = useState<StyleProfileSummary[]>([]);
  const [selectedJob, setSelectedJob] = useState<string>("");
  const [artifacts, setArtifacts] = useState<Artifacts | null>(null);
  const [shots, setShots] = useState<Shot[]>([]);
  const [texts, setTexts] = useState<TextEvent[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [urlOffset, setUrlOffset] = useState(0);
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(300);
  const [whole, setWhole] = useState(true);
  const [upload, setUpload] = useState<{ state: string; fraction: number } | null>(null);
  const [diagnostics, setDiagnostics] = useState<ReferenceDiagnostics | null>(null);
  const [bibleParts, setBibleParts] = useState<string[]>([]);
  const [bibleText, setBibleText] = useState<string | null>(null);
  const [compareA, setCompareA] = useState("");
  const [compareB, setCompareB] = useState("");
  const [comparison, setComparison] = useState<ProfileComparison | null>(null);
  const [projectId, setProjectId] = useState("");
  const [assignProfile, setAssignProfile] = useState("");
  const [overrides, setOverrides] = useState("{}");
  const [assignment, setAssignment] = useState<ProjectAssignment | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      // Each list loads on its own: one slow or failed call must not blank the others.
      const [nextJobs, nextVideos, nextProfiles, nextDiagnostics] = await Promise.allSettled([
        referenceApi.jobs(),
        referenceApi.videos(),
        referenceApi.profiles(),
        referenceApi.diagnostics(),
      ]);
      if (nextDiagnostics.status === "fulfilled") setDiagnostics(nextDiagnostics.value);
      if (nextJobs.status === "fulfilled") setJobs(nextJobs.value.items);
      if (nextVideos.status === "fulfilled") {
        setVideos(Object.fromEntries(nextVideos.value.items.map((video) => [video.id, video.title])));
      }
      if (nextProfiles.status === "fulfilled") setProfiles(nextProfiles.value.items);
      const failed = [nextJobs, nextVideos, nextProfiles].find((result) => result.status === "rejected");
      if (failed && failed.status === "rejected") setError(message(failed.reason));
    } catch (reason) {
      setError(message(reason));
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  // Poll while an analysis is queued or running.
  const running = jobs.some((job) => ACTIVE.has(job.status));
  useEffect(() => {
    if (!running) return;
    const tick = window.setInterval(() => void load(), 3000);
    return () => window.clearInterval(tick);
  }, [running, load]);

  const openJob = useCallback(async (jobId: string) => {
    setSelectedJob(jobId);
    setArtifacts(null);
    setShots([]);
    setTexts([]);
    try {
      const [nextArtifacts, nextShots, nextTexts] = await Promise.all([
        referenceApi.artifacts(jobId),
        referenceApi.shots(jobId),
        referenceApi.text(jobId),
      ]);
      setArtifacts(nextArtifacts);
      setShots(nextShots.items);
      setTexts(nextTexts.items);
    } catch (reason) {
      setError(message(reason));
    }
  }, []);

  async function act(label: string, work: () => Promise<unknown>, success?: string) {
    setBusy(label);
    setError(null);
    setDone(null);
    try {
      await work();
      if (success) setDone(success);
      await load();
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(null);
    }
  }

  async function uploadAndAnalyse() {
    if (!file) return;
    setBusy("Uploading");
    setError(null);
    setDone(null);
    setUpload({ state: "uploading", fraction: 0 });
    try {
      const video = await referenceApi.upload(file, { title, sourceUrl, urlOffset }, (fraction) =>
        setUpload({ state: fraction >= 1 ? "validating" : "uploading", fraction }),
      );
      setUpload({ state: "uploaded", fraction: 1 });
      await referenceApi.analyse(video.id, {
        start_seconds: whole ? 0 : start,
        end_seconds: whole ? null : end,
        ocr: true,
        transcript: true,
      });
      setFile(null);
      setUpload(null);
      setDone("Uploaded and checked. The analysis is queued.");
      await load();
    } catch (reason) {
      setUpload({ state: "upload_failed", fraction: 0 });
      setError(message(reason));
    } finally {
      setBusy(null);
    }
  }

  async function runCompare() {
    if (!compareA || !compareB) return;
    await act("Comparing", async () => setComparison(await referenceApi.compare(compareA, compareB)));
  }

  async function loadAssignment() {
    if (!projectId) return;
    await act("Loading", async () => setAssignment(await referenceApi.assignment(projectId.trim())));
  }

  async function saveAssignment() {
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(overrides || "{}") as Record<string, unknown>;
    } catch {
      setError("Overrides must be JSON, for example {\"captions\": {\"max_words\": 5}}.");
      return;
    }
    await act(
      "Assigning",
      async () => {
        await referenceApi.assign(projectId.trim(), assignProfile || null, parsed);
        setAssignment(await referenceApi.assignment(projectId.trim()));
      },
      "Saved. The next render of this project uses it.",
    );
  }

  const approved = useMemo(() => profiles.filter((profile) => profile.status === "approved"), [profiles]);
  const job = jobs.find((entry) => entry.id === selectedJob) ?? null;
  const limitations = artifacts?.manifest.limitations ?? [];

  return (
    <section className="audio-panel pq-panel ref-studio" aria-label="Reference Studio">
      <header className="pq-head">
        <div>
          <h2>Reference Studio</h2>
          <p className="audio-muted">
            Analyse a reference documentary frame by frame and turn what it measures into a style profile. The
            reference is studied, never reused: no footage, voice or music from it reaches a render.
          </p>
        </div>
        <button className="audio-secondary-button" onClick={() => void load()} type="button">
          <RefreshCw size={14} /> Refresh
        </button>
      </header>

      {error ? <p className="audio-error-banner" role="alert">{error}</p> : null}
      {done ? <p className="audio-success-banner" role="status">{done}</p> : null}

      <div className="pq-grid">
        <div className="pq-step">
          <h3>1. Reference video</h3>
          <label className="audio-field">
            <span>Video file (MP4, MOV, MKV or WebM)</span>
            <input accept="video/*" onChange={(event) => setFile(event.target.files?.[0] ?? null)} type="file" />
          </label>
          <label className="audio-field">
            <span>Title</span>
            <input maxLength={240} onChange={(event) => setTitle(event.target.value)} value={title} />
          </label>
          <label className="audio-field">
            <span>Online source (optional, for the timebase note)</span>
            <input
              maxLength={500}
              onChange={(event) => setSourceUrl(event.target.value)}
              placeholder="https://www.youtube.com/watch?v=..."
              value={sourceUrl}
            />
          </label>
          <div className="ref-row">
            <label className="audio-field">
              <span>URL offset s</span>
              <input min={0} onChange={(event) => setUrlOffset(Number(event.target.value))} type="number" value={urlOffset} />
            </label>
            <label className="audio-field ref-check">
              <input checked={whole} onChange={(event) => setWhole(event.target.checked)} type="checkbox" />
              <span>Whole video</span>
            </label>
          </div>
          <div className="ref-row" hidden={whole}>
            <label className="audio-field">
              <span>From s</span>
              <input min={0} onChange={(event) => setStart(Number(event.target.value))} type="number" value={start} />
            </label>
            <label className="audio-field">
              <span>To s</span>
              <input min={1} onChange={(event) => setEnd(Number(event.target.value))} type="number" value={end} />
            </label>
          </div>
          <button
            className="audio-primary-button"
            disabled={!file || busy !== null || (!whole && end <= start)}
            onClick={() => void uploadAndAnalyse()}
            type="button"
          >
            {busy === "Uploading" ? <LoaderCircle className="spin" size={14} /> : <Upload size={14} />}
            {busy === "Uploading" ? "Uploading" : "Upload and analyse"}
          </button>
          {upload ? (
            <div className="ref-upload" role="status">
              <span>
                {upload.state === "uploading"
                  ? `Uploading ${Math.round(upload.fraction * 100)}%`
                  : upload.state === "validating"
                    ? "Sent. The server is checking the file"
                    : upload.state === "uploaded"
                      ? "Uploaded. Queuing the analysis"
                      : "Upload failed"}
              </span>
              <progress max={1} value={upload.fraction} />
            </div>
          ) : null}
        </div>

        <div className="pq-step">
          <h3>2. Analyses</h3>
          {jobs.length === 0 ? (
            <p className="audio-muted">No analysis yet. Upload a reference to start one.</p>
          ) : (
            <div className="pq-content-list">
              {jobs.map((entry) => (
                <div className={`pq-option ref-job ${selectedJob === entry.id ? "is-on" : ""}`} key={entry.id}>
                  <button className="ref-link" onClick={() => void openJob(entry.id)} type="button">
                    {videos[entry.reference_video_id] ?? "Reference"} ·{" "}
                    {entry.end_seconds == null
                      ? "whole video"
                      : `${clock(entry.start_seconds)}–${clock(entry.end_seconds)}`}
                  </button>
                  <span className={`pq-state ref-state-${entry.status}`}>
                    {entry.status === "queued" && diagnostics && !diagnostics.worker.online
                      ? "Waiting for a worker"
                      : (STATE_LABEL[entry.state] ?? entry.status)}
                    {entry.status === "running" ? ` ${Math.round(entry.progress * 100)}%` : ""}
                  </span>
                  {entry.status === "running" ? (
                    <span className="ref-progress">
                      <progress max={1} value={entry.progress} />
                      <span className="audio-muted">{entry.stage}</span>
                    </span>
                  ) : null}
                  {entry.state === "retry_pending" ? (
                    <span className="audio-muted">
                      Attempt {entry.attempt_count} of {entry.max_attempts} failed; next try {ago(entry.next_attempt_at).replace(" ago", "")}.
                    </span>
                  ) : null}
                  {entry.error_message ? <span className="pq-warn">{entry.error_message}</span> : null}
                  <span className="pq-row-actions">
                    {ACTIVE.has(entry.status) ? (
                      <button
                        className="audio-secondary-button"
                        onClick={() => void act("Cancelling", () => referenceApi.cancel(entry.id))}
                        type="button"
                      >
                        <Square size={12} /> Cancel
                      </button>
                    ) : null}
                    {entry.status === "succeeded" && typeof entry.summary.profile_id === "string" ? (
                      <label className="ref-check">
                        <input
                          checked={bibleParts.includes(entry.summary.profile_id)}
                          onChange={(event) => {
                            const id = entry.summary.profile_id as string;
                            setBibleParts((now) => (event.target.checked ? [...now, id] : now.filter((x) => x !== id)));
                          }}
                          type="checkbox"
                        />
                        <span>Use in Style Bible</span>
                      </label>
                    ) : null}
                    {entry.status === "failed" || entry.status === "cancelled" ? (
                      <button
                        className="audio-secondary-button"
                        onClick={() => void act("Retrying", () => referenceApi.retry(entry.id))}
                        type="button"
                      >
                        <RotateCcw size={12} /> Retry
                      </button>
                    ) : null}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="pq-step">
          <h3>Diagnostics</h3>
          {diagnostics ? (
            <dl className="ref-diag">
              <dt>Worker</dt>
              <dd className={diagnostics.worker.online ? "ref-ok" : "ref-bad"}>
                {diagnostics.worker.online ? "Online" : "Offline"} · last heartbeat {ago(diagnostics.worker.last_heartbeat)}
              </dd>
              <dt>Queue</dt>
              <dd>
                {diagnostics.queue.queued} waiting, {diagnostics.queue.running} running, {diagnostics.queue.failed} failed
                {diagnostics.queue.waiting_for_worker ? " — waiting for a worker" : ""}
              </dd>
              <dt>Current job</dt>
              <dd>
                {diagnostics.queue.current
                  ? `${videos[diagnostics.queue.current.reference_video_id] ?? "Reference"} · ${Math.round(diagnostics.queue.current.progress * 100)}% · ${diagnostics.queue.current.stage}`
                  : "None"}
              </dd>
              <dt>Last success</dt>
              <dd>{diagnostics.last_success ? ago(diagnostics.last_success.completed_at) : "None yet"}</dd>
              <dt>Last failure</dt>
              <dd>
                {diagnostics.last_failure
                  ? `${ago(diagnostics.last_failure.completed_at ?? diagnostics.last_failure.created_at)} — ${diagnostics.last_failure.error_message ?? "no message"}`
                  : "None"}
              </dd>
              <dt>Storage</dt>
              <dd className={diagnostics.storage.writable && !diagnostics.storage.low_space ? "" : "ref-bad"}>
                {diagnostics.storage.kind}, {diagnostics.storage.writable ? "writable" : "not writable"},{" "}
                {gigabytes(diagnostics.storage.free_bytes)} free of {gigabytes(diagnostics.storage.total_bytes)}
              </dd>
              {Object.entries(diagnostics.tools).map(([name, tool]) => {
                const available = tool.available;
                const detail = tool.version || tool.engine || "";
                return (
                  <div className="ref-diag-row" key={name}>
                    <dt>{name}</dt>
                    <dd className={available ? "ref-ok" : "ref-bad"}>
                      {available ? "Available" : "Missing"}
                      {detail ? ` · ${detail}` : ""}
                    </dd>
                  </div>
                );
              })}
            </dl>
          ) : (
            <p className="audio-muted">Diagnostics are not available.</p>
          )}
          <h3>Style Bible</h3>
          <p className="audio-muted">
            Tick two or more completed analyses, then combine them. Rules the references agree on become global
            style; where they differ stays a per-documentary choice.
          </p>
          <button
            className="audio-primary-button"
            disabled={bibleParts.length === 0 || busy !== null}
            onClick={() =>
              void act(
                "Combining",
                async () => {
                  const made = await referenceApi.buildBible(bibleParts, "neuro-documentary");
                  setBibleText((await referenceApi.bible(made.id)).markdown);
                  setBibleParts([]);
                },
                "Style Bible built as a draft. Approve it to direct production.",
              )
            }
            type="button"
          >
            <Clapperboard size={14} /> Build Style Bible from {bibleParts.length || "selected"} reference
            {bibleParts.length === 1 ? "" : "s"}
          </button>
          {bibleText ? <pre className="ref-bible">{bibleText}</pre> : null}
        </div>

        <div className="pq-step">
          <h3>3. Style profiles</h3>
          <p className="audio-muted">Only an approved profile drives production. Edits make a new draft version.</p>
          {profiles.length === 0 ? (
            <button
              className="audio-secondary-button"
              disabled={busy !== null}
              onClick={() => void act("Importing", () => referenceApi.seedBundled(), "Imported the bundled reference profile as a draft.")}
              type="button"
            >
              <Clapperboard size={14} /> Import the bundled reference profile
            </button>
          ) : null}
          <div className="pq-content-list">
            {profiles.map((profile) => (
              <div className="pq-option ref-job" key={profile.id}>
                <span className="pq-title">
                  {profile.name} v{profile.version}
                </span>
                <span className={`pq-state ref-state-${profile.status}`}>
                  {profile.status}
                  {profile.is_default ? " · default" : ""}
                </span>
                <span className="pq-row-actions">
                  <a
                    className="audio-secondary-button"
                    href={`/api/backend/api/v1/reference/profiles/${profile.id}`}
                    rel="noreferrer"
                    target="_blank"
                  >
                    View
                  </a>
                  <button
                    className="audio-secondary-button"
                    onClick={() => void act("Loading", async () => setBibleText((await referenceApi.bible(profile.id)).markdown))}
                    type="button"
                  >
                    Bible
                  </button>
                  {profile.status === "draft" ? (
                    <button
                      className="audio-secondary-button"
                      onClick={() => void act("Approving", () => referenceApi.approve(profile.id), `Approved ${profile.name} v${profile.version}.`)}
                      type="button"
                    >
                      <Check size={12} /> Approve
                    </button>
                  ) : null}
                  {profile.status === "approved" && !profile.is_default ? (
                    <button
                      className="audio-secondary-button"
                      onClick={() => void act("Defaulting", () => referenceApi.makeDefault(profile.id), `New videos now follow ${profile.name} v${profile.version}.`)}
                      type="button"
                    >
                      <Star size={12} /> Make default
                    </button>
                  ) : null}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>

      {job ? (
        <div className="pq-calendar ref-detail">
          <h3>
            Analysis of {videos[job.reference_video_id] ?? "the reference"} · {job.status}
          </h3>
          {artifacts ? (
            <>
              <p className="audio-muted">
                {String(artifacts.manifest.frames_decoded ?? "?")} frames measured from{" "}
                {String(artifacts.manifest.input_kind ?? "video")}, {shots.length} shots, {texts.length} text events.
                {job.summary.profile_id ? " A draft profile was created from it." : ""}
              </p>
              {limitations.length > 0 ? (
                <ul className="ref-limits">
                  {limitations.map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                </ul>
              ) : null}
              <div className="ref-files">
                {artifacts.files.map((name) => (
                  <a href={referenceFileUrl(job.id, name)} key={name} rel="noreferrer" target="_blank">
                    {name}
                  </a>
                ))}
              </div>
              {artifacts.files.includes("timeline.png") ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img alt="Shot timeline" className="ref-timeline" src={referenceFileUrl(job.id, "timeline.png")} />
              ) : null}
              <div className="ref-sheets">
                {artifacts.contact_sheets.map((name) => (
                  <a href={referenceFileUrl(job.id, name)} key={name} rel="noreferrer" target="_blank">
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img alt={name} className="ref-sheet" src={referenceFileUrl(job.id, name)} />
                  </a>
                ))}
              </div>
            </>
          ) : job.status === "succeeded" ? (
            <p className="audio-muted">Loading the results.</p>
          ) : (
            <p className="audio-muted">Results appear here when the analysis succeeds.</p>
          )}
          {shots.length > 0 ? (
            <div className="ref-table">
              <table>
                <thead>
                  <tr>
                    <th>Shot</th>
                    <th>Start</th>
                    <th>Length</th>
                    <th>In</th>
                    <th>Ground</th>
                    <th>Framing</th>
                    <th>Detail</th>
                    <th>Camera</th>
                    <th>Caption</th>
                  </tr>
                </thead>
                <tbody>
                  {shots.map((shot) => (
                    <tr key={shot.shot_id}>
                      <td>{shot.shot_id}</td>
                      <td>{clock(shot.start)}</td>
                      <td>{shot.duration.toFixed(2)} s</td>
                      <td>{shot.transition_in}</td>
                      <td>{shot.ground}</td>
                      <td>{shot.framing}</td>
                      <td>{shot.detail}</td>
                      <td>{shot.camera.replaceAll("_", " ")}</td>
                      <td>{Math.round(shot.caption_share * 100)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
          {texts.length > 0 ? (
            <div className="ref-table">
              <table>
                <thead>
                  <tr>
                    <th>Start</th>
                    <th>End</th>
                    <th>Kind</th>
                    <th>Place</th>
                    <th>Text</th>
                  </tr>
                </thead>
                <tbody>
                  {texts.map((text) => (
                    <tr key={text.id}>
                      <td>{clock(text.start)}</td>
                      <td>{clock(text.end)}</td>
                      <td>{text.category.replaceAll("_", " ")}</td>
                      <td>
                        {text.vertical} {text.horizontal}
                      </td>
                      <td>{text.text_status === "ok" ? text.text : <span className="audio-muted">unreadable</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="pq-grid ref-lower">
        <div className="pq-step">
          <h3>Compare two profiles</h3>
          <div className="ref-row">
            <select aria-label="First profile" onChange={(event) => setCompareA(event.target.value)} value={compareA}>
              <option value="">First</option>
              {profiles.map((profile) => (
                <option key={profile.id} value={profile.id}>
                  {profile.name} v{profile.version}
                </option>
              ))}
            </select>
            <select aria-label="Second profile" onChange={(event) => setCompareB(event.target.value)} value={compareB}>
              <option value="">Second</option>
              {profiles.map((profile) => (
                <option key={profile.id} value={profile.id}>
                  {profile.name} v{profile.version}
                </option>
              ))}
            </select>
            <button className="audio-secondary-button" disabled={!compareA || !compareB} onClick={() => void runCompare()} type="button">
              Compare
            </button>
          </div>
          {comparison ? (
            <div className="ref-table">
              {comparison.style_distance?.overall != null ? (
                <p>Measured style match: {comparison.style_distance.overall}/100</p>
              ) : null}
              {comparison.changed.length === 0 ? <p className="audio-muted">No setting differs.</p> : null}
              <table>
                <tbody>
                  {comparison.changed.slice(0, 40).map((row) => (
                    <tr key={row.path}>
                      <td>{row.path}</td>
                      <td>{JSON.stringify(row.a)}</td>
                      <td>{JSON.stringify(row.b)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </div>

        <div className="pq-step">
          <h3>Use a profile for one project</h3>
          <label className="audio-field">
            <span>Visual project id</span>
            <input onBlur={() => void loadAssignment()} onChange={(event) => setProjectId(event.target.value)} value={projectId} />
          </label>
          {assignment ? <p className="audio-muted">Now renders with: {assignment.effective}</p> : null}
          <label className="audio-field">
            <span>Approved profile</span>
            <select onChange={(event) => setAssignProfile(event.target.value)} value={assignProfile}>
              <option value="">Use the default</option>
              {approved.map((profile) => (
                <option key={profile.id} value={profile.id}>
                  {profile.name} v{profile.version}
                </option>
              ))}
            </select>
          </label>
          <label className="audio-field">
            <span>Overrides (JSON)</span>
            <textarea onChange={(event) => setOverrides(event.target.value)} rows={3} value={overrides} />
          </label>
          <button className="audio-primary-button" disabled={!projectId || busy !== null} onClick={() => void saveAssignment()} type="button">
            Save for this project
          </button>
        </div>
      </div>
    </section>
  );
}
