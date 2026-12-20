"""Phase 8 workflow: 8-node LangGraph pipeline + Short-Form service.

Nodes (distinct, real work — no decorative agents):

1. ``discovery``            — Opportunity Discovery (scoring/dedup)
2. ``storytelling``         — mini-doc story + >=5 hooks (claim-traceable)
3. ``platforms``            — profile validation + per-platform copy
4. ``vertical``             — layout analysis + adaptation plan
5. ``editorial``            — on-screen opening/ending text, restrained branding
6. ``audio_captions``       — real-timing captions + audio window graph
7. ``rendering``            — real vertical MP4 render (ffprobe-validated)
8. ``quality_integrity``    — five-dimension QA (can REJECT)

Pause/resume/retry/cancel run at node boundaries with per-candidate failure
isolation; render work is enqueued on ``short_render_jobs`` and executed by
the lease-based ``ShortRenderWorkerLoop``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, TypedDict, cast
from uuid import UUID, uuid4

from app.core.config import Settings
from app.models.shorts import (
    ShortCaptionSegment,
    ShortClip,
    ShortClipAsset,
    ShortClipCandidate,
    ShortClipStory,
    ShortDiscoveryRun,
    ShortFormProject,
    ShortPlatformProfile,
    ShortPlatformVariant,
    ShortQaReport,
    ShortQcFinding,
    ShortRenderJob,
    ShortRevision,
    ShortRightsAssessment,
)
from app.models.video import VideoProject, VideoSubtitleTrack, VideoTimelineVersion
from app.shorts.captions import CAPTION_STYLES, CaptionUnit, build_caption_units
from app.shorts.discovery import DiscoveryConfig, ScoringWeights, discover_opportunities
from app.shorts.errors import ShortsWorkflowError
from app.shorts.platforms import (
    PlatformStrategy,
    build_platform_copy,
    validate_clip,
)
from app.shorts.pro_edit import Line, frame_pieces, lines_from_transcript, plan_parts, render_short
from app.shorts.qa import assess
from app.shorts.rendering import RenderOutcome, _write_package, render_vertical
from app.shorts.story import Story, build_story
from app.shorts.transcript import build_transcript
from app.shorts.vertical import AdaptationPlan, classify, select_adaptation
from app.video.processing import FFmpegVideoProcessor
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

NODE_ORDER = (
    "discovery",
    "storytelling",
    "platforms",
    "vertical",
    "editorial",
    "audio_captions",
    "rendering",
    "quality_integrity",
)


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _json(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "hex"):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(v) for v in value]
    return str(value)


class ShortsState(TypedDict, total=False):
    project_id: str
    run_id: str
    actor: str
    mode: str
    chosen_label: str
    candidates: list[str]
    windows: dict[str, list[float]]
    candidate_rows: dict[str, str]
    stories: dict[str, dict[str, Any]]
    strategies: dict[str, dict[str, Any]]
    adaptations: dict[str, dict[str, Any]]
    editorial: dict[str, dict[str, Any]]
    captions: dict[str, list[dict[str, Any]]]
    renders: dict[str, dict[str, Any]]
    qa: dict[str, dict[str, Any]]
    cancelled: bool
    error: str


@dataclass
class GraphContext:
    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings
    processor: FFmpegVideoProcessor
    actor: str = "system"
    mode: str = "clip"
    progress: Any = None
    cancellation_event: Any = None
    source_override: Any = None  # Path for tests (completed documentary output)


# --------------------------------------------------------------- service


class ShortsService:
    """Persistence + orchestration helpers for the short-form department."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        processor: FFmpegVideoProcessor,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.processor = processor

    # ------------------------------------------------------------- projects

    async def create_project(
        self,
        session: AsyncSession,
        *,
        video_project_id: UUID,
        title: str,
        target_platforms: list[str],
        actor: str,
        duration_band: tuple[float, float] = (15.0, 60.0),
        scoring_weights: dict[str, float] | None = None,
        candidate_count: int | None = None,
        caption_style: str = "auto",
    ) -> ShortFormProject:
        source = await session.scalar(
            select(VideoProject).where(VideoProject.id == video_project_id)
        )
        if source is None:
            raise ShortsWorkflowError(
                "Source documentary not found.", status_code=404, code="not_found"
            )
        project = ShortFormProject(
            id=uuid4(),
            video_project_id=video_project_id,
            title=title or f"Shorts — {source.title}",
            status="discovering",
            config={
                "target_platforms": target_platforms or ["youtube_shorts"],
                "duration_band_seconds": list(duration_band),
                "scoring_weights": scoring_weights or self.settings.shorts_opportunity_weights,
                "candidate_count": int(candidate_count or self.settings.shorts_max_candidates),
                "caption_style": caption_style if caption_style in CAPTION_STYLES else "auto",
            },
            created_by=actor,
        )
        session.add(project)
        await session.flush()
        return project

    async def readiness(
        self, session: AsyncSession, project: ShortFormProject
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        source = await session.scalar(
            select(VideoProject).where(VideoProject.id == project.video_project_id)
        )
        items.append(
            {
                "id": "source_documentary",
                "label": "Finished video",
                "status": "ready" if source is not None else "missing",
                "detail": source.status if source else "video project not found",
                "blocking": source is None,
            }
        )
        timeline = await session.scalar(
            select(VideoTimelineVersion)
            .where(
                VideoTimelineVersion.video_project_id == project.video_project_id,
                VideoTimelineVersion.status.in_(["approved", "validated"]),
            )
            .limit(1)
        )
        items.append(
            {
                "id": "approved_timeline",
                "label": "Approved timeline version",
                "status": "ready" if timeline is not None else "missing",
                "detail": f"revision {timeline.version_number}"
                if timeline
                else "no approved version",
                "blocking": timeline is None,
            }
        )
        tracks = (
            await session.scalars(
                select(VideoSubtitleTrack)
                .join(
                    VideoTimelineVersion,
                    VideoSubtitleTrack.timeline_version_id == VideoTimelineVersion.id,
                )
                .where(VideoTimelineVersion.video_project_id == project.video_project_id)
            )
        ).all()
        segments_ready = bool(tracks)
        items.append(
            {
                "id": "subtitles",
                "label": "Real subtitle segments",
                "status": "ready" if segments_ready else "missing",
                "detail": f"{len(tracks)} track(s)",
                "blocking": not segments_ready,
            }
        )
        profiles = (
            await session.scalars(
                select(ShortPlatformProfile).where(ShortPlatformProfile.is_builtin)
            )
        ).all()
        wanted = set((project.config or {}).get("target_platforms") or ["youtube_shorts"])
        have = {p.platform_key for p in profiles}
        missing_profiles = sorted(wanted - have)
        items.append(
            {
                "id": "platform_profiles",
                "label": "Platform profiles",
                "status": "ready" if not missing_profiles else "missing",
                "detail": ", ".join(sorted(have)) or "none seeded",
                "blocking": bool(missing_profiles),
            }
        )
        return items

    async def _reset_artifacts(self, session: AsyncSession, project_id: UUID) -> None:
        """Remove prior-run artifacts so a fresh run never duplicates rows."""
        candidates = (
            await session.scalars(
                select(ShortClipCandidate).where(ShortClipCandidate.short_project_id == project_id)
            )
        ).all()
        candidate_ids = [row.id for row in candidates]
        clips = (
            await session.scalars(select(ShortClip).where(ShortClip.short_project_id == project_id))
        ).all()
        clip_ids = [row.id for row in clips]
        if clip_ids:
            for model in (ShortCaptionSegment, ShortClipAsset, ShortPlatformVariant):
                rows = (
                    await session.scalars(select(model).where(model.clip_id.in_(clip_ids)))
                ).all()
                for row in rows:
                    await session.delete(row)
            reports = (
                await session.scalars(
                    select(ShortQaReport).where(ShortQaReport.clip_id.in_(clip_ids))
                )
            ).all()
            for report in reports:
                findings = (
                    await session.scalars(
                        select(ShortQcFinding).where(ShortQcFinding.qa_report_id == report.id)
                    )
                ).all()
                for finding in findings:
                    await session.delete(finding)
                await session.delete(report)
            revisions = (
                await session.scalars(
                    select(ShortRevision).where(ShortRevision.clip_id.in_(clip_ids))
                )
            ).all()
            for row in revisions:
                await session.delete(row)
        if candidate_ids:
            stories = (
                await session.scalars(
                    select(ShortClipStory).where(ShortClipStory.candidate_id.in_(candidate_ids))
                )
            ).all()
            for row in stories:
                await session.delete(row)
        for row in clips:
            await session.delete(row)
        for row in candidates:
            await session.delete(row)
        await session.flush()

    # ----------------------------------------------------------- discovery

    def discovery_config(self, project: ShortFormProject) -> DiscoveryConfig:
        cfg = project.config or {}
        band = cfg.get("duration_band_seconds") or [15.0, 60.0]
        return DiscoveryConfig(
            weights=ScoringWeights.from_mapping(cfg.get("scoring_weights")),
            candidate_count=int(cfg.get("candidate_count") or 8),
            min_score=float(self.settings.shorts_min_opportunity_score),
            min_duration_seconds=float(band[0]),
            max_duration_seconds=float(min(band[1], self.settings.shorts_max_clip_seconds)),
            max_candidates_per_chapter=int(self.settings.shorts_max_candidates_per_chapter),
        )

    async def run_discovery(
        self, session: AsyncSession, project: ShortFormProject, *, actor: str
    ) -> tuple[ShortDiscoveryRun, list[ShortClipCandidate]]:
        transcript = await build_transcript(session, project.video_project_id)
        config = self.discovery_config(project)
        candidates = discover_opportunities(transcript, config)
        run = ShortDiscoveryRun(
            id=uuid4(),
            short_project_id=project.id,
            status="completed",
            config={
                "method": "boundary_weighted_v1",
                "candidate_count": config.candidate_count,
                "min_score": config.min_score,
                "duration_band": [
                    config.min_duration_seconds,
                    config.max_duration_seconds,
                ],
            },
            weights=config.weights.as_dict(),
            candidate_count=len(candidates),
            completed_at=_utcnow(),
        )
        session.add(run)
        # The run must be written before its candidates: nothing ties the two models
        # together for the unit of work, so one flush may insert the candidates first
        # and Postgres rejects their discovery_run_id.
        await session.flush()
        rows: list[ShortClipCandidate] = []
        for candidate in candidates:
            row = ShortClipCandidate(
                id=uuid4(),
                short_project_id=project.id,
                discovery_run_id=run.id,
                title=candidate.label,
                status="candidate",
                opportunity_score=candidate.score,
                score_breakdown=candidate.scores,
                context_issues=list(candidate.rationale),
                source_sentence_keys=list(candidate.sentence_indexes),
                claim_ids=list(candidate.claim_ids),
                hook_concept=" | ".join(candidate.hook_seeds),
                start_frame=candidate.start_frame,
                end_frame=candidate.end_frame,
                fps_num=transcript.fps_num,
                fps_den=transcript.fps_den,
                time_base_num=transcript.fps_num,
                time_base_den=transcript.fps_den,
                duration_seconds=(
                    (candidate.end_frame - candidate.start_frame) / max(transcript.fps, 1.0)
                ),
                clip_type=candidate.boundary,
                description=candidate.chapter_title,
                dedup_key=f"{candidate.start_frame}:{candidate.end_frame}",
                confidence=candidate.score,
            )
            session.add(row)
            rows.append(row)
        await session.flush()
        return run, rows

    # --------------------------------------------------------------- story

    async def run_storytelling(
        self,
        session: AsyncSession,
        project: ShortFormProject,
        candidates: Sequence[ShortClipCandidate],
    ) -> dict[str, dict[str, Any]]:
        transcript = await build_transcript(session, project.video_project_id)
        band_raw = (project.config or {}).get("duration_band_seconds") or [15.0, 60.0]
        band = (float(band_raw[0]), float(band_raw[1]))
        stories: dict[str, dict[str, Any]] = {}
        for row in candidates:
            opportunity = _candidate_from_row(row)
            story = build_story(
                transcript,
                opportunity,
                duration_band=band,
                min_hooks=int(self.settings.shorts_hook_variants_min),
            )
            session.add(
                ShortClipStory(
                    id=uuid4(),
                    candidate_id=row.id,
                    version=1,
                    narrative_approach="mini_documentary",
                    structure={
                        "beats": [
                            {
                                "key": beat.key,
                                "text": beat.text,
                                "sentence_indexes": list(beat.sentence_indexes),
                                "claim_ids": list(beat.claim_ids),
                            }
                            for beat in story.beats
                        ]
                    },
                    hooks=[
                        {
                            "text": hook.text,
                            "source": hook.source,
                            "quote_verified": hook.quote_verified,
                        }
                        for hook in story.hook_alternatives
                    ],
                    selected_hook_id=f"hook-{story.chosen_hook_index}",
                    narration_text=" ".join(u.text for u in story.narration_units),
                    narration_sentences=[u.__dict__ for u in story.narration_units],
                    traceability={"claim_ids": list(story.claim_ids)},
                    runtime_target_band=f"{band[0]:g}-{band[1]:g}s",
                    status="draft",
                )
            )
            stories[row.title] = story.as_dict()
        await session.flush()
        return stories

    # ------------------------------------------------------------ platforms

    async def run_platforms(
        self, session: AsyncSession, project: ShortFormProject, stories: dict[str, dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        profiles = (
            await session.scalars(
                select(ShortPlatformProfile).where(
                    ShortPlatformProfile.platform_key.in_(
                        (project.config or {}).get("target_platforms") or ["youtube_shorts"]
                    )
                )
            )
        ).all()
        if not profiles:
            raise ShortsWorkflowError(
                "No platform profiles configured for this project.",
                status_code=409,
                code="platform_profiles_missing",
            )
        active_claim = False  # per-clip rights are assessed in QA
        strategies: dict[str, dict[str, Any]] = {}
        for label, story_dict in stories.items():
            story = Story.from_dict(story_dict)
            strategy = PlatformStrategy(
                profiles=[
                    {
                        "platform_key": p.platform_key,
                        "name": p.name,
                        "spec_version": p.spec_version,
                        "documentation_url": p.documentation_url,
                        "last_verified": p.last_verified,
                    }
                    for p in profiles
                ]
            )
            hook = story.hook_alternatives[story.chosen_hook_index].text
            shared_reason_text = (
                "single vertical master satisfies all target profiles' "
                "format rules; per-platform metadata differs"
                if len(profiles) > 1
                else ""
            )
            for profile in profiles:
                copy = build_platform_copy(
                    profile.platform_key,
                    profile.spec or {},
                    story,
                    hook_text=hook,
                    shared_master=len(profiles) > 1,
                    shared_reason=shared_reason_text,
                )
                strategy.copies.append(copy)
                strategy.issues.extend(
                    validate_clip(
                        profile.platform_key,
                        profile.spec or {},
                        duration_seconds=story.duration_seconds,
                        width=self.settings.shorts_default_width,
                        height=self.settings.shorts_default_height,
                        fps=float(self.settings.shorts_default_fps_num),
                        container="mp4",
                        file_bytes=None,
                        title=copy.title,
                        caption=copy.caption,
                        hashtag_count=len(copy.hashtags),
                        active_rights_claim=active_claim,
                    )
                )
            strategies[label] = strategy.as_dict()
        return strategies

    # ------------------------------------------------------------- vertical

    async def run_vertical(
        self,
        session: AsyncSession,
        project: ShortFormProject,
        candidates: Sequence[ShortClipCandidate],
    ) -> dict[str, dict[str, Any]]:
        source_path = await self._resolve_source_sync(session, project.id)
        processor = self.processor
        probe = await asyncio.to_thread(processor.probe, source_path)
        video = probe.get("video") or {}
        fps = float(video.get("fps") or 30)
        duration = float(video.get("duration_seconds") or 0.0)
        adaptations: dict[str, dict[str, Any]] = {}
        for row in candidates:
            opportunity = _candidate_from_row(row)
            window = (opportunity.start_frame / fps, opportunity.end_frame / fps)
            if duration > 0:
                window = (
                    max(0.0, min(window[0], duration - 0.2)),
                    max(0.2, min(window[1], duration - 0.05)),
                )
                if window[1] <= window[0]:
                    window = (0.0, max(0.2, duration - 0.05))
            frames = _sample_times(window, count=5)
            if duration > 0:
                frames = [min(t, max(0.0, duration - 0.1)) for t in frames]
            images = await asyncio.to_thread(_extract_samples, processor, source_path, frames)
            measurements = [_measure(img) for img in images]
            analysis = classify(measurements)
            plan = select_adaptation(analysis)
            adaptations[row.title] = plan.as_dict()
        return adaptations

    # ------------------------------------------------------------ editorial

    def run_editorial(
        self, stories: dict[str, dict[str, Any]], strategies: dict[str, dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        output: dict[str, dict[str, Any]] = {}
        for label, story_dict in stories.items():
            story = Story.from_dict(story_dict)
            strategy = strategies.get(label) or {}
            copies = {c["platform_key"]: c for c in strategy.get("copies") or []}
            min_title = 100  # tightest built-in limit (YouTube Shorts)
            # editorial picks the longest VERIFIED hook that fits every title limit
            chosen = story.chosen_hook_index
            for index, hook in enumerate(story.hook_alternatives):
                if hook.quote_verified and len(hook.text) <= min_title:
                    chosen = index
                    break
            ending = next((b.text for b in story.beats if b.key == "ending"), "")
            output[label] = {
                "chosen_hook_index": chosen,
                "opening_text": story.hook_alternatives[chosen].text,
                "ending_text": ending,
                "branding_text": self._branding(),
                "title_overrides": {key: copy["title"] for key, copy in copies.items()},
                "notes": "on-screen text quotes approved transcript/claim material only",
            }
        return output

    def _branding(self) -> str:
        return str(self.settings.shorts_branding_text or "")

    # ------------------------------------------------------------- captions

    async def run_captions(
        self,
        session: AsyncSession,
        project: ShortFormProject,
        stories: dict[str, dict[str, Any]],
        strategies: dict[str, dict[str, Any]],
    ) -> dict[str, list[dict[str, Any]]]:
        transcript = await build_transcript(session, project.video_project_id)
        output: dict[str, list[dict[str, Any]]] = {}
        for label, story_dict in stories.items():
            story = Story.from_dict(story_dict)
            units = build_caption_units(story, transcript)
            output[label] = [
                {
                    "start_frame": u.start_frame,
                    "end_frame": u.end_frame,
                    "text": u.text,
                    "source_sentence_index": u.source_sentence_index,
                    "source": u.source,
                }
                for u in units
            ]
        return output

    # ------------------------------------------------------------- rendering

    async def enqueue_render(
        self,
        session: AsyncSession,
        project: ShortFormProject,
        *,
        label: str,
        mode: str,
        actor: str,
    ) -> ShortRenderJob:
        clip = await session.scalar(
            select(ShortClip).where(
                ShortClip.short_project_id == project.id, ShortClip.title == label
            )
        )
        if clip is None:
            raise ShortsWorkflowError(
                f"Candidate {label} has no clip.", status_code=404, code="not_found"
            )
        job = ShortRenderJob(
            id=uuid4(),
            short_project_id=project.id,
            clip_id=clip.id,
            job_type="render",
            status="queued",
            attempts=0,
            max_attempts=int(self.settings.shorts_worker_max_attempts),
            available_at=_utcnow(),
            requested_by=actor,
            config={"label": label, "mode": mode},
        )
        session.add(job)
        clip.status = "draft"
        await session.flush()
        return job

    async def execute_render_job(
        self,
        session: AsyncSession,
        job: ShortRenderJob,
        *,
        state: ShortsState,
        context: GraphContext,
    ) -> dict[str, Any]:
        """Synchronous render execution (worker or inline pipeline path)."""
        label = str((job.config or {}).get("label") or "")
        mode = str((job.config or {}).get("mode") or "clip")
        job.status = "running"
        job.started_at = _utcnow()
        await session.commit()

        story_dict = (state.get("stories") or {}).get(label)
        adaptation = (state.get("adaptations") or {}).get(label) or {}
        strategy = (state.get("strategies") or {}).get(label) or {}
        caption_rows = (state.get("captions") or {}).get(label) or []
        if not story_dict:
            raise ShortsWorkflowError("Story state missing for render.", code="state_missing")
        story = Story.from_dict(story_dict)
        plan = AdaptationPlan.from_dict(adaptation)
        copies = {c["platform_key"]: c for c in strategy.get("copies") or []}
        primary = next(iter(copies), "youtube_shorts")
        platform_copy_dict = copies.get(primary) or {
            "platform_key": primary,
            "title": story.hook_alternatives[story.chosen_hook_index].text,
            "caption": story.hook_alternatives[story.chosen_hook_index].text,
            "hashtags": [],
            "cta": "",
        }
        from app.shorts.platforms import PlatformCopy as _PlatformCopy

        platform_copy = _PlatformCopy(
            platform_key=str(platform_copy_dict.get("platform_key")),
            title=str(platform_copy_dict.get("title") or ""),
            caption=str(platform_copy_dict.get("caption") or ""),
            hashtags=tuple(platform_copy_dict.get("hashtags") or ()),
            cta=str(platform_copy_dict.get("cta") or ""),
            reuse_reason=str(platform_copy_dict.get("reuse_reason") or ""),
        )

        source_path = await self._resolve_source_sync(
            session, job.short_project_id, override=context.source_override
        )
        units = [
            CaptionUnit(
                start_frame=int(row["start_frame"]),
                end_frame=int(row["end_frame"]),
                text=str(row["text"]),
                source_sentence_index=int(row["source_sentence_index"]),
                source=str(row.get("source") or "approved_subtitle"),
            )
            for row in caption_rows
        ]
        profiles = {
            p.platform_key: p
            for p in (await session.execute(select(ShortPlatformProfile))).scalars()
        }
        primary_profile = profiles.get(primary)
        spec = dict((primary_profile.spec if primary_profile else {}) or {})
        owner = await session.get(ShortFormProject, job.short_project_id)
        spec["caption_style_key"] = str(
            ((owner.config if owner else {}) or {}).get("caption_style") or "auto"
        )

        window = _window_for_state(state, label)
        work_dir = (
            Path(self.settings.shorts_storage_root) / str(job.short_project_id) / label / mode
        )
        config = (owner.config if owner else {}) or {}
        lines: list[Line] = []
        if config.get("edit_style") != "classic":
            try:
                lines = lines_from_transcript(
                    await build_transcript(session, owner.video_project_id if owner else None)
                )
            except Exception as exc:  # noqa: BLE001 - fall back to the one-cut renderer
                logging.getLogger(__name__).warning(
                    "shorts_script_lines_unavailable", extra={"error": str(exc)}
                )
        if lines:
            band = config.get("duration_band_seconds") or [15.0, 60.0]
            try:
                outcome = await asyncio.to_thread(
                    _render_edited,
                    self.processor,
                    source_path=Path(source_path),
                    lines=lines,
                    window=window,
                    min_seconds=float(band[0]),
                    max_seconds=float(min(float(band[1]), self.settings.shorts_max_clip_seconds)),
                    caption_style=str(config.get("caption_style") or "auto"),
                    story=story,
                    platform_copy=platform_copy,
                    mode=mode,
                    work_dir=work_dir,
                )
            except Exception as exc:  # noqa: BLE001 - the one-cut renderer still makes a clip
                logging.getLogger(__name__).warning(
                    "shorts_edited_render_failed", extra={"error": str(exc)[-500:]}
                )
                edited = None
            else:
                edited = outcome
            if edited is not None:
                clip = await session.scalar(
                    select(ShortClip).where(
                        ShortClip.short_project_id == job.short_project_id, ShortClip.title == label
                    )
                )
                length = float((edited.probe.get("video") or {}).get("duration_seconds") or 0.0)
                if clip is not None and length > 0:
                    clip.duration_seconds = round(length, 2)
                job.status = "completed"
                job.completed_at = _utcnow()
                job.progress = 1.0
                job.error_code = None
                job.error_message = None
                job.result = {
                    **(job.result or {}),
                    "edit": edited.package.get("edit"),
                    "video_path": str(edited.video_path),
                }
                await session.commit()
                return edited.as_dict()
        # FFmpeg work runs off the event loop so the API keeps answering while it renders.
        outcome = await asyncio.to_thread(
            render_vertical,
            self.processor,
            self.settings,
            source_path=source_path,
            window=window,
            plan=plan,
            story=story,
            caption_units=units,
            profile_spec=spec,
            platform_copy=platform_copy,
            mode=mode,
            work_dir=work_dir,
            fps_num=self.settings.shorts_default_fps_num,
            fps_den=self.settings.shorts_default_fps_den,
            target_width=self.settings.shorts_default_width,
            target_height=self.settings.shorts_default_height,
            progress=None,
            cancellation_event=context.cancellation_event,
        )
        job.status = "completed"
        job.completed_at = _utcnow()
        job.progress = 1.0
        job.error_code = None
        job.error_message = None
        await session.commit()
        return outcome.as_dict()

    async def _resolve_source_sync(
        self, session: AsyncSession, project_id: Any, *, override: Any = None
    ) -> Any:
        if override is not None:
            return Path(override)
        project = await session.get(ShortFormProject, UUID(str(project_id)))
        if project is None:
            raise ShortsWorkflowError("Project not found.", status_code=404, code="not_found")
        from app.models.video import VideoRenderJob, VideoRenderOutput

        job = (
            await session.execute(
                select(VideoRenderJob)
                .where(
                    VideoRenderJob.video_project_id == project.video_project_id,
                    VideoRenderJob.job_type == "final",
                    VideoRenderJob.status == "completed",
                )
                .order_by(VideoRenderJob.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if job is None:
            raise ShortsWorkflowError(
                "Source documentary has no approved final render.",
                status_code=409,
                code="final_render_required",
            )
        output = (
            await session.execute(
                select(VideoRenderOutput)
                .where(
                    VideoRenderOutput.render_job_id == job.id,
                    VideoRenderOutput.output_kind == "master",
                )
                .order_by(VideoRenderOutput.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if output is None:
            output = (
                await session.execute(
                    select(VideoRenderOutput)
                    .where(VideoRenderOutput.render_job_id == job.id)
                    .order_by(VideoRenderOutput.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        if output is None:
            raise ShortsWorkflowError(
                "Final render output missing.",
                status_code=409,
                code="final_render_missing",
            )
        path = Path(self.settings.video_storage_root) / output.storage_key
        if not path.is_file():
            raise ShortsWorkflowError(
                "Final documentary file missing on disk.",
                status_code=409,
                code="final_render_missing",
            )
        return path

    # ------------------------------------------------------------------- qa

    async def run_quality(
        self,
        session: AsyncSession,
        project: ShortFormProject,
        state: ShortsState,
    ) -> dict[str, dict[str, Any]]:
        transcript = await build_transcript(session, project.video_project_id)
        rights_status = "review_required"
        rights_note = ""
        chosen_for_rights = state.get("chosen_label") or ""
        if chosen_for_rights:
            clip_for_rights = await session.scalar(
                select(ShortClip).where(
                    ShortClip.short_project_id == project.id,
                    ShortClip.title == chosen_for_rights,
                )
            )
            if clip_for_rights is not None:
                rights = await session.scalar(
                    select(ShortRightsAssessment)
                    .where(ShortRightsAssessment.clip_id == clip_for_rights.id)
                    .order_by(ShortRightsAssessment.created_at.desc())
                    .limit(1)
                )
                if rights is not None:
                    rights_status = rights.status
                    rights_note = rights.notes or ""
        output: dict[str, dict[str, Any]] = {}
        chosen = state.get("chosen_label") or next(iter(state.get("stories") or {}), "")
        rendered = set(state.get("renders") or {}) or {chosen}
        selected = {
            label: story
            for label, story in (state.get("stories") or {}).items()
            if label in rendered
        }
        for label, story_dict in selected.items():
            story = Story.from_dict(story_dict)
            caption_rows = (state.get("captions") or {}).get(label) or []
            units = [
                CaptionUnit(
                    start_frame=int(row["start_frame"]),
                    end_frame=int(row["end_frame"]),
                    text=str(row["text"]),
                    source_sentence_index=int(row["source_sentence_index"]),
                    source=str(row.get("source") or "approved_subtitle"),
                )
                for row in caption_rows
            ]
            strategy = (state.get("strategies") or {}).get(label) or {}
            issues = [_issue_from_dict(item, strategy) for item in strategy.get("issues") or []]
            render_state = (state.get("renders") or {}).get(label) or {}
            probe = render_state.get("probe")
            decode = render_state.get("decode")
            result = assess(
                story=story,
                transcript=transcript,
                caption_units=units,
                platform_issues=issues,
                output_probe=probe,
                output_decode=decode,
                rights_status=rights_status,
                rights_note=rights_note,
                mode=str(state.get("mode") or "clip"),
            )
            output[label] = result.as_dict()
        return output

    # ------------------------------------------------------------ pipeline

    async def start_pipeline(self, project_id: UUID, *, actor: str, mode: str = "clip") -> UUID:
        """Start (or resume) the pipeline in the background and return its run id at once.

        A whole-video pipeline takes minutes (transcript, discovery, vertical framing,
        render); the request that starts it must not wait for it, or the web proxy gives
        up after 20 s and the user sees a failure while the work is still going.
        """
        running = _PIPELINES.get(project_id)
        async with self.session_factory() as session:
            project = await session.get(ShortFormProject, project_id)
            if project is None:
                raise ShortsWorkflowError(
                    "Short-form project not found.", status_code=404, code="not_found"
                )
            readiness = await self.readiness(session, project)
            blocking = [item for item in readiness if item["blocking"]]
            if blocking:
                raise ShortsWorkflowError(
                    "Readiness blocked: " + ", ".join(i["id"] for i in blocking),
                    status_code=409,
                    code="readiness_blocked",
                )
            latest = await session.scalar(
                select(ShortDiscoveryRun)
                .where(ShortDiscoveryRun.short_project_id == project.id)
                .order_by(ShortDiscoveryRun.created_at.desc())
                .limit(1)
            )
            if running is not None and not running.done() and latest is not None:
                return latest.id
            if latest is None or latest.status in {"completed", "failed", "cancelled"}:
                await self._reset_artifacts(session, project.id)
                latest = ShortDiscoveryRun(
                    id=uuid4(),
                    short_project_id=project.id,
                    status="running",
                    config={"mode": mode, "method": "pipeline_v1"},
                    weights={},
                    candidate_count=0,
                )
                session.add(latest)
            else:
                latest.status = "running"
            await session.commit()
            run_id = latest.id

        async def work() -> None:
            try:
                await self.run_pipeline(project_id, actor=actor, mode=mode)
            except ShortsWorkflowError:
                pass  # recorded on the run row by run_pipeline
            except Exception:  # noqa: BLE001 - recorded on the run row by run_pipeline
                logging.getLogger(__name__).exception("shorts_pipeline_task_failed")
            finally:
                _PIPELINES.pop(project_id, None)

        _PIPELINES[project_id] = asyncio.create_task(work())
        return run_id

    async def run_pipeline(
        self,
        project_id: UUID,
        *,
        actor: str,
        mode: str = "clip",
        context: GraphContext | None = None,
    ) -> dict[str, Any]:
        """Execute (or resume) the 8-node pipeline for one project."""
        ctx = context or GraphContext(
            session_factory=self.session_factory,
            settings=self.settings,
            processor=self.processor,
            actor=actor,
            mode=mode,
        )
        ctx.actor = actor
        ctx.mode = mode
        async with self.session_factory() as session:
            project = await session.get(ShortFormProject, project_id)
            if project is None:
                raise ShortsWorkflowError(
                    "Short-form project not found.", status_code=404, code="not_found"
                )
            readiness = await self.readiness(session, project)
            blocking = [item for item in readiness if item["blocking"]]
            if blocking:
                raise ShortsWorkflowError(
                    "Readiness blocked: " + ", ".join(i["id"] for i in blocking),
                    status_code=409,
                    code="readiness_blocked",
                )
            run = await session.scalar(
                select(ShortDiscoveryRun)
                .where(ShortDiscoveryRun.short_project_id == project.id)
                .order_by(ShortDiscoveryRun.created_at.desc())
                .limit(1)
            )
            if run is None or run.status in {"completed", "failed", "cancelled"}:
                await self._reset_artifacts(session, project.id)
                run = ShortDiscoveryRun(
                    id=uuid4(),
                    short_project_id=project.id,
                    status="running",
                    config={"mode": mode, "method": "pipeline_v1"},
                    weights={},
                    candidate_count=0,
                )
                session.add(run)
                await session.flush()
            else:
                run.status = "running"
            await session.commit()

            state: ShortsState = {
                "project_id": str(project.id),
                "run_id": str(run.id),
                "actor": actor,
                "mode": mode,
                "stories": {},
                "strategies": {},
                "adaptations": {},
                "editorial": {},
                "captions": {},
                "renders": {},
                "qa": {},
            }
            persisted = (run.report or {}).get("node_states")
            if persisted:
                state.update(persisted)

            graph = build_shorts_graph(ctx)
            try:
                # Stream node-by-node so pause/resume/retry always has the
                # latest checkpoint persisted on the run row.
                async for chunk in graph.astream(
                    state, config={"configurable": {"thread_id": str(run.id)}}
                ):
                    for _node_name, partial_state in chunk.items():
                        if isinstance(partial_state, dict):
                            state.update(cast(Any, partial_state))
                    run.report = {**(run.report or {}), "node_states": _json(state)}
                    await session.commit()
                final_state = state
            except ShortsWorkflowError as exc:
                run.status = "cancelled" if exc.code == "cancelled" else "failed"
                run.report = {
                    **(run.report or {}),
                    "node_states": _json(state),
                    "error": {"code": exc.code, "message": str(exc)},
                }
                run.completed_at = _utcnow()
                await session.commit()
                raise
            except Exception as exc:  # noqa: BLE001 - surface node failure honestly
                import logging
                import traceback

                logging.getLogger(__name__).error(
                    "shorts pipeline failed: %s", traceback.format_exc()
                )
                run.status = "failed"
                run.report = {
                    **(run.report or {}),
                    "node_states": _json(state),
                    "error": {"code": "pipeline_error", "message": str(exc)[:2000]},
                }
                run.completed_at = _utcnow()
                await session.commit()
                raise ShortsWorkflowError(
                    f"Pipeline failed: {exc}", status_code=500, code="pipeline_error"
                ) from exc

            run.status = "completed"
            run.completed_at = _utcnow()
            run.candidate_count = len(final_state.get("candidates") or [])
            run.report = {**(run.report or {}), "node_states": _json(final_state)}
            project.status = "human_review"
            project.updated_at = _utcnow()
            await session.commit()
            return dict(final_state)


# Pipelines running in this process, by project (strong references keep the tasks alive).
_PIPELINES: dict[UUID, asyncio.Task[None]] = {}


def pipeline_result(report: dict[str, Any] | None) -> dict[str, Any] | None:
    """The outcome a finished run shows: chosen clip, candidates, QA and renders."""
    final = (report or {}).get("node_states") or {}
    if not final.get("renders"):
        return None
    return {
        "chosen_label": final.get("chosen_label"),
        "candidates": final.get("candidates"),
        "qa": final.get("qa"),
        "renders": {
            label: {
                "video_path": render.get("video_path"),
                "probe": render.get("probe"),
                "warnings": render.get("warnings"),
            }
            for label, render in (final.get("renders") or {}).items()
        },
    }


def _content_type(kind: str) -> str:
    return {
        "video": "video/mp4",
        "cover": "image/png",
        "caption_srt": "application/x-subrip",
        "caption_vtt": "text/vtt",
        "package_manifest": "application/json",
    }.get(kind, "application/octet-stream")


def _render_edited(
    processor: FFmpegVideoProcessor,
    *,
    source_path: Path,
    lines: list[Line],
    window: tuple[float, float],
    min_seconds: float,
    max_seconds: float,
    caption_style: str,
    story: Story,
    platform_copy: Any,
    mode: str,
    work_dir: Path,
) -> RenderOutcome:
    """Edit the short from the film's lines: cold open, the moment, a payoff; framed for a phone."""
    ffmpeg = processor._require_ffmpeg()  # noqa: SLF001
    source_probe = processor.probe(source_path)
    video = source_probe.get("video") or {}
    width, height = int(video.get("width") or 1920), int(video.get("height") or 1080)
    pieces = plan_parts(lines, window, min_seconds=min_seconds, max_seconds=max_seconds)
    frame_pieces(ffmpeg, source_path, pieces, source_ratio=width / max(1, height))
    final, _length, edit = render_short(
        ffmpeg,
        source_path,
        pieces,
        source_size=(width, height),
        has_audio=bool((source_probe.get("audio") or {}).get("codec")),
        work_dir=work_dir,
        caption_style="story" if caption_style == "auto" else caption_style,
        title=platform_copy.title,
    )
    out_probe = processor.probe(final)
    decode = processor.decode_check(final)
    cover: Path | None
    try:
        cover = processor.extract_frame(final, 0.5, work_dir / "cover.png")
    except Exception:  # noqa: BLE001 - a missing cover never blocks the video
        cover = None
    outcome = RenderOutcome(
        mode=mode,
        video_path=final,
        cover_path=cover,
        caption_files={"srt": str(work_dir / "captions" / "captions.srt")},
        probe=out_probe,
        decode=decode,
        warnings=[] if mode != "preview" else ["preview render — not for platform upload"],
    )
    _write_package(outcome, story=story, platform_copy=platform_copy, work_dir=work_dir)
    outcome.package["edit"] = edit
    return outcome


def _window_for_state(state: ShortsState, label: str) -> tuple[float, float]:
    window = ((state.get("windows") or {}).get(label)) if "windows" in state else None
    if not window:
        raise ShortsWorkflowError("Render window missing from state.", code="window_missing")
    return (float(window[0]), float(window[1]))


def _sample_times(window: tuple[float, float], *, count: int = 5) -> list[float]:
    start, end = window
    if end <= start:
        return [start]
    step = (end - start) / max(1, count - 1)
    return [start + step * i for i in range(count)]


def _measure(image: Any) -> dict[str, Any]:
    from app.shorts.vertical import analyze_frame

    return analyze_frame(image)


def _extract_samples(processor: FFmpegVideoProcessor, source: Any, times: list[float]) -> list[Any]:
    from PIL import Image

    decoded: list[Any] = []
    for index, moment in enumerate(times):
        png = processor.extract_frame(source, moment, Path(f"/tmp/shorts-sample-{index}.png"))
        decoded.append(Image.open(png))
    return decoded


def _issue_from_dict(item: dict[str, Any], strategy: dict[str, Any]) -> Any:
    from app.shorts.platforms import ValidationIssue

    return ValidationIssue(
        code=str(item.get("code")),
        severity=str(item.get("severity") or "warning"),
        detail=str(item.get("detail")),
        profile_key=str(item.get("profile_key") or ""),
    )


def _candidate_from_row(row: ShortClipCandidate) -> Any:
    from app.shorts.discovery import OpportunityCandidate

    seeds = tuple(part.strip() for part in (row.hook_concept or "").split("|") if part.strip())
    return OpportunityCandidate(
        label=row.title,
        start_frame=row.start_frame,
        end_frame=row.end_frame,
        boundary=row.clip_type or "sentence",
        chapter_title=row.description or "",
        scores=dict(row.score_breakdown or {}),
        score=float(row.opportunity_score or 0.0),
        rationale=tuple(row.context_issues or ()),
        sentence_indexes=tuple(row.source_sentence_keys or ()),
        claim_ids=tuple(row.claim_ids or ()),
        hook_seeds=seeds,
    )


# ------------------------------------------------------------- graph nodes


def _service(ctx: GraphContext) -> ShortsService:
    return ShortsService(ctx.session_factory, ctx.settings, ctx.processor)


async def _load_project(
    ctx: GraphContext, state: ShortsState
) -> tuple[AsyncSession, ShortFormProject]:
    session = ctx.session_factory()
    project = await session.get(ShortFormProject, UUID(state["project_id"]))
    if project is None:
        raise ShortsWorkflowError("Project not found.", status_code=404, code="not_found")
    return session, project


async def node_discovery(state: ShortsState, *, ctx: GraphContext) -> ShortsState:
    if state.get("candidates"):
        return state
    session, project = await _load_project(ctx, state)
    async with session:
        service = _service(ctx)
        _run, rows = await service.run_discovery(session, project, actor=ctx.actor)
        await session.commit()
        state["candidates"] = [row.title for row in rows]
        state["windows"] = {
            row.title: [
                row.start_frame / max(1.0, _fps_of(ctx, project)),
                row.end_frame / max(1.0, _fps_of(ctx, project)),
            ]
            for row in rows
        }
        state["candidate_rows"] = {row.title: str(row.id) for row in rows}
        # Explicit choice: the highest-scoring candidate (discover_opportunities
        # returns score-sorted rows). Never rely on unordered SELECT order.
        state["chosen_label"] = rows[0].title if rows else ""
    return state


def _fps_of(ctx: GraphContext, project: ShortFormProject) -> float:
    del project
    return float(ctx.settings.shorts_default_fps_num) / float(ctx.settings.shorts_default_fps_den)


async def node_storytelling(state: ShortsState, *, ctx: GraphContext) -> ShortsState:
    if state.get("stories"):
        return state
    session, project = await _load_project(ctx, state)
    async with session:
        service = _service(ctx)
        rows = (
            await session.scalars(
                select(ShortClipCandidate)
                .where(ShortClipCandidate.short_project_id == project.id)
                .order_by(ShortClipCandidate.opportunity_score.desc(), ShortClipCandidate.title)
            )
        ).all()
        state["stories"] = await service.run_storytelling(session, project, rows)
        await session.commit()
    return state


async def node_platforms(state: ShortsState, *, ctx: GraphContext) -> ShortsState:
    if state.get("strategies"):
        return state
    session, project = await _load_project(ctx, state)
    async with session:
        service = _service(ctx)
        state["strategies"] = await service.run_platforms(
            session, project, state.get("stories") or {}
        )
        await session.commit()
    return state


async def node_vertical(state: ShortsState, *, ctx: GraphContext) -> ShortsState:
    if state.get("adaptations"):
        return state
    session, project = await _load_project(ctx, state)
    async with session:
        service = _service(ctx)
        rows = (
            await session.scalars(
                select(ShortClipCandidate).where(ShortClipCandidate.short_project_id == project.id)
            )
        ).all()
        state["adaptations"] = await service.run_vertical(session, project, rows)
        await session.commit()
    return state


async def node_editorial(state: ShortsState, *, ctx: GraphContext) -> ShortsState:
    if state.get("editorial"):
        return state
    service = _service(ctx)
    state["editorial"] = service.run_editorial(
        state.get("stories") or {}, state.get("strategies") or {}
    )
    # fold chosen hook into stories (revisioned persistence happens in DB below)
    for label, editorial in state["editorial"].items():
        story_dict = (state.get("stories") or {}).get(label)
        if story_dict is not None:
            story_dict["chosen_hook_index"] = int(editorial.get("chosen_hook_index") or 0)
    async with ctx.session_factory() as session:
        for label, story_dict in (state.get("stories") or {}).items():
            row = await session.scalar(
                select(ShortClipCandidate).where(
                    ShortClipCandidate.short_project_id == UUID(state["project_id"]),
                    ShortClipCandidate.title == label,
                )
            )
            if row is None:
                continue
            clip = await session.scalar(
                select(ShortClip).where(
                    ShortClip.short_project_id == UUID(state["project_id"]),
                    ShortClip.candidate_id == row.id,
                )
            )
            if clip is None:
                clip = ShortClip(
                    id=uuid4(),
                    short_project_id=UUID(state["project_id"]),
                    candidate_id=row.id,
                    title=label,
                    status="draft",
                    duration_seconds=float(story_dict.get("duration_seconds") or 0.0),
                    integrity_status="pending",
                )
                session.add(clip)
                await session.flush()
            session.add(
                ShortRevision(
                    id=uuid4(),
                    short_project_id=UUID(state["project_id"]),
                    clip_id=clip.id,
                    candidate_id=row.id,
                    kind="story",
                    summary="initial story from storytelling agent",
                    author=ctx.actor,
                    details=story_dict,
                )
            )
        await session.commit()
    return state


async def node_audio_captions(state: ShortsState, *, ctx: GraphContext) -> ShortsState:
    if state.get("captions"):
        return state
    session, project = await _load_project(ctx, state)
    async with session:
        service = _service(ctx)
        state["captions"] = await service.run_captions(
            session, project, state.get("stories") or {}, state.get("strategies") or {}
        )
        for label, rows in state["captions"].items():
            clip = await session.scalar(
                select(ShortClip).where(
                    ShortClip.short_project_id == project.id,
                    ShortClip.title == label,
                )
            )
            if clip is None:
                continue
            for order, item in enumerate(rows):
                session.add(
                    ShortCaptionSegment(
                        id=uuid4(),
                        clip_id=clip.id,
                        start_frame=int(item["start_frame"]),
                        end_frame=int(item["end_frame"]),
                        text=str(item["text"]),
                        source=str(item.get("source") or "approved_subtitle"),
                        order_index=order,
                    )
                )
        await session.commit()
    return state


def _clip_labels(state: ShortsState, count: int) -> list[str]:
    """The best ``count`` moments, in score order, that do not overlap one another."""
    ordered = list(state.get("candidates") or []) or list(state.get("stories") or {})
    chosen = str(state.get("chosen_label") or "")
    if chosen and chosen in ordered:
        ordered.remove(chosen)
        ordered.insert(0, chosen)
    stories = state.get("stories") or {}
    windows = state.get("windows") or {}
    picked: list[str] = []
    taken: list[tuple[float, float]] = []
    for label in ordered:
        if len(picked) >= max(1, count):
            break
        if label not in stories:
            continue
        window = windows.get(label)
        if window and any(window[0] < end and window[1] > start for start, end in taken):
            continue
        if window:
            taken.append((float(window[0]), float(window[1])))
        picked.append(label)
    return picked


async def node_rendering(state: ShortsState, *, ctx: GraphContext) -> ShortsState:
    if state.get("renders"):
        return state
    session, project = await _load_project(ctx, state)
    async with session:
        service = _service(ctx)
        wanted = int((project.config or {}).get("clip_count") or 1)
        labels = _clip_labels(state, wanted)
        if not labels:
            raise ShortsWorkflowError("No candidate to render.", code="nothing_to_render")
        renders: dict[str, Any] = {}
        skipped: dict[str, str] = {}
        for position, label in enumerate(labels):
            job = await service.enqueue_render(
                session, project, label=label, mode=ctx.mode, actor=ctx.actor
            )
            await session.commit()
            try:
                outcome = await service.execute_render_job(session, job, state=state, context=ctx)
            except ShortsWorkflowError as exc:
                if position == 0:
                    raise
                # One weak moment must not cost the clips that already rendered.
                await session.rollback()
                skipped[label] = str(exc)
                continue
            renders[label] = outcome
            await _keep_clip_assets(session, project, label, outcome)
            await session.commit()
        state["renders"] = renders
        state["chosen_label"] = labels[0]
        if skipped:
            state["render_skipped"] = skipped
    return state


async def _keep_clip_assets(
    session: Any, project: ShortFormProject, label: str, outcome: dict[str, Any]
) -> None:
    clip = await session.scalar(
        select(ShortClip).where(ShortClip.short_project_id == project.id, ShortClip.title == label)
    )
    if clip is None:
        return
    clip.status = "rendered"
    paths = outcome.get("package") or {}
    for kind, key in (
        ("video", "video"),
        ("cover", "cover"),
        ("caption_srt", "srt"),
        ("caption_vtt", "vtt"),
    ):
        path = paths.get(key) or (outcome.get("cover_path") if key == "cover" else None)
        if not path:
            continue
        session.add(
            ShortClipAsset(
                id=uuid4(),
                clip_id=clip.id,
                kind=kind,
                storage_key=str(path),
                content_type=_content_type(kind),
                validated=True,
                validation={"probe": outcome.get("probe") or {}},
            )
        )
    session.add(
        ShortClipAsset(
            id=uuid4(),
            clip_id=clip.id,
            kind="package_manifest",
            storage_key=str(Path(outcome["video_path"]).parent / "package.json"),
            content_type="application/json",
            validated=True,
        )
    )


async def node_quality(state: ShortsState, *, ctx: GraphContext) -> ShortsState:
    session, project = await _load_project(ctx, state)
    async with session:
        service = _service(ctx)
        state["qa"] = await service.run_quality(session, project, state)
        for label in list(state.get("qa") or {}):
            result = state["qa"].get(label) or {}
            clip = await session.scalar(
                select(ShortClip).where(
                    ShortClip.short_project_id == project.id,
                    ShortClip.title == label,
                )
            )
            if clip is not None:
                blocking = [
                    item
                    for item in result.get("findings") or []
                    if item.get("severity") == "blocking"
                ]
                total = max(1, len(result.get("findings") or []))
                report = ShortQaReport(
                    id=uuid4(),
                    clip_id=clip.id,
                    status=str(result.get("verdict") or "human_review"),
                    score=round(1.0 - len(blocking) / total, 3),
                    summary=(
                        f"{len(blocking)} blocking finding(s); verdict {result.get('verdict')}"
                    ),
                    checks=result.get("checks") or {},
                    reviewer_type="agent",
                )
                session.add(report)
                await session.flush()
                for item in result.get("findings") or []:
                    session.add(
                        ShortQcFinding(
                            id=uuid4(),
                            clip_id=clip.id,
                            qa_report_id=report.id,
                            code=str(item.get("code")),
                            severity=str(item.get("severity") or "info"),
                            category=str(item.get("dimension") or "general"),
                            message=str(item.get("detail") or ""),
                            status="open",
                            finding_type="qc",
                            raised_by="quality_agent",
                        )
                    )
                clip.status = (
                    "needs_correction"
                    if result.get("verdict") == "needs_correction"
                    else "human_review"
                )
        await session.commit()
    return state


def build_shorts_graph(ctx: GraphContext) -> Any:
    """Compile the 8-node LangGraph workflow with checkpointing."""
    builder = StateGraph(ShortsState)
    builder.add_node("discovery", partial(node_discovery, ctx=ctx))
    builder.add_node("storytelling", partial(node_storytelling, ctx=ctx))
    builder.add_node("platforms", partial(node_platforms, ctx=ctx))
    builder.add_node("vertical", partial(node_vertical, ctx=ctx))
    builder.add_node("editorial", partial(node_editorial, ctx=ctx))
    builder.add_node("audio_captions", partial(node_audio_captions, ctx=ctx))
    builder.add_node("rendering", partial(node_rendering, ctx=ctx))
    builder.add_node("quality_integrity", partial(node_quality, ctx=ctx))

    builder.add_edge(START, "discovery")
    builder.add_edge("discovery", "storytelling")
    builder.add_edge("storytelling", "platforms")
    builder.add_edge("platforms", "vertical")
    builder.add_edge("vertical", "editorial")
    builder.add_edge("editorial", "audio_captions")
    builder.add_edge("audio_captions", "rendering")
    builder.add_edge("rendering", "quality_integrity")
    builder.add_edge("quality_integrity", END)

    return builder.compile(checkpointer=MemorySaver())
