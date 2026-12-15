"""Phase 8 transcript assembly (Opportunity Discovery input).

The short-form department only ever operates on an **approved** Phase 7
timeline version of a completed documentary and the real subtitle segments
produced by the audio-production phase. Sentences therefore come from real
narration text with real frame-based timings (optionally per-word), and every
sentence keeps its claim traceability through the approved script scenes.

No text is invented here: the transcript is a deterministic projection of
stored, approved records.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.models.research import ResearchClaim
from app.models.storytelling import NarrationBlock, ScriptScene
from app.models.video import (
    VideoProject,
    VideoSubtitleSegment,
    VideoSubtitleTrack,
    VideoTimelineVersion,
)
from app.shorts.errors import ShortsWorkflowError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class SentenceSpan:
    """One narration sentence with its real timing window."""

    index: int
    text: str
    start_frame: int
    end_frame: int
    segment_id: UUID | None
    chapter_id: UUID | None
    chapter_title: str
    scene_id: UUID | None
    scene_title: str
    claim_ids: tuple[str, ...]
    word_timings: tuple[dict[str, Any], ...] = ()

    @property
    def duration_frames(self) -> int:
        return max(0, self.end_frame - self.start_frame)


@dataclass(frozen=True)
class ChapterSpan:
    chapter_id: UUID | None
    title: str
    order_index: int
    start_frame: int
    end_frame: int
    sentence_indexes: tuple[int, ...] = ()


@dataclass(frozen=True)
class Transcript:
    """Deterministic transcript projection of an approved Phase 7 timeline."""

    video_project_id: UUID
    timeline_version_id: UUID
    timeline_commit_id: str
    fps_num: int
    fps_den: int
    width: int
    height: int
    duration_frames: int
    sentences: tuple[SentenceSpan, ...]
    chapters: tuple[ChapterSpan, ...]
    claims: tuple[dict[str, Any], ...]
    narration_blocks: tuple[dict[str, Any], ...]
    word_timings_available: bool

    @property
    def fps(self) -> float:
        return self.fps_num / self.fps_den

    @property
    def has_claims(self) -> bool:
        return bool(self.claims)

    def window(self, start_frame: int, end_frame: int) -> tuple[SentenceSpan, ...]:
        """Sentences overlapping [start_frame, end_frame)."""
        return tuple(
            sentence
            for sentence in self.sentences
            if sentence.end_frame > start_frame and sentence.start_frame < end_frame
        )


async def build_transcript(session: AsyncSession, video_project_id: UUID) -> Transcript:
    """Build the transcript for a completed documentary.

    Raises ValidationAppError when the documentary has no approved Phase 7
    timeline version or no subtitle segments — both are prerequisites for
    short-form production (reported through workflow readiness, never silently
    replaced).
    """
    project = await session.scalar(
        select(VideoProject).where(VideoProject.id == UUID(str(video_project_id)))
    )
    if project is None:
        raise ShortsWorkflowError("Video project not found.", status_code=404, code="not_found")

    # Phase 7 marks finished timelines "validated" (approval gates render);
    # accept both that state and an explicitly approved version.
    timeline = None
    if project.active_timeline_version_id is not None:
        active = await session.get(VideoTimelineVersion, project.active_timeline_version_id)
        if active is not None and active.status in {"approved", "validated"}:
            timeline = active
    if timeline is None:
        timeline = await session.scalar(
            select(VideoTimelineVersion)
            .where(
                VideoTimelineVersion.video_project_id == project.id,
                VideoTimelineVersion.status.in_(["approved", "validated"]),
            )
            .order_by(VideoTimelineVersion.version_number.desc())
            .limit(1)
        )
    if timeline is None:
        raise ShortsWorkflowError(
            "An approved/validated Phase 7 timeline version is required.",
            status_code=409,
            code="approved_timeline_required",
        )

    tracks = (
        await session.scalars(
            select(VideoSubtitleTrack)
            .where(VideoSubtitleTrack.timeline_version_id == timeline.id)
            .order_by(VideoSubtitleTrack.created_at)
        )
    ).all()
    if not tracks:
        raise ShortsWorkflowError(
            "Ready subtitle segments are required.",
            status_code=409,
            code="ready_subtitles_required",
        )

    segments = (
        await session.scalars(
            select(VideoSubtitleSegment)
            .where(VideoSubtitleSegment.subtitle_track_id.in_([track.id for track in tracks]))
            .order_by(VideoSubtitleSegment.start_frame, VideoSubtitleSegment.order_index)
        )
    ).all()
    if not segments:
        raise ShortsWorkflowError(
            "Ready subtitle segments are required.",
            status_code=409,
            code="ready_subtitles_required",
        )

    document = timeline.document or {}
    clip_rows: list[dict[str, Any]] = []
    for track in document.get("tracks", []):
        clip_rows.extend(track.get("clips", []))

    # Chapter spans come from the timeline document (Phase 7 chapter markers).
    chapter_rows = sorted(
        document.get("chapters") or [],
        key=lambda row: (int(row.get("order_index") or 0), int(row.get("start_frame") or 0)),
    )

    def _uuid_or_none(raw: Any) -> UUID | None:
        try:
            return UUID(str(raw))
        except (ValueError, TypeError, AttributeError):
            return None

    def _chapter_for(mid_frame: int) -> tuple[UUID | None, str]:
        for row in chapter_rows:
            start = int(row.get("start_frame") or 0)
            end = int(row.get("end_frame") or start)
            if start <= mid_frame < max(end, start + 1):
                raw = row.get("chapter_id") or row.get("id")
                return _uuid_or_none(raw), str(row.get("title") or "")
        return None, ""

    # scene_id / narration_id per timeline clip (frame window).
    scene_windows: list[tuple[int, int, UUID | None, UUID | None]] = []
    for row in clip_rows:
        scene_raw = row.get("scene_id")
        narration_raw = row.get("narration_id") or row.get("source_narration_block_id")
        scene_windows.append(
            (
                int(row.get("start_frame") or 0),
                int(row.get("end_frame") or 0),
                _uuid_or_none(scene_raw),
                _uuid_or_none(narration_raw),
            )
        )

    def _scene_for(mid_frame: int) -> ScriptScene | None:
        for start, end, scene_id, _ in scene_windows:
            if start <= mid < max(end, start + 1) and scene_id is not None:
                return scene_map.get(scene_id)
        return None

    scene_ids = {window[2] for window in scene_windows if window[2] is not None}
    scene_map: dict[UUID, ScriptScene] = {}
    if scene_ids:
        scenes = (
            await session.scalars(select(ScriptScene).where(ScriptScene.id.in_(scene_ids)))
        ).all()
        scene_map = {scene.id: scene for scene in scenes}

    # Claims referenced by scenes (for explanations and integrity checks).
    claim_ids: set[str] = set()
    for scene in scene_map.values():
        claim_ids.update(str(cid) for cid in scene.claim_ids or [])
    claims: list[dict[str, Any]] = []
    if claim_ids:
        claim_rows = (
            await session.scalars(select(ResearchClaim).where(ResearchClaim.id.in_(claim_ids)))
        ).all()
        for claim in claim_rows:
            claims.append(
                {
                    "id": str(claim.id),
                    "text": claim.text,
                    "review_status": claim.review_status,
                    "claim_type": claim.claim_type,
                    "is_material": claim.is_material,
                }
            )

    fps_num, fps_den = timeline.fps_num or 30, timeline.fps_den or 1
    width, height = timeline.width or 1920, timeline.height or 1080

    sentences: list[SentenceSpan] = []
    word_timing_seen = False
    for index, segment in enumerate(segments):
        mid = (segment.start_frame + segment.end_frame) // 2
        matched_scene = _scene_for(mid)
        chapter_id, chapter_title = _chapter_for(mid)
        word_timings = tuple(segment.segment_metadata.get("word_timings") or [])
        if word_timings:
            word_timing_seen = True
        sentences.append(
            SentenceSpan(
                index=index,
                text=segment.text.strip(),
                start_frame=segment.start_frame,
                end_frame=segment.end_frame,
                segment_id=segment.id,
                chapter_id=(matched_scene.chapter_id if matched_scene is not None else chapter_id),
                chapter_title=chapter_title,
                scene_id=matched_scene.id if matched_scene is not None else None,
                scene_title=matched_scene.title if matched_scene is not None else "",
                claim_ids=tuple(
                    str(cid) for cid in (matched_scene.claim_ids if matched_scene else []) or []
                ),
                word_timings=word_timings,
            )
        )

    spans: list[ChapterSpan] = []
    for order, row in enumerate(chapter_rows):
        c_start = int(row.get("start_frame") or 0)
        c_end = int(row.get("end_frame") or c_start)
        raw = row.get("chapter_id") or row.get("id")
        indexes = tuple(
            sentence.index
            for sentence in sentences
            if sentence.start_frame >= c_start and sentence.end_frame <= max(c_end, c_start + 1)
        )
        spans.append(
            ChapterSpan(
                chapter_id=_uuid_or_none(raw),
                title=str(row.get("title") or ""),
                order_index=order,
                start_frame=c_start,
                end_frame=c_end,
                sentence_indexes=indexes,
            )
        )

    # Narration blocks reachable through scene.narration_block_ids (Phase 6).
    block_ids: set[UUID] = set()
    for scene in scene_map.values():
        for raw_block in scene.narration_block_ids or []:
            parsed = _uuid_or_none(raw_block)
            if parsed is not None:
                block_ids.add(parsed)
    narration_blocks: tuple[dict[str, Any], ...] = ()
    if block_ids:
        blocks = (
            await session.scalars(select(NarrationBlock).where(NarrationBlock.id.in_(block_ids)))
        ).all()
        narration_blocks = tuple(
            {
                "id": str(block.id),
                "block_key": block.block_key,
                "text": block.text,
                "word_count": block.word_count,
                "scene_ids": list(block.scene_ids or []),
            }
            for block in sorted(blocks, key=lambda item: item.order_index)
        )

    duration_frames = max(
        (sentence.end_frame for sentence in sentences),
        default=int(timeline.duration_frames or 0),
    )
    return Transcript(
        video_project_id=project.id,
        timeline_version_id=timeline.id,
        timeline_commit_id=timeline.source_hash or str(timeline.id),
        fps_num=fps_num,
        fps_den=fps_den,
        width=width,
        height=height,
        duration_frames=duration_frames,
        sentences=tuple(sentences),
        chapters=tuple(spans),
        claims=tuple(claims),
        narration_blocks=narration_blocks,
        word_timings_available=word_timing_seen,
    )


def require_claims(transcript: Transcript) -> None:
    """Fail loudly when claim traceability is missing (integrity guard)."""
    if not transcript.has_claims:
        raise ShortsWorkflowError(
            "Claim traceability is missing for this transcript.",
            status_code=409,
            code="claim_traceability_required",
        )
