"use client";

import { Check, LoaderCircle, Sparkles } from "lucide-react";

import { FlowNotes, FlowStep, StudioFlow } from "@/components/studio-flow";
import { visualAssetFileUrl } from "@/lib/visual-api";
import type { VisualAsset } from "@/lib/types";

const WORKING = new Set(["queued", "rendering", "generating", "running"]);
const HIDDEN = new Set(["rejected", "cancelled", "failed", "superseded"]);

function isFilm(asset: VisualAsset): boolean {
  return (asset.content_type ?? "").startsWith("video/");
}

function credit(asset: VisualAsset): string {
  if (asset.source_type === "ai_generated") return "Made with Gemini";
  const names: Record<string, string> = {
    wikimedia_commons: "Wikimedia Commons",
    smithsonian_open_access: "Smithsonian Open Access",
    nasa_images: "NASA",
    openverse: "Openverse",
  };
  const licence = asset.rights_status.replaceAll("_", " ");
  return `${names[asset.source_type] ?? "Archive"} · ${licence}`;
}

/**
 * The whole visual stage on one screen: build every scene in the house style, watch
 * the scene films, approve them.
 */
export function VisualSimplePanel({
  title,
  status,
  assets,
  sceneCount,
  busy,
  notes,
  onProduce,
  onApprove,
}: {
  title: string;
  status: string;
  assets: VisualAsset[];
  sceneCount: number;
  busy: boolean;
  notes: string[];
  onProduce: () => void;
  onApprove: () => void;
}) {
  const shown = assets.filter((asset) => !HIDDEN.has(asset.status));
  const working = shown.filter((asset) => WORKING.has(asset.status)).length;
  const films = shown.filter((asset) => isFilm(asset) && asset.storage_key);
  const pictures = shown.filter(
    (asset) =>
      asset.storage_key &&
      (asset.content_type ?? "").startsWith("image/") &&
      asset.content_type !== "image/gif",
  );
  const waiting = [...films, ...pictures].filter((asset) => asset.approval_status !== "approved");
  const approved = status === "approved";
  const built = films.length > 0;

  let line = "Nothing built yet.";
  let tone: "idle" | "working" | "ready" | "done" = "idle";
  if (approved) {
    line = "Approved. Video editing starts by itself once the audio is approved too.";
    tone = "done";
  } else if (working) {
    line = `Rendering ${working} scene${working === 1 ? "" : "s"}. They are approved automatically when the last one finishes.`;
    tone = "working";
  } else if (built && waiting.length) {
    line = `${films.length} of ${sceneCount} scenes are ready to watch.`;
    tone = "ready";
  } else if (built) {
    line = "Every scene is approved.";
    tone = "done";
  }

  return (
    <StudioFlow eyebrow="VISUALS" status={line} title={title} tone={tone}>
      <FlowStep
        hint="Each scene becomes a short film in the house style: typed quotes, numbers, dates, timelines and framed black-and-white pictures on a dark screen. Pictures come free from Wikimedia Commons, Smithsonian Open Access, NASA and Openverse. When none fits, Gemini makes one."
        number={1}
        state={built ? "done" : "active"}
        title="Build the scenes"
      >
        <button className="flow-primary" disabled={busy || working > 0} onClick={onProduce} type="button">
          {busy || working ? <LoaderCircle className="spin" size={14} /> : <Sparkles size={14} />}
          {built ? "Build the missing scenes" : "Build the scenes"}
        </button>
        <FlowNotes notes={notes} />
      </FlowStep>

      <FlowStep
        hint={built ? undefined : "The scene films appear here once they are rendered."}
        number={2}
        state={!built ? "todo" : waiting.length ? "active" : "done"}
        title="Watch"
      >
        {films.length ? (
          <div className="flow-grid">
            {films.map((asset) => (
              <figure className="flow-card" key={asset.id}>
                <video controls muted preload="metadata" src={`${visualAssetFileUrl(asset.id)}#t=2`} />
                <figcaption>
                  <strong>{asset.title.replace(/ — scene film$/, "")}</strong>
                  <span>
                    {asset.duration_seconds ? `${Math.round(asset.duration_seconds)}s` : ""}
                    {asset.approval_status === "approved" ? " · approved" : ""}
                  </span>
                </figcaption>
              </figure>
            ))}
          </div>
        ) : null}
        {pictures.length ? (
          <>
            <p className="flow-label">Pictures used</p>
            <div className="flow-grid flow-grid-small">
              {pictures.map((asset) => (
                <figure className="flow-card" key={asset.id}>
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img alt={asset.title} loading="lazy" src={visualAssetFileUrl(asset.id)} />
                  <figcaption>
                    <strong>{asset.title.replace(/^File:/, "")}</strong>
                    <span>{credit(asset)}</span>
                  </figcaption>
                </figure>
              ))}
            </div>
          </>
        ) : null}
      </FlowStep>

      <FlowStep
        hint="Approving sends these scenes to the video edit. To change one, open Advanced tools below."
        number={3}
        state={!built ? "todo" : waiting.length ? "active" : "done"}
        title="Approve"
      >
        <button
          className="flow-primary"
          disabled={busy || working > 0 || !waiting.length}
          onClick={onApprove}
          type="button"
        >
          <Check size={14} />
          {built && !waiting.length ? "Approved" : "Approve the visuals"}
        </button>
      </FlowStep>
    </StudioFlow>
  );
}
