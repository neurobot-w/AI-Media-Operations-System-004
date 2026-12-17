"use client";

import {
  AlertTriangle,
  AudioLines,
  Check,
  CircleHelp,
  Headphones,
  LoaderCircle,
  LockKeyhole,
  Mic,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Volume2,
  Waves,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

import { HouseVoicePanel } from "@/components/house-voice-panel";
import { ApiError, listScriptProjects } from "@/lib/api";
import {
  approveAllAudio,
  runAudioAutopilot,
  addPronunciation,
  addVoiceProfile,
  approveAudioStyle,
  cancelAudioJob,
  createAudioCue,
  createAudioProject,
  createAudioStyle,
  createRightsRecord,
  generateAudioCue,
  generateNarration,
  getAudioProject,
  getAudioStatus,
  listAudioProjects,
  listProviderVoices,
  planAudioCues,
  prepareNarration,
  requestAudioMix,
  requestVoiceAudition,
  reviewAudioCue,
  reviewAudioMaster,
  reviewNarration,
  reviewPronunciation,
  reviewRightsRecord,
  updateAudioMixSettings,
} from "@/lib/audio-api";
import type {
  AudioJob,
  AudioNarration,
  AudioProject,
  AudioProjectSnapshot,
  AudioStatusResponse,
  ScriptProject,
} from "@/lib/types";

type MixDraft = {
  sample_rate: 44100 | 48000 | 96000;
  bit_depth: 16 | 24;
  target_loudness_lufs: number;
  true_peak_dbtp: number;
  loudness_range_lu: number;
  mp3_bitrate: "96k" | "128k" | "192k" | "256k" | "320k";
};

const masterCheckKeys = [
  "listening_test_completed",
  "voice_accuracy_confirmed",
  "pronunciation_confirmed",
  "all_rights_documents_checked",
  "stems_opened_and_checked",
  "phase5_visual_sync_checked",
] as const;

const masterCheckLabels: Record<(typeof masterCheckKeys)[number], string> = {
  listening_test_completed: "Full listening test completed",
  voice_accuracy_confirmed: "Voice performance and accuracy confirmed",
  pronunciation_confirmed: "Pronunciations confirmed against approved entries",
  all_rights_documents_checked: "All rights documents checked",
  stems_opened_and_checked: "Editable stems opened and checked",
  phase5_visual_sync_checked: "Phase 5 visual sync checked",
};

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "The audio-production request could not be completed.";
}

function displayStatus(status: string | null | undefined): string {
  return (status ?? "unknown").replaceAll("_", " ");
}

function isActiveJob(status: string): boolean {
  return ["queued", "retrying", "running", "cancel_requested", "pending"].includes(status);
}

function formatSeconds(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${value.toFixed(1)} s`;
}

function toMixDraft(settings: AudioProject["settings"]): MixDraft {
  const sampleRate = settings.sample_rate;
  const bitDepth = settings.bit_depth;
  const bitrate = settings.mp3_bitrate;
  return {
    sample_rate: sampleRate === 44100 || sampleRate === 96000 ? sampleRate : 48000,
    bit_depth: bitDepth === 16 ? 16 : 24,
    target_loudness_lufs:
      typeof settings.target_loudness_lufs === "number" ? settings.target_loudness_lufs : -14,
    true_peak_dbtp: typeof settings.true_peak_dbtp === "number" ? settings.true_peak_dbtp : -1.5,
    loudness_range_lu:
      typeof settings.loudness_range_lu === "number" ? settings.loudness_range_lu : 11,
    mp3_bitrate:
      bitrate === "96k" || bitrate === "128k" || bitrate === "256k" || bitrate === "320k"
        ? bitrate
        : "192k",
  };
}

function AudioStatusBadge({ value }: { value: string }) {
  const tone = ["approved", "completed", "active", "licensed", "public_domain", "passed"].includes(
    value,
  )
    ? "approved"
    : ["failed", "rejected", "cancelled", "blocked", "error"].includes(value)
      ? "failed"
      : "pending";
  return <span className={`audio-status audio-status-${tone}`}>{displayStatus(value)}</span>;
}

function Notice({
  tone,
  children,
}: {
  tone: "error" | "success";
  children: React.ReactNode;
}) {
  const Icon = tone === "error" ? AlertTriangle : Check;
  return (
    <div
      className={`audio-alert audio-alert-${tone}`}
      role={tone === "error" ? "alert" : "status"}
    >
      <Icon size={16} />
      {children}
    </div>
  );
}

export default function AudioProductionStudio() {
  const [scripts, setScripts] = useState<ScriptProject[]>([]);
  const [projects, setProjects] = useState<AudioProject[]>([]);
  const [projectId, setProjectId] = useState("");
  const [snapshot, setSnapshot] = useState<AudioProjectSnapshot | null>(null);
  const [audioStatus, setAudioStatus] = useState<AudioStatusResponse | null>(null);
  const [selectedScriptId, setSelectedScriptId] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [autopilotNotes, setAutopilotNotes] = useState<string[]>([]);

  const [stylePreferences, setStylePreferences] = useState("");
  const [voiceProvider, setVoiceProvider] = useState("");
  const [cloneConsent, setCloneConsent] = useState(false);
  const [voices, setVoices] = useState<Array<Record<string, unknown>>>([]);
  const [voiceLoading, setVoiceLoading] = useState(false);
  const [confirmAuditionCost, setConfirmAuditionCost] = useState(false);
  const [selectedVoiceProfileId, setSelectedVoiceProfileId] = useState("");
  const [narrationInstructions, setNarrationInstructions] = useState("");
  const [confirmGenerationCost, setConfirmGenerationCost] = useState(false);
  const [pronTerm, setPronTerm] = useState("");
  const [pronSpelling, setPronSpelling] = useState("");
  const [confirmCueCost, setConfirmCueCost] = useState(false);
  const [cueType, setCueType] = useState<"music" | "sound_effect" | "ambience" | "transition">(
    "ambience",
  );
  const [cueDescription, setCueDescription] = useState("");
  const [cuePrompt, setCuePrompt] = useState("");
  const [cueStart, setCueStart] = useState("0");
  const [cueDuration, setCueDuration] = useState("8");
  const [rightsAssetType, setRightsAssetType] = useState("narration");
  const [rightsUseType, setRightsUseType] = useState("documentary_master");
  const [rightsHolder, setRightsHolder] = useState("");
  const [licenseName, setLicenseName] = useState("");
  const [evidenceReference, setEvidenceReference] = useState("");
  const [commercialUse, setCommercialUse] = useState(false);
  const [rightsNotes, setRightsNotes] = useState("");
  const [mixDraft, setMixDraft] = useState<MixDraft | null>(null);
  const [masterChecks, setMasterChecks] = useState<Record<string, boolean>>({});
  const [masterNote, setMasterNote] = useState("");

  const project = snapshot?.project ?? null;
  const activeStyle =
    snapshot?.styles.find((style) => style.id === project?.active_style_version_id) ??
    snapshot?.styles.at(-1) ??
    null;
  const jobs = snapshot?.jobs ?? [];
  const hasActiveJobs = jobs.some((job) => isActiveJob(job.status));
  const latestReview = snapshot?.quality_reviews.at(-1) ?? null;

  const refreshSnapshot = useCallback(async (currentProjectId: string) => {
    const next = await getAudioProject(currentProjectId);
    setSnapshot(next);
    setMixDraft((current) => current ?? toMixDraft(next.project.settings));
    return next;
  }, []);

  const refreshProjects = useCallback(async () => {
    const [scriptResponse, projectResponse, statusResponse] = await Promise.all([
      listScriptProjects({ limit: 100, status: "approved" }),
      listAudioProjects(),
      getAudioStatus(),
    ]);
    setScripts(scriptResponse.items);
    setProjects(projectResponse.items);
    setAudioStatus(statusResponse);
    setProjectId((current) => current || projectResponse.items[0]?.id || "");
    setSelectedScriptId((current) => current || scriptResponse.items[0]?.id || "");
  }, []);

  const refreshAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      await refreshProjects();
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setLoading(false);
    }
  }, [refreshProjects]);

  useEffect(() => {
    const timer = window.setTimeout(() => void refreshAll(), 0);
    return () => window.clearTimeout(timer);
  }, [refreshAll]);

  useEffect(() => {
    if (!projectId) return;
    const timer = window.setTimeout(() => {
      setError(null);
      void refreshSnapshot(projectId).catch((reason: unknown) => setError(errorText(reason)));
    }, 0);
    return () => window.clearTimeout(timer);
  }, [projectId, refreshSnapshot]);

  useEffect(() => {
    if (!projectId || !hasActiveJobs) return;
    const timer = window.setInterval(() => {
      void refreshSnapshot(projectId).catch((reason: unknown) => setError(errorText(reason)));
    }, 4000);
    return () => window.clearInterval(timer);
  }, [hasActiveJobs, projectId, refreshSnapshot]);

  async function runAction(action: () => Promise<unknown>, successMessage: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(successMessage);
      if (projectId) await refreshSnapshot(projectId);
      await refreshProjects();
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const script = scripts.find((item) => item.id === selectedScriptId);
    if (!script?.active_version_id) {
      setError("Choose a script project with an active approved version.");
      return;
    }
    await runAction(async () => {
      const created = await createAudioProject({ script_project_id: script.id });
      setMixDraft(null);
      setProjectId(created.id);
    }, "Audio project created from the approved Phase 4 script.");
  }

  async function handleCreateStyle() {
    if (!project) return;
    const note = stylePreferences.trim();
    let preferences: Record<string, unknown> = {};
    if (note) {
      try {
        const parsed: unknown = JSON.parse(note);
        preferences =
          parsed && typeof parsed === "object" && !Array.isArray(parsed)
            ? (parsed as Record<string, unknown>)
            : { operator_note: note };
      } catch {
        preferences = { operator_note: note };
      }
    }
    await runAction(
      () => createAudioStyle(project.id, preferences, note ? "Draft requested in studio." : ""),
      "Sound style draft generated. A human must approve it before voice casting.",
    );
  }

  async function handleApproveStyle() {
    if (!project) return;
    await runAction(
      () => approveAudioStyle(project.id, "Reviewed in Audio Production Studio."),
      "Sound style approved. Voice casting and narration preparation are now available.",
    );
  }

  async function handleLoadVoices() {
    if (!voiceProvider) return;
    setVoiceLoading(true);
    setError(null);
    setNotice(null);
    try {
      const result = await listProviderVoices(voiceProvider);
      setVoices(result.voices);
      if (voiceProvider === "self_recorded") {
        setNotice(
          result.voices.length
            ? "Your recorded voice is ready. Add it as a profile to use it for this video."
            : "No saved voice yet. Record a sample in the Record your own voice panel first.",
        );
        return;
      }
      setNotice(
        `Loaded ${result.voices.length} metadata-only voice(s). Audition and human review are required before casting.`,
      );
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setVoiceLoading(false);
    }
  }

  async function handleAddVoice(voice: Record<string, unknown>) {
    if (!project || !voiceProvider) return;
    await runAction(
      () =>
        addVoiceProfile(project.id, {
          provider: voiceProvider,
          voice_id: String(voice.voice_id ?? ""),
          name: String(voice.name ?? voice.voice_id ?? "Unnamed voice"),
          language: String(voice.language ?? "en"),
          accent: String(voice.accent ?? "unspecified"),
          ...(voiceProvider === "voicestudio"
            ? {
                is_cloned: true,
                consent_documented: true,
                likeness_rights_documented: true,
              }
            : {}),
        }),
      "Voice profile added as an active project profile.",
    );
  }

  async function handleAudition(voice: Record<string, unknown>) {
    if (!project || !voiceProvider) return;
    await runAction(
      () =>
        requestVoiceAudition(project.id, {
          provider: voiceProvider,
          voice_id: String(voice.voice_id ?? ""),
          confirm_unknown_cost: confirmAuditionCost,
        }),
      "Voice audition queued. Preview the result before casting this voice.",
    );
  }

  async function handlePrepareNarration(narration: AudioNarration) {
    if (!project) return;
    await runAction(
      () => prepareNarration(project.id, narration.id),
      "Narration text prepared with date and pronunciation normalisation.",
    );
  }

  async function handleGenerateNarration(narration: AudioNarration) {
    if (!project || !selectedVoiceProfileId) return;
    await runAction(
      () =>
        generateNarration(project.id, narration.id, {
          voice_profile_id: selectedVoiceProfileId,
          instructions: narrationInstructions,
          force_regenerate: Boolean(narration.generated_asset_id),
          confirm_unknown_cost: confirmGenerationCost,
        }),
      "Narration generation queued. Provider billing may apply; review the audio before approval.",
    );
  }

  async function handleReviewNarration(narration: AudioNarration, approved: boolean) {
    if (!project) return;
    await runAction(
      () => reviewNarration(project.id, narration.id, approved, "Reviewed in Audio Production Studio."),
      approved
        ? "Narration approved for the timeline."
        : "Narration rejected. Regenerate or prepare the text again.",
    );
  }

  async function handleAddPronunciation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project) return;
    const term = pronTerm.trim();
    const spelling = pronSpelling.trim();
    if (!term || !spelling) return;
    await runAction(async () => {
      await addPronunciation(project.id, { term, pronunciation: spelling });
      setPronTerm("");
      setPronSpelling("");
    }, "Pronunciation entry added and pending human approval.");
  }

  async function handleReviewPronunciation(id: string, approved: boolean) {
    if (!project) return;
    await runAction(
      () => reviewPronunciation(project.id, id, approved),
      approved ? "Pronunciation approved." : "Pronunciation marked unapproved.",
    );
  }

  async function handlePlanCues() {
    if (!project) return;
    await runAction(
      () => planAudioCues(project.id),
      "Cue suggestions planned from chapters and scenes. Edit prompts before generation.",
    );
  }

  async function handleCreateCue(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project) return;
    const description = cueDescription.trim();
    if (!description) return;
    await runAction(async () => {
      await createAudioCue(project.id, {
        cue_type: cueType,
        description,
        prompt: cuePrompt.trim(),
        start_seconds: Number(cueStart) || 0,
        duration_seconds: Number(cueDuration) || 0,
      });
      setCueDescription("");
      setCuePrompt("");
    }, "Audio cue created as a draft.");
  }

  async function handleGenerateCue(cueId: string) {
    if (!project) return;
    await runAction(
      () => generateAudioCue(project.id, cueId, confirmCueCost),
      "Cue generation queued. Provider billing may apply; review the result before approval.",
    );
  }

  async function handleReviewCue(cueId: string, approved: boolean) {
    if (!project) return;
    await runAction(
      () => reviewAudioCue(project.id, cueId, approved, "Reviewed in Audio Production Studio."),
      approved ? "Cue approved." : "Cue rejected.",
    );
  }

  async function handleCreateRights(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project) return;
    const holder = rightsHolder.trim();
    const license = licenseName.trim();
    const evidence = evidenceReference.trim();
    if (!holder || !license || !evidence) return;
    await runAction(async () => {
      await createRightsRecord(project.id, {
        asset_type: rightsAssetType,
        use_type: rightsUseType,
        rights_holder: holder,
        license_name: license,
        evidence_reference: evidence,
        terms: { commercial_use: commercialUse },
        verification_notes: rightsNotes.trim(),
      });
      setRightsHolder("");
      setLicenseName("");
      setEvidenceReference("");
      setRightsNotes("");
    }, "Rights record added as pending human verification.");
  }

  async function handleReviewRights(recordId: string, approved: boolean) {
    if (!project) return;
    await runAction(
      () =>
        reviewRightsRecord(
          project.id,
          recordId,
          approved,
          approved
            ? "Evidence reviewed in Audio Production Studio."
            : "Evidence rejected; record remains pending.",
        ),
      approved ? "Rights record approved." : "Rights record rejected.",
    );
  }

  async function handleSaveMixSettings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project || !mixDraft) return;
    await runAction(
      () => updateAudioMixSettings(project.id, mixDraft),
      "Mix settings saved for the next mix run.",
    );
  }

  async function handleRequestMix() {
    if (!project) return;
    await runAction(
      () => requestAudioMix(project.id),
      "Mix job queued. FFmpeg mastering runs in the audio worker.",
    );
  }

  async function handleCancelJob(job: AudioJob) {
    if (!project) return;
    await runAction(
      () => cancelAudioJob(project.id, job.id),
      "Cancellation requested for the audio job.",
    );
  }

  async function handleMasterReview(approved: boolean) {
    if (!project) return;
    const checks = Object.fromEntries(masterCheckKeys.map((key) => [key, Boolean(masterChecks[key])]));
    await runAction(
      () =>
        reviewAudioMaster(project.id, {
          approved,
          note: masterNote,
          required_checks: checks,
        }),
      approved
        ? "Programme master approved after documented listening, rights, and stem checks."
        : "Master rejected. Correct the mix or assets and re-run review.",
    );
  }

  const configuredProviders = Object.entries(audioStatus?.providers ?? {}).filter(
    ([, health]) => health.configured && Boolean(health.capabilities?.tts),
  );
  const voiceProfiles = snapshot?.voice_profiles ?? [];
  const narrations = snapshot?.narrations ?? [];
  const cues = snapshot?.cues ?? [];
  const pronunciations = snapshot?.pronunciations ?? [];
  const rightsRecords = snapshot?.rights_records ?? [];
  const timeline = snapshot?.timeline ?? [];
  const stems = snapshot?.stems ?? [];
  const allMasterChecks = masterCheckKeys.every((key) => Boolean(masterChecks[key]));

  return (
    <div className="audio-studio">
      <header className="audio-studio-header">
        <div>
          <span className="eyebrow">PHASE 06 · AUDIO PRODUCTION</span>
          <h1>Audio Production Studio</h1>
          <p>
            Prepare narration, cast auditioned voices, plan cues, document rights, and master a
            loudness-controlled programme — every generation step stays behind human review.
          </p>
        </div>
        <button
          className="audio-secondary-button"
          disabled={busy}
          onClick={() => void refreshAll()}
          type="button"
        >
          <RefreshCw size={15} /> Refresh
        </button>
      </header>

      {error ? <Notice tone="error">{error}</Notice> : null}
      {notice ? <Notice tone="success">{notice}</Notice> : null}

      {loading && !projects.length ? (
        <div className="audio-loading" aria-label="Loading audio projects">
          <LoaderCircle className="spin" size={18} /> Loading audio production data…
        </div>
      ) : null}

      {!projects.length && !loading ? (
        <section className="audio-panel audio-empty-project">
          <h2>Start from an approved script</h2>
          <p>
            Audio projects can only be created from a human-approved active Phase 4 script version.
            Nothing is generated until you queue it explicitly.
          </p>
          {!scripts.length ? (
            <p className="audio-muted">No approved scripts are available yet.</p>
          ) : null}
          <form className="audio-inline-form" onSubmit={(event) => void handleCreateProject(event)}>
            <select
              aria-label="Approved script"
              value={selectedScriptId}
              onChange={(event) => setSelectedScriptId(event.target.value)}
            >
              {scripts.map((script) => (
                <option key={script.id} value={script.id}>
                  {script.title} · v{script.version_number}
                </option>
              ))}
            </select>
            <button
              className="audio-primary-button"
              disabled={busy || !scripts.length}
              type="submit"
            >
              Create audio project
            </button>
          </form>
        </section>
      ) : null}

      {projects.length ? (
        <>
          <section className="audio-overview-grid">
            <article className="audio-stat-card">
              <span>Narrations</span>
              <strong>{narrations.length}</strong>
            </article>
            <article className="audio-stat-card">
              <span>Cues</span>
              <strong>{cues.length}</strong>
            </article>
            <article className="audio-stat-card">
              <span>Timeline entries</span>
              <strong>{timeline.length}</strong>
            </article>
            <article className="audio-stat-card">
              <span>Active jobs</span>
              <strong>{jobs.filter((job) => isActiveJob(job.status)).length}</strong>
            </article>
            <article className="audio-stat-card">
              <span>Rights records</span>
              <strong>{rightsRecords.length}</strong>
            </article>
          </section>

          <section className="audio-panel audio-project-toolbar">
            <label className="audio-field">
              <span>Documentary audio project</span>
              <select
                value={projectId}
                onChange={(event) => {
                  setProjectId(event.target.value);
                  setSnapshot(null);
                  setMixDraft(null);
                }}
              >
                {projects.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.title} · {displayStatus(item.status)}
                  </option>
                ))}
              </select>
            </label>
            <AudioStatusBadge value={project?.status ?? "unknown"} />
            <span className="audio-count-pill">
              {project ? `timeline v${project.timeline_version}` : "no selection"}
            </span>
            {scripts.length ? (
              <form
                className="audio-inline-form audio-create-another"
                onSubmit={(event) => void handleCreateProject(event)}
              >
                <select
                  aria-label="Script to add"
                  value={selectedScriptId}
                  onChange={(event) => setSelectedScriptId(event.target.value)}
                >
                  {scripts.map((script) => (
                    <option key={script.id} value={script.id}>
                      {script.title}
                    </option>
                  ))}
                </select>
                <button className="audio-secondary-button" disabled={busy} type="submit">
                  Add script
                </button>
              </form>
            ) : null}
          </section>

          {project ? (
            <section className="audio-panel studio-autopilot">
              <div>
                <span className="eyebrow">AUTOPILOT</span>
                <h2>Let the studio set up the sound</h2>
                <p>
                  Picks the narrator (your recorded voice first), prepares every narration block,
                  finds background music and sound effects that fit each chapter, and lays them on
                  the timeline. You review, swap or add anything, then approve it all and mix.
                </p>
              </div>
              <div className="studio-autopilot-actions">
                <button
                  className="audio-primary-button"
                  disabled={busy}
                  onClick={() =>
                    void runAction(async () => {
                      const result = await runAudioAutopilot(project.id);
                      setAutopilotNotes([
                        `Narrator: ${result.narrator}. ${result.narration_blocks} narration blocks, ${result.narration_jobs_queued} voice jobs and ${result.cue_jobs_queued} music/effect jobs queued.`,
                        ...result.notes,
                      ]);
                    }, "Audio configured from the script. Jobs run in the background; review below as they finish.")
                  }
                  type="button"
                >
                  <Sparkles size={13} /> Auto-configure audio
                </button>
                <button
                  className="audio-secondary-button"
                  disabled={busy}
                  onClick={() =>
                    void runAction(async () => {
                      const result = await approveAllAudio(project.id);
                      setAutopilotNotes([
                        `Approved ${result.approved_narrations} narration takes and ${result.approved_cues} cues; ${result.timeline.narration_seconds}s of narration on the timeline.${result.mix_job_id ? " Mix queued." : ""}`,
                        ...result.skipped,
                      ]);
                    }, "Approved what the studio prepared and started the mix.")
                  }
                  type="button"
                >
                  <Check size={13} /> Approve all & mix
                </button>
              </div>
              {autopilotNotes.length ? (
                <ul className="studio-autopilot-notes">
                  {autopilotNotes.map((note) => (
                    <li key={note}>{note}</li>
                  ))}
                </ul>
              ) : null}
            </section>
          ) : null}

          {project ? (
            <HouseVoicePanel
              narrations={narrations}
              onChanged={() => refreshSnapshot(project.id)}
              projectId={project.id}
            />
          ) : null}

          {project ? (
            <div className="audio-layout-grid">
              <section className="audio-panel audio-style-panel">
                <div className="audio-panel-heading">
                  <div>
                    <span className="eyebrow">GATE 1</span>
                    <h2>Sound style bible</h2>
                  </div>
                  <AudioStatusBadge value={activeStyle?.status ?? "missing"} />
                </div>
                {activeStyle ? (
                  <>
                    <p>
                      Version {activeStyle.version_number} · created{" "}
                      {new Date(activeStyle.created_at).toLocaleString()}
                      {activeStyle.approved_at
                        ? ` · approved ${new Date(activeStyle.approved_at).toLocaleString()}`
                        : " · awaiting human approval"}
                      .
                    </p>
                    <details>
                      <summary>View sound style rules and originality note</summary>
                      <pre>{JSON.stringify(activeStyle.style_bible, null, 2)}</pre>
                    </details>
                  </>
                ) : (
                  <p className="audio-muted">
                    No sound style exists. Generate a project-specific draft for human review.
                  </p>
                )}
                <div className="audio-action-row">
                  <label className="audio-field">
                    <span>Style preferences (free note or JSON)</span>
                    <textarea
                      maxLength={4000}
                      onChange={(event) => setStylePreferences(event.target.value)}
                      rows={3}
                      value={stylePreferences}
                      placeholder='e.g. {"identity": "Restrained documentary sound"}'
                    />
                  </label>
                </div>
                <div className="audio-action-row">
                  <button
                    className="audio-primary-button"
                    disabled={busy}
                    onClick={() => void handleCreateStyle()}
                    type="button"
                  >
                    <Sparkles size={15} />{" "}
                    {activeStyle ? "Generate revised draft" : "Generate style draft"}
                  </button>
                  {activeStyle?.status === "draft" ? (
                    <button
                      className="audio-secondary-button"
                      disabled={busy}
                      onClick={() => void handleApproveStyle()}
                      type="button"
                    >
                      <Check size={15} /> Approve style
                    </button>
                  ) : null}
                </div>
              </section>

              <section className="audio-panel audio-voice-panel">
                <div className="audio-panel-heading">
                  <div>
                    <span className="eyebrow">GATE 2</span>
                    <h2>Voice casting & audition</h2>
                  </div>
                  <Headphones size={20} />
                </div>
                <div className="audio-provider-strip">
                  {configuredProviders.length ? (
                    configuredProviders.map(([name, health]) => (
                      <button
                        className={`audio-provider-chip ${voiceProvider === name ? "configured" : ""}`}
                        key={name}
                        onClick={() => {
                          setVoiceProvider(name);
                          setVoices([]);
                          setCloneConsent(false);
                        }}
                        type="button"
                      >
                        {name.replaceAll("_", " ")} · {displayStatus(health.health_status)}
                      </button>
                    ))
                  ) : null}
                  <button
                    className={`audio-provider-chip ${voiceProvider === "self_recorded" ? "configured" : ""}`}
                    onClick={() => {
                      setVoiceProvider("self_recorded");
                      setVoices([]);
                      setCloneConsent(false);
                    }}
                    type="button"
                  >
                    my recorded voice
                  </button>
                </div>
                <div className="audio-action-row">
                  <button
                    className="audio-secondary-button"
                    disabled={busy || voiceLoading || !voiceProvider}
                    onClick={() => void handleLoadVoices()}
                    type="button"
                  >
                    {voiceLoading ? <LoaderCircle className="spin" size={14} /> : <Waves size={14} />}
                    Load metadata voices
                  </button>
                  <label className="audio-check">
                    <input
                      checked={confirmAuditionCost}
                      onChange={(event) => setConfirmAuditionCost(event.target.checked)}
                      type="checkbox"
                    />
                    I understand auditions may incur provider charges.
                  </label>
                </div>
                {!voices.length ? (
                  <p className="audio-muted">
                    Choose a configured provider, then load its voice catalogue. Nothing is
                    auditioned or saved without an explicit click.
                  </p>
                ) : (
                  <div className="audio-voice-grid">
                    {voices.map((voice) => (
                      <article className="audio-voice-card" key={String(voice.voice_id)}>
                        <strong>{String(voice.name ?? voice.voice_id)}</strong>
                        <span>
                          {String(voice.voice_id)} · {String(voice.language ?? "en")}
                          {voice.accent ? ` · ${String(voice.accent)}` : ""}
                        </span>
                        <small>
                          {voiceProvider === "self_recorded"
                            ? "Your own recording · no audition needed"
                            : "Metadata only · human audition required"}
                        </small>
                        <div className="audio-asset-actions">
                          {voiceProvider !== "self_recorded" ? (
                            <button
                              className="audio-text-button"
                              disabled={busy || !confirmAuditionCost}
                              onClick={() => void handleAudition(voice)}
                              type="button"
                            >
                              Queue audition
                            </button>
                          ) : null}
                          {voiceProvider === "voicestudio" && (
                            <label className="audio-check">
                              <input
                                checked={cloneConsent}
                                onChange={(event) => setCloneConsent(event.target.checked)}
                                type="checkbox"
                              />
                              This is my own cloned voice — consent and likeness rights are
                              documented
                            </label>
                          )}
                          <button
                            className="audio-text-button"
                            disabled={busy || (voiceProvider === "voicestudio" && !cloneConsent)}
                            onClick={() => void handleAddVoice(voice)}
                            type="button"
                          >
                            Add as profile
                          </button>
                        </div>
                      </article>
                    ))}
                  </div>
                )}
                <div className="audio-scope-note">
                  <LockKeyhole size={13} />
                  <span>
                    Voice-imitation prompts are rejected. Cloned voices require documented consent
                    and likeness rights before any generation.
                  </span>
                </div>
              </section>

              <section className="audio-panel audio-narrations-panel">
                <div className="audio-panel-heading">
                  <div>
                    <span className="eyebrow">NARRATION</span>
                    <h2>Prepared text & generated voice</h2>
                  </div>
                  <span className="audio-count-pill">{narrations.length} blocks</span>
                </div>
                <div className="audio-action-row">
                  <label className="audio-field">
                    <span>Active voice profile for generation</span>
                    <select
                      value={selectedVoiceProfileId}
                      onChange={(event) => setSelectedVoiceProfileId(event.target.value)}
                    >
                      <option value="">Select a voice profile</option>
                      {voiceProfiles.map((profile) => (
                        <option key={profile.id} value={profile.id}>
                          {profile.name} · {profile.provider} · {displayStatus(profile.status)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="audio-field">
                    <span>Delivery instructions (optional)</span>
                    <input
                      maxLength={1000}
                      onChange={(event) => setNarrationInstructions(event.target.value)}
                      value={narrationInstructions}
                      placeholder="Measured pace, clear dates"
                    />
                  </label>
                  <label className="audio-check">
                    <input
                      checked={confirmGenerationCost}
                      onChange={(event) => setConfirmGenerationCost(event.target.checked)}
                      type="checkbox"
                    />
                    I understand narration generation may incur provider charges.
                  </label>
                </div>
                {!narrations.length ? (
                  <p className="audio-muted">
                    No narration blocks are linked from the approved script version.
                  </p>
                ) : (
                  <div className="audio-record-list">
                    {narrations.map((narration) => (
                      <article className="audio-record-row" key={narration.id}>
                        <span
                          className={`audio-job-indicator ${
                            narration.status === "approved"
                              ? "running"
                              : narration.status === "failed"
                                ? "failed"
                                : ""
                          }`}
                        />
                        <div className="audio-record-main">
                          <strong>
                            Chapter {narration.chapter_number} · block {narration.block_number}
                          </strong>
                          <small>{narration.text}</small>
                          <small>
                            {formatSeconds(narration.duration_seconds)} ·{" "}
                            {narration.generation_metadata.engine
                              ? `engine ${String(narration.generation_metadata.engine)}`
                              : "not generated"}
                            {narration.last_error_code ? ` · ${narration.last_error_code}` : ""}
                          </small>
                        </div>
                        <AudioStatusBadge value={narration.status} />
                        <div className="audio-record-actions">
                          <button
                            className="audio-text-button"
                            disabled={busy}
                            onClick={() => void handlePrepareNarration(narration)}
                            type="button"
                          >
                            Prepare
                          </button>
                          <button
                            className="audio-text-button"
                            disabled={busy || !selectedVoiceProfileId || !confirmGenerationCost}
                            onClick={() => void handleGenerateNarration(narration)}
                            type="button"
                          >
                            {narration.generated_asset_id ? "Regenerate" : "Generate"}
                          </button>
                          {narration.generated_asset_id && narration.status !== "approved" ? (
                            <>
                              <button
                                className="audio-text-button"
                                disabled={busy}
                                onClick={() => void handleReviewNarration(narration, true)}
                                type="button"
                              >
                                Approve
                              </button>
                              <button
                                className="audio-text-button danger"
                                disabled={busy}
                                onClick={() => void handleReviewNarration(narration, false)}
                                type="button"
                              >
                                Reject
                              </button>
                            </>
                          ) : null}
                        </div>
                      </article>
                    ))}
                  </div>
                )}
                <div className="audio-scope-note">
                  <Mic size={13} />
                  <span>
                    Generation stays disabled until a voice profile is selected and the unknown-cost
                    confirmation is checked. Approval records human listening.
                  </span>
                </div>
              </section>

              <section className="audio-panel audio-pronunciation-panel">
                <div className="audio-panel-heading">
                  <div>
                    <span className="eyebrow">PRONUNCIATION</span>
                    <h2>Approved pronunciations</h2>
                  </div>
                  <CircleHelp size={19} />
                </div>
                <form className="audio-inline-form" onSubmit={(event) => void handleAddPronunciation(event)}>
                  <input
                    aria-label="Term"
                    maxLength={300}
                    onChange={(event) => setPronTerm(event.target.value)}
                    placeholder="Term or name"
                    value={pronTerm}
                  />
                  <input
                    aria-label="Spoken form"
                    maxLength={500}
                    onChange={(event) => setPronSpelling(event.target.value)}
                    placeholder="Spelled spoken form"
                    value={pronSpelling}
                  />
                  <button
                    className="audio-secondary-button"
                    disabled={busy || !pronTerm.trim() || !pronSpelling.trim()}
                    type="submit"
                  >
                    <Plus size={14} /> Add
                  </button>
                </form>
                {!pronunciations.length ? (
                  <p className="audio-muted">
                    No pronunciation entries yet. Suggestions from preparation are never guessed —
                    they require your confirmation here.
                  </p>
                ) : (
                  <div className="audio-record-list">
                    {pronunciations.map((item) => (
                      <article className="audio-record-row" key={item.id}>
                        <span className={`audio-job-indicator ${item.approved ? "running" : ""}`} />
                        <div className="audio-record-main">
                          <strong>{item.term}</strong>
                          <small>
                            {item.pronunciation}
                            {item.phonetic_spelling ? ` · ${item.phonetic_spelling}` : ""}
                            {item.ipa ? ` · ${item.ipa}` : ""}
                          </small>
                        </div>
                        <AudioStatusBadge value={item.approved ? "approved" : "pending"} />
                        <div className="audio-record-actions">
                          <button
                            className="audio-text-button"
                            disabled={busy}
                            onClick={() => void handleReviewPronunciation(item.id, !item.approved)}
                            type="button"
                          >
                            {item.approved ? "Unapprove" : "Approve"}
                          </button>
                        </div>
                      </article>
                    ))}
                  </div>
                )}
              </section>

              <section className="audio-panel audio-cues-panel">
                <div className="audio-panel-heading">
                  <div>
                    <span className="eyebrow">MUSIC & SFX</span>
                    <h2>Cue plan</h2>
                  </div>
                  <span className="audio-count-pill">{cues.length} cues</span>
                </div>
                <div className="audio-action-row">
                  <button
                    className="audio-secondary-button"
                    disabled={busy}
                    onClick={() => void handlePlanCues()}
                    type="button"
                  >
                    <Sparkles size={14} /> Plan cues from script
                  </button>
                  <label className="audio-check">
                    <input
                      checked={confirmCueCost}
                      onChange={(event) => setConfirmCueCost(event.target.checked)}
                      type="checkbox"
                    />
                    I understand cue generation may incur provider charges.
                  </label>
                </div>
                <form className="audio-tool-card" onSubmit={(event) => void handleCreateCue(event)}>
                  <h3>
                    <Volume2 size={15} /> New cue
                  </h3>
                  <div className="audio-form-grid">
                    <label className="audio-field">
                      <span>Cue type</span>
                      <select
                        onChange={(event) => setCueType(event.target.value as typeof cueType)}
                        value={cueType}
                      >
                        <option value="ambience">Ambience</option>
                        <option value="music">Music</option>
                        <option value="sound_effect">Sound effect</option>
                        <option value="transition">Transition</option>
                      </select>
                    </label>
                    <label className="audio-field">
                      <span>Start / duration (seconds)</span>
                      <div className="audio-inline-form">
                        <input
                          min={0}
                          onChange={(event) => setCueStart(event.target.value)}
                          type="number"
                          value={cueStart}
                        />
                        <input
                          min={0}
                          onChange={(event) => setCueDuration(event.target.value)}
                          type="number"
                          value={cueDuration}
                        />
                      </div>
                    </label>
                  </div>
                  <label className="audio-field">
                    <span>Description</span>
                    <input
                      maxLength={2000}
                      onChange={(event) => setCueDescription(event.target.value)}
                      value={cueDescription}
                      placeholder="Quiet source-room tone under the opening"
                    />
                  </label>
                  <label className="audio-field">
                    <span>Editorial prompt (required before generation)</span>
                    <textarea
                      maxLength={4000}
                      onChange={(event) => setCuePrompt(event.target.value)}
                      rows={2}
                      value={cuePrompt}
                      placeholder="Describe the sound without imitating any existing voice or track."
                    />
                  </label>
                  <button
                    className="audio-primary-button"
                    disabled={busy || !cueDescription.trim()}
                    type="submit"
                  >
                    Create draft cue
                  </button>
                </form>
                {!cues.length ? (
                  <p className="audio-muted">No cues yet. Plan cues or create one manually.</p>
                ) : (
                  <div className="audio-record-list">
                    {cues.map((cue) => (
                      <article className="audio-record-row" key={cue.id}>
                        <span
                          className={`audio-job-indicator ${
                            cue.status === "approved"
                              ? "running"
                              : cue.status === "failed"
                                ? "failed"
                                : ""
                          }`}
                        />
                        <div className="audio-record-main">
                          <strong>
                            {cue.cue_key} · {cue.cue_type.replaceAll("_", " ")}
                          </strong>
                          <small>{cue.description}</small>
                          <small>
                            {cue.start_seconds.toFixed(1)}s +{cue.duration_seconds.toFixed(1)}s ·{" "}
                            {cue.prompt ? "prompt ready" : "prompt missing"}
                            {cue.last_error_code ? ` · ${cue.last_error_code}` : ""}
                          </small>
                        </div>
                        <AudioStatusBadge value={cue.status} />
                        <div className="audio-record-actions">
                          <button
                            className="audio-text-button"
                            disabled={busy || !cue.prompt || !confirmCueCost}
                            onClick={() => void handleGenerateCue(cue.id)}
                            type="button"
                          >
                            Generate
                          </button>
                          {cue.generated_asset_id && cue.status !== "approved" ? (
                            <>
                              <button
                                className="audio-text-button"
                                disabled={busy}
                                onClick={() => void handleReviewCue(cue.id, true)}
                                type="button"
                              >
                                Approve
                              </button>
                              <button
                                className="audio-text-button danger"
                                disabled={busy}
                                onClick={() => void handleReviewCue(cue.id, false)}
                                type="button"
                              >
                                Reject
                              </button>
                            </>
                          ) : null}
                        </div>
                      </article>
                    ))}
                  </div>
                )}
              </section>

              <section className="audio-panel audio-rights-panel">
                <div className="audio-panel-heading">
                  <div>
                    <span className="eyebrow">RIGHTS</span>
                    <h2>Evidence-backed rights records</h2>
                  </div>
                  <ShieldCheck size={19} />
                </div>
                <form className="audio-tool-card" onSubmit={(event) => void handleCreateRights(event)}>
                  <h3>
                    <Plus size={15} /> New rights record
                  </h3>
                  <div className="audio-form-grid">
                    <label className="audio-field">
                      <span>Asset type</span>
                      <select
                        onChange={(event) => setRightsAssetType(event.target.value)}
                        value={rightsAssetType}
                      >
                        <option value="narration">Narration</option>
                        <option value="music">Music</option>
                        <option value="sound_effect">Sound effect</option>
                        <option value="ambience">Ambience</option>
                        <option value="voice_profile">Voice profile</option>
                        <option value="programme_master">Programme master</option>
                      </select>
                    </label>
                    <label className="audio-field">
                      <span>Use type</span>
                      <select
                        onChange={(event) => setRightsUseType(event.target.value)}
                        value={rightsUseType}
                      >
                        <option value="documentary_master">Documentary master</option>
                        <option value="social_clip">Social clip</option>
                        <option value="trailer">Trailer</option>
                        <option value="internal_review">Internal review</option>
                      </select>
                    </label>
                  </div>
                  <div className="audio-form-grid">
                    <label className="audio-field">
                      <span>Rights holder</span>
                      <input
                        maxLength={255}
                        onChange={(event) => setRightsHolder(event.target.value)}
                        value={rightsHolder}
                      />
                    </label>
                    <label className="audio-field">
                      <span>Licence name</span>
                      <input
                        maxLength={255}
                        onChange={(event) => setLicenseName(event.target.value)}
                        value={licenseName}
                      />
                    </label>
                  </div>
                  <label className="audio-field">
                    <span>Evidence reference (document, URL, or archive locator)</span>
                    <input
                      maxLength={1000}
                      onChange={(event) => setEvidenceReference(event.target.value)}
                      value={evidenceReference}
                    />
                  </label>
                  <label className="audio-check">
                    <input
                      checked={commercialUse}
                      onChange={(event) => setCommercialUse(event.target.checked)}
                      type="checkbox"
                    />
                    Commercial use is explicitly permitted under this evidence.
                  </label>
                  <label className="audio-field">
                    <span>Verification notes</span>
                    <textarea
                      maxLength={2000}
                      onChange={(event) => setRightsNotes(event.target.value)}
                      rows={2}
                      value={rightsNotes}
                    />
                  </label>
                  <button
                    className="audio-primary-button"
                    disabled={
                      busy || !rightsHolder.trim() || !licenseName.trim() || !evidenceReference.trim()
                    }
                    type="submit"
                  >
                    Add rights record
                  </button>
                </form>
                {!rightsRecords.length ? (
                  <p className="audio-muted">
                    No rights records. Commercial approval is blocked without evidence-backed
                    rights.
                  </p>
                ) : (
                  <div className="audio-record-list">
                    {rightsRecords.map((record) => (
                      <article className="audio-record-row" key={record.id}>
                        <span
                          className={`audio-job-indicator ${
                            record.status === "approved" ? "running" : ""
                          }`}
                        />
                        <div className="audio-record-main">
                          <strong>
                            {record.asset_type} · {record.use_type}
                          </strong>
                          <small>
                            {record.rights_holder} · {record.license_name}
                          </small>
                          <small>
                            Evidence: {record.evidence_reference}
                            {record.source_url ? ` · ${record.source_url}` : ""}
                          </small>
                        </div>
                        <AudioStatusBadge value={record.status} />
                        <div className="audio-record-actions">
                          {record.status !== "approved" ? (
                            <>
                              <button
                                className="audio-text-button"
                                disabled={busy}
                                onClick={() => void handleReviewRights(record.id, true)}
                                type="button"
                              >
                                Approve
                              </button>
                              <button
                                className="audio-text-button danger"
                                disabled={busy}
                                onClick={() => void handleReviewRights(record.id, false)}
                                type="button"
                              >
                                Reject
                              </button>
                            </>
                          ) : null}
                        </div>
                      </article>
                    ))}
                  </div>
                )}
              </section>

              <section className="audio-panel audio-timeline-panel">
                <div className="audio-panel-heading">
                  <div>
                    <span className="eyebrow">TIMELINE</span>
                    <h2>Editable arrangement</h2>
                  </div>
                  <span className="audio-count-pill">{timeline.length} entries</span>
                </div>
                {!timeline.length ? (
                  <p className="audio-muted">
                    The timeline fills as narrations and cues are approved. A mix needs at least one
                    active narration entry.
                  </p>
                ) : (
                  <div className="audio-record-list">
                    {timeline.map((entry) => (
                      <article className="audio-record-row" key={entry.id}>
                        <span
                          className={`audio-job-indicator ${entry.status === "active" ? "running" : ""}`}
                        />
                        <div className="audio-record-main">
                          <strong>{entry.track_type.replaceAll("_", " ")}</strong>
                          <small>
                            {entry.start_seconds.toFixed(1)}s –{" "}
                            {entry.end_seconds === null ? "open" : `${entry.end_seconds.toFixed(1)}s`}{" "}
                            · gain {entry.gain_db.toFixed(1)} dB · pan {entry.pan.toFixed(2)}
                          </small>
                        </div>
                        <AudioStatusBadge value={entry.status} />
                      </article>
                    ))}
                  </div>
                )}
                {stems.length ? (
                  <details>
                    <summary>{stems.length} unmastered stem(s) from the last mix</summary>
                    <pre>
                      {JSON.stringify(
                        stems.map((stem) => ({
                          label: stem.label,
                          track_type: stem.track_type,
                          format: stem.format,
                          sample_rate: stem.sample_rate,
                          bit_depth: stem.bit_depth,
                          editable: stem.editable,
                        })),
                        null,
                        2,
                      )}
                    </pre>
                  </details>
                ) : null}
              </section>

              <section className="audio-panel audio-mix-panel">
                <div className="audio-panel-heading">
                  <div>
                    <span className="eyebrow">MASTERING</span>
                    <h2>Mix settings & queue</h2>
                  </div>
                  <SlidersHorizontal size={19} />
                </div>
                {mixDraft ? (
                  <form className="audio-tool-card" onSubmit={(event) => void handleSaveMixSettings(event)}>
                    <div className="audio-form-grid">
                      <label className="audio-field">
                        <span>Sample rate</span>
                        <select
                          onChange={(event) =>
                            setMixDraft({
                              ...mixDraft,
                              sample_rate: Number(event.target.value) as MixDraft["sample_rate"],
                            })
                          }
                          value={mixDraft.sample_rate}
                        >
                          <option value={44100}>44.1 kHz</option>
                          <option value={48000}>48 kHz</option>
                          <option value={96000}>96 kHz</option>
                        </select>
                      </label>
                      <label className="audio-field">
                        <span>Bit depth</span>
                        <select
                          onChange={(event) =>
                            setMixDraft({
                              ...mixDraft,
                              bit_depth: Number(event.target.value) as MixDraft["bit_depth"],
                            })
                          }
                          value={mixDraft.bit_depth}
                        >
                          <option value={16}>16-bit</option>
                          <option value={24}>24-bit</option>
                        </select>
                      </label>
                    </div>
                    <div className="audio-form-grid">
                      <label className="audio-field">
                        <span>Target loudness (LUFS)</span>
                        <input
                          max={-5}
                          min={-36}
                          onChange={(event) =>
                            setMixDraft({ ...mixDraft, target_loudness_lufs: Number(event.target.value) })
                          }
                          step={0.5}
                          type="number"
                          value={mixDraft.target_loudness_lufs}
                        />
                      </label>
                      <label className="audio-field">
                        <span>True peak (dBTP)</span>
                        <input
                          max={0}
                          min={-9}
                          onChange={(event) =>
                            setMixDraft({ ...mixDraft, true_peak_dbtp: Number(event.target.value) })
                          }
                          step={0.1}
                          type="number"
                          value={mixDraft.true_peak_dbtp}
                        />
                      </label>
                    </div>
                    <div className="audio-form-grid">
                      <label className="audio-field">
                        <span>Loudness range (LU)</span>
                        <input
                          max={20}
                          min={1}
                          onChange={(event) =>
                            setMixDraft({ ...mixDraft, loudness_range_lu: Number(event.target.value) })
                          }
                          step={1}
                          type="number"
                          value={mixDraft.loudness_range_lu}
                        />
                      </label>
                      <label className="audio-field">
                        <span>MP3 preview bitrate</span>
                        <select
                          onChange={(event) =>
                            setMixDraft({
                              ...mixDraft,
                              mp3_bitrate: event.target.value as MixDraft["mp3_bitrate"],
                            })
                          }
                          value={mixDraft.mp3_bitrate}
                        >
                          <option value="96k">96 kbps</option>
                          <option value="128k">128 kbps</option>
                          <option value="192k">192 kbps</option>
                          <option value="256k">256 kbps</option>
                          <option value="320k">320 kbps</option>
                        </select>
                      </label>
                    </div>
                    <div className="audio-action-row">
                      <button className="audio-secondary-button" disabled={busy} type="submit">
                        Save mix settings
                      </button>
                      <button
                        className="audio-primary-button"
                        disabled={busy || !timeline.length}
                        onClick={() => void handleRequestMix()}
                        type="button"
                      >
                        <Play size={14} /> Queue mix
                      </button>
                    </div>
                    <small className="audio-muted">
                      Two-pass EBU R128 loudness normalisation with sidechain ducking. The mix needs
                      an active timeline with narration.
                    </small>
                  </form>
                ) : (
                  <p className="audio-muted">Loading project settings…</p>
                )}
              </section>

              <section className="audio-panel audio-jobs-panel">
                <div className="audio-panel-heading">
                  <div>
                    <span className="eyebrow">WORKER</span>
                    <h2>Persistent jobs</h2>
                  </div>
                  <span className="audio-count-pill">{jobs.length} jobs</span>
                </div>
                {!jobs.length ? (
                  <p className="audio-muted">
                    No audio jobs queued. Auditions, narration, cues, and mixes appear here.
                    {audioStatus && !audioStatus.worker_enabled
                      ? " The audio worker is disabled in this environment."
                      : ""}
                  </p>
                ) : (
                  <div className="audio-record-list">
                    {jobs.map((job) => (
                      <article className="audio-record-row" key={job.id}>
                        <span
                          className={`audio-job-indicator ${
                            job.status === "completed"
                              ? "running"
                              : job.status === "failed"
                                ? "failed"
                                : ""
                          }`}
                        />
                        <div className="audio-record-main">
                          <strong>{job.job_type.replaceAll("_", " ")}</strong>
                          <small>
                            {job.id.slice(0, 12)} · attempt {job.attempts}/{job.max_attempts} ·{" "}
                            {job.error_message ?? job.error_code ?? "no error"}
                          </small>
                        </div>
                        <AudioStatusBadge value={job.status} />
                        <div className="audio-record-actions">
                          {isActiveJob(job.status) ? (
                            <button
                              className="audio-text-button danger"
                              disabled={busy || job.cancel_requested}
                              onClick={() => void handleCancelJob(job)}
                              type="button"
                            >
                              {job.cancel_requested ? "Cancelling…" : "Cancel"}
                            </button>
                          ) : null}
                        </div>
                      </article>
                    ))}
                  </div>
                )}
              </section>

              <section className="audio-panel audio-final-panel">
                <div>
                  <span className="eyebrow">FINAL HUMAN REVIEW</span>
                  <h2>Programme master approval</h2>
                </div>
                <div className="audio-review-summary">
                  <AudioStatusBadge value={project.status} />
                  <span>
                    Master asset: {project.master_asset_id ? "generated" : "not generated yet"}
                  </span>
                  <span>
                    Latest automated review:{" "}
                    {latestReview ? `${displayStatus(latestReview.status)} (${latestReview.review_type})` : "none"}
                  </span>
                </div>
                <div className="audio-review-checks">
                  {masterCheckKeys.map((key) => (
                    <label className="audio-check" key={key}>
                      <input
                        checked={Boolean(masterChecks[key])}
                        onChange={(event) =>
                          setMasterChecks((current) => ({ ...current, [key]: event.target.checked }))
                        }
                        type="checkbox"
                      />
                      {masterCheckLabels[key]}
                    </label>
                  ))}
                </div>
                <label className="audio-field">
                  <span>Listening and rights review note (required)</span>
                  <textarea
                    maxLength={2000}
                    onChange={(event) => setMasterNote(event.target.value)}
                    rows={3}
                    value={masterNote}
                    placeholder="Describe what you listened to, what you checked, and any residual uncertainty."
                  />
                </label>
                <div className="audio-action-row">
                  <button
                    className="audio-primary-button"
                    disabled={busy || !allMasterChecks || !masterNote.trim()}
                    onClick={() => void handleMasterReview(true)}
                    type="button"
                  >
                    <Check size={15} /> Approve master
                  </button>
                  <button
                    className="audio-secondary-button"
                    disabled={busy || !masterNote.trim()}
                    onClick={() => void handleMasterReview(false)}
                    type="button"
                  >
                    <AlertTriangle size={15} /> Request corrections
                  </button>
                </div>
                <div className="audio-scope-note">
                  <AudioLines size={13} />
                  <span>
                    Approval requires every check plus a documented note, a completed master, and
                    licensed or public-domain master rights. Automated loudness and PCM checks never
                    replace listening.
                  </span>
                </div>
              </section>

              {snapshot?.phase_integration &&
              Object.keys(snapshot.phase_integration).length ? (
                <section className="audio-panel audio-integration-panel">
                  <div className="audio-panel-heading">
                    <div>
                      <span className="eyebrow">PHASE INTEGRATION</span>
                      <h2>Upstream linkage</h2>
                    </div>
                  </div>
                  <details>
                    <summary>Phase 4 / Phase 5 linkage snapshot</summary>
                    <pre>{JSON.stringify(snapshot.phase_integration, null, 2)}</pre>
                  </details>
                </section>
              ) : null}
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
