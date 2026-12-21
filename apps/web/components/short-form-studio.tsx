"use client";

import { AlertTriangle, Check, Download, Film, LoaderCircle, RefreshCw, Scissors, Sparkles, Trash2, UploadCloud } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  clipFileUrl,
  deleteClip,
  deleteClipSource,
  getClipResults,
  getShortsRun,
  listClipSources,
  listShortsCaptionStyles,
  listShortsProfiles,
  makeClips,
  prepareClipSource,
  uploadClipSource,
  type ClipSource,
  type FinishedClip,
  type ShortsCaptionStyle,
} from "@/lib/shorts-api";
import type { ShortsPlatformProfile } from "@/lib/types";

const LENGTHS = [
  { key: "short", label: "15–30 s", min: 15, max: 30 },
  { key: "medium", label: "30–60 s", min: 30, max: 60 },
  { key: "long", label: "60–90 s", min: 60, max: 90 },
  { key: "any", label: "Let the system choose", min: 15, max: 60 },
] as const;

const FALLBACK_PLATFORMS = [{ platform_key: "youtube_shorts", name: "YouTube Shorts" }];

function message(reason: unknown): string {
  return reason instanceof Error ? reason.message : "Something went wrong.";
}

function clock(seconds: number | null | undefined): string {
  if (!seconds || seconds <= 0) return "";
  const total = Math.round(seconds);
  const minutes = Math.floor(total / 60);
  return `${minutes}:${String(total % 60).padStart(2, "0")}`;
}

const SOURCE_STATUS: Record<ClipSource["status"], string> = {
  ready: "Ready to clip",
  preparing: "Getting ready",
  failed: "Could not be read",
  interrupted: "Stopped early",
};

export default function ShortFormStudio() {
  const [sources, setSources] = useState<ClipSource[] | null>(null);
  const [selectedId, setSelectedId] = useState("");
  const [styles, setStyles] = useState<ShortsCaptionStyle[]>([]);
  const [platforms, setPlatforms] = useState<Pick<ShortsPlatformProfile, "platform_key" | "name">[]>(FALLBACK_PLATFORMS);
  const [clipCount, setClipCount] = useState(3);
  const [captionStyle, setCaptionStyle] = useState("auto");
  const [length, setLength] = useState<(typeof LENGTHS)[number]["key"]>("any");
  const [platform, setPlatform] = useState("youtube_shorts");
  const [error, setError] = useState<string | null>(null);
  const [upload, setUpload] = useState<{ name: string; fraction: number } | null>(null);
  const [run, setRun] = useState<{ projectId: string; videoId: string; runId: string; done: number; total: number; stage: string } | null>(null);
  const [made, setMade] = useState<{ videoId: string; clips: FinishedClip[] } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const loadSources = useCallback(
    () =>
      listClipSources().then(
        (rows) => {
          setSources(rows);
          setSelectedId((current) => current || rows.find((row) => row.status === "ready")?.video_project_id || rows[0]?.video_project_id || "");
        },
        (reason: unknown) => {
          setSources([]);
          setError(message(reason));
        },
      ),
    [],
  );

  useEffect(() => {
    void listClipSources().then(
      (rows) => {
        setSources(rows);
        setSelectedId((current) => current || rows.find((row) => row.status === "ready")?.video_project_id || rows[0]?.video_project_id || "");
      },
      (reason: unknown) => {
        setSources([]);
        setError(message(reason));
      },
    );
    void listShortsCaptionStyles().then(setStyles).catch(() => setStyles([]));
    void listShortsProfiles()
      .then((rows) => { if (rows.length) setPlatforms(rows); })
      .catch(() => undefined);
  }, []);

  // An uploaded video is listened to in the background: keep looking until it is ready.
  const waiting = (sources ?? []).some((row) => row.status === "preparing");
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(() => void loadSources(), 5000);
    return () => window.clearInterval(timer);
  }, [waiting, loadSources]);

  const selected = (sources ?? []).find((row) => row.video_project_id === selectedId) ?? null;
  const selectedProject = selected?.short_project_id ?? null;
  const clips = made && made.videoId === selectedId ? made.clips : [];

  async function removeClip(clip: FinishedClip) {
    if (!window.confirm("Delete this clip? Its file is removed to free up space.")) return;
    setDeletingId(clip.clip_id);
    setError(null);
    try {
      await deleteClip(clip.clip_id);
      setMade((current) => current ? { ...current, clips: current.clips.filter((item) => item.clip_id !== clip.clip_id) } : current);
      setNotice("Clip deleted.");
    } catch (reason) {
      setError(message(reason));
    } finally {
      setDeletingId(null);
    }
  }

  async function removeSource(source: ClipSource) {
    if (!window.confirm(`Delete “${source.title}”? The uploaded file and every clip cut from it are removed. This cannot be undone.`)) return;
    setDeletingId(source.video_project_id);
    setError(null);
    try {
      await deleteClipSource(source.video_project_id);
      setSources((current) => (current ?? []).filter((row) => row.video_project_id !== source.video_project_id));
      setSelectedId((current) => (current === source.video_project_id ? "" : current));
      setMade((current) => (current && current.videoId === source.video_project_id ? null : current));
      setNotice("Video deleted.");
    } catch (reason) {
      setError(message(reason));
    } finally {
      setDeletingId(null);
    }
  }

  // Show the clips already made from the chosen video.
  useEffect(() => {
    let active = true;
    if (!selectedProject) return;
    void getClipResults(selectedProject)
      .then((result) => { if (active) setMade({ videoId: selectedId, clips: result.clips }); })
      .catch(() => undefined);
    return () => { active = false; };
  }, [selectedProject, selectedId]);

  // Follow a running job until its clips are ready.
  const runId = run?.runId;
  const runProject = run?.projectId;
  const runVideo = run?.videoId;
  useEffect(() => {
    if (!runId || !runProject) return;
    let active = true;
    const timer = window.setInterval(() => {
      void getShortsRun(runId)
        .then(async (state) => {
          if (!active) return;
          if (state.progress) {
            const { done, total, stage } = state.progress;
            setRun((current) => (current ? { ...current, done, total, stage } : current));
          }
          if (state.status === "completed") {
            const result = await getClipResults(runProject);
            if (!active) return;
            setMade({ videoId: runVideo ?? "", clips: result.clips });
            setRun(null);
            const wanted = Number(result.config.clip_count ?? result.clips.length);
            const ready = result.clips.length === 1 ? "Your clip is ready." : `Your ${result.clips.length} clips are ready.`;
            setNotice(result.clips.length < wanted ? `${ready} You asked for ${wanted}, but the video only has that many separate moments that stand on their own.` : ready);
            void loadSources();
          } else if (state.status === "failed" || state.status === "cancelled") {
            setRun(null);
            setError(state.error?.message ?? "The clips could not be made.");
          }
        })
        .catch(() => undefined);
    }, 3000);
    return () => { active = false; window.clearInterval(timer); };
  }, [runId, runProject, runVideo, loadSources]);

  async function handleUpload(file: File | undefined) {
    if (!file) return;
    setError(null);
    setNotice(null);
    setUpload({ name: file.name, fraction: 0 });
    try {
      const source = await uploadClipSource(file, "", (fraction) => setUpload({ name: file.name, fraction }));
      setSources((current) => [source, ...(current ?? [])]);
      setSelectedId(source.video_project_id);
      setNotice("Uploaded. The system is listening to the video to find its best moments; this takes a few minutes.");
    } catch (reason) {
      setError(message(reason));
    } finally {
      setUpload(null);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function start() {
    if (!selected) {
      setError("Choose a video to clip first.");
      return;
    }
    const band = LENGTHS.find((item) => item.key === length) ?? LENGTHS[3];
    setError(null);
    setNotice(null);
    try {
      const started = await makeClips({
        video_project_id: selected.video_project_id,
        clip_count: clipCount,
        caption_style: captionStyle,
        min_seconds: band.min,
        max_seconds: band.max,
        platform,
      });
      setMade(null);
      setRun({ projectId: started.project_id, videoId: selected.video_project_id, runId: started.run_id, done: 0, total: 8, stage: "Finding the best moments" });
    } catch (reason) {
      setError(message(reason));
    }
  }

  async function retry(source: ClipSource) {
    setError(null);
    try {
      await prepareClipSource(source.video_project_id);
      await loadSources();
    } catch (reason) {
      setError(message(reason));
    }
  }

  const busy = run !== null;
  const canStart = selected?.status === "ready" && !busy && !upload;

  return (
    <div className="clipper" data-testid="short-form-studio">
      <header className="clipper-hero">
        <span className="clipper-mark"><Scissors size={18} /></span>
        <div>
          <p className="clipper-eyebrow">SHORT-FORM STUDIO</p>
          <h2>Turn a long video into shorts</h2>
          <p>Pick the video, say how many clips you want and how they should look. The system finds the moments, frames them vertically, captions them and hands you the clips.</p>
        </div>
      </header>

      {error ? <p className="clipper-alert" role="alert"><AlertTriangle size={14} />{error}</p> : null}
      {notice ? <p className="clipper-note" role="status"><Check size={14} />{notice}</p> : null}

      <section className="clipper-step">
        <h3><span>1</span>Choose the video</h3>
        <div className="clipper-sources">
          <button
            className="clipper-upload"
            disabled={upload !== null}
            onClick={() => fileInput.current?.click()}
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => { event.preventDefault(); void handleUpload(event.dataTransfer.files[0]); }}
            type="button"
          >
            {upload ? <LoaderCircle className="spin" size={20} /> : <UploadCloud size={20} />}
            <strong>{upload ? `Uploading ${Math.round(upload.fraction * 100)}%` : "Upload a video"}</strong>
            <small>{upload ? upload.name : "A long video from outside the system. MP4, MOV, MKV or WebM, with clear English speech."}</small>
            {upload ? <i style={{ width: `${Math.round(upload.fraction * 100)}%` }} /> : null}
          </button>
          <input
            accept="video/mp4,video/quicktime,video/webm,video/x-matroska,.mp4,.mov,.mkv,.webm,.m4v"
            aria-label="Upload a long video"
            hidden
            onChange={(event) => void handleUpload(event.target.files?.[0])}
            ref={fileInput}
            type="file"
          />
          {sources === null ? <p className="clipper-muted"><LoaderCircle className="spin" size={14} /> Loading your videos…</p> : null}
          {(sources ?? []).map((source) => (
            <div
              aria-pressed={source.video_project_id === selectedId}
              className={`clipper-source clipper-source-${source.status}`}
              data-testid="clip-source"
              key={source.video_project_id}
              onClick={() => setSelectedId(source.video_project_id)}
              onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") setSelectedId(source.video_project_id); }}
              role="button"
              tabIndex={0}
            >
              <span className="clipper-source-top">
                <Film size={14} />
                <em>{source.origin === "upload" ? "Uploaded" : "Made here"}</em>
                {source.duration_seconds ? <b>{clock(source.duration_seconds)}</b> : null}
                {source.origin === "upload" ? (
                  <button
                    aria-label={`Delete ${source.title}`}
                    className="clipper-source-delete"
                    disabled={deletingId === source.video_project_id}
                    onClick={(event) => { event.stopPropagation(); void removeSource(source); }}
                    onKeyDown={(event) => event.stopPropagation()}
                    title="Delete this uploaded video"
                    type="button"
                  >
                    {deletingId === source.video_project_id ? <LoaderCircle className="spin" size={13} /> : <Trash2 size={13} />}
                  </button>
                ) : null}
              </span>
              <strong>{source.title}</strong>
              <span className="clipper-source-state">
                {source.status === "preparing" ? <LoaderCircle className="spin" size={12} /> : null}
                {SOURCE_STATUS[source.status]}
              </span>
              {source.status !== "ready" && source.detail ? <small>{source.detail}</small> : null}
              {source.origin === "upload" && (source.status === "failed" || source.status === "interrupted") ? (
                <button className="clipper-link" onClick={(event) => { event.stopPropagation(); void retry(source); }} type="button">
                  <RefreshCw size={12} /> Try again
                </button>
              ) : null}
            </div>
          ))}
          {sources !== null && sources.length === 0 ? (
            <p className="clipper-muted">No finished videos yet. Finish a film in the Production Studio, or upload one here.</p>
          ) : null}
        </div>
      </section>

      <section className="clipper-step">
        <h3><span>2</span>Choose the clips</h3>
        <div className="clipper-options">
          <div className="clipper-option">
            <label htmlFor="clip-count">How many clips</label>
            <div className="clipper-count">
              <button aria-label="Fewer clips" disabled={clipCount <= 1} onClick={() => setClipCount((value) => Math.max(1, value - 1))} type="button">−</button>
              <output aria-live="polite" id="clip-count">{clipCount}</output>
              <button aria-label="More clips" disabled={clipCount >= 10} onClick={() => setClipCount((value) => Math.min(10, value + 1))} type="button">+</button>
            </div>
          </div>
          <div className="clipper-option">
            <span className="clipper-label">Clip length</span>
            <div className="clipper-chips" role="group" aria-label="Clip length">
              {LENGTHS.map((item) => (
                <button aria-pressed={length === item.key} key={item.key} onClick={() => setLength(item.key)} type="button">{item.label}</button>
              ))}
            </div>
          </div>
          <div className="clipper-option">
            <span className="clipper-label">Made for</span>
            <div className="clipper-chips" role="group" aria-label="Platform">
              {platforms.map((item) => (
                <button aria-pressed={platform === item.platform_key} key={item.platform_key} onClick={() => setPlatform(item.platform_key)} type="button">{item.name}</button>
              ))}
            </div>
          </div>
          <div className="clipper-option clipper-option-wide">
            <span className="clipper-label">Caption style</span>
            <div className="clipper-styles" role="group" aria-label="Caption style">
              {(styles.length ? styles : [{ key: "auto", label: "Automatic", about: "The system picks the style for each clip from its words." }]).map((style) => (
                <button aria-pressed={captionStyle === style.key} key={style.key} onClick={() => setCaptionStyle(style.key)} title={style.about} type="button">
                  <strong>{style.label}</strong>
                  <small>{style.about}</small>
                </button>
              ))}
            </div>
          </div>
        </div>
      </section>

      <section className="clipper-go">
        <button className="clipper-start" disabled={!canStart} onClick={() => void start()} type="button">
          {busy ? <LoaderCircle className="spin" size={16} /> : <Sparkles size={16} />}
          {busy ? "Making your clips…" : `Make ${clipCount} clip${clipCount === 1 ? "" : "s"}`}
        </button>
        {!busy && selected && selected.status !== "ready" ? <p className="clipper-muted">{selected.status === "preparing" ? "This video is still getting ready. You can start as soon as it is." : selected.detail}</p> : null}
        {!busy && !selected && sources !== null ? <p className="clipper-muted">Choose a video above to start.</p> : null}
        {run ? (
          <div className="clipper-progress" data-testid="clip-progress">
            <div><i style={{ width: `${Math.max(6, Math.round((run.done / run.total) * 100))}%` }} /></div>
            <p>{run.stage} · step {Math.min(run.done + 1, run.total)} of {run.total}. You can leave this page; the work carries on.</p>
          </div>
        ) : null}
      </section>

      {clips.length > 0 ? (
        <section className="clipper-step">
          <h3><span>3</span>Your clips</h3>
          <div className="clipper-gallery">
            {clips.map((clip, index) => (
              <article className="clipper-clip" data-testid="finished-clip" key={clip.clip_id}>
                <video controls playsInline preload="metadata" src={clipFileUrl(clip)} />
                <div>
                  <strong>Clip {index + 1}{clip.duration_seconds ? ` · ${clock(clip.duration_seconds)}` : ""}</strong>
                  <p>{clip.hook}</p>
                  {clip.review === "needs_correction" ? <small className="clipper-warn"><AlertTriangle size={11} />The system flagged this clip: watch it before posting.</small> : null}
                  <div className="clipper-clip-actions">
                    <a className="clipper-download" download={`clip-${index + 1}.mp4`} href={clipFileUrl(clip)}><Download size={13} />Download</a>
                    <button aria-label={`Delete clip ${index + 1}`} className="clipper-delete" disabled={deletingId === clip.clip_id} onClick={() => void removeClip(clip)} type="button">
                      {deletingId === clip.clip_id ? <LoaderCircle className="spin" size={13} /> : <Trash2 size={13} />}Delete
                    </button>
                  </div>
                </div>
              </article>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}
