"""Quality analysis for rendered documentary outputs (automated, advisory).

Every check is measured with FFprobe/FFmpeg — never asserted. Findings feed
the review center; they never approve anything by themselves: final approval
requires an explicit human decision.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.video.processing import FFmpegVideoProcessor, RenderProfileSpec, VideoProcessingError
from app.video.subtitles import SubtitleValidationResult
from app.video.timeline import CompiledRenderPlan, Finding

# Thresholds (conservative, documentary-focused)
MIN_MEAN_VOLUME_DB = -45.0
MAX_MEAN_VOLUME_DB = -8.0
MAX_MAX_VOLUME_DB = -0.1  # clipping marker (above this = near 0 dBFS)
BLACK_FRAME_MIN_SECONDS = 1.0
SILENCE_MIN_SECONDS = 4.0
FROZEN_MIN_SECONDS = 8.0
MIN_SUBTITLE_COVERAGE = 0.4  # fraction of narration span covered by subtitles
# More of the film than this on a black screen is a fault, not a style.
MAX_BLACK_SHARE = 0.06
# Captions are short phrases: an average above this means sentences are on screen.
MAX_AVERAGE_CAPTION_WORDS = 8.0


@dataclass
class QualityAnalysis:
    ok: bool = True
    findings: list[Finding] = field(default_factory=list)
    measurements: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "findings": [f.to_dict() for f in self.findings],
            "measurements": self.measurements,
        }


def _finding(
    severity: str, category: str, code: str, message: str, evidence: dict[str, Any] | None = None
) -> Finding:
    return Finding(
        severity=severity,
        category=category,
        code=code,
        message=message,
        evidence=evidence or {},
    )


def analyze_render(
    *,
    processor: FFmpegVideoProcessor,
    output_path: Path,
    profile: RenderProfileSpec,
    plan: CompiledRenderPlan,
    validation: dict[str, Any],
    subtitle_validation: SubtitleValidationResult | None,
    settings: Settings,
    full_decode: bool = True,
    cancellation_event: Any | None = None,
) -> QualityAnalysis:
    """Run the full automated QC battery against a rendered file."""
    analysis = QualityAnalysis()
    analysis.measurements["validation"] = {
        key: value for key, value in validation.items() if key != "probe"
    }
    probe = validation.get("probe") or {}
    # ffprobe embeds the absolute file path; never persist it in QA reports.
    analysis.measurements["probe"] = {k: v for k, v in probe.items() if k != "path"}

    if not validation.get("ok"):
        for error in validation.get("errors") or []:
            analysis.findings.append(
                _finding("critical", "technical", "validation_failed", str(error))
            )

    video = probe.get("video") or {}
    audio = probe.get("audio") or {}

    # structural expectations
    if video.get("width") and video.get("width") != profile.width:
        analysis.findings.append(
            _finding(
                "critical",
                "technical",
                "resolution_mismatch",
                f"Rendered width {video['width']} != profile width {profile.width}.",
            )
        )
    if video.get("height") and video.get("height") != profile.height:
        analysis.findings.append(
            _finding(
                "critical",
                "technical",
                "resolution_mismatch",
                f"Rendered height {video['height']} != profile height {profile.height}.",
            )
        )
    if video.get("fps") and abs(float(video["fps"]) - profile.fps) > 0.05:
        analysis.findings.append(
            _finding(
                "warning",
                "technical",
                "fps_mismatch",
                f"Rendered fps {video['fps']} != profile fps {profile.fps}.",
            )
        )
    if video.get("codec") and video["codec"] not in {"h264", "hevc", "prores"}:
        analysis.findings.append(
            _finding(
                "warning",
                "technical",
                "unexpected_codec",
                f"Unexpected video codec '{video['codec']}'.",
            )
        )
    if not audio or audio.get("codec") is None:
        analysis.findings.append(
            _finding("critical", "audio", "missing_audio", "Rendered file has no audio stream.")
        )

    if cancellation_event is not None and cancellation_event.is_set():
        analysis.ok = False
        return analysis

    # full decode check (validation already ran it; re-run only if asked)
    if full_decode and not (validation.get("decode") or {}).get("ok"):
        decode = processor.decode_check(output_path)
        analysis.measurements["decode"] = decode
        if not decode["ok"]:
            analysis.findings.append(
                _finding(
                    "critical",
                    "technical",
                    "decode_errors",
                    "Full decode found errors.",
                    {"errors": decode.get("errors", [])[:5]},
                )
            )

    # content detectors
    black_segments = processor.detect_black_frames(output_path)
    analysis.measurements["black_segments"] = black_segments
    long_black = [
        s for s in black_segments if s.get("duration_seconds", 0) >= BLACK_FRAME_MIN_SECONDS
    ]
    if long_black:
        analysis.findings.append(
            _finding(
                "warning",
                "visual",
                "black_frames",
                f"{len(long_black)} black segment(s) of at least "
                f"{BLACK_FRAME_MIN_SECONDS}s detected.",
                {"segments": long_black[:5]},
            )
        )
    black_total = sum(float(s.get("duration_seconds") or 0) for s in black_segments)
    analysis.measurements["black_seconds"] = round(black_total, 2)
    if plan.duration_seconds and black_total / plan.duration_seconds > MAX_BLACK_SHARE:
        analysis.findings.append(
            _finding(
                "critical",
                "visual",
                "too_much_black",
                f"{black_total:.0f}s of the film ({black_total / plan.duration_seconds:.0%}) is a "
                "black screen. Scenes need pictures, film or motion graphics there.",
                {"seconds": round(black_total, 2), "segments": len(black_segments)},
            )
        )

    # words that were never meant for the viewer
    from app.core.spoken_text import directions_in

    leaked = [d for segment in plan.subtitles for d in directions_in(segment.text)]
    if leaked:
        analysis.findings.append(
            _finding(
                "critical",
                "editorial",
                "editor_notes_in_narration",
                f"{len(leaked)} editor note(s) are spoken or captioned, for example "
                f"\u201c{leaked[0][:90]}\u201d. Remove them from the script and re-record.",
                {"examples": leaked[:5]},
            )
        )
    if plan.subtitles:
        average = sum(len(s.text.split()) for s in plan.subtitles) / len(plan.subtitles)
        analysis.measurements["caption_average_words"] = round(average, 1)
        if average > MAX_AVERAGE_CAPTION_WORDS:
            analysis.findings.append(
                _finding(
                    "critical",
                    "subtitle",
                    "captions_too_long",
                    f"Captions average {average:.1f} words; they should be short phrases "
                    f"(about five words). Regenerate the subtitles.",
                )
            )

    frozen_segments = processor.detect_frozen_frames(output_path)
    analysis.measurements["frozen_segments"] = frozen_segments
    long_frozen = [
        s for s in frozen_segments if (s.get("duration_seconds") or 0) >= FROZEN_MIN_SECONDS
    ]
    if long_frozen:
        analysis.findings.append(
            _finding(
                "warning",
                "visual",
                "frozen_frames",
                f"{len(long_frozen)} frozen segment(s) of at least {FROZEN_MIN_SECONDS}s detected.",
                {"segments": long_frozen[:5]},
            )
        )

    levels = processor.measure_audio_levels(output_path)
    analysis.measurements["audio_levels"] = levels
    mean_volume = levels.get("mean_volume_db")
    max_volume = levels.get("max_volume_db")
    if mean_volume is not None and mean_volume < MIN_MEAN_VOLUME_DB:
        analysis.findings.append(
            _finding(
                "warning",
                "audio",
                "audio_too_quiet",
                f"Mean volume {mean_volume:.1f} dBFS is below {MIN_MEAN_VOLUME_DB:.0f} dBFS.",
            )
        )
    if mean_volume is not None and mean_volume > MAX_MEAN_VOLUME_DB:
        analysis.findings.append(
            _finding(
                "warning",
                "audio",
                "audio_too_loud",
                f"Mean volume {mean_volume:.1f} dBFS exceeds {MAX_MEAN_VOLUME_DB:.0f} dBFS.",
            )
        )
    if max_volume is not None and max_volume >= MAX_MAX_VOLUME_DB:
        analysis.findings.append(
            _finding(
                "warning",
                "audio",
                "audio_clipping",
                f"Peak volume {max_volume:.1f} dBFS is at/above full scale.",
            )
        )

    silence_segments = processor.detect_silence(output_path)
    analysis.measurements["silence_segments"] = silence_segments
    long_silence = [
        s for s in silence_segments if s.get("duration_seconds", 0) >= SILENCE_MIN_SECONDS
    ]
    # narration gap at the tail of the film is expected only if the plan has
    # no audio after that point — flag but keep it a warning.
    if long_silence:
        analysis.findings.append(
            _finding(
                "warning",
                "audio",
                "long_silence",
                f"{len(long_silence)} silent run(s) of at least {SILENCE_MIN_SECONDS}s detected.",
                {"segments": long_silence[:5]},
            )
        )

    # subtitles
    if subtitle_validation is not None:
        analysis.measurements["subtitles"] = subtitle_validation.to_dict()
        for issue in subtitle_validation.issues:
            analysis.findings.append(
                _finding(
                    issue.severity,
                    "subtitle",
                    issue.code,
                    issue.message,
                    {"segment_id": issue.segment_id},
                )
            )

    # style adherence to the production profile, when the project uses one
    style = (profile.settings or {}).get("style_profile")
    if isinstance(style, dict) and style.get("observed") and full_decode:
        try:
            from app.reference.qc import style_report

            report = style_report(output_path, style, cancel=cancellation_event)
        except Exception as exc:  # noqa: BLE001 - style QC never blocks a render
            analysis.measurements["style_adherence"] = {"error": type(exc).__name__}
        else:
            analysis.measurements["style_adherence"] = report
            for row in report["dimensions"]:
                if row["score"] is not None and row["score"] < 50:
                    analysis.findings.append(
                        _finding(
                            "warning",
                            "style",
                            "style_profile_drift",
                            f"{row['dimension']}: {row['note'] or 'far from the profile'} "
                            f"(score {row['score']}).",
                            {"target": row["target"], "measured": row["measured"]},
                        )
                    )

    # plan-level findings from the compiler (already validated, carry them over)
    for finding in plan.findings:
        if finding.severity == "critical":
            analysis.findings.append(finding)

    analysis.ok = not any(f.severity == "critical" for f in analysis.findings)
    return analysis


def build_qa_report_payload(
    *,
    analysis: QualityAnalysis,
    plan: CompiledRenderPlan,
    profile: RenderProfileSpec,
    validation: dict[str, Any],
) -> dict[str, Any]:
    """Assemble the QA report document persisted for the review center."""
    counts = {"critical": 0, "warning": 0, "info": 0}
    for finding in analysis.findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
    return {
        "status": "passed" if analysis.ok else "failed",
        "checks": {
            "structure_valid": not any(
                f.code in {"resolution_mismatch", "fps_mismatch", "missing_audio"}
                and f.severity == "critical"
                for f in analysis.findings
            ),
            "decode_ok": bool((validation.get("decode") or {}).get("ok", True)),
            "duration_ok": not any(f.code == "validation_failed" for f in analysis.findings),
            "black_frames_ok": not any(
                f.code in {"black_frames", "too_much_black"} for f in analysis.findings
            ),
            "narration_clean": not any(
                f.code == "editor_notes_in_narration" for f in analysis.findings
            ),
            "frozen_frames_ok": not any(f.code == "frozen_frames" for f in analysis.findings),
            "audio_levels_ok": not any(
                f.code in {"audio_too_quiet", "audio_too_loud", "audio_clipping", "long_silence"}
                and f.severity == "critical"
                for f in analysis.findings
            ),
            "subtitles_ok": not any(
                f.category == "subtitle" and f.severity == "critical" for f in analysis.findings
            ),
        },
        "metrics": analysis.measurements,
        "finding_counts": counts,
        "profile": {
            "key": profile.key,
            "width": profile.width,
            "height": profile.height,
            "fps": profile.fps,
            "video_codec": profile.video_codec,
            "audio_codec": profile.audio_codec,
            "crf": profile.crf,
            "preset": profile.preset,
        },
        "timeline": {
            "duration_frames": plan.duration_frames,
            "duration_seconds": plan.duration_seconds,
            "fps_num": plan.fps_num,
            "fps_den": plan.fps_den,
            "clip_count": len(plan.video_segments),
            "audio_clip_count": len(plan.audio_clips),
            "subtitle_count": len(plan.subtitles),
            "chapter_count": len(plan.chapters),
        },
        "automated_recommendation": "ready_for_review" if analysis.ok else "blocked",
    }


def agent_finding_to_dict(finding: Finding) -> dict[str, Any]:
    return finding.to_dict()


def merge_findings(*groups: list[Finding]) -> list[Finding]:
    merged: list[Finding] = []
    seen: set[tuple[str, str, str]] = set()
    for group in groups:
        for finding in group:
            key = (finding.severity, finding.code, finding.message)
            if key in seen:
                continue
            seen.add(key)
            merged.append(finding)
    severity_order = {"critical": 0, "warning": 1, "info": 2}
    merged.sort(key=lambda f: (severity_order.get(f.severity, 3), f.code))
    return merged


def analysis_from_findings(
    findings: list[Finding], measurements: dict[str, Any]
) -> QualityAnalysis:
    return QualityAnalysis(
        ok=not any(f.severity == "critical" for f in findings),
        findings=findings,
        measurements=measurements,
    )


def safe_analysis(processor: FFmpegVideoProcessor, path: Path) -> dict[str, Any]:
    """Wrap probe so QA never crashes on unreadable files."""
    try:
        info = processor.probe(path)
        return {"ok": True, "probe": {k: v for k, v in info.items() if k != "raw"}}
    except VideoProcessingError as exc:
        return {"ok": False, "error": str(exc)}
