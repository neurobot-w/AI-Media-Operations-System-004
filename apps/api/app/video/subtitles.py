"""Subtitle generation and export from actual Phase 5/6 alignment data.

Segments are frame-anchored (never float seconds) so SRT/VTT exports, burn-in
and the timeline editor all agree on exact timing. Source text always traces
back to approved narration/script records — nothing is invented here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.video.timeline import SubtitleSegmentSpec, frames_to_seconds, seconds_to_frames

MAX_LINE_CHARS_DEFAULT = 42
MAX_CPS_DEFAULT = 20


@dataclass
class SubtitleIssue:
    severity: str  # critical | warning
    code: str
    message: str
    segment_id: str | None = None
    start_frame: int | None = None
    end_frame: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "segment_id": self.segment_id,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
        }


@dataclass
class SubtitleValidationResult:
    issues: list[SubtitleIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(i.severity == "critical" for i in self.issues)

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "issues": [i.to_dict() for i in self.issues]}


def format_timestamp(total_seconds: float, *, decimal: bool) -> str:
    """Format seconds as SRT (,) or VTT (.) timestamps."""
    if total_seconds < 0:
        total_seconds = 0.0
    hours = int(total_seconds // 3600)
    minutes = int((total_seconds % 3600) // 60)
    seconds = total_seconds % 60
    if decimal:
        return f"{hours:02d}:{minutes:02d}:{seconds:06.3f}".replace(".", ".")
    whole = int(seconds)
    millis = int(round((seconds - whole) * 1000))
    if millis == 1000:
        whole += 1
        millis = 0
    return f"{hours:02d}:{minutes:02d}:{whole:02d},{millis:03d}"


def segment_start_seconds(segment: SubtitleSegmentSpec, fps_num: int, fps_den: int) -> float:
    return frames_to_seconds(segment.start_frame, fps_num, fps_den)


def segment_end_seconds(segment: SubtitleSegmentSpec, fps_num: int, fps_den: int) -> float:
    return frames_to_seconds(segment.end_frame, fps_num, fps_den)


def build_srt(segments: list[SubtitleSegmentSpec], *, fps_num: int, fps_den: int) -> str:
    blocks: list[str] = []
    ordered = sorted(segments, key=lambda s: (s.start_frame, s.order_index))
    for index, segment in enumerate(ordered, start=1):
        start = format_timestamp(segment_start_seconds(segment, fps_num, fps_den), decimal=False)
        end = format_timestamp(segment_end_seconds(segment, fps_num, fps_den), decimal=False)
        text = segment.text.strip().replace("\r\n", "\n")
        blocks.append(f"{index}\n{start} --> {end}\n{text}\n")
    return "\n".join(blocks)


def build_vtt(segments: list[SubtitleSegmentSpec], *, fps_num: int, fps_den: int) -> str:
    lines = ["WEBVTT", ""]
    ordered = sorted(segments, key=lambda s: (s.start_frame, s.order_index))
    for index, segment in enumerate(ordered, start=1):
        start = format_timestamp(segment_start_seconds(segment, fps_num, fps_den), decimal=True)
        end = format_timestamp(segment_end_seconds(segment, fps_num, fps_den), decimal=True)
        text = segment.text.strip().replace("\r\n", "\n")
        lines.append(str(index))
        lines.append(f"{start} --> {end}")
        lines.append(text)
        lines.append("")
    return "\n".join(lines)


def write_subtitle_files(
    segments: list[SubtitleSegmentSpec],
    *,
    fps_num: int,
    fps_den: int,
    output_dir: Path,
    stem: str = "subtitles",
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    srt_path = output_dir / f"{stem}.srt"
    vtt_path = output_dir / f"{stem}.vtt"
    srt_path.write_text(build_srt(segments, fps_num=fps_num, fps_den=fps_den), encoding="utf-8")
    vtt_path.write_text(build_vtt(segments, fps_num=fps_num, fps_den=fps_den), encoding="utf-8")
    return {"srt": srt_path, "vtt": vtt_path}


def validate_segments(
    segments: list[SubtitleSegmentSpec],
    *,
    fps_num: int,
    fps_den: int,
    settings: Settings,
) -> SubtitleValidationResult:
    issues: list[SubtitleIssue] = []
    max_chars = settings.video_subtitle_max_line_chars
    max_cps = settings.video_subtitle_max_cps
    ordered = sorted(segments, key=lambda s: (s.start_frame, s.order_index))

    if not ordered:
        issues.append(SubtitleIssue("warning", "no_segments", "The subtitle track is empty."))
        return SubtitleValidationResult(issues)

    for previous, current in zip(ordered, ordered[1:], strict=False):
        if current.start_frame < previous.end_frame:
            issues.append(
                SubtitleIssue(
                    "critical",
                    "overlap",
                    "Subtitle segments overlap.",
                    segment_id=current.id,
                    start_frame=current.start_frame,
                    end_frame=previous.end_frame,
                )
            )
    for segment in ordered:
        duration_frames = segment.end_frame - segment.start_frame
        if duration_frames <= 0:
            issues.append(
                SubtitleIssue(
                    "critical",
                    "empty_duration",
                    "Subtitle segment has no duration.",
                    segment_id=segment.id,
                    start_frame=segment.start_frame,
                    end_frame=segment.end_frame,
                )
            )
            continue
        text = segment.text.strip()
        if not text:
            issues.append(
                SubtitleIssue(
                    "critical",
                    "empty_text",
                    "Subtitle segment has no text.",
                    segment_id=segment.id,
                    start_frame=segment.start_frame,
                    end_frame=segment.end_frame,
                )
            )
            continue
        duration_seconds = frames_to_seconds(duration_frames, fps_num, fps_den)
        chars = len(text)
        cps = chars / duration_seconds if duration_seconds > 0 else 999
        if cps > max_cps:
            issues.append(
                SubtitleIssue(
                    "warning",
                    "cps_too_high",
                    f"Reading speed {cps:.1f} chars/s exceeds the {max_cps} limit.",
                    segment_id=segment.id,
                    start_frame=segment.start_frame,
                    end_frame=segment.end_frame,
                )
            )
        for line in text.split("\n"):
            if len(line) > max_chars:
                issues.append(
                    SubtitleIssue(
                        "warning",
                        "line_too_long",
                        f"Line of {len(line)} chars exceeds {max_chars}.",
                        segment_id=segment.id,
                        start_frame=segment.start_frame,
                        end_frame=segment.end_frame,
                    )
                )
                break
    return SubtitleValidationResult(issues)


def _extract_word_timing(item: dict[str, Any]) -> tuple[float, float] | None:
    """Tolerantly read a word timing from provider alignment JSON."""

    def _read(*keys: str) -> float | None:
        for key in keys:
            value = item.get(key)
            if value is None:
                continue
            try:
                return float(value)
            except (TypeError, ValueError):
                continue
        return None

    start = _read("start", "start_seconds", "start_time", "begin", "t0", "start_ms")
    end = _read("end", "end_seconds", "end_time", "finish", "t1", "end_ms")
    if start is None or end is None:
        return None
    # millisecond-style keys
    if "start_ms" in item or "end_ms" in item:
        start /= 1000.0
        end /= 1000.0
    if end <= start:
        return None
    return start, end


_PHRASE_END = {".", ",", "?", "!", ";", ":", "\u2014"}


def _phrases(text: str, max_words: int, max_chars: int) -> list[str]:
    """Narration as short caption phrases: a few words each, broken at punctuation."""
    lines: list[list[str]] = []
    current: list[str] = []
    for word in text.split():
        if current and len(" ".join([*current, word])) > max_chars:
            lines.append(current)
            current = []
        current.append(word)
        ends = word.rstrip("\"'\u201d)")[-1:] in _PHRASE_END
        if len(current) >= max_words or (ends and len(current) >= max(2, max_words // 2)):
            lines.append(current)
            current = []
    if current:
        joined = " ".join([*(lines[-1] if lines else []), *current])
        if lines and len(current) == 1 and len(joined) <= max_chars:
            lines[-1].extend(current)
        else:
            lines.append(current)
    return [" ".join(line) for line in lines]


def segments_from_word_alignments(
    *,
    word_alignments: list[dict[str, Any]],
    narration_start_seconds: float,
    narration_text: str,
    narration_id: str,
    fps_num: int,
    fps_den: int,
    max_chars: int = 84,
    max_seconds: float = 6.0,
    max_words: int | None = None,
) -> list[SubtitleSegmentSpec]:
    """Build subtitle segments from real word-level alignment timestamps.

    Words are grouped into readable lines capped by character count, word count and
    duration, and a line ends at punctuation once it holds a few words, so captions
    are short phrases. Timing comes 1:1 from the alignment record — never interpolated.
    """
    timed: list[tuple[str, float, float]] = []
    for item in word_alignments:
        timing = _extract_word_timing(item)
        if timing is None:
            continue
        word = str(item.get("word") or item.get("text") or item.get("token") or "").strip()
        if not word:
            continue
        timed.append((word, timing[0], timing[1]))
    if not timed:
        return []

    segments: list[SubtitleSegmentSpec] = []
    line_words: list[str] = []
    line_start: float | None = None
    line_end: float = 0.0
    order = 0

    def _flush() -> None:
        nonlocal line_words, line_start, order
        if line_start is None or not line_words:
            line_words = []
            line_start = None
            return
        text = " ".join(line_words)
        start_frame = seconds_to_frames(narration_start_seconds + line_start, fps_num, fps_den)
        end_frame = seconds_to_frames(narration_start_seconds + line_end, fps_num, fps_den)
        if end_frame <= start_frame:
            end_frame = start_frame + 1
        segments.append(
            SubtitleSegmentSpec(
                id=f"{narration_id}-{order}",
                start_frame=start_frame,
                end_frame=end_frame,
                text=text,
                source="alignment",
                order_index=order,
                metadata={"narration_id": narration_id, "text_source": "word_alignment"},
            )
        )
        order += 1
        line_words = []
        line_start = None

    for word, word_start, word_end in timed:
        candidate = (" ".join([*line_words, word])).strip()
        too_long = len(candidate) > max_chars and line_words
        too_slow = line_start is not None and (word_end - line_start) > max_seconds and line_words
        too_many = bool(max_words) and len(line_words) >= int(max_words or 0)
        phrase_end = (
            bool(max_words)
            and len(line_words) >= max(2, int(max_words or 0) // 2)
            and line_words[-1].rstrip("\"'\u201d)")[-1:] in _PHRASE_END
        )
        if too_long or too_slow or too_many or phrase_end:
            _flush()
            line_start = word_start
        if line_start is None:
            line_start = word_start
        line_words.append(word)
        line_end = word_end
    _flush()

    # Guard: if alignment produced nothing usable, caller falls back.
    if not segments and narration_text.strip():
        return []
    return segments


def segments_from_narration_span(
    *,
    narration_id: str,
    narration_text: str,
    start_seconds: float,
    end_seconds: float,
    fps_num: int,
    fps_den: int,
    max_chars: int = 84,
    max_words: int | None = None,
) -> list[SubtitleSegmentSpec]:
    """Sentence-split approved narration text across its real placement span.

    With ``max_words`` the text is cut into short phrases instead of sentences.

    Used only when word-level alignment is unavailable; timing still comes from
    the actual timeline placement of the narration audio (never invented).
    """
    text = " ".join(narration_text.split())
    if not text or end_seconds <= start_seconds:
        return []
    sentences = re.split(r"(?<=[.!?\u2014\u2026])\s+", text)
    sentences = [s.strip() for s in sentences if s.strip()]
    if not sentences:
        sentences = [text]
    # merge tiny fragments so each subtitle is readable
    merged: list[str] = []
    for sentence in sentences:
        if merged and len(merged[-1]) + len(sentence) + 1 <= max_chars // 2:
            merged[-1] = f"{merged[-1]} {sentence}"
        else:
            merged.append(sentence)
    if max_words:
        merged = _phrases(text, int(max_words), max_chars)
    total_chars = sum(len(s) for s in merged) or 1
    span = end_seconds - start_seconds
    segments: list[SubtitleSegmentSpec] = []
    cursor = start_seconds
    for index, sentence in enumerate(merged):
        fraction = len(sentence) / total_chars
        duration = span * fraction
        seg_end = end_seconds if index == len(merged) - 1 else cursor + duration
        start_frame = seconds_to_frames(cursor, fps_num, fps_den)
        end_frame = seconds_to_frames(seg_end, fps_num, fps_den)
        if end_frame <= start_frame:
            end_frame = start_frame + 1
        segments.append(
            SubtitleSegmentSpec(
                id=f"{narration_id}-span-{index}",
                start_frame=start_frame,
                end_frame=end_frame,
                text=sentence,
                source="narration_span",
                order_index=index,
                metadata={
                    "narration_id": narration_id,
                    "text_source": "approved_narration_text",
                    "estimated_timing": True,
                },
            )
        )
        cursor = seg_end
    return segments
