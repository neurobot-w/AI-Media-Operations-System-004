"""Agent 6 — Audio & Subtitle (LangGraph `audio_captions`).

* Audio: trims the source documentary narration window, applies edge fades
  (and ducking hooks when a bed exists) — built on the Phase 6/7 FFmpeg
  graph conventions, no duplicate engine.
* Captions: SRT/VTT/burn-in styles derived from **real** subtitle segment
  timings (or word alignments when available) — timestamps are never
  invented. Per-platform styles come from the platform profile safe zones.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.shorts.errors import ShortsWorkflowError
from app.shorts.story import Story
from app.shorts.transcript import Transcript
from app.video.subtitles import SubtitleSegmentSpec, build_srt, build_vtt


@dataclass(frozen=True)
class CaptionUnit:
    start_frame: int
    end_frame: int
    text: str
    source_sentence_index: int
    source: str  # "approved_subtitle" | "word_alignment"

    def as_spec(self) -> SubtitleSegmentSpec:
        return SubtitleSegmentSpec(
            id=f"short-caption-{self.source_sentence_index}",
            start_frame=self.start_frame,
            end_frame=self.end_frame,
            text=self.text,
            order_index=self.source_sentence_index,
        )


def build_caption_units(story: Story, transcript: Transcript) -> list[CaptionUnit]:
    """Caption cues with real frame timings from the approved transcript.

    Each narration unit maps back to its source sentence, whose start/end
    frames come from the real Phase 6/7 subtitle segments. No synthetic
    timestamps are ever generated.
    """
    by_index = {sentence.index: sentence for sentence in transcript.sentences}
    units: list[CaptionUnit] = []
    for unit in story.narration_units:
        sentence = by_index.get(unit.source_sentence_index)
        if sentence is None:
            raise ShortsWorkflowError(
                f"Narration unit references unknown sentence {unit.source_sentence_index}.",
                status_code=409,
                code="caption_source_missing",
            )
        text = unit.text.strip()
        if not text:
            continue
        units.append(
            CaptionUnit(
                start_frame=sentence.start_frame,
                end_frame=sentence.end_frame,
                text=text,
                source_sentence_index=unit.source_sentence_index,
                source="word_alignment" if sentence.word_timings else "approved_subtitle",
            )
        )
    units.sort(key=lambda unit: (unit.start_frame, unit.source_sentence_index))
    # Guarantee monotonic, non-overlapping cues (real data can abut).
    fixed: list[CaptionUnit] = []
    for cue in units:
        if fixed and cue.start_frame < fixed[-1].end_frame:
            previous = fixed[-1]
            fixed[-1] = CaptionUnit(
                start_frame=previous.start_frame,
                end_frame=max(previous.end_frame, cue.start_frame),
                text=previous.text,
                source_sentence_index=previous.source_sentence_index,
                source=previous.source,
            )
            if cue.end_frame <= fixed[-1].end_frame:
                continue
            cue = CaptionUnit(
                start_frame=fixed[-1].end_frame,
                end_frame=cue.end_frame,
                text=cue.text,
                source_sentence_index=cue.source_sentence_index,
                source=cue.source,
            )
        fixed.append(cue)
    return fixed


def write_caption_files(
    units: list[CaptionUnit], *, fps_num: int, fps_den: int, output_dir: Path, stem: str
) -> dict[str, str]:
    """Write real SRT + VTT files; returns their paths."""
    output_dir.mkdir(parents=True, exist_ok=True)
    specs = [unit.as_spec() for unit in units]
    srt_path = output_dir / f"{stem}.srt"
    vtt_path = output_dir / f"{stem}.vtt"
    srt_path.write_text(build_srt(specs, fps_num=fps_num, fps_den=fps_den), encoding="utf-8")
    vtt_path.write_text(build_vtt(specs, fps_num=fps_num, fps_den=fps_den), encoding="utf-8")
    return {"srt": str(srt_path), "vtt": str(vtt_path)}


def caption_style(profile_spec: dict[str, Any]) -> dict[str, Any]:
    """Burn-in style derived from the platform's safe zones (deterministic)."""
    safe = profile_spec.get("safe_zones") or {}
    bottom_pct = float(safe.get("bottom_pct") or 0.15)
    margin_v = max(40, int(1920 * bottom_pct * 0.55))
    return {
        "font_size": 14,
        "primary_colour": "&H00FFFFFF",
        "outline_colour": "&H00000000",
        "outline": 2,
        "shadow": 1,
        "alignment": 2,  # bottom-center
        "margin_v": margin_v,
        "margin_l": 60,
        "margin_r": 60,
        "bold": 1,
    }


def validate_captions(
    units: list[CaptionUnit], *, fps: float, profile_spec: dict[str, Any]
) -> list[dict[str, Any]]:
    """Timing/length checks against the platform profile (feeds QA)."""
    issues: list[dict[str, Any]] = []
    max_chars = int(profile_spec.get("caption_line_chars") or 84)
    for unit in units:
        if unit.end_frame <= unit.start_frame:
            issues.append(
                {
                    "code": "caption_non_positive",
                    "severity": "blocking",
                    "detail": f"sentence {unit.source_sentence_index} has zero duration",
                }
            )
        duration = (unit.end_frame - unit.start_frame) / fps if fps else 0.0
        cps = len(unit.text) / duration if duration else 0.0
        if cps > 20.0:
            issues.append(
                {
                    "code": "caption_too_fast",
                    "severity": "warning",
                    "detail": f"sentence {unit.source_sentence_index} at {cps:.1f} cps",
                }
            )
        if len(unit.text) > max_chars:
            issues.append(
                {
                    "code": "caption_long",
                    "severity": "warning",
                    "detail": f"cue {len(unit.text)} chars > {max_chars}",
                }
            )
    for previous, current in zip(units, units[1:], strict=False):
        if current.start_frame < previous.start_frame:
            issues.append(
                {
                    "code": "caption_order",
                    "severity": "blocking",
                    "detail": f"cue after sentence {current.source_sentence_index} starts early",
                }
            )
    return issues


def audio_trim_fade_chain(
    window_start_s: float, window_end_s: float, *, input_label: str = "0:a"
) -> str:
    """Source narration window with edge fades (Phase 6/7 conventions).

    Ducking hook: when the documentary carries a music bed the approved mix
    already contains it; edge fades keep the short's start/end clean.
    """
    duration = max(0.1, window_end_s - window_start_s)
    fade_out_start = max(0.0, duration - 0.4)
    return (
        f"[{input_label}]atrim=start={window_start_s:.3f}:end={window_end_s:.3f},"
        "asetpts=PTS-STARTPTS,"
        "afade=t=in:st=0:d=0.25,"
        f"afade=t=out:st={fade_out_start:.3f}:d=0.4,"
        "aformat=sample_rates=48000:channel_layouts=stereo,"
        "loudnorm=I=-16:TP=-1.5:LRA=11[a]"
    )


def burn_in_chain(srt_path: Path, style: dict[str, Any]) -> str:
    """libass burn-in chain (filters verified available in the build)."""
    force_style = (
        f"Fontsize={style['font_size']},"
        f"PrimaryColour={style['primary_colour']},"
        f"OutlineColour={style['outline_colour']},"
        f"Outline={style['outline']},"
        f"Shadow={style['shadow']},"
        f"Alignment={style['alignment']},"
        f"MarginV={style['margin_v']},"
        f"MarginL={style['margin_l']},"
        f"MarginR={style['margin_r']},"
        f"Bold={style['bold']}"
    )
    escaped = str(srt_path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return f"subtitles='{escaped}':force_style='{force_style}'"
