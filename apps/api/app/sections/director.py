"""The Creative Director: one brief for the film, one decision per shot.

Two outputs:

* ``film_brief`` — how this film is to look, move and sound, with every setting marked
  OBSERVED (measured on the saved reference), INFERRED (worked out from the script or
  the reference's pictures), DEFAULT (house value, not measured) or EDITED (set by a
  person). Nothing here is invented: an unmeasured value is labelled as a default.
* ``direct`` — for each planned beat: what the sentence is doing, why this treatment was
  chosen, the camera move with its keyframes and easing, and the transition into it.

It is rule-based on purpose. The rules read the script and the reference profile; they
need no model call, cost nothing, and give the same plan on every re-render.
"""

from __future__ import annotations

import re
from typing import Any

from app.visual import cinema
from app.visual.look import Look

OBSERVED, INFERRED, DEFAULT, EDITED = "OBSERVED", "INFERRED", "DEFAULT", "EDITED"

_NEGATION = re.compile(r"\b(no|never|nobody|nothing|zero|not|none|without|vanish\w*|gone)\b", re.I)
_EMOTION = re.compile(
    r"\b(died|dead|death|killed|murder\w*|alone|afraid|fear|grief|buried|abuse\w*|"
    r"starv\w+|silence|forgotten|missed|lost)\b",
    re.I,
)
_PICTURE_KINDS = {"still", "photo", "parallax", "annotated", "footage"}
_GRAPHIC_FOCUS = {
    "number": (0.5, 0.46), "countdown": (0.5, 0.45), "year": (0.5, 0.48),
    "dateflip": (0.5, 0.48), "name": (0.5, 0.45), "statement": (0.5, 0.5),
}  # fmt: skip

INTENT_OF_KIND = {
    "footage": "event", "still": "subject", "photo": "subject", "parallax": "subject",
    "annotated": "subject", "quote": "testimony", "document": "testimony",
    "evidence": "record", "redacted": "record", "map": "place", "globe": "place",
    "terrain": "place", "number": "figure", "blocks": "figure", "crowd": "figure",
    "countdown": "duration", "year": "date", "dateflip": "date", "timeline": "date",
    "network": "relation", "versions": "contrast", "name": "person", "chapter": "structure",
    "statement": "statement", "atmosphere": "mood",
}  # fmt: skip
WHY = {
    "footage": "archive film of the subject exists for this sentence",
    "still": "a verified picture of the subject exists; it fills the frame",
    "photo": "two verified pictures, shown as prints",
    "parallax": "a verified picture, split into planes for depth",
    "annotated": "a verified picture whose record names what is in it; labels on leader lines",
    "quote": "the sentence quotes someone",
    "document": "the sentence quotes a record",
    "evidence": "a dated fact with a figure",
    "redacted": "the sentence is about a record or its absence; no real document is on file, "
    "so an illustration marked as one stands in",
    "map": "the sentence names places",
    "globe": "the places are far apart",
    "number": "the sentence turns on a figure",
    "countdown": "the sentence states a span of time",
    "year": "the sentence turns on a date",
    "dateflip": "the sentence turns on a date",
    "timeline": "several dates have built up",
    "network": "the sentence connects two or more named people or bodies",
    "versions": "the sentence sets one account against another",
    "name": "a person is introduced and no picture of them is on file",
    "statement": "a short line that carries the point; nothing real exists to show",
    "atmosphere": "a drawn place (films made before real pictures were reused)",
    "crowd": "the sentence counts people",
    "terrain": "the sentence is about land",
    "blocks": "the sentence compares amounts",
    "chapter": "a new chapter opens",
}


def _tag(value: Any, basis: str, source: str) -> dict[str, Any]:
    return {"value": value, "basis": basis, "source": source}


def film_brief(
    *,
    title: str,
    profile: dict[str, Any] | None,
    profile_name: str = "",
    reference_basis: str = "",
    subject: dict[str, Any] | None = None,
    story: dict[str, Any] | None = None,
    brief: dict[str, Any] | None = None,
    edited: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The film's direction with the basis of every setting.

    ``profile`` is the saved Reference Intelligence profile (its ``profile`` document);
    its own ``provenance`` map says which render values were measured.
    """
    profile = profile or {}
    render = profile.get("render") or {}
    observed = profile.get("observed") or {}
    provenance = {k: str(v).upper() for k, v in (profile.get("provenance") or {}).items()}
    name = profile_name or "house"

    def basis(path: str) -> str:
        found = provenance.get(path, "")
        return found if found in {OBSERVED, INFERRED} else DEFAULT

    def ref(path: str, value: Any, what: str) -> dict[str, Any]:
        tag = basis(path) if profile else DEFAULT
        source = f"reference profile {name}: {what}" if profile else "house default (no profile)"
        return _tag(value, tag, source)

    pacing = render.get("pacing") or {}
    shots = observed.get("shots") or {}
    grade = render.get("grade") or {}
    camera = render.get("camera") or {}
    audio = observed.get("audio") or {}
    loud = audio.get("loudness") or {}
    captions = profile.get("captions") or {}
    story = story or {}
    subject = subject or {}
    brief = brief or {}
    settings: dict[str, dict[str, Any]] = {
        "reference": _tag(name, OBSERVED if profile else DEFAULT, reference_basis or "none"),
        "pacing.target_shot_seconds": ref(
            "render.pacing.target_beat", pacing.get("target_beat", 4.0), "median shot length"
        ),
        "pacing.shots_per_minute": (
            _tag(shots.get("per_minute"), OBSERVED, f"reference profile {name}: shot count")
            if shots.get("per_minute")
            else _tag(15, DEFAULT, "house default")
        ),
        "grade.saturation": ref("render.grade.saturation", grade.get("saturation", 1.0), "colour"),
        "grade.grain": ref("render.grade.grain", grade.get("grain", 1.0), "grain"),
        "grade.vignette": ref("render.grade.vignette", grade.get("vignette", 1.0), "vignette"),
        "ground.light_share": ref(
            "render.light_ground_share", render.get("light_ground_share", 0.0), "light grounds"
        ),
        "transitions.mix": ref("render.transitions", render.get("transitions") or {}, "cut types"),
        "camera.static_share": ref(
            "render.camera.static_share", camera.get("static_share", 0.0), "camera motion"
        ),
        "camera.max_zoom": ref("render.camera.max_zoom", camera.get("max_zoom", 1.07), "zoom"),
        "graphics.callouts": ref("render.callouts", bool(render.get("callouts")), "labels"),
        "captions.burned_in": ref(
            "captions.burn_in", bool(captions.get("burn_in", True)), "captions"
        ),
        "audio.reference_loudness_lufs": (
            _tag(loud.get("integrated_lufs"), OBSERVED, f"reference profile {name}: loudness")
            if loud.get("integrated_lufs") is not None
            else _tag(None, DEFAULT, "not measured")
        ),
        "audio.music_share_of_time": (
            _tag(audio.get("music_share"), OBSERVED, f"reference profile {name}: music")
            if audio.get("music_share") is not None
            else _tag(1.0, DEFAULT, "house default: music under the whole film")
        ),
        "audio.effects_per_minute": (
            _tag(audio.get("effects_per_minute"), OBSERVED, f"reference profile {name}: effects")
            if audio.get("effects_per_minute") is not None
            else _tag(12, DEFAULT, "house default")
        ),
        "audio.delivery_lufs": _tag(-14.0, DEFAULT, "streaming delivery target, not the reference"),
        "story.genre": _tag(story.get("genre_label") or story.get("genre"), INFERRED, "the script"),
        "story.hook": _tag(story.get("hook"), INFERRED, "the script's genre"),
        "story.arc": _tag(story.get("arc"), INFERRED, "the script's genre"),
        "story.outro": _tag(story.get("outro"), INFERRED, "the script's genre"),
        "subject.people": _tag(subject.get("people") or [], INFERRED, "names the script repeats"),
        "subject.places": _tag(subject.get("places") or [], INFERRED, "places the script names"),
        "subject.era": _tag(subject.get("era"), INFERRED, "years the script states"),
        "look.accent": _tag(brief.get("accent_name"), INFERRED, "genre of the script"),
        "look.motif": _tag(brief.get("motif"), INFERRED, "words of the script"),
        "text.max_share_of_screen_time": _tag(
            0.25, DEFAULT, "house rule; the reference's contact sheet reads lower (inferred)"
        ),
        "visual.vocabulary": _tag(
            [
                "real pictures full frame", "pictures with leader-line labels",
                "node-link diagrams", "two-account comparisons", "flip clocks",
                "struck-out pages", "maps and globes", "big figures",
                "3D scenes where the story is set in one",
            ],
            INFERRED,
            "reading of the reference's contact sheet, not a measurement",
        ),  # fmt: skip
    }
    for key, value in (edited or {}).items():
        settings[key] = _tag(value, EDITED, "set by a person for this film")
    rules = [
        "A real, verified picture of the subject is always preferred to a graphic.",
        "A sentence with nothing real to show comes back to a picture the film already "
        "showed, or a diagram of what it says; never a drawn room the story does not mention.",
        "3D is used only when the sentence is set in that place.",
        "No generated likeness of a real person; no illustration poses as a real document.",
        "Camera, cut and sound follow the sentence: a hard cut on a short blunt line, a "
        "dissolve between pictures of one subject, a dip to black at a chapter change.",
    ]
    counts: dict[str, int] = {}
    for row in settings.values():
        counts[row["basis"]] = counts.get(row["basis"], 0) + 1
    return {
        "title": title,
        "settings": settings,
        "rules": rules,
        "basis_counts": counts,
        "method": "rules (no model call)",
    }


def classify(sentence: str) -> dict[str, Any]:
    """What a sentence is doing, and how hard it should land (0..1)."""
    words = sentence.split()
    emphasis = 0.2
    if len(words) <= 6:
        emphasis += 0.35
    elif len(words) <= 10:
        emphasis += 0.15
    if _NEGATION.search(sentence):
        emphasis += 0.2
    if _EMOTION.search(sentence):
        emphasis += 0.2
    if re.search(r"\d", sentence):
        emphasis += 0.1
    return {
        "emphasis": round(min(emphasis, 1.0), 2),
        "blunt": len(words) <= 6,
        "emotional": bool(_EMOTION.search(sentence)),
        "negation": bool(_NEGATION.search(sentence)),
    }


def _spread(number: int, share: float, salt: float = 0.0) -> bool:
    """True for about ``share`` of numbers, evenly spread and the same on every run."""
    return ((number + 1) * 0.6180339887 + salt) % 1.0 < share


def direct(
    beats: list[dict[str, Any]],
    *,
    sentences: list[str],
    chapters: list[Any],
    look: Look,
    section_index: int = 0,
    first_number: int = 0,
    previous_chapter: Any = None,
    memory: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Decide camera and transition for every beat, in place; returns the decisions.

    ``sentences`` and ``chapters`` run parallel to ``beats`` (the sentence each beat
    illustrates and the chapter it belongs to). The reference profile's own mix is kept:
    about ``look.static_share`` of the graphic beats hold still, and transitions outside
    the profile's families are used only where the story gives a reason.
    """
    memory = memory if memory is not None else {}
    decisions: list[dict[str, Any]] = []
    amount = max(look.max_zoom - 1.0, 0.03)
    flourishes = 0
    chapter = previous_chapter
    for number, beat in enumerate(beats):
        kind = str(beat.get("kind"))
        sentence = sentences[number] if number < len(sentences) else ""
        sense = classify(sentence)
        absolute = first_number + number
        before = beats[number - 1] if number else None
        # ---- camera
        own = kind in _PICTURE_KINDS or kind in {"map", "globe", "terrain", "document", "chapter",
                                                  "crowd", "blocks", "redacted"}  # fmt: skip
        camera: dict[str, Any] | None = None
        camera_reason = "the shot animates its own camera"
        if not own:
            still = _spread(absolute, look.static_share) and not look.is_house
            if kind == "atmosphere":
                camera = cinema.camera_plan("handheld", amount=amount)
                camera_reason = "a held camera that breathes: the place is felt, not shown off"
            elif kind == "versions" or (still and sense["emphasis"] < 0.7):
                camera = cinema.camera_plan("static")
                camera_reason = (
                    "two accounts are compared: the frame holds still"
                    if kind == "versions"
                    else f"the reference holds {look.static_share:.0%} of its shots still"
                )
            elif kind == "network":
                camera = cinema.camera_plan("pull_out", amount=amount, easing="ease_out")
                camera_reason = "pulls back as the links are drawn, to take in the whole web"
            elif sense["emphasis"] >= 0.7 or kind in {"number", "countdown"}:
                camera = cinema.camera_plan(
                    "push_to_point", amount=amount, focus=_GRAPHIC_FOCUS.get(kind, (0.5, 0.48)),
                    easing="expo_out" if sense["blunt"] else "ease_in_out",
                )  # fmt: skip
                camera_reason = "pushes to the point the sentence lands on"
            else:
                move = ("push_in", "pan_right", "pull_out", "pan_left")[absolute % 4]
                camera = cinema.camera_plan(move, amount=amount * 0.8)
                camera_reason = "a slow move keeps a graphic alive under the narration"
            beat["camera"] = camera
        # ---- transition
        planned = str(beat.get("transition") or "cut")
        transition, why = planned, "the profile's own mix of cuts"
        seconds = 0.0
        this_chapter = chapters[number] if number < len(chapters) else chapter
        if number == 0:
            why = "continues from the section before"
        elif this_chapter is not None and chapter is not None and this_chapter != chapter:
            transition, seconds = "dip_black", 0.6
            why = "a new chapter: the picture dips to black and comes back"
            if before is not None:
                before["riser"] = True
        elif sense["blunt"] and sense["emphasis"] >= 0.7:
            transition = "cut"
            why = "a short blunt line lands on a hard cut"
        elif before and str(before.get("kind")) in _PICTURE_KINDS and kind in _PICTURE_KINDS:
            transition, seconds = "dissolve", 0.5
            why = "picture to picture of one subject: a dissolve"
        elif kind == "atmosphere" or (before and before.get("kind") == "atmosphere"):
            transition, seconds = "dissolve", 0.6
            why = "into or out of a drawn place: a slow dissolve"
        elif (
            planned in cinema.TRANSITIONS
            or planned.startswith("whip")
            or planned in {"zoom", "leak"}
        ):
            # A flourish the reference does not use is rationed: one in six cuts at most.
            allowed = look.is_house or look.transitions.get(
                "whip" if planned.startswith("whip") else planned, 0
            ) >= 0.15
            if allowed or flourishes * 6 <= number:
                flourishes += 0 if allowed else 1
                why = {
                    "push_up": "a page slides up into frame",
                    "wipe": "a new diagram wipes across the last picture",
                    "iris": "the frame opens on a detail",
                }.get(planned, "a change of subject")
            else:
                transition = "cut" if number % 2 else "dissolve"
                why = "the reference cuts and dissolves; a flourish here would be one too many"
        chapter = this_chapter if this_chapter is not None else chapter
        beat["transition"] = transition
        if seconds:
            beat["transition_seconds"] = seconds
        elif "transition_seconds" in beat:
            beat.pop("transition_seconds")
        decisions.append(
            {
                "intent": INTENT_OF_KIND.get(kind, "statement"),
                "treatment": kind,
                "reason": WHY.get(kind, ""),
                "emphasis": sense["emphasis"],
                "camera": (camera or {}).get("move", "own"),
                "camera_easing": (camera or {}).get("easing", ""),
                "camera_reason": camera_reason,
                "transition": transition,
                "transition_reason": why,
                "layers": [
                    name
                    for name, on in (
                        ("particles", beat.get("particles") or kind == "atmosphere"),
                        ("callouts", beat.get("callout") or kind == "annotated"),
                    )
                    if on
                ],
            }
        )
    memory["last_chapter"] = chapter
    return decisions
