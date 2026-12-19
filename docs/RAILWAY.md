# Railway deployment runbook

Deploy the full stack to Railway (railway.app) instead of the laptop. The repo is
Dockerfile-first: each service builds from its own directory, and `railway.json`
inside each service directory carries the start command and health checks.

## Architecture on Railway

| Service | Root directory | Dockerfile | Notes |
|---|---|---|---|
| PostgreSQL | Railway plugin | — | Managed database |
| Redis | Railway plugin | — | Cache + queues |
| api | `apps/api` | `apps/api/Dockerfile` | Runs `alembic upgrade head`, then the **visual worker** alongside uvicorn (`railway.json`) |
| web | `apps/web` | `apps/web/Dockerfile` | Next.js production standalone; proxies to api |
| intelligence-worker | `apps/api` | `apps/api/Dockerfile` | `python -m app.intelligence.worker` — same variables as api, no port |
| voicestudio (optional) | public image | — | `ghcr.io/debpalash/voicestudio:stable` — self-hosted speech server + browser voice-cloning UI |

The api service must mount a **volume at `/data`** (visual, audio, video and shorts
storage roots all live under `/data/…`).

## Service settings

### api

- **Root Directory:** `apps/api` (Railway auto-detects the Dockerfile and `railway.json`)
- **Start command / healthcheck:** taken from `apps/api/railway.json`
  (`alembic upgrade head && { python -m app.visual.worker & exec uvicorn …; }`,
  health path `/health/ready`). The visual render worker runs **inside** this
  container — do not create a separate service for it.
- **Volume:** create a volume mounted at `/data`
- **Networking:** expose the port Railway assigns (it listens on `$PORT`, default 8000).
  Keep the public domain **off**; copy the **Private URL** for the web service.
- **Instance:** give it at least **2 vCPU / 4 GB** — the bundled visual worker runs
  ffmpeg/Blender renders.

### web

- **Root Directory:** `apps/web`
- **Healthcheck:** `/login` (from `apps/web/railway.json`)
- **Networking:** expose the port, **Generate Domain** → this is the app URL.

### intelligence-worker

- **Root Directory:** `apps/api`, **Start command:** `python -m app.intelligence.worker`
- Copy **every** api variable (same values — DATABASE_URL, REDIS_URL, secrets, LLM keys)
- No port, no volume.

### voicestudio (optional — open audio stack)

Self-hosted ElevenLabs alternative: TTS in your own cloned voice, no API bills.

- **Deploy from image:** `ghcr.io/debpalash/voicestudio:stable` (Railway → New
  Service → Deploy from image)
- **Volume:** mount at `/app/omnivoice_data` (models + voice profiles must survive redeploys)
- **Variables:**
  - `OMNIVOICE_API_KEY` = a fresh long random string (this is also the login key
    for its browser UI)
  - `OMNIVOICE_DATA_DIR` = `/app/omnivoice_data`
- **Health path:** `/health`
- **Networking:** expose the port and **Generate Domain** — that URL is where you
  open the VoiceStudio UI in your browser to **record and clone your voice**.
  The api service must call it over Railway's **private** network instead (below).

## Environment variables

Set these in each service's Variables tab (no `.env` file on Railway).

### api

| Variable | Value |
|---|---|
| `ENVIRONMENT` | `production` |
| `ADMIN_API_TOKEN` | fresh 40-char random string |
| `DATABASE_URL` | from the Postgres plugin: change `postgresql://` → `postgresql+asyncpg://` and append `?ssl=require` |
| `REDIS_URL` | from the Redis plugin |
| `CORS_ORIGINS` | the web public URL (https) |
| `LLM_PRIMARY_PROVIDER` | `openai` |
| `OPENAI_API_KEY` | ChatGPT key (Tier 2) — or a Gemini key with `OPENAI_BASE_URL` (see below) |
| `LLM_SECONDARY_PROVIDER` | `gemini` |
| `GEMINI_API_KEY` | Gemini API key (aistudio.google.com/apikey) |
| `GEMINI_MODEL` | e.g. `gemini-2.5-flash` |
| `LLM_FALLBACK_PROVIDER` | `none` (Ollama is unreachable from Railway) |
| `VISUAL_STORAGE_ROOT` | `/data/visual-assets` |
| `AUDIO_STORAGE_ROOT` | `/data/audio-assets` |
| `VIDEO_STORAGE_ROOT` | `/data/video-outputs` |
| `SHORTS_STORAGE_ROOT` | `/data/shorts` |
| `VISUAL_WORKER_ENABLED` | `true` (the visual worker runs inside this container) |
| `AUDIO_WORKER_ENABLED` / `VIDEO_WORKER_ENABLED` / `SHORTS_WORKER_ENABLED` | `true` when testing those stages |
| `PUBLISHING_WORKER_ENABLED` / `ANALYTICS_WORKER_ENABLED` | `true` for publish + analytics acceptance |
| `REFERENCE_WORKER_ENABLED` | unset (on). The reference analysis worker runs inside this container; set `false` only when a separate worker shares storage |
| `SECTIONS_WORKER_ENABLED` | unset (on). The section production worker runs inside this container |
| `SECTIONS_STORAGE_ROOT` | `/app/.data/sections` (must be on the volume) |
| `SECTIONS_BLENDER_SAMPLES` / `SECTIONS_BLENDER_SCALE` / `SECTIONS_BLENDER_FRAME_STEP` | `12` / `0.5` / `2` (3D render cost; lower is faster) |
| `BLENDER_BIN` | unset; the image installs Blender on `PATH` |
| `REFERENCE_S3_BUCKET`, `REFERENCE_S3_ENDPOINT_URL`, `REFERENCE_S3_ACCESS_KEY_ID`, `REFERENCE_S3_SECRET_ACCESS_KEY`, `REFERENCE_S3_REGION` | optional: mirror reference uploads to a bucket for a separate worker |

The API image installs Blender, Tesseract and FFmpeg. Blender adds roughly 1 GB to the image and
renders on CPU; give the api service at least 4 vCPU and 4 GB RAM for section production.
Reference uploads, section assets, stems and renders all live on the API volume: watch its free
space in the diagnostics panels. See `docs/SECTION_PRODUCTION.md`.

Gemini-as-primary alternative (zero-code): `LLM_PRIMARY_PROVIDER=openai`,
`OPENAI_API_KEY=<gemini key>`, `OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai`,
`OPENAI_MODEL=<model>`.

### api — picture libraries (optional, free keys)

Openverse and the Smithsonian rate-limit anonymous requests from shared addresses; in
production both answered HTTP 429 on every section. With keys they are searched again.
Without them the studio reports `photo_sources_down` and uses the remaining archives.

| Variable | Where it comes from |
|---|---|
| `OPENVERSE_CLIENT_ID`, `OPENVERSE_CLIENT_SECRET` | register an application at `api.openverse.org/v1/auth_tokens/register/` |
| `SMITHSONIAN_API_KEY` | `api.data.gov/signup` |

The picture-against-sentence check (CLIP) needs `transformers` and `torch` in the image.
They are not installed (about 2 GB); asset records then say the inspection was not run.

### api — open audio stack (optional, all free)

Only after the voicestudio service exists (above):

| Variable | Value |
|---|---|
| `AUDIO_VOICESTUDIO_ENABLED` | `true` |
| `AUDIO_VOICESTUDIO_BASE_URL` | `http://voicestudio.railway.internal:3900/v1` (voicestudio **Private URL** + `/v1`) |
| `AUDIO_VOICESTUDIO_API_KEY` | same value as the voicestudio `OMNIVOICE_API_KEY` |
| `AUDIO_VOICESTUDIO_MODEL` | `tts-1` |
| `AUDIO_PRIMARY_TTS_PROVIDER` | `voicestudio` |
| `AUDIO_GENERATION_ENABLED` | `true` (gates narration/cue generation) |
| `AUDIO_MUSIC_PROVIDER` | `openverse` |
| `AUDIO_SFX_PROVIDER` | `earshot` (code-made SFX, bundled in the image) or `openverse` (licensed library search) |
| `AUDIO_OPENVERSE_ENABLED` | `true` |
| `AUDIO_EARSHOT_ENABLED` | `true` |

Flow: open the **voicestudio URL** → log in with `OMNIVOICE_API_KEY` → record and
clone your voice there → back in the dashboard, Audio Production Studio → load
voices from the **voicestudio** chip → check the consent box → *Add as profile* →
pick it as the active voice for each video. Openverse is anonymous (20 searches/min,
200/day — plenty for human-approved cues) and only returns `cc0`/`by` licensed
audio with attribution metadata for the rights review.

### web

| Variable | Value |
|---|---|
| `BACKEND_API_URL` | api service **Private URL** (Railway dashboard → api → Networking) |
| `ADMIN_API_TOKEN` | same value as api |
| `DASHBOARD_ACCESS_PASSWORD` | chosen password — production forces login, empty is not allowed |
| `SESSION_SECRET` | second 40-char random string (≥32 chars) |

Later, for publishing/analytics acceptance: `PUBLISHING_PUBLIC_BASE_URL` = web public
URL, plus platform OAuth keys and `YOUTUBE_DATA_API_KEY` / `TAVILY_API_KEY` as needed.

## Verification checklist

1. Build logs: api image builds (pip from `requirements.lock`, ffmpeg present,
   earshot installs from the GitHub archive).
2. api logs: `alembic upgrade head` runs, no traceback, uvicorn starts, visual
   worker line appears without crashing.
3. `https://<api-private-or-public>/health/ready` → `{"status":"ready"}`.
4. Web URL → login page renders → sign in with `DASHBOARD_ACCESS_PASSWORD`.
5. Dashboard: Backend API / PostgreSQL / Redis cards green.
6. Dashboard → provider card → **Send test request** → green (chain badge shows
   `openai → gemini → none` style routing).
7. Walk Research → Scripts → Visuals → Audio → Video → Shorts; files persist under
   the `/data` volume across deploys.
8. Audio stack (if enabled): voicestudio `/health` green → open its URL, sign in
   with the API key, record a clone → dashboard voice strip shows the **voicestudio**
   chip → load voices → consent box → add profile → queue a narration.
9. Acceptance: one real publish (HTTPS URL satisfies OAuth callbacks) + one analytics sync.

## Notes

- Railway sets `$PORT`; both containers honour it.
- The web container runs `NODE_ENV=production`, which forces dashboard login —
  the auth secrets above are mandatory.
- Costs are usage-based; stop services when not testing to pause most charges.
- The audio stack adds **no paid APIs**: VoiceStudio runs on CPU inside Railway
  (give it 2 vCPU / 4 GB — narration chunks take roughly real time), earshot
  renders locally in the api image, Openverse is a free search API. ElevenLabs /
  OpenAI TTS remain available as paid fallbacks via their existing variables.
