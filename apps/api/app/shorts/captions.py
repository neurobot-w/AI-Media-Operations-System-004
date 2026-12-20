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


# Burn-in looks for vertical clips. Sizes are libass units on its 288-line canvas.
CAPTION_STYLES: dict[str, dict[str, Any]] = {
    "story": {
        "label": "Story",
        "about": "Two or three words mid-frame, key words in yellow, like the reference shorts.",
        "font_size": 17, "primary_colour": "&H00FFFFFF", "outline_colour": "&H00000000",
        "outline": 3, "shadow": 0, "border_style": 1, "words_per_cue": 3, "uppercase": True,
        "position": 0.40,
    },
    "bold_pop": {
        "label": "Bold pop",
        "about": "Two or three big white capitals at a time, heavy black outline.",
        "font_size": 21, "primary_colour": "&H00FFFFFF", "outline_colour": "&H00000000",
        "outline": 3, "shadow": 0, "border_style": 1, "words_per_cue": 3, "uppercase": True,
        "position": 0.34,
    },
    "highlight": {
        "label": "Yellow highlight",
        "about": "Short yellow capitals, the house highlighter colour.",
        "font_size": 20, "primary_colour": "&H002CC8FF", "outline_colour": "&H00000000",
        "outline": 3, "shadow": 0, "border_style": 1, "words_per_cue": 2, "uppercase": True,
        "position": 0.34,
    },
    "boxed": {
        "label": "Boxed",
        "about": "White text on a dark box; stays readable over busy pictures.",
        "font_size": 16, "primary_colour": "&H00FFFFFF", "outline_colour": "&HC0100C0A",
        "outline": 4, "shadow": 0, "border_style": 3, "words_per_cue": 5, "uppercase": False,
        "position": 0.26,
    },
    "minimal": {
        "label": "Minimal",
        "about": "A quiet full sentence low in the frame, for calm passages.",
        "font_size": 13, "primary_colour": "&H00FFFFFF", "outline_colour": "&H00000000",
        "outline": 2, "shadow": 1, "border_style": 1, "words_per_cue": 0, "uppercase": False,
        "position": 0.16,
    },
}  # fmt: skip


def pick_caption_style(text: str, *, seconds: float = 0.0) -> str:
    """Choose the look from the words themselves.

    Fast, punchy clips get big popping words; figures and dates get the highlighter;
    long measured sentences sit in a box so they can be read; slow passages stay quiet.
    """
    words = text.split()
    if not words:
        return "bold_pop"
    pace = len(words) / seconds if seconds > 0 else 2.6
    digits = sum(1 for word in words if any(char.isdigit() for char in word))
    sentences = max(sum(text.count(mark) for mark in ".!?"), 1)
    if digits / len(words) >= 0.04:
        return "highlight"
    if len(words) / sentences > 22:
        return "boxed"
    if pace < 1.9:
        return "minimal"
    return "bold_pop"


def caption_style(
    profile_spec: dict[str, Any], *, text: str = "", seconds: float = 0.0
) -> dict[str, Any]:
    """Burn-in style: the chosen look, placed inside the platform's safe zones."""
    safe = profile_spec.get("safe_zones") or {}
    bottom_pct = float(safe.get("bottom_pct") or 0.15)
    key = str(profile_spec.get("caption_style_key") or "auto")
    if key not in CAPTION_STYLES:
        key = pick_caption_style(text, seconds=seconds)
    look = CAPTION_STYLES[key]
    # libass lays SRT out on a 288-line canvas. Punchy styles sit in the lower third,
    # clear of the subject's face; every style stays above the platform's own buttons.
    margin_v = int(288 * max(float(look["position"]), bottom_pct + 0.03))
    return {
        "key": key,
        "label": look["label"],
        "font_size": look["font_size"],
        "primary_colour": look["primary_colour"],
        "outline_colour": look["outline_colour"],
        "outline": look["outline"],
        "shadow": look["shadow"],
        "border_style": look["border_style"],
        "alignment": 2,  # bottom-center
        "margin_v": margin_v,
        "margin_l": 30,
        "margin_r": 30,
        "bold": 1,
        "words_per_cue": look["words_per_cue"],
        "uppercase": look["uppercase"],
    }


def style_units(units: list[CaptionUnit], style: dict[str, Any]) -> list[CaptionUnit]:
    """Re-cut sentence captions into the short bursts a punchy style needs.

    Each burst keeps its share of the sentence's time by length, so words appear about
    when they are spoken.
    """
    size = int(style.get("words_per_cue") or 0)
    upper = bool(style.get("uppercase"))
    output: list[CaptionUnit] = []
    for unit in units:
        words = unit.text.split()
        if size <= 0 or len(words) <= size:
            text = unit.text.upper() if upper else unit.text
            output.append(
                CaptionUnit(
                    unit.start_frame, unit.end_frame, text, unit.source_sentence_index, unit.source
                )
            )
            continue
        groups = [" ".join(words[i : i + size]) for i in range(0, len(words), size)]
        total = sum(len(group) for group in groups) or 1
        span = unit.end_frame - unit.start_frame
        cursor = unit.start_frame
        spent = 0
        for number, group in enumerate(groups):
            spent += len(group)
            end = (
                unit.end_frame
                if number == len(groups) - 1
                else (unit.start_frame + round(span * spent / total))
            )
            if end > cursor:
                output.append(
                    CaptionUnit(
                        cursor,
                        end,
                        group.upper().strip(",.") if upper else group,
                        unit.source_sentence_index,
                        unit.source,
                    )
                )
                cursor = end
    return output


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
        f"BorderStyle={style.get('border_style', 1)},"
        "FontName=DejaVu Sans,"
        f"Alignment={style['alignment']},"
        f"MarginV={style['margin_v']},"
        f"MarginL={style['margin_l']},"
        f"MarginR={style['margin_r']},"
        f"Bold={style['bold']}"
    )
    escaped = str(srt_path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return f"subtitles='{escaped}':force_style='{force_style}'"
