"use client";

import { Check, LoaderCircle, RefreshCw, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";

import { FlowNotes, FlowStep, StudioFlow } from "@/components/studio-flow";
import { VideoPresentationStep } from "@/components/video-presentation-step";
import { getVideoRender } from "@/lib/video-api";
import type { VideoRenderJob } from "@/lib/types";

const ACTIVE = new Set(["queued", "running", "processing", "retrying"]);

/**
 * The whole edit on one screen: produce the video from the approved visuals and audio,
 * watch it, then approve it or ask for changes.
 */
export function VideoSimplePanel({
  projectId,
  title,
  status,
  renders,
  busy,
  notes,
  onProduce,
  onDecide,
}: {
  projectId: string;
  title: string;
  status: string;
  renders: VideoRenderJob[];
  busy: boolean;
  notes: string[];
  onProduce: () => void;
  onDecide: (decision: "approved" | "changes_requested", note: string) => void;
}) {
  const [videoUrl, setVideoUrl] = useState("");
  const [changing, setChanging] = useState(false);
  const [note, setNote] = useState("");

  const running = renders.find((job) => ACTIVE.has(job.status));
  const finished = renders
    .filter((job) => job.status === "completed")
    .sort((a, b) => (b.completed_at ?? "").localeCompare(a.completed_at ?? ""));
  const latest = finished.find((job) => job.scope === "final") ?? finished[0];
  const latestId = latest?.id ?? "";
  const failed = !running && !latest ? renders.find((job) => job.status === "failed") : undefined;

  useEffect(() => {
    let cancelled = false;
    if (!latestId) return;
    void getVideoRender(projectId, latestId)
      .then((detail) => {
        if (cancelled) return;
        const file =
          detail.outputs.find((row) => row.content_type.startsWith("video/")) ?? detail.outputs[0];
        setVideoUrl(
          file
            ? `/api/backend/api/v1/video/projects/${projectId}/renders/${latestId}/outputs/${file.id}`
            : "",
        );
      })
      .catch(() => {
        if (!cancelled) setVideoUrl("");
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, latestId]);

  const approved = status === "approved";
  let line = "Nothing produced yet.";
  let tone: "idle" | "working" | "ready" | "done" = "idle";
  if (approved) {
    line = "Approved. It is now in Shorts, ready to be clipped, and in Publishing.";
    tone = "done";
  } else if (running) {
    line = `Rendering the video: ${Math.round((running.progress ?? 0) * 100)}%.`;
    tone = "working";
  } else if (latest) {
    line = "The video is ready to watch. This is the one step that needs your approval.";
    tone = "ready";
  } else if (failed) {
    const reason = String((failed.error_report as { message?: unknown } | null)?.message ?? "").trim();
    line = reason
      ? `The last render failed: ${reason.length > 240 ? `${reason.slice(0, 240)}...` : reason} Produce it again to retry.`
      : "The last render failed. Produce it again, or open Advanced tools for the report.";
  }

  return (
    <StudioFlow eyebrow="VIDEO" status={line} title={title} tone={tone}>
      <FlowStep
        hint="Plays each scene film against its narration, cuts on the beat, lays the narration, music and sound effects underneath, burns in the captions and renders the full video at -14 LUFS."
        number={1}
        state={latest ? "done" : "active"}
        title="Produce"
      >
        <button className="flow-primary" disabled={busy || Boolean(running)} onClick={onProduce} type="button">
          {busy || running ? <LoaderCircle className="spin" size={14} /> : <Sparkles size={14} />}
          {latest ? "Produce it again" : "Produce the video"}
        </button>
        <FlowNotes notes={notes} />
      </FlowStep>

      <FlowStep
        hint={latest ? undefined : "The finished video plays here."}
        number={2}
        state={!latest ? "todo" : approved ? "done" : "active"}
        title="Watch"
      >
        {latest && videoUrl ? (
          <video className="flow-player" controls key={videoUrl} preload="metadata" src={`${videoUrl}#t=3`} />
        ) : null}
      </FlowStep>

      <FlowStep
        hint={latest ? "Pick the thumbnail, title and captions to publish with." : "Thumbnail and caption options appear here once the video is rendered."}
        number={3}
        state={!latest ? "todo" : "active"}
        title="Thumbnails and captions"
      >
        {latest?.scope === "final" ? <VideoPresentationStep projectId={projectId} renderId={latestId} /> : null}
      </FlowStep>

      <FlowStep number={4} state={!latest ? "todo" : approved ? "done" : "active"} title="Decide">
        <div className="flow-actions">
          <button
            className="flow-primary"
            disabled={busy || !latest || approved || Boolean(running)}
            onClick={() => onDecide("approved", "Approved after watching the full video.")}
            type="button"
          >
            <Check size={14} />
            {approved ? "Approved" : "Approve the video"}
          </button>
          <button
            className="flow-secondary"
            disabled={busy || !latest}
            onClick={() => setChanging((open) => !open)}
            type="button"
          >
            <RefreshCw size={14} />
            Request changes
          </button>
        </div>
        {changing ? (
          <div className="flow-change">
            <textarea
              maxLength={500}
              onChange={(event) => setNote(event.target.value)}
              placeholder="What should change?"
              rows={2}
              value={note}
            />
            <button
              className="flow-primary"
              disabled={busy || !note.trim()}
              onClick={() => {
                setChanging(false);
                onDecide("changes_requested", note);
              }}
              type="button"
            >
              Send
            </button>
          </div>
        ) : null}
      </FlowStep>
    </StudioFlow>
  );
}
