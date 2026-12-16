"use client";

import { Check, CircleHelp, LoaderCircle, Mic, Square, Upload, Wand2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  cloneHouseVoice,
  getHouseVoice,
  houseVoiceSampleUrl,
  recordNarrationTake,
  saveHouseVoice,
  type HouseVoiceState,
} from "@/lib/audio-api";
import type { AudioNarration } from "@/lib/types";

const SAMPLE_SCRIPT =
  "Every story starts with a question. Some answers are written in archives, some in " +
  "the memories of people who were there, and some are still waiting to be found. " +
  "Tonight we follow the evidence, one document at a time, and we keep asking the " +
  "question that matters most: what really happened? Stay with me, because the record " +
  "is stranger, and more human, than the headlines ever were.";

type Recording = { blob: Blob; url: string; seconds: number };

function useRecorder() {
  const [recording, setRecording] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [result, setResult] = useState<Recording | null>(null);
  const [error, setError] = useState<string | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const chunks = useRef<Blob[]>([]);
  const started = useRef(0);
  const timer = useRef<number | null>(null);

  const stopTimer = () => {
    if (timer.current !== null) window.clearInterval(timer.current);
    timer.current = null;
  };

  const start = useCallback(async () => {
    setError(null);
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      setError("This browser cannot record audio. Upload a file instead.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
      });
      const media = new MediaRecorder(stream);
      chunks.current = [];
      media.ondataavailable = (event) => {
        if (event.data.size) chunks.current.push(event.data);
      };
      media.onstop = () => {
        stream.getTracks().forEach((track) => track.stop());
        const blob = new Blob(chunks.current, { type: media.mimeType || "audio/webm" });
        setResult({
          blob,
          url: URL.createObjectURL(blob),
          seconds: (Date.now() - started.current) / 1000,
        });
      };
      recorder.current = media;
      started.current = Date.now();
      setElapsed(0);
      setResult(null);
      media.start();
      setRecording(true);
      timer.current = window.setInterval(
        () => setElapsed((Date.now() - started.current) / 1000),
        250,
      );
    } catch {
      setError("Microphone access was refused. Allow it in the browser, or upload a file.");
    }
  }, []);

  const stop = useCallback(() => {
    stopTimer();
    recorder.current?.stop();
    recorder.current = null;
    setRecording(false);
  }, []);

  const useFile = useCallback((file: File) => {
    setResult({ blob: file, url: URL.createObjectURL(file), seconds: 0 });
  }, []);

  const clear = useCallback(() => setResult(null), []);

  useEffect(() => () => stopTimer(), []);

  return { recording, elapsed, result, error, start, stop, useFile, clear };
}

function RecorderControls({
  rec,
  label,
}: {
  rec: ReturnType<typeof useRecorder>;
  label: string;
}) {
  return (
    <div className="voice-recorder">
      {rec.recording ? (
        <button className="voice-record-button live" onClick={rec.stop} type="button">
          <Square size={13} /> Stop · {rec.elapsed.toFixed(0)}s
        </button>
      ) : (
        <button className="voice-record-button" onClick={() => void rec.start()} type="button">
          <Mic size={13} /> {label}
        </button>
      )}
      <label className="audio-secondary-button voice-upload">
        <Upload size={12} /> Upload file
        <input
          accept="audio/*"
          hidden
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) rec.useFile(file);
            event.target.value = "";
          }}
          type="file"
        />
      </label>
      {rec.result ? <audio controls src={rec.result.url} /> : null}
      {rec.error ? <p className="voice-error">{rec.error}</p> : null}
    </div>
  );
}

export function HouseVoicePanel({
  projectId,
  narrations,
  onChanged,
}: {
  projectId: string | null;
  narrations: AudioNarration[];
  onChanged?: () => unknown;
}) {
  const [state, setState] = useState<HouseVoiceState | null>(null);
  const [name, setName] = useState("My narrator voice");
  const [consent, setConsent] = useState(false);
  const [clone, setClone] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [takeTarget, setTakeTarget] = useState("full");
  const [showGuide, setShowGuide] = useState(false);
  const sample = useRecorder();
  const take = useRecorder();

  useEffect(() => {
    getHouseVoice()
      .then(setState)
      .catch(() => setState({ voice: null, cloning_available: false }));
  }, []);

  const voice = state?.voice ?? null;
  const ordered = [...narrations].sort((a, b) => a.sequence_order - b.sequence_order);
  const target = takeTarget === "full" ? null : ordered.find((item) => item.id === takeTarget);
  const teleprompter =
    takeTarget === "full"
      ? ordered.map((item) => item.prepared_text || item.text).join("\n\n")
      : target?.prepared_text || target?.text || "";

  async function act(action: () => Promise<void>) {
    setBusy(true);
    setProblem(null);
    setMessage(null);
    try {
      await action();
    } catch (reason) {
      setProblem(reason instanceof Error ? reason.message : "That did not work.");
    } finally {
      setBusy(false);
    }
  }

  const saveSample = () =>
    act(async () => {
      if (!sample.result) return;
      const next = await saveHouseVoice(sample.result.blob, {
        name,
        consent,
        clone: clone && Boolean(state?.cloning_available),
      });
      setState(next);
      sample.clear();
      setMessage(
        next.voice?.cloned
          ? "Your voice is saved and cloned. Auto-configure will narrate in it."
          : "Your voice is saved as the channel narrator. Record takes below.",
      );
      await onChanged?.();
    });

  const saveTake = () =>
    act(async () => {
      if (!take.result || !projectId) return;
      const result = await recordNarrationTake(projectId, take.result.blob, {
        narrationId: target?.id ?? null,
        enhance: true,
      });
      take.clear();
      setMessage(
        result.full_take
          ? `Full take saved (${Math.round(result.duration_seconds ?? 0)}s, ${result.enhancement}). It covers ${result.blocks_covered_by_full_take + 1} blocks.`
          : `Take saved for block ${(target?.sequence_order ?? 0) + 1} (${result.enhancement}).`,
      );
      await onChanged?.();
    });

  return (
    <section className="audio-panel house-voice-panel">
      <div className="audio-panel-heading">
        <div>
          <span className="eyebrow">YOUR NARRATOR VOICE</span>
          <h2>Record your own voice</h2>
        </div>
        <button
          aria-expanded={showGuide}
          className="audio-secondary-button"
          onClick={() => setShowGuide((value) => !value)}
          type="button"
        >
          <CircleHelp size={13} /> How to record
        </button>
      </div>

      {showGuide ? (
        <ol className="voice-guide">
          <li>Pick a quiet, soft room: a closet or a room with curtains and a rug beats a kitchen.</li>
          <li>Use a USB or headset mic if you have one; a phone works. Keep it about a hand-width (15 cm) from your mouth, slightly off to the side.</li>
          <li>Record a 30–60 second sample below, reading the passage naturally, as you would narrate.</li>
          <li>Then record the script: one full take, or block by block. The studio removes noise, evens the level and masters it to -14 LUFS.</li>
        </ol>
      ) : null}

      <div className="voice-status">
        {voice ? (
          <>
            <span className="voice-status-dot ok" />
            <div>
              <strong>{voice.name}</strong>
              <p>
                {voice.cloned
                  ? "Cloned: Auto-configure narrates every script in your voice."
                  : voice.clone_status === "needs_provider_key"
                    ? "Saved. Record your takes; cloning turns on once an ElevenLabs key is added to the api service."
                    : voice.clone_status === "failed"
                      ? `Saved. Cloning failed: ${voice.clone_error ?? "unknown reason"}.`
                      : "Saved as the channel narrator. Record your takes below."}
              </p>
            </div>
            {voice.has_sample ? <audio controls src={houseVoiceSampleUrl} /> : null}
            {!voice.cloned && state?.cloning_available ? (
              <button
                className="audio-secondary-button"
                disabled={busy}
                onClick={() =>
                  void act(async () => {
                    setState(await cloneHouseVoice());
                  })
                }
                type="button"
              >
                <Wand2 size={12} /> Clone now
              </button>
            ) : null}
          </>
        ) : (
          <>
            <span className="voice-status-dot" />
            <p>No voice saved yet. Start with a short sample so every video uses the same narrator.</p>
          </>
        )}
      </div>

      <div className="voice-step">
        <h3>1 · {voice ? "Replace your voice sample" : "Voice sample"}</h3>
        <blockquote className="voice-script">{SAMPLE_SCRIPT}</blockquote>
        <RecorderControls label="Record sample" rec={sample} />
        {sample.result ? (
          <div className="voice-save-row">
            <input
              aria-label="Voice name"
              onChange={(event) => setName(event.target.value)}
              value={name}
            />
            <label className="voice-check">
              <input
                checked={consent}
                onChange={(event) => setConsent(event.target.checked)}
                type="checkbox"
              />
              This is my own voice and I consent to it being used for this channel.
            </label>
            <label className="voice-check">
              <input
                checked={clone && Boolean(state?.cloning_available)}
                disabled={!state?.cloning_available}
                onChange={(event) => setClone(event.target.checked)}
                type="checkbox"
              />
              Clone it {state?.cloning_available ? "" : "(needs an ElevenLabs key on the api service)"}
            </label>
            <button
              className="audio-primary-button"
              disabled={busy || !consent || sample.recording}
              onClick={() => void saveSample()}
              type="button"
            >
              {busy ? <LoaderCircle className="spin" size={12} /> : <Check size={12} />} Save voice
            </button>
          </div>
        ) : null}
      </div>

      <div className="voice-step">
        <h3>2 · Narration takes</h3>
        {!projectId || !ordered.length ? (
          <p className="voice-muted">Narration blocks appear here once Auto-configure prepares the script.</p>
        ) : !voice ? (
          <p className="voice-muted">Save a voice sample first, so your takes are tied to your narrator profile.</p>
        ) : (
          <>
            <label className="audio-field">
              <span>What to record</span>
              <select onChange={(event) => setTakeTarget(event.target.value)} value={takeTarget}>
                <option value="full">Whole script in one take ({ordered.length} blocks)</option>
                {ordered.map((item) => (
                  <option key={item.id} value={item.id}>
                    Block {item.sequence_order + 1} · chapter {item.chapter_number} · {item.status}
                  </option>
                ))}
              </select>
            </label>
            <div className="voice-teleprompter">{teleprompter || "This block has no text."}</div>
            <RecorderControls label="Record take" rec={take} />
            {take.result ? (
              <button
                className="audio-primary-button"
                disabled={busy || take.recording}
                onClick={() => void saveTake()}
                type="button"
              >
                {busy ? <LoaderCircle className="spin" size={12} /> : <Check size={12} />} Save &
                enhance take
              </button>
            ) : null}
          </>
        )}
      </div>

      {message ? <p className="voice-message">{message}</p> : null}
      {problem ? <p className="voice-error">{problem}</p> : null}
    </section>
  );
}
