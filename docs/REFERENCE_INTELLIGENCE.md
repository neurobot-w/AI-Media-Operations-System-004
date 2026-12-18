# Reference Intelligence and Production Direction

The reference engine studies a professionally produced documentary and turns what it
measures into a **style profile**. An approved profile then directs how our own films are
made: pacing, grade, motion graphics, transitions, captions and the audio targets. Every
render is checked against the profile.

The reference is studied only. No footage, voice or music from a reference ever reaches a
render, and the engine never downloads from YouTube or any other site. A reference comes in
as a file someone uploads with the right to analyse it.

## Pipeline

1. **Upload.** The file streams to `.data/reference/videos/` with its SHA-256 and an
   ffprobe record (duration, size, codecs, frame rate, audio layout). An optional online
   URL and URL offset are stored as a note. `&t=16s` is a playback start, not a timebase
   shift. All timestamps use the local file's presentation timestamps (PTS). The manifest
   records the mapping: `online_time = local_time + 0.0`.
2. **Analyse.** The analysis is a durable job: queued, leased, heartbeated, cancellable,
   retryable, and recovered after a crash. The worker runs **inside the API process**
   (`REFERENCE_WORKER_ENABLED`, on by default outside tests), because the API service owns the
   volume the uploads are stored on. `python -m app.reference.worker` still works as a separate
   process when it can reach the same files (same volume, or `REFERENCE_S3_*` object storage). The job decodes **every native frame** in the
   interval at its real PTS. For a 30 fps source that is about 33.3 ms apart, or about
   9,000 frames for 5 minutes. Measurements per frame:
   - luma, contrast, saturation and a monochrome flag;
   - edge density and the subject centroid;
   - a perceptual hash and a histogram;
   - the caption-band and label-band text masks;
   - motion between frames.
3. **Structure.** Hard cuts, dissolves and flashes come from the hash and histogram
   distance with a two-frame lookback. These build:
   - shots and scenes, with duration, ground, framing, detail, camera and caption share;
   - on-screen text segments, read with Tesseract when it is installed and labelled
     `unreadable` when it is not readable;
   - a transcript (faster-whisper when installed; otherwise reported as not run);
   - audio events: silences, onsets, loudness, and speech and music shares;
   - AV synchronisation: effects on cuts, and the text-to-speech lag.
4. **Profile.** The analysis is aggregated into `documentary_style_profile.yaml` and a
   readable `reference_style_bible.md`. Every setting carries its provenance:
   - `observed`: measured;
   - `inferred`: derived from a measurement;
   - `default`: house value, because nothing was measured;
   - `edited`: changed by a person.

## Artifacts per analysis

| File | Contents |
| --- | --- |
| `reference_manifest.json` | source, probe, interval, timebase and URL mapping, frame accounting, analyser version, limitations |
| `frame_observations.jsonl` | one row per decoded frame (PTS, features, shot id) |
| `shots.csv` / `shots.json` | shots with start/end frame and time, transition in, ground, framing, camera |
| `transitions.json` | every cut, dissolve and flash with its strength |
| `screen_text.jsonl` | text events: time, box, position, category, OCR text and confidence or `unreadable` |
| `transcript_words.json` | word timings, or the reason no transcript was made |
| `audio_events.jsonl` | silences, onsets and loudness windows |
| `av_synchronization.json` | the share of cuts with sound on them, and the text-to-speech offsets |
| `documentary_style_profile.yaml` | the profile with provenance |
| `reference_style_bible.md` | the profile in plain words |
| `contact_sheets/*.jpg`, `timeline.png` | one tile per shot; a timeline lane for shots, captions, speech, music and sfx |

## How a profile drives production

Only an **approved** profile drives production. Edits create a new draft version, and
approval, the default, and per-project assignment are explicit. A project resolves its
profile in this order:
1. its own assignment, with JSON overrides;
2. the default approved profile;
3. the unchanged house look.

- **Storyboard and pacing** (`app/visual/origins.py` `plan_beats`): beat length comes
  from the profile's min, target and max. A year becomes a split-flap date card. Distant
  places become a turning 3D globe with great-circle routes. Pictures get callout leader
  lines. The chapter card treatment and the transition mix follow the profile.
- **Grade and look** (`app/visual/look.py`, `app/visual/motion.py`): saturation (0 means
  monochrome), contrast, grain, vignette, light-ground scenes for maps and globes, still
  versus moving camera, and the corner tag.
- **Captions** (`app/reference/captions.py`): burn-in, vertical position, size, weight,
  box style, and words per caption. The final SRT is re-chunked and styled through
  FFmpeg's `subtitles` filter.
- **Audio** (`app/visual/autopilot.py`): narration pace (words per minute) comes from the
  profile. The production mixer keeps its existing -14 LUFS master. The profile's loudness
  and true-peak targets are used by the demo master and recorded for QC.
- **QC** (`app/reference/qc.py`, hooked into `app/video/qa.py`): the render is analysed
  with the same engine and compared on measured quantities:
  - colour treatment and the light/dark balance;
  - median shot length and shots per minute;
  - caption position and presence;
  - cut share and subject framing.

  A dimension under 50 adds a `style_profile_drift` warning. It never blocks a render.

## API (`/api/v1/reference`, admin-protected)

- **Videos.** `POST /videos` takes the raw body plus these headers: `X-Reference-Filename`,
  `-Title`, `-Source-Url` and `-Url-Offset`. `GET /videos` lists them.
- **Analyses.**
  - `POST /videos/{id}/analyses` with `{start_seconds, end_seconds, ocr, transcript}`;
  - `GET /analyses` and `GET /analyses/{id}`;
  - `POST /analyses/{id}/cancel` and `POST /analyses/{id}/retry`.
- **Results.**
  - `GET /analyses/{id}/artifacts` and `GET /analyses/{id}/files/{name}`;
  - `GET /analyses/{id}/shots`;
  - `GET /analyses/{id}/frames?offset&limit` and `GET /analyses/{id}/text`;
  - `GET /analyses/{id}/audio`.
- **Profiles.**
  - `GET /profiles`, `POST /profiles` (import) and `POST /profiles/bundled`;
  - `GET /profiles/{id}` and `POST /profiles/{id}/revisions`;
  - `POST /profiles/{id}/approve`;
  - `POST /profiles/{id}/default` and `DELETE /profiles/default`;
  - `GET /profiles/compare?a&b`.
- **Projects.** `GET` and `PUT /projects/{visual_project_id}/profile`.

The dashboard's **Reference Studio** (Intelligence, then Reference Studio) covers the
whole flow:
- upload and analyse;
- live job progress, with cancel and retry;
- the shot table, text events, artifact links, timeline and contact sheets;
- approving profiles and setting the default;
- comparing profiles and assigning one to a project.

## The @Originsdocus reference run

The bundled profile (`app/reference/data/originsdocus-reference.yaml`) and the artifacts in
`docs/reference/originsdocus-0-300/` come from the four contact sheets supplied for
00:00 to 05:00 of `JDf0nW49_44`: 300 frames at 1 fps. The MP4 itself was not available on
this machine, because YouTube's bot check blocks downloads and the engine does not get
around it. What the sheets support:

- **Grade:** 100% monochrome shots, mostly dark ground, and paper-white map and globe
  scenes about 14% of the time.
- **Editing:** 52 shots in 5 minutes, about 10.4 per minute. The median shot is 5 s,
  measured to 1 s resolution.
- **Captions:** burned in at about 90% of frame height, small, regular weight, no box.
  OCR cannot read the 3-pixel sheet text, so max words per caption (4) is `inferred`.
- **Graphics:** callouts, chapter cards and corner tags.

What they do not support, and what the profile therefore leaves as house defaults:
native-frame transitions, camera motion, and all audio (narration pace, music, effects,
loudness). Uploading the MP4 in the Reference Studio replaces these defaults with
measurements.

## Demonstration render

`apps/api/scripts/render_reference_demo.py` makes a 72-second, four-chapter film on a
different subject (Krakatoa, 1883) with the bundled profile. It uses:
- built-in Pocket TTS narration, local with no key;
- Wikimedia Commons pictures under public domain or CC licences, with credits in
  `demo_report.json`;
- the Origins renderer driven by the profile;
- a synthesised sound bed with effects on the renderer's cues;
- profile captions and a -14 LUFS master.

It ends with the style QC report. Run it with:

    cd apps/api && ORIGINS_RENDER_HEIGHT=720 python scripts/render_reference_demo.py

## Limitations

- Camera motion is estimated from global frame motion. It is not tracked, and it is
  unobservable at 1 fps.
- Music and speech shares are spectral heuristics, not source separation. Overlapping
  music under speech is approximate.
- OCR needs Tesseract (installed in the API image) and readable text. Small or stylised
  text is reported `unreadable`, never guessed.
- The transcript needs faster-whisper, which is optional. Without it, words are not
  transcribed and the manifest says so.
- 3D is rendered in Python: an orthographic globe and split-flap tiles. There is no Blender
  scene pipeline.
- Style QC compares measured statistics. It does not judge storytelling, and it does not
  match frames or shot sequences.

## Per-video creative direction

The profile fixes the grammar every video shares (grade, pacing, captions, transitions).
`app/visual/direction.py` gives each video its own brief on top of it, stored on the visual
project as `config.creative_brief`:

- **motif** scored from the script (human, cartographic, cosmic, industrial, technical, archive);
- **accent** colour, the one colour kept through the black-and-white grade;
- **signature graphics** that lead: 2D crowds of people, 3D terrain fly-overs, 3D figure towers
  (`app/visual/scenery.py`), plus globes, date cards and documents;
- **picture treatment** rotation (parallax, dealt prints, callouts) and the **AI illustration style**.

A new brief reads the last three projects' briefs and moves away from their accent and lead
graphic, so consecutive videos never look the same. Autopilot gathers up to three archive
pictures per scene and adds one illustration in the brief's style.

Thumbnails use one or two words in three looks: split white and red words, a grainy
black-and-white picture with a hand-drawn red circle and worn red type, and one huge 3D word with
a falling red line and a cut-out subject. They are built from the scene films and pictures, which
carry no burned captions.

## Archive film and the picture check

**Film.** For every scene without its own film, the visual autopilot searches three
keyless archives side by side (at most 75 s in total, three at a time):

- NASA Image and Video Library (public domain, `~small.mp4` renditions);
- Internet Archive films marked CC0 or Public Domain Mark by their uploader;
- Wikimedia Commons video (public domain, CC0, CC BY, CC BY-SA only);
- Pixabay stock film (Pixabay Content License), only when `PIXABAY_API_KEY` is set.

Pictures come from Wikimedia Commons, Smithsonian, NASA and Openverse first; with
`PIXABAY_API_KEY` set, Pixabay photos fill the gaps last. Pixabay searches are cached
for 24 hours and pictures are downloaded, never hotlinked, as Pixabay's API rules ask.
Pixabay assets are recorded as `provider_terms_reviewed` with the licence name and page.

Each candidate's poster frame is judged against the scene's sentences. The best match
becomes a `footage` beat on the sentence it shows (never on a quoted sentence, which
keeps its document). The visual worker cuts only the needed seconds with FFmpeg range
requests while rendering, grades them to the house duotone and pins an "archive
footage" tag with title, creator and licence. The licence is stored as a
`VisualAssetSource` row on the scene film. If a clip cannot be fetched at render time,
the beat reads its label as a statement instead; the render never fails for it.

**Picture check.** `app/visual/relevance.py` runs CLIP (`openai/clip-vit-base-patch32`,
public weights, CPU, no key) locally. A picture's score is its similarity to the
sentence minus its similarity to the neutral prompt "a photo"; it must reach +0.03.
For each search the autopilot downloads up to four pictures, keeps the best-scoring
one that passes, places it on the sentence it fits, and records the verdict in the
asset metadata (`relevance`). The run notes say how many pictures were turned down.

Limits: CLIP judges what a picture looks like, not whether it is the right date, place
or person; a 2023 Icelandic eruption passes for "the volcano erupted". It is a filter
against unrelated pictures, not a fact check. The model (about 600 MB) is kept on the
container's own disk (`/tmp/neuro-models`), not the asset volume, and downloads again
after a deploy. Set `VISUAL_CLIP_CHECK=false` to fall back to the
archive record's words (at least a quarter of the sentence's content words).

## Audio "failed" after auto-approval (fixed)

Production logs showed `AudioWorkflowError` at the final mix: the master WAV
(48 kHz, 24-bit stereo) passed the 100 MB provider-download cap after about 5.8
minutes and was rejected, and nothing retried it. Mixes are now capped by the longest
allowed programme instead. Failed autopilot mixes retry up to twice, including once
when the audio worker starts, so projects that failed before the fix re-mix after
deploy. Pocket TTS now loads its model once per process instead of per narration job,
which had pushed the API container to an out-of-memory kill.

### Second cause: the storage volume filled up

After the cap fix, the mix still failed with `[Errno 28] No space left on device`. A mix
saves a master and one stem per track as PCM (about 17 MB a minute each), and each file
was kept as soon as it was written, so every failed mix left its stems behind. Seven
failures took the 5 GB volume to 4.3 GB.

- A failed mix now deletes what it saved (`app/audio/reclaim.py`).
- At start-up, and before any mix that would not fit, outputs of failed mixes and stems
  of mixes a newer one replaced are removed. A project's current master, and older
  masters, are never removed.
- A mix checks the free space first and fails with a plain message if it cannot fit.
- A mix that failed for space is retried at start-up (at most three times), after the
  clean-up.
- Audio Studio shows "The final audio mix failed" with the reason and a "Mix again"
  button instead of "Mixing the final audio now".

A 14-minute video needs about 1 GB per mix, so a 5 GB volume holds only a few projects.

## Why references sat at "QUEUED — 0%" (fixed)

Nothing in the deployment ever started the analysis worker: the API start command ran only
`uvicorn`, and no Railway service ran `python -m app.reference.worker`. Uploads succeeded, jobs
were queued, and no process existed to claim them. The worker now starts with the API.

### States

`uploading → uploaded → validating → analysis_queued → analysis_running → completed`, and
`upload_failed`, `analysis_failed`, `cancelled`, `retry_pending`. Progress is real and weighted by
stage (probe, frame decode, shots, OCR, audio, transcript, synchronisation, profile); each stage
reports its own fraction (frames decoded, seconds transcribed).

### Durability

- A job is claimed with one atomic update and holds a lease renewed by heartbeats.
- A job whose worker died is reclaimed when its lease runs out.
- A failed attempt is retried after 30 s, 60 s, 120 s … (capped at 15 minutes), up to
  `REFERENCE_MAX_ATTEMPTS` (3). After that it is `analysis_failed` and **Retry** in the Studio
  starts it again.
- Starting an analysis twice for the same reference returns the job that is already waiting.
- Uploading the same file twice returns the stored reference (matched by SHA-256).
- The whole file is analysed by default.

### Diagnostics

`GET /api/v1/reference/diagnostics` (the Diagnostics panel in the Studio) shows whether a worker
is alive and when it last reported, the queue, the last success and failure, storage (kind, path,
writable, free space) and the tools actually installed (FFmpeg, FFprobe, OCR, speech recognition,
Blender). With jobs queued and no live worker the Studio shows "Waiting for a worker".

### Missing analyses

An analysis that could not be run is recorded in the manifest's `missing_analyses` and shown, never
filled in. Examples: no OCR engine, no speech-recognition engine, no source-separation model
(music, voice and effects are then detected from the mixed track, not separated).

## Style Bible

`POST /api/v1/reference/style-bible {profile_ids, name}` combines the profiles of two or more
analysed references into a versioned draft profile of kind `style_bible`, and writes
`reference_style_bible.md`, `documentary_style_profile.json` and `documentary_style_profile.yaml`.

Two layers:

- **Global style** — rules every documentary follows. A measured value becomes a global rule only
  where the references agree (numeric spread within 35 %); the value is the mean weighted by
  analysed duration.
- **Per-documentary direction** — what differed between the references, and what is decided per
  film (subject, tone, music purpose).

Every rule carries its basis: `measured`, `inferred`, `default` or `human_edited`, with how many
references support it and each reference's own value. A house default is never presented as a
measurement. Like any profile, the bible drives production only after a person approves it.

Each analysis also writes `reference_shots.json`, `reference_transcript.json`,
`reference_audio_events.json` and `reference_av_timeline.json`.

### Shared storage (optional)

Set `REFERENCE_S3_BUCKET`, `REFERENCE_S3_ENDPOINT_URL`, `REFERENCE_S3_ACCESS_KEY_ID`,
`REFERENCE_S3_SECRET_ACCESS_KEY` (and `REFERENCE_S3_REGION`) to mirror uploads to an S3-compatible
bucket so a worker in another service can fetch them. Without these, storage is the local volume.
