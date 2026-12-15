"""Structured, non-destructive documentary timeline model and deterministic compiler.

All timeline positions are integer frames at an explicit rational frame rate
(`fps_num / fps_den`). Seconds are only converted at the boundaries (source media
probing, FFmpeg filter arguments) so that edit decisions never accumulate
floating-point drift.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

FRAME_EPSILON = 0  # integer frame comparisons only


class TimelineError(RuntimeError):
    """Raised for structurally invalid timeline documents."""

    def __init__(self, message: str, *, findings: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.findings = findings or []


def seconds_to_frames(seconds: float, fps_num: int, fps_den: int) -> int:
    """Convert seconds to the nearest frame using exact rational arithmetic."""
    if seconds <= 0:
        return 0
    # round-half-up without float drift on the denominator side
    scaled = seconds * fps_num / fps_den
    return int(scaled + 0.5)


def frames_to_seconds(frames: int, fps_num: int, fps_den: int) -> float:
    return frames * fps_den / fps_num


def frame_duration_seconds(fps_num: int, fps_den: int) -> float:
    return fps_den / fps_num


VIDEO_TRACK_KINDS = {"video", "b_roll"}
AUDIO_TRACK_KINDS = {"narration", "music", "sfx", "ambience"}
GRAPHICS_TRACK_KINDS = {"graphics", "overlay"}
SUBTITLE_TRACK_KINDS = {"subtitle"}

TRANSITION_KINDS = {
    "cut",
    "dissolve",
    "fade_to_black",
    "fade_from_black",
    "wipe_left",
    "wipe_right",
    "wipe_up",
    "wipe_down",
}


@dataclass
class Finding:
    severity: str  # critical | warning | info
    category: str
    code: str
    message: str
    start_frame: int | None = None
    end_frame: int | None = None
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "category": self.category,
            "code": self.code,
            "message": self.message,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "evidence": self.evidence,
        }


@dataclass
class ClipSpec:
    id: str
    track_key: str
    kind: str  # track kind
    source_kind: str
    source_uri: str
    source_asset_id: str | None
    label: str
    start_frame: int
    end_frame: int
    source_in_frame: int
    source_out_frame: int
    playback_rate: float = 1.0
    opacity: float = 1.0
    transform: dict[str, Any] = field(default_factory=dict)
    effects: list[Any] = field(default_factory=list)
    transition_in: dict[str, Any] = field(default_factory=dict)
    transition_out: dict[str, Any] = field(default_factory=dict)
    audio_gain_db: float = 0.0
    audio_fade_in_ms: int = 0
    audio_fade_out_ms: int = 0
    scene_id: str | None = None
    chapter_id: str | None = None
    narration_id: str | None = None
    cue_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def duration_frames(self) -> int:
        return max(0, self.end_frame - self.start_frame)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "track_key": self.track_key,
            "kind": self.kind,
            "source_kind": self.source_kind,
            "source_uri": self.source_uri,
            "source_asset_id": self.source_asset_id,
            "label": self.label,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "source_in_frame": self.source_in_frame,
            "source_out_frame": self.source_out_frame,
            "playback_rate": self.playback_rate,
            "opacity": self.opacity,
            "transform": self.transform,
            "effects": self.effects,
            "transition_in": self.transition_in,
            "transition_out": self.transition_out,
            "audio_gain_db": self.audio_gain_db,
            "audio_fade_in_ms": self.audio_fade_in_ms,
            "audio_fade_out_ms": self.audio_fade_out_ms,
            "scene_id": self.scene_id,
            "chapter_id": self.chapter_id,
            "narration_id": self.narration_id,
            "cue_id": self.cue_id,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], track: dict[str, Any]) -> ClipSpec:
        opacity = data.get("opacity")
        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            track_key=str(track.get("track_key") or data.get("track_key") or ""),
            kind=str(track.get("kind") or data.get("kind") or "video"),
            source_kind=str(data.get("source_kind") or "visual_asset"),
            source_uri=str(data.get("source_uri") or ""),
            source_asset_id=(str(data["source_asset_id"]) if data.get("source_asset_id") else None),
            label=str(data.get("label") or ""),
            start_frame=int(data.get("start_frame") or 0),
            end_frame=int(data.get("end_frame") or 0),
            source_in_frame=int(data.get("source_in_frame") or 0),
            source_out_frame=int(data.get("source_out_frame") or 0),
            playback_rate=float(data.get("playback_rate") or 1.0),
            opacity=float(opacity) if opacity is not None else 1.0,
            transform=dict(data.get("transform") or {}),
            effects=list(data.get("effects") or []),
            transition_in=dict(data.get("transition_in") or {}),
            transition_out=dict(data.get("transition_out") or {}),
            audio_gain_db=float(data.get("audio_gain_db") or 0.0),
            audio_fade_in_ms=int(data.get("audio_fade_in_ms") or 0),
            audio_fade_out_ms=int(data.get("audio_fade_out_ms") or 0),
            scene_id=(str(data["scene_id"]) if data.get("scene_id") else None),
            chapter_id=(str(data["chapter_id"]) if data.get("chapter_id") else None),
            narration_id=(str(data["narration_id"]) if data.get("narration_id") else None),
            cue_id=(str(data["cue_id"]) if data.get("cue_id") else None),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class TrackSpec:
    track_key: str
    kind: str
    label: str
    order_index: int
    muted: bool = False
    locked: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
    clips: list[ClipSpec] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_key": self.track_key,
            "kind": self.kind,
            "label": self.label,
            "order_index": self.order_index,
            "muted": self.muted,
            "locked": self.locked,
            "metadata": self.metadata,
            "clips": [clip.to_dict() for clip in sorted(self.clips, key=lambda c: c.start_frame)],
        }


@dataclass
class SubtitleSegmentSpec:
    id: str
    start_frame: int
    end_frame: int
    text: str
    speaker: str = ""
    source: str = "alignment"
    confidence: float | None = None
    order_index: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "text": self.text,
            "speaker": self.speaker,
            "source": self.source,
            "confidence": self.confidence,
            "order_index": self.order_index,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SubtitleSegmentSpec:
        confidence = data.get("confidence")
        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            start_frame=int(data.get("start_frame") or 0),
            end_frame=int(data.get("end_frame") or 0),
            text=str(data.get("text") or ""),
            speaker=str(data.get("speaker") or ""),
            source=str(data.get("source") or "alignment"),
            confidence=float(confidence) if confidence is not None else None,
            order_index=int(data.get("order_index") or 0),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class TimelineDocument:
    """In-memory representation of one timeline version."""

    fps_num: int = 30
    fps_den: int = 1
    width: int = 1920
    height: int = 1080
    time_base_num: int = 1
    time_base_den: int = 30
    tracks: list[TrackSpec] = field(default_factory=list)
    subtitles: list[SubtitleSegmentSpec] = field(default_factory=list)
    chapters: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    # ---------------------------------------------------------------- frames
    @property
    def fps(self) -> float:
        return self.fps_num / self.fps_den

    def seconds_to_frames(self, seconds: float) -> int:
        return seconds_to_frames(seconds, self.fps_num, self.fps_den)

    def frames_to_seconds(self, frames: int) -> float:
        return frames_to_seconds(frames, self.fps_num, self.fps_den)

    def track(self, track_key: str) -> TrackSpec | None:
        return next((t for t in self.tracks if t.track_key == track_key), None)

    def main_video_clips(self) -> list[ClipSpec]:
        for track in sorted(self.tracks, key=lambda t: t.order_index):
            if track.kind == "video" and not track.muted:
                return sorted(track.clips, key=lambda c: c.start_frame)
        return []

    def clips_of_kinds(self, kinds: Iterable[str]) -> list[ClipSpec]:
        wanted = set(kinds)
        out: list[ClipSpec] = []
        for track in sorted(self.tracks, key=lambda t: t.order_index):
            if track.kind in wanted and not track.muted:
                out.extend(sorted(track.clips, key=lambda c: c.start_frame))
        return out

    @property
    def duration_frames(self) -> int:
        ends = [c.end_frame for t in self.tracks for c in t.clips]
        ends.extend(s.end_frame for s in self.subtitles)
        ends.extend(int(ch.get("end_frame") or 0) for ch in self.chapters)
        return max(ends, default=0)

    # ------------------------------------------------------------ conversion
    def to_dict(self) -> dict[str, Any]:
        return {
            "fps_num": self.fps_num,
            "fps_den": self.fps_den,
            "time_base_num": self.time_base_num,
            "time_base_den": self.time_base_den,
            "width": self.width,
            "height": self.height,
            "duration_frames": self.duration_frames,
            "tracks": [t.to_dict() for t in sorted(self.tracks, key=lambda t: t.order_index)],
            "subtitles": [s.to_dict() for s in self.subtitles],
            "chapters": self.chapters,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TimelineDocument:
        doc = cls(
            fps_num=int(data.get("fps_num") or 30),
            fps_den=int(data.get("fps_den") or 1),
            width=int(data.get("width") or 1920),
            height=int(data.get("height") or 1080),
            time_base_num=int(data.get("time_base_num") or 1),
            time_base_den=int(data.get("time_base_den") or data.get("fps_num") or 30),
            chapters=list(data.get("chapters") or []),
            metadata=dict(data.get("metadata") or {}),
        )
        for track_data in data.get("tracks") or []:
            track = TrackSpec(
                track_key=str(track_data.get("track_key") or ""),
                kind=str(track_data.get("kind") or "video"),
                label=str(track_data.get("label") or ""),
                order_index=int(track_data.get("order_index") or 0),
                muted=bool(track_data.get("muted")),
                locked=bool(track_data.get("locked")),
                metadata=dict(track_data.get("metadata") or {}),
            )
            for clip_data in track_data.get("clips") or []:
                track.clips.append(ClipSpec.from_dict(clip_data, track_data))
            doc.tracks.append(track)
        for seg in data.get("subtitles") or []:
            doc.subtitles.append(SubtitleSegmentSpec.from_dict(seg))
        doc.subtitles.sort(key=lambda s: (s.start_frame, s.order_index))
        return doc

    def source_hash(self) -> str:
        payload = json.dumps(self.to_dict(), sort_keys=True, default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- validation


def validate_timeline(doc: TimelineDocument) -> list[Finding]:
    findings: list[Finding] = []
    if doc.fps_num <= 0 or doc.fps_den <= 0:
        findings.append(
            Finding("critical", "technical", "invalid_time_base", "Frame rate must be positive.")
        )
    if doc.width <= 0 or doc.height <= 0:
        findings.append(
            Finding("critical", "technical", "invalid_resolution", "Resolution must be positive.")
        )

    video_tracks = [t for t in doc.tracks if t.kind in VIDEO_TRACK_KINDS and not t.muted]
    primary = None
    for track in sorted(video_tracks, key=lambda t: t.order_index):
        if track.kind == "video":
            primary = track
            break

    if primary is None or not primary.clips:
        findings.append(
            Finding(
                "critical",
                "narrative",
                "empty_video_track",
                "The timeline has no main video clips to render.",
            )
        )
    else:
        clips = sorted(primary.clips, key=lambda c: c.start_frame)
        cursor = clips[0].start_frame
        if cursor != 0:
            findings.append(
                Finding(
                    "warning",
                    "technical",
                    "video_starts_offset",
                    f"Main video track starts at frame {cursor}, not 0.",
                    start_frame=0,
                    end_frame=cursor,
                )
            )
        for index, clip in enumerate(clips):
            if clip.end_frame <= clip.start_frame:
                findings.append(
                    Finding(
                        "critical",
                        "technical",
                        "empty_clip",
                        f"Clip '{clip.label or clip.id}' has no duration.",
                        start_frame=clip.start_frame,
                        end_frame=clip.end_frame,
                    )
                )
            if clip.source_out_frame <= clip.source_in_frame:
                findings.append(
                    Finding(
                        "critical",
                        "technical",
                        "invalid_source_range",
                        f"Clip '{clip.label or clip.id}' has an empty source range.",
                        start_frame=clip.start_frame,
                        end_frame=clip.end_frame,
                    )
                )
            if not clip.source_uri and clip.source_kind != "generated":
                findings.append(
                    Finding(
                        "critical",
                        "technical",
                        "missing_source_uri",
                        f"Clip '{clip.label or clip.id}' has no resolvable source media.",
                        start_frame=clip.start_frame,
                        end_frame=clip.end_frame,
                    )
                )
            if index == 0:
                cursor = clip.end_frame
                continue
            previous = clips[index - 1]
            overlap = previous.end_frame - clip.start_frame
            transition = _boundary_transition(previous, clip)
            if overlap > 0:
                duration = int(transition.get("duration_frames") or 0)
                if transition.get("kind", "cut") == "cut" or duration <= 0:
                    findings.append(
                        Finding(
                            "critical",
                            "technical",
                            "video_track_overlap",
                            f"Clips '{previous.label or previous.id}' and "
                            f"'{clip.label or clip.id}' overlap without a transition.",
                            start_frame=clip.start_frame,
                            end_frame=min(previous.end_frame, clip.end_frame),
                        )
                    )
                elif overlap != duration:
                    findings.append(
                        Finding(
                            "critical",
                            "technical",
                            "transition_overlap_mismatch",
                            f"Transition overlap {overlap} frames does not match declared "
                            f"duration {duration} frames.",
                            start_frame=clip.start_frame,
                            end_frame=previous.end_frame,
                        )
                    )
            elif overlap < 0:
                gap = -overlap
                severity = "critical" if gap > int(doc.fps * 2) else "warning"
                findings.append(
                    Finding(
                        severity,
                        "visual",
                        "video_track_gap",
                        f"Visual gap of {gap} frames between "
                        f"'{previous.label or previous.id}' and '{clip.label or clip.id}'.",
                        start_frame=previous.end_frame,
                        end_frame=clip.start_frame,
                    )
                )
            cursor = max(cursor, clip.end_frame)

        for clip in clips:
            trans_in = clip.transition_in or {}
            if trans_in.get("kind") and trans_in.get("kind") != "cut":
                duration = int(trans_in.get("duration_frames") or 0)
                if duration >= clip.duration_frames:
                    findings.append(
                        Finding(
                            "critical",
                            "technical",
                            "transition_too_long",
                            f"Transition into '{clip.label or clip.id}' is not shorter than "
                            "the clip.",
                            start_frame=clip.start_frame,
                            end_frame=clip.end_frame,
                        )
                    )

    # narration overlap detection
    narration_tracks = [t for t in doc.tracks if t.kind == "narration" and not t.muted]
    for track in narration_tracks:
        clips = sorted(track.clips, key=lambda c: c.start_frame)
        for previous, current in zip(clips, clips[1:], strict=False):
            if current.start_frame < previous.end_frame:
                findings.append(
                    Finding(
                        "critical",
                        "audio",
                        "narration_overlap",
                        f"Narration clips overlap: '{previous.label}' and '{current.label}'.",
                        start_frame=current.start_frame,
                        end_frame=previous.end_frame,
                    )
                )

    # audio gaps (informational): missing narration on the main video span
    if primary and primary.clips and not narration_tracks:
        findings.append(
            Finding(
                "critical",
                "audio",
                "missing_narration_track",
                "The timeline has no narration audio track.",
            )
        )

    # subtitle checks
    for prev_sub, next_sub in zip(doc.subtitles, doc.subtitles[1:], strict=False):
        if next_sub.start_frame < prev_sub.end_frame:
            findings.append(
                Finding(
                    "warning",
                    "subtitle",
                    "subtitle_overlap",
                    "Subtitle segments overlap.",
                    start_frame=current.start_frame,
                    end_frame=previous.end_frame,
                )
            )
    for segment in doc.subtitles:
        if segment.end_frame <= segment.start_frame:
            findings.append(
                Finding(
                    "warning",
                    "subtitle",
                    "subtitle_empty",
                    "Subtitle segment has no duration.",
                    start_frame=segment.start_frame,
                    end_frame=segment.end_frame,
                )
            )
        if not segment.text.strip():
            findings.append(
                Finding(
                    "warning",
                    "subtitle",
                    "subtitle_empty_text",
                    "Subtitle segment has no text.",
                    start_frame=segment.start_frame,
                    end_frame=segment.end_frame,
                )
            )

    # chapter sanity
    for prev_chapter, next_chapter in zip(doc.chapters, doc.chapters[1:], strict=False):
        if int(next_chapter.get("start_frame") or 0) < int(prev_chapter.get("start_frame") or 0):
            findings.append(
                Finding(
                    "warning",
                    "narrative",
                    "chapter_order",
                    "Chapter markers are not in ascending order.",
                )
            )
    return findings


def _boundary_transition(previous: ClipSpec, current: ClipSpec) -> dict[str, Any]:
    out_trans = previous.transition_out or {}
    in_trans = current.transition_in or {}
    if out_trans.get("kind") and out_trans.get("kind") != "cut":
        return out_trans
    if in_trans.get("kind") and in_trans.get("kind") != "cut":
        return in_trans
    return {"kind": "cut", "duration_frames": 0}


# --------------------------------------------------------------- compilation


@dataclass
class CompiledRenderPlan:
    """Deterministic, validated render plan derived from a TimelineDocument.

    The renderer never sees free-form shell text: only this structured plan.
    """

    fps_num: int
    fps_den: int
    width: int
    height: int
    duration_frames: int
    video_segments: list[ClipSpec] = field(default_factory=list)
    video_boundaries: list[dict[str, Any]] = field(default_factory=list)
    overlay_clips: list[ClipSpec] = field(default_factory=list)
    image_overlay_clips: list[ClipSpec] = field(default_factory=list)
    audio_clips: list[ClipSpec] = field(default_factory=list)
    subtitles: list[SubtitleSegmentSpec] = field(default_factory=list)
    chapters: list[dict[str, Any]] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def fps(self) -> float:
        return self.fps_num / self.fps_den

    @property
    def duration_seconds(self) -> float:
        return frames_to_seconds(self.duration_frames, self.fps_num, self.fps_den)

    @property
    def critical_findings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "critical"]

    @property
    def renderable(self) -> bool:
        return not self.critical_findings

    def to_dict(self) -> dict[str, Any]:
        return {
            "fps_num": self.fps_num,
            "fps_den": self.fps_den,
            "width": self.width,
            "height": self.height,
            "duration_frames": self.duration_frames,
            "duration_seconds": self.duration_seconds,
            "video_segments": [c.to_dict() for c in self.video_segments],
            "video_boundaries": self.video_boundaries,
            "overlay_clips": [c.to_dict() for c in self.overlay_clips],
            "image_overlay_clips": [c.to_dict() for c in self.image_overlay_clips],
            "audio_clips": [c.to_dict() for c in self.audio_clips],
            "subtitles": [s.to_dict() for s in self.subtitles],
            "chapters": self.chapters,
            "findings": [f.to_dict() for f in self.findings],
            "metadata": self.metadata,
        }


def compile_timeline(doc: TimelineDocument) -> CompiledRenderPlan:
    """Validate a timeline and compile it into a deterministic render plan."""
    findings = validate_timeline(doc)
    plan = CompiledRenderPlan(
        fps_num=doc.fps_num,
        fps_den=doc.fps_den,
        width=doc.width,
        height=doc.height,
        duration_frames=doc.duration_frames,
        subtitles=list(doc.subtitles),
        chapters=sorted(doc.chapters, key=lambda c: int(c.get("start_frame") or 0)),
        findings=findings,
        metadata=dict(doc.metadata),
    )

    video_clips = doc.main_video_clips()
    plan.video_segments = video_clips
    for previous, current in zip(video_clips, video_clips[1:], strict=False):
        transition = _boundary_transition(previous, current)
        overlap = previous.end_frame - current.start_frame
        plan.video_boundaries.append(
            {
                "after_clip_id": previous.id,
                "before_clip_id": current.id,
                "timeline_frame": current.start_frame,
                "kind": str(transition.get("kind") or "cut"),
                "duration_frames": max(0, int(transition.get("duration_frames") or 0)),
                "overlap_frames": max(0, overlap),
            }
        )

    plan.overlay_clips = [
        clip
        for track in doc.tracks
        if track.kind in GRAPHICS_TRACK_KINDS and not track.muted
        for clip in sorted(track.clips, key=lambda c: c.start_frame)
    ]
    plan.image_overlay_clips = [clip for clip in plan.overlay_clips if clip.source_kind == "image"]
    plan.audio_clips = [
        clip
        for track in doc.tracks
        if track.kind in AUDIO_TRACK_KINDS and not track.muted
        for clip in sorted(track.clips, key=lambda c: c.start_frame)
    ]

    if plan.duration_frames <= 0:
        plan.findings.append(
            Finding("critical", "technical", "zero_duration", "Timeline duration is zero.")
        )
    return plan


def rebase_range(doc: TimelineDocument, start_frame: int, end_frame: int) -> TimelineDocument:
    """Create a copy of the timeline restricted to [start_frame, end_frame).

    Used for scene/chapter previews: clips are trimmed to the range and all
    positions are shifted so the range starts at frame 0.
    """
    if end_frame <= start_frame:
        raise TimelineError("Preview range must be non-empty.")
    shifted = TimelineDocument(
        fps_num=doc.fps_num,
        fps_den=doc.fps_den,
        width=doc.width,
        height=doc.height,
        time_base_num=doc.time_base_num,
        time_base_den=doc.time_base_den,
        chapters=[
            {
                **ch,
                "start_frame": max(0, int(ch.get("start_frame") or 0) - start_frame),
                "end_frame": min(
                    end_frame - start_frame, int(ch.get("end_frame") or 0) - start_frame
                ),
            }
            for ch in doc.chapters
            if int(ch.get("start_frame") or 0) < end_frame
            and int(ch.get("end_frame") or 0) > start_frame
        ],
        metadata={**doc.metadata, "preview_range": [start_frame, end_frame]},
    )
    for track in doc.tracks:
        new_track = TrackSpec(
            track_key=track.track_key,
            kind=track.kind,
            label=track.label,
            order_index=track.order_index,
            muted=track.muted,
            locked=track.locked,
            metadata=dict(track.metadata),
        )
        for clip in track.clips:
            if clip.end_frame <= start_frame or clip.start_frame >= end_frame:
                continue
            visible_start = max(clip.start_frame, start_frame)
            visible_end = min(clip.end_frame, end_frame)
            shift = visible_start - clip.start_frame
            source_shift = int(shift * clip.playback_rate)
            new_clip = ClipSpec(
                id=clip.id,
                track_key=clip.track_key,
                kind=clip.kind,
                source_kind=clip.source_kind,
                source_uri=clip.source_uri,
                source_asset_id=clip.source_asset_id,
                label=clip.label,
                start_frame=visible_start - start_frame,
                end_frame=visible_end - start_frame,
                source_in_frame=clip.source_in_frame + source_shift,
                source_out_frame=clip.source_in_frame
                + source_shift
                + int((visible_end - visible_start) * clip.playback_rate),
                playback_rate=clip.playback_rate,
                opacity=clip.opacity,
                transform=dict(clip.transform),
                effects=list(clip.effects),
                transition_in=dict(clip.transition_in),
                transition_out=dict(clip.transition_out),
                audio_gain_db=clip.audio_gain_db,
                audio_fade_in_ms=clip.audio_fade_in_ms,
                audio_fade_out_ms=clip.audio_fade_out_ms,
                scene_id=clip.scene_id,
                chapter_id=clip.chapter_id,
                narration_id=clip.narration_id,
                cue_id=clip.cue_id,
                metadata=dict(clip.metadata),
            )
            if clip.start_frame < start_frame:
                new_clip.transition_in = {"kind": "cut", "duration_frames": 0}
            if clip.end_frame > end_frame:
                new_clip.transition_out = {"kind": "cut", "duration_frames": 0}
            new_track.clips.append(new_clip)
        if new_track.clips:
            shifted.tracks.append(new_track)
    for segment in doc.subtitles:
        if segment.end_frame <= start_frame or segment.start_frame >= end_frame:
            continue
        visible_start = max(segment.start_frame, start_frame)
        visible_end = min(segment.end_frame, end_frame)
        shifted.subtitles.append(
            SubtitleSegmentSpec(
                id=segment.id,
                start_frame=visible_start - start_frame,
                end_frame=visible_end - start_frame,
                text=segment.text,
                speaker=segment.speaker,
                source=segment.source,
                confidence=segment.confidence,
                order_index=segment.order_index,
                metadata=dict(segment.metadata),
            )
        )
    shifted.subtitles.sort(key=lambda s: s.start_frame)
    return shifted
