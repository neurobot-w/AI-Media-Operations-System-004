from __future__ import annotations

import json
from functools import lru_cache
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ProviderName = Literal["openai", "ollama", "gemini", "anthropic"]
FallbackProviderName = Literal["openai", "ollama", "gemini", "anthropic", "none"]
DirectorProviderName = Literal["auto", "anthropic", "gemini", "openai", "ollama", "none"]
AudioTTSProviderName = Literal["openai", "elevenlabs", "kokoro", "voicestudio", "pocket", "none"]
AudioMediaProviderName = Literal["elevenlabs", "openverse", "earshot", "none"]
EnvironmentName = Literal["development", "test", "staging", "production"]


class Settings(BaseSettings):
    """Runtime configuration. Secrets are represented as SecretStr and never logged."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        validate_default=True,
    )

    app_name: str = "Neuro Documentary AI"
    app_version: str = "0.1.0"
    environment: EnvironmentName = "development"
    log_level: str = "INFO"
    api_prefix: str = "/api/v1"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    admin_api_token: SecretStr = Field(default_factory=lambda: SecretStr(""))

    database_url: str = "postgresql+asyncpg://localhost:5432/documentary_ai"
    redis_url: str = "redis://localhost:6379/0"
    database_pool_size: int = Field(default=5, ge=1, le=50)
    database_max_overflow: int = Field(default=0, ge=0, le=50)
    database_pool_timeout_seconds: float = Field(default=30, gt=0, le=300)
    database_connect_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    redis_connect_timeout_seconds: float = Field(default=2.0, gt=0, le=30)

    llm_primary_provider: ProviderName = "openai"
    llm_secondary_provider: FallbackProviderName = "none"
    llm_fallback_provider: FallbackProviderName = "ollama"
    llm_fallback_enabled: bool = True
    llm_request_timeout: float = Field(default=30.0, gt=0, le=300)
    llm_max_retries: int = Field(default=1, ge=0, le=5)
    llm_retry_backoff_seconds: float = Field(default=0.25, ge=0, le=30)

    openai_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    openai_model: str = ""
    openai_base_url: str = ""

    ollama_base_url: str = ""
    ollama_model: str = ""
    ollama_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))

    gemini_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    gemini_model: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"

    # Claude. Adding ANTHROPIC_API_KEY is enough: the model defaults to the current Sonnet,
    # Claude becomes the first writer for scripts (the previous primary stays as backup,
    # unless LLM_PREFER_ANTHROPIC=false) and the creative director starts planning shots.
    anthropic_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    anthropic_model: str = ""
    anthropic_base_url: str = "https://api.anthropic.com/v1"
    llm_prefer_anthropic: bool = True

    # The creative director (app.sections.creative_director): a strong model plans camera
    # moves, transitions, music mood and thumbnail lines; the rules plan stays underneath.
    # "auto" uses Claude when its key is set, else Gemini when GEMINI_DIRECTOR_MODEL names
    # a paid model (e.g. gemini-3-pro-preview), else the rules alone.
    creative_director_provider: DirectorProviderName = "auto"
    gemini_director_model: str = ""
    creative_director_timeout_seconds: float = Field(default=90.0, gt=0, le=600)
    # Motion-graphic shots drawn in headless Chromium (app.visual.browser_scenes). The
    # house scenes need no key; with a director model each is written for its sentence
    # and checked for up to this many correction rounds.
    browser_scenes_enabled: bool = True
    browser_scenes_per_section: int = Field(default=5, ge=0, le=16)
    authored_scene_rounds: int = Field(default=2, ge=0, le=4)
    # The film look: every type, figure, date, document and picture beat is drawn by the
    # browser in the motion-graphic style (maps, globes and real footage keep their own
    # renderers). Off, the Origins renderer draws them as before.
    browser_film_look: bool = True
    # With the film look on, consecutive drawn beats share one continuous story board
    # (navy, paper or noir, picked from the script) that a single camera travels over.
    browser_board: bool = True
    # A local model (Qwen through Ollama) directs the cut when no paid model is set. It
    # is slow on CPU and cannot see frames, so it writes shots only when this is on.
    local_model_writes_scenes: bool = False

    diagnostic_content_logging: bool = False

    # Phase 2 external research connectors. Credentials are optional and never logged.
    youtube_data_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    youtube_request_timeout_seconds: float = Field(default=15, gt=0, le=60)
    youtube_max_pages_per_refresh: int = Field(default=3, ge=1, le=20)
    youtube_cache_ttl_seconds: int = Field(default=1800, ge=0, le=86400)
    youtube_data_retention_days: int = Field(default=29, ge=1, le=30)
    youtube_daily_quota_limit: int | None = Field(default=None, ge=1)
    youtube_quota_unit_costs_json: str = ""

    # Social and market signals (Google News, Bluesky, Mastodon, Hacker News, Lemmy,
    # Wikipedia pageviews, public YouTube results). None = on everywhere except tests.
    social_signals_enabled: bool | None = None
    social_signals_timeout_seconds: float = Field(default=8, gt=0, le=30)
    x_bearer_token: SecretStr = Field(default_factory=lambda: SecretStr(""))
    web_search_provider: Literal["tavily", "none"] = "tavily"
    tavily_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    tavily_request_timeout_seconds: float = Field(default=15, gt=0, le=60)
    tavily_max_results: int = Field(default=5, ge=1, le=20)
    tavily_cache_ttl_seconds: int = Field(default=1800, ge=0, le=86400)
    discovery_max_queries: int = Field(default=8, ge=1, le=30)
    discovery_max_signals: int = Field(default=80, ge=1, le=500)
    discovery_trend_llm_calls: int = Field(default=2, ge=0, le=50)
    source_retention_days: int = Field(default=29, ge=1, le=365)

    # Phase 3 public research sources are opt-in per dossier. API keys remain secret and
    # are never included in connector status, persisted query parameters, or application logs.
    openalex_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    smithsonian_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    # Openverse rate-limits anonymous calls per address; a free registered client
    # (https://api.openverse.org/v1/#tag/auth) gets its own allowance. Blank = anonymous.
    openverse_client_id: str = ""
    openverse_client_secret: SecretStr = Field(default_factory=lambda: SecretStr(""))
    # Pixabay photos and stock film for the visual autopilot (free key, Pixabay Content
    # License). Blank leaves Pixabay off.
    pixabay_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    # Credited web sources (Pinterest is keyless). Google Images needs a Custom Search
    # key and engine id; YouTube downloads need a signed-in cookies.txt export.
    web_sources_enabled: bool = True
    music_library_enabled: bool = True
    google_cse_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    google_cse_id: str = ""
    youtube_cookies: SecretStr = Field(default_factory=lambda: SecretStr(""))
    research_connector_timeout_seconds: float = Field(default=12, gt=0, le=60)
    research_results_per_query: int = Field(default=5, ge=1, le=10)
    research_max_queries: int = Field(default=12, ge=1, le=30)
    research_max_sources: int = Field(default=60, ge=1, le=100)
    research_max_external_requests: int = Field(default=40, ge=1, le=100)
    research_max_model_calls: int = Field(default=6, ge=0, le=6)
    # Words the six research agents may write between them. It used to be 6,000 and
    # counted what they read as well, so the first agent spent it all and the other
    # five never reached a model.
    research_model_token_budget: int = Field(default=16000, ge=0, le=60000)
    research_max_agent_output_tokens: int = Field(default=3000, ge=128, le=8000)

    # Phase 4 script generation is bounded by project configuration and run limits.
    script_default_runtime_minutes: int = Field(default=15, ge=1, le=120)
    # One approval per script: the finished script. Set to true to bring back the pause
    # on the story structure before narration is written.
    script_story_approval_required: bool = False
    # Each film gets its own world and accent from its script (off: the genre's look).
    film_design_from_script: bool = True
    # The pace the built-in narrator actually speaks at (George measures about 178
    # words a minute before pauses). At the old 150 a twelve-minute script ran ten.
    script_words_per_minute: int = Field(default=170, ge=80, le=220)
    # Extra sites (any links, even cut short) the research searches first and the film
    # credits; added to app.core.source_sites.PREFERRED_SITES.
    story_source_sites: str = ""
    story_source_sites_enabled: bool = True
    # Words written beyond the bare target so the film lands on or just over the
    # requested length, never under it.
    script_length_margin: float = Field(default=1.05, ge=1.0, le=1.25)
    script_max_runtime_minutes: int = Field(default=60, ge=1, le=180)
    script_max_chapters: int = Field(default=12, ge=2, le=30)
    script_max_revision_attempts: int = Field(default=2, ge=0, le=5)
    script_max_model_calls: int = Field(default=24, ge=1, le=60)
    script_model_output_token_budget: int = Field(default=30000, ge=1024, le=100000)
    script_max_output_tokens: int = Field(default=6000, ge=512, le=12000)
    script_max_context_chars: int = Field(default=50000, ge=5000, le=150000)

    # Phase 5 visual production is opt-in. Image credentials and model IDs are
    # separate from text-model credentials because access and billing differ.
    visual_storage_root: str = ".data/visual-assets"
    visual_s3_endpoint_url: str = ""
    visual_s3_bucket: str = ""
    visual_s3_region: str = "us-east-1"
    visual_s3_access_key_id: SecretStr = Field(default_factory=lambda: SecretStr(""))
    visual_s3_secret_access_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    visual_openai_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    visual_openai_image_model: str = ""
    visual_image_request_timeout_seconds: float = Field(default=120, gt=0, le=600)
    visual_image_max_generation_bytes: int = Field(default=20000000, ge=1024, le=100000000)
    visual_openai_enabled: bool = False
    # Gemini makes the pictures whenever GEMINI_API_KEY is set; it is the house model.
    visual_gemini_image_model: str = "gemini-3.1-flash-image"
    visual_worker_enabled: bool = True
    # Run the visual render worker inside the API process. None = on in production,
    # so queued visuals render even when no separate worker process is started.
    visual_worker_embedded: bool | None = None
    visual_worker_poll_seconds: float = Field(default=3, ge=1, le=60)
    visual_worker_lease_seconds: int = Field(default=300, ge=30, le=3600)
    visual_worker_max_attempts: int = Field(default=2, ge=1, le=5)
    visual_worker_concurrency: int = Field(default=1, ge=1, le=8)
    visual_max_render_seconds: int = Field(default=900, ge=10, le=7200)
    visual_max_resolution_width: int = Field(default=3840, ge=320, le=7680)
    visual_max_resolution_height: int = Field(default=2160, ge=180, le=4320)
    visual_default_width: int = Field(default=1920, ge=320, le=3840)
    visual_default_height: int = Field(default=1080, ge=180, le=2160)
    visual_default_frame_rate: int = Field(default=24, ge=1, le=60)
    visual_max_frame_count: int = Field(default=1800, ge=1, le=7200)
    visual_max_upload_bytes: int = Field(default=25000000, ge=1024, le=250000000)
    visual_blender_executable: str = "blender"
    visual_manim_executable: str = "manim"
    visual_ffmpeg_executable: str = "ffmpeg"
    visual_smithsonian_enabled: bool = False

    # Phase 6 voice and sound production. Audio credentials are separate from text-model
    # access; local Kokoro weights and voice files are user-provisioned, never downloaded.
    audio_storage_root: str = ".data/audio-assets"
    audio_s3_endpoint_url: str = ""
    audio_s3_bucket: str = ""
    audio_s3_region: str = "us-east-1"
    audio_s3_access_key_id: SecretStr = Field(default_factory=lambda: SecretStr(""))
    audio_s3_secret_access_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    audio_openai_tts_enabled: bool = False
    audio_openai_tts_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    audio_openai_tts_model: str = "gpt-4o-mini-tts"
    audio_openai_tts_timeout_seconds: float = Field(default=120, gt=0, le=600)
    audio_openai_tts_max_response_bytes: int = Field(default=30_000_000, ge=1024, le=200_000_000)
    audio_elevenlabs_enabled: bool = False
    audio_elevenlabs_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    audio_elevenlabs_base_url: str = "https://api.elevenlabs.io"
    audio_elevenlabs_tts_model: str = "eleven_multilingual_v2"
    audio_elevenlabs_music_model: str = "music_v2_5"
    audio_elevenlabs_sfx_model: str = "eleven_text_to_sound_v3"
    # Self-hosted open audio stack: VoiceStudio (OpenAI-compatible speech server with
    # browser voice cloning), Openverse (hosted openly-licensed media search; anonymous
    # limits are 20 requests/min and 200/day) and earshot (local code-made sound effects).
    audio_voicestudio_enabled: bool = False
    audio_voicestudio_base_url: str = "http://localhost:3900/v1"
    audio_voicestudio_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    audio_voicestudio_model: str = "tts-1"
    audio_voicestudio_timeout_seconds: float = Field(default=120, gt=0, le=600)
    audio_voicestudio_max_response_bytes: int = Field(default=30_000_000, ge=1024, le=200_000_000)
    audio_openverse_enabled: bool = False
    audio_openverse_base_url: str = "https://api.openverse.org"
    audio_openverse_license_filter: str = "cc0,by"
    audio_openverse_page_size: int = Field(default=5, ge=1, le=20)
    audio_earshot_enabled: bool = False
    audio_earshot_timeout_seconds: float = Field(default=90, gt=0, le=600)
    audio_local_tts_provider: Literal["none", "kokoro"] = "none"
    audio_kokoro_model_path: str = ""
    audio_kokoro_voices_path: str = ""
    audio_kokoro_voice_ids: str = ""
    audio_kokoro_license_reviewed: bool = False
    # Built-in CPU narrator (Pocket TTS). HF_TOKEN unlocks cloning of a saved voice.
    audio_pocket_tts_enabled: bool | None = None
    hf_token: SecretStr = Field(default_factory=lambda: SecretStr(""))
    audio_primary_tts_provider: AudioTTSProviderName = "none"
    audio_secondary_tts_provider: AudioTTSProviderName = "none"
    audio_local_fallback_enabled: bool = False
    audio_generation_enabled: bool = False
    audio_forced_alignment_enabled: bool = False
    audio_music_provider: AudioMediaProviderName = "none"
    audio_sfx_provider: AudioMediaProviderName = "none"
    audio_request_timeout_seconds: float = Field(default=120, gt=0, le=900)
    audio_max_chunk_characters: int = Field(default=3000, ge=100, le=4000)
    audio_max_project_characters: int = Field(default=80_000, ge=1000, le=500_000)
    audio_max_upload_bytes: int = Field(default=50_000_000, ge=1024, le=500_000_000)
    audio_max_generated_bytes: int = Field(default=100_000_000, ge=1024, le=500_000_000)
    audio_max_duration_seconds: int = Field(default=7200, ge=30, le=21600)
    audio_max_music_duration_seconds: int = Field(default=120, ge=5, le=600)
    audio_max_sfx_duration_seconds: float = Field(default=30, ge=0.5, le=30)
    audio_max_project_cost_usd: float | None = Field(default=None, ge=0)
    audio_require_unknown_cost_confirmation: bool = True
    audio_worker_enabled: bool = False
    # Approve finished visuals and audio automatically and start video editing; a person
    # approves only the final video.
    pipeline_auto_approve: bool = True
    audio_worker_poll_seconds: float = Field(default=3, ge=1, le=60)
    audio_worker_lease_seconds: int = Field(default=300, ge=30, le=3600)
    audio_worker_max_attempts: int = Field(default=2, ge=1, le=5)
    audio_worker_concurrency: int = Field(default=1, ge=1, le=4)
    audio_mix_timeout_seconds: int = Field(default=900, ge=10, le=7200)
    audio_max_concurrent_provider_requests: int = Field(default=2, ge=1, le=8)
    audio_ffmpeg_executable: str = "ffmpeg"
    audio_ffprobe_executable: str = "ffprobe"
    audio_default_sample_rate: int = Field(default=48000, ge=8000, le=192000)
    audio_default_bit_depth: Literal[16, 24] = 24
    audio_default_mp3_bitrate: Literal["96k", "128k", "192k", "256k", "320k"] = "192k"
    audio_default_loudness_lufs: float = Field(default=-14.0, ge=-36, le=-5)
    audio_default_true_peak_dbtp: float = Field(default=-1.5, ge=-9, le=0)
    audio_default_loudness_range_lu: float = Field(default=11.0, ge=1, le=20)
    audio_max_attempts_per_block: int = Field(default=3, ge=1, le=10)

    # Reference intelligence — analysed reference videos and style profiles
    reference_storage_root: str = ".data/reference"
    reference_max_upload_bytes: int = Field(default=2_000_000_000, ge=1_000_000)
    reference_worker_poll_seconds: float = Field(default=3.0, ge=0.2, le=60)
    reference_lease_seconds: int = Field(default=120, ge=30, le=3600)
    # The analysis worker runs inside the API process (it shares the API's volume).
    # Set to false only when a separate `python -m app.reference.worker` service runs
    # with shared object storage configured below.
    reference_worker_enabled: bool | None = None  # None: on everywhere except tests
    reference_max_attempts: int = Field(default=3, ge=1, le=10)
    reference_worker_stale_seconds: int = Field(default=45, ge=10, le=600)
    # Optional S3-compatible storage for reference sources; falls back to visual_s3_*.
    reference_s3_endpoint_url: str = ""
    reference_s3_bucket: str = ""
    reference_s3_region: str = "us-east-1"
    reference_s3_access_key_id: SecretStr = Field(default_factory=lambda: SecretStr(""))
    reference_s3_secret_access_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    reference_s3_mirror_max_bytes: int = Field(default=600_000_000, ge=1_000_000)

    # Section production — the documentary built in approved sections
    sections_storage_root: str = ".data/sections"
    sections_worker_enabled: bool | None = None  # None: on everywhere except tests
    sections_blender_samples: int = Field(default=12, ge=1, le=512)
    sections_blender_scale: float = Field(default=0.5, ge=0.2, le=1.0)
    sections_blender_frame_step: int = Field(default=2, ge=1, le=6)

    # Phase 7 — video editing, documentary assembly and rendering
    video_storage_root: str = ".data/video-outputs"
    video_s3_endpoint_url: str = ""
    video_s3_bucket: str = ""
    video_s3_region: str = "us-east-1"
    video_s3_access_key_id: SecretStr = Field(default_factory=lambda: SecretStr(""))
    video_s3_secret_access_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    video_ffmpeg_executable: str = "ffmpeg"
    video_ffprobe_executable: str = "ffprobe"
    video_font_file: str = ""
    video_default_width: int = Field(default=1920, ge=160, le=7680)
    video_default_height: int = Field(default=1080, ge=90, le=4320)
    video_default_fps_num: int = Field(default=30, ge=1, le=120)
    video_default_fps_den: int = Field(default=1, ge=1, le=1001)
    video_proxy_width: int = Field(default=960, ge=160, le=1920)
    video_proxy_height: int = Field(default=540, ge=90, le=1080)
    video_default_crf: int = Field(default=20, ge=0, le=51)
    video_render_preset: str = "medium"
    video_render_timeout_seconds: int = Field(default=3600, ge=30, le=21600)
    video_max_render_seconds: int = Field(default=7200, ge=10, le=21600)
    video_max_output_bytes: int = Field(default=4_000_000_000, ge=1_000_000)
    video_max_upload_bytes: int = Field(default=100_000_000, ge=1024)
    video_burn_subtitles: bool = True
    # Keyless image generators (Pollinations, AI Horde) used when Gemini cannot deliver.
    visual_free_image_fallback: bool = True
    video_subtitle_max_line_chars: int = Field(default=42, ge=20, le=80)
    video_subtitle_max_cps: float = Field(default=17.0, ge=5.0, le=40.0)
    video_worker_enabled: bool = False
    video_worker_poll_seconds: float = Field(default=3, gt=0, le=60)
    video_worker_lease_seconds: int = Field(default=600, ge=30, le=7200)
    video_worker_max_attempts: int = Field(default=2, ge=1, le=5)
    video_worker_concurrency: int = Field(default=1, ge=1, le=4)
    video_max_concurrent_renders: int = Field(default=1, ge=1, le=8)

    # ---------------------------------------------------------- Phase 8 shorts
    shorts_storage_root: str = ".data/shorts"
    shorts_worker_enabled: bool = False
    shorts_worker_poll_seconds: float = Field(default=3, gt=0, le=60)
    shorts_worker_lease_seconds: int = Field(default=600, ge=30, le=7200)
    shorts_worker_max_attempts: int = Field(default=2, ge=1, le=5)
    shorts_worker_concurrency: int = Field(default=1, ge=1, le=4)
    shorts_default_width: int = Field(default=1080, ge=360, le=2160)
    shorts_default_height: int = Field(default=1920, ge=640, le=4096)
    shorts_default_fps_num: int = Field(default=30, ge=1, le=120)
    shorts_default_fps_den: int = Field(default=1, ge=1, le=1001)
    shorts_render_crf: int = Field(default=20, ge=0, le=51)
    shorts_render_preset: str = "medium"
    shorts_preview_crf: int = Field(default=28, ge=0, le=51)
    shorts_preview_preset: str = "veryfast"
    shorts_max_output_bytes: int = Field(default=524_288_000, ge=1_000_000)
    shorts_max_candidates: int = Field(default=24, ge=1, le=200)
    shorts_max_upload_bytes: int = Field(default=2_000_000_000, ge=1_000_000)
    shorts_max_candidates_per_chapter: int = Field(default=4, ge=1, le=50)
    shorts_min_opportunity_score: float = Field(default=0.35, ge=0.0, le=1.0)
    shorts_min_clip_seconds: float = Field(default=5.0, ge=2.0, le=60.0)
    shorts_max_clip_seconds: float = Field(default=180.0, ge=15.0, le=600.0)
    shorts_hook_variants_min: int = Field(default=5, ge=3, le=12)
    shorts_caption_max_chars: int = Field(default=32, ge=16, le=80)
    shorts_caption_max_lines: int = Field(default=2, ge=1, le=3)
    shorts_caption_max_cps: float = Field(default=20.0, ge=8.0, le=40.0)
    shorts_opportunity_weights: dict = Field(
        default_factory=lambda: {
            "hook": 0.20,
            "completeness": 0.20,
            "educational": 0.15,
            "significance": 0.15,
            "visual": 0.10,
            "clarity": 0.10,
            "integrity": 0.10,
        }
    )
    shorts_branding_text: str = ""
    shorts_max_project_cost_usd: float = Field(default=25.0, ge=0.0)
    shorts_budget_confirmed: bool = False

    # -------------------------------------------------------- Phase 9 publishing
    publishing_worker_enabled: bool = False
    publishing_worker_poll_seconds: float = Field(default=3, gt=0, le=60)
    publishing_worker_lease_seconds: int = Field(default=300, ge=30, le=7200)
    publishing_worker_max_attempts: int = Field(default=3, ge=1, le=10)
    publishing_media_url_ttl_seconds: int = Field(default=900, ge=60, le=86_400)
    publishing_public_base_url: str = ""
    publishing_default_timezone: str = "Africa/Nairobi"
    publishing_max_publications_per_day: int = Field(default=10, ge=1, le=1000)
    publishing_status_poll_seconds: int = Field(default=60, ge=10, le=3600)
    publishing_token_encryption_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    # OAuth clients (never stored in ordinary application tables)
    youtube_client_id: str = ""
    youtube_client_secret: SecretStr = Field(default_factory=lambda: SecretStr(""))
    youtube_oauth_enabled: bool = False
    instagram_client_id: str = ""
    instagram_client_secret: SecretStr = Field(default_factory=lambda: SecretStr(""))
    instagram_oauth_enabled: bool = False
    # tiktok_client_key / tiktok_client_secret are shared with the Phase 2
    # research integration (defined below) — one TikTok developer app.
    tiktok_oauth_enabled: bool = False
    # Live integration tests stay disabled unless explicitly armed.
    publishing_live_tests: bool = False

    intelligence_worker_enabled: bool = True
    intelligence_worker_poll_seconds: float = Field(default=3, ge=1, le=60)
    intelligence_worker_lease_seconds: int = Field(default=300, ge=30, le=3600)
    intelligence_max_attempts: int = Field(default=2, ge=1, le=5)
    intelligence_min_run_interval_seconds: int = Field(default=60, ge=1, le=86400)
    intelligence_schedule_enabled: bool = False

    meta_api_enabled: bool = False
    meta_access_token: SecretStr = Field(default_factory=lambda: SecretStr(""))
    tiktok_research_enabled: bool = False
    tiktok_research_approved: bool = False
    tiktok_client_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    tiktok_client_secret: SecretStr = Field(default_factory=lambda: SecretStr(""))

    # ── Phase 10 — Analytics & Growth Intelligence ────────────────────────
    # Background analytics collection worker (sync runs, snapshots, baselines).
    # Default-off: run `python -m app.services.analytics.worker` or set true.
    analytics_worker_enabled: bool = False
    # How many days of history a first sync/backfill collects per account.
    analytics_backfill_days: int = 28
    # Comma-separated snapshot windows (reporting windows are fixed labels).
    analytics_snapshot_windows: str = "24h,48h,7d,28d,90d,lifetime"
    # Minimum sample size before any baseline/diagnostic/pattern is published.
    analytics_min_sample_size: int = 5
    # Minimum age (hours) of observations before a baseline is trusted.
    analytics_baseline_min_age_hours: int = 24
    # Default cooldown between repeated firings of the same alert config.
    analytics_alert_cooldown_minutes: int = 360
    # Hour-of-day (UTC) for the daily digest generation job.
    analytics_daily_digest_hour: int = 8
    # Allow LLM interpretation of already-computed numbers (never raw math).
    analytics_llm_interpretation_enabled: bool = True
    # Bump when normalisation behaviour changes (stored on every row).
    analytics_normalisation_version: str = "1.0.0"
    # Maximum content items a single sync run will process per account.
    analytics_max_sync_content: int = 100
    # Maximum rows per page for analytics list endpoints.
    analytics_page_size: int = 50

    openai_embedding_model: str = ""

    @field_validator("youtube_daily_quota_limit", "audio_max_project_cost_usd", mode="before")
    @classmethod
    def empty_optional_numeric_limits_are_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("youtube_quota_unit_costs_json")
    @classmethod
    def validate_youtube_quota_costs(cls, value: str) -> str:
        if not value.strip():
            return ""
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("YOUTUBE_QUOTA_UNIT_COSTS_JSON must be a JSON object.") from exc
        if not isinstance(parsed, dict) or any(
            not isinstance(key, str)
            or not isinstance(units, int)
            or isinstance(units, bool)
            or units < 0
            for key, units in parsed.items()
        ):
            raise ValueError("Quota mappings must map operation names to non-negative integers.")
        return json.dumps(parsed, sort_keys=True)

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        if value.startswith("postgres://"):
            value = value.replace("postgres://", "postgresql+asyncpg://", 1)
        elif value.startswith("postgresql://"):
            value = value.replace("postgresql://", "postgresql+asyncpg://", 1)
        if not value.startswith("postgresql+asyncpg://"):
            return value

        # Supabase and other hosted Postgres providers commonly supply libpq's
        # sslmode=require query option. SQLAlchemy's asyncpg dialect forwards
        # URL query options as keyword arguments, where asyncpg expects `ssl`.
        parsed = urlsplit(value)
        query = parse_qsl(parsed.query, keep_blank_values=True)
        ssl_modes = [entry for entry in query if entry[0].lower() == "sslmode"]
        if not ssl_modes:
            return value
        ssl_mode = next((mode for _, mode in ssl_modes if mode), "")
        has_ssl = any(key.lower() == "ssl" for key, _ in query)
        query = [(key, setting) for key, setting in query if key.lower() != "sslmode"]
        if ssl_mode and not has_ssl:
            query.append(("ssl", ssl_mode))
        return urlunsplit(parsed._replace(query=urlencode(query)))

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, value: str) -> str:
        origins = [origin.strip() for origin in value.split(",") if origin.strip()]
        if "*" in origins:
            raise ValueError("CORS_ORIGINS must not contain a wildcard origin")
        return ",".join(origins)

    @model_validator(mode="after")
    def enforce_production_security(self) -> Settings:
        if self.environment == "production":
            token = self.admin_api_token.get_secret_value()
            if len(token) < 32:
                raise ValueError(
                    "ADMIN_API_TOKEN must contain at least 32 characters in production"
                )
        if (
            self.llm_prefer_anthropic
            and self.anthropic_api_key.get_secret_value().strip()
            and self.llm_primary_provider != "anthropic"
        ):
            # A Claude key switches Claude on as the first writer; the old primary becomes
            # the backup when that slot is free.
            previous = self.llm_primary_provider
            self.llm_primary_provider = "anthropic"
            if self.llm_secondary_provider in {"none", "anthropic"}:
                self.llm_secondary_provider = previous
            if self.llm_fallback_provider == "anthropic":
                self.llm_fallback_provider = "none"
            if self.llm_fallback_provider == self.llm_secondary_provider:
                self.llm_fallback_provider = "none"
        chain = [self.llm_primary_provider]
        if self.llm_secondary_provider != "none":
            chain.append(self.llm_secondary_provider)
        if self.llm_fallback_provider != "none":
            chain.append(self.llm_fallback_provider)
        if len(set(chain)) != len(chain):
            raise ValueError(
                "LLM_PRIMARY_PROVIDER, LLM_SECONDARY_PROVIDER, and LLM_FALLBACK_PROVIDER "
                "must be distinct"
            )
        return self

    @property
    def youtube_quota_unit_costs(self) -> dict[str, int]:
        if not self.youtube_quota_unit_costs_json:
            return {}
        parsed = json.loads(self.youtube_quota_unit_costs_json)
        return {str(key): int(value) for key, value in parsed.items()}

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin for origin in self.cors_origins.split(",") if origin]

    @property
    def fallback_provider(self) -> ProviderName | None:
        if self.llm_fallback_provider == "none":
            return None
        return self.llm_fallback_provider

    @property
    def secondary_provider(self) -> ProviderName | None:
        if self.llm_secondary_provider == "none":
            return None
        return self.llm_secondary_provider

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
