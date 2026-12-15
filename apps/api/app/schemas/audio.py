from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ORMOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class AudioProjectCreateIn(BaseModel):
    script_project_id: uuid.UUID
    visual_project_id: uuid.UUID | None = None
    title: str | None = Field(default=None, max_length=500)


class AudioProjectOut(ORMOut):
    id: uuid.UUID
    script_project_id: uuid.UUID
    script_version_id: uuid.UUID
    visual_project_id: uuid.UUID | None
    owner_id: uuid.UUID | None
    title: str
    status: str
    active_style_version_id: uuid.UUID | None
    selected_voice_profile_id: uuid.UUID | None
    master_asset_id: uuid.UUID | None
    settings: dict[str, Any]
    project_metadata: dict[str, Any]
    mix_metadata: dict[str, Any]
    timeline_version: int
    max_project_cost_usd: float | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime


class AudioProjectListOut(BaseModel):
    items: list[AudioProjectOut]
    total: int


class AudioStyleCreateIn(BaseModel):
    preferences: dict[str, Any] = Field(default_factory=dict)
    revision_note: str = Field(default="", max_length=2000)


class AudioStyleOut(ORMOut):
    id: uuid.UUID
    audio_project_id: uuid.UUID
    version_number: int
    status: str
    style_bible: dict[str, Any]
    revision_note: str
    style_hash: str
    created_at: datetime
    approved_at: datetime | None


class AudioVoiceProfileIn(BaseModel):
    provider: str = Field(min_length=2, max_length=48)
    voice_id: str = Field(min_length=1, max_length=240)
    name: str = Field(min_length=1, max_length=240)
    language: str = Field(default="en", max_length=48)
    accent: str = Field(default="unspecified", max_length=120)
    direction: str = Field(default="", max_length=2000)
    age_range: str = Field(default="", max_length=80)
    gender_description: str = Field(default="", max_length=100)
    provenance: str = Field(default="provider_voice", max_length=100)
    rights_details: dict[str, Any] = Field(default_factory=dict)
    voice_parameters: dict[str, Any] = Field(default_factory=dict)
    intended_platforms: list[str] = Field(default_factory=list, max_length=50)
    is_cloned: bool = False
    consent_documented: bool = False
    likeness_rights_documented: bool = False


class AudioVoiceProfileOut(ORMOut):
    id: uuid.UUID
    audio_project_id: uuid.UUID
    version_number: int
    status: str
    provider: str
    voice_id: str
    model_id: str
    name: str
    language: str
    accent: str
    age_range: str
    gender_description: str
    direction: str
    provenance: str
    rights_status: str
    consent_documented: bool
    likeness_rights_documented: bool
    rights_details: dict[str, Any]
    voice_parameters: dict[str, Any]
    intended_platforms: list[str]
    is_cloned: bool
    license_plan: str
    created_at: datetime
    approved_at: datetime | None
    updated_at: datetime


class VoiceCandidateIn(BaseModel):
    provider: str = Field(min_length=2, max_length=48)
    voice_id: str = Field(min_length=1, max_length=240)
    name: str = Field(min_length=1, max_length=240)
    language: str = Field(default="en", max_length=48)
    accent: str = Field(default="unspecified", max_length=120)
    direction: str = Field(default="", max_length=2000)
    rights_details: dict[str, Any] = Field(default_factory=dict)
    is_cloned: bool = False
    consent_documented: bool = False
    likeness_rights_documented: bool = False


class VoiceAuditionIn(BaseModel):
    provider: str = Field(min_length=2, max_length=48)
    voice_id: str = Field(min_length=1, max_length=240)
    language: str = Field(default="en", max_length=48)
    accent: str = Field(default="unspecified", max_length=120)
    passage: str = Field(default="", max_length=4000)
    confirm_unknown_cost: bool = False


class AudioVoiceAuditionOut(ORMOut):
    id: uuid.UUID
    audio_project_id: uuid.UUID
    voice_profile_id: uuid.UUID | None
    job_id: uuid.UUID | None
    asset_id: uuid.UUID | None
    provider: str
    voice_id: str
    model_id: str
    language: str
    accent: str
    passage_hash: str
    status: str
    preview_duration_seconds: float | None
    created_at: datetime
    completed_at: datetime | None


class AudioNarrationOut(ORMOut):
    id: uuid.UUID
    audio_project_id: uuid.UUID
    source_narration_block_id: uuid.UUID
    chapter_id: uuid.UUID
    chapter_number: int
    block_number: int
    scene_id: uuid.UUID | None
    text: str
    delivery_notes: str
    prepared_text: str
    source_asset_ids: list[str]
    sequence_order: int
    status: str
    generation_attempts: int
    generated_asset_id: uuid.UUID | None
    approved_asset_id: uuid.UUID | None
    voice_profile_id: uuid.UUID | None
    provider: str | None
    model_id: str | None
    duration_seconds: float | None
    alignment_data: list[dict[str, Any]]
    preparation_metadata: dict[str, Any]
    generation_metadata: dict[str, Any]
    last_error_code: str | None
    reviewed_by: uuid.UUID | None
    reviewed_at: datetime | None
    review_notes: str
    created_at: datetime
    updated_at: datetime


class AudioNarrationGenerateIn(BaseModel):
    voice_profile_id: uuid.UUID
    instructions: str = Field(default="", max_length=1000)
    language: str = Field(default="en", max_length=48)
    force_regenerate: bool = False
    confirm_unknown_cost: bool = False


class AudioReviewIn(BaseModel):
    approved: bool
    note: str = Field(default="", max_length=2000)
    reviewer_id: uuid.UUID | None = None


class AudioPronunciationIn(BaseModel):
    term: str = Field(min_length=1, max_length=300)
    pronunciation: str = Field(min_length=1, max_length=500)
    phonetic_spelling: str = Field(default="", max_length=500)
    ipa: str = Field(default="", max_length=500)
    language: str = Field(default="en", max_length=48)
    notes: str = Field(default="", max_length=1000)


class AudioPronunciationOut(ORMOut):
    id: uuid.UUID
    audio_project_id: uuid.UUID
    term: str
    term_normalized: str
    pronunciation: str
    phonetic_spelling: str
    ipa: str
    language: str
    notes: str
    approved: bool
    created_at: datetime
    updated_at: datetime


class AudioPronunciationReviewIn(BaseModel):
    approved: bool


class AudioCueIn(BaseModel):
    cue_type: Literal["music", "sound_effect", "ambience", "transition"]
    description: str = Field(min_length=1, max_length=2000)
    scene_id: uuid.UUID | None = None
    prompt: str = Field(default="", max_length=4000)
    start_seconds: float = Field(default=0, ge=0)
    duration_seconds: float = Field(default=0, ge=0)
    provider: str | None = Field(default=None, max_length=48)
    generation_metadata: dict[str, Any] = Field(default_factory=dict)


class AudioCueUpdateIn(BaseModel):
    description: str | None = Field(default=None, min_length=1, max_length=2000)
    prompt: str | None = Field(default=None, max_length=4000)
    start_seconds: float | None = Field(default=None, ge=0)
    duration_seconds: float | None = Field(default=None, ge=0)
    provider: str | None = Field(default=None, max_length=48)


class AudioCueOut(ORMOut):
    id: uuid.UUID
    audio_project_id: uuid.UUID
    cue_key: str
    scene_id: uuid.UUID | None
    cue_type: str
    description: str
    prompt: str | None
    start_seconds: float
    duration_seconds: float
    provider: str | None
    generated_asset_id: uuid.UUID | None
    approved_asset_id: uuid.UUID | None
    status: str
    generation_metadata: dict[str, Any]
    last_error_code: str | None
    reviewed_by: uuid.UUID | None
    reviewed_at: datetime | None
    review_notes: str
    created_at: datetime
    updated_at: datetime


class AudioCueGenerateIn(BaseModel):
    confirm_unknown_cost: bool = False


class AudioTimelineEntryIn(BaseModel):
    track_type: Literal["narration", "music", "sound_effects", "ambience"]
    audio_asset_id: uuid.UUID
    start_seconds: float = Field(ge=0)
    end_seconds: float | None = Field(default=None, gt=0)
    gain_db: float = Field(default=0, ge=-48, le=12)
    pan: float = Field(default=0, ge=-1, le=1)
    fade_in_seconds: float = Field(default=0, ge=0)
    fade_out_seconds: float = Field(default=0, ge=0)
    narration_id: uuid.UUID | None = None
    cue_id: uuid.UUID | None = None
    position: int = 0

    @model_validator(mode="after")
    def end_after_start(self) -> AudioTimelineEntryIn:
        if self.end_seconds is not None and self.end_seconds <= self.start_seconds:
            raise ValueError("end_seconds must be after start_seconds")
        return self


class AudioTimelineEntryUpdateIn(BaseModel):
    start_seconds: float | None = Field(default=None, ge=0)
    end_seconds: float | None = Field(default=None, gt=0)
    gain_db: float | None = Field(default=None, ge=-48, le=12)
    pan: float | None = Field(default=None, ge=-1, le=1)
    fade_in_seconds: float | None = Field(default=None, ge=0)
    fade_out_seconds: float | None = Field(default=None, ge=0)
    position: int | None = None
    status: Literal["active", "muted", "archived"] | None = None


class AudioTimelineEntryOut(ORMOut):
    id: uuid.UUID
    audio_project_id: uuid.UUID
    audio_asset_id: uuid.UUID
    narration_id: uuid.UUID | None
    cue_id: uuid.UUID | None
    track_type: str
    start_seconds: float
    end_seconds: float | None
    gain_db: float
    pan: float
    fade_in_seconds: float
    fade_out_seconds: float
    position: int
    status: str
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class AudioAssetOut(ORMOut):
    id: uuid.UUID
    audio_project_id: uuid.UUID
    job_id: uuid.UUID | None
    asset_type: str
    source: str
    provider: str | None
    model_id: str | None
    voice_id: str | None
    content_type: str
    sha256: str
    size_bytes: int
    duration_seconds: float | None
    sample_rate: int | None
    channel_count: int | None
    bit_depth: int | None
    rights_status: str
    provenance: dict[str, Any]
    status: str
    metadata_json: dict[str, Any]
    reviewed_by: uuid.UUID | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AudioRightsIn(BaseModel):
    asset_type: str = Field(min_length=1, max_length=40)
    use_type: str = Field(min_length=1, max_length=40)
    rights_holder: str = Field(min_length=1, max_length=255)
    license_name: str = Field(min_length=1, max_length=255)
    evidence_reference: str = Field(min_length=1, max_length=1000)
    source_url: str | None = Field(default=None, max_length=2000)
    asset_id: uuid.UUID | None = None
    voice_profile_id: uuid.UUID | None = None
    terms: dict[str, Any]
    effective_at: datetime | None = None
    expires_at: datetime | None = None
    verification_notes: str = Field(default="", max_length=2000)


class AudioRightsOut(ORMOut):
    id: uuid.UUID
    audio_project_id: uuid.UUID
    asset_id: uuid.UUID | None
    voice_profile_id: uuid.UUID | None
    asset_type: str
    use_type: str
    rights_holder: str
    license_name: str
    evidence_reference: str
    source_url: str | None
    terms: dict[str, Any]
    status: str
    effective_at: datetime | None
    expires_at: datetime | None
    verification_notes: str
    reviewed_by: uuid.UUID | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AudioRightsReviewIn(BaseModel):
    approved: bool
    reviewer_id: uuid.UUID | None = None
    note: str = Field(min_length=1, max_length=2000)


class AudioAssetRightsIn(BaseModel):
    rights_record_id: uuid.UUID
    reviewer_id: uuid.UUID | None = None


class AudioJobOut(ORMOut):
    id: uuid.UUID
    audio_project_id: uuid.UUID
    job_type: str
    status: str
    result: dict[str, Any]
    idempotency_key: str | None
    requested_by: uuid.UUID | None
    priority: int
    attempts: int
    max_attempts: int
    scheduled_at: datetime | None
    worker_id: str | None
    heartbeat_at: datetime | None
    locked_until: datetime | None
    cancel_requested: bool
    error_code: str | None
    error_message: str | None
    estimated_cost_usd: float | None
    actual_cost_usd: float | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime


class AudioStemOut(ORMOut):
    id: uuid.UUID
    audio_project_id: uuid.UUID
    audio_asset_id: uuid.UUID
    track_type: str
    label: str
    format: str
    sample_rate: int
    bit_depth: int
    channel_count: int
    duration_seconds: float | None
    editable: bool
    created_at: datetime


class AudioQualityReviewOut(ORMOut):
    id: uuid.UUID
    audio_project_id: uuid.UUID
    job_id: uuid.UUID | None
    review_type: str
    status: str
    score: float | None
    findings: list[dict[str, Any]]
    checks: dict[str, Any]
    measurements: dict[str, Any]
    reviewed_by: uuid.UUID | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AudioProjectSnapshotOut(BaseModel):
    project: AudioProjectOut
    narrations: list[AudioNarrationOut]
    timeline: list[AudioTimelineEntryOut]
    cues: list[AudioCueOut]
    assets: list[AudioAssetOut]
    voice_profiles: list[AudioVoiceProfileOut]
    pronunciations: list[AudioPronunciationOut]
    rights_records: list[AudioRightsOut]
    jobs: list[AudioJobOut]
    stems: list[AudioStemOut]
    styles: list[AudioStyleOut]
    quality_reviews: list[AudioQualityReviewOut]
    phase_integration: dict[str, Any]


class AudioRightsReviewMasterIn(BaseModel):
    approved: bool
    reviewer_id: uuid.UUID | None = None
    note: str = Field(min_length=1, max_length=2000)
    required_checks: dict[str, bool] = Field(default_factory=dict)


class AudioMixSettingsIn(BaseModel):
    sample_rate: Literal[44100, 48000, 96000]
    bit_depth: Literal[16, 24]
    target_loudness_lufs: float = Field(ge=-36, le=-5)
    true_peak_dbtp: float = Field(ge=-9, le=0)
    loudness_range_lu: float = Field(ge=1, le=20)
    mp3_bitrate: Literal["96k", "128k", "192k", "256k", "320k"] = "192k"


class AudioJobCancelOut(BaseModel):
    id: uuid.UUID
    status: str
    cancel_requested: bool


class AudioUploadOut(BaseModel):
    asset: AudioAssetOut
    rights_note: str = (
        "Uploaded audio remains rights-unverified until an evidence-backed human "
        "rights review is approved."
    )
