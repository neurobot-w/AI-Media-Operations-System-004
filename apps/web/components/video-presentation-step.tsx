"use client";

import { Copy, Download, LoaderCircle, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";

import {
  buildVideoPresentation,
  chooseVideoPresentation,
  getVideoPresentation,
  videoPresentationFileUrl,
  type VideoPresentation,
} from "@/lib/video-api";

type ChoiceKey = "long_thumbnail" | "short_thumbnail" | "title" | "short_caption";

/**
 * Thumbnails and captions for the finished video: three thumbnails for the long video,
 * three for shorts, title options, the description and short captions. They are made
 * from the approved script and frames of the final render, and made once per render.
 */
export function VideoPresentationStep({ projectId, renderId }: { projectId: string; renderId: string }) {
  const [kit, setKit] = useState<VideoPresentation | null>(null);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState("");

  useEffect(() => {
    let cancelled = false;
    if (!renderId) return;
    void (async () => {
      try {
        let next = await getVideoPresentation(projectId);
        if (!next.thumbnails?.length || next.render_job_id !== renderId) {
          if (!cancelled) setWorking(true);
          next = await buildVideoPresentation(projectId);
        }
        if (!cancelled) {
          setKit(next);
          setError("");
        }
      } catch (reason) {
        if (!cancelled) setError(reason instanceof Error ? reason.message : "The thumbnails could not be made.");
      } finally {
        if (!cancelled) setWorking(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [projectId, renderId]);

  async function remake() {
    setWorking(true);
    setError("");
    try {
      setKit(await buildVideoPresentation(projectId));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The thumbnails could not be made.");
    } finally {
      setWorking(false);
    }
  }

  async function choose(key: ChoiceKey, value: string) {
    setKit((current) => (current ? { ...current, chosen: { ...current.chosen, [key]: value } } : current));
    try {
      setKit(await chooseVideoPresentation(projectId, { [key]: value }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The choice could not be saved.");
    }
  }

  async function copy(label: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(label);
    } catch {
      setError("The browser blocked copying. Select the text and copy it by hand.");
    }
  }

  if (!renderId) return null;
  if (working && !kit) {
    return (
      <p className="flow-hint">
        <LoaderCircle className="spin" size={14} /> Making thumbnails and captions from the finished video…
      </p>
    );
  }
  if (!kit?.thumbnails?.length) {
    return (
      <>
        {error ? <p className="audio-error-banner" role="alert">{error}</p> : null}
        <button className="flow-secondary" disabled={working} onClick={() => void remake()} type="button">
          <RefreshCw size={14} /> Make thumbnails and captions
        </button>
      </>
    );
  }

  const chosen = kit.chosen ?? {};
  const captions = kit.captions;
  const groups: { label: string; format: "long" | "short"; key: ChoiceKey }[] = [
    { label: "Long video thumbnails", format: "long", key: "long_thumbnail" },
    { label: "Shorts covers", format: "short", key: "short_thumbnail" },
  ];

  return (
    <div data-testid="video-presentation">
      {error ? <p className="audio-error-banner" role="alert">{error}</p> : null}
      {groups.map((group) => (
        <div key={group.format}>
          <p className="kit-label">{group.label}</p>
          <div className={`kit-grid ${group.format === "short" ? "is-short" : ""}`}>
            {(kit.thumbnails ?? [])
              .filter((entry) => entry.format === group.format)
              .map((entry) => {
                const on = chosen[group.key] === entry.name;
                return (
                  <button
                    aria-label={`Use this ${group.format === "long" ? "thumbnail" : "cover"}: ${entry.text}`}
                    aria-pressed={on}
                    className={`kit-thumb ${on ? "is-on" : ""}`}
                    key={entry.name}
                    onClick={() => void choose(group.key, entry.name)}
                    type="button"
                  >
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img alt={entry.text} loading="lazy" src={videoPresentationFileUrl(projectId, entry.name, kit.created_at)} />
                    {on ? <span className="kit-picked">Picked</span> : null}
                  </button>
                );
              })}
          </div>
          {chosen[group.key] ? (
            <a
              className="flow-secondary"
              download={chosen[group.key]}
              href={videoPresentationFileUrl(projectId, chosen[group.key] ?? "", kit.created_at, true)}
            >
              <Download size={14} /> Download the picked {group.format === "long" ? "thumbnail" : "cover"}
            </a>
          ) : null}
        </div>
      ))}

      {captions ? (
        <>
          <p className="kit-label">Title</p>
          <div className="kit-options">
            {captions.long.titles.map((text) => (
              <button
                aria-pressed={chosen.title === text}
                className={`kit-option ${chosen.title === text ? "is-on" : ""}`}
                key={text}
                onClick={() => void choose("title", text)}
                type="button"
              >
                {text}
              </button>
            ))}
          </div>

          <p className="kit-label">Description</p>
          <pre className="kit-description">{captions.long.description}</pre>
          <div className="kit-row">
            <button className="flow-secondary" onClick={() => void copy("description", captions.long.description)} type="button">
              <Copy size={14} /> {copied === "description" ? "Copied" : "Copy the description"}
            </button>
          </div>

          {captions.long.search_queries?.length ? (
            <p className="kit-note">Written to be found for: {captions.long.search_queries.join(" · ")}</p>
          ) : null}
          {captions.long.tags?.length ? (
            <p className="kit-note">Tags: {captions.long.tags.join(", ")}</p>
          ) : null}
          {captions.long.description_issues?.length ? (
            <p className="kit-note" role="status">Check: {captions.long.description_issues.join("; ")}</p>
          ) : null}

          <p className="kit-label">Shorts captions</p>
          <div className="kit-options">
            {captions.shorts.captions.map((text, index) => {
              const item = captions.shorts.items?.[index];
              return (
                <button
                  aria-pressed={chosen.short_caption === text}
                  className={`kit-option ${chosen.short_caption === text ? "is-on" : ""}`}
                  key={text}
                  onClick={() => void choose("short_caption", text)}
                  type="button"
                >
                  {text}
                  {item?.on_screen_text ? (
                    <span className="kit-sub">On screen, first 2 s: {item.on_screen_text}</span>
                  ) : null}
                  {item?.loop_line ? <span className="kit-sub">Loops back to: {item.loop_line}</span> : null}
                </button>
              );
            })}
          </div>
        </>
      ) : null}

      <div className="kit-row">
        <button className="flow-secondary" disabled={working} onClick={() => void remake()} type="button">
          {working ? <LoaderCircle className="spin" size={14} /> : <RefreshCw size={14} />} Make new options
        </button>
      </div>
    </div>
  );
}
