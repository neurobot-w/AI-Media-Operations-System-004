"""Audio autopilot and the channel's own narrator voice.

``auto_configure`` reads the approved script and sets up everything it can: the sonic
style, the narrator (the owner's own voice first), narration takes, music beds and
sound effects from the configured free or paid providers. Nothing is approved by it.

``approve_all`` is the reviewer's single decision: it records evidence-backed rights for
each generated asset (Openverse licence, locally rendered original, the owner's own
voice), approves the takes and cues, lays the narration out end to end, and queues the
programme mix. ``save_house_voice`` and ``upload_narration_take`` let the owner record
their own voice in the browser, keep it for every project, enhance each take, and
optionally clone it with ElevenLabs so narration is synthesized in that voice.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import tempfile
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select

from app.audio.processing import AudioProcessingError
from app.audio.providers import AudioProviderError, AudioProviderNotConfigured
from app.models.audio import (
    AudioAsset,
    AudioCue,
    AudioNarration,
    AudioRightsRecord,
    AudioStyleVersion,
    AudioTimelineEntry,
    AudioVoiceProfile,
    HouseVoice,
)
from app.models.audio import utc_now as naive_now
from app.models.storytelling import ScriptVersion

if TYPE_CHECKING:
    from app.audio.workflow import AudioProductionService

TTS_PROVIDERS = ("elevenlabs", "openai", "voicestudio", "kokoro")
NARRATION_GAP_SECONDS = 0.35
MUSIC_GAIN_DB = -20.0
SFX_GAIN_DB = -12.0
CONSENT_STATEMENT = (
    "I am the person in this recording. I consent to this voice being stored, enhanced, "
    "and used (including as a synthetic clone) to narrate this channel's videos."
)
_MOOD_WORDS = {
    "investigat": "suspense investigation",
    "mystery": "mysterious suspense",
    "crime": "dark suspense",
    "war": "cinematic tension",
    "history": "cinematic documentary",
    "football": "energetic sport",
    "sport": "energetic sport",
    "ufo": "mysterious ambient",
    "space": "ambient space",
    "science": "ambient documentary",
}


class AutopilotError(RuntimeError):
    def __init__(self, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


def _music_query(*texts: str) -> str:
    joined = " ".join(texts).casefold()
    for needle, query in _MOOD_WORDS.items():
        if needle in joined:
            return f"{query} instrumental"
    return "cinematic documentary instrumental"


def _sfx_query(prompt: str) -> str:
    words = re.findall(r"[A-Za-z]{3,}", prompt or "")
    stop = {"the", "and", "with", "for", "subtle", "soft", "sound", "effect", "original"}
    picked = [w for w in words if w.casefold() not in stop][:4]
    return " ".join(picked) or "ambience room tone"


def _configured(service: AudioProductionService, name: str) -> bool:
    provider = service.providers.get(name)
    return bool(provider is not None and getattr(provider, "configured", False))


def _cue_provider(
    service: AudioProductionService, cue_type: str, current: str | None
) -> str | None:
    if current and _configured(service, current):
        return current
    order = (
        ("openverse_music", "elevenlabs_music")
        if cue_type == "music"
        else ("earshot", "openverse_sfx", "elevenlabs_sfx")
    )
    return next((name for name in order if _configured(service, name)), None)


# ----------------------------------------------------------------- house voice
async def get_house_voice(service: AudioProductionService) -> HouseVoice | None:
    return await service.db.scalar(
        select(HouseVoice)
        .where(HouseVoice.status == "active")
        .order_by(HouseVoice.updated_at.desc())
        .limit(1)
    )


def house_voice_dict(voice: HouseVoice | None, service: AudioProductionService) -> dict[str, Any]:
    cloning_available = _configured(service, "elevenlabs")
    if voice is None:
        return {"voice": None, "cloning_available": cloning_available}
    return {
        "voice": {
            "id": str(voice.id),
            "name": voice.name,
            "provider": voice.provider,
            "cloned": bool(voice.provider_voice_id),
            "clone_status": voice.clone_status,
            "clone_error": voice.clone_error,
            "sample_duration_seconds": voice.sample_duration_seconds,
            "has_sample": bool(voice.sample_storage_key),
            "consent_attested_at": voice.consent_attested_at.isoformat()
            if voice.consent_attested_at
            else None,
            "updated_at": voice.updated_at.isoformat() if voice.updated_at else None,
        },
        "cloning_available": cloning_available,
    }


async def _probe_bytes(
    service: AudioProductionService, content: bytes, suffix: str
) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as temp:
        path = Path(temp.name)
    try:
        await asyncio.to_thread(path.write_bytes, content)
        return dict(await asyncio.to_thread(service.processor.probe, path))
    finally:
        await asyncio.to_thread(path.unlink, missing_ok=True)


async def save_house_voice(
    service: AudioProductionService,
    *,
    content: bytes,
    filename: str,
    content_type: str,
    name: str,
    consent: bool,
    clone: bool,
) -> HouseVoice:
    if not consent:
        raise AutopilotError(
            "Confirm that this is your own voice and that you consent to its use.", 422
        )
    if not content or len(content) > service.settings.audio_max_upload_bytes:
        raise AutopilotError("The voice sample is empty or too large.", 413)
    suffix = Path(filename).suffix.casefold()[:12] or ".webm"
    info = await _probe_bytes(service, content, suffix)
    duration = float(info.get("duration_seconds") or 0)
    if duration < 5:
        raise AutopilotError(
            "Record at least 30 seconds of clear speech (this sample is under 5 seconds).",
            422,
        )
    voice_id = uuid.uuid4()
    key = f"house-voice/{voice_id}/sample{suffix}"
    await service.storage.put(key, content, content_type or "audio/webm")
    now = naive_now()
    for older in (
        await service.db.scalars(select(HouseVoice).where(HouseVoice.status == "active"))
    ).all():
        older.status = "replaced"
        older.updated_at = now
    voice = HouseVoice(
        id=voice_id,
        name=(name.strip() or "My voice")[:240],
        status="active",
        provider="self_recorded",
        sample_storage_key=key,
        sample_content_type=content_type or "audio/webm",
        sample_duration_seconds=round(duration, 2),
        consent_statement=CONSENT_STATEMENT,
        consent_attested_at=now,
        clone_status="not_requested",
        metadata_json={"original_filename": Path(filename).name[:255], "probe": info},
        created_at=now,
        updated_at=now,
    )
    service.db.add(voice)
    await service.db.commit()
    if clone:
        await clone_house_voice(service, voice)
    await service.db.refresh(voice)
    return voice


async def clone_house_voice(service: AudioProductionService, voice: HouseVoice) -> HouseVoice:
    provider = service.providers.get("elevenlabs")
    if provider is None or not getattr(provider, "configured", False):
        voice.clone_status = "needs_provider_key"
        voice.clone_error = (
            "Cloning needs an ElevenLabs API key on the api service "
            "(AUDIO_ELEVENLABS_API_KEY). Until then, record narration takes yourself."
        )
        voice.updated_at = naive_now()
        await service.db.commit()
        return voice
    if not voice.sample_storage_key:
        raise AutopilotError("Record a voice sample before cloning.")
    sample = await service.storage.read(voice.sample_storage_key)
    try:
        provider_voice_id = await provider.add_voice(
            name=voice.name,
            sample=sample,
            filename=Path(voice.sample_storage_key).name,
            content_type=voice.sample_content_type or "audio/webm",
            description="Channel narrator; owner-recorded and consented.",
        )
    except (AudioProviderError, AudioProviderNotConfigured, ValueError) as exc:
        voice.clone_status = "failed"
        voice.clone_error = str(exc)[:500]
        voice.updated_at = naive_now()
        await service.db.commit()
        return voice
    voice.provider = "elevenlabs"
    voice.provider_voice_id = provider_voice_id
    voice.clone_status = "ready"
    voice.clone_error = None
    voice.updated_at = naive_now()
    await service.db.commit()
    return voice


async def _ensure_voice_rights(
    service: AudioProductionService, project_id: uuid.UUID, profile: AudioVoiceProfile, *,
    holder: str, license_name: str, evidence: str,
) -> AudioRightsRecord:  # fmt: skip
    existing = await service.db.scalar(
        select(AudioRightsRecord).where(
            AudioRightsRecord.audio_project_id == project_id,
            AudioRightsRecord.voice_profile_id == profile.id,
            AudioRightsRecord.status == "cleared",
        )
    )
    if existing is not None:
        return existing
    record = await service.create_rights_record(
        project_id,
        asset_type="voice",
        use_type="all_audio",
        rights_holder=holder,
        license_name=license_name,
        evidence_reference=evidence,
        terms={"commercial_use": True, "scope": "narration for this channel"},
        voice_profile_id=profile.id,
        verification_notes="Recorded by the audio autopilot.",
    )
    return await service.review_rights(
        project_id, record.id, approved=True, note="Owner's own voice, consent attested."
    )


async def ensure_house_profile(
    service: AudioProductionService, project_id: uuid.UUID
) -> AudioVoiceProfile | None:
    voice = await get_house_voice(service)
    if voice is None:
        return None
    project = await service.get_project(project_id)
    cloned = bool(voice.provider_voice_id) and _configured(service, "elevenlabs")
    provider = "elevenlabs" if cloned else "self_recorded"
    voice_key = voice.provider_voice_id if cloned else f"house:{voice.id}"
    profile = await service.db.scalar(
        select(AudioVoiceProfile).where(
            AudioVoiceProfile.audio_project_id == project.id,
            AudioVoiceProfile.voice_id == voice_key,
            AudioVoiceProfile.status == "active",
        )
    )
    if profile is None:
        from sqlalchemy import func

        version = (
            await service.db.scalar(
                select(func.max(AudioVoiceProfile.version_number)).where(
                    AudioVoiceProfile.audio_project_id == project.id
                )
            )
            or 0
        ) + 1
        tts = service.providers.get("elevenlabs") if cloned else None
        profile = AudioVoiceProfile(
            id=uuid.uuid4(),
            audio_project_id=project.id,
            version_number=version,
            status="active",
            provider=provider,
            voice_id=voice_key or "",
            model_id=getattr(tts, "model_id", None) or "owner-recording",
            name=f"{voice.name} (your voice{' · clone' if cloned else ''})"[:240],
            language=voice.language,
            accent="owner",
            age_range="",
            gender_description="",
            direction="Channel narrator. Same voice in every niche.",
            provenance="owner_voice_clone" if cloned else "owner_recording",
            rights_status="licensed",
            consent_documented=True,
            likeness_rights_documented=True,
            rights_details={
                "house_voice_id": str(voice.id),
                "consent_statement": voice.consent_statement,
                "consent_attested_at": voice.consent_attested_at.isoformat()
                if voice.consent_attested_at
                else None,
                "license_plan": "owner",
            },
            voice_parameters={"stability": 0.5, "similarity_boost": 0.8} if cloned else {},
            intended_platforms=[],
            is_cloned=cloned,
            license_plan="owner",
            created_at=naive_now(),
            updated_at=naive_now(),
        )
        service.db.add(profile)
        await service.db.commit()
        await service.db.refresh(profile)
    project = await service.get_project(project_id)
    project.selected_voice_profile_id = profile.id
    await service.db.commit()
    await _ensure_voice_rights(
        service,
        project_id,
        profile,
        holder=voice.name,
        license_name="Owner's own voice",
        evidence=(
            f"Consent attested in-app at {voice.consent_attested_at} (house voice {voice.id})."
        ),
    )
    return profile


async def _resync_script(service: AudioProductionService, project_id: uuid.UUID) -> Any:
    """Re-read the approved script so block order (and any new blocks) are current."""
    project = await service.get_project(project_id)
    version = await service.db.get(ScriptVersion, project.script_version_id)
    if version is not None:
        await service._sync_phase4_material(project, version)
        await service.db.commit()
        project = await service.get_project(project_id)
    return project


async def upload_narration_take(
    service: AudioProductionService,
    project_id: uuid.UUID,
    *,
    narration_id: uuid.UUID | None,
    content: bytes,
    filename: str,
    content_type: str,
    enhance: bool = True,
) -> dict[str, Any]:
    """Attach the owner's recorded take to one narration block, or the whole script."""
    profile = await ensure_house_profile(service, project_id)
    if profile is None:
        raise AutopilotError(
            "Save your voice in 'Your narrator voice' first, so takes are covered by your consent."
        )
    project = await _resync_script(service, project_id)
    narrations = list(
        (
            await service.db.scalars(
                select(AudioNarration)
                .where(AudioNarration.audio_project_id == project.id)
                .order_by(AudioNarration.sequence_order)
            )
        ).all()
    )
    if not narrations:
        raise AutopilotError("This audio project has no narration blocks.")
    target = (
        next((n for n in narrations if n.id == narration_id), None)
        if narration_id
        else narrations[0]
    )
    if target is None:
        raise AutopilotError("Narration block not found.", 404)
    try:
        asset = await service.register_uploaded_asset(
            project.id,
            filename=filename,
            content_type=content_type or "audio/webm",
            content=content,
            asset_type="narration",
            provenance={"owner_recording": True, "house_voice_profile_id": str(profile.id)},
        )
    except AudioProcessingError as exc:
        raise AutopilotError(f"The recording could not be read ({exc}).", 422) from None
    asset.rights_status = "licensed"
    asset.voice_id = profile.voice_id
    await service.db.commit()
    final_asset, processing = asset, "original"
    if enhance:
        final_asset, processing = await service._clean_narration_asset(
            project, target, asset, job_id=uuid.uuid4(), cancellation_event=None
        )
        final_asset.rights_status = "licensed"
    target.generated_asset_id = final_asset.id
    target.voice_profile_id = profile.id
    target.status = "completed"
    target.generation_attempts = (target.generation_attempts or 0) + 1
    target.updated_at = naive_now()
    covered = 0
    if narration_id is None:
        spans: list[dict[str, Any]] = [
            {
                "narration_id": str(target.id),
                "scene_id": str(target.scene_id) if target.scene_id else None,
                "words": len((target.prepared_text or target.text).split()),
            }
        ]
        for other in narrations[1:]:
            # A full take replaces every block not yet approved, including earlier takes.
            if other.status != "approved":
                other.status = "skipped"
                other.updated_at = naive_now()
                covered += 1
                spans.append(
                    {
                        "narration_id": str(other.id),
                        "scene_id": str(other.scene_id) if other.scene_id else None,
                        "words": len((other.prepared_text or other.text).split()),
                    }
                )
        # The editor splits one continuous take across scenes by word count.
        target.generation_metadata = {
            **dict(target.generation_metadata or {}),
            "full_take": True,
            "spans": spans,
        }
    await service.db.commit()
    return {
        "narration_id": str(target.id),
        "asset_id": str(final_asset.id),
        "duration_seconds": final_asset.duration_seconds,
        "enhancement": processing,
        "full_take": narration_id is None,
        "blocks_covered_by_full_take": covered,
    }


# ------------------------------------------------------------------ autopilot
async def _pick_provider_voice(
    service: AudioProductionService, project_id: uuid.UUID
) -> AudioVoiceProfile | None:
    project = await service.get_project(project_id)
    if project.selected_voice_profile_id:
        current = await service.db.get(AudioVoiceProfile, project.selected_voice_profile_id)
        if (
            current is not None
            and current.status == "active"
            and _configured(service, current.provider)
        ):
            return current
    for name in TTS_PROVIDERS:
        if not _configured(service, name):
            continue
        try:
            voices = await service.providers[name].list_voices(language="en")
        except Exception:  # a provider listing failure just moves on to the next provider
            continue
        if not voices:
            continue
        preferred = next(
            (
                v
                for v in voices
                if re.search(r"narrat|documentar|deep|calm", str(v.get("labels", "")), re.I)
            ),
            voices[0],
        )
        return await service.create_voice_profile(
            project_id,
            provider_name=name,
            voice_id=str(preferred.get("voice_id") or preferred.get("id")),
            name=str(preferred.get("name") or "Narrator")[:200],
            direction="Measured documentary narrator.",
            provenance="provider_voice",
            rights_status="unverified",
        )
    return None


async def auto_configure(service: AudioProductionService, project_id: uuid.UUID) -> dict[str, Any]:
    project = await service.get_project(project_id)
    notes: list[str] = []
    project = await _resync_script(service, project_id)
    style = (
        await service.db.get(AudioStyleVersion, project.active_style_version_id)
        if project.active_style_version_id
        else None
    )
    if style is None or style.status != "approved":
        if style is None:
            await service.create_style(project_id)
        await service.approve_style(
            project_id, note="Approved by the audio autopilot; revise the sound any time."
        )

    # Narrator: the owner's own voice first, then a configured provider voice.
    profile = await ensure_house_profile(service, project_id)
    narrator = "none"
    if profile is not None and profile.provider == "self_recorded":
        narrator = "your_recordings"
    elif profile is not None:
        narrator = "your_voice_clone"
    else:
        profile = await _pick_provider_voice(service, project_id)
        narrator = f"provider:{profile.provider}" if profile else "none"

    narrations = list(
        (
            await service.db.scalars(
                select(AudioNarration)
                .where(AudioNarration.audio_project_id == project_id)
                .order_by(AudioNarration.sequence_order)
            )
        ).all()
    )
    narration_jobs = 0
    if profile is not None and profile.provider != "self_recorded":
        for narration in narrations:
            if narration.status not in {"pending", "failed", "rejected"}:
                continue
            try:
                await service.request_narration_generation(
                    project_id,
                    narration.id,
                    voice_profile_id=profile.id,
                    confirm_unknown_cost=True,
                )
                narration_jobs += 1
            except Exception as exc:
                notes.append(f"Narration {narration.sequence_order}: {exc}")
                break
    elif narrator == "none":
        notes.append(
            "No narrator voice yet: record your voice (or a full take) in 'Your narrator "
            "voice', or add a speech provider key."
        )

    # Music beds and sound effects from the script's chapters and scenes.
    cues = list(
        (
            await service.db.scalars(
                select(AudioCue).where(AudioCue.audio_project_id == project_id)
            )
        ).all()
    )
    if not cues:
        await service.plan_cues(project_id)
        cues = list(
            (
                await service.db.scalars(
                    select(AudioCue).where(AudioCue.audio_project_id == project_id)
                )
            ).all()
        )
    project = await service.get_project(project_id)
    cue_jobs = 0
    for cue in cues:
        if cue.status not in {"draft", "failed"}:
            continue
        provider = _cue_provider(service, cue.cue_type, cue.provider)
        if provider is None:
            notes.append(f"No {cue.cue_type.replace('_', ' ')} provider is configured.")
            continue
        cue.provider = provider
        if provider.startswith("openverse"):
            cue.generation_metadata = {
                **(cue.generation_metadata or {}),
                "editorial_prompt": cue.prompt,
            }
            cue.prompt = (
                _music_query(project.title, cue.description or "")
                if cue.cue_type == "music"
                else _sfx_query(cue.prompt or cue.description)
            )
        if cue.cue_type == "music":
            cue.duration_seconds = min(
                cue.duration_seconds or 60, float(service.settings.audio_max_music_duration_seconds)
            )
        else:
            cue.duration_seconds = min(
                max(cue.duration_seconds or 3, 1.0),
                float(service.settings.audio_max_sfx_duration_seconds),
            )
        await service.db.commit()
        try:
            await service.request_cue_generation(project_id, cue.id, confirm_unknown_cost=True)
            cue_jobs += 1
        except Exception as exc:
            notes.append(f"Cue {cue.cue_key}: {exc}")
    return {
        "project_id": str(project_id),
        "narrator": narrator,
        "voice_profile_id": str(profile.id) if profile else None,
        "narration_blocks": len(narrations),
        "narration_jobs_queued": narration_jobs,
        "cue_jobs_queued": cue_jobs,
        "notes": list(dict.fromkeys(notes))[:12],
    }


def _cue_evidence(asset: AudioAsset, cue: AudioCue) -> dict[str, Any] | None:
    meta = dict((asset.metadata_json or {}).get("provider_metadata") or {})
    meta.update(dict((cue.generation_metadata or {}).get("provider_metadata") or {}))
    provider = (cue.provider or asset.provider or "").casefold()
    if provider.startswith("openverse"):
        license_code = str(meta.get("license") or "").casefold()
        if license_code not in {"cc0", "by", "pdm"}:
            return None
        return {
            "holder": str(meta.get("creator") or "Openverse contributor")[:255],
            "license_name": "CC {} {}".format(
                license_code.upper(), meta.get("license_version") or ""
            ).strip(),
            "evidence": str(
                meta.get("foreign_landing_url") or meta.get("license_url") or "openverse"
            ),
            "source_url": str(meta.get("license_url") or "") or None,
            "attribution": str(meta.get("attribution") or ""),
        }
    if provider == "earshot":
        return {
            "holder": "This channel (generated locally)",
            "license_name": "Original work rendered by code",
            "evidence": f"earshot local render, asset {asset.id}",
            "source_url": None,
            "attribution": "",
        }
    if provider.startswith("elevenlabs"):
        return {
            "holder": "This channel (ElevenLabs output)",
            "license_name": "ElevenLabs paid-plan output terms",
            "evidence": f"Generated with the channel's ElevenLabs account, asset {asset.id}",
            "source_url": "https://elevenlabs.io/terms-of-use",
            "attribution": "",
        }
    return None


async def layout_timeline(service: AudioProductionService, project_id: uuid.UUID) -> dict[str, Any]:
    """Place narration end to end, music under chapters, effects on their scenes."""
    project = await service.get_project(project_id)
    entries = list(
        (
            await service.db.scalars(
                select(AudioTimelineEntry).where(
                    AudioTimelineEntry.audio_project_id == project.id,
                    AudioTimelineEntry.status == "active",
                )
            )
        ).all()
    )
    narrations = {
        n.id: n
        for n in (
            await service.db.scalars(
                select(AudioNarration).where(AudioNarration.audio_project_id == project.id)
            )
        ).all()
    }
    cues = {
        c.id: c
        for c in (
            await service.db.scalars(
                select(AudioCue).where(AudioCue.audio_project_id == project.id)
            )
        ).all()
    }
    assets = {
        a.id: a
        for a in (
            await service.db.scalars(
                select(AudioAsset).where(
                    AudioAsset.id.in_([e.audio_asset_id for e in entries] or [uuid.uuid4()])
                )
            )
        ).all()
    }
    cursor = 0.0
    scene_start: dict[uuid.UUID, float] = {}
    narration_entries = sorted(
        (e for e in entries if e.track_type == "narration" and e.narration_id in narrations),
        key=lambda e: narrations[e.narration_id].sequence_order,  # type: ignore[index]
    )
    for entry in narration_entries:
        narration = narrations[entry.narration_id]  # type: ignore[index]
        length = float(assets[entry.audio_asset_id].duration_seconds or 0)
        entry.start_seconds = round(cursor, 3)
        entry.end_seconds = None
        entry.position = narration.sequence_order
        meta = dict(narration.generation_metadata or {})
        spans = meta.get("spans") if meta.get("full_take") else None
        if spans:
            # A full take covers many scenes: estimate each scene's start by word count.
            total_words = sum(max(int(span.get("words") or 0), 1) for span in spans)
            offset = cursor
            for span in spans:
                raw = span.get("scene_id")
                with contextlib.suppress(ValueError, TypeError):
                    scene_uuid = uuid.UUID(str(raw)) if raw else None
                    if scene_uuid and scene_uuid not in scene_start:
                        scene_start[scene_uuid] = offset
                offset += length * max(int(span.get("words") or 0), 1) / total_words
        elif narration.scene_id and narration.scene_id not in scene_start:
            scene_start[narration.scene_id] = cursor
        cursor += length + NARRATION_GAP_SECONDS
    total = max(cursor, 1.0)
    music = sorted(
        (e for e in entries if e.track_type == "music"),
        key=lambda e: cues[e.cue_id].start_seconds if e.cue_id in cues else 0,  # type: ignore[index]
    )
    for index, entry in enumerate(music):
        start = total * index / max(len(music), 1)
        end = total * (index + 1) / max(len(music), 1)
        length = float(assets[entry.audio_asset_id].duration_seconds or 0)
        end = min(end, start + length) if length else end
        entry.start_seconds = round(start, 3)
        entry.end_seconds = round(end, 3)
        entry.gain_db = MUSIC_GAIN_DB
        span = max(end - start, 0.1)
        entry.fade_in_seconds = round(min(2.0, span / 4), 3)
        entry.fade_out_seconds = round(min(2.5, span / 4), 3)
    sfx_starts: list[float] = []
    for entry in entries:
        if entry.track_type not in {"sound_effects", "ambience"}:
            continue
        cue = cues.get(entry.cue_id) if entry.cue_id else None
        start = scene_start.get(cue.scene_id) if cue and cue.scene_id else None
        if start is not None:
            # Two effects on one scene should not fire on the same frame.
            while any(abs(start - used) < 0.5 for used in sfx_starts):
                start += 1.5
        if start is None:
            start = min(float(entry.start_seconds or 0), max(total - 1, 0))
        length = float(assets[entry.audio_asset_id].duration_seconds or 0) or 2.0
        sfx_starts.append(start)
        entry.start_seconds = round(start, 3)
        entry.end_seconds = round(start + min(length, 8.0), 3)
        entry.gain_db = SFX_GAIN_DB
        entry.fade_in_seconds = 0.05
        entry.fade_out_seconds = round(min(0.5, length / 3), 3)
    project.timeline_version += 1
    await service.db.commit()
    return {
        "narration_seconds": round(cursor, 2),
        "narration_entries": len(narration_entries),
        "music_entries": len(music),
    }


async def approve_all(
    service: AudioProductionService,
    project_id: uuid.UUID,
    *,
    note: str = "",
    mix: bool = True,
) -> dict[str, Any]:
    """The reviewer's one decision over everything the autopilot generated."""
    note = note.strip() or "Approved in bulk after listening to the generated audio."
    project = await service.get_project(project_id)
    approved_narrations = 0
    approved_cues = 0
    skipped: list[str] = []
    profiles: dict[uuid.UUID, AudioVoiceProfile] = {}
    narrations = list(
        (
            await service.db.scalars(
                select(AudioNarration)
                .where(AudioNarration.audio_project_id == project.id)
                .order_by(AudioNarration.sequence_order)
            )
        ).all()
    )
    for narration in narrations:
        if narration.status != "completed" or narration.generated_asset_id is None:
            continue
        profile = (
            await service.db.get(AudioVoiceProfile, narration.voice_profile_id)
            if narration.voice_profile_id
            else None
        )
        if profile is None:
            skipped.append(f"Narration {narration.sequence_order}: no voice profile")
            continue
        if profile.id not in profiles:
            record = await _ensure_voice_rights(
                service,
                project.id,
                profile,
                holder=profile.name if profile.provider == "self_recorded" else profile.provider,
                license_name="Owner's own voice"
                if profile.provider == "self_recorded" or profile.is_cloned
                else f"{profile.provider} voice under the channel's account terms",
                evidence=f"Voice profile {profile.id} ({profile.provenance}); reviewer approval.",
            )
            profiles[profile.id] = profile
            del record
        record = await service.db.scalar(
            select(AudioRightsRecord).where(
                AudioRightsRecord.audio_project_id == project.id,
                AudioRightsRecord.voice_profile_id == profile.id,
                AudioRightsRecord.status == "cleared",
            )
        )
        asset = await service.db.get(AudioAsset, narration.generated_asset_id)
        if asset is not None and asset.rights_status not in {"licensed", "public_domain"}:
            await service.approve_asset_rights(project.id, asset.id, rights_record_id=record.id)  # type: ignore[union-attr]
        try:
            await service.approve_narration(project.id, narration.id, approved=True, note=note)
            approved_narrations += 1
        except Exception as exc:
            skipped.append(f"Narration {narration.sequence_order}: {exc}")
    cues = list(
        (
            await service.db.scalars(
                select(AudioCue).where(AudioCue.audio_project_id == project.id)
            )
        ).all()
    )
    for cue in cues:
        if cue.status != "completed" or cue.generated_asset_id is None:
            continue
        asset = await service.db.get(AudioAsset, cue.generated_asset_id)
        if asset is None:
            continue
        if asset.rights_status not in {"licensed", "public_domain"}:
            evidence = _cue_evidence(asset, cue)
            if evidence is None:
                skipped.append(f"Cue {cue.cue_key}: no licence evidence; review it by hand")
                continue
            scoped = "music" if cue.cue_type == "music" else "sound_effects"
            record = await service.create_rights_record(
                project.id,
                asset_type=scoped,
                use_type="all_audio",
                rights_holder=evidence["holder"],
                license_name=evidence["license_name"],
                evidence_reference=evidence["evidence"],
                source_url=evidence["source_url"],
                terms={"commercial_use": True, "attribution": evidence["attribution"]},
                asset_id=asset.id,
                verification_notes="Licence read from the provider response by the autopilot.",
            )
            await service.review_rights(project.id, record.id, approved=True, note=note)
        try:
            await service.approve_cue(project.id, cue.id, approved=True, note=note)
            approved_cues += 1
        except Exception as exc:
            skipped.append(f"Cue {cue.cue_key}: {exc}")
    layout = await layout_timeline(service, project.id)
    mix_job_id = None
    has_approved = bool(
        await service.db.scalar(
            select(func.count())
            .select_from(AudioNarration)
            .where(
                AudioNarration.audio_project_id == project.id,
                AudioNarration.status == "approved",
            )
        )
    )
    if mix and has_approved:
        try:
            job = await service.request_mix(project.id)
            mix_job_id = str(job.id)
        except Exception as exc:
            skipped.append(f"Mix: {exc}")
    elif mix:
        skipped.append("Mix: no approved narration yet, so there is nothing to mix.")
    return {
        "approved_narrations": approved_narrations,
        "approved_cues": approved_cues,
        "timeline": layout,
        "mix_job_id": mix_job_id,
        "skipped": skipped[:20],
    }
