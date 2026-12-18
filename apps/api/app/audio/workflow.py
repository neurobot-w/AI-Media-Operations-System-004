from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shutil
import tempfile
import threading
import uuid
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, cast

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.audio import reclaim
from app.audio.agents import (
    COMMON_AUDITION_TEXT,
    AudioDirectorAgent,
    AudioEngineeringAndMixingAgent,
    AudioQualityAndRightsAgent,
    MusicCompositionAndLibraryAgent,
    NarrationGenerationAgent,
    PronunciationAndNarrationPreparationAgent,
    SoundEffectsAndAmbienceAgent,
    VoiceCastingAndDirectionAgent,
)
from app.audio.processing import (
    AudioProcessCancelled,
    AudioProcessingError,
    FFmpegAudioProcessor,
)
from app.audio.providers import (
    AudioProviderError,
    AudioProviderNotConfigured,
    GeneratedAudio,
    build_audio_providers,
)
from app.audio.storage import build_audio_asset_storage
from app.core.config import Settings, get_settings
from app.core.niche_context import load_niche_summary, niche_context_text
from app.core.spoken_text import spoken_text
from app.models.audio import (
    AudioAgentRun,
    AudioAlignmentRecord,
    AudioApprovalEvent,
    AudioAsset,
    AudioCostRecord,
    AudioCue,
    AudioJob,
    AudioMixSession,
    AudioNarration,
    AudioProject,
    AudioPronunciation,
    AudioProviderHealth,
    AudioQualityReview,
    AudioRightsRecord,
    AudioStem,
    AudioStyleVersion,
    AudioTimelineEntry,
    AudioVoiceAudition,
    AudioVoiceProfile,
)
from app.models.storytelling import (
    NarrationBlock,
    ScriptChapter,
    ScriptProject,
    ScriptScene,
    ScriptVersion,
)
from app.models.visual import VisualAsset, VisualProject, VisualStyleVersion

logger = logging.getLogger(__name__)


def _mix_byte_limit(settings: Settings, config: dict[str, Any]) -> int:
    """Largest file a mix output may be: the longest allowed programme as stereo PCM."""
    bytes_per_second = int(config["sample_rate"]) * 2 * (int(config["bit_depth"]) // 8)
    pcm = bytes_per_second * int(settings.audio_max_duration_seconds) + 1_000_000
    return max(int(settings.audio_max_generated_bytes), pcm)


class AudioWorkflowError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


class StoryNotReadyError(AudioWorkflowError):
    pass


class AudioStorage(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> str: ...

    async def read(self, key: str) -> bytes: ...

    async def delete(self, key: str) -> None: ...

    async def close(self) -> None: ...


_AGENT_CLASSES: dict[str, type[Any]] = {
    "audio_director": AudioDirectorAgent,
    "voice_casting": VoiceCastingAndDirectionAgent,
    "narration_preparation": PronunciationAndNarrationPreparationAgent,
    "music_composition": MusicCompositionAndLibraryAgent,
    "sound_effects": SoundEffectsAndAmbienceAgent,
    "narration_generation": NarrationGenerationAgent,
    "audio_engineering": AudioEngineeringAndMixingAgent,
    "quality_rights": AudioQualityAndRightsAgent,
}


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _json(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _as_json(value: Any) -> dict[str, Any]:
    return _json(value) if isinstance(value, dict) else {}


def _default_cue_provider(settings: Settings, cue_type: str) -> str:
    """Map the configured media providers onto the cue-provider registry keys."""
    if cue_type == "music":
        return {
            "elevenlabs": "elevenlabs_music",
            "openverse": "openverse_music",
        }.get(settings.audio_music_provider, "elevenlabs_music")
    return {
        "elevenlabs": "elevenlabs_sfx",
        "openverse": "openverse_sfx",
        "earshot": "earshot",
    }.get(settings.audio_sfx_provider, "elevenlabs_sfx")


def _normalize_provider_text(value: str) -> str:
    # Never return raw provider response bodies, input text, or credentials in an error message.
    return re.sub(r"[\r\n\t]+", " ", value)[:500]


def _word_tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:['’][^\W_]+)?|[^\w\s]", text, flags=re.UNICODE)


def _reject_voice_imitation(direction: str) -> None:
    patterns = (
        (
            r"\b(?:clone|imitate|impersonate|copy)\b.{0,80}"
            r"\b(?:voice|person|actor|performer|celebrity|historical figure)\b"
        ),
        r"\bvoice of\s+[A-Z][^,.!?]{0,80}",
        r"\bsound(?:s)? like\s+[A-Z][^,.!?]{0,80}",
        r"\bin the voice of\b",
    )
    if any(re.search(pattern, direction, flags=re.IGNORECASE) for pattern in patterns):
        raise AudioWorkflowError(
            "Voice imitation or cloning is blocked without documented, explicit "
            "rights and consent.",
            status_code=409,
        )


def _storage_extension(content_type: str, fallback: str = "wav") -> str:
    normalized = content_type.split(";", 1)[0].strip().casefold()
    known = {
        "audio/wav": "wav",
        "audio/x-wav": "wav",
        "audio/mpeg": "mp3",
        "audio/mp3": "mp3",
        "audio/ogg": "ogg",
        "audio/flac": "flac",
        "audio/aac": "aac",
        "audio/mp4": "m4a",
        "audio/opus": "opus",
    }
    return known.get(normalized, fallback)


def _scoped_asset_type(asset_type: str) -> str:
    if asset_type in {"narration", "narration_source", "narration_chunk", "voice_audition"}:
        return "voice"
    if asset_type == "music":
        return "music"
    if asset_type in {"sound_effect", "ambience", "transition", "stem", "master", "preview"}:
        return asset_type if asset_type in {"stem", "master", "preview"} else "sound_effects"
    return "all_audio"


class AudioProductionService:
    """Audio department orchestration over the existing async Phase 4/5 database."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        settings: Settings | None = None,
        storage: AudioStorage | None = None,
        providers: dict[str, Any] | None = None,
        processor: FFmpegAudioProcessor | None = None,
        processor_factory: Callable[[Settings], FFmpegAudioProcessor] = FFmpegAudioProcessor,
    ) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.storage = storage or build_audio_asset_storage(self.settings)
        self.providers = (
            providers if providers is not None else build_audio_providers(self.settings)
        )
        self.processor = processor or processor_factory(self.settings)

    async def close(self) -> None:
        await asyncio.gather(
            *(
                provider.close()
                for provider in self.providers.values()
                if hasattr(provider, "close")
            ),
            self.storage.close(),
            return_exceptions=True,
        )

    async def provider_status(self) -> dict[str, Any]:
        health_rows = (
            await self.db.scalars(
                select(AudioProviderHealth).order_by(AudioProviderHealth.provider)
            )
        ).all()
        health = {(item.provider, item.capability): item for item in health_rows}
        providers: dict[str, Any] = {}
        for name, provider in self.providers.items():
            capability = (
                "tts"
                if "tts" in provider.capabilities
                else ("music" if "music" in provider.capabilities else "sound_effects")
            )
            row = health.get((name, capability))
            providers[name] = {
                "configured": bool(provider.configured),
                "model_id": provider.model_id,
                "capabilities": _json(provider.capabilities),
                "health_status": row.status
                if row
                else ("configured_not_live_tested" if provider.configured else "not_configured"),
                "last_success_at": row.last_success_at if row else None,
                "last_error_category": row.last_error_category if row else None,
                "live_tested": bool(
                    row
                    and row.last_success_at is not None
                    and getattr(provider, "is_live_provider", False)
                ),
            }
        return {
            "providers": providers,
            "processing": self.processor.capabilities(),
            "generation_enabled": self.settings.audio_generation_enabled,
            "worker_enabled": self.settings.audio_worker_enabled,
            "max_duration_seconds": self.settings.audio_max_duration_seconds,
            "commercial_approval_requires_rights_evidence": True,
            "unknown_provider_cost_confirmation_required": (
                self.settings.audio_require_unknown_cost_confirmation
            ),
        }

    async def list_projects(self, *, limit: int = 50, offset: int = 0) -> list[AudioProject]:
        return list(
            (
                await self.db.scalars(
                    select(AudioProject)
                    .order_by(AudioProject.updated_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        )

    async def count_projects(self) -> int:
        return int(await self.db.scalar(select(func.count()).select_from(AudioProject)) or 0)

    async def get_project(
        self, project_id: uuid.UUID, *, load_relations: bool = False
    ) -> AudioProject:
        query = select(AudioProject).where(AudioProject.id == project_id)
        if load_relations:
            query = query.options(
                selectinload(AudioProject.narrations),
                selectinload(AudioProject.timeline_entries).selectinload(
                    AudioTimelineEntry.audio_asset
                ),
                selectinload(AudioProject.cues),
                selectinload(AudioProject.assets),
                selectinload(AudioProject.voice_profiles),
                selectinload(AudioProject.stems),
            )
        project = await self.db.scalar(query)
        if project is None:
            raise AudioWorkflowError("Audio project not found.", status_code=404)
        return project

    async def get_project_snapshot(self, project_id: uuid.UUID) -> dict[str, Any]:
        project = await self.get_project(project_id, load_relations=True)
        narrations = list(
            (
                await self.db.scalars(
                    select(AudioNarration)
                    .where(AudioNarration.audio_project_id == project.id)
                    .order_by(AudioNarration.sequence_order)
                )
            ).all()
        )
        timeline = await self.list_timeline(project.id, include_inactive=True)
        cues = list(
            (
                await self.db.scalars(
                    select(AudioCue)
                    .where(AudioCue.audio_project_id == project.id)
                    .order_by(AudioCue.start_seconds, AudioCue.created_at)
                )
            ).all()
        )
        assets = list(
            (
                await self.db.scalars(
                    select(AudioAsset)
                    .where(AudioAsset.audio_project_id == project.id)
                    .order_by(AudioAsset.created_at.desc())
                    .limit(300)
                )
            ).all()
        )
        profiles = list(
            (
                await self.db.scalars(
                    select(AudioVoiceProfile)
                    .where(AudioVoiceProfile.audio_project_id == project.id)
                    .order_by(AudioVoiceProfile.version_number.desc())
                )
            ).all()
        )
        pronunciations = list(
            (
                await self.db.scalars(
                    select(AudioPronunciation)
                    .where(AudioPronunciation.audio_project_id == project.id)
                    .order_by(AudioPronunciation.term_normalized)
                )
            ).all()
        )
        rights = list(
            (
                await self.db.scalars(
                    select(AudioRightsRecord)
                    .where(AudioRightsRecord.audio_project_id == project.id)
                    .order_by(AudioRightsRecord.created_at.desc())
                )
            ).all()
        )
        jobs = list(
            (
                await self.db.scalars(
                    select(AudioJob)
                    .where(AudioJob.audio_project_id == project.id)
                    .order_by(AudioJob.created_at.desc())
                    .limit(100)
                )
            ).all()
        )
        stems = list(
            (
                await self.db.scalars(
                    select(AudioStem)
                    .where(AudioStem.audio_project_id == project.id)
                    .order_by(AudioStem.created_at.desc())
                )
            ).all()
        )
        styles = list(
            (
                await self.db.scalars(
                    select(AudioStyleVersion)
                    .where(AudioStyleVersion.audio_project_id == project.id)
                    .order_by(AudioStyleVersion.version_number.desc())
                )
            ).all()
        )
        reviews = list(
            (
                await self.db.scalars(
                    select(AudioQualityReview)
                    .where(AudioQualityReview.audio_project_id == project.id)
                    .order_by(AudioQualityReview.created_at.desc())
                )
            ).all()
        )
        integration = _as_json(project.project_metadata).get("integration", {})
        return {
            "project": project,
            "narrations": narrations,
            "timeline": timeline,
            "cues": cues,
            "assets": assets,
            "voice_profiles": profiles,
            "pronunciations": pronunciations,
            "rights_records": rights,
            "jobs": jobs,
            "stems": stems,
            "styles": styles,
            "quality_reviews": reviews,
            "phase_integration": integration,
        }

    async def create_project(
        self,
        script_project_id: uuid.UUID,
        *,
        visual_project_id: uuid.UUID | None = None,
        title: str | None = None,
        owner_id: uuid.UUID | None = None,
    ) -> AudioProject:
        script = await self.db.get(ScriptProject, script_project_id)
        if script is None:
            raise AudioWorkflowError("Phase 4 script project not found.", status_code=404)
        version = await self._active_script_version(script)
        existing = await self.db.scalar(
            select(AudioProject).where(AudioProject.script_version_id == version.id)
        )
        if existing is not None:
            if visual_project_id is not None:
                await self._validate_visual_project(visual_project_id, script.id, version.id)
                if existing.visual_project_id not in {None, visual_project_id}:
                    raise AudioWorkflowError(
                        "This script version already links to a different Phase 5 project.",
                        status_code=409,
                    )
                existing.visual_project_id = visual_project_id
            if owner_id is not None:
                existing.owner_id = owner_id
            await self._sync_phase4_material(existing, version)
            await self.db.commit()
            return await self.get_project(existing.id, load_relations=True)
        if visual_project_id is not None:
            await self._validate_visual_project(visual_project_id, script.id, version.id)
        project = AudioProject(
            id=uuid.uuid4(),
            script_project_id=script.id,
            script_version_id=version.id,
            visual_project_id=visual_project_id,
            owner_id=owner_id,
            title=(title or version.title or script.title or "Untitled audio project").strip()[
                :500
            ],
            status="draft",
            settings={
                "sample_rate": self.settings.audio_default_sample_rate,
                "bit_depth": self.settings.audio_default_bit_depth,
                "target_loudness_lufs": self.settings.audio_default_loudness_lufs,
                "true_peak_dbtp": self.settings.audio_default_true_peak_dbtp,
                "loudness_range_lu": self.settings.audio_default_loudness_range_lu,
            },
            max_project_cost_usd=self.settings.audio_max_project_cost_usd,
            project_metadata={"phase": 6},
            mix_metadata={},
            timeline_version=0,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        self.db.add(project)
        try:
            await self.db.flush()
            await self._sync_phase4_material(project, version)
            await self.db.commit()
        except IntegrityError:
            await self.db.rollback()
            existing = await self.db.scalar(
                select(AudioProject).where(AudioProject.script_version_id == version.id)
            )
            if existing:
                return await self.get_project(existing.id, load_relations=True)
            raise
        await self.db.refresh(project)
        return await self.get_project(project.id, load_relations=True)

    async def _active_script_version(self, script: ScriptProject) -> ScriptVersion:
        if script.active_version_id is None or script.status != "approved":
            raise StoryNotReadyError(
                "Audio production requires a human-approved active Phase 4 script.", status_code=409
            )
        version = await self.db.get(ScriptVersion, script.active_version_id)
        if version is None or version.project_id != script.id or version.status != "approved":
            raise StoryNotReadyError(
                "The active Phase 4 script version is missing or not approved.", status_code=409
            )
        return version

    async def _validate_visual_project(
        self,
        visual_project_id: uuid.UUID,
        script_project_id: uuid.UUID,
        script_version_id: uuid.UUID,
        *,
        require_approved_style: bool = True,
    ) -> VisualProject:
        visual = await self.db.get(VisualProject, visual_project_id)
        if visual is None:
            raise AudioWorkflowError("Phase 5 visual project not found.", status_code=404)
        if (
            visual.script_project_id != script_project_id
            or visual.script_version_id != script_version_id
        ):
            raise AudioWorkflowError(
                "Phase 4 and Phase 5 projects must use the same approved script version.",
                status_code=409,
            )
        if require_approved_style:
            style_id = visual.active_style_version_id
            style = await self.db.get(VisualStyleVersion, style_id) if style_id else None
            if style is None or style.visual_project_id != visual.id or style.status != "approved":
                raise AudioWorkflowError(
                    "The linked Phase 5 project must have an approved active visual style.",
                    status_code=409,
                )
        return visual

    async def _sync_phase4_material(self, project: AudioProject, version: ScriptVersion) -> None:
        script = await self.db.get(ScriptProject, version.project_id)
        if (
            script is None
            or script.active_version_id != version.id
            or script.status != "approved"
            or version.status != "approved"
        ):
            raise StoryNotReadyError(
                "The Phase 4 script approval changed; create audio from the "
                "current approved version.",
                status_code=409,
            )
        chapters = list(
            (
                await self.db.scalars(
                    select(ScriptChapter)
                    .where(ScriptChapter.version_id == version.id)
                    .order_by(ScriptChapter.order_index, ScriptChapter.id)
                )
            ).all()
        )
        if not chapters:
            raise StoryNotReadyError(
                "The approved Phase 4 script contains no chapters.", status_code=409
            )
        chapter_ids = [chapter.id for chapter in chapters]
        blocks = list(
            (
                await self.db.scalars(
                    select(NarrationBlock)
                    .where(NarrationBlock.chapter_id.in_(chapter_ids))
                    .order_by(
                        NarrationBlock.chapter_id, NarrationBlock.order_index, NarrationBlock.id
                    )
                )
            ).all()
        )
        scenes = list(
            (
                await self.db.scalars(
                    select(ScriptScene)
                    .where(ScriptScene.version_id == version.id)
                    .order_by(ScriptScene.chapter_id, ScriptScene.order_index)
                )
            ).all()
        )
        if not blocks:
            raise StoryNotReadyError(
                "The approved Phase 4 script contains no narration blocks.", status_code=409
            )
        chapter_by_id = {chapter.id: chapter for chapter in chapters}
        # Order by the chapter's position in the script, not its random UUID; otherwise
        # narration plays chapters out of order.
        blocks.sort(
            key=lambda item: (
                chapter_by_id[item.chapter_id].order_index
                if item.chapter_id in chapter_by_id
                else 1_000_000,
                item.order_index,
            )
        )
        scenes.sort(
            key=lambda item: (
                chapter_by_id[item.chapter_id].order_index
                if item.chapter_id in chapter_by_id
                else 1_000_000,
                item.order_index,
            )
        )
        scene_by_id = {str(scene.id): scene for scene in scenes}
        scene_for_block: dict[uuid.UUID, uuid.UUID] = {}
        for scene in scenes:
            for block_id in scene.narration_block_ids or []:
                with suppress(ValueError, TypeError):
                    scene_for_block.setdefault(uuid.UUID(str(block_id)), scene.id)
        for block in blocks:
            if block.scene_ids:
                for scene_ref_id in block.scene_ids:
                    if str(scene_ref_id) in scene_by_id:
                        scene_for_block.setdefault(block.id, scene_by_id[str(scene_ref_id)].id)
                        break
        current_rows = list(
            (
                await self.db.scalars(
                    select(AudioNarration).where(AudioNarration.audio_project_id == project.id)
                )
            ).all()
        )
        existing = {row.source_narration_block_id: row for row in current_rows}
        spoken_by_block = {block.id: spoken_text(block.text) for block in blocks}
        total_chars = sum(len(text) for text in spoken_by_block.values())
        if total_chars > self.settings.audio_max_project_characters:
            raise StoryNotReadyError(
                "The approved script exceeds the configured audio character limit.", status_code=413
            )
        scene_count = 0
        for order, block in enumerate(item for item in blocks if spoken_by_block[item.id]):
            chapter = chapter_by_id[block.chapter_id]
            narration = existing.get(block.id)
            scene_id = scene_for_block.get(block.id)
            if narration is None:
                narration = AudioNarration(
                    id=uuid.uuid4(),
                    audio_project_id=project.id,
                    source_narration_block_id=block.id,
                    chapter_id=chapter.id,
                    chapter_number=chapter.order_index + 1,
                    block_number=block.order_index + 1,
                    scene_id=scene_id,
                    text=spoken_by_block[block.id],
                    delivery_notes=block.delivery_notes,
                    prepared_text="",
                    sequence_order=order,
                    status="pending",
                    generation_attempts=0,
                    alignment_data=[],
                    preparation_metadata={},
                    generation_metadata={},
                    created_at=utcnow(),
                    updated_at=utcnow(),
                )
                self.db.add(narration)
            else:
                # Position always follows the script, even for recorded or approved takes.
                narration.sequence_order = order
                narration.chapter_number = chapter.order_index + 1
                if narration.status not in {"completed", "approved"}:
                    narration.chapter_id = chapter.id
                    narration.chapter_number = chapter.order_index + 1
                    narration.block_number = block.order_index + 1
                    narration.scene_id = scene_id
                    narration.text = spoken_by_block[block.id]
                    narration.delivery_notes = block.delivery_notes
                    narration.sequence_order = order
                    narration.updated_at = utcnow()
            scene_count += int(scene_id is not None)
        integration: dict[str, Any] = {
            "script_project_id": str(script.id),
            "script_version_id": str(version.id),
            "script_version_number": version.version_number,
            "script_status": version.status,
            "phase4_chapter_count": len(chapters),
            "phase4_narration_block_count": len(blocks),
            "phase4_scene_count": len(scenes),
            "scene_linked_narration_count": scene_count,
            "synchronized_at": utcnow().isoformat(),
        }
        if project.visual_project_id is not None:
            visual = await self._validate_visual_project(
                project.visual_project_id, script.id, version.id, require_approved_style=False
            )
            visuals = list(
                (
                    await self.db.scalars(
                        select(VisualAsset)
                        .where(VisualAsset.visual_project_id == visual.id)
                        .order_by(VisualAsset.created_at)
                    )
                ).all()
            )
            integration["phase5_visual_project_id"] = str(visual.id)
            integration["phase5_active_style_version_id"] = (
                str(visual.active_style_version_id) if visual.active_style_version_id else None
            )
            integration["phase5_visual_asset_count"] = len(visuals)
            integration["phase5_visual_references"] = [
                {
                    "asset_id": str(item.id),
                    "script_scene_id": str(item.script_scene_id) if item.script_scene_id else None,
                    "status": item.status,
                    "asset_type": item.asset_type,
                    "model": item.model,
                }
                for item in visuals
            ]
        project.project_metadata = {
            **_as_json(project.project_metadata),
            "integration": integration,
        }
        project.updated_at = utcnow()
        self._record_agent_run(
            project,
            "audio_director",
            "completed",
            {
                "phase4_narration_blocks": len(blocks),
                "phase4_scenes": len(scenes),
                "phase5_linked": bool(project.visual_project_id),
            },
            "Approved Phase 4 script blocks and scenes were synchronized "
            "without modifying the source script.",
        )
        await self.db.flush()

    async def create_style(
        self,
        project_id: uuid.UUID,
        *,
        preferences: dict[str, Any] | None = None,
        revision_note: str = "",
    ) -> AudioStyleVersion:
        project = await self.get_project(project_id)
        script = await self.db.get(ScriptProject, project.script_project_id)
        version = await self._active_script_version(script) if script else None
        if version is None:
            raise StoryNotReadyError(
                "The approved Phase 4 script is no longer available.", status_code=409
            )
        last = await self.db.scalar(
            select(func.max(AudioStyleVersion.version_number)).where(
                AudioStyleVersion.audio_project_id == project.id
            )
        )
        preferences = dict(preferences or {})
        if not preferences.get("niche_context"):
            context = niche_context_text(await load_niche_summary(self.db))
            if context:
                preferences["niche_context"] = context
        bible = AudioDirectorAgent().generate_style_bible(
            title=version.title,
            subject=version.central_question or version.narrative_approach,
            preferences=preferences,
        )
        style = AudioStyleVersion(
            id=uuid.uuid4(),
            audio_project_id=project.id,
            version_number=(last or 0) + 1,
            status="draft",
            style_bible=bible,
            revision_note=revision_note.strip()[:2000],
            style_hash=hashlib.sha256(json.dumps(bible, sort_keys=True).encode()).hexdigest(),
            created_at=utcnow(),
        )
        self.db.add(style)
        project.status = "style_review"
        project.updated_at = utcnow()
        self._record_agent_run(
            project,
            "audio_director",
            "completed",
            {"style_version": style.version_number},
            "An original audio style bible was drafted for human review.",
        )
        await self.db.commit()
        await self.db.refresh(style)
        return style

    async def approve_style(
        self, project_id: uuid.UUID, *, style_id: uuid.UUID | None = None, note: str = ""
    ) -> AudioStyleVersion:
        project = await self.get_project(project_id)
        style = (
            await self.db.get(AudioStyleVersion, style_id)
            if style_id
            else await self.db.scalar(
                select(AudioStyleVersion)
                .where(AudioStyleVersion.audio_project_id == project.id)
                .order_by(AudioStyleVersion.version_number.desc())
            )
        )
        if style is None or style.audio_project_id != project.id:
            raise AudioWorkflowError("Audio style version not found.", status_code=404)
        style.status = "approved"
        style.approved_at = utcnow()
        project.active_style_version_id = style.id
        project.status = "draft"
        project.updated_at = utcnow()
        self._record_approval(project, checkpoint="sonic_identity", action="approved", note=note)
        self._record_agent_run(
            project,
            "audio_director",
            "completed",
            {"style_version_id": str(style.id)},
            "Human approval recorded for the audio style bible.",
        )
        await self.db.commit()
        await self.db.refresh(style)
        return style

    async def get_provider_voices(
        self, provider_name: str, *, language: str = "en"
    ) -> list[dict[str, Any]]:
        if provider_name == "self_recorded":
            from app.audio import autopilot as audio_autopilot

            voice = await audio_autopilot.get_house_voice(self)
            if voice is None:
                return []
            return [
                {
                    "voice_id": f"house:{voice.id}",
                    "name": f"{voice.name} (your voice)",
                    "language": voice.language,
                    "accent": "owner",
                    "labels": "your own recording",
                    "own_voice": True,
                }
            ]
        provider = self.providers.get(provider_name)
        if provider is None or not hasattr(provider, "list_voices"):
            raise AudioProviderNotConfigured(
                f"The '{provider_name}' speech provider is not configured."
            )
        return cast(list[dict[str, Any]], await provider.list_voices(language=language))

    async def create_voice_profile(
        self,
        project_id: uuid.UUID,
        *,
        provider_name: str,
        voice_id: str,
        name: str,
        language: str = "en",
        accent: str = "unspecified",
        direction: str = "",
        age_range: str = "",
        gender_description: str = "",
        provenance: str = "provider_voice",
        rights_status: str = "unverified",
        rights_details: dict[str, Any] | None = None,
        voice_parameters: dict[str, Any] | None = None,
        intended_platforms: list[str] | None = None,
        is_cloned: bool = False,
        consent_documented: bool = False,
        likeness_rights_documented: bool = False,
    ) -> AudioVoiceProfile:
        project = await self.get_project(project_id)
        provider = self.providers.get(provider_name)
        if provider is None or not provider.configured:
            raise AudioProviderNotConfigured(
                f"The '{provider_name}' speech provider is not configured."
            )
        if not voice_id.strip() or not name.strip():
            raise AudioWorkflowError("Voice profile name and provider voice ID are required.")
        if rights_status not in {"unverified", "restricted", "licensed", "public_domain"}:
            raise AudioWorkflowError("Invalid voice rights state.")
        if is_cloned and not (consent_documented and likeness_rights_documented):
            raise AudioWorkflowError(
                "Voice cloning is blocked without documented consent and likeness rights.",
                status_code=409,
            )
        if provenance.casefold() in {
            "recovered_recording",
            "historical_recording",
            "recording_reconstruction",
        }:
            raise AudioWorkflowError(
                "A historical performance must be identified as synthetic, not "
                "as a recovered recording."
            )
        version_number = (
            await self.db.scalar(
                select(func.max(AudioVoiceProfile.version_number)).where(
                    AudioVoiceProfile.audio_project_id == project.id
                )
            )
            or 0
        ) + 1
        profile = AudioVoiceProfile(
            id=uuid.uuid4(),
            audio_project_id=project.id,
            version_number=version_number,
            status="active",
            provider=provider_name,
            voice_id=voice_id.strip(),
            model_id=provider.model_id,
            name=name.strip()[:240],
            language=language.strip()[:48],
            accent=accent.strip()[:120] or "unspecified",
            age_range=age_range.strip()[:80],
            gender_description=gender_description.strip()[:100],
            direction=direction.strip()[:2000],
            provenance=provenance.strip()[:100],
            rights_status=rights_status,
            consent_documented=consent_documented,
            likeness_rights_documented=likeness_rights_documented,
            rights_details=rights_details or {},
            voice_parameters=voice_parameters or {},
            intended_platforms=intended_platforms or [],
            is_cloned=is_cloned,
            license_plan=str((rights_details or {}).get("license_plan", "unknown"))[:160],
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        self.db.add(profile)
        project.selected_voice_profile_id = profile.id
        project.updated_at = utcnow()
        self._record_agent_run(
            project,
            "voice_casting",
            "completed",
            {"provider": provider_name, "voice_id": voice_id, "rights_status": rights_status},
            "Provider voice profile saved. Acoustic suitability requires an "
            "actual audition; provider and commercial terms require review.",
        )
        await self.db.commit()
        await self.db.refresh(profile)
        return profile

    async def request_voice_audition(
        self,
        project_id: uuid.UUID,
        *,
        provider_name: str,
        voice_id: str,
        language: str = "en",
        accent: str = "unspecified",
        passage: str = COMMON_AUDITION_TEXT,
        confirm_unknown_cost: bool = False,
        requested_by: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[AudioVoiceAudition, AudioJob]:
        project = await self.get_project(project_id)
        stable_key = idempotency_key or f"audio-audition:{uuid.uuid4()}"
        existing_job = await self.db.scalar(
            select(AudioJob).where(
                AudioJob.audio_project_id == project.id, AudioJob.idempotency_key == stable_key
            )
        )
        if existing_job is not None:
            existing_id = _as_json(existing_job.payload).get("audition_id")
            existing_audition = (
                await self.db.get(AudioVoiceAudition, uuid.UUID(str(existing_id)))
                if existing_id
                else None
            )
            if existing_audition is not None:
                return existing_audition, existing_job
        provider = self.providers.get(provider_name)
        if provider is None or not provider.configured:
            raise AudioProviderNotConfigured(
                f"The '{provider_name}' speech provider is not configured."
            )
        self._validate_generation_cost(project, confirm_unknown_cost)
        await self.validate_project_cost(project)
        if (
            not voice_id.strip()
            or not passage.strip()
            or len(passage) > self.settings.audio_max_chunk_characters
        ):
            raise AudioWorkflowError(
                "Voice audition passage must fit within one configured speech chunk."
            )
        passage_hash = hashlib.sha256(passage.encode()).hexdigest()
        audition = AudioVoiceAudition(
            id=uuid.uuid4(),
            audio_project_id=project.id,
            provider=provider_name,
            voice_id=voice_id.strip(),
            model_id=provider.model_id,
            language=language,
            accent=accent,
            passage_hash=passage_hash,
            status="queued",
            created_at=utcnow(),
        )
        self.db.add(audition)
        job = await self.enqueue_job(
            project_id=project.id,
            job_type="audition",
            payload={
                "audition_id": str(audition.id),
                "provider": provider_name,
                "voice_id": voice_id.strip(),
                "language": language,
                "passage": passage,
                "confirm_unknown_cost": confirm_unknown_cost,
            },
            requested_by=requested_by,
            idempotency_key=stable_key,
        )
        audition.job_id = job.id
        await self.db.commit()
        await self.db.refresh(audition)
        return audition, job

    async def list_pronunciations(self, project_id: uuid.UUID) -> list[AudioPronunciation]:
        await self.get_project(project_id)
        return list(
            (
                await self.db.scalars(
                    select(AudioPronunciation)
                    .where(AudioPronunciation.audio_project_id == project_id)
                    .order_by(AudioPronunciation.term_normalized, AudioPronunciation.language)
                )
            ).all()
        )

    async def add_pronunciation(
        self,
        project_id: uuid.UUID,
        *,
        term: str,
        pronunciation: str,
        phonetic_spelling: str = "",
        ipa: str = "",
        language: str = "en",
        notes: str = "",
    ) -> AudioPronunciation:
        project = await self.get_project(project_id)
        normalized = re.sub(r"\s+", " ", term.strip()).casefold()
        if not normalized or not pronunciation.strip():
            raise AudioWorkflowError("Pronunciation term and spoken form are required.")
        record = await self.db.scalar(
            select(AudioPronunciation).where(
                AudioPronunciation.audio_project_id == project.id,
                AudioPronunciation.term_normalized == normalized,
                AudioPronunciation.language == language.strip(),
            )
        )
        if record is None:
            record = AudioPronunciation(
                id=uuid.uuid4(),
                audio_project_id=project.id,
                term=term.strip()[:300],
                term_normalized=normalized[:300],
                pronunciation=pronunciation.strip()[:500],
                phonetic_spelling=phonetic_spelling.strip()[:500],
                ipa=ipa.strip()[:500],
                language=language.strip()[:48],
                notes=notes.strip()[:1000],
                approved=False,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            self.db.add(record)
        else:
            record.term = term.strip()[:300]
            record.pronunciation = pronunciation.strip()[:500]
            record.phonetic_spelling = phonetic_spelling.strip()[:500]
            record.ipa = ipa.strip()[:500]
            record.notes = notes.strip()[:1000]
            record.approved = False
            record.updated_at = utcnow()
        self._record_agent_run(
            project,
            "narration_preparation",
            "completed",
            {"term": normalized, "language": language},
            "Pronunciation guide saved as pending human approval.",
        )
        await self.db.commit()
        await self.db.refresh(record)
        return record

    async def review_pronunciation(
        self, project_id: uuid.UUID, pronunciation_id: uuid.UUID, *, approved: bool
    ) -> AudioPronunciation:
        record = await self.db.get(AudioPronunciation, pronunciation_id)
        if record is None or record.audio_project_id != project_id:
            raise AudioWorkflowError("Pronunciation guide not found.", status_code=404)
        record.approved = approved
        record.updated_at = utcnow()
        await self.db.commit()
        await self.db.refresh(record)
        return record

    async def prepare_text(self, project_id: uuid.UUID, narration_id: uuid.UUID) -> dict[str, Any]:
        project = await self.get_project(project_id)
        narration = await self._get_narration(project.id, narration_id)
        guides = list(
            (
                await self.db.scalars(
                    select(AudioPronunciation)
                    .where(
                        AudioPronunciation.audio_project_id == project.id,
                        AudioPronunciation.approved.is_(True),
                    )
                    .order_by(func.length(AudioPronunciation.term).desc())
                )
            ).all()
        )
        prepared, transformations = PronunciationAndNarrationPreparationAgent.prepare_text(
            narration.text,
            [
                {
                    "term": guide.term,
                    "spoken_form": guide.pronunciation,
                    "status": "approved" if guide.approved else "needs_review",
                }
                for guide in guides
            ],
        )
        narration.prepared_text = prepared
        narration.preparation_metadata = {
            "applied_transformations": transformations,
            "pronunciation_guide_ids": [str(guide.id) for guide in guides],
            "source_sha256": hashlib.sha256(narration.text.encode()).hexdigest(),
            "prepared_sha256": hashlib.sha256(prepared.encode()).hexdigest(),
            "prepared_at": utcnow().isoformat(),
            "source_text_preserved": True,
        }
        narration.updated_at = utcnow()
        self._record_agent_run(
            project,
            "narration_preparation",
            "completed",
            {"narration_id": str(narration.id), "transformations": len(transformations)},
            "Speech text prepared without changing the source script.",
        )
        await self.db.commit()
        return {
            "narration_id": narration.id,
            "source_text": narration.text,
            "prepared_text": prepared,
            "transformations": transformations,
        }

    async def suggest_pronunciations(
        self, project_id: uuid.UUID, narration_id: uuid.UUID, *, language: str = "en"
    ) -> list[dict[str, str]]:
        await self.get_project(project_id)
        narration = await self._get_narration(project_id, narration_id)
        # Suggestions identify names only. The system does not infer a pronunciation from spelling.
        return PronunciationAndNarrationPreparationAgent.suggest_pronunciations(
            narration.text, language=language
        )

    async def plan_cues(self, project_id: uuid.UUID) -> list[AudioCue]:
        project = await self.get_project(project_id)
        chapters = list(
            (
                await self.db.scalars(
                    select(ScriptChapter)
                    .where(ScriptChapter.version_id == project.script_version_id)
                    .order_by(ScriptChapter.order_index)
                )
            ).all()
        )
        scenes = list(
            (
                await self.db.scalars(
                    select(ScriptScene)
                    .where(ScriptScene.version_id == project.script_version_id)
                    .order_by(ScriptScene.order_index)
                )
            ).all()
        )
        chapter_data = [
            {
                "id": str(item.id),
                "order_index": item.order_index,
                "title": item.title,
                "purpose": item.purpose,
                "estimated_duration_seconds": item.estimated_duration_seconds,
            }
            for item in chapters
        ]
        scene_data = [
            {
                "id": str(item.id),
                "chapter_id": str(item.chapter_id),
                "title": item.title,
                "purpose": item.purpose,
                "visual_intention": item.visual_intention,
                "visual_category": item.visual_category,
                "estimated_duration_seconds": item.estimated_duration_seconds,
            }
            for item in scenes
        ]
        suggestions = MusicCompositionAndLibraryAgent().plan(chapter_data, scene_data)
        suggestions.extend(SoundEffectsAndAmbienceAgent().plan(scene_data))
        existing_keys = set(
            (
                await self.db.scalars(
                    select(AudioCue.cue_key).where(AudioCue.audio_project_id == project.id)
                )
            ).all()
        )
        created: list[AudioCue] = []
        for suggestion in suggestions:
            cue_key = str(suggestion.get("cue_key", ""))
            if not cue_key or cue_key in existing_keys:
                continue
            cue_type = str(suggestion.get("cue_type", "music"))
            provider = _default_cue_provider(self.settings, cue_type)
            cue = AudioCue(
                id=uuid.uuid4(),
                audio_project_id=project.id,
                cue_key=cue_key,
                scene_id=uuid.UUID(str(suggestion["scene_id"]))
                if suggestion.get("scene_id")
                else None,
                cue_type="sound_effect" if cue_type == "sfx" else cue_type,
                description=str(suggestion.get("purpose", ""))[:2000],
                prompt=str(suggestion.get("generation_prompt", ""))[:4000],
                start_seconds=max(0.0, float(suggestion.get("start_seconds", 0) or 0)),
                duration_seconds=max(
                    0.0,
                    float(suggestion.get("end_seconds", 0) or 0)
                    - float(suggestion.get("start_seconds", 0) or 0),
                ),
                provider=provider,
                status="draft",
                generation_metadata={
                    "agent": "music_composition" if cue_type == "music" else "sound_effects",
                    "agent_version": "phase6-cue-planner-v1",
                    "prompt_review_required": True,
                },
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            self.db.add(cue)
            created.append(cue)
        self._record_agent_run(
            project,
            "music_composition",
            "completed",
            {"cue_count": len(created)},
            "Optional original music and sound-design cue briefs drafted for editorial review.",
        )
        await self.db.commit()
        return created

    async def create_cue(
        self,
        project_id: uuid.UUID,
        *,
        cue_type: str,
        description: str,
        scene_id: uuid.UUID | None = None,
        prompt: str = "",
        start_seconds: float = 0,
        duration_seconds: float = 0,
        provider: str | None = None,
        generation_metadata: dict[str, Any] | None = None,
    ) -> AudioCue:
        project = await self.get_project(project_id)
        if cue_type not in {"music", "sound_effect", "ambience", "transition"}:
            raise AudioWorkflowError(
                "Cue type must be music, sound_effect, ambience, or transition."
            )
        if (
            start_seconds < 0
            or duration_seconds < 0
            or start_seconds + duration_seconds > self.settings.audio_max_duration_seconds
        ):
            raise AudioWorkflowError(
                "Cue position or duration exceeds the configured project limit."
            )
        if scene_id is not None:
            scene = await self.db.get(ScriptScene, scene_id)
            if scene is None or scene.version_id != project.script_version_id:
                raise AudioWorkflowError(
                    "A cue must reference a scene from the linked Phase 4 script version.",
                    status_code=409,
                )
        default_provider = _default_cue_provider(self.settings, cue_type)
        cue = AudioCue(
            id=uuid.uuid4(),
            audio_project_id=project.id,
            cue_key=f"cue-{uuid.uuid4().hex[:16]}",
            scene_id=scene_id,
            cue_type=cue_type,
            description=description.strip()[:2000],
            prompt=prompt.strip()[:4000] or None,
            start_seconds=start_seconds,
            duration_seconds=duration_seconds,
            provider=provider or default_provider,
            status="draft",
            generation_metadata=generation_metadata or {},
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        self.db.add(cue)
        self._record_agent_run(
            project,
            "music_composition" if cue_type == "music" else "sound_effects",
            "completed",
            {"cue_id": str(cue.id), "cue_type": cue_type},
            "Cue specification drafted for editor review.",
        )
        await self.db.commit()
        await self.db.refresh(cue)
        return cue

    async def update_cue(
        self, project_id: uuid.UUID, cue_id: uuid.UUID, *, changes: dict[str, Any]
    ) -> AudioCue:
        project = await self.get_project(project_id)
        cue = await self.db.get(AudioCue, cue_id)
        if cue is None or cue.audio_project_id != project.id:
            raise AudioWorkflowError("Audio cue not found.", status_code=404)
        if cue.status not in {"draft", "failed", "rejected"}:
            raise AudioWorkflowError(
                "Generated or approved cues are immutable; create a new cue version instead.",
                status_code=409,
            )
        allowed = {"description", "prompt", "start_seconds", "duration_seconds", "provider"}
        if set(changes) - allowed:
            raise AudioWorkflowError("Unsupported audio cue fields were supplied.")
        for key, value in changes.items():
            if key == "start_seconds" and float(value) < 0:
                raise AudioWorkflowError("Cue start cannot be negative.")
            if key == "duration_seconds" and float(value) < 0:
                raise AudioWorkflowError("Cue duration cannot be negative.")
            if (
                key == "start_seconds"
                and float(value) + cue.duration_seconds > self.settings.audio_max_duration_seconds
            ):
                raise AudioWorkflowError("Cue start exceeds the project duration limit.")
            if (
                key == "duration_seconds"
                and cue.start_seconds + float(value) > self.settings.audio_max_duration_seconds
            ):
                raise AudioWorkflowError("Cue duration exceeds the project duration limit.")
            if key in {"description", "prompt"} and value is not None:
                value = str(value).strip()
            setattr(cue, key, value)
        cue.updated_at = utcnow()
        project.updated_at = utcnow()
        await self.db.commit()
        await self.db.refresh(cue)
        return cue

    async def create_timeline_entry(
        self,
        project_id: uuid.UUID,
        *,
        track_type: str,
        audio_asset_id: uuid.UUID,
        start_seconds: float,
        end_seconds: float | None = None,
        gain_db: float = 0,
        pan: float = 0,
        fade_in_seconds: float = 0,
        fade_out_seconds: float = 0,
        narration_id: uuid.UUID | None = None,
        cue_id: uuid.UUID | None = None,
        position: int = 0,
    ) -> AudioTimelineEntry:
        project = await self.get_project(project_id)
        if track_type not in {"narration", "music", "sound_effects", "ambience"}:
            raise AudioWorkflowError("Unknown audio timeline track type.")
        asset = await self.db.get(AudioAsset, audio_asset_id)
        if asset is None or asset.audio_project_id != project.id or asset.status != "ready":
            raise AudioWorkflowError(
                "A ready audio asset from this project is required.", status_code=409
            )
        if asset.rights_status not in {"licensed", "public_domain"}:
            raise AudioWorkflowError(
                "Assets with unverified or restricted rights cannot be added to "
                "a programme timeline.",
                status_code=409,
            )
        if start_seconds < 0 or start_seconds > self.settings.audio_max_duration_seconds:
            raise AudioWorkflowError(
                "Timeline start is outside the configured project duration limit."
            )
        if end_seconds is not None and (
            end_seconds <= start_seconds or end_seconds > self.settings.audio_max_duration_seconds
        ):
            raise AudioWorkflowError(
                "Timeline end is outside the configured project duration limit."
            )
        if not -48 <= gain_db <= 12 or not -1 <= pan <= 1:
            raise AudioWorkflowError(
                "Timeline gain must be between -48 and +12 dB and pan between -1 and +1."
            )
        if min(fade_in_seconds, fade_out_seconds) < 0:
            raise AudioWorkflowError("Timeline fades cannot be negative.")
        if narration_id is not None:
            narration = await self._get_narration(project.id, narration_id)
            if track_type != "narration" or narration.approved_asset_id != asset.id:
                raise AudioWorkflowError(
                    "Narration tracks must use the narration's approved asset.", status_code=409
                )
        if cue_id is not None:
            cue = await self.db.get(AudioCue, cue_id)
            if (
                cue is None
                or cue.audio_project_id != project.id
                or cue.approved_asset_id != asset.id
            ):
                raise AudioWorkflowError(
                    "Cue tracks must use the cue's approved asset.", status_code=409
                )
        entry = AudioTimelineEntry(
            id=uuid.uuid4(),
            audio_project_id=project.id,
            audio_asset_id=asset.id,
            narration_id=narration_id,
            cue_id=cue_id,
            track_type=track_type,
            start_seconds=start_seconds,
            end_seconds=end_seconds,
            gain_db=gain_db,
            pan=pan,
            fade_in_seconds=fade_in_seconds,
            fade_out_seconds=fade_out_seconds,
            position=position,
            status="active",
            metadata_json={},
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        self.db.add(entry)
        project.timeline_version += 1
        project.updated_at = utcnow()
        self._record_agent_run(
            project,
            "audio_engineering",
            "completed",
            {"timeline_entry_id": str(entry.id), "track_type": track_type},
            "Persistent editable timeline entry added.",
        )
        await self.db.commit()
        await self.db.refresh(entry)
        return entry

    async def update_timeline_entry(
        self,
        project_id: uuid.UUID,
        entry_id: uuid.UUID,
        *,
        changes: dict[str, Any],
    ) -> AudioTimelineEntry:
        entry = await self.db.get(AudioTimelineEntry, entry_id)
        if entry is None or entry.audio_project_id != project_id:
            raise AudioWorkflowError("Timeline entry not found.", status_code=404)
        allowed = {
            "start_seconds",
            "end_seconds",
            "gain_db",
            "pan",
            "fade_in_seconds",
            "fade_out_seconds",
            "position",
            "status",
        }
        if set(changes) - allowed:
            raise AudioWorkflowError("Unsupported timeline fields were supplied.")
        for key, value in changes.items():
            if key == "status" and value not in {"active", "muted", "archived"}:
                raise AudioWorkflowError("Timeline status must be active, muted, or archived.")
            if key in {"start_seconds", "fade_in_seconds", "fade_out_seconds"} and float(value) < 0:
                raise AudioWorkflowError("Timeline positions and fades cannot be negative.")
            if key == "gain_db" and not -48 <= float(value) <= 12:
                raise AudioWorkflowError("Timeline gain is outside the supported range.")
            if key == "pan" and not -1 <= float(value) <= 1:
                raise AudioWorkflowError("Timeline pan is outside the supported range.")
            if key == "end_seconds" and value is not None and float(value) <= entry.start_seconds:
                raise AudioWorkflowError("Timeline clip end must follow its start.")
            setattr(entry, key, value)
        if (
            entry.end_seconds is not None
            and entry.end_seconds > self.settings.audio_max_duration_seconds
        ):
            raise AudioWorkflowError(
                "Timeline entry exceeds the configured project duration limit."
            )
        entry.updated_at = utcnow()
        project = await self.get_project(project_id)
        project.timeline_version += 1
        project.updated_at = utcnow()
        self._record_agent_run(
            project,
            "audio_engineering",
            "completed",
            {"timeline_entry_id": str(entry.id), "edited_fields": sorted(changes)},
            "Timeline edit saved to persistent mix design.",
        )
        await self.db.commit()
        await self.db.refresh(entry)
        return entry

    async def list_timeline(
        self, project_id: uuid.UUID, *, include_inactive: bool = False
    ) -> list[AudioTimelineEntry]:
        await self.get_project(project_id)
        query = (
            select(AudioTimelineEntry)
            .options(selectinload(AudioTimelineEntry.audio_asset))
            .where(AudioTimelineEntry.audio_project_id == project_id)
            .order_by(
                AudioTimelineEntry.position,
                AudioTimelineEntry.start_seconds,
                AudioTimelineEntry.created_at,
            )
        )
        if not include_inactive:
            query = query.where(AudioTimelineEntry.status == "active")
        return list((await self.db.scalars(query)).all())

    async def create_voice_profile_from_candidate(
        self,
        project_id: uuid.UUID,
        *,
        provider_name: str,
        voice_id: str,
        name: str,
        language: str = "en",
        accent: str = "unspecified",
        direction: str = "",
        rights_details: dict[str, Any] | None = None,
        is_cloned: bool = False,
        consent_documented: bool = False,
        likeness_rights_documented: bool = False,
    ) -> AudioVoiceProfile:
        candidates = await self.get_provider_voices(provider_name, language=language)
        candidate = next((item for item in candidates if item.get("voice_id") == voice_id), None)
        if candidate is None:
            raise AudioWorkflowError(
                "Voice ID was not returned by the selected provider's voice list.", status_code=409
            )
        fit = VoiceCastingAndDirectionAgent.evaluate_voice(
            candidate, language=language, accent=accent
        )
        return await self.create_voice_profile(
            project_id,
            provider_name=provider_name,
            voice_id=voice_id,
            name=name,
            language=language,
            accent=accent,
            direction=direction,
            provenance="provider_voice",
            rights_status="unverified",
            rights_details={**(rights_details or {}), "metadata_fit": fit},
            is_cloned=is_cloned,
            consent_documented=consent_documented,
            likeness_rights_documented=likeness_rights_documented,
        )

    async def request_narration_generation(
        self,
        project_id: uuid.UUID,
        narration_id: uuid.UUID,
        *,
        voice_profile_id: uuid.UUID,
        instructions: str = "",
        language: str = "en",
        force_regenerate: bool = False,
        confirm_unknown_cost: bool = False,
        requested_by: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> AudioJob:
        project = await self.get_project(project_id)
        await self._assert_current_script(project)
        narration = await self._get_narration(project.id, narration_id)
        if not force_regenerate and narration.status in {"completed", "approved"}:
            raise AudioWorkflowError(
                "This narration already has a generated version; explicitly request regeneration.",
                status_code=409,
            )
        profile = await self.db.get(AudioVoiceProfile, voice_profile_id)
        if profile is None or profile.audio_project_id != project.id or profile.status != "active":
            raise AudioWorkflowError(
                "An active voice profile in this audio project is required.", status_code=404
            )
        provider = self.providers.get(profile.provider)
        if provider is None or not provider.configured:
            raise AudioProviderNotConfigured(
                f"The selected speech provider '{profile.provider}' is not configured."
            )
        if profile.is_cloned and not (
            profile.consent_documented and profile.likeness_rights_documented
        ):
            raise AudioWorkflowError(
                "Voice generation is blocked until clone consent and likeness "
                "rights are documented.",
                status_code=409,
            )
        self._validate_generation_cost(project, confirm_unknown_cost)
        await self.validate_project_cost(project)
        # Save prepared speech text before enqueueing; approved source wording remains untouched.
        if not narration.prepared_text:
            await self.prepare_text(project.id, narration.id)
            narration = await self._get_narration(project.id, narration.id)
        job = await self.enqueue_job(
            project_id=project.id,
            job_type="narration",
            payload={
                "narration_id": str(narration.id),
                "voice_profile_id": str(profile.id),
                "instructions": instructions[:1000],
                "language": language or profile.language,
                "force_regenerate": force_regenerate,
                "confirm_unknown_cost": confirm_unknown_cost,
            },
            requested_by=requested_by,
            idempotency_key=idempotency_key
            or f"narration:{narration.id}:{profile.id}:{uuid.uuid4().hex}",
        )
        narration.status = "queued"
        narration.last_error_code = None
        narration.updated_at = utcnow()
        project.selected_voice_profile_id = profile.id
        project.status = "narration_queued"
        project.updated_at = utcnow()
        await self.db.commit()
        return job

    async def generate_narration(
        self, job: AudioJob, *, cancellation_event: threading.Event | None = None
    ) -> AudioAsset:
        payload = _as_json(job.payload)
        project = await self.get_project(job.audio_project_id)
        await self._assert_current_script(project)
        narration = await self._get_narration(project.id, uuid.UUID(str(payload["narration_id"])))
        profile = await self.db.get(AudioVoiceProfile, uuid.UUID(str(payload["voice_profile_id"])))
        if profile is None or profile.audio_project_id != project.id or profile.status != "active":
            raise AudioWorkflowError(
                "The selected voice profile is no longer active.", status_code=409
            )
        provider = self.providers.get(profile.provider)
        if provider is None or not provider.configured:
            raise AudioProviderNotConfigured("The narration provider is not configured.")
        if profile.is_cloned and not (
            profile.consent_documented and profile.likeness_rights_documented
        ):
            raise AudioWorkflowError(
                "Voice clone consent/likeness rights are not documented.", status_code=409
            )
        self._validate_generation_cost(project, bool(payload.get("confirm_unknown_cost")))
        await self.validate_project_cost(project)
        direction = (str(profile.direction) + " " + str(payload.get("instructions", ""))).strip()
        _reject_voice_imitation(direction)
        text = narration.prepared_text or narration.text
        if not text.strip():
            raise AudioWorkflowError("Prepared narration text is empty.")
        if len(narration.text) > self.settings.audio_max_project_characters:
            raise AudioWorkflowError(
                "Narration block exceeds the configured audio character limit.", status_code=413
            )
        segments = PronunciationAndNarrationPreparationAgent.segment_text(
            text, self.settings.audio_max_chunk_characters
        )
        if len(segments) > self.settings.audio_max_attempts_per_block:
            raise AudioWorkflowError(
                "Narration requires too many speech chunks for the configured per-block limit.",
                status_code=413,
            )
        narration.status = "generating"
        narration.generation_attempts = (narration.generation_attempts or 0) + 1
        narration.last_error_code = None
        narration.updated_at = utcnow()
        project.status = "generating_audio"
        project.updated_at = utcnow()
        self._record_agent_run(
            project,
            "narration_generation",
            "running",
            {
                "narration_id": str(narration.id),
                "provider": profile.provider,
                "model_id": profile.model_id,
                "chunk_count": len(segments),
            },
            "Narration generation started.",
            job_id=job.id,
        )
        await self.db.commit()
        generated_parts: list[GeneratedAudio] = []
        chunk_assets: list[AudioAsset] = []
        try:
            for index, segment in enumerate(segments):
                if cancellation_event is not None and cancellation_event.is_set():
                    raise AudioProcessCancelled("Narration generation was cancelled.")
                result: GeneratedAudio = await NarrationGenerationAgent().generate(
                    provider,
                    text=segment,
                    profile={
                        "voice_id": profile.voice_id,
                        "model_id": profile.model_id,
                        "language": str(payload.get("language") or profile.language),
                        "provider_parameters": _as_json(profile.voice_parameters),
                        "performance_direction": profile.direction,
                        "request_timestamps": True,
                    },
                    performance_notes=direction[:1000],
                )
                generated_parts.append(result)
                chunk_asset = await self._store_generated_asset(
                    project,
                    generated=result,
                    asset_type="narration_source" if len(segments) == 1 else "narration_chunk",
                    owner_type=f"narration-{narration.id}-part-{index + 1}",
                    owner_id=narration.id,
                    rights_status=profile.rights_status
                    if profile.rights_status in {"licensed", "public_domain"}
                    else "unverified",
                    provenance={
                        "narration_id": str(narration.id),
                        "source_narration_block_id": str(narration.source_narration_block_id),
                        "voice_profile_id": str(profile.id),
                        "voice_id": profile.voice_id,
                        "synthetic_performance": True,
                        "chunk_index": index,
                        "chunk_count": len(segments),
                        "text_sha256": hashlib.sha256(segment.encode()).hexdigest(),
                    },
                    job_id=job.id,
                )
                chunk_assets.append(chunk_asset)
            source_audio = await self._assemble_narration_chunks(generated_parts, chunk_assets)
            source_asset = (
                chunk_assets[0]
                if len(chunk_assets) == 1
                else await self._store_generated_asset(
                    project,
                    generated=source_audio,
                    asset_type="narration_source",
                    owner_type="narration-source",
                    owner_id=narration.id,
                    rights_status=profile.rights_status
                    if profile.rights_status in {"licensed", "public_domain"}
                    else "unverified",
                    provenance={
                        "narration_id": str(narration.id),
                        "source_narration_block_id": str(narration.source_narration_block_id),
                        "voice_profile_id": str(profile.id),
                        "voice_id": profile.voice_id,
                        "synthetic_performance": True,
                        "source_chunk_asset_ids": [str(asset.id) for asset in chunk_assets],
                    },
                    job_id=job.id,
                )
            )
            final_asset = source_asset
            processing_status = "not_run"
            if self.processor.available:
                final_asset, processing_status = await self._clean_narration_asset(
                    project,
                    narration,
                    source_asset,
                    job_id=job.id,
                    cancellation_event=cancellation_event,
                )
            alignments: list[dict[str, Any]] = []
            alignment_engine = f"{profile.provider}_tts_timestamps"
            offset = 0.0
            for result, chunk_asset in zip(generated_parts, chunk_assets, strict=True):
                for item in result.alignment:
                    alignments.append(
                        {
                            **item,
                            "start_seconds": float(item.get("start_seconds", 0)) + offset,
                            "end_seconds": float(item.get("end_seconds", 0)) + offset,
                            "chunk_asset_id": str(chunk_asset.id),
                        }
                    )
                offset += float(chunk_asset.duration_seconds or 0)
            alignment_warning: str | None = None
            if (
                not alignments
                and self.settings.audio_forced_alignment_enabled
                and hasattr(provider, "align_transcript")
            ):
                try:
                    source_content = await self.storage.read(source_asset.storage_key)
                    alignment_result = await provider.align_transcript(
                        content=source_content,
                        filename=f"narration-{narration.id}.{_storage_extension(source_asset.content_type)}",
                        content_type=source_asset.content_type,
                        text=text,
                    )
                    alignments = list(alignment_result.get("word_alignments", []))
                    alignment_engine = str(
                        alignment_result.get("engine", f"{profile.provider}_forced_alignment")
                    )
                except AudioProviderError as exc:
                    alignment_warning = exc.category
            narration.generated_asset_id = final_asset.id
            narration.approved_asset_id = None
            narration.voice_profile_id = profile.id
            narration.provider = profile.provider
            narration.model_id = profile.model_id
            narration.duration_seconds = final_asset.duration_seconds
            narration.alignment_data = alignments
            narration.source_asset_ids = [str(asset.id) for asset in chunk_assets]
            narration.status = "completed"
            narration.generation_metadata = {
                "provider_response_received": True,
                "provider_live": bool(getattr(provider, "is_live_provider", False)),
                "provider": profile.provider,
                "model_id": profile.model_id,
                "voice_id": profile.voice_id,
                "chunk_count": len(segments),
                "chunk_asset_ids": [str(asset.id) for asset in chunk_assets],
                "source_asset_id": str(source_asset.id),
                "processed_asset_id": str(final_asset.id),
                "processing_status": processing_status,
                "alignment_engine": alignment_engine if alignments else None,
                "alignment_warning": alignment_warning,
                "synthetic_performance": True,
                "usage": [part.usage for part in generated_parts],
                "provider_metadata": [part.metadata for part in generated_parts],
                "actual_cost_usd": _sum_optional(
                    [part.actual_cost_usd for part in generated_parts]
                ),
                "cost_source": generated_parts[0].cost_source
                if all(
                    part.cost_source == generated_parts[0].cost_source for part in generated_parts
                )
                else "mixed_or_not_reported",
                "generated_at": utcnow().isoformat(),
            }
            narration.updated_at = utcnow()
            self._record_cost(
                project,
                job,
                final_asset,
                provider=profile.provider,
                model_id=profile.model_id,
                character_count=len(text),
                duration_seconds=final_asset.duration_seconds,
                actual_cost_usd=_sum_optional([part.actual_cost_usd for part in generated_parts]),
                cost_source=generated_parts[0].cost_source
                if all(
                    part.cost_source == generated_parts[0].cost_source for part in generated_parts
                )
                else "mixed_or_not_reported",
                provider_usage={"chunks": [part.usage for part in generated_parts]},
                request_count=len(generated_parts),
            )
            if alignments:
                self.db.add(
                    AudioAlignmentRecord(
                        id=uuid.uuid4(),
                        audio_project_id=project.id,
                        narration_id=narration.id,
                        asset_id=final_asset.id,
                        engine=alignment_engine,
                        granularity="word",
                        status="completed",
                        transcript_match="unverified",
                        word_alignments=alignments,
                        transcript_diff={"status": "not_compared"},
                        created_at=utcnow(),
                    )
                )
            await self._record_provider_success(profile.provider, "tts", profile.model_id, provider)
            self._record_agent_run(
                project,
                "narration_generation",
                "completed",
                {
                    "narration_id": str(narration.id),
                    "asset_id": str(final_asset.id),
                    "provider": profile.provider,
                },
                "Provider audio stored and validated; human voice, rights, and "
                "editorial review remain required.",
                job_id=job.id,
            )
            await self.db.commit()
            await self.db.refresh(final_asset)
            return final_asset
        except BaseException as exc:
            # Cancellation is persisted as a failed/cancelled job by the worker, not hidden.
            if isinstance(exc, Exception):
                narration.status = "failed"
                narration.last_error_code = getattr(exc, "category", type(exc).__name__)[:100]
                narration.updated_at = utcnow()
                self._record_agent_run(
                    project,
                    "narration_generation",
                    "failed",
                    {"narration_id": str(narration.id)},
                    _normalize_provider_text(str(exc)),
                    job_id=job.id,
                )
                await self.db.commit()
            raise

    async def _assemble_narration_chunks(
        self, parts: list[GeneratedAudio], assets: list[AudioAsset]
    ) -> GeneratedAudio:
        if len(parts) == 1:
            return parts[0]
        if not self.processor.available:
            raise AudioProcessingError(
                "FFmpeg is required to assemble multi-chunk narration into one editable take."
            )
        temp_dir = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="audio-narration-chunks-"))
        try:
            sources: list[str | Path] = []
            for index, (part, asset) in enumerate(zip(parts, assets, strict=True)):
                data = await self.storage.read(asset.storage_key)
                suffix = "." + _storage_extension(part.content_type)
                source = temp_dir / f"chunk-{index:03d}{suffix}"
                await asyncio.to_thread(source.write_bytes, data)
                sources.append(source)
            target = temp_dir / "narration-source.wav"
            await asyncio.to_thread(
                self.processor.concatenate_audio,
                sources,
                target,
                sample_rate=self.settings.audio_default_sample_rate,
                timeout_seconds=self.settings.audio_mix_timeout_seconds,
            )
            content = await asyncio.to_thread(target.read_bytes)
            return GeneratedAudio(
                content=content,
                content_type="audio/wav",
                provider="ffmpeg_concat",
                model_id=self.processor.version(),
                usage={"source_chunk_count": len(parts)},
                alignment=[],
                metadata={
                    "assembly": "ffmpeg_concat",
                    "source_asset_ids": [str(asset.id) for asset in assets],
                },
            )
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    async def _clean_narration_asset(
        self,
        project: AudioProject,
        narration: AudioNarration,
        source_asset: AudioAsset,
        *,
        job_id: uuid.UUID,
        cancellation_event: threading.Event | None,
    ) -> tuple[AudioAsset, str]:
        try:
            data = await self.storage.read(source_asset.storage_key)
            temp_dir = Path(
                await asyncio.to_thread(tempfile.mkdtemp, prefix="audio-narration-clean-")
            )
            try:
                suffix = "." + _storage_extension(source_asset.content_type)
                source = temp_dir / f"source{suffix}"
                target = temp_dir / "narration-clean.wav"
                await asyncio.to_thread(source.write_bytes, data)
                processing = await asyncio.to_thread(
                    self.processor.process_narration,
                    source,
                    target,
                    sample_rate=self.settings.audio_default_sample_rate,
                    timeout_seconds=self.settings.audio_mix_timeout_seconds,
                    cancellation_event=cancellation_event,
                )
                cleaned = GeneratedAudio(
                    content=target.read_bytes(),
                    content_type="audio/wav",
                    provider="ffmpeg",
                    model_id=self.processor.version(),
                    metadata=processing,
                )
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)
            final_asset = await self._store_generated_asset(
                project,
                generated=cleaned,
                asset_type="narration",
                owner_type="narration-processed",
                owner_id=narration.id,
                rights_status=source_asset.rights_status,
                provenance={
                    "source_asset_id": str(source_asset.id),
                    "source_preserved": True,
                    "processing_chain": processing.get("processing", []),
                },
                job_id=job_id,
            )
            return final_asset, "ffmpeg_processed"
        except AudioProcessCancelled:
            raise
        except Exception as exc:
            # Keep the original provider take intact if optional dialogue cleanup fails.
            return source_asset, f"cleanup_skipped:{type(exc).__name__}"

    async def approve_narration(
        self,
        project_id: uuid.UUID,
        narration_id: uuid.UUID,
        *,
        approved: bool,
        reviewer_id: uuid.UUID | None = None,
        note: str = "",
        create_timeline: bool = True,
    ) -> AudioNarration:
        project = await self.get_project(project_id)
        narration = await self._get_narration(project.id, narration_id)
        if approved:
            if narration.status != "completed" or narration.generated_asset_id is None:
                raise AudioWorkflowError(
                    "Only successfully generated narration can be approved.", status_code=409
                )
            asset = await self.db.get(AudioAsset, narration.generated_asset_id)
            profile = (
                await self.db.get(AudioVoiceProfile, narration.voice_profile_id)
                if narration.voice_profile_id
                else None
            )
            if asset is None or asset.status != "ready":
                raise AudioWorkflowError("Narration audio asset is not ready.", status_code=409)
            if asset.rights_status not in {"licensed", "public_domain"}:
                raise AudioWorkflowError(
                    "Narration rights are unclear; approval is blocked.", status_code=409
                )
            if profile is None or profile.rights_status not in {"licensed", "public_domain"}:
                raise AudioWorkflowError(
                    "Voice profile rights are unclear; approval is blocked.", status_code=409
                )
            await self._assert_asset_rights(project.id, asset, use_type="narration")
            narration.status = "approved"
            narration.approved_asset_id = asset.id
            narration.reviewed_by = reviewer_id
            narration.reviewed_at = utcnow()
            narration.review_notes = note.strip()[:2000]
            if create_timeline and not await self.db.scalar(
                select(AudioTimelineEntry.id).where(AudioTimelineEntry.narration_id == narration.id)
            ):
                self.db.add(
                    AudioTimelineEntry(
                        id=uuid.uuid4(),
                        audio_project_id=project.id,
                        audio_asset_id=asset.id,
                        narration_id=narration.id,
                        track_type="narration",
                        start_seconds=0,
                        end_seconds=None,
                        gain_db=0,
                        pan=0,
                        fade_in_seconds=0,
                        fade_out_seconds=0,
                        position=narration.sequence_order,
                        status="active",
                        metadata_json={"source": "approved_narration"},
                        created_at=utcnow(),
                        updated_at=utcnow(),
                    )
                )
                project.timeline_version += 1
        else:
            narration.status = "rejected"
            narration.approved_asset_id = None
            narration.reviewed_by = reviewer_id
            narration.reviewed_at = utcnow()
            narration.review_notes = note.strip()[:2000]
        narration.updated_at = utcnow()
        self._record_approval(
            project,
            checkpoint="narration",
            action="approved" if approved else "rejected",
            note=note,
            asset_id=narration.generated_asset_id,
            reviewer_id=reviewer_id,
        )
        self._record_agent_run(
            project,
            "quality_rights",
            "completed" if approved else "warning",
            {"narration_id": str(narration.id), "approved": approved},
            "Human narration review recorded.",
        )
        await self.db.commit()
        await self.db.refresh(narration)
        return narration

    async def request_cue_generation(
        self,
        project_id: uuid.UUID,
        cue_id: uuid.UUID,
        *,
        confirm_unknown_cost: bool = False,
        requested_by: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> AudioJob:
        project = await self.get_project(project_id)
        await self._assert_current_script(project)
        cue = await self.db.get(AudioCue, cue_id)
        if cue is None or cue.audio_project_id != project.id:
            raise AudioWorkflowError("Audio cue not found.", status_code=404)
        if not cue.prompt:
            raise AudioWorkflowError(
                "The cue needs an editorially prepared prompt before generation.", status_code=409
            )
        if cue.cue_type != "music":
            _reject_voice_imitation(cue.prompt)
        provider_name = cue.provider or _default_cue_provider(self.settings, cue.cue_type)
        provider = self.providers.get(provider_name)
        if provider is None or not provider.configured or not hasattr(provider, "generate"):
            raise AudioProviderNotConfigured(
                f"Selected cue provider '{provider_name}' is not configured."
            )
        if (
            cue.cue_type == "music"
            and cue.duration_seconds > self.settings.audio_max_music_duration_seconds
        ):
            raise AudioWorkflowError("Music cue exceeds the configured provider duration limit.")
        if (
            cue.cue_type != "music"
            and cue.duration_seconds > self.settings.audio_max_sfx_duration_seconds
        ):
            raise AudioWorkflowError(
                "Sound effect cue exceeds the configured provider duration limit."
            )
        self._validate_generation_cost(project, confirm_unknown_cost)
        await self.validate_project_cost(project)
        job = await self.enqueue_job(
            project_id=project.id,
            job_type="cue",
            payload={"cue_id": str(cue.id), "confirm_unknown_cost": confirm_unknown_cost},
            requested_by=requested_by,
            idempotency_key=idempotency_key or f"cue:{cue.id}:{uuid.uuid4().hex}",
        )
        cue.status = "queued"
        cue.last_error_code = None
        cue.updated_at = utcnow()
        project.status = "cue_queued"
        project.updated_at = utcnow()
        await self.db.commit()
        return job

    async def generate_cue(
        self, job: AudioJob, *, cancellation_event: threading.Event | None = None
    ) -> AudioAsset:
        payload = _as_json(job.payload)
        project = await self.get_project(job.audio_project_id)
        cue = await self.db.get(AudioCue, uuid.UUID(str(payload["cue_id"])))
        if cue is None or cue.audio_project_id != project.id or not cue.prompt:
            raise AudioWorkflowError(
                "The requested audio cue is no longer available.", status_code=409
            )
        provider_name = cue.provider or _default_cue_provider(self.settings, cue.cue_type)
        provider = self.providers.get(provider_name)
        if provider is None or not provider.configured:
            raise AudioProviderNotConfigured("The selected cue provider is not configured.")
        self._validate_generation_cost(project, bool(payload.get("confirm_unknown_cost")))
        await self.validate_project_cost(project)
        cue.status = "generating"
        cue.updated_at = utcnow()
        self._record_agent_run(
            project,
            "music_composition" if cue.cue_type == "music" else "sound_effects",
            "running",
            {"cue_id": str(cue.id), "provider": provider_name},
            "Audio cue generation started.",
            job_id=job.id,
        )
        await self.db.commit()
        try:
            if cancellation_event is not None and cancellation_event.is_set():
                raise AudioProcessCancelled("Audio cue generation was cancelled.")
            if cue.cue_type == "music":
                generated: GeneratedAudio = await provider.generate(
                    prompt=cue.prompt, duration_seconds=cue.duration_seconds
                )
            else:
                generated = await provider.generate(
                    prompt=cue.prompt,
                    duration_seconds=cue.duration_seconds,
                    loop=bool(_as_json(cue.generation_metadata).get("loop", False)),
                )
            asset_type = cue.cue_type
            asset = await self._store_generated_asset(
                project,
                generated=generated,
                asset_type=asset_type,
                owner_type="cue",
                owner_id=cue.id,
                rights_status="unverified",
                provenance={
                    "cue_id": str(cue.id),
                    "provider": provider_name,
                    "rights_review_required": True,
                    "prompt_sha256": hashlib.sha256(cue.prompt.encode()).hexdigest(),
                },
                job_id=job.id,
            )
            cue.generated_asset_id = asset.id
            cue.status = "completed"
            cue.generation_metadata = {
                **_as_json(cue.generation_metadata),
                "provider_response_received": True,
                "provider_live": bool(getattr(provider, "is_live_provider", False)),
                "usage": generated.usage,
                "provider_metadata": generated.metadata,
                "actual_cost_usd": generated.actual_cost_usd,
                "cost_source": generated.cost_source,
                "generated_at": utcnow().isoformat(),
                "rights_review_required": True,
            }
            cue.updated_at = utcnow()
            self._record_cost(
                project,
                job,
                asset,
                provider=provider_name,
                model_id=generated.model_id,
                character_count=len(cue.prompt),
                duration_seconds=asset.duration_seconds,
                actual_cost_usd=generated.actual_cost_usd,
                cost_source=generated.cost_source,
                provider_usage=generated.usage,
            )
            await self._record_provider_success(
                provider_name,
                "music" if cue.cue_type == "music" else "sound_effects",
                generated.model_id,
                provider,
            )
            self._record_agent_run(
                project,
                "music_composition" if cue.cue_type == "music" else "sound_effects",
                "completed",
                {"cue_id": str(cue.id), "asset_id": str(asset.id), "provider": provider_name},
                "Provider generated a distinct cue asset; commercial rights "
                "require evidence and human review.",
                job_id=job.id,
            )
            await self.db.commit()
            await self.db.refresh(asset)
            return asset
        except BaseException as exc:
            if isinstance(exc, Exception):
                cue.status = "failed"
                cue.last_error_code = getattr(exc, "category", type(exc).__name__)[:100]
                cue.updated_at = utcnow()
                self._record_agent_run(
                    project,
                    "music_composition" if cue.cue_type == "music" else "sound_effects",
                    "failed",
                    {"cue_id": str(cue.id)},
                    _normalize_provider_text(str(exc)),
                    job_id=job.id,
                )
                await self.db.commit()
            raise

    async def approve_cue(
        self,
        project_id: uuid.UUID,
        cue_id: uuid.UUID,
        *,
        approved: bool,
        reviewer_id: uuid.UUID | None = None,
        note: str = "",
    ) -> AudioCue:
        project = await self.get_project(project_id)
        cue = await self.db.get(AudioCue, cue_id)
        if cue is None or cue.audio_project_id != project.id:
            raise AudioWorkflowError("Audio cue not found.", status_code=404)
        if approved:
            if cue.status != "completed" or cue.generated_asset_id is None:
                raise AudioWorkflowError("Only generated cues can be approved.", status_code=409)
            asset = await self.db.get(AudioAsset, cue.generated_asset_id)
            if asset is None or asset.rights_status not in {"licensed", "public_domain"}:
                raise AudioWorkflowError(
                    "Cue rights are unclear; approval is blocked.", status_code=409
                )
            await self._assert_asset_rights(
                project.id, asset, use_type="music" if cue.cue_type == "music" else "sound_effects"
            )
            cue.approved_asset_id = asset.id
            cue.status = "approved"
            cue.reviewed_by = reviewer_id
            cue.reviewed_at = utcnow()
            cue.review_notes = note.strip()[:2000]
            if not await self.db.scalar(
                select(AudioTimelineEntry.id).where(AudioTimelineEntry.cue_id == cue.id)
            ):
                track = (
                    "music"
                    if cue.cue_type == "music"
                    else ("ambience" if cue.cue_type == "ambience" else "sound_effects")
                )
                self.db.add(
                    AudioTimelineEntry(
                        id=uuid.uuid4(),
                        audio_project_id=project.id,
                        audio_asset_id=asset.id,
                        cue_id=cue.id,
                        track_type=track,
                        start_seconds=cue.start_seconds,
                        end_seconds=cue.start_seconds + cue.duration_seconds
                        if cue.duration_seconds
                        else None,
                        gain_db=0,
                        pan=0,
                        fade_in_seconds=0,
                        fade_out_seconds=0,
                        position=10000,
                        status="active",
                        metadata_json={"source": "approved_audio_cue"},
                        created_at=utcnow(),
                        updated_at=utcnow(),
                    )
                )
                project.timeline_version += 1
        else:
            cue.status = "rejected"
            cue.approved_asset_id = None
            cue.reviewed_by = reviewer_id
            cue.reviewed_at = utcnow()
            cue.review_notes = note.strip()[:2000]
        cue.updated_at = utcnow()
        self._record_approval(
            project,
            checkpoint="audio_cue",
            action="approved" if approved else "rejected",
            note=note,
            asset_id=cue.generated_asset_id,
            reviewer_id=reviewer_id,
        )
        self._record_agent_run(
            project,
            "quality_rights",
            "completed" if approved else "warning",
            {"cue_id": str(cue.id), "approved": approved},
            "Human audio cue review recorded.",
        )
        await self.db.commit()
        await self.db.refresh(cue)
        return cue

    async def create_rights_record(
        self,
        project_id: uuid.UUID,
        *,
        asset_type: str,
        use_type: str,
        rights_holder: str,
        license_name: str,
        evidence_reference: str,
        terms: dict[str, Any],
        source_url: str | None = None,
        asset_id: uuid.UUID | None = None,
        voice_profile_id: uuid.UUID | None = None,
        effective_at: datetime | None = None,
        expires_at: datetime | None = None,
        verification_notes: str = "",
    ) -> AudioRightsRecord:
        project = await self.get_project(project_id)
        if asset_id is not None:
            asset = await self.db.get(AudioAsset, asset_id)
            if asset is None or asset.audio_project_id != project.id:
                raise AudioWorkflowError(
                    "Audio asset not found for rights record.", status_code=404
                )
        if voice_profile_id is not None:
            profile = await self.db.get(AudioVoiceProfile, voice_profile_id)
            if profile is None or profile.audio_project_id != project.id:
                raise AudioWorkflowError(
                    "Voice profile not found for rights record.", status_code=404
                )
        if (
            not asset_type.strip()
            or not use_type.strip()
            or not rights_holder.strip()
            or not license_name.strip()
            or not evidence_reference.strip()
        ):
            raise AudioWorkflowError(
                "Rights records require scope, rights holder, license name, "
                "and an evidence reference."
            )
        if terms.get("commercial_use") not in {True, False}:
            raise AudioWorkflowError(
                "Record commercial-use permission explicitly as true or false."
            )
        if terms.get("commercial_use") is True and expires_at and expires_at <= utcnow():
            raise AudioWorkflowError("An expired license cannot be submitted as current.")
        record = AudioRightsRecord(
            id=uuid.uuid4(),
            audio_project_id=project.id,
            asset_id=asset_id,
            voice_profile_id=voice_profile_id,
            asset_type=asset_type.strip()[:40],
            use_type=use_type.strip()[:40],
            rights_holder=rights_holder.strip()[:255],
            license_name=license_name.strip()[:255],
            evidence_reference=evidence_reference.strip()[:1000],
            source_url=source_url.strip()[:2000] if source_url else None,
            terms=terms,
            status="pending",
            effective_at=effective_at,
            expires_at=expires_at,
            verification_notes=verification_notes.strip()[:2000],
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        self.db.add(record)
        self._record_agent_run(
            project,
            "quality_rights",
            "warning",
            {"rights_record_id": str(record.id), "asset_type": asset_type, "use_type": use_type},
            "Rights evidence recorded as pending; provider terms have not "
            "been independently verified.",
        )
        await self.db.commit()
        await self.db.refresh(record)
        return record

    async def review_rights(
        self,
        project_id: uuid.UUID,
        rights_record_id: uuid.UUID,
        *,
        approved: bool,
        reviewer_id: uuid.UUID | None = None,
        note: str,
    ) -> AudioRightsRecord:
        project = await self.get_project(project_id)
        record = await self.db.get(AudioRightsRecord, rights_record_id)
        if record is None or record.audio_project_id != project.id:
            raise AudioWorkflowError("Rights record not found.", status_code=404)
        if not note.strip():
            raise AudioWorkflowError("A human rights review note is required.")
        if approved:
            terms = _as_json(record.terms)
            if terms.get("commercial_use") is not True:
                raise AudioWorkflowError(
                    "Approval requires explicit commercial-use permission.", status_code=409
                )
            if (
                not record.rights_holder.strip()
                or not record.license_name.strip()
                or not record.evidence_reference.strip()
            ):
                raise AudioWorkflowError("Rights evidence is incomplete.", status_code=409)
            if record.effective_at and record.effective_at > utcnow():
                raise AudioWorkflowError("The rights record is not yet effective.", status_code=409)
            if record.expires_at and record.expires_at <= utcnow():
                raise AudioWorkflowError("The rights record has expired.", status_code=409)
            record.status = "cleared"
            if record.voice_profile_id:
                profile = await self.db.get(AudioVoiceProfile, record.voice_profile_id)
                if profile is not None:
                    profile.rights_status = "licensed"
                    profile.rights_details = {
                        **_as_json(profile.rights_details),
                        "rights_record_id": str(record.id),
                        "human_review_note": note.strip()[:2000],
                    }
                    profile.updated_at = utcnow()
            if record.asset_id:
                asset = await self.db.get(AudioAsset, record.asset_id)
                if asset is not None:
                    asset.rights_status = "licensed"
                    asset.reviewed_by = reviewer_id
                    asset.reviewed_at = utcnow()
                    asset.provenance = {
                        **_as_json(asset.provenance),
                        "rights_record_id": str(record.id),
                    }
                    asset.updated_at = utcnow()
        else:
            record.status = "rejected"
            if record.voice_profile_id:
                profile = await self.db.get(AudioVoiceProfile, record.voice_profile_id)
                if profile is not None:
                    profile.rights_status = "restricted"
                    profile.updated_at = utcnow()
            if record.asset_id:
                asset = await self.db.get(AudioAsset, record.asset_id)
                if asset is not None:
                    asset.rights_status = "restricted"
                    asset.updated_at = utcnow()
        record.reviewed_by = reviewer_id
        record.reviewed_at = utcnow()
        record.verification_notes = (record.verification_notes + "\nHuman review: " + note.strip())[
            :4000
        ]
        record.updated_at = utcnow()
        self._record_approval(
            project,
            checkpoint="rights",
            action="approved" if approved else "rejected",
            note=note,
            asset_id=record.asset_id,
            reviewer_id=reviewer_id,
        )
        self._record_agent_run(
            project,
            "quality_rights",
            "completed" if approved else "warning",
            {"rights_record_id": str(record.id), "status": record.status},
            "Human rights review recorded; this is not an independent legal "
            "opinion or provider-terms verification.",
        )
        await self.db.commit()
        await self.db.refresh(record)
        return record

    async def approve_asset_rights(
        self,
        project_id: uuid.UUID,
        asset_id: uuid.UUID,
        *,
        rights_record_id: uuid.UUID,
        reviewer_id: uuid.UUID | None = None,
    ) -> AudioAsset:
        project = await self.get_project(project_id)
        asset = await self.db.get(AudioAsset, asset_id)
        record = await self.db.get(AudioRightsRecord, rights_record_id)
        if asset is None or asset.audio_project_id != project.id:
            raise AudioWorkflowError("Audio asset not found.", status_code=404)
        if record is None or record.audio_project_id != project.id or record.status != "cleared":
            raise AudioWorkflowError(
                "A human-cleared rights record in this project is required.", status_code=409
            )
        if record.asset_id not in {None, asset.id}:
            raise AudioWorkflowError(
                "Rights record is scoped to a different audio asset.", status_code=409
            )
        expected_type = _scoped_asset_type(asset.asset_type)
        if record.asset_type not in {expected_type, "all_audio"} or record.use_type not in {
            "all_audio",
            expected_type,
            "commercial_distribution",
        }:
            raise AudioWorkflowError(
                "Rights record scope does not cover this asset and use.", status_code=409
            )
        terms = _as_json(record.terms)
        if (
            terms.get("commercial_use") is not True
            or not record.rights_holder
            or not record.evidence_reference
        ):
            raise AudioWorkflowError(
                "Rights record lacks explicit commercial permission or supporting evidence.",
                status_code=409,
            )
        if (record.effective_at and record.effective_at > utcnow()) or (
            record.expires_at and record.expires_at <= utcnow()
        ):
            raise AudioWorkflowError("Rights record is not currently in effect.", status_code=409)
        asset.rights_status = "licensed"
        asset.reviewed_by = reviewer_id
        asset.reviewed_at = utcnow()
        asset.provenance = {
            **_as_json(asset.provenance),
            "rights_record_id": str(record.id),
            "rights_reviewed_at": utcnow().isoformat(),
        }
        asset.updated_at = utcnow()
        await self.db.commit()
        await self.db.refresh(asset)
        return asset

    async def _assert_asset_rights(
        self, project_id: uuid.UUID, asset: AudioAsset, *, use_type: str
    ) -> None:
        now = utcnow()
        eligible = list(
            (
                await self.db.scalars(
                    select(AudioRightsRecord).where(
                        AudioRightsRecord.audio_project_id == project_id,
                        AudioRightsRecord.status == "cleared",
                        or_(
                            AudioRightsRecord.asset_id == asset.id,
                            AudioRightsRecord.asset_id.is_(None),
                        ),
                        AudioRightsRecord.use_type.in_(
                            [use_type, "all_audio", "commercial_distribution"]
                        ),
                        AudioRightsRecord.asset_type.in_(
                            [_scoped_asset_type(asset.asset_type), "all_audio"]
                        ),
                    )
                )
            ).all()
        )
        if not any(
            _as_json(record.terms).get("commercial_use") is True
            and bool(record.rights_holder)
            and bool(record.evidence_reference)
            and (record.effective_at is None or record.effective_at <= now)
            and (record.expires_at is None or record.expires_at > now)
            for record in eligible
        ):
            raise AudioWorkflowError(
                "No current human-cleared evidence-backed rights record covers this asset.",
                status_code=409,
            )

    async def register_uploaded_asset(
        self,
        project_id: uuid.UUID,
        *,
        filename: str,
        content_type: str,
        content: bytes,
        asset_type: str,
        uploader_id: uuid.UUID | None = None,
        provenance: dict[str, Any] | None = None,
    ) -> AudioAsset:
        project = await self.get_project(project_id)
        if not content or len(content) > self.settings.audio_max_upload_bytes:
            raise AudioWorkflowError(
                "Audio upload is empty or exceeds the configured size limit.", status_code=413
            )
        if asset_type not in {"narration", "music", "sound_effect", "ambience", "stem", "master"}:
            raise AudioWorkflowError("Unsupported audio upload type.")
        suffix = Path(filename).suffix.casefold()[:12] or "." + _storage_extension(content_type)
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as temp:
            temp_path = Path(temp.name)
        try:
            await asyncio.to_thread(temp_path.write_bytes, content)
            info = await asyncio.to_thread(self.processor.probe, temp_path)
        finally:
            await asyncio.to_thread(temp_path.unlink, missing_ok=True)
        duration = info.get("duration_seconds")
        if duration is None or duration <= 0 or duration > self.settings.audio_max_duration_seconds:
            raise AudioWorkflowError("Uploaded audio has an unsupported duration.", status_code=422)
        generated = GeneratedAudio(
            content=content,
            content_type=content_type,
            provider="upload",
            model_id="user-supplied-file",
            usage={"source": "upload"},
            metadata={"media_probe": info},
        )
        asset = await self._store_generated_asset(
            project,
            generated=generated,
            asset_type=asset_type,
            owner_type="upload",
            owner_id=uuid.uuid4(),
            rights_status="unverified",
            provenance={
                **(provenance or {}),
                "original_filename": Path(filename).name[:255],
                "uploaded_by": str(uploader_id) if uploader_id else None,
                "uploaded_at": utcnow().isoformat(),
            },
            source="uploaded",
        )
        return asset

    async def get_asset_file(self, asset_id: uuid.UUID) -> tuple[bytes, str, str]:
        asset = await self.db.get(AudioAsset, asset_id)
        if asset is None or asset.status != "ready":
            raise AudioWorkflowError("Audio asset not found or not ready.", status_code=404)
        content = await self.storage.read(asset.storage_key)
        if len(content) != asset.size_bytes or hashlib.sha256(content).hexdigest() != asset.sha256:
            raise AudioWorkflowError("Stored audio failed integrity verification.", status_code=422)
        return (
            content,
            asset.content_type,
            f"{asset.asset_type}-{asset.id}.{_storage_extension(asset.content_type)}",
        )

    async def request_mix(
        self,
        project_id: uuid.UUID,
        *,
        requested_by: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> AudioJob:
        project = await self.get_project(project_id)
        await self._assert_current_script(project)
        if project.visual_project_id is not None:
            await self._validate_visual_project(
                project.visual_project_id,
                project.script_project_id,
                project.script_version_id,
                require_approved_style=True,
            )
        entries = list(
            (
                await self.db.scalars(
                    select(AudioTimelineEntry)
                    .options(selectinload(AudioTimelineEntry.audio_asset))
                    .where(
                        AudioTimelineEntry.audio_project_id == project.id,
                        AudioTimelineEntry.status == "active",
                    )
                )
            ).all()
        )
        if not entries:
            raise AudioWorkflowError(
                "The editable audio timeline has no active entries.", status_code=409
            )
        if not any(item.track_type == "narration" for item in entries):
            raise AudioWorkflowError(
                "At least one approved narration track is required before mixing.", status_code=409
            )
        for entry in entries:
            asset = entry.audio_asset
            if asset.status != "ready" or asset.rights_status not in {"licensed", "public_domain"}:
                raise AudioWorkflowError(
                    "The mix is blocked because at least one timeline asset "
                    "has unclear rights or is not ready.",
                    status_code=409,
                )
        if project.status in {"queued", "processing"}:
            existing = await self.db.scalar(
                select(AudioJob).where(
                    AudioJob.audio_project_id == project.id,
                    AudioJob.job_type == "mix",
                    AudioJob.status.in_(["queued", "processing"]),
                )
            )
            if existing:
                return existing
        job = await self.enqueue_job(
            project_id=project.id,
            job_type="mix",
            payload={"timeline_version": project.timeline_version},
            requested_by=requested_by,
            idempotency_key=idempotency_key
            or f"mix:{project.id}:{project.timeline_version}:{uuid.uuid4().hex}",
        )
        project.status = "queued"
        project.last_error = None
        project.mix_requested_by = requested_by
        project.mix_requested_at = utcnow()
        project.updated_at = utcnow()
        await self.db.commit()
        return job

    async def render_mix(
        self, job: AudioJob, *, cancellation_event: threading.Event | None = None
    ) -> dict[str, Any]:
        project = await self.get_project(job.audio_project_id)
        await self._assert_current_script(project)
        if project.visual_project_id is not None:
            await self._validate_visual_project(
                project.visual_project_id,
                project.script_project_id,
                project.script_version_id,
                require_approved_style=True,
            )
        entries = list(
            (
                await self.db.scalars(
                    select(AudioTimelineEntry)
                    .options(selectinload(AudioTimelineEntry.audio_asset))
                    .where(
                        AudioTimelineEntry.audio_project_id == project.id,
                        AudioTimelineEntry.status == "active",
                    )
                    .order_by(AudioTimelineEntry.position, AudioTimelineEntry.start_seconds)
                )
            ).all()
        )
        if not entries:
            raise AudioWorkflowError("The audio timeline is empty.", status_code=409)
        for entry in entries:
            if entry.audio_asset.status != "ready" or entry.audio_asset.rights_status not in {
                "licensed",
                "public_domain",
            }:
                raise AudioWorkflowError(
                    "The mix includes an unavailable or rights-uncleared asset.", status_code=409
                )
        if not any(entry.track_type == "narration" for entry in entries):
            raise AudioWorkflowError(
                "Mixing requires an approved narration track.", status_code=409
            )
        project.status = "processing"
        project.mix_started_at = utcnow()
        project.last_error = None
        project.updated_at = utcnow()
        session = AudioMixSession(
            id=uuid.uuid4(),
            audio_project_id=project.id,
            job_id=job.id,
            status="processing",
            config={"timeline_version": project.timeline_version},
            report={},
            stem_asset_ids=[],
            created_at=utcnow(),
        )
        self.db.add(session)
        self._record_agent_run(
            project,
            "audio_engineering",
            "running",
            {"timeline_version": project.timeline_version, "entry_count": len(entries)},
            "FFmpeg programme mix and measured mastering started.",
            job_id=job.id,
        )
        await self.db.commit()
        temp_dir = Path(tempfile.mkdtemp(prefix=f"audio-{project.id}-"))
        stored: dict[str, uuid.UUID] = {}
        previous_master = project.master_asset_id
        try:
            await self._make_room_for_mix(project, entries)
            paths: dict[str, Path] = {}
            for asset_id in {entry.audio_asset_id for entry in entries}:
                asset = await self.db.get(AudioAsset, asset_id)
                if asset is None:
                    raise AudioWorkflowError("A timeline asset no longer exists.", status_code=409)
                content = await self.storage.read(asset.storage_key)
                if (
                    len(content) != asset.size_bytes
                    or hashlib.sha256(content).hexdigest() != asset.sha256
                ):
                    raise AudioWorkflowError(
                        "A source asset failed integrity verification.", status_code=422
                    )
                path = temp_dir / f"source-{asset.id}.{_storage_extension(asset.content_type)}"
                await asyncio.to_thread(path.write_bytes, content)
                paths[str(asset.id)] = path
            timeline = [
                {
                    "audio_asset_id": str(item.audio_asset_id),
                    "track_type": item.track_type,
                    "start_seconds": float(item.start_seconds),
                    "end_seconds": float(item.end_seconds)
                    if item.end_seconds is not None
                    else None,
                    "gain_db": float(item.gain_db or 0),
                    "pan": float(item.pan or 0),
                    "fade_in_seconds": float(item.fade_in_seconds or 0),
                    "fade_out_seconds": float(item.fade_out_seconds or 0),
                }
                for item in entries
            ]
            settings = _as_json(project.settings)
            config = {
                "sample_rate": int(
                    settings.get("sample_rate", self.settings.audio_default_sample_rate)
                ),
                "bit_depth": int(settings.get("bit_depth", self.settings.audio_default_bit_depth)),
                "target_loudness_lufs": float(
                    settings.get("target_loudness_lufs", self.settings.audio_default_loudness_lufs)
                ),
                "true_peak_dbtp": float(
                    settings.get("true_peak_dbtp", self.settings.audio_default_true_peak_dbtp)
                ),
                "loudness_range_lu": float(
                    settings.get("loudness_range_lu", self.settings.audio_default_loudness_range_lu)
                ),
                "mp3_bitrate": str(
                    settings.get("mp3_bitrate", self.settings.audio_default_mp3_bitrate)
                ),
            }
            result = await asyncio.to_thread(
                AudioEngineeringAndMixingAgent(self.processor).mix_project,
                entries=timeline,
                asset_paths=paths,
                output_directory=temp_dir / "outputs",
                config=config,
                timeout_seconds=self.settings.audio_mix_timeout_seconds,
                cancellation_event=cancellation_event,
            )
            result["automated_qa"] = await asyncio.to_thread(
                AudioQualityAndRightsAgent.inspect_wave,
                result["outputs"]["master"],
                expected_sample_rate=cast(int, config["sample_rate"]),
            )
            result["rights_review"] = {
                "timeline_assets_checked": len(entries),
                "all_assets_have_current_rights_clearance": all(
                    entry.audio_asset.rights_status in {"licensed", "public_domain"}
                    for entry in entries
                ),
                "legal_opinion": False,
                "human_review_required": True,
            }
            sources_cleared = bool(
                result["rights_review"]["all_assets_have_current_rights_clearance"]
            )
            for name, local_path in result["outputs"].items():
                path = Path(local_path)
                content = await asyncio.to_thread(path.read_bytes)
                role = (
                    "preview"
                    if name == "preview"
                    else ("stem" if name.startswith("stem-") else "master")
                )
                output = GeneratedAudio(
                    content=content,
                    content_type="audio/mpeg" if role == "preview" else "audio/wav",
                    provider="ffmpeg",
                    model_id=str(result["ffmpeg_version"])[:180],
                    usage={},
                    metadata={"mix_role": name, "processing_engine": "ffmpeg"},
                )
                asset = await self._store_generated_asset(
                    project,
                    generated=output,
                    asset_type=role,
                    owner_type="mix",
                    owner_id=session.id,
                    # A mix of fully cleared sources inherits their clearance.
                    rights_status="licensed" if sources_cleared else "unverified",
                    provenance={
                        "mix_session_id": str(session.id),
                        "timeline_version": project.timeline_version,
                        "source_timeline_entry_ids": [str(entry.id) for entry in entries],
                        "source_asset_ids": [str(entry.audio_asset_id) for entry in entries],
                        "stem_is_unmastered": name.startswith("stem-"),
                        "mix_measurements": result.get("measurements_after_mastering", {}),
                    },
                    job_id=job.id,
                    source="system",
                    # The provider byte cap guards downloads. A rendered master is plain
                    # PCM, so a 48 kHz 24-bit stereo programme passes 100 MB at about six
                    # minutes; size the cap from the longest programme allowed instead.
                    max_bytes=_mix_byte_limit(self.settings, config),
                )
                stored[name] = asset.id
                if name.startswith("stem-"):
                    track = name.removeprefix("stem-")
                    stem = AudioStem(
                        id=uuid.uuid4(),
                        audio_project_id=project.id,
                        audio_asset_id=asset.id,
                        track_type=track,
                        label=f"{track.replace('_', ' ').title()} stem",
                        format="wav",
                        sample_rate=config["sample_rate"],
                        bit_depth=config["bit_depth"],
                        channel_count=2,
                        duration_seconds=asset.duration_seconds,
                        editable=True,
                        created_at=utcnow(),
                    )
                    self.db.add(stem)
            master_id = stored.get("master")
            if master_id is None:
                raise AudioProcessingError("FFmpeg finished without a programme master.")
            session.output_asset_id = master_id
            session.stem_asset_ids = [
                str(asset_id) for key, asset_id in stored.items() if key.startswith("stem-")
            ]
            session.status = "review"
            session.report = _json(result)
            session.completed_at = utcnow()
            project.master_asset_id = master_id
            project.mix_metadata = {
                **_as_json(project.mix_metadata),
                **result,
                "stored_asset_ids": {key: str(value) for key, value in stored.items()},
                "mix_session_id": str(session.id),
                "timeline_version": project.timeline_version,
                "needs_human_review": True,
            }
            project.status = "review"
            project.mix_completed_at = utcnow()
            project.updated_at = utcnow()
            pending = _as_json(project.settings).get("approve_on_master")
            if pending:
                # The reviewer already approved the voiceover, music and effects and asked
                # for the finished mix to go straight to video editing.
                project.settings = {
                    key: value
                    for key, value in _as_json(project.settings).items()
                    if key != "approve_on_master"
                }
                master_asset = await self.db.get(AudioAsset, master_id)
                if master_asset is not None and master_asset.rights_status in {
                    "licensed",
                    "public_domain",
                }:
                    project.status = "approved"
                    project.human_approved_at = utcnow()
            self._create_quality_review(project, job, result, master_id)
            self._record_agent_run(
                project,
                "audio_engineering",
                "completed",
                {"timeline_version": project.timeline_version, "outputs": sorted(stored)},
                "FFmpeg produced an EBU R128-measured programme master and "
                "separate editable PCM stems; human review remains required.",
                job_id=job.id,
            )
            await self.db.commit()
            return {
                "project_id": project.id,
                "status": project.status,
                "assets": stored,
                "mix": result,
            }
        except BaseException as exc:
            if isinstance(exc, Exception):
                failed_project = await self.db.get(AudioProject, project.id)
                failed_session = await self.db.get(AudioMixSession, session.id)
                if failed_project is not None:
                    if failed_project.master_asset_id in stored.values():
                        # The failed mix never became the master; keep the last good one.
                        failed_project.master_asset_id = previous_master
                    failed_project.status = "failed"
                    failed_project.last_error = _normalize_provider_text(str(exc))
                    failed_project.updated_at = utcnow()
                    self._record_agent_run(
                        failed_project,
                        "audio_engineering",
                        "failed",
                        {"job_id": str(job.id)},
                        _normalize_provider_text(str(exc)),
                        job_id=job.id,
                    )
                if failed_session is not None:
                    failed_session.status = "failed"
                    failed_session.report = {"error": _normalize_provider_text(str(exc))}
                await self.db.commit()
                # A mix that failed part-way must not keep the files it already saved:
                # left behind, a few failures fill the disk and block every later mix.
                try:
                    freed = await reclaim.discard_session(self.db, self.storage, session.id)
                    if freed:
                        logger.info(
                            "audio_mix_outputs_discarded session=%s freed_mb=%s",
                            session.id,
                            freed // 1_000_000,
                        )
                except Exception:
                    logger.exception("audio_mix_discard_failed session=%s", session.id)
            raise
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    async def review_master(
        self,
        project_id: uuid.UUID,
        *,
        approved: bool,
        reviewer_id: uuid.UUID | None,
        note: str,
        required_checks: dict[str, bool],
    ) -> AudioQualityReview:
        project = await self.get_project(project_id)
        if project.status != "review" or project.master_asset_id is None:
            raise AudioWorkflowError(
                "Only a completed master can enter human QA review.", status_code=409
            )
        if not note.strip():
            note = "Approved after listening to the master." if approved else "Rejected."
        checks = {
            "listening_test_completed": bool(required_checks.get("listening_test_completed")),
            "voice_accuracy_confirmed": bool(required_checks.get("voice_accuracy_confirmed")),
            "pronunciation_confirmed": bool(required_checks.get("pronunciation_confirmed")),
            "all_rights_documents_checked": bool(
                required_checks.get("all_rights_documents_checked")
            ),
            "stems_opened_and_checked": bool(required_checks.get("stems_opened_and_checked")),
            "phase5_visual_sync_checked": bool(required_checks.get("phase5_visual_sync_checked")),
        }
        # The checklist is guidance: the reviewer decides, and unticked items are recorded.
        unchecked = [name for name, done in checks.items() if not done]
        master = await self.db.get(AudioAsset, project.master_asset_id)
        if approved and (
            master is None or master.rights_status not in {"licensed", "public_domain"}
        ):
            raise AudioWorkflowError(
                "Master rights are unclear; approval is blocked.", status_code=409
            )
        review = AudioQualityReview(
            id=uuid.uuid4(),
            audio_project_id=project.id,
            review_type="human",
            status="approved" if approved else "rejected",
            score=100 if approved else 0,
            findings=[] if approved else [{"severity": "warning", "code": "human_rejected"}],
            checks={**checks, "unchecked": unchecked, "review_note": note.strip()[:2000]},
            measurements=_as_json(project.mix_metadata).get("measurements_after_mastering", {}),
            reviewed_by=reviewer_id,
            reviewed_at=utcnow(),
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        self.db.add(review)
        project.status = "approved" if approved else "review"
        project.human_approved_by = reviewer_id if approved else None
        project.human_approved_at = utcnow() if approved else None
        project.updated_at = utcnow()
        self._record_approval(
            project,
            checkpoint="programme_master",
            action="approved" if approved else "rejected",
            note=note,
            asset_id=project.master_asset_id,
            reviewer_id=reviewer_id,
        )
        self._record_agent_run(
            project,
            "quality_rights",
            "completed" if approved else "warning",
            {"approved": approved, "checks": checks},
            "Human listening, editorial and rights review was recorded.",
        )
        await self.db.commit()
        await self.db.refresh(review)
        return review

    async def list_jobs(self, project_id: uuid.UUID, *, limit: int = 100) -> list[AudioJob]:
        await self.get_project(project_id)
        return list(
            (
                await self.db.scalars(
                    select(AudioJob)
                    .where(AudioJob.audio_project_id == project_id)
                    .order_by(AudioJob.created_at.desc())
                    .limit(limit)
                )
            ).all()
        )

    async def cancel_job(self, project_id: uuid.UUID, job_id: uuid.UUID) -> AudioJob:
        job = await self.db.get(AudioJob, job_id)
        if job is None or job.audio_project_id != project_id:
            raise AudioWorkflowError("Audio job not found.", status_code=404)
        if job.status == "queued":
            job.status = "cancelled"
            job.completed_at = utcnow()
        elif job.status == "processing":
            job.cancel_requested = True
        else:
            raise AudioWorkflowError(
                "Only queued or processing audio jobs can be cancelled.", status_code=409
            )
        job.updated_at = utcnow()
        await self.db.commit()
        await self.db.refresh(job)
        return job

    async def enqueue_job(
        self,
        *,
        project_id: uuid.UUID,
        job_type: str,
        payload: dict[str, Any],
        requested_by: uuid.UUID | None,
        idempotency_key: str,
    ) -> AudioJob:
        existing = await self.db.scalar(
            select(AudioJob).where(
                AudioJob.audio_project_id == project_id, AudioJob.idempotency_key == idempotency_key
            )
        )
        if existing is not None:
            return existing
        job = AudioJob(
            id=uuid.uuid4(),
            audio_project_id=project_id,
            job_type=job_type,
            status="queued",
            payload=_json(payload),
            result={},
            idempotency_key=idempotency_key[:180],
            requested_by=requested_by,
            priority=0,
            attempts=0,
            max_attempts=self.settings.audio_worker_max_attempts,
            scheduled_at=utcnow(),
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        self.db.add(job)
        try:
            await self.db.commit()
        except IntegrityError:
            await self.db.rollback()
            existing_after_conflict: AudioJob | None = await self.db.scalar(
                select(AudioJob).where(
                    AudioJob.audio_project_id == project_id,
                    AudioJob.idempotency_key == idempotency_key,
                )
            )
            if existing_after_conflict is None:
                raise
            return existing_after_conflict
        await self.db.refresh(job)
        return job

    async def execute_job(
        self, job: AudioJob, *, cancellation_event: threading.Event | None = None
    ) -> dict[str, Any]:
        if job.job_type == "narration":
            asset = await self.generate_narration(job, cancellation_event=cancellation_event)
            return {"asset_id": str(asset.id)}
        if job.job_type == "cue":
            asset = await self.generate_cue(job, cancellation_event=cancellation_event)
            return {"asset_id": str(asset.id)}
        if job.job_type == "mix":
            result = await self.render_mix(job, cancellation_event=cancellation_event)
            return {
                "project_id": str(result["project_id"]),
                "status": result["status"],
                "assets": {key: str(value) for key, value in result["assets"].items()},
            }
        if job.job_type == "audition":
            asset = await self.generate_audition(job, cancellation_event=cancellation_event)
            return {"asset_id": str(asset.id)}
        raise AudioWorkflowError(f"Unsupported audio job type '{job.job_type}'.")

    async def generate_audition(
        self, job: AudioJob, *, cancellation_event: threading.Event | None = None
    ) -> AudioAsset:
        payload = _as_json(job.payload)
        project = await self.get_project(job.audio_project_id)
        audition = await self.db.get(AudioVoiceAudition, uuid.UUID(str(payload["audition_id"])))
        provider_name = str(payload.get("provider", ""))
        provider = self.providers.get(provider_name)
        if (
            audition is None
            or audition.audio_project_id != project.id
            or provider is None
            or not provider.configured
        ):
            raise AudioWorkflowError("Voice audition or provider is unavailable.", status_code=409)
        self._validate_generation_cost(project, bool(payload.get("confirm_unknown_cost")))
        await self.validate_project_cost(project)
        if cancellation_event is not None and cancellation_event.is_set():
            raise AudioProcessCancelled("Voice audition was cancelled.")
        result = await provider.synthesize(
            text=str(payload.get("passage", COMMON_AUDITION_TEXT)),
            voice_id=str(payload["voice_id"]),
            model_id=audition.model_id,
            language=str(payload.get("language", audition.language)),
            parameters={},
            instructions="A neutral, clear audition passage. Do not imitate a real person.",
            include_timestamps=True,
        )
        asset = await self._store_generated_asset(
            project,
            generated=result,
            asset_type="voice_audition",
            owner_type="audition",
            owner_id=audition.id,
            rights_status="unverified",
            provenance={
                "audition_id": str(audition.id),
                "voice_id": audition.voice_id,
                "passage_sha256": audition.passage_hash,
                "synthetic_performance": True,
            },
            job_id=job.id,
        )
        audition.asset_id = asset.id
        audition.preview_duration_seconds = asset.duration_seconds
        audition.status = "completed"
        audition.completed_at = utcnow()
        await self._record_provider_success(provider_name, "tts", audition.model_id, provider)
        self._record_cost(
            project,
            job,
            asset,
            provider=provider_name,
            model_id=audition.model_id,
            character_count=len(str(payload.get("passage", ""))),
            duration_seconds=asset.duration_seconds,
            actual_cost_usd=result.actual_cost_usd,
            cost_source=result.cost_source,
            provider_usage=result.usage,
        )
        await self.db.commit()
        return asset

    async def _make_room_for_mix(self, project: AudioProject, entries: list[Any]) -> None:
        """Check the disk can hold this mix before rendering it; clear leftovers if not."""
        root = getattr(self.storage, "root", None)
        if root is None:
            return
        config = _as_json(project.settings)
        seconds = max(
            (
                float(e.end_seconds)
                if e.end_seconds is not None
                else float(e.start_seconds or 0)
                + float(getattr(e.audio_asset, "duration_seconds", 0) or 0)
                for e in entries
            ),
            default=0.0,
        )
        if seconds <= 0:
            return
        needed = reclaim.mix_bytes_needed(
            seconds,
            sample_rate=int(config.get("sample_rate", self.settings.audio_default_sample_rate)),
            bit_depth=int(config.get("bit_depth", self.settings.audio_default_bit_depth)),
            tracks=len({e.track_type for e in entries}),
        )
        free = reclaim.free_bytes(root)
        if free is None or free >= needed:
            return
        report = await reclaim.reclaim_mix_storage(self.db, self.storage)
        free = reclaim.free_bytes(root)
        logger.info(
            "audio_storage_reclaimed files=%s freed_mb=%s free_mb=%s needed_mb=%s",
            report["files"],
            report["freed_bytes"] // 1_000_000,
            (free or 0) // 1_000_000,
            needed // 1_000_000,
        )
        if free is not None and free < needed:
            raise AudioWorkflowError(
                f"Storage is full: this mix needs about {needed // 1_000_000} MB and "
                f"{free // 1_000_000} MB is free. Free space or enlarge the storage volume, "
                "then mix again.",
                status_code=507,
            )

    async def _store_generated_asset(
        self,
        project: AudioProject,
        *,
        generated: GeneratedAudio,
        asset_type: str,
        owner_type: str,
        owner_id: uuid.UUID,
        rights_status: str,
        provenance: dict[str, Any],
        job_id: uuid.UUID | None = None,
        source: str = "generated",
        max_bytes: int | None = None,
    ) -> AudioAsset:
        limit = max_bytes or self.settings.audio_max_generated_bytes
        if not generated.content or len(generated.content) > limit:
            raise AudioWorkflowError(
                "Generated audio is empty or exceeds the configured byte limit.", status_code=413
            )
        digest = hashlib.sha256(generated.content).hexdigest()
        suffix = _storage_extension(generated.content_type, generated.extension)
        asset_id = uuid.uuid4()
        key = f"audio/{project.id}/{asset_id}/{owner_type}-{owner_id}-{digest[:16]}.{suffix}"
        with tempfile.NamedTemporaryFile(suffix="." + suffix, delete=False) as temp:
            temp_path = Path(temp.name)
        try:
            await asyncio.to_thread(temp_path.write_bytes, generated.content)
            info = await asyncio.to_thread(self.processor.probe, temp_path)
        finally:
            await asyncio.to_thread(temp_path.unlink, missing_ok=True)
        duration = info.get("duration_seconds")
        if duration is None or duration <= 0 or duration > self.settings.audio_max_duration_seconds:
            raise AudioWorkflowError(
                "Generated audio duration is invalid or exceeds configured limits.", status_code=422
            )
        try:
            stored_key = await self.storage.put(key, generated.content, generated.content_type)
            asset = AudioAsset(
                id=asset_id,
                audio_project_id=project.id,
                job_id=job_id,
                asset_type=asset_type,
                source=source,
                provider=generated.provider,
                model_id=generated.model_id,
                voice_id=provenance.get("voice_id"),
                content_type=generated.content_type,
                storage_key=stored_key,
                sha256=digest,
                size_bytes=len(generated.content),
                duration_seconds=float(duration),
                sample_rate=info.get("sample_rate"),
                channel_count=info.get("channel_count"),
                bit_depth=info.get("bit_depth"),
                rights_status=rights_status,
                provenance={
                    **_json(provenance),
                    "created_at": utcnow().isoformat(),
                    "actual_cost_usd": generated.actual_cost_usd,
                    "cost_source": generated.cost_source,
                    "usage": generated.usage,
                    "media_probe": info,
                },
                status="ready",
                metadata_json={
                    **_as_json(generated.metadata),
                    "content_type": generated.content_type,
                },
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            self.db.add(asset)
            await self.db.commit()
            await self.db.refresh(asset)
            return asset
        except BaseException:
            with suppress(Exception):
                await self.storage.delete(key)
            raise

    async def _record_provider_success(
        self, provider_name: str, capability: str, model_id: str, provider: Any
    ) -> None:
        if not getattr(provider, "is_live_provider", False):
            return
        row = await self.db.scalar(
            select(AudioProviderHealth).where(
                AudioProviderHealth.provider == provider_name,
                AudioProviderHealth.capability == capability,
            )
        )
        if row is None:
            row = AudioProviderHealth(
                id=uuid.uuid4(),
                provider=provider_name,
                capability=capability,
                configured=True,
                status="available",
                model_id=model_id,
                last_success_at=utcnow(),
                updated_at=utcnow(),
            )
            self.db.add(row)
        else:
            row.configured = True
            row.status = "available"
            row.model_id = model_id
            row.last_success_at = utcnow()
            row.last_error_category = None
            row.updated_at = utcnow()

    def _validate_generation_cost(
        self, project: AudioProject, confirmed_unknown_cost: bool
    ) -> None:
        if not self.settings.audio_generation_enabled:
            raise AudioWorkflowError(
                "Audio generation is disabled by operator configuration.", status_code=503
            )
        if self.settings.audio_require_unknown_cost_confirmation and not confirmed_unknown_cost:
            raise AudioWorkflowError(
                "Provider costs are not configured or reported; explicitly "
                "confirm unknown-cost generation.",
                status_code=409,
            )

    async def validate_project_cost(self, project: AudioProject) -> None:
        cap = project.max_project_cost_usd
        if cap is None:
            cap = self.settings.audio_max_project_cost_usd
        if cap is None:
            return
        spent = await self.db.scalar(
            select(func.coalesce(func.sum(AudioCostRecord.actual_cost_usd), 0.0)).where(
                AudioCostRecord.audio_project_id == project.id
            )
        )
        if float(spent or 0.0) >= cap:
            raise AudioWorkflowError(
                "Audio project has reached its configured actual-cost cap.", status_code=409
            )

    def _record_cost(
        self,
        project: AudioProject,
        job: AudioJob,
        asset: AudioAsset,
        *,
        provider: str,
        model_id: str,
        character_count: int,
        duration_seconds: float | None,
        actual_cost_usd: float | None,
        cost_source: str,
        provider_usage: dict[str, Any],
        request_count: int = 1,
    ) -> None:
        self.db.add(
            AudioCostRecord(
                id=uuid.uuid4(),
                audio_project_id=project.id,
                job_id=job.id,
                asset_id=asset.id,
                provider=provider,
                model_id=model_id,
                request_count=request_count,
                character_count=character_count,
                duration_seconds=duration_seconds,
                estimated_cost_usd=None,
                actual_cost_usd=actual_cost_usd,
                cost_source=cost_source,
                provider_usage=_json(provider_usage),
                created_at=utcnow(),
            )
        )

    def _create_quality_review(
        self, project: AudioProject, job: AudioJob, result: dict[str, Any], master_id: uuid.UUID
    ) -> None:
        findings: list[dict[str, Any]] = []
        checks = {
            "master_created": bool(master_id),
            "separate_editable_stems_created": any(
                str(key).startswith("stem-") for key in result.get("outputs", {})
            ),
            "measured_loudness_mastering": result.get("normalization")
            == "measured_two_pass_ebu_r128_loudnorm",
            "hard_clipping_check_passed": result.get("signal_checks", {}).get(
                "hard_clipping", False
            ),
            "human_listening_review": False,
            "rights_documents_reviewed": False,
        }
        for code, passed in checks.items():
            if not passed and code in {
                "master_created",
                "separate_editable_stems_created",
                "measured_loudness_mastering",
                "hard_clipping_check_passed",
            }:
                findings.append({"severity": "critical", "code": code})
        self.db.add(
            AudioQualityReview(
                id=uuid.uuid4(),
                audio_project_id=project.id,
                job_id=job.id,
                review_type="automated_preflight",
                status="blocked" if findings else "pending_review",
                score=max(0, 100 - 25 * len(findings)),
                findings=findings,
                checks=checks,
                measurements=result.get("measurements_after_mastering", {}),
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        self._record_agent_run(
            project,
            "quality_rights",
            "warning" if findings else "completed",
            {"checks": checks, "findings": findings},
            "Automated signal preflight completed; human listening and "
            "rights review is still mandatory.",
            job_id=job.id,
        )

    async def _assert_current_script(self, project: AudioProject) -> None:
        script = await self.db.get(ScriptProject, project.script_project_id)
        if script is None or script.active_version_id != project.script_version_id:
            raise StoryNotReadyError(
                "Audio project is not based on the current Phase 4 script version.", status_code=409
            )
        await self._active_script_version(script)

    async def _get_narration(
        self, project_id: uuid.UUID, narration_id: uuid.UUID
    ) -> AudioNarration:
        narration = await self.db.get(AudioNarration, narration_id)
        if narration is None or narration.audio_project_id != project_id:
            raise AudioWorkflowError("Narration block not found.", status_code=404)
        return narration

    def _record_agent_run(
        self,
        project: AudioProject,
        agent_name: str,
        status: str,
        input_summary: dict[str, Any],
        output_summary: str,
        *,
        job_id: uuid.UUID | None = None,
    ) -> None:
        agent_class = _AGENT_CLASSES.get(agent_name)
        self.db.add(
            AudioAgentRun(
                id=uuid.uuid4(),
                audio_project_id=project.id,
                job_id=job_id,
                agent_name=agent_name,
                agent_version=getattr(agent_class, "version", "1.0.0"),
                status=status,
                input_summary=_json(input_summary),
                output_summary=output_summary[:2000],
                provider=None,
                model_id=None,
                started_at=utcnow() if status in {"running", "completed", "failed"} else None,
                completed_at=utcnow() if status in {"completed", "failed", "warning"} else None,
                created_at=utcnow(),
            )
        )

    def _record_approval(
        self,
        project: AudioProject,
        *,
        checkpoint: str,
        action: str,
        note: str,
        asset_id: uuid.UUID | None = None,
        reviewer_id: uuid.UUID | None = None,
    ) -> None:
        self.db.add(
            AudioApprovalEvent(
                id=uuid.uuid4(),
                audio_project_id=project.id,
                asset_id=asset_id,
                checkpoint=checkpoint,
                action=action,
                note=note.strip()[:2000],
                actor=f"admin:{reviewer_id}" if reviewer_id else "authenticated_admin_api",
                created_at=utcnow(),
            )
        )


def _sum_optional(values: list[float | None]) -> float | None:
    if not values or any(value is None for value in values):
        return None
    return sum(float(value) for value in values if value is not None)
