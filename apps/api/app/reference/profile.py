"""Turn reference measurements into a reusable, versioned production profile.

The profile has three parts and every value says where it came from:

* ``observed``: numbers measured from the reference, with representative
  timestamps (never edited by hand);
* ``render``, ``captions``, ``audio``, ``editorial``: the parameters the
  renderer, mixer and editor actually read, each derived from an observation
  where one exists, otherwise a documented house default;
* ``provenance``: for every parameter, ``observed``, ``inferred`` or ``default``.

The same module writes the human-readable style bible and compares a finished
render against a profile (style adherence, not frame matching).
"""

from __future__ import annotations

import statistics
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

PROFILE_SCHEMA = 1

# The house defaults a profile falls back to when the reference cannot show a value.
HOUSE_DEFAULTS: dict[str, Any] = {
    "render": {
        "grade": {"saturation": 1.0, "contrast": 1.0, "grain": 1.0, "vignette": 1.0},
        "palette": {"accent": [255, 200, 44], "alert": [228, 58, 52], "highlight": "marker"},
        "light_ground_share": 0.0,
        "pacing": {"min_beat": 2.5, "target_beat": 4.0, "max_beat": 5.5},
        "transitions": {"cut": 0.4, "dissolve": 0.0, "zoom": 0.2, "whip": 0.3, "leak": 0.1},
        "camera": {"static_share": 0.0, "max_zoom": 1.08},
        "callouts": False,
        "corner_tag": True,
        "kind_weights": {},
    },
    "captions": {
        "burn_in": False,
        "position_y": 0.9,
        "size": 0.036,
        "max_words": 7,
        "case": "sentence",
        "weight": "bold",
        "box": "outline",
        "colour": [244, 244, 240],
    },
    "audio": {
        "loudness_target_lufs": -14.0,
        "true_peak_dbtp": -1.0,
        "music_under_narration_db": -22.0,
        "music_exposed_db": -14.0,
        "sfx_on_cut_share": 0.5,
        "silence_before_chapter_s": 0.4,
        "narration_wpm": 145,
    },
    "editorial": {
        "beats_per_minute": 15,
        "chapter_cards": True,
        "light_scenes_for": ["map", "globe"],
    },
}


def _q(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo), 3)


def _examples(shots: list[dict[str, Any]], test: Any, limit: int = 4) -> list[str]:
    return [f"{s['start']:.2f}s ({s['shot_id']})" for s in shots if test(s)][:limit]


def observe(artifacts: dict[str, Any]) -> dict[str, Any]:
    """Measured facts only, from the analysis artifacts."""
    manifest = artifacts.get("manifest") or {}
    shots = artifacts.get("shots") or []
    transitions = artifacts.get("transitions") or []
    texts = artifacts.get("texts") or []
    events = artifacts.get("audio_events") or []
    sync = artifacts.get("sync") or {}
    transcript = artifacts.get("transcript") or {}
    seconds = float((manifest.get("interval") or {}).get("seconds") or 0) or sum(
        s["duration"] for s in shots
    )
    durations = [s["duration"] for s in shots]
    grounds = Counter(s["ground"] for s in shots)
    ground_time = {
        g: round(sum(s["duration"] for s in shots if s["ground"] == g) / max(seconds, 1e-3), 3)
        for g in grounds
    }
    trans = Counter(t["type"] for t in transitions)
    cams = Counter(s["camera"] for s in shots)
    framings = Counter(s["framing"] for s in shots)
    subtitles = [t for t in texts if t.get("category") == "subtitle"]
    captioned = [t for t in texts if t.get("bbox")]
    caption_y = [t["bbox"][3] for t in subtitles or captioned if t.get("bbox")]
    caption_h = [
        t["line_height_ratio"] for t in subtitles or captioned if t.get("line_height_ratio")
    ]
    caption_d = [t["duration"] for t in subtitles or captioned]
    # Word counts only from text OCR actually read; unreadable text says nothing.
    words = [
        t["words_per_caption"]
        for t in subtitles
        if t.get("words_per_caption") and float(t.get("confidence") or 0) >= 0.6
    ]
    narration = [e for e in events if e["type"] == "narration"]
    hits = [e for e in events if e["type"] in {"impact", "click_or_tick", "onset"}]
    risers = [e for e in events if e["type"] == "riser"]
    silences = [e for e in events if e["type"] == "silence"]
    spoken_words = len(transcript.get("words") or [])
    speech_seconds = sum(e["duration"] for e in narration)
    return {
        "input_kind": manifest.get("input_kind"),
        "interval_seconds": round(seconds, 3),
        "frames_measured": manifest.get("frames_decoded"),
        "shots": {
            "count": len(shots),
            "per_minute": round(len(shots) / max(seconds / 60, 1e-3), 2),
            "duration_p10": _q(durations, 0.1),
            "duration_median": _q(durations, 0.5),
            "duration_p90": _q(durations, 0.9),
            "duration_resolution_s": round(
                1 / max((manifest.get("source") or {}).get("video", {}).get("fps") or 1, 1e-3), 4
            )
            if manifest.get("input_kind") == "video"
            else (manifest.get("source") or {}).get("sample_step_seconds", 1.0),
        },
        "grade": {
            "monochrome_shot_share": round(
                statistics.fmean([s["monochrome_share"] for s in shots]) if shots else 0, 3
            ),
            "saturation_mean": round(statistics.fmean([s["saturation"] for s in shots]), 4)
            if shots
            else 0,
            "luma_median": _q([s["luma_mean"] for s in shots], 0.5),
            "contrast_median": _q([s["contrast"] for s in shots], 0.5),
            "ground_time_share": ground_time,
            "light_examples": _examples(shots, lambda s: s["ground"] == "light"),
        },
        "transitions": {
            "counts": dict(trans),
            "share": {k: round(v / max(sum(trans.values()), 1), 3) for k, v in trans.items()},
            "dissolve_seconds_median": _q(
                [t["duration"] for t in transitions if t["type"] not in {"cut", "flash"}], 0.5
            ),
        },
        "camera": {
            "counts": dict(cams),
            "examples": {
                c: _examples(shots, lambda s, c=c: s["camera"] == c, 3) for c in list(cams)[:6]
            },
        },
        "composition": {
            "framing_counts": dict(framings),
            "subject_x_median": _q([s["subject_x"] for s in shots], 0.5),
            "subject_y_median": _q([s["subject_y"] for s in shots], 0.5),
            "detail_counts": dict(Counter(s["detail"] for s in shots)),
            "label_shot_share": round(
                statistics.fmean([1.0 if s["label_share"] > 0.3 else 0.0 for s in shots]), 3
            )
            if shots
            else 0,
        },
        "captions": {
            "events": len(texts),
            "subtitle_events": len(subtitles),
            "caption_time_share": round(
                statistics.fmean([s["caption_share"] for s in shots]) if shots else 0, 3
            ),
            "bottom_edge_median": _q(caption_y, 0.5),
            "line_height_median": _q(caption_h, 0.5),
            "duration_median": _q(caption_d, 0.5),
            "words_median": _q([float(w) for w in words], 0.5) if words else None,
            "width_median": _q([t["width_ratio"] for t in subtitles if t.get("width_ratio")], 0.5),
            "horizontal": dict(Counter(t["horizontal"] for t in captioned)),
            "categories": dict(Counter(t["category"] for t in texts)),
            "examples": [f"{t['start']:.2f}s {t['text'][:40]!r}" for t in texts if t.get("text")][
                :6
            ],
        },
        "audio": {
            "observed": bool(events),
            "loudness": manifest.get("loudness") or {},
            "speech_share": manifest.get("speech_share"),
            "music_share": manifest.get("music_share"),
            "effects_per_minute": round(len(hits) / max(seconds / 60, 1e-3), 2) if events else None,
            "risers": len(risers),
            "silences": len(silences),
            "cuts_with_sfx_ratio": sync.get("cuts_with_sfx_ratio"),
            "words_per_minute": round(spoken_words / (speech_seconds / 60), 1)
            if spoken_words and speech_seconds and transcript.get("status") == "ok"
            else None,
            "transcript_status": transcript.get("status"),
        },
        "limitations": list(manifest.get("limitations") or []),
    }


def derive(observed: dict[str, Any], name: str) -> dict[str, Any]:
    """Rendering parameters from the observations; unknowns fall back to house defaults."""
    import copy

    params = copy.deepcopy(HOUSE_DEFAULTS)
    prov: dict[str, str] = {}

    def put(section: str, key: str, value: Any, source: str) -> None:
        target = params
        for part in section.split("."):
            target = target[part]
        target[key] = value
        prov[f"{section}.{key}"] = source

    grade = observed["grade"]
    shots = observed["shots"]
    if shots["count"]:
        mono = grade["monochrome_shot_share"]
        put("render.grade", "saturation", round(max(0.0, 1.0 - mono) ** 1.5, 3), "observed")
        put(
            "render", "light_ground_share", grade["ground_time_share"].get("light", 0.0), "observed"
        )
        if mono > 0.8:
            # A black-and-white reference marks words by inverting them, not with colour.
            put("render.palette", "accent", [236, 236, 230], "inferred")
            put("render.palette", "alert", [200, 200, 196], "inferred")
            put("render.palette", "highlight", "invert_box", "inferred")
        lo = max(shots["duration_p10"], 1.2)
        mid = max(shots["duration_median"], lo + 0.3)
        hi = max(shots["duration_p90"], mid + 0.5)
        put("render.pacing", "min_beat", round(min(lo, 3.0), 2), "observed")
        put("render.pacing", "target_beat", round(min(mid, 5.0), 2), "observed")
        put("render.pacing", "max_beat", round(min(hi, 8.0), 2), "observed")
        put("editorial", "beats_per_minute", round(shots["per_minute"], 1), "observed")
    share = observed["transitions"]["share"]
    if share:
        cut = share.get("cut", 0) + share.get("flash", 0)
        dissolve = share.get("dissolve", 0) + share.get("fade_in", 0) + share.get("fade_out", 0)
        rest = max(0.0, 1.0 - cut - dissolve)
        put(
            "render",
            "transitions",
            {
                "cut": round(cut, 3),
                "dissolve": round(dissolve, 3),
                "zoom": round(rest * 0.6, 3),
                "whip": round(rest * 0.3, 3),
                "leak": round(rest * 0.1, 3),
            },
            "observed",
        )
    cams = observed["camera"]["counts"]
    measurable = {k: v for k, v in cams.items() if k != "not_observable_at_sample_rate"}
    if measurable:
        total = sum(measurable.values())
        put(
            "render.camera",
            "static_share",
            round(measurable.get("static", 0) / total, 3),
            "observed",
        )
    comp = observed["composition"]
    if comp["label_shot_share"] > 0.15:
        put("render", "callouts", True, "observed")
    caps = observed["captions"]
    if caps["caption_time_share"] > 0.5:
        put("captions", "burn_in", True, "observed")
        if caps["bottom_edge_median"]:
            put(
                "captions",
                "position_y",
                round(min(caps["bottom_edge_median"], 0.95), 3),
                "observed",
            )
        if caps["line_height_median"]:
            put(
                "captions",
                "size",
                round(min(max(caps["line_height_median"], 0.018), 0.06), 4),
                "observed",
            )
        if caps["words_median"]:
            put("captions", "max_words", max(2, int(round(caps["words_median"]))), "observed")
        else:
            # Narrow centred chunks that OCR could not read: short phrases, not sentences.
            narrow = (caps.get("width_median") or 1.0) < 0.6
            put("captions", "max_words", 4 if narrow else 7, "inferred")
        if grade["monochrome_shot_share"] > 0.8:
            put("captions", "weight", "regular", "inferred")
            put("captions", "box", "none", "inferred")
    audio = observed["audio"]
    if audio["observed"]:
        if audio.get("cuts_with_sfx_ratio") is not None:
            put("audio", "sfx_on_cut_share", audio["cuts_with_sfx_ratio"], "observed")
        if audio.get("words_per_minute"):
            put("audio", "narration_wpm", audio["words_per_minute"], "observed")
    for key in _flatten(HOUSE_DEFAULTS):
        prov.setdefault(key, "default")
    return {"params": params, "provenance": prov, "name": name}


def _flatten(tree: dict[str, Any], prefix: str = "") -> list[str]:
    keys = []
    for key, value in tree.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict) and key not in {
            "grade",
            "pacing",
            "transitions",
            "camera",
            "palette",
            "kind_weights",
        }:
            keys += _flatten(value, path)
        elif isinstance(value, dict):
            keys += [f"{path}.{k}" for k in value] if key != "transitions" else [path]
        else:
            keys.append(path)
    return keys


def build_profile(artifacts: dict[str, Any], *, name: str, version: int = 1) -> dict[str, Any]:
    observed = observe(artifacts)
    derived = derive(observed, name)
    return {
        "schema": PROFILE_SCHEMA,
        "name": name,
        "version": version,
        "generated_at": datetime.now(UTC).isoformat(),
        "source": {
            "input_kind": observed["input_kind"],
            "interval_seconds": observed["interval_seconds"],
            "sha256": ((artifacts.get("manifest") or {}).get("source") or {}).get("sha256"),
        },
        "observed": observed,
        **derived["params"],
        "provenance": derived["provenance"],
        "notes": [
            "Parameters marked 'default' were not observable in the reference and use the "
            "house values; they are not claims about the reference.",
            "The reference is used for analysis only; none of its footage, voice or music "
            "is reused.",
        ],
    }


def to_yaml(profile: dict[str, Any]) -> str:
    return yaml.safe_dump(profile, sort_keys=False, allow_unicode=True, width=100)


def style_bible(profile: dict[str, Any]) -> str:
    """The readable summary: what was measured, where to see it, how sure it is."""
    o = profile["observed"]
    prov = profile["provenance"]
    tag = lambda key: f"*({prov.get(key, 'default')})*"  # noqa: E731
    lines = [
        f"# Reference style bible: {profile['name']} (v{profile['version']})",
        "",
        f"Input: {o['input_kind']}, {o['interval_seconds']:.0f} s, {o['frames_measured']} frames measured.",  # noqa: E501
        "",
        "## Editing rhythm",
        f"- {o['shots']['count']} shots, {o['shots']['per_minute']} per minute.",
        f"- Shot length: median {o['shots']['duration_median']} s, 10th-90th percentile "
        f"{o['shots']['duration_p10']}-{o['shots']['duration_p90']} s "
        f"(resolution {o['shots']['duration_resolution_s']} s).",
        f"- Transitions: {o['transitions']['counts']}.",
        f"- Beat timing used by the renderer: {profile['render']['pacing']} {tag('render.pacing.target_beat')}",  # noqa: E501
        "",
        "## Picture",
        f"- Monochrome share of shots: {o['grade']['monochrome_shot_share']:.0%}; mean saturation "
        f"{o['grade']['saturation_mean']}. Renderer saturation {profile['render']['grade']['saturation']} "  # noqa: E501
        f"{tag('render.grade.saturation')}.",
        f"- Ground: share of time {o['grade']['ground_time_share']}; light scenes at "
        f"{', '.join(o['grade']['light_examples']) or 'none'}.",
        f"- Framing: {o['composition']['framing_counts']}; subject centre at "
        f"x={o['composition']['subject_x_median']}, y={o['composition']['subject_y_median']}.",
        f"- Corner labels/callouts in {o['composition']['label_shot_share']:.0%} of shots "
        f"{tag('render.callouts')}.",
        f"- Camera: {o['camera']['counts']}.",
        "",
        "## Captions and on-screen text",
        f"- {o['captions']['events']} text events; categories {o['captions']['categories']}.",
        f"- Captions on screen {o['captions']['caption_time_share']:.0%} of the time, bottom edge at "  # noqa: E501
        f"{o['captions']['bottom_edge_median']} of frame height, line height "
        f"{o['captions']['line_height_median']}, median {o['captions']['duration_median']} s each.",
        f"- Renderer captions: {profile['captions']} {tag('captions.burn_in')}",
        f"- Examples: {'; '.join(o['captions']['examples']) or 'no readable text at this resolution'}.",  # noqa: E501
        "",
        "## Sound",
    ]
    a = o["audio"]
    if a["observed"]:
        lines += [
            f"- Loudness {a['loudness']}; speech {a['speech_share']}, music {a['music_share']} of the time.",  # noqa: E501
            f"- {a['effects_per_minute']} effect onsets a minute, {a['risers']} risers, "
            f"{a['silences']} silences; cuts with an effect within 120 ms: {a['cuts_with_sfx_ratio']}.",  # noqa: E501
        ]
    else:
        lines.append("- Not observed (the input had no audio). The audio plan uses house defaults.")
    lines += ["", "## Limitations", *[f"- {x}" for x in o["limitations"] or ["None recorded."]], ""]
    return "\n".join(lines)


def write_profile_files(profile: dict[str, Any], folder: str | Path) -> list[str]:
    root = Path(folder)
    (root / "documentary_style_profile.yaml").write_text(to_yaml(profile))
    (root / "reference_style_bible.md").write_text(style_bible(profile))
    return ["documentary_style_profile.yaml", "reference_style_bible.md"]


# --------------------------------------------------------------------- comparison


def compare(profile: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Score a production's measured style against a profile (0-100 per dimension).

    ``candidate`` is ``observe()`` output for the production. Each dimension is a
    distance on a measured quantity, so the score says what to change.
    """
    target = profile["observed"]
    rows = []

    def score(name: str, want: float | None, got: float | None, scale: float, advice: str) -> None:
        if want is None or got is None:
            rows.append(
                {
                    "dimension": name,
                    "score": None,
                    "target": want,
                    "measured": got,
                    "note": "not measurable on one side",
                }
            )
            return
        value = max(0.0, 100.0 * (1 - abs(want - got) / scale))
        rows.append(
            {
                "dimension": name,
                "score": round(value),
                "target": want,
                "measured": got,
                "note": "" if value >= 70 else advice,
            }
        )

    score(
        "colour treatment",
        target["grade"]["monochrome_shot_share"],
        candidate["grade"]["monochrome_shot_share"],
        0.6,
        "grade toward the profile's saturation",
    )
    score(
        "editorial rhythm (median shot s)",
        target["shots"]["duration_median"],
        candidate["shots"]["duration_median"],
        max(target["shots"]["duration_median"], 1.0),
        "beats are too long or too short against the profile",
    )
    score(
        "light/dark balance",
        target["grade"]["ground_time_share"].get("light", 0.0),
        candidate["grade"]["ground_time_share"].get("light", 0.0),
        0.4,
        "use more or fewer light-ground scenes (maps, globes)",
    )
    score(
        "caption position",
        target["captions"]["bottom_edge_median"] or None,
        candidate["captions"]["bottom_edge_median"] or None,
        0.25,
        "move captions",
    )
    score(
        "caption presence",
        target["captions"]["caption_time_share"],
        candidate["captions"]["caption_time_share"],
        0.6,
        "burn captions in, or fewer",
    )
    t_cut = target["transitions"]["share"].get("cut")
    c_cut = candidate["transitions"]["share"].get("cut")
    score("transition mix (cut share)", t_cut, c_cut, 0.6, "change the cut/dissolve mix")
    score(
        "framing (subject x)",
        target["composition"]["subject_x_median"],
        candidate["composition"]["subject_x_median"],
        0.35,
        "reposition subjects",
    )
    score(
        "scene diversity (shots/min)",
        target["shots"]["per_minute"],
        candidate["shots"]["per_minute"],
        max(target["shots"]["per_minute"], 1.0),
        "more or fewer distinct visuals per minute",
    )
    if target["audio"]["observed"] and candidate["audio"]["observed"]:
        score(
            "sound on cuts",
            target["audio"]["cuts_with_sfx_ratio"],
            candidate["audio"]["cuts_with_sfx_ratio"],
            0.6,
            "align effects with cuts",
        )
    scored = [r["score"] for r in rows if r["score"] is not None]
    return {
        "profile": f"{profile['name']} v{profile['version']}",
        "overall": round(statistics.fmean(scored)) if scored else None,
        "dimensions": rows,
        "method": "distance on measured quantities; no frame or shot-sequence matching",
    }
