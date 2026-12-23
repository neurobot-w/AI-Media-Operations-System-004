"""Automated checks on a rendered section and on the finished documentary.

Every finding says what is wrong, where, and what would fix it. ``fail`` findings
block one-click approval (a person can still approve with an explicit override);
``warn`` findings are for the reviewer's judgement.
"""

from __future__ import annotations

import json
import re
import shutil
import statistics
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from app.reference import analyzer

# Failures that no acknowledgement can approve: a black picture, narration that reads out
# template text, a picture with no rights record, a section of the wrong length.
BLOCKING = frozenset({
    "black_frames", "spoken_template_text", "frame_count",
    "rights_not_declared", "rights_incomplete", "asset_not_stored",
    "too_much_text", "scene_spec_invalid", "text_dominates_film",
})  # fmt: skip
TEXT_KINDS = frozenset({"statement", "name", "quote", "versions"})
# Words alone on screen: at most a quarter of any one section, and a tenth of the film,
# so text is used where it is needed (a quote, the one number that matters), not in
# every section.
TEXT_LIMIT = 0.25
FILM_TEXT_LIMIT = 0.10
# Real pictures and footage should carry the film; graphics illustrate between them.
PICTURE_KINDS = frozenset({"still", "photo", "parallax", "annotated", "footage", "web_clip",
                           "evidence_board", "collage", "headline", "map_route", "document"})
MIN_PICTURE_SHARE = 0.4
LONGEST_GRAPHIC_SECONDS = 8.0
DEVICE_LIMIT = 0.6
# Findings a person has to judge: no measurement can settle them.
HUMAN = frozenset({"identity_unverified", "script_not_verified", "instruction_not_applied"})
# What fixes each finding, as a revision request the studio can send in one click. Only
# requests the revision parser understands are listed; a finding with none needs a person.
REPAIRS: dict[str, dict[str, str]] = {
    "too_much_text": {"instruction": "too much text", "scope": "storyboard"},
    "text_heavy": {"instruction": "too much text", "scope": "storyboard"},
    "repeated_device": {"instruction": "vary the visual treatments", "scope": "storyboard"},
    "repeated_asset": {"instruction": "different pictures", "scope": "assets"},
    "black_frames": {"instruction": "different pictures", "scope": "assets"},
    "no_picture_found": {"instruction": "different pictures", "scope": "assets"},
    "too_few_pictures": {"instruction": "different pictures", "scope": "assets"},
    "graphic_held_long": {"instruction": "vary the visual treatments", "scope": "storyboard"},
    "frozen_picture": {"instruction": "different pictures", "scope": "assets"},
    "identity_unverified": {"instruction": "different pictures", "scope": "assets"},
    "rights_incomplete": {"instruction": "different pictures", "scope": "assets"},
    "music_masks_voice": {"instruction": "quieter music", "scope": "audio"},
    "audio_peak": {"instruction": "fewer sound effects", "scope": "audio"},
    "style_editorial_rhythm": {"instruction": "slower", "scope": "storyboard"},
    "style_transition_mix": {"instruction": "straight cuts only", "scope": "storyboard"},
}
STATES = ("PASS", "WARNING", "NEEDS_REPAIR", "BLOCKED", "HUMAN_REVIEW_REQUIRED")


def qa_state(findings: list[dict[str, Any]]) -> dict[str, Any]:
    """One state for a report, and why.

    BLOCKED: a failure with no automatic repair (or a hard-gate code) stands.
    NEEDS_REPAIR: every failure has a targeted repair the studio can run.
    HUMAN_REVIEW_REQUIRED: nothing fails, but a finding needs a person's judgement.
    WARNING / PASS: only warnings, or nothing.
    """
    fails = [f for f in findings if f.get("severity") == "fail"]
    warns = [f for f in findings if f.get("severity") == "warn"]
    if fails:
        unrepairable = [f["code"] for f in fails if f["code"] not in REPAIRS]
        if unrepairable:
            return {"state": "BLOCKED", "because": sorted(set(unrepairable))}
        return {"state": "NEEDS_REPAIR", "because": sorted({f["code"] for f in fails})}
    human = sorted({f["code"] for f in warns if f["code"] in HUMAN})
    if human:
        return {"state": "HUMAN_REVIEW_REQUIRED", "because": human}
    if warns:
        return {"state": "WARNING", "because": sorted({f["code"] for f in warns})}
    return {"state": "PASS", "because": []}


def creative_review(storyboard: dict[str, Any]) -> dict[str, Any]:
    """Measurements of the plan a viewer would feel: text, variety, motion, sound cues."""
    shots = storyboard.get("shots") or []
    frames = int(storyboard.get("frames") or 0) or 1
    by_kind: dict[str, int] = {}
    for shot in shots:
        by_kind[shot["kind"]] = by_kind.get(shot["kind"], 0) + int(shot["frames"])
    text = sum(v for k, v in by_kind.items() if k in TEXT_KINDS)
    real = sum(v for k, v in by_kind.items() if k in {"still", "photo", "parallax", "annotated",
                                                      "footage"})  # fmt: skip
    moves = [str((s.get("direction") or {}).get("camera") or "own") for s in shots]
    transitions = [str(s.get("transition_in") or "cut") for s in shots]
    top = max(by_kind.items(), key=lambda kv: kv[1], default=("", 0))
    return {
        "text_share": round(text / frames, 3),
        "real_picture_share": round(real / frames, 3),
        "distinct_treatments": len(by_kind),
        "most_used_treatment": {"kind": top[0], "share": round(top[1] / frames, 3)},
        "camera_moves": {m: moves.count(m) for m in sorted(set(moves))},
        "transitions": {t: transitions.count(t) for t in sorted(set(transitions))},
        "plan_repairs": len(storyboard.get("repairs") or []),
    }


def blocking(findings: list[dict[str, Any]]) -> list[str]:
    """Codes of failing findings that cannot be acknowledged away."""
    return sorted(
        {f["code"] for f in findings if f.get("severity") == "fail" and f["code"] in BLOCKING}
    )


def _finding(code: str, severity: str, area: str, message: str, fix: str) -> dict[str, Any]:
    return {"code": code, "severity": severity, "area": area, "message": message, "fix": fix}


def probe_video(path: Path) -> dict[str, Any]:
    done = subprocess.run(  # noqa: S603
        [
            shutil.which("ffprobe") or "ffprobe", "-v", "error", "-count_frames",
            "-select_streams", "v:0", "-show_entries",
            "stream=nb_read_frames,r_frame_rate,width,height,codec_name", "-of", "json", str(path),
        ],
        capture_output=True, text=True, timeout=600, check=False,
    )  # fmt: skip
    try:
        stream = json.loads(done.stdout)["streams"][0]
    except (ValueError, KeyError, IndexError):
        return {}
    num, _, den = str(stream.get("r_frame_rate") or "0/1").partition("/")
    return {
        "frames": int(stream.get("nb_read_frames") or 0),
        "fps": round(float(num) / float(den or 1), 3) if float(den or 1) else 0.0,
        "width": stream.get("width"),
        "height": stream.get("height"),
        "codec": stream.get("codec_name"),
    }


def detect(path: Path) -> dict[str, Any]:
    """Black stretches and frozen picture, measured on every frame by FFmpeg.

    A dark frame is not a defect when something moves on it: the reference films put
    silhouettes, maps and diagrams on black. Only a black stretch where nothing moves
    (an empty frame, or a still line of text on black) counts as black.
    """
    done = subprocess.run(  # noqa: S603
        [
            shutil.which("ffmpeg") or "ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
            "-vf", "blackdetect=d=0.3:pix_th=0.07,freezedetect=n=0.002:d=7", "-an",
            "-f", "null", "-",
        ],
        capture_output=True, text=True, timeout=1800, check=False,
    )  # fmt: skip
    log = done.stderr
    stretches = [
        (float(a), float(b))
        for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", log)
    ]
    freezes = [float(x) for x in re.findall(r"freeze_duration: ([\d.]+)", log)]
    still = [(a, b) for a, b in stretches if not moving(path, a, b)]
    return {
        "black_seconds": round(sum(b - a for a, b in still), 3),
        "dark_with_motion_seconds": round(sum(b - a for a, b in stretches) - sum(
            b - a for a, b in still), 3),
        "longest_freeze_seconds": max(freezes, default=0),
    }


def moving(path: Path, start: float, end: float) -> bool:
    """Whether anything moves on screen between two times.

    Frames are compared at 10 per second on a 160x90 grey copy. Something moves when, in
    most consecutive pairs, a few pixels change by more than a small step: a drifting
    graphic does, a fade or a still caption on black does not.
    """
    if end - start <= 0:
        return False
    done = subprocess.run(  # noqa: S603
        [
            shutil.which("ffmpeg") or "ffmpeg", "-hide_banner", "-nostats", "-v", "error",
            "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(path),
            "-vf", "fps=10,scale=160:90,format=gray", "-an", "-f", "rawvideo", "-",
        ],
        capture_output=True, timeout=600, check=False,
    )  # fmt: skip
    data = np.frombuffer(done.stdout, dtype=np.uint8)
    count = data.size // (160 * 90)
    if count < 2:
        return False
    frames = data[: count * 160 * 90].reshape(count, 90, 160).astype(np.int16)
    diffs = np.abs(np.diff(frames, axis=0))
    changed = (diffs > 12).mean(axis=(1, 2))
    lit = (frames[1:] > 40).mean(axis=(1, 2))
    # A uniform fade lifts or lowers every pixel the same way; motion changes some of them.
    active = (changed > 0.0015) & (changed < 0.9) & (lit > 0.001)
    return bool(active.mean() >= 0.5)


def check_section(
    *,
    picture: Path,
    mix: Path,
    storyboard: dict[str, Any],
    assets: list[dict[str, Any]],
    audio: dict[str, Any],
    profile: dict[str, Any] | None,
    opening: dict[str, Any],
    failures: list[dict[str, Any]],
    directives: dict[str, Any],
    targets: dict[str, float],
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    frames, fps = int(storyboard["frames"]), int(storyboard["fps"])
    seconds = frames / fps
    shots = storyboard["shots"]

    # ---- picture
    probe = probe_video(picture)
    if probe.get("frames") != frames:
        findings.append(_finding(
            "frame_count", "fail", "visual",
            f"The picture has {probe.get('frames')} frames; the section must be exactly {frames}.",
            "Render the section again; if it repeats, the shot durations do not sum to the "
            "section length.",
        ))  # fmt: skip
    if probe.get("fps") and abs(float(probe["fps"]) - fps) > 0.01:
        findings.append(_finding(
            "frame_rate", "fail", "visual", f"Frame rate is {probe['fps']}, expected {fps}.",
            "Render again at the production frame rate.",
        ))  # fmt: skip
    seen = detect(picture)
    if seen["black_seconds"] > max(0.06 * seconds, 0.6):
        findings.append(_finding(
            "black_frames", "fail", "visual",
            f"{seen['black_seconds']} s of the section is black.",
            "A shot has no picture: replace its asset or change the shot to a graphic.",
        ))  # fmt: skip
    if seen["longest_freeze_seconds"] >= 9:
        findings.append(_finding(
            "frozen_picture", "warn", "visual",
            f"The picture does not move for {seen['longest_freeze_seconds']} s.",
            "Add a second picture or a graphic for that sentence.",
        ))  # fmt: skip
    typography = sum(s["frames"] for s in shots if s["kind"] in TEXT_KINDS)
    nothing_real = not any(s["kind"] in PICTURE_KINDS for s in shots)
    if nothing_real and typography:
        findings.append(_finding(
            "no_picture_found", "warn", "visual",
            "No picture or clip that fits this section was found, so it shows the "
            "narrator's words as motion graphics.",
            "Add a picture or clip under Your material, or request “different pictures”.",
        ))  # fmt: skip
    elif typography / frames > TEXT_LIMIT:
        findings.append(_finding(
            "too_much_text", "fail", "visual",
            f"{typography / frames:.0%} of the section is words on the screen (the limit is "
            f"{TEXT_LIMIT:.0%}); the reference film shows text cards in about one shot in ten.",
            "Run the repair: text cards give way to the pictures beside them.",
        ))  # fmt: skip
    pictures = sum(s["frames"] for s in shots if s["kind"] in PICTURE_KINDS)
    if pictures / frames < MIN_PICTURE_SHARE and seconds >= 10:
        findings.append(_finding(
            "too_few_pictures", "fail", "visual",
            f"Real pictures fill {pictures / frames:.0%} of the section (at least "
            f"{MIN_PICTURE_SHARE:.0%}); the rest is drawn graphics and text.",
            "Find more pictures for the people, places and objects this section names.",
        ))  # fmt: skip
    held = [
        s for s in shots
        if s["kind"] not in PICTURE_KINDS and s["frames"] / fps > LONGEST_GRAPHIC_SECONDS
    ]  # fmt: skip
    if held:
        findings.append(_finding(
            "graphic_held_long", "warn", "visual",
            f"A “{held[0]['kind']}” graphic stays on screen for "
            f"{held[0]['frames'] / fps:.1f} s; the reference films change picture every 3-6 s.",
            "Split the shot or add a picture for that sentence.",
        ))  # fmt: skip
    plan = storyboard.get("scene_plan") or {}
    if plan and not plan.get("valid", True):
        findings.append(_finding(
            "scene_spec_invalid", "fail", "visual",
            "The shot plan does not hold together: " + "; ".join(plan.get("problems", [])[:3]),
            "Render the section again; if it repeats, report the plan shown in the studio.",
        ))  # fmt: skip
    kinds = [s["kind"] for s in shots]
    for number in range(len(kinds) - 3):
        if len(set(kinds[number : number + 4])) == 1 and kinds[number] not in {"still", "footage"}:
            findings.append(_finding(
                "repeated_device", "warn", "visual",
                f"Four {kinds[number]} shots in a row from {shots[number]['shot_id']}.",
                "Vary the visual treatment for these sentences.",
            ))  # fmt: skip
            break
    if opening.get("repeated_assets"):
        findings.append(_finding(
            "repeated_asset", "fail", "continuity",
            f"Assets already shown earlier are used again: {opening['repeated_assets'][:3]}.",
            "Request a revision with “different pictures”.",
        ))  # fmt: skip
    for failure in failures:
        findings.append(_finding(
            failure["code"], failure.get("severity", "warn"), failure.get("area", "visual"),
            failure["message"], failure["fix"],
        ))  # fmt: skip

    # ---- audio
    loud = analyzer.loudness(mix, 0.0, seconds)
    levels = audio.get("levels", {})
    peak = loud.get("true_peak_dbfs")
    if peak is not None and peak > -0.5:
        findings.append(_finding(
            "audio_peak", "fail", "audio", f"The mix peaks at {peak} dBFS.",
            "Lower the loudest stem; effects on a narration peak are the usual cause.",
        ))  # fmt: skip
    gap = levels.get("voice_over_music_db")
    if gap is not None and gap < 10:
        findings.append(_finding(
            "music_masks_voice", "fail", "audio",
            f"Music sits only {gap} dB under the voice (needs at least 10 dB).",
            "Request a revision with “quieter music”.",
        ))  # fmt: skip
    if levels.get("speech_share", 1.0) < 0.25 and storyboard["segments"][0].get("sentence") is None:
        findings.append(_finding(
            "no_narration", "warn", "audio", "There is no narration in this section.",
            "Expected only at the very end of the film.",
        ))  # fmt: skip
    timing = {s["word_timing"] for s in shots}
    if timing & {"estimated"}:
        findings.append(_finding(
            "word_timing_estimated", "warn", "audio",
            "Word timing is estimated from sentence length, not measured: no speech-recognition "
            "model is installed on this worker.",
            "Install faster-whisper on the worker for measured word alignment.",
        ))  # fmt: skip

    # ---- sync
    sync_errors = []
    for segment in storyboard["segments"]:
        if segment.get("sentence") is None or segment["continues_from_previous"]:
            continue
        nearest = min(abs(s["start_seconds"] - segment["spoken_from"]) for s in shots)
        if nearest > 0.3 and segment["spoken_from"] > 0.3 and len(segment["merged"]) == 1:
            sync_errors.append(round(nearest, 2))
    if sync_errors:
        findings.append(_finding(
            "picture_late_for_sentence", "warn", "sync",
            f"{len(sync_errors)} sentence(s) start more than 0.3 s away from a cut.",
            "Render again; cuts are placed on sentence starts.",
        ))  # fmt: skip

    # ---- rights
    for asset in assets:
        if not asset.get("selected"):
            continue
        external = asset.get("asset_type") not in {"3d_generated", "2d_generated"}
        if str(asset.get("asset_type") or "").startswith("user_supplied") and "none given" in str(
            asset.get("verification_notes") or ""
        ):
            findings.append(_finding(
                "rights_not_declared", "fail", "rights",
                f"“{asset.get('title')}” was added without a statement of the right to use it.",
                "Remove it, or add it again with a rights statement.",
            ))  # fmt: skip
        if external and not (asset.get("licence_name") and asset.get("source_url")):
            findings.append(_finding(
                "rights_incomplete", "fail", "rights",
                f"“{asset.get('title')}” has no licence or source page on record.",
                "Replace the asset.",
            ))  # fmt: skip
        if external and not asset.get("sha256"):
            findings.append(_finding(
                "asset_not_stored", "fail", "rights",
                f"“{asset.get('title')}” was not stored with a checksum.",
                "Render the section again.",
            ))  # fmt: skip
        if asset.get("verification_status") == "identity_unverified":
            findings.append(_finding(
                "identity_unverified", "warn", "rights",
                f"“{asset.get('title')}” matches the subject words, but its source record does "
                "not name the person in the narration. It is shown without a name label.",
                "Confirm the identity yourself, or request “different pictures”.",
            ))  # fmt: skip

    # ---- style
    style = compare_style(storyboard, profile)
    for row in style["dimensions"]:
        if row.get("status") == "off":
            findings.append(_finding(
                "style_" + row["dimension"].replace(" ", "_"), "warn", "style", row["note"],
                row["fix"],
            ))  # fmt: skip
    from app.storytelling.story_shape import stock_phrase

    spoken = [
        str(seg.get("text") or "")
        for seg in storyboard.get("segments") or []
        if stock_phrase(str(seg.get("text") or ""))
    ]
    if spoken:
        findings.append(_finding(
            "spoken_template_text", "fail", "story",
            f"The narration speaks template or production text: “{spoken[0][:160]}”.",
            "Edit the script to remove the line, then produce the section again.",
        ))  # fmt: skip
    if directives.get("not_interpreted"):
        findings.append(_finding(
            "instruction_not_applied", "warn", "revision",
            f"Part of the revision request could not be applied automatically: "
            f"“{directives['not_interpreted'][:200]}”.",
            "Rephrase using the supported requests listed in the studio, or use the per-shot "
            "controls.",
        ))  # fmt: skip
    fails = sum(1 for f in findings if f["severity"] == "fail")
    warns = sum(1 for f in findings if f["severity"] == "warn")
    for finding in findings:
        if finding["code"] in REPAIRS:
            finding["repair"] = dict(REPAIRS[finding["code"]])
    return {
        "passed": fails == 0,
        "qa": qa_state(findings),
        "creative": creative_review(storyboard),
        "plan_repairs": list(storyboard.get("repairs") or []),
        "blocking": blocking(findings),
        "score": max(0, 100 - fails * 25 - warns * 6),
        "fail_count": fails,
        "warn_count": warns,
        "findings": findings,
        "measurements": {
            "video": probe,
            "black_seconds": seen["black_seconds"],
            "dark_with_motion_seconds": seen.get("dark_with_motion_seconds", 0.0),
            "longest_freeze_seconds": seen["longest_freeze_seconds"],
            "loudness": loud,
            "levels": levels,
            "final_master_targets": targets,
            "shot_count": len(shots),
            "median_shot_seconds": round(statistics.median(s["frames"] / fps for s in shots), 2),
            "typography_share": round(typography / frames, 3),
        },
        "style": style,
        "continuity": opening,
        "note": "Section loudness is measured, not normalised: one loudness pass is applied to "
        "the whole film at final assembly so sections do not differ in level.",
    }


def compare_style(storyboard: dict[str, Any], profile: dict[str, Any] | None) -> dict[str, Any]:
    """The section's cutting rhythm and transition mix against the style profile."""
    if not profile:
        return {
            "profile": "house",
            "dimensions": [],
            "note": "No approved style profile is assigned: the built-in house look was used.",
        }
    fps = storyboard["fps"]
    shots = storyboard["shots"]
    lengths = [s["frames"] / fps for s in shots]
    median = statistics.median(lengths)
    pacing = dict((profile.get("render") or {}).get("pacing") or {})
    observed = ((profile.get("observed") or {}).get("shots") or {}).get("duration_median")
    rows: list[dict[str, Any]] = []
    low, high = float(pacing.get("min_beat") or 2.5), float(pacing.get("max_beat") or 5.5)
    ok = low * 0.8 <= median <= high * 1.6
    rows.append(
        {
            "dimension": "editorial rhythm",
            "target": {"min": low, "max": high, "reference_median_measured": observed},
            "measured": round(median, 2),
            "status": "ok" if ok else "off",
            "note": f"Median shot is {median:.1f} s; the profile cuts every {low:.1f}-{high:.1f} s.",  # noqa: E501
            "fix": "Request “slower” pacing or add pictures so sentences can be cut more often.",
        }
    )
    mix = dict((profile.get("render") or {}).get("transitions") or {})
    if mix and len(shots) >= 4:
        cuts = sum(1 for s in shots if s["transition_in"] == "cut") / len(shots)
        want = float(mix.get("cut") or 0.0)
        rows.append(
            {
                "dimension": "transition mix",
                "target": {"cut_share": want},
                "measured": round(cuts, 2),
                "status": "ok" if abs(cuts - want) <= 0.45 else "off",
                "note": f"{cuts:.0%} of shots open on a straight cut; the profile uses {want:.0%}.",
                "fix": "Request “straight cuts only”, or render again to redraw transitions.",
            }
        )
    return {
        "profile": f"{profile.get('name')} v{profile.get('version')}",
        "dimensions": rows,
        "note": "Compared on the storyboard's own measurements (shot lengths, transitions). "
        "The render is not re-analysed against the reference frame by frame.",
    }


def composition_findings(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the whole film is made of: words alone, real pictures, text in every section."""
    findings: list[dict[str, Any]] = []
    shot_rows = [shot for section in sections for shot in (section.get("shots") or [])]
    all_frames = sum(int(shot["frames"]) for shot in shot_rows) or 1
    # A section no picture exists for is counted by too_few_pictures below, not here.
    text_frames = sum(
        int(shot["frames"])
        for section in sections
        if any(shot["kind"] in PICTURE_KINDS for shot in (section.get("shots") or []))
        for shot in section["shots"]
        if shot["kind"] in TEXT_KINDS
    )
    picture_frames = sum(
        int(shot["frames"]) for shot in shot_rows if shot["kind"] in PICTURE_KINDS
    )
    if shot_rows and text_frames / all_frames > FILM_TEXT_LIMIT:
        findings.append(_finding(
            "text_dominates_film", "fail", "story",
            f"Words alone fill {text_frames / all_frames:.0%} of the film (the limit is "
            f"{FILM_TEXT_LIMIT:.0%}). Text belongs where it is needed, not in every section.",
            "Revise the text-heavy sections with “too much text”.",
        ))  # fmt: skip
    with_text = [
        s["section"] for s in sections
        if any(shot["kind"] in TEXT_KINDS for shot in (s.get("shots") or []))
    ]  # fmt: skip
    if len(sections) >= 4 and len(with_text) > len(sections) / 2:
        findings.append(_finding(
            "text_in_every_section", "warn", "story",
            f"{len(with_text)} of {len(sections)} sections show a text card.",
            "Keep text cards for the quote or number that matters; show pictures elsewhere.",
        ))  # fmt: skip
    if shot_rows and picture_frames / all_frames < MIN_PICTURE_SHARE:
        findings.append(_finding(
            "too_few_pictures", "fail", "visual",
            f"Real pictures fill {picture_frames / all_frames:.0%} of the film (at least "
            f"{MIN_PICTURE_SHARE:.0%}).",
            "Revise the sections with the fewest pictures with “different pictures”.",
        ))  # fmt: skip
    return findings


def check_final(
    *, final: Path, expected_frames: int, fps: int, sections: list[dict[str, Any]],
    targets: dict[str, float], assets: list[dict[str, Any]],
) -> dict[str, Any]:  # fmt: skip
    findings: list[dict[str, Any]] = []
    probe = probe_video(final)
    if probe.get("frames") != expected_frames:
        findings.append(_finding(
            "frame_count", "fail", "visual",
            f"The film has {probe.get('frames')} frames; the sections add up to {expected_frames}.",
            "Assemble again.",
        ))  # fmt: skip
    seen = detect(final)
    seconds = expected_frames / fps
    if seen["black_seconds"] > 0.04 * seconds:
        findings.append(_finding(
            "black_frames", "fail", "visual", f"{seen['black_seconds']} s of the film is black.",
            "Open the section that contains the black stretch and request a revision.",
        ))  # fmt: skip
    loud = analyzer.loudness(final, 0.0, seconds)
    measured = loud.get("integrated_lufs")
    if measured is not None and abs(measured - targets["lufs"]) > 1.5:
        findings.append(_finding(
            "loudness", "fail", "audio",
            f"Integrated loudness is {measured} LUFS; the target is {targets['lufs']} LUFS.",
            "Assemble again; if it repeats, the narration level is too low for the limiter.",
        ))  # fmt: skip
    peak = loud.get("true_peak_dbfs")
    if peak is not None and peak > targets["true_peak"] + 1.0:
        findings.append(_finding(
            "true_peak", "fail", "audio",
            f"True peak is {peak} dBFS; the ceiling is {targets['true_peak']} dBTP.",
            "Assemble again.",
        ))  # fmt: skip
    stale = [s["section"] for s in sections if s.get("continuity_stale")]
    if stale:
        findings.append(_finding(
            "continuity_stale", "warn", "continuity",
            f"Sections {stale} were approved before an earlier section was revised.",
            "Review those sections again; re-render any whose opening no longer matches.",
        ))  # fmt: skip
    section_fails = [s["section"] for s in sections if not s.get("quality_passed", True)]
    if section_fails:
        findings.append(_finding(
            "approved_with_failures", "warn", "review",
            f"Sections {section_fails} were approved with failing checks.",
            "Check those sections' reports.",
        ))  # fmt: skip
    kinds: dict[str, int] = {}
    for section in sections:
        for kind, count in (section.get("kinds") or {}).items():
            kinds[kind] = kinds.get(kind, 0) + count
    total = sum(kinds.values()) or 1
    for kind, count in kinds.items():
        if count / total > DEVICE_LIMIT and total >= 8 and kind not in {"still", "footage"}:
            findings.append(_finding(
                "one_device_dominates", "fail", "story",
                f"{count / total:.0%} of all shots are “{kind}” (the limit is "
                f"{DEVICE_LIMIT:.0%}).",
                "Revise the sections that lean on it: ask to “vary the visual treatments”.",
            ))  # fmt: skip
    findings.extend(composition_findings(sections))
    unverified = [
        a["title"] for a in assets if a.get("verification_status") == "identity_unverified"
    ]
    fails = sum(1 for f in findings if f["severity"] == "fail")
    return {
        "passed": fails == 0,
        "qa": qa_state(findings),
        "blocking": blocking(findings),
        "fail_count": fails,
        "warn_count": len(findings) - fails,
        "findings": findings,
        "measurements": {
            "video": probe,
            "seconds": round(seconds, 3),
            "black_seconds": seen["black_seconds"],
            "loudness": loud,
            "targets": targets,
            "shot_kinds": kinds,
            "sections": len(sections),
            "assets_used": len(assets),
            "assets_with_unverified_identity": unverified,
        },
    }
