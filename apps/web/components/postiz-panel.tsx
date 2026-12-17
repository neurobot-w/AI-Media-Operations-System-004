"use client";

import { AlertTriangle, CalendarClock, Check, ExternalLink, LoaderCircle, Plus, RefreshCw, Send, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  postizApi,
  publishingApi,
  type ContentItem,
  type PostizChannel,
  type PostizPost,
  type PostizStatus,
} from "@/lib/publishing-api";

const PLATFORM_NAMES: Record<string, string> = {
  youtube: "YouTube",
  tiktok: "TikTok",
  instagram: "Instagram",
  "instagram-standalone": "Instagram",
  facebook: "Facebook",
  x: "X",
  linkedin: "LinkedIn",
  "linkedin-page": "LinkedIn Page",
  threads: "Threads",
  pinterest: "Pinterest",
  reddit: "Reddit",
  bluesky: "Bluesky",
  mastodon: "Mastodon",
  telegram: "Telegram",
  discord: "Discord",
  vk: "VK",
  lemmy: "Lemmy",
  gmb: "Google Business",
};

const CONNECTABLE = ["youtube", "tiktok", "instagram-standalone", "facebook", "x", "linkedin", "threads", "pinterest", "reddit"];

const STATE_TEXT: Record<string, string> = {
  QUEUE: "Scheduled",
  PUBLISHED: "Published",
  ERROR: "Failed",
  DRAFT: "Draft",
};

function platformName(id: string | null | undefined): string {
  if (!id) return "Channel";
  return PLATFORM_NAMES[id] ?? id.charAt(0).toUpperCase() + id.slice(1);
}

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
 * Publishing through Postiz: pick the final video or a short, pick channels on any
 * connected platform, write the caption, then post now or schedule. The calendar below
 * reads back what Postiz has queued or published.
 */
export function PostizPanel() {
  const [status, setStatus] = useState<PostizStatus | null>(null);
  const [channels, setChannels] = useState<PostizChannel[]>([]);
  const [content, setContent] = useState<ContentItem[]>([]);
  const [posts, setPosts] = useState<PostizPost[]>([]);
  const [selected, setSelected] = useState("");
  const [chosen, setChosen] = useState<Record<string, boolean>>({});
  const [caption, setCaption] = useState("");
  const [title, setTitle] = useState("");
  const [when, setWhen] = useState<"now" | "schedule">("now");
  const [publishAt, setPublishAt] = useState(() => localInputValue(new Date(Date.now() + 3_600_000)));
  const [aiLabel, setAiLabel] = useState(true);
  const [connectPlatform, setConnectPlatform] = useState("youtube");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [nextStatus, library] = await Promise.all([postizApi.status(), publishingApi.listContent()]);
      setStatus(nextStatus);
      setContent(library.items.filter((item) => item.media_key));
      if (nextStatus.configured && nextStatus.connected) {
        const [nextChannels, nextPosts] = await Promise.all([postizApi.channels(), postizApi.posts()]);
        setChannels(nextChannels.items);
        setPosts(nextPosts.items);
      }
    } catch (reason) {
      setError(message(reason));
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const item = useMemo(() => content.find((entry) => contentKey(entry) === selected) ?? null, [content, selected]);
  const finals = content.filter((entry) => entry.source_type === "longform");
  const shorts = content.filter((entry) => entry.source_type === "short");
  const chosenIds = channels.filter((channel) => chosen[channel.id]).map((channel) => channel.id);

  function pick(key: string) {
    setSelected(key);
    const next = content.find((entry) => contentKey(entry) === key);
    if (next) {
      setTitle(next.title);
      if (!caption.trim()) setCaption(next.title);
    }
  }

  async function connect() {
    setBusy("Opening Postiz…");
    setError(null);
    try {
      const link = await postizApi.connect(connectPlatform, window.location.href);
      window.open(link.url, "_blank", "noopener");
      setDone(`Finish connecting ${platformName(connectPlatform)} in the new tab, then refresh.`);
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(null);
    }
  }

  async function publish() {
    if (!item || chosenIds.length === 0) return;
    setBusy(when === "now" ? "Uploading and posting…" : "Uploading and scheduling…");
    setError(null);
    setDone(null);
    try {
      const result = await postizApi.createPost({
        source_type: item.source_type,
        source_project_id: item.source_project_id,
        source_clip_id: item.source_clip_id,
        channel_ids: chosenIds,
        caption,
        title,
        when,
        publish_at: when === "schedule" ? new Date(publishAt).toISOString() : null,
        made_with_ai: aiLabel,
      });
      setDone(
        when === "now"
          ? `Sent to ${result.channels.join(", ")}. Postiz is publishing it now.`
          : `Scheduled on ${result.channels.join(", ")} for ${new Date(result.publish_at).toLocaleString()}.`,
      );
      setChosen({});
      const nextPosts = await postizApi.posts();
      setPosts(nextPosts.items);
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(null);
    }
  }

  async function cancel(post: PostizPost) {
    setBusy("Cancelling…");
    setError(null);
    try {
      await postizApi.deletePost(post.id);
      setPosts((current) => current.filter((entry) => entry.id !== post.id));
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(null);
    }
  }

  const ready = Boolean(status?.configured && status.connected);

  return (
    <section className="audio-panel postiz-panel" aria-labelledby="postiz-heading" data-testid="postiz-panel">
      <div className="postiz-head">
        <div>
          <h2 id="postiz-heading">Post and schedule with Postiz</h2>
          <p className="audio-muted">
            Your final video and shorts go to every channel connected in Postiz: YouTube, TikTok, Instagram,
            Facebook, X, LinkedIn, Threads, Pinterest, Reddit, Bluesky and more.
          </p>
        </div>
        <button className="audio-secondary-button" type="button" onClick={() => void load()} disabled={busy !== null}>
          <RefreshCw size={13} /> Refresh
        </button>
      </div>

      {status && !ready ? (
        <p className="audio-error-banner" role="alert">
          <AlertTriangle size={13} /> {status.message ?? "Postiz is not reachable."}
        </p>
      ) : null}
      {error ? (
        <p className="audio-error-banner" role="alert">
          <AlertTriangle size={13} /> {error}
        </p>
      ) : null}
      {done ? (
        <p className="audio-success-banner" role="status">
          <Check size={13} /> {done}
        </p>
      ) : null}
      {busy ? (
        <p className="audio-busy" role="status">
          <LoaderCircle size={14} className="spin" /> {busy}
        </p>
      ) : null}

      <div className="postiz-grid">
        <div className="postiz-step">
          <h3>1. What to post</h3>
          {content.length === 0 ? (
            <p className="audio-muted">No finished video or short yet. Produce one in Video Editing or Shorts.</p>
          ) : (
            <div className="postiz-content-list" role="radiogroup" aria-label="Video to post">
              {[...finals, ...shorts].map((entry) => (
                <label key={contentKey(entry)} className={selected === contentKey(entry) ? "postiz-option is-on" : "postiz-option"}>
                  <input
                    type="radio"
                    name="postiz-content"
                    checked={selected === contentKey(entry)}
                    onChange={() => pick(contentKey(entry))}
                  />
                  <span className="postiz-kind">{entry.source_type === "longform" ? "Final video" : "Short"}</span>
                  <span className="postiz-title">{entry.title}</span>
                  <span className="audio-muted">
                    {entry.duration_seconds ? `${Math.round(entry.duration_seconds)}s` : ""}
                    {entry.approved ? " · approved" : " · not approved yet"}
                  </span>
                </label>
              ))}
            </div>
          )}
        </div>

        <div className="postiz-step">
          <h3>2. Where</h3>
          {ready && channels.length === 0 ? <p className="audio-muted">No channels connected in Postiz yet.</p> : null}
          <div className="postiz-channels">
            {channels.map((channel) => (
              <label key={channel.id} className={chosen[channel.id] ? "postiz-channel is-on" : "postiz-channel"}>
                <input
                  type="checkbox"
                  checked={Boolean(chosen[channel.id])}
                  disabled={channel.disabled}
                  onChange={(event) => setChosen((current) => ({ ...current, [channel.id]: event.target.checked }))}
                />
                <span className="postiz-platform">{platformName(channel.platform)}</span>
                <span>{channel.name}</span>
                {channel.reconnect ? <span className="postiz-warn">reconnect in Postiz</span> : null}
                {channel.needs_target ? <span className="postiz-warn">pick board or channel in Postiz</span> : null}
              </label>
            ))}
          </div>
          <div className="postiz-connect">
            <select
              aria-label="Platform to connect"
              value={connectPlatform}
              onChange={(event) => setConnectPlatform(event.target.value)}
              disabled={!ready}
            >
              {CONNECTABLE.map((platform) => (
                <option key={platform} value={platform}>
                  {platformName(platform)}
                </option>
              ))}
            </select>
            <button className="audio-secondary-button" type="button" onClick={() => void connect()} disabled={!ready || busy !== null}>
              <Plus size={13} /> Connect a channel
            </button>
          </div>
        </div>

        <div className="postiz-step">
          <h3>3. Caption and time</h3>
          <label className="audio-field">
            <span>Title (YouTube, TikTok)</span>
            <input value={title} maxLength={100} onChange={(event) => setTitle(event.target.value)} />
          </label>
          <label className="audio-field">
            <span>Caption</span>
            <textarea rows={4} value={caption} maxLength={5000} onChange={(event) => setCaption(event.target.value)} />
          </label>
          <div className="postiz-when" role="radiogroup" aria-label="When">
            <label>
              <input type="radio" checked={when === "now"} onChange={() => setWhen("now")} /> Post now
            </label>
            <label>
              <input type="radio" checked={when === "schedule"} onChange={() => setWhen("schedule")} /> Schedule
            </label>
            {when === "schedule" ? (
              <input
                type="datetime-local"
                aria-label="Publish time"
                value={publishAt}
                onChange={(event) => setPublishAt(event.target.value)}
              />
            ) : null}
          </div>
          <label className="postiz-ai">
            <input type="checkbox" checked={aiLabel} onChange={(event) => setAiLabel(event.target.checked)} /> Label as
            made with AI where the platform asks
          </label>
          <button
            className="audio-primary-button"
            type="button"
            onClick={() => void publish()}
            disabled={!ready || !item || chosenIds.length === 0 || busy !== null}
          >
            {when === "now" ? <Send size={13} /> : <CalendarClock size={13} />}{" "}
            {when === "now" ? "Post now" : "Schedule"}
            {chosenIds.length ? ` to ${chosenIds.length} channel${chosenIds.length > 1 ? "s" : ""}` : ""}
          </button>
        </div>
      </div>

      <div className="postiz-calendar">
        <h3>Scheduled and recent posts</h3>
        {posts.length === 0 ? (
          <p className="audio-muted">{ready ? "Nothing scheduled in the next 60 days." : "Connect Postiz to see the calendar."}</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>When</th>
                <th>Channel</th>
                <th>Post</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {posts.map((post) => (
                <tr key={post.id}>
                  <td>{post.publish_date ? new Date(post.publish_date).toLocaleString() : "—"}</td>
                  <td>
                    {platformName(post.channel.platform)} · {post.channel.name}
                  </td>
                  <td className="postiz-post-text">{post.content.replace(/<[^>]+>/g, "").slice(0, 120)}</td>
                  <td>
                    <span className={`postiz-state postiz-state-${post.state.toLowerCase()}`}>{STATE_TEXT[post.state] ?? post.state}</span>
                    {post.error ? <span className="postiz-warn"> {post.error}</span> : null}
                  </td>
                  <td>
                    {post.url ? (
                      <a href={post.url} target="_blank" rel="noreferrer">
                        <ExternalLink size={12} /> Open
                      </a>
                    ) : null}
                    {post.state === "QUEUE" || post.state === "DRAFT" ? (
                      <button className="audio-secondary-button" type="button" onClick={() => void cancel(post)} disabled={busy !== null}>
                        <Trash2 size={12} /> Cancel
                      </button>
                    ) : null}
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
