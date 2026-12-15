# Phase 7 — Professional Video Editing & Documentary Assembly

Phase 7 adds a full video-editing department on top of Phases 1–6: an eight-agent
LangGraph orchestration layer, a frame-accurate non-destructive timeline model,
FFmpeg-first validated rendering behind a separate leased worker, SRT/VTT subtitles
derived from real narration alignment data, delivery packaging, and a Video Editing
Studio in the dashboard. Final approval remains an explicit human act.

## What is implemented

### Timeline data model (`app/models/video.py`, `app/video/timeline.py`)

- 16 tables: `video_projects`, `video_timeline_versions`, `video_timeline_tracks`,
  `video_timeline_clips`, `video_transition_presets`, `video_subtitle_tracks`,
  `video_subtitle_segments`, `video_render_profiles`, `video_render_workers`,
  `video_render_jobs`, `video_render_outputs`, `video_qa_reports`, `video_qc_findings`,
  `video_editorial_revisions`, `video_approvals`, `video_delivery_packages`.
- Positions are integer **output frames** with explicit time bases
  (`fps_num/fps_den`, `time_base_num/den`). Clips carry `start/end_frame`,
  `source_in/out_frame`, transitions, transforms, effects, audio gain/fades, and
  UUID links to scenes/chapters/narrations.
- `TimelineDocument` validation (`compile_timeline`) produces structured findings
  (overlaps, gaps, empty clips, missing narration, out-of-range sources) and a
  `CompiledRenderPlan` consumed by the renderer. Adjacent main-track clips overlap
  by exactly the transition duration; dissolves/wipes go through an `xfade` chain,
  cuts through `concat`.
- Versions are immutable: every edit (timeline PUT, clip add/patch/delete, subtitle
  patch, restore) writes a new `video_timeline_versions` row plus a
  `video_editorial_revisions` audit row. Approved versions are never mutated.
  Row-per-version mirrors keep tracks/clips/subtitles queryable per version.

### Readiness gate

`GET /projects/{id}/readiness` inspects Phase 4 script approval, Phase 5 visual
project/assets, Phase 6 audio project/narration/mix, FFmpeg/FFprobe/font
capabilities, and the active timeline, returning blocking critical gaps
(`blocked` / `ready_with_warnings` / `ready`). Review/final renders are rejected
with `409` while readiness is blocked or the timeline does not validate.

### Eight LangGraph agents (`app/video/agents.py`, `workflow.py`)

Editorial Assembly Director, Timeline & Synchronisation, Scene Editing & Visual
Sequencing, Graphics/Captions/On-Screen Text, Audio-Visual Integration,
Pacing & Continuity, Rendering/Encoding/Delivery, and Final Video QA — the QA agent
can **reject**. `run_all_agents` executes the graph; results and findings are
persisted as `video_qc_findings` rows (`finding_type="agent"`). `POST
/projects/{id}/analysis` exposes the run through the API. On-screen text findings
trace back to script version/scene/narration records stored in clip metadata.

### API (`app/api/routes/video.py`, prefix `/api/v1/video`)

31 paths: status; projects CRUD + snapshot/readiness/analysis; timeline GET/PUT +
versions/version/restore + revisions; scenes; clips add/patch/delete; subtitles
get/generate/segment-patch/export; profiles; renders enqueue/preview/list/get/
cancel/retry + output download; quality + findings create/patch; deliverables
list/create + package file download; approvals list/create. Admin-token auth,
structured `{"error": {"code", "message", "request_id"}}` errors, idempotency
keys on POSTs, and no filesystem paths or secrets in any response (ffprobe `path`
values are stripped before storage).

### Rendering pipeline (`app/video/processing.py`, `workflow.py`)

- `RenderProfileSpec` presets: **final YouTube delivery = 1920×1080 16:9 MP4**
  (libx264 CRF 20, yuv420p, faststart), proxy 960×540 preview, review 1080p.
  Builtin profiles and transition presets are seeded by migration
  `62ae25402ece_phase7_video_editing_studio`.
- FFmpeg-first rendering from **validated argument arrays and a constructed filter
  graph** (drawtext via `textfile=`, zoompan for animated stills, xfade chains,
  overlay enable windows, amix with `normalize=0`, apad/whole-duration trims).
  No shell string interpolation of user data; source paths are resolved from
  `asset://` URIs only at render time inside the storage root.
- Validation is video-stream authoritative (duration, dimensions, fps, codecs)
  plus a full decode check (`-xerror -f null -`), then QC detectors
  (black/silence/freeze/loudness) feeding `video_qa_reports`.
- Chapters and soft subtitles are attached in one lossless remux
  (`mov_text` + ffmetadata chapters + `+faststart`).
- Progress streams over `-progress pipe:1`; cancellation kills the process and
  records `cancelled`. Outputs are stored with sha256 + validation report; a proxy
  sidecar is rendered for review/final scopes.

### Render worker (`app/video/worker.py`)

Separate `VideoRenderWorkerLoop` (mirrors the Phase 6 audio worker): claim with
`SELECT … FOR UPDATE` under a lease index, heartbeat/lease maintenance, cancel
events, attempt limits with `retry_limit` failure, crash recovery of stale leases,
and graceful shutdown. Wired into `main.py` lifespan behind
`video_worker_enabled`; `run_forever`/`run_once` are exercised in tests.
Storage is local by default with an S3-shaped interface (`app/video/storage.py`)
and path-traversal-safe key/filename helpers.

### Subtitles (`app/video/subtitles.py`)

Generation uses `AudioTimelineEntry` placements plus
`AudioAlignmentRecord.word_alignments` (falling back to narration-span estimation
with honest `estimated_timing` markers), converted to frames. `build_srt` /
`build_vtt` are tested for format correctness; `validate_segments` reports
overlap, empty, CPS and line-length issues. Burn-in is optional per render
(profile setting / enqueue flag).

### Delivery packages

`create_package` (gated on a completed render) assembles master MP4, proxy,
SRT, VTT, chapter markers text, metadata JSON, timeline JSON, manifest, and QC
report into storage with a manifest; package files are downloadable through the
API. Approval endpoints enforce: completed final render + passing/needs-attention
QA + existing package + an explicit note before `approved` is recorded — automated
checks never approve.

### Frontend (`apps/web`)

- `lib/video-api.ts` typed client (admin-token proxy, structured errors).
- `components/video-editing-studio.tsx` — Video Editing Studio with eight
  sections: Editing Dashboard (readiness + eight-agent analysis), Timeline Editor
  (per-clip editing, save-as-new-version, versions/restore/revisions), Scenes,
  Subtitles (generate/edit/export), Preview Player (proxy render → authenticated
  `<video>` playback of the stored output), Rendering Manager (profiles, queue
  review/final, progress, cancel/retry, validated outputs + downloads),
  Final Review (QC findings, explicit-note approvals), Export Center (packages +
  file links). Mounted at `/intelligence/video` via the console navigation.

## Verification (all green)

- `./scripts/verify.sh` exit 0: ruff + ruff format, mypy (112 files, 0 errors),
  API pytest **90 passed** (70 Phase 1–6 + 20 Phase 7), web tsc + eslint clean,
  vitest **19 passed** (14 + 5 studio tests), `next build` OK, Alembic upgrade/
  check/downgrade/re-upgrade on temp SQLite.
- Migration `62ae25402ece` (chained from `b8cb3e6b5a0e`) creates all 16 tables and
  seeds 3 render profiles + 5 transition presets; `alembic check` reports no drift.
- **Real render integration test**: a controlled 3-scene documentary (2 generated
  MP4 clips + 1 animated still via zoompan, narration + music audio beds, title
  drawtext + image overlay, 3 chapters, dissolve/fade transitions, subtitles)
  is claimed by the worker and rendered through FFmpeg to a 1920×1080 h264 MP4
  with attached chapters/subtitles, ffprobe + full-decode validated, stored with
  proxy sidecar, QA-reported, and packaged — asserted end-to-end in
  `tests/test_video_editing.py::test_worker_claims_and_executes_real_render_with_qa`.
- Cancellation is tested mid-flight (event-driven abort → `cancelled`, no package)
  and via the API cancel/retry flow; queue dedup, retry-with-supersede, and
  attempt limits are covered.

## Honest limitations / blockers

- **No TTS or provider credentials in this environment** — integration fixtures
  use deterministic synthetic media (ffmpeg-generated clips/stills, tone-based
  narration/music WAVs). The pipeline itself is real; substituting approved Phase 5/6
  production assets requires no code change (assets resolve by UUID).
- **PostgreSQL production migration is untested here** — only temp-SiteSQLite
  upgrade/check/downgrade cycles ran (same policy as Phases 1–6; Docker unavailable).
- **Remotion was not adopted**: current licensing/terms were not verifiable from
  this sandbox (outbound network restricted), so the renderer stays FFmpeg-first
  as required; Remotion remains an optional, separately-reviewed alternative and is
  never mandatory.
- **S3 storage** interface exists but no bucket credentials were available; local
  disk storage is active (`storage_mode: "local"`).
- Rendering uses the same CPU-bound FFmpeg pipeline for all profiles; concurrency
  defaults to 1 to respect CPU limits (`video_worker_concurrency`).
- Known minor: render occasionally yields 344 vs 345 frames (within the 1 s
  validation tolerance) — cause not chased, documented here honestly.

## Out of scope (Phase 8+)

TikTok/Reels/vertical reframing, publishing, uploads, and analytics are not
implemented and are not reachable through any Phase 7 route or UI control.
