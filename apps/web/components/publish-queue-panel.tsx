"use client";

import { CalendarClock, Check, Copy, Download, ExternalLink, LoaderCircle, RefreshCw, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  publishingApi,
  queueApi,
  type ContentItem,
  type QueueItem,
  type QueuePlatform,
} from "@/lib/publishing-api";
import { getVideoPresentation, videoPresentationFileUrl, type VideoPresentation } from "@/lib/video-api";

const STATE_TEXT: Record<string, string> = {
  scheduled: "Scheduled",
  ready: "Ready to post",
  posted: "Posted",
};

const SHORT_PLATFORMS = new Set(["youtube_shorts", "tiktok", "instagram"]);

function message(reason: unknown): string {
  return reason instanceof Error ? reason.message : "Something went wrong. Try again.";
}

function contentKey(item: ContentItem): string {
  return `${item.source_type}:${item.source_project_id}:${item.source_clip_id ?? ""}`;
}

function localInputValue(date: Date): string {
  const offset = date.getTimezoneOffset() * 60_000;
  return new Date(date.getTime() - offset).toISOString().slice(0, 16);
}

/**
 * The built-in publish queue: pick the final video or a short, pick platforms, pick the
 * thumbnail and caption, then post now or schedule. Nothing outside the studio is
 * involved. When a post is due it shows as "Ready to post" with the video, thumbnail and
 * caption one click away from the platform's upload page.
 */
export function PublishQueuePanel() {
  const [platforms, setPlatforms] = useState<QueuePlatform[]>([]);
  const [content, setContent] = useState<ContentItem[]>([]);
  const [queue, setQueue] = useState<QueueItem[]>([]);
  const [selected, setSelected] = useState("");
  const [chosen, setChosen] = useState<Record<string, boolean>>({});
  const [kit, setKit] = useState<VideoPresentation | null>(null);
  const [thumbnail, setThumbnail] = useState("");
  const [title, setTitle] = useState("");
  const [caption, setCaption] = useState("");
  const [when, setWhen] = useState<"now" | "schedule">("schedule");
  const [publishAt, setPublishAt] = useState(() => localInputValue(new Date(Date.now() + 3_600_000)));
  const [links, setLinks] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [nextPlatforms, library, nextQueue] = await Promise.all([
        queueApi.platforms(),
        publishingApi.listContent(),
        queueApi.list(),
      ]);
      setPlatforms(nextPlatforms.items);
      setContent(library.items.filter((entry) => entry.media_key));
      setQueue(nextQueue.items);
    } catch (reason) {
      setError(message(reason));
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    // A scheduled post turns into "Ready to post" on its own while the page is open.
    const tick = window.setInterval(() => void queueApi.list().then((next) => setQueue(next.items)).catch(() => undefined), 60_000);
    return () => {
      window.clearTimeout(timer);
      window.clearInterval(tick);
    };
  }, [load]);

  const item = useMemo(() => content.find((entry) => contentKey(entry) === selected) ?? null, [content, selected]);
  const finals = content.filter((entry) => entry.source_type === "longform");
  const shorts = content.filter((entry) => entry.source_type === "short");
  const chosenKeys = platforms.filter((platform) => chosen[platform.key]).map((platform) => platform.key);
  const thumbs = (kit?.thumbnails ?? []).filter((entry) => entry.format === (item?.source_type === "short" ? "short" : "long"));

  async function pick(key: string) {
    setSelected(key);
    setKit(null);
    setThumbnail("");
    const next = content.find((entry) => contentKey(entry) === key);
    if (!next) return;
    setTitle(next.title);
    setCaption(next.title);
    setChosen(
      next.source_type === "short"
        ? { youtube_shorts: true, tiktok: true, instagram: true }
        : { youtube: true },
    );
    if (next.source_type !== "longform") return;
    try {
      const made = await getVideoPresentation(next.source_project_id);
      if (!made.thumbnails?.length) return;
      setKit(made);
      const pickedTitle = made.chosen?.title ?? made.captions?.long.titles[0];
      if (pickedTitle) setTitle(pickedTitle);
      if (made.captions?.long.description) setCaption(made.captions.long.description);
      setThumbnail(made.chosen?.long_thumbnail ?? made.thumbnails.find((entry) => entry.format === "long")?.name ?? "");
    } catch {
      // No thumbnails made for this video yet: the title is used as it is.
    }
  }

  async function add() {
    if (!item || chosenKeys.length === 0) return;
    setBusy("Adding to the queue…");
    setError(null);
    setDone(null);
    try {
      const result = await queueApi.create({
        source_type: item.source_type,
        source_project_id: item.source_project_id,
        source_clip_id: item.source_clip_id,
        platforms: chosenKeys,
        title,
        caption,
        thumbnail_name: thumbnail || null,
        publish_at: when === "schedule" ? new Date(publishAt).toISOString() : null,
      });
      const names = result.items.map((entry) => entry.platform_name).join(", ");
      setDone(
        when === "now"
          ? `Ready to post on ${names}. Open each one below.`
          : `Scheduled on ${names} for ${new Date(publishAt).toLocaleString()}.`,
      );
      setQueue((await queueApi.list()).items);
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(null);
    }
  }

  async function markPosted(entry: QueueItem) {
    setError(null);
    try {
      await queueApi.markPosted(entry.id, links[entry.id] ?? "");
      setQueue((await queueApi.list()).items);
    } catch (reason) {
      setError(message(reason));
    }
  }

  async function remove(id: string) {
    setError(null);
    try {
      await queueApi.remove(id);
      setQueue((current) => current.filter((entry) => entry.id !== id));
    } catch (reason) {
      setError(message(reason));
    }
  }

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setDone("Caption copied.");
    } catch {
      setError("The browser blocked copying. Select the caption text and copy it by hand.");
    }
  }

  const ready = queue.filter((entry) => entry.status === "ready").length;

  return (
    <section className="audio-panel pq-panel" aria-label="Publish queue">
      <header className="pq-head">
        <div>
          <h2>Post and schedule</h2>
          <p className="audio-muted">
            Plan every post here, free and without any key. When a post is due it is ready below with its video,
            thumbnail and caption. {ready > 0 ? `${ready} ready to post now.` : ""}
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
          <h3>1. What to post</h3>
          {content.length === 0 ? (
            <p className="audio-muted">Nothing is rendered yet. Finish a video or a short first.</p>
          ) : (
            <div className="pq-content-list">
              {[...finals, ...shorts].map((entry) => {
                const key = contentKey(entry);
                return (
                  <label className={`pq-option ${selected === key ? "is-on" : ""}`} key={key}>
                    <input checked={selected === key} name="pq-content" onChange={() => void pick(key)} type="radio" />
                    <span className="pq-kind">{entry.source_type === "longform" ? "Final video" : "Short"}</span>
                    <span className="pq-title">{entry.title}</span>
                    {!entry.approved ? <span className="audio-muted">Not approved yet</span> : null}
                  </label>
                );
              })}
            </div>
          )}
        </div>

        <div className="pq-step">
          <h3>2. Where</h3>
          <div className="pq-channels">
            {platforms.map((platform) => (
              <label className={`pq-channel ${chosen[platform.key] ? "is-on" : ""}`} key={platform.key}>
                <input
                  checked={Boolean(chosen[platform.key])}
                  onChange={(event) => setChosen((current) => ({ ...current, [platform.key]: event.target.checked }))}
                  type="checkbox"
                />
                <span className="pq-platform">{SHORT_PLATFORMS.has(platform.key) ? "Vertical" : "Any"}</span>
                <span className="pq-title">{platform.name}</span>
              </label>
            ))}
          </div>
        </div>

        <div className="pq-step">
          <h3>3. Thumbnail, caption and time</h3>
          {thumbs.length > 0 ? (
            <div className="pq-thumbs">
              {thumbs.map((entry) => (
                <button
                  aria-label={`Use thumbnail ${entry.text}`}
                  aria-pressed={thumbnail === entry.name}
                  className={`pq-thumb ${thumbnail === entry.name ? "is-on" : ""}`}
                  key={entry.name}
                  onClick={() => setThumbnail(entry.name)}
                  type="button"
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img alt={entry.text} src={videoPresentationFileUrl(item?.source_project_id ?? "", entry.name, kit?.created_at)} />
                </button>
              ))}
            </div>
          ) : null}
          <label className="audio-field">
            <span>Title</span>
            <input maxLength={300} onChange={(event) => setTitle(event.target.value)} value={title} />
          </label>
          <label className="audio-field">
            <span>Caption</span>
            <textarea maxLength={5000} onChange={(event) => setCaption(event.target.value)} rows={4} value={caption} />
          </label>
          <div className="pq-when">
            <label>
              <input checked={when === "schedule"} name="pq-when" onChange={() => setWhen("schedule")} type="radio" /> Schedule
            </label>
            <label>
              <input checked={when === "now"} name="pq-when" onChange={() => setWhen("now")} type="radio" /> Post now
            </label>
            {when === "schedule" ? (
              <input
                aria-label="Publish time"
                onChange={(event) => setPublishAt(event.target.value)}
                type="datetime-local"
                value={publishAt}
              />
            ) : null}
          </div>
          <button
            className="audio-primary-button"
            disabled={!item || chosenKeys.length === 0 || busy !== null}
            onClick={() => void add()}
            type="button"
          >
            {busy ? <LoaderCircle className="spin" size={14} /> : <CalendarClock size={14} />}
            {busy ?? (when === "now" ? "Get it ready to post" : "Add to the schedule")}
          </button>
        </div>
      </div>

      <div className="pq-calendar">
        <h3>Queue</h3>
        {queue.length === 0 ? (
          <p className="audio-muted">Nothing is queued.</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>When</th>
                <th>Platform</th>
                <th>Post</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {queue.map((entry) => (
                <tr key={entry.id}>
                  <td>{new Date(entry.publish_at).toLocaleString()}</td>
                  <td>{entry.platform_name}</td>
                  <td className="pq-post-text">{entry.title}</td>
                  <td>
                    <span className={`pq-state pq-state-${entry.status}`}>{STATE_TEXT[entry.status] ?? entry.status}</span>
                  </td>
                  <td>
                    <div className="pq-row-actions">
                      {entry.status === "posted" ? (
                        entry.posted_url ? (
                          <a href={entry.posted_url} rel="noreferrer" target="_blank">
                            <ExternalLink size={12} /> View post
                          </a>
                        ) : null
                      ) : (
                        <>
                          <a download href={queueApi.mediaUrl(entry.id)}>
                            <Download size={12} /> Video
                          </a>
                          {entry.thumbnail_name && entry.source_type === "longform" ? (
                            <a download href={videoPresentationFileUrl(entry.source_project_id, entry.thumbnail_name)}>
                              <Download size={12} /> Thumbnail
                            </a>
                          ) : null}
                          <button className="audio-secondary-button pq-mini" onClick={() => void copy(entry.caption)} type="button">
                            <Copy size={12} /> Copy caption
                          </button>
                          {entry.upload_url ? (
                            <a href={entry.upload_url} rel="noreferrer" target="_blank">
                              <ExternalLink size={12} /> Open {entry.platform_name}
                            </a>
                          ) : null}
                          <input
                            aria-label={`Link to the ${entry.platform_name} post`}
                            onChange={(event) => setLinks((current) => ({ ...current, [entry.id]: event.target.value }))}
                            placeholder="Paste the post link (optional)"
                            value={links[entry.id] ?? ""}
                          />
                          <button className="audio-secondary-button pq-mini" onClick={() => void markPosted(entry)} type="button">
                            <Check size={12} /> Mark posted
                          </button>
                        </>
                      )}
                      <button
                        aria-label={`Remove ${entry.title} on ${entry.platform_name}`}
                        className="audio-secondary-button pq-mini"
                        onClick={() => void remove(entry.id)}
                        type="button"
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
