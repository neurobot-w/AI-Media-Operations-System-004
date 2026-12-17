"""Agent 7 — Rendering & Packaging (LangGraph `rendering`).

Extends the Phase 7 FFmpeg foundation (``FFmpegVideoProcessor`` — no second
engine): builds the adaptive vertical graph from the chosen adaptation plan,
renders ``preview`` / ``clip`` / ``platform_final`` modes, validates the
output with ffprobe + a full decode **before** anything is marked complete,
and assembles the per-clip package (video, cover, SRT, VTT, caption, title,
hashtags, CTA, rights manifest, QC report).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.shorts.captions import (
    CaptionUnit,
    audio_trim_fade_chain,
    burn_in_chain,
    caption_style,
    style_units,
    write_caption_files,
)
from app.shorts.errors import ShortsWorkflowError
from app.shorts.platforms import PlatformCopy
from app.shorts.story import Story
from app.shorts.vertical import AdaptationPlan, build_video_chains
from app.video.processing import FFmpegVideoProcessor

MODE_PRESET = {
    "preview": ("veryfast", 30),
    "clip": ("medium", 20),
    "platform_final": ("medium", 18),
}


@dataclass
class RenderOutcome:
    mode: str
    video_path: Path
    cover_path: Path | None
    caption_files: dict[str, str]
    probe: dict[str, Any]
    decode: dict[str, Any]
    package: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "video_path": str(self.video_path),
            "cover_path": str(self.cover_path) if self.cover_path else None,
            "caption_files": self.caption_files,
            "probe": self.probe,
            "decode": self.decode,
            "package": self.package,
            "warnings": self.warnings,
        }


def _encode_args(mode: str, fps_num: int, fps_den: int) -> list[str]:
    preset, crf = MODE_PRESET.get(mode, MODE_PRESET["clip"])
    return [
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-r",
        f"{fps_num}/{fps_den}",
    ]


def _feed_source(trim_prefix: str, chain: str) -> str:
    """Join the trimmed source to a chain, splitting it when the chain reads it twice.

    A filter pad can be consumed once; the blurred-background layout reads the source
    for both the background and the foreground.
    """
    uses = chain.count("[sw]")
    if uses <= 1:
        return trim_prefix + chain
    labels = [f"sw{n}" for n in range(uses)]
    for label in labels:
        chain = chain.replace("[sw]", f"[{label}]", 1)
    split = f"[sw]split={uses}" + "".join(f"[{label}]" for label in labels) + ";"
    return trim_prefix + split + chain


def render_vertical(
    processor: FFmpegVideoProcessor,
    settings: Settings,
    *,
    source_path: Path,
    window: tuple[float, float],
    plan: AdaptationPlan,
    story: Story,
    caption_units: list[CaptionUnit],
    profile_spec: dict[str, Any],
    platform_copy: PlatformCopy,
    mode: str,
    work_dir: Path,
    fps_num: int = 30,
    fps_den: int = 1,
    target_width: int | None = None,
    target_height: int | None = None,
    progress: Any = None,
    cancellation_event: Any = None,
) -> RenderOutcome:
    """Render one vertical short and validate it before returning."""
    if mode not in MODE_PRESET:
        raise ShortsWorkflowError(f"Unknown render mode {mode!r}.", code="invalid_mode")
    executable = processor._require_ffmpeg()  # noqa: SLF001 - Phase 7 foundation
    work_dir.mkdir(parents=True, exist_ok=True)
    target_w = target_width or settings.shorts_default_width
    target_h = target_height or settings.shorts_default_height
    start_s, end_s = window
    if end_s <= start_s:
        raise ShortsWorkflowError("Empty render window.", code="empty_window")

    probe = processor.probe(source_path)
    video_meta = probe.get("video") or {}
    source_w = int(video_meta.get("width") or 1920)
    source_h = int(video_meta.get("height") or 1080)
    has_audio = bool((probe.get("audio") or {}).get("codec"))

    def _cancelled() -> bool:
        return bool(cancellation_event is not None and cancellation_event.is_set())

    if _cancelled():
        raise ShortsWorkflowError("Render cancelled.", status_code=409, code="cancelled")

    # ---------------------------------------------------------- video passes
    chains = build_video_chains(
        plan,
        source_width=source_w,
        source_height=source_h,
        target_width=target_w,
        target_height=target_h,
        duration_seconds=end_s - start_s,
        source_label="sw",
    )
    trim_prefix = f"[0:v]trim=start={start_s:.3f}:end={end_s:.3f},setpts=PTS-STARTPTS[sw];"
    segment_paths: list[Path] = []
    total_passes = len(chains) + 1
    for index, (_name, chain) in enumerate(chains):
        if _cancelled():
            raise ShortsWorkflowError("Render cancelled.", status_code=409, code="cancelled")
        segment = work_dir / f"segment-{index:02d}.mp4"
        # chain entries are complete graphs (they may contain internal ';')
        graph = _feed_source(trim_prefix, chain[0])
        command = [
            executable,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-i",
            str(source_path),
            "-filter_complex",
            graph,
            "-map",
            "[v]",
            *_encode_args(mode, fps_num, fps_den),
            "-an",
            str(segment),
        ]
        processor._run(  # noqa: SLF001 - Phase 7 foundation
            command,
            timeout_seconds=max(300, int((end_s - start_s) * 12)),
            progress=None,
            expected_duration_seconds=end_s - start_s,
            cancellation_event=cancellation_event,
        )
        segment_paths.append(segment)
        if progress is not None:
            progress(0.1 + 0.5 * (index + 1) / total_passes)

    if not segment_paths:
        raise ShortsWorkflowError("No render chains produced.", code="empty_render")

    if len(segment_paths) == 1:
        video_master = segment_paths[0]
    else:
        list_file = work_dir / "concat.txt"
        list_file.write_text(
            "".join(f"file '{p.resolve()}'\n" for p in segment_paths), encoding="utf-8"
        )
        video_master = work_dir / "master.mp4"
        concat_cmd = [
            executable,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-c",
            "copy",
            str(video_master),
        ]
        processor._run(  # noqa: SLF001
            concat_cmd,
            timeout_seconds=300,
            expected_duration_seconds=end_s - start_s,
            cancellation_event=cancellation_event,
        )

    # ------------------------------------------------------ packaging pass
    caption_dir = work_dir / "captions"
    srt_path = None
    caption_files: dict[str, str] = {}
    style = caption_style(
        profile_spec, text=" ".join(unit.text for unit in caption_units), seconds=end_s - start_s
    )
    if caption_units:
        caption_files = write_caption_files(
            style_units(caption_units, style),
            fps_num=fps_num,
            fps_den=fps_den,
            output_dir=caption_dir,
            stem="captions",
        )
        srt_path = Path(caption_files["srt"])

    burn = srt_path is not None and processor._has_filter("subtitles")  # noqa: SLF001
    final_path = work_dir / "output.mp4"

    packaging_parts: list[str] = []
    if burn and srt_path is not None:
        packaging_parts.append("[0:v]" + burn_in_chain(srt_path, style) + "[vout]")
    else:
        packaging_parts.append("[0:v]null[vout]")

    audio_graph = ""
    if has_audio:
        audio_graph = ";" + audio_trim_fade_chain(start_s, end_s, input_label="1:a")
    else:
        audio_graph = (
            ";anullsrc=channel_layout=stereo:sample_rate=48000,"
            f"atrim=0:{end_s - start_s:.3f},asetpts=PTS-STARTPTS[a]"
        )

    packaging_cmd = [
        executable,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-i",
        str(video_master),
        "-i",
        str(source_path),
        "-filter_complex",
        "".join(packaging_parts) + audio_graph,
        "-map",
        "[vout]",
        "-map",
        "[a]",
        *_encode_args(mode, fps_num, fps_den),
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(final_path),
    ]
    if progress is not None:
        progress(0.7)
    processor._run(  # noqa: SLF001
        packaging_cmd,
        timeout_seconds=max(300, int((end_s - start_s) * 12)),
        expected_duration_seconds=end_s - start_s,
        cancellation_event=cancellation_event,
    )

    # ------------------------------------------------- validation (required)
    out_probe = processor.probe(final_path)
    decode = processor.decode_check(final_path)
    _validate_output(out_probe, decode, window=(start_s, end_s), target=(target_w, target_h))
    if progress is not None:
        progress(0.85)

    # ---------------------------------------------------------------- cover
    cover_path: Path | None = None
    try:
        cover_path = processor.extract_frame(final_path, 0.4, work_dir / "cover.png")
    except Exception:  # noqa: BLE001 - cover failure never blocks the video
        cover_path = None

    warnings: list[str] = []
    if not burn:
        warnings.append("subtitles filter unavailable; soft captions only")
    if mode == "preview":
        warnings.append("preview render — not for platform upload")

    outcome = RenderOutcome(
        mode=mode,
        video_path=final_path,
        cover_path=cover_path,
        caption_files=caption_files,
        probe=out_probe,
        decode=decode,
        warnings=warnings,
    )
    _write_package(outcome, story=story, platform_copy=platform_copy, work_dir=work_dir)
    if progress is not None:
        progress(1.0)
    return outcome


def _validate_output(
    probe: dict[str, Any],
    decode: dict[str, Any],
    *,
    window: tuple[float, float],
    target: tuple[int, int],
) -> None:
    video = probe.get("video") or {}
    errors: list[str] = []
    if video.get("codec") not in {"h264", "avc1"}:
        errors.append(f"unexpected video codec {video.get('codec')}")
    if (video.get("width"), video.get("height")) != target:
        errors.append(
            f"resolution {video.get('width')}x{video.get('height')} != {target[0]}x{target[1]}"
        )
    expected = window[1] - window[0]
    actual = float(video.get("duration_seconds") or 0.0)
    if abs(actual - expected) > max(1.0, expected * 0.12):
        errors.append(f"duration {actual:.2f}s != expected {expected:.2f}s")
    if not (probe.get("audio") or {}).get("codec"):
        errors.append("missing audio stream")
    if isinstance(decode, dict) and decode.get("errors"):
        errors.append(f"decode errors: {decode['errors']}")
    if errors:
        raise ShortsWorkflowError(
            "Vertical output failed validation: " + "; ".join(errors),
            status_code=500,
            code="output_validation_failed",
        )


def _write_package(
    outcome: RenderOutcome,
    *,
    story: Story,
    platform_copy: PlatformCopy,
    work_dir: Path,
) -> None:
    package = {
        "video": str(outcome.video_path),
        "cover": str(outcome.cover_path) if outcome.cover_path else None,
        "srt": outcome.caption_files.get("srt"),
        "vtt": outcome.caption_files.get("vtt"),
        "title": platform_copy.title,
        "caption": platform_copy.caption,
        "hashtags": list(platform_copy.hashtags),
        "cta": platform_copy.cta,
        "hooks": [
            {"text": hook.text, "source": hook.source, "quote_verified": hook.quote_verified}
            for hook in story.hook_alternatives
        ],
        "story_duration_seconds": story.duration_seconds,
        "warnings": outcome.warnings,
    }
    package_path = work_dir / "package.json"
    package_path.write_text(json.dumps(package, indent=2), encoding="utf-8")
    outcome.package = package
