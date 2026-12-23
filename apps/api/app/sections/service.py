"""Section-by-section production: state machine, durable jobs, approval and assembly.

One section is in production at a time. A section becomes claimable when it is
``planned`` or ``revision_requested``; the worker leases it, walks it through the
stages below and leaves it at ``awaiting_human_review``. Section N+1 does not exist
until a person approves section N. The final film is assembled only when every
section is approved, and is deliverable only after a person approves the film.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import shutil
import subprocess
import threading
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import and_, delete, or_, select, update

from app.audio import music_library
from app.core.config import Settings
from app.database.engine import Database
from app.models import (
    MediaAssetRecord,
    ProductionMaterial,
    ProductionSection,
    SectionEvent,
    SectionProduction,
    SectionVersion,
    StyleProfile,
    WorkerHeartbeat,
)
from app.sections import audio as sound
from app.sections import (
    continuity,
    creative_director,
    director,
    handoff,
    materials,
    quality,
    render,
    storyboard,
)
from app.sections import script as scripts
from app.sections.narration import (
    RATE,
    NarrationTrack,
    Synth,
    read_wav,
    retime_for_bites,
    total_seconds,
    write_wav,
)
from app.sections.narration import spans as heard_spans
from app.sections.sourcing import DEFAULT_POLICY, Sourcing
from app.sections.sourcing import period_year as sourcing_period
from app.sections.subject import anchors, clean_names, film_subject
from app.storytelling.story_shape import choose_shape, genre_look
from app.visual import blender3d, origins, web_sources
from app.visual.browser_scenes import board as browser_board
from app.visual.browser_scenes import film as browser_film
from app.visual.browser_scenes import house as house_scenes
from app.visual.browser_scenes import shots as browser_shots
from app.visual.look import Look

logger = logging.getLogger(__name__)

STAGES: tuple[tuple[str, float, str], ...] = (
    ("researching", 0.14, "Reading the script and speaking this section's narration"),
    ("sourcing_assets", 0.20, "Searching archives, checking rights and identity"),
    ("generating_assets", 0.18, "Rendering 3D and planning graphics"),
    ("generating_narration", 0.04, "Cutting the narration to the section"),
    ("designing_audio", 0.08, "Placing music, effects and ambience"),
    ("composing", 0.04, "Mixing the stems"),
    ("rendering_preview", 0.24, "Rendering the picture"),
    ("automated_quality_check", 0.08, "Checking picture, sound, sync, rights and style"),
)
WORKING = {name for name, _, _ in STAGES}
FAILED = {"render_failed", "asset_failed", "audio_failed"}
CLAIMABLE = {"planned", "revision_requested"}
TAIL_FRAMES = 75
LEASE_SECONDS = 180


class SectionError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


DUPLICATE_WINDOW = timedelta(minutes=10)


class StageFailed(Exception):
    def __init__(self, status: str, category: str, message: str, retryable: bool = True) -> None:
        super().__init__(message)
        self.status, self.category, self.retryable = status, category, retryable


def utc_now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=UTC)


def _iso(value: datetime | None) -> str | None:
    value = _aware(value)
    return value.isoformat() if value else None


def overall(stage: str, fraction: float) -> float:
    done = 0.0
    for name, weight, _ in STAGES:
        if name == stage:
            return round(done + weight * min(max(fraction, 0.0), 1.0), 4)
        done += weight
    return 1.0


def section_out(row: ProductionSection, fps: int) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "production_id": str(row.production_id),
        "index": row.index,
        "number": row.index + 1,
        "start_frame": row.start_frame,
        "end_frame": row.end_frame,
        "frames": row.end_frame - row.start_frame,
        "start_seconds": round(row.start_frame / fps, 4),
        "end_seconds": round(row.end_frame / fps, 4),
        "status": row.status,
        "stage": row.stage,
        "progress": row.progress,
        "current_version": row.current_version,
        "approved_version": row.approved_version,
        "locked": row.locked,
        "is_last": row.is_last,
        "continuity_stale": row.continuity_stale,
        "pending_instructions": row.pending_instructions,
        "attempt_count": row.attempt_count,
        "max_attempts": row.max_attempts,
        "next_attempt_at": _iso(row.available_at) if row.status in FAILED else None,
        "worker": row.locked_by,
        "error_category": row.error_category,
        "error_message": row.error_message,
        "updated_at": _iso(row.updated_at),
    }


def version_out(row: SectionVersion, full: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": str(row.id),
        "version": row.version,
        "status": row.status,
        "instructions": row.instructions,
        "preview_key": row.preview_key,
        "stems": row.stems,
        "quality": row.quality
        if full
        else {k: row.quality.get(k) for k in ("passed", "score", "fail_count", "warn_count")},
        "created_at": _iso(row.created_at),
    }
    if full:
        out |= {
            "storyboard": row.storyboard,
            "assets": row.assets,
            "audio_cues": row.audio_cues,
            "continuity": row.continuity,
            "continuity_in": row.continuity_in,
            "renderer": row.renderer,
        }
    return out


class SectionService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        *,
        synth: Synth | None = None,
        sourcing: Sourcing | None = None,
        align: bool = True,
    ) -> None:
        self.database = database
        self.settings = settings
        self.root = Path(settings.sections_storage_root)
        self._synth = synth
        self._sourcing = sourcing
        self._sourcing_built = sourcing is not None
        self.align = align
        self._providers: dict[str, Any] | None = None
        self._auditions: dict[str, dict[str, Any]] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    # ------------------------------------------------------------------ helpers

    def folder(self, production_id: uuid.UUID | str) -> Path:
        return self.root / str(production_id)

    def version_folder(self, production_id: Any, index: int, version: int) -> Path:
        return self.folder(production_id) / "sections" / f"{index + 1:03d}" / f"v{version}"

    def key(self, path: Path | str) -> str:
        return str(Path(path).resolve().relative_to(self.root.resolve()))

    def path(self, key: str) -> Path:
        target = (self.root / key).resolve()
        if not target.is_relative_to(self.root.resolve()):
            raise SectionError("Not a production file.", 404)
        return target

    def sourcing(self) -> Sourcing | None:
        if not self._sourcing_built:
            self._sourcing_built = True
            if self.settings.environment != "test":
                from app.sections.sourcing import default_sourcing

                self._sourcing = default_sourcing(self.settings)
        return self._sourcing

    def _tts(self) -> dict[str, Any]:
        if self._providers is None:
            from app.audio.providers import build_audio_providers

            self._providers = build_audio_providers(self.settings)
        return self._providers

    def default_voice(self) -> dict[str, Any]:
        from app.audio.autopilot import DEFAULT_NARRATOR

        return {
            "provider": "pocket",
            "voice_id": DEFAULT_NARRATOR,
            "source": "application default narrator (Pocket TTS)",
        }

    def voices(self) -> dict[str, Any]:
        """Narration engines that can speak right now, with their voices."""
        engines = []
        if self._synth is not None:
            engines.append({"provider": "injected", "configured": True, "voices": []})
        else:
            for name in ("pocket", "kokoro", "elevenlabs", "openai"):
                provider = self._tts().get(name)
                if provider is None:
                    continue
                listed = []
                if name == "pocket":
                    from app.audio.providers import POCKET_VOICES

                    listed = [{"voice_id": v, "label": label} for v, label in POCKET_VOICES]
                engines.append(
                    {
                        "provider": name,
                        "configured": bool(getattr(provider, "configured", False)),
                        "voices": listed,
                    }
                )
        return {"default": self.default_voice(), "engines": engines}

    async def voices_with_saved(self) -> dict[str, Any]:
        """The engines' own voices plus the ones saved in the Audio Studio."""
        out = self.voices()
        saved = await self.house_voices()
        for engine in out["engines"]:
            if engine["provider"] == "pocket" and engine["configured"]:
                engine["voices"] = [*engine["voices"], *saved]
        return out

    async def house_voices(self) -> list[dict[str, Any]]:
        """Voices saved in the Audio Studio that the built-in engine can speak in."""
        from app.models.audio import HouseVoice

        async with self.database.session_factory() as session:
            rows = (
                await session.scalars(
                    select(HouseVoice)
                    .where(HouseVoice.clone_status == "ready", HouseVoice.status == "active")
                    .order_by(HouseVoice.name)
                )
            ).all()
            return [
                {
                    "provider": "pocket",
                    "voice_id": f"house:{row.id}",
                    "label": f"{row.name} (your saved voice)",
                }
                for row in rows
            ]

    async def speak(self, text: str, voice: dict[str, Any]) -> bytes:
        """One sentence as 16-bit WAV bytes in the production's voice."""
        if self._synth is not None:
            return await self._synth(text, voice)
        name = str(voice.get("provider") or "pocket")
        provider = self._tts().get(name)
        if provider is None or not getattr(provider, "configured", False):
            raise StageFailed(
                "audio_failed",
                "narration_engine_unavailable",
                f"The narration engine “{name}” is not configured on this service, so "
                "nothing was spoken. Choose another voice or configure the engine.",
                retryable=False,
            )
        result = await provider.synthesize(
            text=text,
            voice_id=str(voice.get("voice_id") or ""),
            model_id=str(voice.get("model_id") or ""),
            language=str(voice.get("language") or "en"),
            parameters=dict(voice.get("parameters") or {}),
        )
        if "wav" in (result.content_type or ""):
            return bytes(result.content)
        return await asyncio.to_thread(_to_wav, bytes(result.content))

    async def _event(
        self, session: Any, production_id: Any, section: ProductionSection | None, action: str,
        note: str = "", version: int | None = None, actor: str = "user",
    ) -> None:  # fmt: skip
        session.add(
            SectionEvent(
                production_id=production_id,
                section_id=section.id if section else None,
                version=version,
                action=action,
                note=note[:4000],
                actor=actor[:120],
            )
        )

    # ------------------------------------------------------------------- voices

    async def request_audition(self, voice: dict[str, Any], text: str) -> dict[str, Any]:
        """Speak a short sample in the background; the request returns at once."""
        audition_id = uuid.uuid4().hex[:16]
        target = self.root / "auditions" / f"{audition_id}.wav"
        self._auditions[audition_id] = {"id": audition_id, "status": "running", "voice": voice}

        async def run() -> None:
            try:
                data = await self.speak(text, voice)
                await asyncio.to_thread(_write_bytes, target, data)
                self._auditions[audition_id] |= {"status": "ready", "key": self.key(target)}
            except Exception as exc:  # noqa: BLE001
                self._auditions[audition_id] |= {"status": "failed", "error": str(exc)[:300]}

        task = asyncio.create_task(run(), name=f"voice-audition-{audition_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return self._auditions[audition_id]

    def audition(self, audition_id: str) -> dict[str, Any]:
        found = self._auditions.get(audition_id)
        if found is None:
            raise SectionError("That audition does not exist.", 404)
        return found

    async def approved_scripts(self) -> list[dict[str, Any]]:
        from app.models import ScriptVersion

        async with self.database.session_factory() as session:
            rows = (
                await session.scalars(
                    select(ScriptVersion)
                    .where(ScriptVersion.status == "approved")
                    .order_by(ScriptVersion.created_at.desc())
                    .limit(60)
                )
            ).all()
            return [
                {
                    "version_id": str(r.id),
                    "project_id": str(r.project_id),
                    "title": r.title,
                    "version_number": r.version_number,
                    "created_at": _iso(r.created_at),
                }
                for r in rows
            ]

    # --------------------------------------------------------------- productions

    async def create_production(
        self,
        *,
        title: str = "",
        script_text: str | None = None,
        script_version_id: uuid.UUID | None = None,
        section_seconds: float = 20.0,
        style_profile_id: uuid.UUID | None = None,
        voice: dict[str, Any] | None = None,
        creative_brief: dict[str, Any] | None = None,
        rights_policy: dict[str, Any] | None = None,
        accept_unverified_script: bool = False,
    ) -> dict[str, Any]:
        if not 5.0 <= float(section_seconds) <= 120.0:
            raise SectionError("Section length must be between 5 and 120 seconds.")
        fps = origins.FPS
        frames = round(float(section_seconds) * fps)
        if abs(frames / fps - float(section_seconds)) > 1e-6:
            raise SectionError(f"Section length must be a whole number of frames at {fps} fps.")
        async with self.database.session_factory() as session:
            script_project_id = None
            script_brief: dict[str, Any] = {}
            script_integrity: dict[str, Any] = {}
            if script_version_id is not None:
                from app.models import ScriptVersion

                try:
                    found_title, sentences = await scripts.from_script_version(
                        session, script_version_id
                    )
                except LookupError as exc:
                    raise SectionError(str(exc), 404) from exc
                version = await session.get(ScriptVersion, script_version_id)
                if version is not None and version.status != "approved":
                    raise SectionError(
                        "Only an approved script can go into production "
                        f"(this version is {version.status}).",
                        409,
                    )
                script_project_id = getattr(version, "project_id", None)
                title = title or found_title
                script_brief = dict(getattr(version, "narrative_brief", None) or {})
                script_integrity = scripts.integrity_summary(
                    getattr(version, "integrity_report", None) or {}
                )
                length = scripts.length_check(
                    sentences, getattr(version, "intended_runtime_minutes", None)
                )
                if length["short"] and not accept_unverified_script:
                    # The D.B. Cooper script was 32 words against a 5-minute target and
                    # became an 11-second film. A script that short is filler, not a film.
                    raise SectionError(
                        f"This script is too short: {length['reason']} It was written from a "
                        "dossier without enough sourced claims. Run the research again, then "
                        "rewrite the script, or start again and tick “Produce it anyway”.",
                        409,
                    )
                subject = scripts.subject_check(title, sentences)
                if subject["off_subject"]:
                    raise SectionError(
                        f"This script does not match its title: {subject['reason']} Rewrite "
                        "the script about the title's subject, or change the title to what the "
                        "script is about.",
                        409,
                    )
                if script_integrity.get("blocked") and not accept_unverified_script:
                    # The review film was written from an empty dossier: every block was
                    # unsupported and the names in it were invented. That is stopped here,
                    # before any narration is recorded.
                    raise SectionError(
                        "This script failed its integrity check: "
                        f"{script_integrity['reason']} Send it back to the Script Studio for "
                        "research, or start again and tick “Produce it anyway” to accept an "
                        "unverified script.",
                        409,
                    )
            else:
                sentences = scripts.from_text(script_text or "", title)
            # Stock lines, template text, spliced titles and repeated sentences never reach
            # the narrator; what was removed is kept on the production for the reviewer.
            sentences, script_removed = scripts.lint(sentences, title)
            if not sentences:
                raise SectionError("The script has no narration to produce.")
            # A second Start (a double click, a retried request) within a few minutes is the
            # same production, not a new half-made one beside it.
            script_hash = hashlib.sha256(
                json.dumps([s["text"] for s in sentences]).encode("utf-8")
            ).hexdigest()
            recent = (
                await session.scalars(
                    select(SectionProduction)
                    .where(
                        SectionProduction.title == (title or "Untitled documentary")[:500],
                        SectionProduction.created_at >= datetime.now(UTC) - DUPLICATE_WINDOW,
                        SectionProduction.status.not_in(["failed", "cancelled"]),
                    )
                    .order_by(SectionProduction.created_at.desc())
                )
            ).all()
            for row in recent:
                if (row.memory or {}).get("script_hash") == script_hash:
                    return await self.get_production(row.id)
            profile_row = None
            if style_profile_id is not None:
                profile_row = await session.get(StyleProfile, style_profile_id)
                if profile_row is None:
                    raise SectionError("That style profile does not exist.", 404)
                if profile_row.status != "approved":
                    raise SectionError("Only an approved style profile can direct a production.")
                profile_basis = "chosen for this production"
            else:
                profile_row = (
                    await session.scalars(
                        select(StyleProfile).where(
                            StyleProfile.is_default.is_(True), StyleProfile.status == "approved"
                        )
                    )
                ).first()
                profile_basis = "the default approved reference profile"
                if profile_row is None:
                    # No default set: the most recent approved profile still directs the
                    # film rather than silently falling back to house settings.
                    profile_row = (
                        await session.scalars(
                            select(StyleProfile)
                            .where(StyleProfile.status == "approved")
                            .order_by(StyleProfile.created_at.desc())
                        )
                    ).first()
                    profile_basis = (
                        "the most recent approved reference profile (no default is set)"
                        if profile_row is not None
                        else "no approved reference profile exists: house defaults are used"
                    )
            from app.visual.direction import build_brief

            text = " ".join(s["text"] for s in sentences)
            brief = build_brief(title, title, text).to_dict()
            # The genre decides the look and the music palette: a true-crime film is not
            # directed like a technology explainer.
            shape = choose_shape(title, text, genre=(creative_brief or {}).get("genre"))
            brief.update(
                {
                    "captions": True,
                    "allow_3d": True,
                    "allow_footage": True,
                    "layer": "documentary_creative_direction",
                    "subject": title,
                }
            )
            brief.update(genre_look(shape))
            if self.settings.film_design_from_script:
                # One world and one accent for this film, from its own script, and not
                # the ones the films just before it used: a genre is not a uniform.
                from app.visual import film_design

                earlier = (
                    await session.scalars(
                        select(SectionProduction.creative_brief)
                        .order_by(SectionProduction.created_at.desc())
                        .limit(3)
                    )
                ).all()
                brief.update(
                    film_design.design(title, text, [dict(b or {}) for b in reversed(earlier)])
                )
            brief.update(creative_brief or {})
            # Who and what the film is about: every picture search starts from these.
            brief["film_subject"] = film_subject(
                title, [s["text"] for s in sentences], script_brief
            )
            brief["reference_basis"] = profile_basis
            # The film's direction, with the basis of every setting: measured on the saved
            # reference, worked out from the script, a house default, or set by a person.
            brief["film_brief"] = director.film_brief(
                title=title or "Untitled documentary",
                profile=dict(profile_row.profile) if profile_row else None,
                profile_name=(
                    f"{profile_row.name} v{profile_row.version}" if profile_row else ""
                ),
                reference_basis=profile_basis,
                subject=brief["film_subject"],
                story=shape,
                brief=brief,
                edited=creative_brief,
            )
            chosen = dict(voice or {})
            if chosen.get("voice_id"):
                chosen.setdefault("provider", "pocket")
                chosen["source"] = "chosen for this production"
            else:
                chosen = self.default_voice()
            words = sum(len(s["text"].split()) for s in sentences)
            production = SectionProduction(
                title=(title or "Untitled documentary")[:500],
                script_project_id=script_project_id,
                script_version_id=script_version_id,
                style_profile_id=profile_row.id if profile_row else None,
                section_seconds=float(section_seconds),
                fps=fps,
                width=origins.WIDTH,
                height=origins.HEIGHT,
                script=sentences,
                creative_brief=brief,
                voice=chosen,
                rights_policy={**DEFAULT_POLICY, **(rights_policy or {})},
                music_plan=sound.plan_music(sentences, palette=shape["music"]),
                memory={
                    "story_shape": {
                        k: shape[k] for k in ("genre", "genre_label", "hook", "arc", "outro")
                    },
                    "script_removed": script_removed[:200],
                    "script_hash": script_hash,
                    "script_integrity": {
                        **script_integrity,
                        "accepted_unverified": bool(
                            script_integrity.get("blocked") and accept_unverified_script
                        ),
                    },
                    "estimated_seconds": round(words / 2.55 + 0.35 * len(sentences), 1),
                    "word_count": words,
                    "overrides": {},
                },
            )
            session.add(production)
            await session.flush()
            session.add(
                ProductionSection(
                    production_id=production.id, index=0, start_frame=0, end_frame=frames
                )
            )
            await self._event(session, production.id, None, "production_created", actor="system")
            await session.commit()
            production_id = production.id
        return await self.get_production(production_id)

    async def list_productions(self) -> list[dict[str, Any]]:
        async with self.database.session_factory() as session:
            rows = (
                await session.scalars(
                    select(SectionProduction)
                    .order_by(SectionProduction.created_at.desc())
                    .limit(50)
                )
            ).all()
            out = []
            for row in rows:
                sections = (
                    await session.scalars(
                        select(ProductionSection).where(ProductionSection.production_id == row.id)
                    )
                ).all()
                out.append(self._production_summary(row, list(sections)))
            return out

    def _production_summary(
        self, row: SectionProduction, sections: list[ProductionSection]
    ) -> dict[str, Any]:
        frames = round(row.section_seconds * row.fps)
        total = total_seconds(row.narration_timeline, row.script)
        estimate = total or float(row.memory.get("estimated_seconds") or 0.0)
        return {
            "id": str(row.id),
            "title": row.title,
            "status": row.status,
            "section_seconds": row.section_seconds,
            "section_frames": frames,
            "fps": row.fps,
            "width": row.width,
            "height": row.height,
            "sentences": len(row.script),
            "duration_seconds": total,
            "duration_is_estimate": total is None,
            "estimated_seconds": round(estimate, 1),
            "estimated_sections": max(int(-(-estimate * row.fps // frames)), len(sections), 1),
            "sections_created": len(sections),
            "sections_approved": sum(1 for s in sections if s.locked),
            "final_key": row.final_key,
            "final_approved_at": _iso(row.final_approved_at),
            "deliverable": row.status == "approved",
            "video_project_id": str(row.video_project_id) if row.video_project_id else None,
            "handed_off": bool(row.status == "approved" and (row.package or {}).get("handoff")),
            "error_message": row.error_message,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }

    async def get_production(self, production_id: uuid.UUID) -> dict[str, Any]:
        production_id = _uid(production_id)
        async with self.database.session_factory() as session:
            row = await session.get(SectionProduction, production_id)
            if row is None:
                raise SectionError("That production does not exist.", 404)
            sections = list(
                (
                    await session.scalars(
                        select(ProductionSection)
                        .where(ProductionSection.production_id == production_id)
                        .order_by(ProductionSection.index)
                    )
                ).all()
            )
            profile = (
                await session.get(StyleProfile, row.style_profile_id)
                if row.style_profile_id
                else None
            )
            events = (
                await session.scalars(
                    select(SectionEvent)
                    .where(SectionEvent.production_id == production_id)
                    .order_by(SectionEvent.created_at.desc())
                    .limit(40)
                )
            ).all()
            by_id = {s.id: s.index + 1 for s in sections}
            out = self._production_summary(row, sections)
            memory = dict(row.memory or {})
            out |= {
                "story": {
                    **dict(memory.get("story_shape") or {}),
                    "removed": list(memory.get("script_removed") or [])[:50],
                },
                "creative_brief": row.creative_brief,
                "voice": row.voice,
                "rights_policy": row.rights_policy,
                "music_plan": row.music_plan,
                "style_profile": (
                    {"id": str(profile.id), "name": profile.name, "version": profile.version}
                    if profile
                    else None
                ),
                "final_report": row.final_report,
                "package": row.package or {},
                "sections": [section_out(s, row.fps) for s in sections],
                "events": [
                    {
                        "action": e.action,
                        "section": by_id.get(e.section_id) if e.section_id else None,
                        "version": e.version,
                        "note": e.note,
                        "actor": e.actor,
                        "at": _iso(e.created_at),
                    }
                    for e in events
                ],
            }
            return out

    async def get_section(self, section_id: uuid.UUID) -> dict[str, Any]:
        section_id = _uid(section_id)
        async with self.database.session_factory() as session:
            row = await session.get(ProductionSection, section_id)
            if row is None:
                raise SectionError("That section does not exist.", 404)
            production = await session.get(SectionProduction, row.production_id)
            versions = (
                await session.scalars(
                    select(SectionVersion)
                    .where(SectionVersion.section_id == section_id)
                    .order_by(SectionVersion.version)
                )
            ).all()
            assert production is not None
            out = section_out(row, production.fps)
            out["versions"] = [version_out(v, full=False) for v in versions]
            current = next((v for v in versions if v.version == row.current_version), None)
            out["current"] = version_out(current) if current else None
            return out

    async def get_version(self, section_id: uuid.UUID, version: int) -> dict[str, Any]:
        section_id = _uid(section_id)
        async with self.database.session_factory() as session:
            row = (
                await session.scalars(
                    select(SectionVersion).where(
                        SectionVersion.section_id == section_id, SectionVersion.version == version
                    )
                )
            ).first()
            if row is None:
                raise SectionError("That version does not exist.", 404)
            return version_out(row)

    async def compare(self, section_id: uuid.UUID, a: int, b: int) -> dict[str, Any]:
        """Two versions of a section side by side, with what changed between them."""
        section_id = _uid(section_id)
        left, right = await self.get_version(section_id, a), await self.get_version(section_id, b)

        def digest(v: dict[str, Any]) -> dict[str, Any]:
            shots = v["storyboard"].get("shots", [])
            return {
                "version": v["version"],
                "preview_key": v["preview_key"],
                "instructions": v["instructions"],
                "shots": [
                    {
                        "shot_id": s["shot_id"],
                        "kind": s["kind"],
                        "frames": s["frames"],
                        "assets": [x["title"] for x in s["assets"]],
                        "transition_in": s["transition_in"],
                    }
                    for s in shots
                ],
                "music": [c["mood"] for c in v["audio_cues"].get("music", [])],
                "sfx_placed": len(v["audio_cues"].get("sfx", [])),
                "assets": sorted(x["asset_id"] for x in v["assets"] if x.get("selected")),
                "quality": {k: v["quality"].get(k) for k in ("passed", "score", "fail_count")},
            }

        da, db = digest(left), digest(right)
        changes = []
        if [s["kind"] for s in da["shots"]] != [s["kind"] for s in db["shots"]]:
            changes.append("The shot list changed.")
        added = sorted(set(db["assets"]) - set(da["assets"]))
        removed = sorted(set(da["assets"]) - set(db["assets"]))
        if added or removed:
            changes.append(f"{len(removed)} asset(s) removed, {len(added)} added.")
        if da["music"] != db["music"]:
            changes.append(f"Music changed from {da['music']} to {db['music']}.")
        if da["sfx_placed"] != db["sfx_placed"]:
            changes.append(f"Effects placed: {da['sfx_placed']} → {db['sfx_placed']}.")
        if not changes:
            changes.append("No structural change: same shots, assets and cues.")
        return {"a": da, "b": db, "changes": changes, "assets_added": added,
                "assets_removed": removed}  # fmt: skip

    # ----------------------------------------------------------------- decisions

    async def approve(
        self, section_id: uuid.UUID, *, note: str = "", acknowledge_failures: bool = False,
        actor: str = "user",
    ) -> dict[str, Any]:  # fmt: skip
        section_id = _uid(section_id)
        async with self.database.session_factory() as session:
            row = await session.get(ProductionSection, section_id)
            if row is None:
                raise SectionError("That section does not exist.", 404)
            if row.status != "awaiting_human_review":
                raise SectionError(
                    f"Only a section awaiting review can be approved (this one is {row.status})."
                )
            production = await session.get(SectionProduction, row.production_id)
            assert production is not None
            version = (
                await session.scalars(
                    select(SectionVersion).where(
                        SectionVersion.section_id == row.id,
                        SectionVersion.version == row.current_version,
                    )
                )
            ).first()
            if version is None:
                raise SectionError("The section has no rendered version to approve.")
            hard = quality.blocking(list(version.quality.get("findings") or []))
            if hard:
                raise SectionError(
                    "This version cannot be approved until these checks pass: "
                    f"{', '.join(c.replace('_', ' ') for c in hard)}. Request a revision.",
                    409,
                )
            if not version.quality.get("passed", False) and not acknowledge_failures:
                raise SectionError(
                    "This version has failing quality checks. Request a revision, or approve "
                    "again acknowledging the failures.",
                    409,
                )
            row.status, row.locked, row.approved_version = "approved", True, row.current_version
            row.continuity_stale = False
            row.stage, row.updated_at = "approved", utc_now()
            version.status = "approved"
            await self._event(
                session, production.id, row, "approved",
                note + (" (failing checks acknowledged)" if not version.quality.get("passed") else ""),  # noqa: E501
                row.current_version, actor,
            )  # fmt: skip
            sections = list(
                (
                    await session.scalars(
                        select(ProductionSection)
                        .where(ProductionSection.production_id == production.id)
                        .order_by(ProductionSection.index)
                    )
                ).all()
            )
            following = next((s for s in sections if s.index == row.index + 1), None)
            if not row.is_last and following is None:
                frames = round(production.section_seconds * production.fps)
                session.add(
                    ProductionSection(
                        production_id=production.id,
                        index=row.index + 1,
                        start_frame=row.end_frame,
                        end_frame=row.end_frame + frames,
                    )
                )
                await self._event(
                    session, production.id, None, "next_section_started",
                    f"Section {row.index + 2} started after section {row.index + 1} was approved.",
                    actor="system",
                )  # fmt: skip
            elif all(s.locked for s in sections) and sections[-1].is_last:
                production.status = "assembling"
                production.error_message = None
                await self._event(
                    session, production.id, None, "final_assembly_queued", actor="system"
                )
            production.updated_at = utc_now()
            await session.commit()
        return await self.get_section(section_id)

    async def request_revision(
        self, section_id: uuid.UUID, *, instructions: str,
        overrides: dict[str, Any] | None = None, actor: str = "user",
    ) -> dict[str, Any]:  # fmt: skip
        section_id = _uid(section_id)
        if not instructions.strip() and not overrides:
            raise SectionError("Say what should change in this section.")
        async with self.database.session_factory() as session:
            row = await session.get(ProductionSection, section_id)
            if row is None:
                raise SectionError("That section does not exist.", 404)
            if row.status not in {"awaiting_human_review", "approved", *FAILED}:
                raise SectionError(f"A section that is {row.status} cannot be revised yet.")
            production = await session.get(SectionProduction, row.production_id)
            assert production is not None
            was_approved = row.locked
            row.status, row.locked, row.approved_version = "revision_requested", False, None
            row.pending_instructions = instructions.strip()[:4000]
            row.stage, row.progress = "revision_requested", 0.0
            row.attempt_count, row.available_at = 0, utc_now()
            row.error_category = row.error_message = None
            row.cancel_requested = False
            row.updated_at = utc_now()
            memory = dict(production.memory)
            memory["overrides"] = {**memory.get("overrides", {}), str(row.index): overrides or {}}
            production.memory = memory
            if was_approved:
                later = (
                    await session.scalars(
                        select(ProductionSection).where(
                            ProductionSection.production_id == production.id,
                            ProductionSection.index > row.index,
                        )
                    )
                ).all()
                for other in later:
                    other.continuity_stale = True
                if production.status in {
                    "assembling", "assembling_running", "awaiting_final_approval", "approved"
                }:  # fmt: skip
                    production.status = "in_production"
                    production.final_approved_at = None
                    # The earlier film is no longer the finished one downstream.
                    await handoff.withdraw(session, production)
                    package = dict(production.package or {})
                    if package.pop("handoff", None):
                        production.package = package
            await self._event(
                session, production.id, row, "revision_requested", instructions,
                row.current_version, actor,
            )  # fmt: skip
            production.updated_at = utc_now()
            await session.commit()
        return await self.get_section(section_id)

    async def retry(self, section_id: uuid.UUID) -> dict[str, Any]:
        section_id = _uid(section_id)
        async with self.database.session_factory() as session:
            row = await session.get(ProductionSection, section_id)
            if row is None:
                raise SectionError("That section does not exist.", 404)
            if row.status not in FAILED | {"cancelled"}:
                raise SectionError("Only a failed or cancelled section can be retried.")
            row.status = "planned" if row.current_version == 0 else "revision_requested"
            row.attempt_count, row.available_at = 0, utc_now()
            row.cancel_requested = False
            row.error_category = row.error_message = None
            row.stage, row.progress = "queued", 0.0
            await self._event(session, row.production_id, row, "retried")
            await session.commit()
        return await self.get_section(section_id)

    async def cancel(self, section_id: uuid.UUID) -> dict[str, Any]:
        section_id = _uid(section_id)
        async with self.database.session_factory() as session:
            row = await session.get(ProductionSection, section_id)
            if row is None:
                raise SectionError("That section does not exist.", 404)
            if row.status in WORKING:
                row.cancel_requested = True
            elif row.status in CLAIMABLE | FAILED:
                row.status, row.stage = "cancelled", "cancelled"
            else:
                raise SectionError(f"A section that is {row.status} cannot be cancelled.")
            await self._event(session, row.production_id, row, "cancel_requested")
            await session.commit()
        return await self.get_section(section_id)

    async def approve_final(self, production_id: uuid.UUID, *, note: str = "",
                            acknowledge_failures: bool = False) -> dict[str, Any]:  # fmt: skip
        production_id = _uid(production_id)
        async with self.database.session_factory() as session:
            row = await session.get(SectionProduction, production_id)
            if row is None:
                raise SectionError("That production does not exist.", 404)
            if row.status != "awaiting_final_approval":
                raise SectionError("The finished film is not waiting for approval.")
            hard = quality.blocking(list(row.final_report.get("findings") or []))
            if hard:
                raise SectionError(
                    "The finished film cannot be approved until these checks pass: "
                    f"{', '.join(c.replace('_', ' ') for c in hard)}. Revise the sections "
                    "concerned and assemble again.",
                    409,
                )
            if not row.final_report.get("passed", False) and not acknowledge_failures:
                raise SectionError(
                    "The final checks have failures. Fix the sections, or approve again "
                    "acknowledging the failures.",
                    409,
                )
            row.status, row.final_approved_at = "approved", utc_now()
            await self._event(session, row.id, None, "final_approved", note)
            film = self.path(row.final_key) if row.final_key else None
            if film is None or not film.is_file():
                raise SectionError("The finished film is missing; assemble it again.", 409)
            try:
                handed = await handoff.register(
                    session,
                    production=row,
                    film=film,
                    package_folder=self.folder(row.id) / "package",
                    video_root=Path(self.settings.video_storage_root),
                    measurements=dict(row.final_report.get("measurements") or {}),
                    actor="user",
                    note=note,
                    settings=self.settings,
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("production_handoff_failed")
                raise SectionError(
                    "The film could not be passed to the Short-Form and Publishing studios "
                    f"({type(exc).__name__}: {exc}). It was not approved; try again.",
                    500,
                ) from exc
            row.package = {**dict(row.package or {}), "handoff": handed}
            await self._event(
                session, row.id, None, "handed_off",
                "The film is now in the Short-Form Studio and the Publishing Studio.",
                actor="system",
            )  # fmt: skip
            await session.commit()
        return await self.get_production(production_id)

    # ------------------------------------------------------------------ package

    async def _music_library(
        self, production_id: uuid.UUID, spans: list[dict[str, Any]]
    ) -> tuple[dict[str, np.ndarray], dict[str, str]]:
        """Licensed tracks for the film's moods, fetched once per production."""
        if not self.settings.music_library_enabled or self.settings.environment == "test":
            return {}, {}
        moods = [str(s["mood"]) for s in spans if s.get("mood") not in {None, "none"}]
        try:
            tracks = await asyncio.to_thread(
                music_library.ensure, moods, self.folder(production_id) / "music"
            )
        except Exception:  # noqa: BLE001 - the synthesised bed is always there
            logger.exception("music_library_failed")
            return {}, {}
        library = {m: a for m, t in tracks.items() if (a := music_library.load(t)) is not None}
        return library, {m: music_library.credit(t) for m, t in tracks.items()}

    async def build_package(self, production_id: uuid.UUID) -> dict[str, Any]:
        """Thumbnails, titles, description and caption files for the compiled film."""
        production_id = _uid(production_id)
        async with self.database.session_factory() as session:
            row = await session.get(SectionProduction, production_id)
            if row is None:
                raise SectionError("That production does not exist.", 404)
            if not row.final_key:
                raise SectionError("The film has not been compiled yet.", 409)
            pictures = (
                await session.scalars(
                    select(MediaAssetRecord.storage_key).where(
                        MediaAssetRecord.production_id == production_id,
                        MediaAssetRecord.selected.is_(True),
                        MediaAssetRecord.media_kind == "image",
                        MediaAssetRecord.storage_key.is_not(None),
                    )
                )
            ).all()
            credited = (
                await session.execute(
                    select(MediaAssetRecord.creator, MediaAssetRecord.source_url,
                           MediaAssetRecord.provider).where(
                        MediaAssetRecord.production_id == production_id,
                        MediaAssetRecord.selected.is_(True),
                        MediaAssetRecord.rights_status == "credited_web",
                    )
                )
            ).all()  # fmt: skip
            used_pages = (
                await session.scalars(
                    select(MediaAssetRecord.source_url).where(
                        MediaAssetRecord.production_id == production_id,
                        MediaAssetRecord.selected.is_(True),
                        MediaAssetRecord.source_url.is_not(None),
                    )
                )
            ).all()
            title, script, timeline = row.title, list(row.script), list(row.narration_timeline)
            researched = row.script_project_id is not None
            script_project_id = row.script_project_id
            film = self.path(row.final_key)
            seconds = float((row.final_report.get("measurements") or {}).get("seconds") or 0.0)
        sources = [str(self.root / k) for k in dict.fromkeys(pictures) if (self.root / k).is_file()]
        # Every site the story was researched from or a picture came from, named in the
        # description so each publisher is credited.
        source_sites = await self._story_source_pages(script_project_id) + [
            str(url) for url in used_pages if url
        ]
        # A director model (when configured) writes the thumbnail lines; else the rules do.
        headlines = await creative_director.thumbnail_lines(
            self.settings, title=title,
            script=" ".join(str(b.get("text") or "") for b in script if isinstance(b, dict)),
        )  # fmt: skip
        try:
            package = await asyncio.to_thread(
                handoff.write_package,
                folder=self.folder(production_id) / "package", film=film,
                duration=seconds or total_seconds(timeline, script) or 0.0, title=title,
                script=script, timeline=timeline, sources=sources, key=self.key,
                researched=researched, source_sites=source_sites, headlines=headlines,
                credits=music_library.credits(self.folder(production_id) / "music") + [
                    f"{web_sources.credit_line({'creator': c, 'source_url': u})} "
                    f"(via {web_sources.PROVIDER_NAMES.get(p, p)})"
                    for c, u, p in credited
                ],
            )  # fmt: skip
        except Exception as exc:  # noqa: BLE001
            logger.exception("production_package_failed")
            package = {
                "error": f"The thumbnails and captions could not be made ({type(exc).__name__}: "
                f"{exc}).",
                "created_at": utc_now().isoformat(),
            }
        async with self.database.session_factory() as session:
            row = await session.get(SectionProduction, production_id)
            assert row is not None
            earlier = dict(row.package or {})
            names = {t["name"] for t in package.get("thumbnails") or []}
            chosen = {
                k: v
                for k, v in dict(earlier.get("chosen") or {}).items()
                if k == "title" or v in names
            }
            package = _plain(package) | {
                "chosen": chosen,
                **({"handoff": earlier["handoff"]} if earlier.get("handoff") else {}),
            }
            row.package = package
            if "error" not in package and row.status == "approved" and not package.get("handoff"):
                # Approved before films were passed on: pass it on now.
                handed = await handoff.register(
                    session, production=row, film=film,
                    package_folder=self.folder(production_id) / "package",
                    video_root=Path(self.settings.video_storage_root),
                    measurements=dict(row.final_report.get("measurements") or {}),
                    actor="user", note="", settings=self.settings,
                )  # fmt: skip
                row.package = {**package, "handoff": handed}
                package = row.package
            elif "error" not in package:
                await handoff.sync_package(
                    session, row, self.folder(production_id) / "package",
                    Path(self.settings.video_storage_root),
                )  # fmt: skip
            await session.commit()
        return package

    async def rebuild_package(self, production_id: uuid.UUID) -> dict[str, Any]:
        """Make the package again in the background (never inside the request)."""
        production_id = _uid(production_id)
        async with self.database.session_factory() as session:
            row = await session.get(SectionProduction, production_id)
            if row is None:
                raise SectionError("That production does not exist.", 404)
            if not row.final_key or row.status not in {"awaiting_final_approval", "approved"}:
                raise SectionError("The film has not been compiled yet.", 409)
            row.package = {**dict(row.package or {}), "rebuilding": True}
            await session.commit()

        async def run() -> None:
            try:
                await self.build_package(production_id)
            except Exception:  # noqa: BLE001
                logger.exception("production_package_rebuild_failed")

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return await self.get_production(production_id)

    async def choose_package(
        self, production_id: uuid.UUID, *, title: str | None = None,
        thumbnail_long: str | None = None, thumbnail_short: str | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """Record which title and thumbnails the person picked."""
        production_id = _uid(production_id)
        async with self.database.session_factory() as session:
            row = await session.get(SectionProduction, production_id)
            if row is None:
                raise SectionError("That production does not exist.", 404)
            package = dict(row.package or {})
            if not package.get("thumbnails"):
                raise SectionError("There is nothing to choose from yet.", 409)
            names = {t["name"]: t["format"] for t in package["thumbnails"]}
            chosen = dict(package.get("chosen") or {})
            if title is not None:
                if not title.strip():
                    raise SectionError("A title cannot be empty.")
                chosen["title"] = title.strip()[:100]
            for field, value, shape in (
                ("thumbnail_long", thumbnail_long, "long"),
                ("thumbnail_short", thumbnail_short, "short"),
            ):
                if value is None:
                    continue
                if names.get(value) != shape:
                    raise SectionError("That thumbnail is not one of the options.")
                chosen[field] = value
            package["chosen"] = chosen
            row.package = package
            await handoff.sync_choice(session, row)
            await self._event(session, row.id, None, "package_choice", json.dumps(chosen)[:500])
            await session.commit()
        return await self.get_production(production_id)

    # ---------------------------------------------------------------- materials

    def _material_out(self, row: ProductionMaterial) -> dict[str, Any]:
        understanding = {
            k: v for k, v in dict(row.understanding or {}).items() if k not in {"frames", "record"}
        }
        return {
            "id": str(row.id),
            "production_id": str(row.production_id),
            "added_in_section": None if row.section_index is None else row.section_index + 1,
            "filename": row.filename,
            "media_kind": row.media_kind,
            "key": row.storage_key,
            "size_bytes": row.size_bytes,
            "width": row.width,
            "height": row.height,
            "duration_seconds": row.duration_seconds,
            "note": row.note,
            "rights_statement": row.rights_statement,
            "credit": row.credit,
            "status": row.status,
            "understanding": understanding,
            "placement": row.placement or {},
            "error_message": row.error_message,
            "created_at": _iso(row.created_at),
        }

    async def add_material(
        self, production_id: uuid.UUID, *, filename: str, content_type: str, chunks: Any,
        note: str = "", rights_statement: str = "", credit: str = "",
        section_index: int | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """Store a person's picture or clip; understanding it is the worker's job."""
        production_id = _uid(production_id)
        kind = materials.kind_of(content_type, filename)
        if kind is None:
            raise SectionError("Add a JPEG, PNG or WebP picture, or an MP4, MOV or WebM clip.", 415)
        if not rights_statement.strip():
            raise SectionError(
                "Say why you may use this material (for example: “I took this photograph”, "
                "or the licence it is under). It is kept with the film's rights record."
            )
        async with self.database.session_factory() as session:
            if await session.get(SectionProduction, production_id) is None:
                raise SectionError("That production does not exist.", 404)
        media_kind, extension = kind
        material_id = uuid.uuid4()
        folder = self.folder(production_id) / "materials"
        folder.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
        target = folder / f"{material_id}{extension}"
        digest, size = hashlib.sha256(), 0
        try:
            with target.open("wb") as handle:  # noqa: ASYNC230
                async for chunk in chunks:
                    size += len(chunk)
                    if size > materials.MAX_BYTES:
                        raise SectionError("That file is larger than 300 MB.", 413)
                    digest.update(chunk)
                    handle.write(chunk)
            if size == 0:
                raise SectionError("The file is empty.")
            if media_kind == "image":
                await asyncio.to_thread(_check_picture, target)
        except SectionError:
            target.unlink(missing_ok=True)  # noqa: ASYNC240
            raise
        async with self.database.session_factory() as session:
            row = ProductionMaterial(
                id=material_id, production_id=production_id, section_index=section_index,
                filename=Path(filename or f"material{extension}").name[:300],
                media_kind=media_kind, content_type=(content_type or "")[:120],
                storage_key=self.key(target), sha256=digest.hexdigest(), size_bytes=size,
                note=note.strip()[:2000], rights_statement=rights_statement.strip()[:2000],
                credit=credit.strip()[:300], status="analysing",
            )  # fmt: skip
            session.add(row)
            await self._event(
                session, production_id, None, "material_added", row.filename, actor="user"
            )
            await session.commit()
            return self._material_out(row)

    async def list_materials(self, production_id: uuid.UUID) -> list[dict[str, Any]]:
        production_id = _uid(production_id)
        async with self.database.session_factory() as session:
            rows = (
                await session.scalars(
                    select(ProductionMaterial)
                    .where(ProductionMaterial.production_id == production_id)
                    .order_by(ProductionMaterial.created_at.desc())
                )
            ).all()
            return [self._material_out(r) for r in rows]

    async def delete_material(self, material_id: uuid.UUID) -> dict[str, Any]:
        material_id = _uid(material_id)
        async with self.database.session_factory() as session:
            row = await session.get(ProductionMaterial, material_id)
            if row is None:
                raise SectionError("That material does not exist.", 404)
            used = await session.scalar(
                select(MediaAssetRecord.id)
                .where(
                    MediaAssetRecord.production_id == row.production_id,
                    MediaAssetRecord.provider == "your_material",
                    MediaAssetRecord.selected.is_(True),
                    MediaAssetRecord.source_url == f"uploaded:{row.id}/{row.filename}",
                )
                .limit(1)
            )
            if used is None:
                # Nothing rendered shows it, so the file itself can go.
                self.path(row.storage_key).unlink(missing_ok=True)
                await session.delete(row)
                state = "deleted"
            else:
                # A rendered section shows it: keep the file, stop using it from now on.
                row.status, state = "withdrawn", "withdrawn"
                row.updated_at = utc_now()
            await session.commit()
            return {"id": str(material_id), "status": state}

    async def claim_material(self) -> uuid.UUID | None:
        """The next added file waiting to be understood (stale work is taken again)."""
        stale = utc_now() - timedelta(minutes=15)
        async with self.database.session_factory() as session:
            rows = (
                await session.scalars(
                    select(ProductionMaterial)
                    .where(
                        or_(
                            ProductionMaterial.status == "analysing",
                            and_(
                                ProductionMaterial.status == "understanding",
                                ProductionMaterial.updated_at < stale,
                            ),
                        )
                    )
                    .order_by(ProductionMaterial.created_at)
                    .limit(5)
                )
            ).all()
            for row in rows:
                result = await session.execute(
                    update(ProductionMaterial)
                    .where(
                        ProductionMaterial.id == row.id,
                        ProductionMaterial.status == row.status,
                        ProductionMaterial.updated_at == row.updated_at,
                    )
                    .values(status="understanding", updated_at=utc_now())
                )
                await session.commit()
                if result.rowcount:  # type: ignore[attr-defined]
                    return row.id
        return None

    async def analyse_material(self, material_id: uuid.UUID) -> dict[str, Any]:
        """Look at an added file and decide which narration, if any, it belongs with."""
        material_id = _uid(material_id)
        async with self.database.session_factory() as session:
            row = await session.get(ProductionMaterial, material_id)
            if row is None:
                raise SectionError("That material does not exist.", 404)
            production = await session.get(SectionProduction, row.production_id)
            assert production is not None
            pid, key, kind = row.production_id, row.storage_key, row.media_kind
            note, filename = row.note, row.filename
            script = [
                {"index": int(r.get("index", n)), "text": str(r.get("text") or "")}
                for n, r in enumerate(production.script)
            ]
        try:
            path = self.path(key)
            understanding = await asyncio.to_thread(
                materials.understand, path, kind, note=note, filename=filename,
                folder=self.folder(pid) / "materials" / "frames",
            )  # fmt: skip
            placement = await asyncio.to_thread(materials.match, understanding, script)
            error = None
        except Exception as exc:  # noqa: BLE001
            logger.exception("material_analysis_failed")
            understanding, placement = {}, {}
            error = f"The file could not be read ({type(exc).__name__}: {exc})."[:500]
        async with self.database.session_factory() as session:
            row = await session.get(ProductionMaterial, material_id)
            if row is None:
                return {"id": str(material_id), "status": "deleted"}
            if error:
                row.status, row.error_message = "failed", error
            else:
                production = await session.get(SectionProduction, pid)
                assert production is not None
                placement = await self._where(session, production, placement)
                row.understanding, row.placement = _plain(understanding), _plain(placement)
                row.width, row.height = understanding.get("width"), understanding.get("height")
                row.duration_seconds = understanding.get("duration_seconds")
                row.status, row.error_message = "ready", None
            row.updated_at = utc_now()
            await session.commit()
            return self._material_out(row)

    async def _where(
        self, session: Any, production: SectionProduction, placement: dict[str, Any]
    ) -> dict[str, Any]:
        """Add which section the matched sentence falls in, and what happens next."""
        if placement.get("decision") != "placed":
            return placement
        entry = next(
            (
                e
                for e in production.narration_timeline or []
                if int(e["index"]) == int(placement["sentence"])
            ),
            None,
        )
        if entry is None:
            return placement | {
                "section": None,
                "next": "It will be used when that part of the film is produced.",
            }
        index = int(float(entry["start"]) // float(production.section_seconds))
        section = (
            await session.scalars(
                select(ProductionSection).where(
                    ProductionSection.production_id == production.id,
                    ProductionSection.index == index,
                )
            )
        ).first()
        out = placement | {"section": index + 1, "section_id": str(section.id) if section else None}
        if section is None or section.status in CLAIMABLE:
            out["next"] = f"It will be used when section {index + 1} is produced."
        elif section.status in WORKING:
            out["next"] = (
                f"Section {index + 1} is being produced now; rebuild it afterwards to use this."
            )
            out["needs_rebuild"] = True
        else:
            out["next"] = f"Rebuild section {index + 1} to put it in the film."
            out["needs_rebuild"] = True
        return out

    async def _story_source_pages(self, script_project_id: uuid.UUID | None) -> list[str]:
        """The web pages this film was researched from, best-documented first."""
        if script_project_id is None:
            return []
        from app.models import ResearchSource, ScriptProject

        try:
            async with self.database.session_factory() as session:
                project = await session.get(ScriptProject, script_project_id)
                if project is None:
                    return []
                rows = await session.scalars(
                    select(ResearchSource.url)
                    .where(
                        ResearchSource.dossier_id == project.research_dossier_id,
                        ResearchSource.url.is_not(None),
                    )
                    .limit(40)
                )
                urls = [str(url) for url in rows if url and str(url).startswith("http")]
        except Exception:  # noqa: BLE001 - the archives still answer without the source list
            logger.warning("story_source_pages_unavailable", exc_info=True)
            return []
        return list(dict.fromkeys(urls))

    async def _materials_for(
        self, production_id: uuid.UUID, needs: list[dict[str, Any]], fps: int
    ) -> tuple[dict[int, list[dict[str, Any]]], list[dict[str, Any]]]:
        """Added material that belongs with this section's narration, as assets."""
        async with self.database.session_factory() as session:
            rows = (
                await session.scalars(
                    select(ProductionMaterial)
                    .where(
                        ProductionMaterial.production_id == production_id,
                        ProductionMaterial.status == "ready",
                    )
                    .order_by(ProductionMaterial.created_at.desc())
                )
            ).all()
        placed: dict[int, list[dict[str, Any]]] = {}
        failures: list[dict[str, Any]] = []
        # A clip that is heard with its own sound is shown there, not under its sentence too.
        heard = {str(need["bite"].get("material")) for need in needs if need.get("bite")}
        for number, need in enumerate(needs):
            if need.get("sentence") is None:
                continue
            for row in rows:
                where = row.placement or {}
                if need.get("bite"):
                    if str(row.id) != str(need["bite"].get("material")):
                        continue
                    asset = materials.as_asset(
                        row, self.path(row.storage_key), need=need,
                        folder=self.folder(production_id) / "assets", fps=fps,
                        bite=need["bite"],
                    )  # fmt: skip
                    asset["segment"] = number
                    placed.setdefault(number, []).append(asset)
                    continue
                if str(row.id) in heard:
                    continue
                if where.get("decision") != "placed" or where.get("sentence") != need["sentence"]:
                    continue
                if any(a["external_id"] == str(row.id) for found in placed.values() for a in found):
                    continue  # a sentence split over two shots shows it once
                try:
                    asset = await asyncio.to_thread(
                        materials.as_asset, row, self.path(row.storage_key), need=need,
                        folder=self.folder(production_id) / "assets", fps=fps,
                    )  # fmt: skip
                except Exception as exc:  # noqa: BLE001
                    failures.append(
                        {
                            "code": "material_unusable", "severity": "warn", "area": "visual",
                            "message": f"Your file “{row.filename}” could not be prepared "
                            f"({type(exc).__name__}), so it was left out.",
                            "fix": "Add it again in another format.",
                        }
                    )  # fmt: skip
                    continue
                asset["segment"] = number
                placed.setdefault(number, []).append(asset)
        return placed, failures

    async def _bites_for(
        self, production_id: uuid.UUID, fps: int
    ) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
        """Clips a person added that are heard with their own sound, by the sentence each
        follows. The passage is cut once (picture and sound) and reused on every render."""
        async with self.database.session_factory() as session:
            rows = (
                await session.scalars(
                    select(ProductionMaterial)
                    .where(
                        ProductionMaterial.production_id == production_id,
                        ProductionMaterial.status == "ready",
                        ProductionMaterial.media_kind == "video",
                    )
                    .order_by(ProductionMaterial.created_at)
                )
            ).all()
        out: dict[int, dict[str, Any]] = {}
        failures: list[dict[str, Any]] = []
        folder = self.folder(production_id) / "assets"
        for row in rows:
            where, understanding = row.placement or {}, dict(row.understanding or {})
            sentence = where.get("sentence")
            if where.get("decision") != "placed" or sentence is None or int(sentence) in out:
                continue
            understanding.setdefault("duration_seconds", row.duration_seconds)
            span = materials.bite_span(understanding, row.note or "")
            if span is None:
                continue
            a, b = span
            video = folder / f"bite-{row.id}-{int(a * 100)}-{int(b * 100)}.mp4"
            audio = video.with_suffix(".wav")
            try:
                if not (video.is_file() and audio.is_file()):  # noqa: ASYNC240
                    from app.visual import origins

                    await asyncio.to_thread(
                        materials.cut_bite, self.path(row.storage_key), video, audio, a, b - a,
                        origins.WIDTH, origins.HEIGHT, fps,
                    )  # fmt: skip
            except Exception as exc:  # noqa: BLE001
                failures.append(
                    {
                        "code": "material_sound_unusable", "severity": "warn", "area": "audio",
                        "message": f"The sound of your clip “{row.filename}” could not be "
                        f"prepared ({type(exc).__name__}), so it is shown without its sound.",
                        "fix": "Add it again as an MP4 with AAC sound.",
                    }
                )  # fmt: skip
                continue
            # Captions only for speech the clip was chosen for: words recognised in a
            # clip the person simply asked to hear (crackly archive sound) may be wrong.
            heard_words = [] if materials.sound_wish(row.note or "") == "play" else [
                {"word": w["word"], "start": round(w["start"] - a, 3),
                 "end": round(w["end"] - a, 3)}
                for w in understanding.get("speech_words") or []
                if a <= w["start"] and w["end"] <= b + 0.05
            ]  # fmt: skip
            out[int(sentence)] = {
                "material": str(row.id),
                "seconds": round(b - a, 3),
                "clip_from": a,
                "video": str(video),
                "audio": str(audio),
                "credit": row.credit or "",
                "words": heard_words,
            }  # fmt: skip
        return out, failures

    # --------------------------------------------------------------------- jobs

    async def claim(self, worker_id: str) -> ProductionSection | None:
        """Lease the next section to produce; an expired lease makes a section claimable."""
        now = utc_now()
        async with self.database.session_factory() as session:
            candidates = (
                await session.scalars(
                    select(ProductionSection)
                    .where(
                        or_(
                            and_(
                                ProductionSection.status.in_(CLAIMABLE | FAILED),
                                ProductionSection.available_at <= now,
                            ),
                            and_(
                                ProductionSection.status.in_(WORKING),
                                ProductionSection.lease_until < now,
                            ),
                        )
                    )
                    .order_by(ProductionSection.updated_at)
                    .limit(8)
                )
            ).all()
            for row in candidates:
                if row.cancel_requested:
                    row.status, row.stage, row.cancel_requested = "cancelled", "cancelled", False
                    await session.commit()
                    continue
                if row.status in FAILED and (
                    row.attempt_count >= row.max_attempts or row.error_category == "not_retryable"
                ):
                    continue
                if row.index > 0:
                    before = (
                        await session.scalars(
                            select(ProductionSection).where(
                                ProductionSection.production_id == row.production_id,
                                ProductionSection.index == row.index - 1,
                            )
                        )
                    ).first()
                    if before is None or not before.locked:
                        continue  # never produce N+1 while N is not approved
                if row.status in WORKING and row.attempt_count >= row.max_attempts:
                    row.status, row.stage = "render_failed", "failed"
                    row.error_category = "lease_expired"
                    row.error_message = (
                        "The worker stopped repeatedly while producing this section."
                    )
                    await session.commit()
                    continue
                result = await session.execute(
                    update(ProductionSection)
                    .where(
                        ProductionSection.id == row.id,
                        ProductionSection.attempt_count == row.attempt_count,
                        ProductionSection.status == row.status,
                    )
                    .values(
                        status="researching",
                        stage=STAGES[0][2],
                        progress=0.0,
                        locked_by=worker_id,
                        lease_until=now + timedelta(seconds=LEASE_SECONDS),
                        attempt_count=row.attempt_count + 1,
                        error_category=None,
                        error_message=None,
                        updated_at=now,
                    )
                )
                await session.commit()
                if result.rowcount:  # type: ignore[attr-defined]
                    await session.refresh(row)
                    return row
        return None

    async def heartbeat(
        self, section_id: uuid.UUID, status: str, stage: str, progress: float
    ) -> bool:
        """Extend the lease and record progress. True when a cancel was requested."""
        section_id = _uid(section_id)
        async with self.database.session_factory() as session:
            row = await session.get(ProductionSection, section_id)
            if row is None:
                return True
            if row.status in WORKING:
                row.status = status
                row.stage = stage[:120]
                row.progress = max(row.progress, min(max(progress, 0.0), 1.0))
            row.lease_until = utc_now() + timedelta(seconds=LEASE_SECONDS)
            row.updated_at = utc_now()
            await session.commit()
            return bool(row.cancel_requested)

    async def fail(
        self, section_id: uuid.UUID, *, status: str, category: str, message: str, retryable: bool
    ) -> None:
        section_id = _uid(section_id)
        async with self.database.session_factory() as session:
            row = await session.get(ProductionSection, section_id)
            if row is None:
                return
            if category == "cancelled":
                row.status, row.stage, row.cancel_requested = "cancelled", "cancelled", False
            else:
                row.status, row.stage = status, "failed"
                row.error_category = category if retryable else "not_retryable"
                row.error_message = message[:800]
                delay = min(20 * 2 ** max(row.attempt_count - 1, 0), 600)
                row.available_at = utc_now() + timedelta(seconds=delay)
                await self._event(session, row.production_id, row, status, message, actor="system")
            row.locked_by, row.lease_until = None, None
            row.updated_at = utc_now()
            await session.commit()

    async def worker_beat(
        self, worker_id: str, *, job_id: uuid.UUID | None = None, info: dict[str, Any] | None = None
    ) -> None:
        now = utc_now()
        async with self.database.session_factory() as session:
            row = await session.get(WorkerHeartbeat, worker_id)
            if row is None:
                row = WorkerHeartbeat(worker_id=worker_id, kind="sections", started_at=now)
                session.add(row)
            row.last_seen_at = now
            row.current_job_id = str(job_id) if job_id else None
            if info is not None:
                row.info = info
            await session.commit()

    async def worker_gone(self, worker_id: str) -> None:
        async with self.database.session_factory() as session:
            await session.execute(
                delete(WorkerHeartbeat).where(WorkerHeartbeat.worker_id == worker_id)
            )
            await session.commit()

    # ---------------------------------------------------------------- production

    async def produce(
        self,
        section_id: uuid.UUID,
        *,
        report: Callable[[str, float], None],
        cancel: threading.Event,
    ) -> None:
        """Walk one leased section through every stage to ``awaiting_human_review``."""
        section_id = _uid(section_id)

        def check() -> None:
            if cancel.is_set():
                raise StageFailed("cancelled", "cancelled", "Cancelled.", retryable=False)

        async with self.database.session_factory() as session:
            section = await session.get(ProductionSection, section_id)
            assert section is not None
            production = await session.get(SectionProduction, section.production_id)
            assert production is not None
            profile_row = (
                await session.get(StyleProfile, production.style_profile_id)
                if production.style_profile_id
                else None
            )
            profile = dict(profile_row.profile) if profile_row else None
            last_attempt = section.attempt_count >= section.max_attempts
            previous: dict[str, Any] | None = None
            prior_assets: set[str] = set()
            if section.index > 0:
                before = (
                    await session.scalars(
                        select(ProductionSection).where(
                            ProductionSection.production_id == production.id,
                            ProductionSection.index == section.index - 1,
                        )
                    )
                ).first()
                if before is None or not before.locked:
                    raise StageFailed(
                        "render_failed", "previous_not_approved",
                        "The section before this one is not approved.", retryable=False,
                    )  # fmt: skip
                approved = (
                    await session.scalars(
                        select(SectionVersion).where(
                            SectionVersion.section_id == before.id,
                            SectionVersion.version == before.approved_version,
                        )
                    )
                ).first()
                previous = dict(approved.continuity) if approved else None
            last_version = (
                await session.scalars(
                    select(SectionVersion).where(
                        SectionVersion.section_id == section.id,
                        SectionVersion.version == section.current_version,
                    )
                )
            ).first()
            if last_version is not None:
                prior_assets = {a["asset_id"] for a in last_version.assets if a.get("selected")}
            instructions = section.pending_instructions
            overrides = dict(production.memory.get("overrides", {}).get(str(section.index)) or {})
            # A clip heard with its own sound moves every later sentence, which is only
            # allowed while no later section has been made.
            has_later = (
                await session.scalar(
                    select(ProductionSection.id)
                    .where(
                        ProductionSection.production_id == production.id,
                        ProductionSection.index > section.index,
                    )
                    .limit(1)
                )
            ) is not None
            index, start_frame, end_frame = section.index, section.start_frame, section.end_frame
            version = section.current_version + 1
            fps, title, pid = production.fps, production.title, production.id
            script, timeline = list(production.script), list(production.narration_timeline)
            voice, brief = dict(production.voice), dict(production.creative_brief)
            policy, plan = dict(production.rights_policy), list(production.music_plan)
            integrity = dict((production.memory or {}).get("script_integrity") or {})

        directives = storyboard.interpret(instructions, overrides)
        directives.setdefault("allow_3d", bool(brief.get("allow_3d", True)))
        directives.setdefault("allow_footage", bool(brief.get("allow_footage", True)))
        look = Look.from_profile(profile)
        # The film's own accent (from its script) colours every drawn shot.
        film_accent = tuple(int(c) for c in (brief.get("accent") or look.accent))[:3]
        memory: dict[str, Any] = {
            "shown": dict((previous or {}).get("shown") or {}),
            "used_assets": list((previous or {}).get("used_assets") or []),
            "last_3d_template": (previous or {}).get("last_3d_template"),
            "shown_titles": list((previous or {}).get("shown_titles") or []),
            "shown_hashes": list((previous or {}).get("shown_hashes") or []),
            "device_counts": dict((previous or {}).get("device_counts") or {}),
            "shot_count": int((previous or {}).get("shot_count") or 0),
            "last_chapter": (previous or {}).get("last_chapter"),
            "text_last_section": bool((previous or {}).get("text_last_section")),
            "colour_votes": list((previous or {}).get("colour_votes") or [0, 0]),
            "composed_count": int((previous or {}).get("composed_count") or 0),
            "composed_pictures": list((previous or {}).get("composed_pictures") or []),
            "board_theme": str((previous or {}).get("board_theme") or ""),
            "film_pictures": list((previous or {}).get("film_pictures") or []),
        }
        subject = dict(brief.get("film_subject") or {})
        # Films started before nicknames were dropped may still list "Uncle Denzel".
        subject["people"] = [
            p for p in subject.get("people") or [] if len(str(p).split()) < 2 or clean_names(p)
        ]
        if not anchors(subject):
            # Productions started before the subject was recorded work it out now.
            subject = film_subject(title, [str(r.get("text") or "") for r in script])
        folder = self.version_folder(pid, index, version)
        await asyncio.to_thread(shutil.rmtree, folder, True)
        failures: list[dict[str, Any]] = []
        if integrity.get("accepted_unverified"):
            failures.append(
                {
                    "code": "script_not_verified", "severity": "warn", "area": "story",
                    "message": "This script was produced although its research check did not "
                    f"pass ({integrity.get('reason') or integrity.get('status')}). Names, "
                    "dates and amounts in the narration may not be supported.",
                    "fix": "Check the narration of this section against the dossier before "
                    "approving it.",
                }
            )  # fmt: skip
        start, end = start_frame / fps, end_frame / fps

        # ---- researching: the narration decides what this window contains
        report("researching", 0.02)
        track = NarrationTrack(self.folder(pid) / "narration", self.speak, align=self.align)
        bites: dict[int, dict[str, Any]] = {}
        if not has_later:
            bites, bite_failures = await self._bites_for(pid, fps)
            failures += bite_failures
            timeline = retime_for_bites(timeline, bites, movable_from=start)
        try:
            timeline = await track.extend(
                script, timeline, voice, until=end + TAIL_FRAMES / fps + 0.5,
                progress=lambda f: report("researching", 0.05 + 0.85 * f),
                bites=bites,
            )  # fmt: skip
        except StageFailed:
            raise
        except Exception as exc:  # noqa: BLE001
            raise StageFailed(
                "audio_failed", "narration_failed",
                f"The narration could not be generated ({type(exc).__name__}: {exc}).",
            ) from exc  # fmt: skip
        total = total_seconds(timeline, script)
        is_last = False
        if total is not None:
            total_frames = int(-(-total * fps // 1))
            if total_frames <= end_frame + TAIL_FRAMES:
                is_last, end_frame = True, max(total_frames, start_frame + fps * 2)
                end = end_frame / fps
        frames = end_frame - start_frame
        async with self.database.session_factory() as session:
            production = await session.get(SectionProduction, pid)
            section = await session.get(ProductionSection, section_id)
            assert production is not None and section is not None
            production.narration_timeline = timeline
            section.end_frame, section.is_last = end_frame, is_last
            await session.commit()
        check()
        segments = storyboard.window_segments(timeline, script, start, end)
        needs = storyboard.requirements(
            segments, title=title, directives=directives, memory=memory, subject=subject
        )
        report("researching", 1.0)

        # ---- sourcing
        report("sourcing_assets", 0.0)
        sourcing = self.sourcing()
        chosen: dict[int, list[dict[str, Any]]] = {}
        considered: list[dict[str, Any]] = []
        searches: list[dict[str, Any]] = []
        used = set(memory["used_assets"])
        # What the person added goes first, and only with the narration it matches.
        chosen, material_failures = await self._materials_for(pid, needs, fps)
        failures += material_failures
        for found_material in chosen.values():
            considered += found_material
        exclude = prior_assets if directives.get("replace_assets") else set()
        exclude |= {str(x) for x in directives.get("exclude_assets") or []}
        if sourcing is None:
            failures.append(
                {
                    "code": "research_disabled", "severity": "warn", "area": "visual",
                    "message": "Online visual research is switched off in this environment; the "
                    "section uses graphics only.",
                    "fix": "Run in an environment with network access to the archives.",
                }
            )  # fmt: skip
        else:
            try:
                story_pages = await self._story_source_pages(production.script_project_id)
                for number, need in enumerate(needs):
                    if need["sentence"] is None or not need["queries"]:
                        continue
                    need["source_pages"] = story_pages
                    # The year stated so far, else the film's own era (a sentence with no
                    # date in a 2003 story is still in 2003, never an 18th-century portrait).
                    need["period_year"] = sourcing_period(
                        [str(row.get("text") or "") for row in script[: int(need["sentence"]) + 1]]
                    ) or sourcing_period([str(row.get("text") or "") for row in script])
                    need["shown_titles"] = list(memory["shown_titles"])
                    need["shown_hashes"] = list(memory["shown_hashes"])
                    found = await sourcing.find(
                        need=need, policy=policy, folder=self.folder(pid) / "assets",
                        used=used, exclude=exclude,
                    )  # fmt: skip
                    for candidate in found["considered"]:
                        candidate["segment"] = number
                    chosen[number] = chosen.get(number, []) + found["selected"]
                    if need.get("asked") and not found["selected"]:
                        failures.append(
                            {
                                "code": "requested_picture_not_found", "severity": "warn",
                                "area": "visual",
                                "message": "No licensed picture of “"
                                f"{'; '.join(need['asked'])[:120]}” was found in the archives.",
                                "fix": "Add your own picture of it under Your material, or "
                                "reword the request.",
                            }
                        )  # fmt: skip
                    used |= {c["asset_id"] for c in found["selected"]}
                    for c in found["selected"]:
                        if c.get("title_key"):
                            memory["shown_titles"].append(c["title_key"])
                        if c.get("picture_hash"):
                            memory["shown_hashes"].append(c["picture_hash"])
                    considered += found["considered"]
                    searches.append(
                        {
                            "segment": number, "need": need["need"], "searches": found["searches"],
                            "unavailable": found["unavailable"],
                            "selected": [c["asset_id"] for c in found["selected"]],
                        }
                    )  # fmt: skip
                    report("sourcing_assets", (number + 1) / len(needs))
                    check()
            except StageFailed:
                raise
            except Exception as exc:  # noqa: BLE001
                raise StageFailed(
                    "asset_failed", "sourcing_failed",
                    f"Visual research failed ({type(exc).__name__}: {exc}).",
                ) from exc  # fmt: skip
            health = sourcing.health()
            pictures = sum(1 for picks in chosen.values() for c in picks if c.get("selected"))
            if health["mostly_down"]:
                down = ", ".join(f"{k} ({v})" for k, v in health["down"].items())
                if pictures == 0 and not last_attempt:
                    # Rendering now would fill the section with text cards; try again later.
                    raise StageFailed(
                        "asset_failed", "sources_down",
                        f"Most picture sources are not answering ({down}). The section will "
                        "be retried automatically instead of being cut from text cards.",
                    )  # fmt: skip
                failures.append(
                    {
                        "code": "sources_down", "severity": "warn", "area": "visual",
                        "message": f"Most picture sources were not answering ({down}), so "
                        "this section has fewer real pictures than it should.",
                        "fix": "Request a revision later to search again.",
                    }
                )  # fmt: skip
            elif health.get("general_down"):
                names = ", ".join(f"{k} ({v})" for k, v in health["general_down"].items())
                failures.append(
                    {
                        "code": "photo_sources_down", "severity": "warn", "area": "visual",
                        "message": "The general photograph libraries did not answer "
                        f"({names}); only museum and government archives were searched.",
                        "fix": "Set OPENVERSE_CLIENT_ID / OPENVERSE_CLIENT_SECRET and "
                        "SMITHSONIAN_API_KEY on the api service so these libraries stop "
                        "rate-limiting the shared address, then request a revision.",
                    }
                )  # fmt: skip
        # A sentence with no picture of its own comes back to one the film has shown.
        considered += storyboard.reuse_film_pictures(
            needs, chosen, memory["film_pictures"], exclude
        )
        report("sourcing_assets", 1.0)

        # ---- generated assets: 3D where the storyboard asked for it
        report("generating_assets", 0.0)
        for number, need in enumerate(needs):
            wanted = need.get("three_d")
            if not wanted:
                continue
            real = [c for c in chosen.get(number, []) if c.get("selected")]
            if real and wanted["template"] != "globe" and not wanted.get("forced"):
                # Real pictures of the subject beat an illustration of it.
                need["three_d_skipped"] = (
                    f"{len(real)} verified picture(s) or clip(s) of the subject were found, so "
                    "the 3D illustration was not needed."
                )
                need["three_d"] = None
                continue
            target = folder / f"3d-{number + 1:02d}-{wanted['template']}.mp4"
            try:
                record = await asyncio.to_thread(
                    blender3d.render_shot,
                    template=wanted["template"],
                    output=target,
                    seconds=min(float(need["seconds"]), 6.0),
                    width=origins.WIDTH,
                    height=origins.HEIGHT,
                    fps=fps,
                    params={"places": need["places"]},
                    accent=film_accent,
                    seed=index * 31 + number,
                    samples=self.settings.sections_blender_samples,
                    scale=self.settings.sections_blender_scale,
                    step=self.settings.sections_blender_frame_step,
                )
            except blender3d.BlenderUnavailable:
                failures.append(
                    {
                        "code": "blender_missing", "severity": "warn", "area": "visual",
                        "message": f"A 3D {wanted['template']} shot was planned for “"
                        f"{need['need'][:90]}” but Blender is not installed on this worker. "
                        "The shot was produced as 2D instead.",
                        "fix": "Deploy the API image that includes Blender (see the Dockerfile), "
                        "then request a revision of this section.",
                    }
                )  # fmt: skip
                continue
            except (blender3d.BlenderFailed, ValueError, OSError) as exc:
                failures.append(
                    {
                        "code": "blender_failed", "severity": "warn", "area": "visual",
                        "message": f"The 3D {wanted['template']} render failed: {str(exc)[:240]}. "
                        "The shot was produced as 2D instead.",
                        "fix": "Request a revision to try again, or ask for “no 3D”.",
                    }
                )  # fmt: skip
                continue
            digest = await asyncio.to_thread(_sha256, target)
            asset = {
                "segment": number,
                "media_kind": "video",
                "asset_type": "3d_generated",
                "asset_id": f"blender:{digest[:16]}",
                "provider": "blender",
                "external_id": digest[:16],
                "title": f"3D {wanted['template'].replace('_', ' ')}",
                "creator": "NEURO DOCUMENTARY AI",
                "source_url": "",
                "file_url": "",
                "licence_name": "Original render made by this application",
                "licence_url": "",
                "attribution": "",
                "rights_status": "owned",
                "commercial_use": "allowed",
                "verification_status": "generated_illustration_not_evidence",
                "verification_notes": "A procedural illustration. It depicts no real person, "
                "place or event and is not evidence.",
                "relevance": {"method": "storyboard_rule", "reason": wanted["reason"]},
                "path": str(target),
                "sha256": digest,
                "content_type": "video/mp4",
                "width": origins.WIDTH,
                "height": origins.HEIGHT,
                "duration_seconds": record["frames"] / fps,
                "downloaded_at": utc_now().isoformat(),
                "selected": True,
                "rejected_reason": "",
                "query": "",
                "label": "",
                "credit": "",
                "render": record,
                "metadata": {},
                "record": "",
            }
            for other in chosen.get(number, []):
                if other["media_kind"] == "video":
                    other["selected"] = False
                    other["rejected_reason"] = "A 3D shot was rendered for this sentence instead."
            chosen[number] = [asset] + [
                c for c in chosen.get(number, []) if c["media_kind"] == "image"
            ]
            considered.append(asset)
            memory["last_3d_template"] = wanted["template"]
            report("generating_assets", 0.7)
            check()
        # ---- motion graphics: sentences a graphic explains (a quote, a sum, a date, a
        # document, a run of years, a web of names) are drawn in the browser renderer, by
        # the director model when one is configured, otherwise as a house scene.
        made_scenes = 0
        scene_provider = None
        if self.settings.browser_scenes_enabled and self.settings.browser_scenes_per_section:
            picked = creative_director.choose(self.settings)
            scene_provider = picked[1] if picked else None
            if picked and picked[0] == "ollama" and not self.settings.local_model_writes_scenes:
                scene_provider = None  # the house scenes; a CPU model is too slow for shots
        last_scene_kind = str(memory.get("last_scene_kind") or "")
        for number, need in enumerate(needs):
            if not self.settings.browser_scenes_enabled:
                break
            if made_scenes >= self.settings.browser_scenes_per_section:
                break
            if need.get("three_d") or any(
                c.get("selected") and c["media_kind"] == "video" for c in chosen.get(number, [])
            ):
                continue
            spoken = origins._sentences(str(segments[number]["text"] or ""))
            total_words = max(1, sum(len(s.split()) for s in spoken))
            names = list((need.get("entities") or {}).get("people_or_organisations") or [])
            choice, at = None, 0
            # “It was not a plan. It was a dare.” is one correction told in two sentences.
            # It is drawn where the take-back is said, not at the start of the segment.
            taken, joined = None, ""
            for start_at in range(len(spoken) - 1, -1, -1):
                pair = " ".join(spoken[start_at : start_at + 2])
                found = house_scenes.split_struck(pair) if len(spoken) > 1 else None
                if found:
                    taken, joined, at = found, pair, start_at
                    break
            if taken and last_scene_kind != "struck":
                choice, sentence = ("struck", {"text": joined, **taken}), joined
            else:
                for at, sentence in enumerate(spoken):  # noqa: B007
                    choice = browser_shots.wants(
                        sentence, names=[n for n in names if n in sentence],
                        subject=title, avoid=last_scene_kind,
                    )  # fmt: skip
                    if choice:
                        break
                if not choice:
                    continue
                sentence = spoken[at]
            if choice[0] == "network" and any(
                c.get("selected") and c["media_kind"] == "image" for c in chosen.get(number, [])
            ):
                continue  # their pictures beat boxes with their names in
            seconds = float(need["seconds"]) * len(sentence.split()) / total_words
            if seconds < 3.0:
                continue
            target = folder / f"scene-{number + 1:02d}-{choice[0]}.mp4"
            # Asked to replace the pictures, the graphic is redrawn with the next camera.
            shot_number = int(memory.get("scene_count") or 0) + 1
            shot_number += int(bool(directives.get("replace_assets")))
            try:
                record = await browser_shots.make(
                    text=sentence, planned=choice,
                    label=str(segments[number]["chapter"] or title)[:40],
                    number=shot_number, seconds=min(seconds, 12.0), accent=film_accent,
                    folder=folder / f"scene-{number + 1:02d}", output=target, fps=fps,
                    provider=scene_provider, rounds=self.settings.authored_scene_rounds,
                    context=title,
                )  # fmt: skip
            except browser_shots.browser.BrowserUnavailable:
                failures.append(
                    {
                        "code": "browser_missing", "severity": "warn", "area": "visual",
                        "message": "Motion-graphic shots were planned for this section but "
                        "Chromium is not installed on this worker, so the older graphics "
                        "were used.",
                        "fix": "Deploy the API image that includes Chromium (see the "
                        "Dockerfile), then request a revision of this section.",
                    }
                )  # fmt: skip
                break
            except Exception as exc:  # noqa: BLE001 - the older graphic stands
                failures.append(
                    {
                        "code": "browser_scene_failed", "severity": "warn", "area": "visual",
                        "message": f"A {choice[0]} motion graphic failed to render "
                        f"({type(exc).__name__}: {str(exc)[:200]}); the older graphic was used.",
                        "fix": "Request a revision to try again.",
                    }
                )  # fmt: skip
                continue
            if not record:
                continue
            digest = await asyncio.to_thread(_sha256, target)
            asset = {
                "segment": number, "sentence_in_segment": at,
                "media_kind": "video", "asset_type": "2d_generated",
                "asset_id": f"scene:{digest[:16]}", "provider": "browser_scene",
                "external_id": digest[:16],
                "title": f"Motion graphic: {record['kind']}",
                "creator": "NEURO DOCUMENTARY AI",
                "source_url": "", "file_url": "",
                "licence_name": "Original graphic made by this application",
                "licence_url": "", "attribution": "",
                "rights_status": "owned", "commercial_use": "allowed",
                "verification_status": "generated_illustration_not_evidence",
                "verification_notes": "A motion graphic that sets the narration's own words "
                "and figures. It depicts no real person, place or document.",
                "relevance": {"method": "sentence_content", "reason": f"{record['kind']} in "
                              f"the sentence; written by {record['written_by']}"},
                "path": str(target), "sha256": digest, "content_type": "video/mp4",
                "width": record["width"], "height": record["height"],
                "duration_seconds": record["frames"] / fps,
                "downloaded_at": utc_now().isoformat(),
                "selected": True, "rejected_reason": "", "query": "", "label": "",
                "credit": "", "render": record, "metadata": {}, "record": "",
            }  # fmt: skip
            chosen[number] = [asset] + list(chosen.get(number, []))
            considered.append(asset)
            made_scenes += 1
            last_scene_kind = record["kind"]
            memory["last_scene_kind"] = last_scene_kind
            memory["scene_count"] = shot_number
            report("generating_assets", 0.9)
            check()
        if scene_provider is not None:
            await scene_provider.close()
        look = replace(look, palette=_palette(chosen, memory))
        # With Claude or a paid Gemini configured, a director model plans this section's
        # camera, cuts and music over the rules plan; without one this is a no-op.
        director_plan = await creative_director.direct_section(
            self.settings, title=title,
            sentences=[str(s["text"]) for s in segments],
            chapters=[str(s["chapter"]) for s in segments],
            reference=json.dumps({
                "still_share": look.static_share, "max_zoom": look.max_zoom,
                "transitions": look.transitions, "house_style": look.is_house,
            }, default=str),
        )  # fmt: skip
        directives = creative_director.with_music(directives, director_plan)
        board = storyboard.build(
            segments=segments, needs=needs, assets=chosen, section_index=index,
            start_frame=start_frame, frames=frames, fps=fps, title=title, look=look,
            brief=brief, memory=memory, directives=directives, voice=voice, previous=previous,
            director_plan=director_plan,
        )  # fmt: skip
        if director_plan:
            board["director_model"] = {
                k: director_plan[k] for k in ("provider", "model", "music")
            }
        board_theme = ""
        if (
            self.settings.browser_film_look
            and self.settings.browser_board
            and browser_shots.available()
        ):
            # The story board: consecutive drawn beats share one travelling camera, and
            # its moves are planned now so the sound design hears every flight and reveal.
            # The film's world was chosen from the whole script when the production
            # started. A film started before that takes it from the whole script now,
            # never from one section's words (sections of one film must share a world).
            board_theme = (
                str(brief.get("world") or "")
                or str(memory.get("board_theme") or "")
                or browser_board.theme_for(
                    " ".join([title, *(str(row.get("text") or "") for row in script)])
                )
            )
            memory["board_theme"] = board_theme
            try:
                browser_film.plan_board(
                    [shot["beat"] for shot in board["shots"]], theme=board_theme,
                    accent=film_accent, label=title[:40],
                    labels=[str((shot.get("script_context") or {}).get("chapter") or "")[:40]
                            for shot in board["shots"]],
                )  # fmt: skip
                for shot in board["shots"]:
                    shot["sound_effects"] = origins.beat_events(shot["beat"])
                    shot["transition_in"] = shot["beat"].get("transition", "cut")
            except Exception as exc:  # noqa: BLE001 - the planned cut and its sound stand
                logger.warning("board_plan_failed", extra={"error": type(exc).__name__})
                board_theme = ""
        shown_ids = {a["asset_id"] for shot in board["shots"] for a in shot["assets"]}
        for candidate in considered:
            if candidate.get("selected") and candidate["asset_id"] not in shown_ids:
                candidate["selected"] = False
                candidate["rejected_reason"] = "Downloaded, but the cut had no room to show it."
        memory["used_assets"] = sorted(set(memory["used_assets"]) | shown_ids)
        memory["film_pictures"] = storyboard.remember_film_pictures(
            memory["film_pictures"], chosen, shown_ids
        )
        report("generating_assets", 1.0)

        # ---- narration stem
        report("generating_narration", 0.2)
        try:
            narration = await asyncio.to_thread(track.stem, timeline, start, end)
        except Exception as exc:  # noqa: BLE001
            raise StageFailed(
                "audio_failed", "narration_stem_failed",
                f"The narration could not be cut to the section ({type(exc).__name__}).",
            ) from exc  # fmt: skip
        try:
            clip_sound = await asyncio.to_thread(track.bite_stem, timeline, start, end)
        except Exception as exc:  # noqa: BLE001
            raise StageFailed(
                "audio_failed", "clip_sound_failed",
                f"A clip's own sound could not be laid in ({type(exc).__name__}).",
            ) from exc  # fmt: skip
        # The music steps back under anyone who is heard: the narrator or a real clip.
        speech_abs = [(a, b) for a, b in heard_spans(timeline) if b > start - 2 and a < end + 2]
        speech_rel = [(max(s - start, 0.0), min(e - start, end - start)) for s, e in speech_abs]
        report("generating_narration", 1.0)
        check()

        # ---- audio design
        report("designing_audio", 0.1)
        try:
            spans = sound.cue_spans(plan, timeline)
            library, music_sources = await self._music_library(pid, spans)
            music, cue_sheet = await asyncio.to_thread(
                lambda: sound.music_stem(
                    spans, speech_abs, start, end, directives=directives,
                    film_end=total if is_last else None, library=library,
                    sources=music_sources,
                )
            )  # fmt: skip
            events = [
                {"t": round(shot["start_seconds"] + e["t"], 3), "sfx": e["sfx"],
                 **({"flight": True} if e.get("flight") else {})}
                for shot in board["shots"]
                for e in shot["sound_effects"]
            ]
            placed, dropped = sound.select_events(events, board["shots"], directives)
            tail_in = None
            tail_key = (previous or {}).get("sfx_tail")
            if tail_key and self.path(tail_key).is_file():
                tail_in, _ = read_wav(self.path(tail_key))
            effects, tail = await asyncio.to_thread(
                sound.sfx_stem, placed, frames / fps, index * 7 + 3, tail_in
            )
            ambience, ambience_sheet = await asyncio.to_thread(
                sound.ambience_stem, board["shots"], frames / fps, index
            )
            length = int(round(frames / fps * RATE))
            stems = {
                "narration": _fit(narration, length),
                "clip_sound": _fit(clip_sound, length),
                "music": _fit(music, length),
                "sfx": _fit(effects, length),
                "ambience": _fit(ambience, length),
            }
            report("designing_audio", 1.0)
            report("composing", 0.2)
            mixed = sound.mix(stems)
            stem_names = await asyncio.to_thread(sound.write_stems, folder, stems, mixed)
            await asyncio.to_thread(write_wav, tail, folder / "sfx-tail.wav")
            levels = sound.levels(stems, speech_rel)
        except StageFailed:
            raise
        except Exception as exc:  # noqa: BLE001
            raise StageFailed(
                "audio_failed", "audio_design_failed",
                f"The section's sound could not be built ({type(exc).__name__}: {exc}).",
            ) from exc  # fmt: skip
        report("composing", 1.0)
        check()

        # ---- picture
        report("rendering_preview", 0.02)
        previous_frame = None
        if previous and previous.get("final_frames"):
            candidate_frame = self.path(previous["final_frames"][-1])
            previous_frame = str(candidate_frame) if candidate_frame.is_file() else None
        shots_to_draw = board["shots"]
        if self.settings.browser_film_look and browser_shots.available():
            # The film look: type, figures, dates, documents and pictures are drawn as
            # browser motion graphics and played ungraded; the board keeps its plan.
            shots_to_draw = [{**shot, "beat": dict(shot["beat"])} for shot in board["shots"]]
            try:
                drawn = await asyncio.to_thread(
                    browser_film.restyle_sync,
                    [shot["beat"] for shot in shots_to_draw], folder=folder / "film",
                    label=title[:40], accent=film_accent, fps=fps, cancel=cancel,
                    start_number=int(memory.get("film_shot_count") or 0),
                    labels=[str((shot.get("script_context") or {}).get("chapter") or "")[:40]
                            for shot in shots_to_draw],
                    theme=board_theme or None,
                )  # fmt: skip
            except Exception as exc:  # noqa: BLE001 - the Origins drawing stands
                logger.warning("film_look_failed %s: %s", type(exc).__name__, str(exc)[:300])
                shots_to_draw = board["shots"]
                drawn = {"drawn": [], "failed": ["all"]}
            memory["film_shot_count"] = int(memory.get("film_shot_count") or 0) + len(
                shots_to_draw
            )
            board["film_look"] = {
                "engine": "browser", "drawn": len(drawn["drawn"]),
                "kinds": sorted(set(drawn["drawn"])), "failed": len(drawn["failed"]),
                "board": board_theme or None,
            }  # fmt: skip
        if cancel.is_set():
            raise StageFailed("cancelled", "cancelled", "Cancelled.", False)
        try:
            rendered = await asyncio.to_thread(
                render.render_picture,
                shots=shots_to_draw, folder=folder, frames=frames, fps=fps,
                tag=title[:60],
                look=look.to_dict() if not look.is_house or look.palette != "auto" else None,
                brief=brief,
                previous_frame=previous_frame, captions=bool(brief.get("captions", True)),
                caption_style={**((profile or {}).get("captions") or {}),
                               "accent": film_accent},
                cancel=cancel,
            )  # fmt: skip
            report("rendering_preview", 0.85)
            preview = await asyncio.to_thread(
                render.mux, folder / "picture.mp4", folder / "mix.wav", folder / "preview.mp4"
            )
            finals = await asyncio.to_thread(
                render.last_frames, folder / "picture.mp4", folder / "frames", frames
            )
        except RuntimeError as exc:
            if cancel.is_set():
                raise StageFailed("cancelled", "cancelled", "Cancelled.", False) from exc
            raise StageFailed("render_failed", "render_failed", str(exc)[:600]) from exc
        report("rendering_preview", 1.0)

        # ---- checks, continuity, save
        report("automated_quality_check", 0.1)
        opening = continuity.opening_check(previous, board)
        opening["repeated_assets"] = [
            a for a in opening.get("repeated_assets", []) if not a.startswith("blender:")
        ]
        audio_cues = {
            "music": cue_sheet,
            "sfx": placed,
            "sfx_not_placed": dropped,
            "ambience": ambience_sheet,
            "narration": {
                "voice": voice,
                "sentences": [
                    {"index": e["index"], "start": round(e["start"] - start, 3),
                     "end": round(e["end"] - start, 3), "word_timing": e.get("word_timing")}
                    for e in timeline
                    if e["end"] > start and e["start"] < end
                ],
            },
            "levels": levels,
            "mix": {
                "music_bed_gain": sound.sfx.BED_GAIN,
                "duck_to": sound.sfx.BED_DUCKED,
                "limiter": "sample-wise soft limiter, ceiling -1 dBFS",
                "stems": ["narration", "clip_sound", "music", "sfx", "ambience"],
            },
        }  # fmt: skip
        targets = {
            "lufs": float(self.settings.audio_default_loudness_lufs),
            "true_peak": float(self.settings.audio_default_true_peak_dbtp),
        }
        report_card = await asyncio.to_thread(
            lambda: quality.check_section(
                picture=folder / "picture.mp4", mix=folder / "mix.wav", storyboard=board,
                assets=considered, audio=audio_cues, profile=profile, opening=opening,
                failures=failures, directives=directives, targets=targets,
            )
        )  # fmt: skip
        tail_entry = next((e for e in reversed(timeline) if e["start"] < end), None)
        for candidate in considered:
            if candidate.get("path"):
                candidate["storage_key"] = self.key(candidate["path"])
        snapshot = continuity.snapshot(
            section_index=index, version=version, storyboard=board,
            frames=[self.key(f) for f in finals], music=cue_sheet,
            sfx_tail_key=self.key(folder / "sfx-tail.wav"), memory=memory,
            look=look.to_dict(), timeline_tail=tail_entry, end_seconds=end, assets=considered,
        )  # fmt: skip
        snapshot["colour_palette"] = continuity.palette(finals[-1]) if finals else []
        snapshot["lighting"]["final_frame_brightness"] = (
            continuity.brightness(finals[-1]) if finals else None
        )
        saved_assets = [
            {k: v for k, v in c.items() if k not in {"path", "record", "metadata"}}
            for c in considered
        ]
        board["research"] = searches
        board["directives"] = directives
        board["captions"] = rendered["captions"]
        async with self.database.session_factory() as session:
            section = await session.get(ProductionSection, section_id)
            assert section is not None
            if section.locked_by is None or section.status not in WORKING:
                return  # the lease was lost or the section was cancelled: discard this run
            session.add(
                SectionVersion(
                    section_id=section.id,
                    version=version,
                    status="awaiting_human_review",
                    instructions=instructions,
                    storyboard=_plain(board),
                    assets=_plain(saved_assets),
                    audio_cues=_plain(audio_cues),
                    quality=_plain(report_card),
                    continuity=_plain(snapshot),
                    continuity_in=_plain(previous or {}),
                    renderer=_plain(
                        rendered["renderer"]
                        | {"blender": blender3d.version(), "section_frames": frames}
                    ),
                    preview_key=self.key(preview),
                    stems={k: self.key(folder / v) for k, v in stem_names.items()}
                    | {"picture": self.key(folder / "picture.mp4")},
                )
            )
            await session.execute(
                delete(MediaAssetRecord).where(
                    MediaAssetRecord.production_id == pid, MediaAssetRecord.section_index == index
                )
            )
            for c in considered:
                session.add(
                    MediaAssetRecord(
                        production_id=pid,
                        section_index=index,
                        shot_id=next(
                            (s["shot_id"] for s in board["shots"]
                             if any(a["asset_id"] == c["asset_id"] for a in s["assets"])),
                            None,
                        ),
                        asset_type=c.get("asset_type", "other"),
                        media_kind=c["media_kind"],
                        provider=c["provider"][:80],
                        title=(c.get("title") or "")[:500],
                        creator=(c.get("creator") or "")[:300],
                        source_url=(c.get("source_url") or "")[:1000],
                        file_url=(c.get("file_url") or "")[:1500],
                        licence_name=(c.get("licence_name") or "")[:160],
                        licence_url=(c.get("licence_url") or "")[:500],
                        attribution=c.get("attribution") or "",
                        commercial_use=c.get("commercial_use", "unknown"),
                        rights_status=c.get("rights_status", "unknown")[:40],
                        verification_status=c.get("verification_status", "unverified")[:40],
                        verification_notes=c.get("verification_notes") or "",
                        relevance=_plain(c.get("relevance") or {}),
                        storage_key=c.get("storage_key"),
                        sha256=c.get("sha256"),
                        content_type=c.get("content_type") or "",
                        width=c.get("width"),
                        height=c.get("height"),
                        duration_seconds=c.get("duration_seconds"),
                        selected=bool(c.get("selected")),
                        rejected_reason=(c.get("rejected_reason") or "")[:300],
                        query=(c.get("query") or "")[:300],
                        downloaded_at=(
                            datetime.fromisoformat(c["downloaded_at"])
                            if c.get("downloaded_at")
                            else None
                        ),
                    )
                )  # fmt: skip
            section.status, section.stage = "awaiting_human_review", "Ready for review"
            section.progress, section.current_version = 1.0, version
            section.pending_instructions = ""
            section.locked_by, section.lease_until = None, None
            section.updated_at = utc_now()
            await self._event(
                session, pid, section, "rendered",
                f"Version {version}: {report_card['fail_count']} failing checks, "
                f"{report_card['warn_count']} warnings.",
                version, "system",
            )  # fmt: skip
            await session.commit()

    # ------------------------------------------------------------ final assembly

    async def claim_assembly(self) -> uuid.UUID | None:
        now = utc_now()
        async with self.database.session_factory() as session:
            rows = (
                await session.scalars(
                    select(SectionProduction).where(
                        or_(
                            SectionProduction.status == "assembling",
                            and_(
                                SectionProduction.status == "assembling_running",
                                SectionProduction.updated_at < now - timedelta(minutes=30),
                            ),
                        )
                    )
                )
            ).all()
            for row in rows:
                result = await session.execute(
                    update(SectionProduction)
                    .where(SectionProduction.id == row.id, SectionProduction.status == row.status)
                    .values(status="assembling_running", updated_at=now)
                )
                await session.commit()
                if result.rowcount:  # type: ignore[attr-defined]
                    return row.id
        return None

    async def assemble(self, production_id: uuid.UUID) -> None:
        """Join the approved sections, master the audio once, check the whole film."""
        production_id = _uid(production_id)
        async with self.database.session_factory() as session:
            production = await session.get(SectionProduction, production_id)
            assert production is not None
            sections = list(
                (
                    await session.scalars(
                        select(ProductionSection)
                        .where(ProductionSection.production_id == production_id)
                        .order_by(ProductionSection.index)
                    )
                ).all()
            )
            rows = []
            for section in sections:
                version = (
                    await session.scalars(
                        select(SectionVersion).where(
                            SectionVersion.section_id == section.id,
                            SectionVersion.version == section.approved_version,
                        )
                    )
                ).first()
                rows.append((section, version))
            assets = (
                await session.scalars(
                    select(MediaAssetRecord).where(
                        MediaAssetRecord.production_id == production_id,
                        MediaAssetRecord.selected.is_(True),
                    )
                )
            ).all()
            fps = production.fps
            asset_rows = [
                {"title": a.title, "verification_status": a.verification_status} for a in assets
            ]
        try:
            if any(not s.locked or v is None for s, v in rows) or not rows[-1][0].is_last:
                raise RuntimeError("Not every section is approved.")
            out = self.folder(production_id) / "final"
            await asyncio.to_thread(shutil.rmtree, out, True)
            out.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
            stems: dict[str, str] = {}
            for name in ("narration", "music", "sfx", "ambience", "mix"):
                files = [self.path(v.stems[name]) for _, v in rows]
                await asyncio.to_thread(_concat_wav, files, out / f"{name}.wav")
                stems[name] = self.key(out / f"{name}.wav")
            targets = {
                "lufs": float(self.settings.audio_default_loudness_lufs),
                "true_peak": float(self.settings.audio_default_true_peak_dbtp),
            }
            mastering = await asyncio.to_thread(
                render.master_audio, out / "mix.wav", out / "master.wav",
                targets["lufs"], targets["true_peak"],
            )  # fmt: skip
            final = await asyncio.to_thread(
                render.concat, [self.path(v.stems["picture"]) for _, v in rows],
                out / "master.wav", out / "documentary.mp4", out,
            )  # fmt: skip
            expected = sum(s.end_frame - s.start_frame for s, _ in rows)
            card = await asyncio.to_thread(
                lambda: quality.check_final(
                    final=final, expected_frames=expected, fps=fps,
                    sections=[
                        {
                            "section": s.index + 1,
                            "continuity_stale": s.continuity_stale,
                            "quality_passed": v.quality.get("passed", True),
                            "kinds": v.storyboard.get("kinds", {}),
                            "shots": [
                                {"kind": shot["kind"], "frames": int(shot["frames"])}
                                for shot in v.storyboard.get("shots", [])
                            ],
                        }
                        for s, v in rows
                    ],
                    targets=targets, assets=asset_rows,
                )
            )  # fmt: skip
            card["mastering"] = mastering
            card["stems"] = stems
        except Exception as exc:  # noqa: BLE001
            logger.exception("section_final_assembly_failed")
            async with self.database.session_factory() as session:
                production = await session.get(SectionProduction, production_id)
                assert production is not None
                production.status = "assembly_failed"
                production.error_message = f"{type(exc).__name__}: {exc}"[:500]
                await session.commit()
            return
        async with self.database.session_factory() as session:
            production = await session.get(SectionProduction, production_id)
            assert production is not None
            if production.status != "assembling_running":
                return  # a section was reopened while assembling
            production.final_key = self.key(final)
            production.final_report = _plain(card)
            production.status = "awaiting_final_approval"
            production.updated_at = utc_now()
            await self._event(session, production_id, None, "final_assembled", actor="system")
            await session.commit()
        await self.build_package(production_id)
        await self.artifacts(production_id)

    async def reassemble(self, production_id: uuid.UUID) -> dict[str, Any]:
        production_id = _uid(production_id)
        async with self.database.session_factory() as session:
            row = await session.get(SectionProduction, production_id)
            if row is None:
                raise SectionError("That production does not exist.", 404)
            if row.status not in {"assembly_failed", "awaiting_final_approval"}:
                raise SectionError("The film can be assembled once every section is approved.")
            row.status, row.error_message = "assembling", None
            await session.commit()
        return await self.get_production(production_id)

    # ------------------------------------------------------------------ records

    async def assets(
        self, production_id: uuid.UUID, selected_only: bool = False
    ) -> list[dict[str, Any]]:
        production_id = _uid(production_id)
        async with self.database.session_factory() as session:
            query = select(MediaAssetRecord).where(MediaAssetRecord.production_id == production_id)
            if selected_only:
                query = query.where(MediaAssetRecord.selected.is_(True))
            rows = (
                await session.scalars(
                    query.order_by(MediaAssetRecord.section_index, MediaAssetRecord.created_at)
                )
            ).all()
            return [
                {
                    "asset_id": str(a.id),
                    "project_id": str(a.production_id),
                    "section": (a.section_index or 0) + 1,
                    "shot_id": a.shot_id,
                    "asset_type": a.asset_type,
                    "media_kind": a.media_kind,
                    "provider": a.provider,
                    "title": a.title,
                    "author": a.creator,
                    "source_url": a.source_url,
                    "file_url": a.file_url,
                    "licence_name": a.licence_name,
                    "licence_url": a.licence_url,
                    "attribution": a.attribution,
                    "commercial_use": a.commercial_use,
                    "rights_status": a.rights_status,
                    "verification_status": a.verification_status,
                    "verification_notes": a.verification_notes,
                    "relevance": a.relevance,
                    "downloaded_at": _iso(a.downloaded_at),
                    "sha256": a.sha256,
                    "width": a.width,
                    "height": a.height,
                    "duration_seconds": a.duration_seconds,
                    "content_type": a.content_type,
                    "storage_key": a.storage_key,
                    "selected": a.selected,
                    "rejected_reason": a.rejected_reason,
                    "query": a.query,
                }
                for a in rows
            ]

    async def artifacts(self, production_id: uuid.UUID) -> dict[str, Any]:
        """Write the production's records as files and return them."""
        production_id = _uid(production_id)
        async with self.database.session_factory() as session:
            production = await session.get(SectionProduction, production_id)
            if production is None:
                raise SectionError("That production does not exist.", 404)
            sections = (
                await session.scalars(
                    select(ProductionSection)
                    .where(ProductionSection.production_id == production_id)
                    .order_by(ProductionSection.index)
                )
            ).all()
            versions = []
            for section in sections:
                number = section.approved_version or section.current_version
                version = (
                    await session.scalars(
                        select(SectionVersion).where(
                            SectionVersion.section_id == section.id,
                            SectionVersion.version == number,
                        )
                    )
                ).first()
                if version is not None:
                    versions.append((section, version))
        head = lambda s, v: {  # noqa: E731
            "section": s.index + 1, "version": v.version, "status": s.status,
            "start_frame": s.start_frame, "end_frame": s.end_frame,
        }  # fmt: skip
        files: dict[str, Any] = {
            "section_storyboards.json": [
                head(s, v) | {"storyboard": v.storyboard} for s, v in versions
            ],
            "section_assets.json": [head(s, v) | {"assets": v.assets} for s, v in versions],
            "section_audio_cues.json": [head(s, v) | {"audio": v.audio_cues} for s, v in versions],
            "section_continuity.json": [
                head(s, v) | {"continuity_in": v.continuity_in, "continuity": v.continuity}
                for s, v in versions
            ],
            "section_quality_report.json": [
                head(s, v) | {"quality": v.quality} for s, v in versions
            ],
            "asset_rights_manifest.json": await self.assets(production_id, selected_only=True),
        }
        out = self.folder(production_id) / "exports"

        def write() -> None:
            out.mkdir(parents=True, exist_ok=True)
            for name, content in files.items():
                (out / name).write_text(json.dumps(content, indent=2), encoding="utf-8")

        await asyncio.to_thread(write)
        return {"folder": self.key(out), "files": files}

    async def cleanup(self, production_id: uuid.UUID) -> dict[str, Any]:
        """Delete superseded, unapproved versions' media. Approved versions are never removed."""
        production_id = _uid(production_id)
        async with self.database.session_factory() as session:
            sections = (
                await session.scalars(
                    select(ProductionSection).where(
                        ProductionSection.production_id == production_id
                    )
                )
            ).all()
            keep = {
                (s.index, v) for s in sections for v in (s.approved_version, s.current_version) if v
            }
            indexes = [s.index for s in sections]

        def sweep() -> tuple[int, int]:
            freed = removed = 0
            for index in indexes:
                base = self.folder(production_id) / "sections" / f"{index + 1:03d}"
                for folder in base.glob("v*"):
                    try:
                        number = int(folder.name[1:])
                    except ValueError:
                        continue
                    if (index, number) in keep:
                        continue
                    freed += sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
                    shutil.rmtree(folder, ignore_errors=True)
                    removed += 1
            return freed, removed

        freed, removed = await asyncio.to_thread(sweep)
        return {"versions_removed": removed, "bytes_freed": freed, "approved_versions_kept": True}

    async def diagnostics(self) -> dict[str, Any]:
        now = utc_now()
        narration = await self.voices_with_saved()
        async with self.database.session_factory() as session:
            beats = (
                await session.scalars(
                    select(WorkerHeartbeat).where(WorkerHeartbeat.kind == "sections")
                )
            ).all()
            rows = (await session.scalars(select(ProductionSection))).all()
        alive = [
            b for b in beats
            if (now - (_aware(b.last_seen_at) or now)).total_seconds() < 45
        ]  # fmt: skip
        waiting = [r for r in rows if r.status in CLAIMABLE]
        usage = await asyncio.to_thread(_disk, self.root)
        sourcing = self.sourcing()
        return {
            "worker": {
                "online": bool(alive),
                "workers": [
                    {
                        "worker_id": b.worker_id,
                        "last_seen_at": _iso(b.last_seen_at),
                        "current_job_id": b.current_job_id,
                    }
                    for b in beats
                ],
                "message": (
                    "A worker is running."
                    if alive
                    else "No section worker is running: sections will wait until one starts."
                ),
            },  # fmt: skip
            "queue": {
                "waiting": len(waiting),
                "working": sum(1 for r in rows if r.status in WORKING),
                "awaiting_review": sum(1 for r in rows if r.status == "awaiting_human_review"),
                "failed": sum(1 for r in rows if r.status in FAILED),
                "waiting_for_worker": bool(waiting) and not alive,
            },
            "blender": {
                "installed": blender3d.find_blender() is not None,
                "version": await asyncio.to_thread(blender3d.version),
                "templates": blender3d.TEMPLATES,
            },
            "narration": narration,
            "providers": sourcing.providers() if sourcing else [],
            "storage": usage,
            "stages": [{"status": n, "weight": w, "label": label} for n, w, label in STAGES],
        }


def _palette(chosen: dict[Any, list[dict[str, Any]]], memory: dict[str, Any]) -> str:
    """Colour or black and white for this section, from the film's own pictures so far.

    Votes accumulate across sections (``memory["colour_votes"]`` = [colour, total]) so
    one section of old prints in a colour film does not flip the grade back and forth.
    """
    from PIL import Image

    from app.visual import footage

    votes = list(memory.get("colour_votes") or [0, 0])
    for rows in chosen.values():
        for asset in rows:
            if asset.get("media_kind") != "image" or not asset.get("path"):
                continue
            try:
                with Image.open(asset["path"]) as picture:
                    colour = footage.is_colour(picture)
            except (OSError, ValueError):
                continue
            votes = [votes[0] + int(colour), votes[1] + 1]
    memory["colour_votes"] = votes
    if votes[1] == 0:
        return "auto"
    return "colour" if votes[0] / votes[1] >= 0.5 else "mono"


def _uid(value: Any) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise SectionError("Not a valid id.", 404) from None


def _plain(value: Any) -> Any:
    """JSON-safe copy (tuples, numpy numbers and paths become plain values)."""
    return json.loads(json.dumps(value, default=_default))


def _default(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, set | tuple):
        return list(value)
    return str(value)


def _fit(samples: np.ndarray, length: int) -> np.ndarray:
    out = np.zeros(length, dtype=np.float32)
    out[: min(length, len(samples))] = samples[:length]
    return out


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _disk(root: Path) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(root)
    return {
        "root": str(root),
        "free_bytes": usage.free,
        "total_bytes": usage.total,
        "low_space": usage.free < 1_500_000_000,
    }


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _to_wav(data: bytes) -> bytes:
    done = subprocess.run(  # noqa: S603
        [shutil.which("ffmpeg") or "ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-ac", "1",
         "-ar", str(RATE), "-c:a", "pcm_s16le", "-f", "wav", "pipe:1"],
        input=data, capture_output=True, timeout=120, check=False,
    )  # fmt: skip
    if done.returncode != 0 or not done.stdout:
        raise RuntimeError("The narration audio could not be decoded.")
    return done.stdout


def _check_picture(path: Path) -> None:
    from PIL import Image

    try:
        with Image.open(path) as image:
            image.verify()
    except Exception as exc:  # noqa: BLE001
        raise SectionError("That picture could not be opened.", 415) from exc


def _concat_wav(files: list[Path], output: Path) -> None:
    listing = output.with_suffix(".txt")
    listing.write_text("".join(f"file '{f.resolve()}'\n" for f in files), encoding="utf-8")
    done = subprocess.run(  # noqa: S603
        [shutil.which("ffmpeg") or "ffmpeg", "-y", "-loglevel", "error", "-f", "concat",
         "-safe", "0", "-i", str(listing), "-c:a", "pcm_s16le", str(output)],
        capture_output=True, text=True, timeout=1800, check=False,
    )  # fmt: skip
    listing.unlink(missing_ok=True)
    if done.returncode != 0:
        raise RuntimeError(f"Joining audio failed: {done.stderr[-300:]}")
