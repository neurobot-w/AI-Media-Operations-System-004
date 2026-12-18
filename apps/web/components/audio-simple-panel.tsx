"use client";

import Link from "next/link";
import { Check, LoaderCircle, Mic, RefreshCw, Sparkles, Star, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { HouseVoicePanel } from "@/components/house-voice-panel";
import { FlowNotes, FlowStep, StudioFlow } from "@/components/studio-flow";
import {
  approveAllAudio,
  audioAssetFileUrl,
  deleteHouseVoice,
  getVoiceLibrary,
  runAudioAutopilot,
  setDefaultHouseVoice,
  voicePreviewUrl,
  type AudioVoiceLibrary,
} from "@/lib/audio-api";
import type { AudioProjectSnapshot } from "@/lib/types";

const ACTIVE = new Set(["queued", "processing", "running", "generating", "retrying"]);

function message(reason: unknown): string {
  return reason instanceof Error ? reason.message : "Something went wrong. Try again.";
}

function cueText(description: string, fallback: string): string {
  const cleaned = description
    .replace(/^Original, optional cue for\s*/i, "")
    .replace(/^Optional, low-intensity support for\s*/i, "")
    .split(";")[0]
    .trim();
  return cleaned || fallback;
}

function cueLabel(type: string): string {
  if (type === "music") return "Background music";
  if (type === "transition") return "Transition";
  if (type === "ambience") return "Ambience";
  return "Sound effect";
}

/**
 * The whole audio stage on one screen: pick a voice, let the system build the
 * voiceover, music and effects from the script, listen, then approve or ask for changes.
 */
export function AudioSimplePanel({
  snapshot,
  onRefresh,
}: {
  snapshot: AudioProjectSnapshot;
  onRefresh: () => Promise<unknown>;
}) {
  const { project, narrations, cues, jobs, voice_profiles: profiles } = snapshot;
  const [library, setLibrary] = useState<AudioVoiceLibrary | null>(null);
  const [voice, setVoice] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [addingVoice, setAddingVoice] = useState(false);
  const [changing, setChanging] = useState(false);
  const [changeNote, setChangeNote] = useState("");
  const [newMusic, setNewMusic] = useState(false);

  const loadLibrary = useCallback(async () => {
    try {
      const next = await getVoiceLibrary();
      setLibrary(next);
      setVoice((current) => {
        if (current) return current;
        const preferred = next.saved.find((item) => item.is_default) ?? next.saved[0];
        if (preferred) return `house:${preferred.id}`;
        return (next.builtin.find((item) => item.id === "pocket:george") ?? next.builtin[0])?.id ?? "";
      });
    } catch (reason) {
      setError(message(reason));
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void loadLibrary(), 0);
    return () => window.clearTimeout(timer);
  }, [loadLibrary]);

  const activeJobs = jobs.filter((job) => ACTIVE.has(job.status)).length;
  const voiced = narrations.filter((item) => item.generated_asset_id || item.approved_asset_id);
  const readyCues = cues.filter((item) => item.generated_asset_id || item.approved_asset_id);
  const music = readyCues.filter((item) => item.cue_type === "music");
  const effects = readyCues.filter((item) => item.cue_type !== "music");
  const currentProfile = profiles.find((item) => item.id === project.selected_voice_profile_id);
  const approved = project.status === "approved";
  const built = voiced.length > 0;
  const allVoiced = narrations.length > 0 && voiced.length >= narrations.length;
  const pendingMaster = Boolean(
    (project.settings as Record<string, unknown> | null)?.approve_on_master,
  );

  // The final mix can fail after everything was approved (a full disk, for one). Say so,
  // with the reason, instead of "mixing" forever.
  const mixFailed = project.status === "failed" && activeJobs === 0 && built;
  const mixError = (project.last_error ?? "").trim();

  let stage = "Nothing built yet. Pick a voice and press Build the audio.";
  if (approved) stage = "Approved. Video editing starts by itself once the visuals are approved too.";
  else if (mixFailed) {
    stage = `The final audio mix failed${mixError ? `: ${mixError}` : "."} Press Mix again; nothing else needs redoing.`;
  } else if (pendingMaster) {
    stage = "Approved. Mixing the final audio now; it moves to video editing when done.";
  } else if (activeJobs) {
    stage = `Working: ${voiced.length} of ${narrations.length} voiceover parts and ${readyCues.length} of ${cues.length} music and effects ready. It is approved and mixed automatically when everything is done.`;
  } else if (allVoiced) stage = "Ready to listen. It is approved automatically; ask for changes if something sounds wrong.";
  else if (built) stage = "Partly built. Press Build the audio to finish the remaining parts.";

  async function run(action: () => Promise<string[]>) {
    setBusy(true);
    setError(null);
    try {
      setNotes(await action());
      await onRefresh();
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(false);
    }
  }

  const build = (options: { newMusic?: boolean; note?: string } = {}) =>
    run(async () => {
      const result = await runAudioAutopilot(project.id, { voice, ...options });
      return result.notes;
    });

  const approve = () =>
    run(async () => {
      const result = await approveAllAudio(project.id, "", true);
      return result.skipped;
    });

  const storageFull = mixFailed && /storage is full|no space left/i.test(mixError);

  return (
    <StudioFlow
      eyebrow="AUDIO"
      status={
        storageFull ? (
          <>
            {stage} <Link href="/intelligence/storage">Free up space in Storage</Link>
          </>
        ) : (
          stage
        )
      }
      title={project.title}
      tone={approved ? "done" : mixFailed ? "failed" : activeJobs || pendingMaster ? "working" : allVoiced ? "ready" : "idle"}
    >
      <FlowStep number={1} state={built ? "done" : "active"} title="Pick the voice">
        {library === null ? <p className="voice-muted">Loading voices…</p> : null}
        {library && library.saved.length ? (
          <>
            <p className="audio-simple-label">Your saved voices</p>
            <div className="audio-voice-grid">
              {library.saved.map((item) => {
                const id = `house:${item.id}`;
                return (
                  <div className={voice === id ? "audio-voice-card selected" : "audio-voice-card"} key={item.id}>
                    <label>
                      <input checked={voice === id} name="narrator-voice" onChange={() => setVoice(id)} type="radio" />
                      <strong>{item.name}</strong>
                      {item.is_default ? <span className="audio-voice-tag">default</span> : null}
                    </label>
                    {item.has_sample ? <audio controls preload="none" src={voicePreviewUrl(id)} /> : null}
                    <div className="audio-voice-actions">
                      {!item.is_default ? (
                        <button
                          disabled={busy}
                          onClick={() => void setDefaultHouseVoice(item.id).then(setLibrary).catch((reason) => setError(message(reason)))}
                          type="button"
                        >
                          <Star size={11} /> Make default
                        </button>
                      ) : null}
                      <button
                        disabled={busy}
                        onClick={() => {
                          if (!window.confirm(`Remove the saved voice "${item.name}"?`)) return;
                          void deleteHouseVoice(item.id)
                            .then((next) => {
                              setLibrary(next);
                              if (voice === id) setVoice("");
                            })
                            .catch((reason) => setError(message(reason)));
                        }}
                        type="button"
                      >
                        <Trash2 size={11} /> Remove
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
            {!library.cloning_available ? (
              <p className="audio-simple-warning">
                Your saved voice is stored, but this server can&apos;t yet make it read a new script:
                voice cloning needs a Hugging Face token (HF_TOKEN) or an ElevenLabs key on the api
                service. Until then the voiceover is produced with a built-in narrator below.
              </p>
            ) : null}
          </>
        ) : null}
        {library && library.builtin.length ? (
          <>
            <p className="audio-simple-label">Built-in narrators</p>
            <div className="audio-voice-grid compact">
              {library.builtin.map((item) => (
                <div className={voice === item.id ? "audio-voice-card selected" : "audio-voice-card"} key={item.id}>
                  <label>
                    <input checked={voice === item.id} name="narrator-voice" onChange={() => setVoice(item.id)} type="radio" />
                    <strong>{item.name}</strong>
                  </label>
                  {voice === item.id ? <audio controls preload="none" src={voicePreviewUrl(item.id)} /> : null}
                </div>
              ))}
            </div>
          </>
        ) : null}
        <button className="audio-secondary-button" onClick={() => setAddingVoice((open) => !open)} type="button">
          <Mic size={13} /> {addingVoice ? "Close" : "Add a voice"}
        </button>
        {addingVoice ? (
          <HouseVoicePanel
            narrations={narrations}
            onChanged={() => {
              void loadLibrary();
              void onRefresh();
            }}
            projectId={project.id}
          />
        ) : null}
      </FlowStep>

      <FlowStep
        hint="Records the voiceover in the chosen voice and picks the background music, sound effects and transitions for each chapter."
        number={2}
        state={allVoiced ? "done" : "active"}
        title="Build"
      >
        <button className="flow-primary" disabled={busy || !voice || activeJobs > 0} onClick={() => void build()} type="button">
          {busy ? <LoaderCircle className="spin" size={13} /> : <Sparkles size={13} />}{" "}
          {built ? "Rebuild with this voice" : "Build the audio"}
        </button>
        {currentProfile ? <span className="audio-count-pill">Current voice: {currentProfile.name}</span> : null}
      </FlowStep>

      <FlowStep
        hint={built || readyCues.length ? undefined : "The voiceover, music and effects play here."}
        number={3}
        state={!built ? "todo" : approved ? "done" : "active"}
        title="Listen"
      >
        <>
          {project.master_asset_id ? (
            <div className="audio-listen-row final">
              <strong>Final mix</strong>
              <audio controls preload="none" src={audioAssetFileUrl(project.master_asset_id)} />
            </div>
          ) : null}
          {voiced.length ? <p className="audio-simple-label">Voiceover</p> : null}
          {voiced.map((item) => (
            <div className="audio-listen-row" key={item.id}>
              <span>
                Part {item.sequence_order + 1}: {item.text.slice(0, 110)}
                {item.text.length > 110 ? "…" : ""}
              </span>
              <audio controls preload="none" src={audioAssetFileUrl((item.approved_asset_id ?? item.generated_asset_id) as string)} />
            </div>
          ))}
          {music.length ? <p className="audio-simple-label">Background music</p> : null}
          {music.map((item) => (
            <div className="audio-listen-row" key={item.id}>
              <span>Music for: {cueText(item.description, "this chapter")}</span>
              <audio controls preload="none" src={audioAssetFileUrl((item.approved_asset_id ?? item.generated_asset_id) as string)} />
            </div>
          ))}
          {effects.length ? <p className="audio-simple-label">Effects and transitions</p> : null}
          {effects.map((item) => (
            <div className="audio-listen-row" key={item.id}>
              <span>
                {cueLabel(item.cue_type)} for: {cueText(item.description, item.cue_key)}
              </span>
              <audio controls preload="none" src={audioAssetFileUrl((item.approved_asset_id ?? item.generated_asset_id) as string)} />
            </div>
          ))}
        </>
      </FlowStep>

      <FlowStep number={4} state={!built ? "todo" : approved ? "done" : "active"} title="Decide">
        <>
          <div className="flow-actions">
            <button className="flow-primary" disabled={!built || busy || activeJobs > 0 || approved || (pendingMaster && !mixFailed)} onClick={() => void approve()} type="button">
              <Check size={13} /> {approved ? "Approved" : mixFailed ? "Mix again and send to video" : "Approve and send to video"}
            </button>
            <button className="flow-secondary" disabled={!built || busy || activeJobs > 0} onClick={() => setChanging((open) => !open)} type="button">
              <RefreshCw size={13} /> Request changes
            </button>
          </div>
          {changing ? (
            <div className="audio-change-form">
              <p className="voice-muted">
                To change the narrator, pick another voice in step 1. Tick the box for a different
                music track.
              </p>
              <label className="voice-check">
                <input checked={newMusic} onChange={(event) => setNewMusic(event.target.checked)} type="checkbox" />
                Pick different background music
              </label>
              <textarea maxLength={500} onChange={(event) => setChangeNote(event.target.value)} placeholder="What should change? (kept with the project)" rows={2} value={changeNote} />
              <button
                className="audio-primary-button"
                disabled={busy}
                onClick={() => {
                  setChanging(false);
                  void build({ newMusic, note: changeNote });
                }}
                type="button"
              >
                Apply changes
              </button>
            </div>
          ) : null}
          {error ? <p className="voice-error">{error}</p> : null}
          <FlowNotes notes={notes} />
        </>
      </FlowStep>
    </StudioFlow>
  );
}
