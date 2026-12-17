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
      const [nextJobs, nextVideos, nextProfiles] = await Promise.all([
        referenceApi.jobs(),
        referenceApi.videos(),
        referenceApi.profiles(),
      ]);
      setJobs(nextJobs.items);
      setVideos(Object.fromEntries(nextVideos.items.map((video) => [video.id, video.title])));
      setProfiles(nextProfiles.items);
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
    await act(
      "Uploading",
      async () => {
        const video = await referenceApi.upload(file, { title, sourceUrl, urlOffset });
        await referenceApi.analyse(video.id, { start_seconds: start, end_seconds: end, ocr: true, transcript: true });
        setFile(null);
      },
      "Uploaded. The analysis is queued and runs in the background.",
    );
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
            disabled={!file || busy !== null || end <= start}
            onClick={() => void uploadAndAnalyse()}
            type="button"
          >
            {busy === "Uploading" ? <LoaderCircle className="spin" size={14} /> : <Upload size={14} />}
            {busy === "Uploading" ? "Uploading" : "Upload and analyse"}
          </button>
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
                    {videos[entry.reference_video_id] ?? "Reference"} · {clock(entry.start_seconds)}–
                    {clock(entry.end_seconds ?? 0)}
                  </button>
                  <span className={`pq-state ref-state-${entry.status}`}>
                    {entry.status}
                    {ACTIVE.has(entry.status) ? ` ${Math.round(entry.progress * 100)}% ${entry.stage}` : ""}
                  </span>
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
