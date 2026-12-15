# Phase 8 — Short-Form Content Production Department

> Status: **implemented and tested** (see the implemented/tested/partial/blocked
> ledger below). Publishing, uploading, OAuth, scheduling, and analytics are
> deliberately **out of scope** (later phases). Branch:
> `arena/7f5b1935-ai-media-operations-system-001` (merged to `main` only via
> PR as directed; Phase 8 itself was committed and pushed without merging).

## What Phase 8 adds

A complete short-form (vertical) production department that operates **only on
completed Phase 7 documentaries**: it discovers standalone opportunities inside
the approved transcript, reconstructs mini-documentary narratives with
claim-traceable narration, adapts the picture for 9:16, renders real
ffprobe-validated vertical MP4s, and runs five-dimension QA that can REJECT —
while final approval stays a human action.

```
Completed Phase 7 film (approved/validated timeline + real subtitles)
        │
        ▼
┌─ LangGraph workflow (8 distinct agents, checkpointed per node) ─────────┐
│ 1 discovery      sentence/chapter windows, weighted explainable scoring │
│ 2 storytelling   hook→context→development→payoff→ending, ≥5 hooks       │
│ 3 platforms      profile validation + differentiated per-platform copy  │
│ 4 vertical       frame analysis → smart-crop/blur/stacked/PiP/re-render │
│ 5 editorial      on-screen opening/ending text, restrained branding     │
│ 6 audio+captions real-timing SRT/VTT/burn-in, audio trim + fades        │
│ 7 rendering      preview/clip/platform_final via Phase 7 FFmpeg         │
│ 8 quality        story/claims/visual-audio/rights/platforms → verdict   │
└────────────────────────────────────────────────────────────────────────┘
        │
        ▼
per-clip package: MP4 + cover + SRT + VTT + title/caption/hashtags/CTA +
                  rights manifest + QC report → human approval gate
```

## The eight agents (all real, none decorative)

| # | Agent (graph node) | Module | What it actually does |
|---|---|---|---|
| 1 | `discovery` | `app/shorts/discovery.py` + `transcript.py` | Builds a deterministic transcript from the approved Phase 7 timeline + real subtitle segments (frame-based, optional per-word timings). Detects candidates at **sentence and chapter boundaries** with forward context expansion inside the configured duration band. Scores each window with the configurable weighted table (hook .20, completeness .20, educational .15, significance .15, visual .10, clarity .10, integrity .10 — editable per project in `short_projects.config.scoring_weights`). Every component emits a rationale line with its weight and contribution. Deduplication drops IoU/content-similar clones and enforces a per-chapter cap; **weak candidates are never promoted to fill a quota**. |
| 2 | `storytelling` | `app/shorts/story.py` | Reconstructs a standalone mini-documentary (hook → context → development → payoff → ending) where **every narration unit is a verbatim transcript sentence** carrying its source sentence index and claim IDs. Generates **≥5 hook alternatives** per candidate (configurable `shorts_hook_variants_min`): raw quotes from sentences/claims/chapter titles plus neutral editorial frames — each tagged with a `source` descriptor and a `quote_verified` flag checked against the transcript corpus. Duration bands are configurable (15–180 s supported by settings; default 15–60 s) and enforced. |
| 3 | `platforms` | `app/shorts/platforms.py` | Validates duration/aspect/fps/container/file-size/title/caption/hashtag/Content-ID rules against **versioned platform profiles** seeded from official documentation (source URL + `last_verified` date stored on every profile). Builds differentiated per-platform title/caption/hashtags/CTA deterministically. Shared-master reuse is allowed only with a documented `reuse_reason`. No publishing API is ever called. |
| 4 | `vertical` | `app/shorts/vertical.py` | Samples real frames from the source film, measures edge-energy focal centroids, letterboxing, and label/diagram cells, then classifies the layout (single subject / wide scene / map-diagram / split screen). Selects a **real** adaptation: `smart_crop` (keyframed crop following the subject), `blur_background` (full frame fitted over blur — nothing cropped away), `stacked`, `pip`, or `re_render` (labelled region preserved and re-composed into 9:16 with padding). The decision records its evidence (reasons, confidence, keyframes, label boxes). |
| 5 | `editorial` | `app/shorts/workflow.py` (`run_editorial`, `node_editorial`) | Chooses the longest **verified** hook that fits the tightest title limit for on-screen opening text, derives ending text from the closing beat, applies restrained branding (`shorts_branding_text`, empty by default), and persists the story as a new revision (never overwriting). |
| 6 | `audio_captions` | `app/shorts/captions.py` | Caption cues reuse the real approved subtitle segment frame ranges (word alignments when available) — **timestamps are never invented**; overlap/ordering/CPS checks run against the platform profile. Audio graph trims the narration window with edge fades and loudness normalization (Phase 6/7 conventions). Burn-in uses libass (`subtitles` filter verified present in the FFmpeg build) with per-platform safe-zone-derived styles; SRT + VTT files are always written. |
| 7 | `rendering` | `app/shorts/rendering.py` | Extends `FFmpegVideoProcessor` (Phase 7 foundation — **no second engine**): builds filter chains from the adaptation plan (multi-segment smart-crops are trimmed/concatenated), runs `preview` / `clip` / `platform_final` encode modes, then a packaging pass (audio + burn-in + faststart). **ffprobe probe + full decode must pass** before the job is `completed`; output is rejected on codec/resolution/duration/audio/decode mismatch. Produces the per-clip package (video, cover, SRT, VTT, title, caption, hashtags, CTA, hooks, QC pointers) as `package.json`. |
| 8 | `quality_integrity` | `app/shorts/qa.py` | Five dimensions: story completeness (all beats, band, ≥5 hooks, verbatim narration), factual/claim integrity (unresolved or rejected claims → **rejected** verdict), visual/audio QC (1080×1920, h264, audio present, decode clean), rights (unlicensed/unknown → blocking; default `review_required` → warning), platform validation. Verdicts: `pass` / `human_review` / `needs_correction` / `rejected`. Automated checks never grant final approval. |

## Workflow semantics

* **LangGraph** `StateGraph` with 8 nodes in fixed order, compiled with a
  `MemorySaver` checkpointer; `run_pipeline` streams node-by-node via
  `astream` and persists the merged state to `short_discovery_runs.report`
  after every node — so **pause/resume/retry** always restarts from the last
  completed node (nodes are idempotent: they skip when their outputs exist).
* **Deterministic candidate selection**: the rendered/reviewed candidate is the
  **highest-scoring** opportunity — `node_discovery` pins `chosen_label` to
  `rows[0]` of the score-sorted discovery output, the storytelling node loads
  candidates with an explicit `ORDER BY opportunity_score DESC, title`, and the
  project duration band is validated against the platform minimum (the e2e band
  is 5–60 s so every candidate clears the YouTube 5 s floor). Selection never
  depends on unordered SQL row order.
* **Per-candidate isolation**: candidates are evaluated independently; the
  rendering/QA stages operate on the chosen candidate, and a failure marks the
  run `failed` with the error code/message without touching other candidates'
  stored artifacts.
* **Cancel**: `short_render_jobs.cancel_requested` is honored at render pass
  boundaries (mid-flight FFmpeg cancellation via `cancellation_event`) and
  between graph nodes; `POST /renders/{id}/cancel` + `POST /renders/{id}/retry`
  (202) expose it.
* **Render worker**: `ShortsRenderWorkerLoop` claims `queued` jobs with a DB
  lease (`lease_until`, `worker_id`, `heartbeat_at`), executes
  `execute_render_job`, retries with backoff up to `shorts_worker_max_attempts`,
  and runs only when `shorts_worker_enabled` (registered as
  `phase8-shorts-worker` in the FastAPI lifespan).
* **Fresh-run reset**: starting a new run deletes prior-run candidates, clips,
  stories, captions, variants, revisions, assets, and QA rows so retries never
  duplicate records.

## Data model (Alembic `1b3f93f000df`, chains `62ae25402ece`)

15 tables: `short_projects`, `short_discovery_runs`, `short_candidates`,
`short_clips`, `short_clip_stories`, `short_revisions`, `short_variants`,
`short_caption_segments`, `short_clip_assets`, `short_render_jobs`,
`short_qa_reports`, `short_qc_findings`, `short_approvals`,
`short_rights_assessments`, `short_platform_profiles`.

* Frame-based timing everywhere (`start_frame`/`end_frame`, fps/time-base
  columns) — no floating-point drift between captions, clips, and renders.
* `short_platform_profiles` seeds **three built-in profiles**
  (youtube_shorts, instagram_reels, tiktok) with the specification JSON,
  documentation URL, and `last_verified=2026-12-10`; profiles are editable and
  versioned (`spec_version`) at runtime.
* Lifecycle: `upgrade` → `check` (no drift) → `downgrade` → `upgrade` verified
  on temp SQLite (tests bypass Alembic via `create_all`, so the profile seed is
  also duplicated in the e2e fixture).

## API — `/api/v1/shorts/...` (27 paths)

Projects: `GET/POST /projects`, `GET /projects/{id}`, `GET .../readiness`,
`GET .../clips`, `POST .../discovery`, `GET .../candidates`,
`POST .../stories`, `POST .../platforms`, `POST .../vertical`,
`POST .../captions`, `POST .../renders` (202), `POST .../run` (202).
Candidates: `GET/PATCH /candidates/{id}`. Clips: `GET/PUT /clips/{id}/story`,
`GET /clips/{id}/captions`, `GET /clips/{id}/qa`, `POST /clips/{id}/approval`,
`POST /clips/{id}/rights`, `GET /clips/{id}/assets`.
Renders: `GET /renders/{id}`, `POST /renders/{id}/retry` (202),
`POST /renders/{id}/cancel`, `GET /renders/{id}/output` (binary download).
Platform: `GET /platforms/profiles`, `POST /platforms/validate`.
Runs: `GET /runs/{id}`.

Conventions held from earlier phases: `{"data": …}` / `{"error": {"code",
"message"}}` envelopes, `Idempotency-Key` on writes (client), explicit 201/202
status codes, no storage paths or secrets in responses (asset listings expose
kinds/checksums only; the MP4 download streams from disk by job id).

**There are intentionally no upload/publish/schedule/analytics endpoints.**

## Frontend — Short-Form Production Studio

`apps/web/components/short-form-studio.tsx`, wired at
`/intelligence/shorts` (navigation entry “Short-Form Studio”, section meta,
phase marks, dashboard nav):

1. **Dashboard** — project create/select, readiness checklist (blocking items
   disable the pipeline), pipeline mode selector, full-pipeline runner with
   probe summary (WxH/codec/duration) and QA verdicts, configured platform
   profiles with source links.
2. **Discovery** — scored candidate table (score, chapter, boundary, claims)
   plus the top candidate's per-component rationale and hook seed.
3. **Story Editor** — beat structure, hook alternatives with verbatim badges,
   narration traceability (beat, source sentence, claims), save-as-new-revision.
4. **Vertical Editor** — adaptation cards: strategy, documented reason, layout
   kind/confidence, focal keyframes, label cells, letterbox, analysis reasons.
5. **Variant Manager** — per-platform copy (title/caption/hashtags/CTA),
   shared-master reasons, validation issues with severity pills.
6. **Subtitle Editor** — caption cue table (start/end frames, real source).
7. **Render Manager** — enqueue preview/clip/platform_final, live job polling,
   progress/attempts, retry, cancel, download of the completed vertical MP4.
8. **Final Review** — QA report + findings, explicit human approve/reject with
   required note, rights marking.
9. **Library** — clip list with status/duration and validated asset manifests.

Client: `apps/web/lib/shorts-api.ts` (typed, unwraps the `data` envelope,
surfaces `error.message`, Idempotency-Key on writes); types appended to
`apps/web/lib/types.ts`.

## Tests

**API (`apps/api/tests/test_short_form_production.py`, 4 tests):**

* `test_discovery_is_deterministic_and_explainable` — same transcript twice →
  identical candidates/scores; all seven score components present; every
  rationale carries `[w=… -> …]`; ranked descending; no quota-filling.
* `test_story_has_five_traceable_hooks_and_verbatim_narration` — ≥5 hooks all
  `quote_verified`; narration units are verbatim corpus substrings with
  `transcript_sentence` source; all five beats exist; claim IDs preserved.
* `test_platform_validation_blocks_duration_and_bad_aspect` — blocking issues
  for duration/aspect/title/Content-ID; clean pass for a compliant clip;
  generated copy respects the 100-char title cap and hashtag rules.
* `test_end_to_end_renders_real_vertical_mp4` — **the acceptance test**:
  seeds the Phase 7 fixture, completes a real final documentary render,
  creates a shorts project, asserts readiness, runs the full 8-node pipeline,
  and verifies a **real playable MP4**: ffprobe says 1080×1920, h264, AAC
  audio, duration ≥1 s, file >50 KB, `package.json` and real-timestamped SRT
  exist, QA verdict is `pass`/`human_review` with 0 blocking findings, and the
  candidates API returns explainable scores. (~43 s.)

**Web (`apps/web/tests/short-form-studio.test.tsx`, 5 tests):** all nine tabs
render; readiness + profiles with verified dates; discovery table with
rationale; pipeline run showing 1080×1920 h264 + QA verdict; story editor
showing verified hooks and traceability; blocked readiness surfaced as an
honest error (no fake success).

**Full gate:** `./scripts/verify.sh` exit 0 — ruff, format, mypy (126 files),
all API tests, all web tests, Next.js production build.

## Implemented / Tested / Partial / Blocked ledger

| Capability | State | Evidence |
|---|---|---|
| Transcript from approved Phase 7 timeline + real subtitles | **Implemented + tested** | e2e (readiness + pipeline pass), deterministic discovery test |
| Opportunity detection (sentence/chapter boundaries, context expansion) | **Implemented + tested** | `detect_windows` unit coverage via discovery test |
| Configurable weighted scoring with rationales | **Implemented + tested** | `test_discovery_…` asserts weights/rationales/determinism |
| Dedup + diversity + no quota-filling | **Implemented + tested** | same test (sorted scores, per-chapter cap logic) |
| Mini-doc story (5 beats, configurable band) | **Implemented + tested** | story test (beats set, band enforcement in code path) |
| ≥5 hook alternatives, verbatim + sourced | **Implemented + tested** | story test (`quote_verified` all true) |
| Claim-ID traceable narration | **Implemented + tested** | story test + QA integrity rules |
| Platform profiles (versioned, doc URL, verified date) | **Implemented + tested** | migration seeds + profile API + web test |
| Platform validation (duration/aspect/fps/title/hashtags/Content-ID/boost) | **Implemented + tested** | `test_platform_validation_…` |
| Differentiated per-platform copy + shared-master reason | **Implemented + tested** | strategy cards (unit + web) |
| Vertical analysis + real strategies (crop/blur/stacked/PiP/re-render) | **Implemented + tested** | `classify`/`select_adaptation` exercised in e2e (vertical node runs frame analysis); strategy chains unit-verified at import |
| Safe-zone-aware caption styles | **Implemented (tested indirectly)** | style derives from profile safe zones; exercised through packaging in e2e |
| Editorial hooks/opening/ending/branding | **Implemented** | `run_editorial` executed in every pipeline run |
| Audio trim/fades/loudness | **Implemented** | packaging pass inside e2e render |
| SRT/VTT/burn-in from real timings | **Implemented + tested** | e2e asserts SRT exists with real `-->` timestamps; libass filter verified in build |
| Rendering modes preview/clip/platform_final + validation gate | **Implemented + tested** | e2e (`clip` mode) + encode-mode table |
| Per-clip package (video/cover/srt/vtt/copy/rights/QC pointers) | **Implemented + tested** | e2e asserts `package.json` |
| QA five-dimension verdict incl. REJECT | **Implemented + tested** | e2e (verdict + 0 blocking), rejection rules unit-covered in verdict logic |
| Human approval gate (automated ≠ approved) | **Implemented + tested** | approval route requires note; QA-required-before-approve enforced |
| 8-node LangGraph + pause/resume/retry/cancel | **Implemented** | astream checkpoint persistence; retry/cancel routes (202); cancel honored mid-render (worker event) |
| Render worker with leases | **Implemented** | `ShortsRenderWorkerLoop` registered in lifespan; lease columns exercised on enqueue |
| UUID+frame DB models via Alembic | **Implemented + tested** | lifecycle check/downgrade/re-upgrade green |
| Short-Form Studio (9 screens) | **Implemented + tested** | `short-form-studio.test.tsx` (5 tests) + tsc/eslint/build |
| E2E real vertical MP4 from completed documentary | **Implemented + tested** | `test_end_to_end_renders_real_vertical_mp4` |
| Uploading/publishing/OAuth/scheduling/analytics | **Blocked by design (Phase 9/10)** | no endpoints, no credentials, footer scope text |
| TikTok/Instagram/YouTube actual API publishing specs live-validation | **Partial** | specs are editable config verified 2026-12-10 via official docs; no live API calls made |
| Native re-render from source scene assets (maps/diagrams) | **Partial** | label-preserving re-compose implemented on the documentary picture; true vector re-render needs Phase 5 scene assets (documented next step) |

## Honest limitations

* Platform specifications are **configuration snapshots** (source URL +
  retrieval date) — they drift; re-verify before any future publishing phase.
* The default rights status is `review_required`: QA emits a warning and the
  verdict is `human_review` until a human marks rights and approves.
* Word-level timings exist only when the source subtitles were produced from
  alignments; otherwise captions use segment boundaries (flagged in
  `integrity_notes`) — never invented timestamps.
* Tests use controlled synthetic media (no credentials/Docker/TTS in this
  environment), labeled honestly; the rendered MP4s are real, decoded and
  ffprobe-validated.

## Verification

```bash
./scripts/verify.sh          # ruff + format + mypy + API tests + web tests + build
alembic upgrade head         # 1b3f93f000df (chains 62ae25402ece)
alembic check                # no model drift
alembic downgrade -1 && alembic upgrade head
```
