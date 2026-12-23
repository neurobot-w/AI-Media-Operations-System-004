"""The storyboard for one section: what is said, what is shown, frame by frame.

A section is a fixed window on the narration timeline. The narration inside the
window is cut into segments (one per sentence, or the part of a sentence that falls
inside), each segment gets the shots that prove it, and the shots are quantised so
the section is exactly ``frames`` long.
"""

from __future__ import annotations

import re
from itertools import zip_longest
from pathlib import Path
from typing import Any

from app.sections import director, scene_spec
from app.sections.script import entities
from app.sections.subject import full_names
from app.visual import cinema, origins, web_sources
from app.visual.look import Look

MIN_SEGMENT_SECONDS = 2.6
MIN_SHOT_FRAMES = 36

# A 3D scene is used only when the sentence is set in that place ("inside the factory",
# "across the desert"). A word alone is not enough: "capital" is money, "the agency said"
# is not a building, and "in the political landscape" is not a landscape.
_IN = (
    r"\b(?:in|inside|into|at|outside|through|across|over|above|behind|beneath|under|along|"
    r"past|towards?|around|near|beyond|between|down|up)\s+(?:[\w'\u2019-]+\s+){0,3}?"
)
CROWD = re.compile(
    r"\b(?:crowds?|protest(?:er)?s|thousands of (?:people|workers|men|women|soldiers|fans))\s+"
    r"(?:\w+\s+)?(?:gather\w*|fill\w*|pour\w*|march\w*|pack\w*|lin(?:ed|ing)|storm\w*|"
    r"surround\w*|flood\w*)\b",
    re.I,
)
_THREE_D = (
    ("factory", re.compile(_IN + r"(factor(?:y|ies)|refiner(?:y|ies)|assembly lines?|"
                           r"steelworks|shipyards?)\b", re.I)),
    ("city", re.compile(r"\b(skylines?|skyscrapers?)\b", re.I)),
    ("terrain", re.compile(_IN + r"(mountains?|valleys?|deserts?|volcano(?:es)?|canyons?|"
                           r"glaciers?|isthmus|craters?)\b", re.I)),
    ("crowd", CROWD),
    ("institution", re.compile(_IN + r"(courthouses?|city hall|town hall|police station|"
                               r"parliament building|headquarters)\b", re.I)),
    ("archive", re.compile(_IN + r"(archives?|filing cabinets?|records? rooms?|"
                           r"evidence rooms?)\b", re.I)),
    ("historical_environment", re.compile(_IN + r"(temples?|ruins of|palaces?|"
                                          r"colonnades?)\b", re.I)),
)  # fmt: skip

KIND_NOTES: dict[str, dict[str, str]] = {
    "network": {
        "concept": "A node-link diagram of the people or bodies the sentence connects",
        "composition": "Boxed names on a dotted field, the lead name marked in the accent",
        "camera": "Slow pull-back as the links are drawn",
        "graphics": "Dashed links with a travelling pulse; the sentence's own verb on a link",
        "type": "graphic",
    },
    "versions": {
        "concept": "Two accounts of the same thing, side by side",
        "composition": "Two panels; the first is struck through once the second arrives",
        "camera": "Static",
        "graphics": "Words arrive one by one; a red strike across the first account",
        "type": "graphic",
    },
    "countdown": {
        "concept": "A flip clock counting the span of time the sentence states",
        "composition": "Split-flap tiles centred, unit beneath",
        "camera": "Push to the tiles",
        "graphics": "Tiles flip to the stated number; floating particles",
        "type": "graphic",
    },
    "redacted": {
        "concept": "A struck-out page with one phrase left readable (an illustration, "
        "marked as one, never a copy of a real document)",
        "composition": "A page lying at an angle on a dark desk",
        "camera": "Slow drift down the page",
        "graphics": "Bars strike out line by line; the phrase is typed and underlined",
        "type": "graphic",
    },
    "annotated": {
        "concept": "A real picture with labels read from its own source record",
        "composition": "Full frame; two leader lines to boxed labels",
        "camera": "Slow push-in",
        "graphics": "Target rings and leader-line callouts",
        "type": "image",
    },
    "atmosphere": {
        "concept": "A drawn, lit place for a moment no picture exists of",
        "composition": "Three planes: lit air, the place in silhouette, a dark foreground",
        "camera": "2.5D slide between planes with a held-camera breath",
        "graphics": "Floating dust in the light",
        "type": "graphic",
    },
    "footage": {
        "concept": "Archive film that shows the subject itself",
        "composition": "Full frame, subject centred, credit pinned bottom-left",
        "camera": "As filmed",
        "graphics": "Credit line only",
        "type": "footage",
    },
    "evidence_board": {
        "concept": "The case's real pictures pinned to a lit board, joined by red string",
        "composition": "Two to four prints on a dark cork board, the lead print largest",
        "camera": "Slow push-in with a drift while each print lands in turn",
        "graphics": "Pins and red string drawn from print to print",
        "type": "image",
    },
    "collage": {
        "concept": "Two real pictures layered as a torn-paper collage",
        "composition": "One picture full frame; a torn paper sheet carries the second",
        "camera": "Push-in on the back picture while the paper slides in",
        "graphics": "Torn paper edge, tape and a halftone print",
        "type": "image",
    },
    "still": {
        "concept": "A real picture held full frame under the narration",
        "composition": "Full frame, crop favouring the upper third",
        "camera": "Slow push-in (Ken Burns), 4-7% over the shot",
        "graphics": "Short label only when the record names the subject",
        "type": "image",
    },
    "photo": {
        "concept": "A real picture presented as a print",
        "composition": "Print on a dark ground with a soft shadow",
        "camera": "Slight drift",
        "graphics": "Caption label",
        "type": "image",
    },
    "parallax": {
        "concept": "A real picture separated into planes for depth",
        "composition": "Foreground and background planes, subject on the left third",
        "camera": "2.5D parallax move",
        "graphics": "Label",
        "type": "image",
    },
    "map": {
        "concept": "Where this happens, drawn from the atlas",
        "composition": "Region framed on the named places, route drawn between them",
        "camera": "Push-in to the route",
        "graphics": "Animated route, place labels, pings on arrival",
        "type": "map",
    },
    "globe": {
        "concept": "The distance between the places, on a turning globe",
        "composition": "Globe centred, places facing camera",
        "camera": "Orbit and push-in",
        "graphics": "Pins and arc between places",
        "type": "map",
    },
    "document": {
        "concept": "The source itself, with the quoted words marked",
        "composition": "Document page angled, highlight on the quotation",
        "camera": "Slide in, settle",
        "graphics": "Marker highlight drawn across the quote",
        "type": "document",
    },
    "evidence": {
        "concept": "The record behind the claim as an evidence card",
        "composition": "Card centre-left with publisher and date",
        "camera": "Slide in, settle",
        "graphics": "Marker underline",
        "type": "document",
    },
    "quote": {
        "concept": "The exact words, on screen as said",
        "composition": "Quotation centred, attribution under it",
        "camera": "Static",
        "graphics": "Typed-on text",
        "type": "typography",
    },
    "number": {
        "concept": "The figure the narration states",
        "composition": "Large numeral centred with its unit",
        "camera": "Static",
        "graphics": "Counter runs up to the value",
        "type": "data",
    },
    "year": {
        "concept": "The year the narration names",
        "composition": "Year centred",
        "camera": "Static",
        "graphics": "Counter to the year",
        "type": "data",
    },
    "dateflip": {
        "concept": "The date as a split-flap board",
        "composition": "Board centred",
        "camera": "Static",
        "graphics": "Flaps turn to the date",
        "type": "data",
    },
    "timeline": {
        "concept": "The dated events in order",
        "composition": "Horizontal line, events left to right",
        "camera": "Static, playhead travels",
        "graphics": "Events tick on one at a time",
        "type": "data",
    },
    "crowd": {
        "concept": "How many people, as a pictogram field",
        "composition": "Grid of figures filling the frame",
        "camera": "Static",
        "graphics": "Figures fill in rows",
        "type": "pictogram",
    },
    "terrain": {
        "concept": "The land itself as a relief model",
        "composition": "Relief in three-quarter view",
        "camera": "Slow orbit",
        "graphics": "Marker on the location",
        "type": "2d_graphic",
    },
    "blocks": {
        "concept": "Scale, as stacked blocks",
        "composition": "Blocks rising from the baseline",
        "camera": "Static",
        "graphics": "Blocks stack to the value",
        "type": "data",
    },
    "name": {
        "concept": "The person or organisation named, as a title card",
        "composition": "Name lower-left, role under it",
        "camera": "Static",
        "graphics": "Typed-on name",
        "type": "typography",
    },
    "statement": {
        "concept": "The key phrase as kinetic type (no picture was available)",
        "composition": "Phrase centred, key word in the accent colour",
        "camera": "Static",
        "graphics": "Words land in time with the voice",
        "type": "typography",
    },
    "chapter": {
        "concept": "Chapter title",
        "composition": "Title centred",
        "camera": "Static",
        "graphics": "Title reveal",
        "type": "typography",
    },
}


def window_segments(
    timeline: list[dict[str, Any]],
    script: list[dict[str, Any]],
    start: float,
    end: float,
) -> list[dict[str, Any]]:
    """The narration inside ``start``..``end``, one segment per sentence, tiling the window."""
    by_index = {s["index"]: s for s in script}
    raw: list[dict[str, Any]] = []
    for entry in timeline:
        sentence = by_index.get(entry["index"], {})
        context = {
            "chapter": sentence.get("chapter", ""),
            "chapter_index": sentence.get("chapter_index", 0),
            "scene": sentence.get("scene", ""),
            "scene_purpose": sentence.get("scene_purpose", ""),
            "visual_intention": sentence.get("visual_intention", ""),
        }
        words = [w for w in entry.get("words") or [] if start <= w["start"] < end]
        spoken_here = entry["end"] > start and entry["start"] < end
        if spoken_here and (words or not entry.get("words")):
            text = " ".join(w["word"] for w in words) if words else entry["text"]
            raw.append(
                {
                    "sentence": entry["index"],
                    "text": text,
                    "full_text": entry["text"],
                    "spoken_from": round(max(entry["start"], start) - start, 3),
                    "spoken_to": round(min(entry["end"], end) - start, 3),
                    "continues_from_previous": entry["start"] < start - 0.02,
                    "continues_into_next": entry["end"] > end + 0.02,
                    **context,
                    "claims": sentence.get("claims", []),
                    "words": [
                        {
                            "word": w["word"],
                            "start": round(w["start"] - start, 3),
                            "end": round(min(w["end"], end) - start, 3),
                        }
                        for w in words
                    ],
                    "word_timing": entry.get("word_timing", "estimated"),
                }
            )
        bite = entry.get("bite")
        if bite and bite["end"] > start and bite["start"] < end:
            # A real clip heard with its own sound: its own segment, with no narration.
            raw.append(
                {
                    "sentence": entry["index"],
                    "text": "",
                    "full_text": "",
                    "spoken_from": round(max(bite["start"], start) - start, 3),
                    "spoken_to": round(min(bite["end"], end) - start, 3),
                    "continues_from_previous": bite["start"] < start - 0.02,
                    "continues_into_next": bite["end"] > end + 0.02,
                    **context,
                    "claims": [],
                    # What is said in the clip, so it is captioned like the narration.
                    "words": [
                        {
                            "word": str(w["word"]),
                            "start": round(bite["start"] + float(w["start"]) - start, 3),
                            "end": round(min(bite["start"] + float(w["end"]), end) - start, 3),
                        }
                        for w in bite.get("words") or []
                        if start <= bite["start"] + float(w["start"]) < end
                    ],
                    "word_timing": "aligned" if bite.get("words") else "none",
                    "bite": {
                        **{k: v for k, v in bite.items() if k != "words"},
                        "offset": round(max(start - bite["start"], 0.0), 3),
                    },
                }
            )
    length = end - start
    if not raw:
        return [
            {
                "sentence": None, "text": "", "full_text": "", "start": 0.0,
                "end": round(length, 3), "spoken_from": 0.0, "spoken_to": 0.0,
                "continues_from_previous": False,
                "continues_into_next": False, "chapter": "", "chapter_index": 0, "scene": "",
                "scene_purpose": "", "visual_intention": "", "claims": [], "words": [],
                "word_timing": "none", "merged": [],
            }
        ]  # fmt: skip
    # Each segment's picture runs from where it starts speaking to where the next starts.
    for number, segment in enumerate(raw):
        segment["start"] = 0.0 if number == 0 else segment["spoken_from"]
        segment["merged"] = [segment["sentence"]]
    for number, segment in enumerate(raw):
        segment["end"] = raw[number + 1]["start"] if number + 1 < len(raw) else round(length, 3)
    merged: list[dict[str, Any]] = []
    for segment in raw:
        short = segment["end"] - segment["start"] < MIN_SEGMENT_SECONDS
        # A clip with its own sound keeps its picture to itself: narration is never laid
        # over it, and it is never folded into the sentence before. Only a sliver of one
        # left at a section edge goes with its neighbour (its sound still plays).
        apart = bool(merged) and (
            (bool(segment.get("bite")) and not short)
            or (
                bool(merged[-1].get("bite"))
                and merged[-1]["end"] - merged[-1]["start"] >= MIN_SEGMENT_SECONDS
            )
        )
        if (
            merged
            and not apart
            and (short or merged[-1]["end"] - merged[-1]["start"] < MIN_SEGMENT_SECONDS)
        ):
            last = merged[-1]
            last.pop("bite", None)
            last["end"] = segment["end"]
            last["text"] = f"{last['text']} {segment['text']}".strip()
            last["full_text"] = f"{last['full_text']} {segment['full_text']}".strip()
            last["words"] += segment["words"]
            last["spoken_to"] = segment["spoken_to"]
            last["continues_into_next"] = segment["continues_into_next"]
            last["merged"] += segment["merged"]
            last["claims"] = list(last["claims"]) + list(segment["claims"])
        else:
            merged.append(segment)
    return merged


def three_d_template(text: str, places: list[dict[str, Any]]) -> tuple[str, str] | None:
    """The 3D template a sentence is better explained by, and why; else ``None``."""
    if len(places) >= 2:
        lons = [float(p["lon"]) for p in places]
        if max(lons) - min(lons) > 25:
            names = " and ".join(p["name"] for p in places[:2])
            return "globe", f"{names} are far apart: a globe shows the distance a flat map hides."
    for template, pattern in _THREE_D:
        found = pattern.search(text)
        if found:
            return (
                template,
                f"The sentence is set in this place (“{found.group(0)}”), so it is built in 3D.",
            )
    return None


_MOTION = re.compile(
    r"\b(erupt\w*|explo\w*|march\w*|riot\w*|flood\w*|burn\w*|collaps\w*|launch\w*|"
    r"crash\w*|fled|chase\w*|storm\w*|protest\w*|fir(?:ed|ing)|speech|interview\w*|"
    r"broadcast\w*|footage|filmed|on camera|live)\b",
    re.I,
)
_DRAWN = re.compile(
    r"(\d[\d,.]*\s*(%|percent|million|billion|thousand|people|dollars|shillings)|"
    r"\b(1[5-9]\d\d|20\d\d)\b|[“\"][^”\"]{12,}[”\"])",
    re.I,
)


def media_plan(
    text: str, *, named: list[str], three_d: tuple[str, str] | None, wants_footage: bool
) -> dict[str, Any]:
    """Which kind of picture tells this sentence best, in order of preference, and why.

    Real material comes first whenever it can exist: footage when something happens
    on camera, a photograph when the sentence is about a named person or object. A 3D
    render is for places and spaces no camera recorded; drawn motion graphics carry
    numbers, dates and quotes. The renderer still falls back down the list when the
    first choice was not found or not cleared.
    """
    if named:
        order = ["footage", "picture", "graphic"] if wants_footage else ["picture", "footage", "graphic"]  # noqa: E501
        why = f"About {named[0]}: only real pictures can show a real person."
    elif three_d:
        order = ["render", "picture", "graphic"]
        why = three_d[1]
    elif wants_footage and _MOTION.search(text):
        order = ["footage", "picture", "graphic"]
        why = "Something happens on screen here: moving archive shows it best."
    elif _DRAWN.search(text):
        order = ["graphic", "picture"]
        why = "A number, date or quote: drawn on screen so the viewer can read it."
    else:
        order = ["picture", "footage", "graphic"] if not wants_footage else ["footage", "picture", "graphic"]  # noqa: E501
        why = "Real archive of the subject, with a drawn shot when none is cleared."
    return {"order": order, "reason": why}


def requirements(
    segments: list[dict[str, Any]],
    *,
    title: str,
    directives: dict[str, Any],
    memory: dict[str, Any],
    subject: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """What each segment needs on screen and how it will be searched for.

    ``subject`` is the film's own people, places and years (``subject.film_subject``):
    searches start from those anchors, never from the title's first words.
    """
    from app.sections.subject import anchors, queries_for
    from app.visual.autopilot import _keywords

    subject = subject or {}
    film_anchors = anchors(subject)

    out: list[dict[str, Any]] = []
    # At most one globe and one built scene per section: 3D is expensive and loses force.
    three_d_used: set[str] = set()
    last_template = str(memory.get("last_3d_template") or "")
    for number, segment in enumerate(segments):
        if segment.get("bite"):
            # The clip is the picture: nothing to search for, draw or build.
            out.append(
                {
                    "segment": number, "sentence": segment["sentence"], "need": "",
                    "subject": [], "film_subject": subject,
                    "seconds": round(segment["end"] - segment["start"], 3),
                    "entities": entities(""), "places": [],
                    "identity_required": [], "queries": [], "asked": [], "strict_match": False,
                    "wanted": ["user_supplied_footage"], "wants_footage": True,
                    "media_plan": ["footage"], "pictures": 0, "three_d": None,
                    "bite": dict(segment["bite"]),
                }
            )  # fmt: skip
            continue
        text = segment["full_text"] or segment["text"]
        found = entities(text)
        places = origins.find_places(text)
        seconds = segment["end"] - segment["start"]
        queries: list[str] = []
        keywords = _keywords(text, limit=4)
        title_words = _keywords(title, limit=3)
        # What the reviewer asked to see ("show the body in the compactor") is searched
        # first, on the segment whose words it matches best.
        asked = [
            phrase
            for phrase in directives.get("show") or []
            if _words_overlap(phrase, text) >= 0.5
        ]
        planned = queries_for(text, subject, keywords=keywords)
        if not film_anchors and not planned:
            planned = [keywords, title_words]
        for query in (*(_keywords(phrase, limit=4) for phrase in asked), *planned):
            query = " ".join(query.split())
            if len(query) > 3 and query.casefold() not in (q.casefold() for q in queries):
                queries.append(query)
        choice = None
        forced_3d = bool(directives.get("force_3d"))
        if directives.get("allow_3d", True) and seconds >= 3.0:
            choice = three_d_template(text, places)
            if choice and ("globe" if choice[0] == "globe" else "scene") in three_d_used:
                choice = None
            if choice and choice[0] == last_template and not directives.get("force_3d"):
                choice = None
        if directives.get("force_3d") and not three_d_used and choice is None and seconds >= 3.0:
            choice = (
                str(directives.get("force_3d_template") or "terrain"),
                "Requested in the revision instructions.",
            )
            forced_3d = True
        # Identity is a rule about people and bodies. A dam, a canyon or an ocean is a
        # subject the record should be about, which the subject match already checks.
        # "Idris" and "Uncle Denzel" are looked for under the full names the film uses.
        named = full_names(text, subject)
        named += [
            n for n in found["people_or_organisations"]
            if n not in named and not cinema.is_place_name(n)
        ]
        # A render cannot show a real person: a sentence about someone named gets their
        # picture or footage, and the 3D scene waits for a sentence about a place.
        if choice and named and not forced_3d and choice[0] != "globe":
            choice = None
        if choice:
            three_d_used.add("globe" if choice[0] == "globe" else "scene")
        wants_footage = seconds >= 4.5 and directives.get("allow_footage", True)
        out.append(
            {
                "segment": number,
                "sentence": segment["sentence"],
                "need": text,
                "subject": title_words,
                "film_subject": subject,
                "seconds": round(seconds, 3),
                "entities": found,
                "places": places,
                "identity_required": named[:2],
                "queries": queries[:5],
                "asked": asked,
                "strict_match": bool(directives.get("strict_match") or asked),
                "wanted": (
                    ["archival_footage", "archival_photograph"]
                    if seconds >= 4.5
                    else ["archival_photograph"]
                ),
                "wants_footage": wants_footage,
                "media_plan": media_plan(
                    text, named=named, three_d=choice, wants_footage=bool(wants_footage)
                ),
                "pictures": 2 if seconds >= 7.0 or (len(named) > 1 and seconds >= 4.5) else 1,
                "three_d": (
                    {"template": choice[0], "reason": choice[1], "forced": forced_3d}
                    if choice
                    else None
                ),
            }
        )
    return out


def _allocate(total: int, weights: list[float]) -> list[int]:
    """Whole frames for each weight, summing exactly to ``total``."""
    scale = sum(weights) or 1.0
    edges = [0]
    running = 0.0
    for weight in weights:
        running += weight
        edges.append(round(total * running / scale))
    return [b - a for a, b in zip(edges, edges[1:], strict=False)]


# Graphics that decorate a sentence rather than explain it. A verified real picture of the
# subject replaces one of these; maps, footage, quotes and documents are kept.
_DECORATIVE = {
    "crowd", "terrain", "blocks", "number", "year", "name", "statement", "atmosphere",
    "redacted",
}  # fmt: skip


def fitting_pictures(
    need: dict[str, Any], pictures: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The pictures that may stand under this sentence, best first: one of each person it
    names, in its order, then the rest. About nobody, any picture of the story fits.

    Idris Elba was shown while the narrator said what Denzel did.
    """
    from app.sections.sourcing import verify_identity

    names = list(need.get("identity_required") or [])
    if not names:
        return pictures
    by_name = [
        [
            p for p in pictures
            if verify_identity([name], str(p.get("record") or p.get("title") or ""))[0]
            == "identity_confirmed_by_source_record"
        ]
        for name in names
    ]  # fmt: skip
    out: list[dict[str, Any]] = []
    for turn in zip_longest(*by_name):
        out += [p for p in turn if p is not None and p not in out]
    return out


def _prefer_real_pictures(
    planned: list[dict[str, Any]],
    pictures: list[dict[str, Any]],
    spare: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Show the sourced pictures: they were researched, licensed and verified for this.

    A decorative graphic (a drawn crowd, a typed sentence) gives way first to this
    sentence's unused pictures, then to the section's other pictures (``spare``), shown
    again with a different crop and move, as the reference films do. Drawn graphics are
    what is left when a section has no picture at all.
    """
    shown = {path for beat in planned for path in beat.get("images") or []}
    waiting = [a for a in pictures if a["path"] not in shown]
    reuse = [a for a in (spare or []) if a["path"] not in shown]
    out = []
    for beat in planned:
        source = waiting or reuse
        if source and beat.get("kind") in _DECORATIVE:
            asset = source.pop(0)
            kept = {k: v for k, v in beat.items() if k.startswith("_") or k == "seconds"}
            beat = {
                **kept,
                "kind": "still",
                "images": [asset["path"]],
                "labels": [asset.get("label", "")],
                "replaced_graphic": beat.get("kind"),
            }
        out.append(beat)
    return out


# Text-only cards (a sentence or a name typed on a plain ground) may fill at most this
# share of a section, and a section right after one that showed text shows none: text
# is for the quote or number that matters, about a tenth of the film, never every
# section. The review film was 65 % text cards; the heists film had one in every section.
TEXT_SHARE = 0.10
TEXT_KINDS = {"statement", "name"}

# Composed picture scenes from the reference films: several real pictures pinned to an
# evidence board joined by string, or layered as a torn-paper collage. Each is a single
# 2.5D shot whose camera moves while the pictures arrive one by one.
COMPOSED_KINDS = ("evidence_board", "collage")
_CASE_WORDS = re.compile(
    r"\b(heist|crime|criminal|police|detective|investigat\w*|suspect\w*|evidence|case|"
    r"murder\w*|killer|trial|court|fbi|cia|kgb|spy|spies|agent|stole|theft|robber\w*|"
    r"con|scam\w*|fraud|mafia|cartel|gang|missing|vanish\w*|mystery|secret\w*)\b",
    re.I,
)


def _compose_scene(
    beat: dict[str, Any], pictures: list[str], title: str, memory: dict[str, Any]
) -> bool:
    """Turn a long still into an evidence board or a collage when the section has more
    pictures than this one; boards suit case stories, collages everything else, and the
    two alternate through the film so neither repeats back to back."""
    own = list(beat.get("images") or [])
    if beat.get("kind") != "still" or float(beat.get("seconds") or 0) < 3.5 or not own:
        return False
    others = [p for p in dict.fromkeys(pictures) if p not in own]
    if not others:
        return False
    count = int(memory.get("composed_count") or 0)
    order = COMPOSED_KINDS if _CASE_WORDS.search(title or "") else COMPOSED_KINDS[::-1]
    kind = order[count % 2]
    want = 4 if kind == "evidence_board" else 2
    # Pictures not composed before come first, so boards do not show the same prints.
    seen = set(memory.get("composed_pictures") or [])
    others.sort(key=lambda p: p in seen)
    beat["kind"] = kind
    beat["images"] = own[:1] + others[: want - 1]
    beat["labels"] = [""] * len(beat["images"])
    memory["composed_count"] = count + 1
    memory["composed_pictures"] = list(seen | set(beat["images"]))[-200:]
    return True


def limit_text_cards(beats: list[dict[str, Any]], cap: float) -> list[dict[str, Any]]:
    """Fold text cards into the neighbouring picture until they are at most ``cap`` of time.

    A folded card's frames go to the picture shot before it (or after it), so the picture
    simply holds longer under the words. With nothing beside it to fold into, the card
    stays: the narrator's own words say more than a drawn room or corridor the story
    never mentions. ``reuse_film_pictures`` keeps that case rare.
    """
    total = sum(int(b["_frames"]) for b in beats) or 1
    text = sum(int(b["_frames"]) for b in beats if b.get("kind") in TEXT_KINDS)
    if text / total <= cap:
        return beats
    out = list(beats)
    # Longest cards go first: they cost the most screen time.
    order = sorted(
        (i for i, b in enumerate(out) if b.get("kind") in TEXT_KINDS),
        key=lambda i: -int(out[i]["_frames"]),
    )
    removed: set[int] = set()
    for i in order:
        if text / total <= cap:
            break
        host = next(
            (
                j
                for j in [*range(i - 1, -1, -1), *range(i + 1, len(out))]
                if j not in removed and out[j].get("kind") not in TEXT_KINDS
            ),
            None,
        )
        if host is None:
            break
        out[host] = {**out[host], "_frames": int(out[host]["_frames"]) + int(out[i]["_frames"])}
        out[host]["seconds"] = float(out[host].get("seconds", 0)) + float(out[i].get("seconds", 0))
        out[host]["absorbed_text_card"] = True
        text -= int(out[i]["_frames"])
        removed.add(i)
    kept = [b for i, b in enumerate(out) if i not in removed]
    if kept and kept[0] is not out[0] and "transition" in out[0]:
        kept[0] = {**kept[0], "transition": out[0]["transition"]}
    return kept


def repair_plan(beats: list[dict[str, Any]], run_length: int = 4) -> list[dict[str, Any]]:
    """Targeted repair of the plan before a frame is drawn; returns what was changed.

    Fixes only the shot at fault: the fourth identical graphic in a row becomes the line
    it stands for. Text cards folded by ``limit_text_cards`` are reported here too.
    """
    repairs: list[dict[str, Any]] = []
    for number, beat in enumerate(beats):
        if beat.get("absorbed_text_card"):
            repairs.append({"shot": number + 1, "problem": "too_much_text",
                            "action": "a text card was folded into this shot"})  # fmt: skip
    pictures = {"still", "photo", "parallax", "annotated", "footage", *COMPOSED_KINDS}
    back = max(run_length, 2) - 1
    for number in range(back, len(beats)):
        run = [str(b.get("kind")) for b in beats[number - back : number + 1]]
        if len(set(run)) != 1 or run[0] in pictures or run[0] in TEXT_KINDS:
            continue
        beat = beats[number]
        words = " ".join(
            str(beat.get(k) or "") for k in ("value", "text", "phrase", "label")
        ).strip()  # fmt: skip
        if len(words.split()) < 3:
            continue
        beats[number] = {
            **{k: v for k, v in beat.items() if k.startswith("_") or k == "seconds"},
            "kind": "statement",
            "text": words,
            "transition": "dissolve",
            "repaired": run[0],
        }
        repairs.append({"shot": number + 1, "problem": "repeated_device",
                        "action": f"{run[0]} repeated: said as a line instead"})  # fmt: skip
    return repairs


FILM_PICTURES = 60
_KEPT = (
    "media_kind", "asset_type", "asset_id", "provider", "external_id", "title", "creator",
    "source_url", "file_url", "licence_name", "licence_url", "attribution", "rights_status",
    "commercial_use", "verification_status", "verification_notes", "path", "sha256",
    "content_type", "width", "height", "label", "credit", "record",
)  # fmt: skip


def remember_film_pictures(
    pool: list[dict[str, Any]], assets: dict[int, list[dict[str, Any]]], shown_ids: set[str]
) -> list[dict[str, Any]]:
    """The real pictures the film has shown so far, newest last."""
    out = {str(p["asset_id"]): p for p in pool}
    for rows in assets.values():
        for row in rows:
            if (
                row.get("media_kind") != "image" or row["asset_id"] not in shown_ids
                or str(row.get("asset_type") or "").endswith("_generated")
            ):  # fmt: skip
                continue
            out.pop(str(row["asset_id"]), None)
            out[str(row["asset_id"])] = {
                k: (str(row[k])[:600] if k == "record" else row[k]) for k in _KEPT if k in row
            }
    return list(out.values())[-FILM_PICTURES:]


def reuse_film_pictures(
    needs: list[dict[str, Any]],
    assets: dict[int, list[dict[str, Any]]],
    pool: list[dict[str, Any]],
    exclude: set[str],
) -> list[dict[str, Any]]:
    """Give a sentence with no picture one the film already showed; returns those added.

    The reference films come back to a photograph with a new crop and move rather than
    cut to something unrelated. A sentence about a person only gets that person's
    picture; one about nobody takes the least recently shown picture of the story.
    """
    ready = [
        p for p in pool if p["asset_id"] not in exclude and Path(str(p.get("path"))).is_file()
    ]
    added: list[dict[str, Any]] = []
    taken: set[str] = set()
    for number, need in enumerate(needs):
        if need.get("bite") or any(
            a["media_kind"] in {"image", "video"} for a in assets.get(number, [])
        ):
            continue
        fits = fitting_pictures(need, [p for p in ready if p["asset_id"] not in taken])
        for picture in fits[: int(need.get("pictures") or 1)]:
            taken.add(str(picture["asset_id"]))
            row = {**picture, "segment": number, "selected": True, "rejected_reason": "",
                   "reused_from_film": True, "metadata": {}}  # fmt: skip
            assets.setdefault(number, []).append(row)
            added.append(row)
    return added


def _give_cards_a_backdrop(beats: list[dict[str, Any]]) -> None:
    """A remaining card sits on the softened picture nearest to it in the section."""
    pictures = [
        (i, (b.get("images") or [None])[0]) for i, b in enumerate(beats) if b.get("images")
    ]
    for i, beat in enumerate(beats):
        if beat.get("kind") in TEXT_KINDS and pictures and not beat.get("backdrop"):
            beat["backdrop"] = min(pictures, key=lambda p: abs(p[0] - i))[1]


def build(
    *,
    segments: list[dict[str, Any]],
    needs: list[dict[str, Any]],
    assets: dict[int, list[dict[str, Any]]],
    section_index: int,
    start_frame: int,
    frames: int,
    fps: int,
    title: str,
    look: Look,
    brief: dict[str, Any] | None,
    memory: dict[str, Any],
    directives: dict[str, Any],
    voice: dict[str, Any],
    previous: dict[str, Any] | None,
    director_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Shots for the section. ``assets`` maps a segment number to its selected assets.

    ``director_plan`` is the director model's plan (``app.sections.creative_director``),
    laid over the rules plan when Claude or a paid Gemini is configured."""
    shown = memory.setdefault("shown", {})
    seconds_total = frames / fps
    edges = [round(s["start"] * fps) for s in segments] + [frames]
    beats: list[dict[str, Any]] = []
    boards_here = 0  # one composed board or collage per section, at most
    for number, segment in enumerate(segments):
        need = needs[number]
        span = edges[number + 1] - edges[number]
        if span <= 0:
            continue
        chosen = assets.get(number, [])
        if segment.get("bite"):
            bite = segment["bite"]
            record = next((a for a in chosen if a["media_kind"] == "video"), None)
            beats.append(
                {
                    "kind": "footage", "natural_sound": True, "own_look": False,
                    "url": str(bite["video"]), "clip": str(bite["video"]),
                    "clip_offset": float(bite.get("offset") or 0.0),
                    "label": "", "credit": str(bite.get("credit") or "")[:90],
                    "speaker": str(bite.get("speaker") or "")[:60],
                    "heard": str(bite.get("heard") or "")[:400],
                    "seconds": span / fps, "_frames": span, "_segment": number,
                    "_assets": [record] if record else [],
                    # Straight in and straight out: a real recording is not dressed up.
                    "transition": "cut", "camera": None,
                }
            )  # fmt: skip
            continue
        pictures = [a for a in chosen if a["media_kind"] == "image"]
        clips = [a for a in chosen if a["media_kind"] == "video"]
        planned = origins.plan_beats(
            narration=segment["text"] or title,
            title=title,
            chapter_title=segment["chapter"],
            images=[a["path"] for a in pictures],
            image_labels=[a.get("label", "") for a in pictures],
            seconds=span / fps,
            look=look,
            brief=brief,
            clips=[
                {
                    "url": a["path"],
                    "start": 0.0,
                    "label": a.get("label", ""),
                    "credit": a.get("credit", ""),
                    "provider": a.get("provider"),
                    "external_id": a.get("asset_id"),
                    "source_url": a.get("source_url"),
                    "license_name": a.get("licence_name"),
                    "rights_status": a.get("rights_status"),
                    "title": a.get("title"),
                    "sentence": int(a.get("sentence_in_segment") or 0),
                    "own_look": a.get("asset_type") == "2d_generated",
                }
                for a in clips[:1]
            ],
            shown=shown,
        )
        planned = _prefer_real_pictures(
            planned,
            pictures,
            fitting_pictures(
                need,
                [
                    a for other, rows in sorted(assets.items()) if other != number
                    for a in rows if a["media_kind"] == "image"
                ],
            ),
        )
        if directives.get("pace") == "slower" and len(planned) > 1:
            planned = planned[: max(1, len(planned) - 1)]
        counts = _allocate(span, [float(b["seconds"]) for b in planned])
        kept: list[tuple[dict[str, Any], int]] = []
        for beat, count in zip(planned, counts, strict=True):
            if kept and count < MIN_SHOT_FRAMES:
                kept[-1] = (kept[-1][0], kept[-1][1] + count)
            else:
                kept.append((beat, count))
        if len(kept) > 1 and kept[0][1] < MIN_SHOT_FRAMES:
            kept[1] = (kept[1][0], kept[1][1] + kept[0][1])
            kept.pop(0)
        # Every picture of the section, so one shown again under another sentence keeps
        # its asset record (and its rights) on the shot.
        by_path = {a["path"]: a for rows in assets.values() for a in rows} | {
            a["path"]: a for a in chosen
        }
        section_pictures = [
            a["path"]
            for a in fitting_pictures(
                need,
                [a for _, rows in sorted(assets.items()) for a in rows
                 if a["media_kind"] == "image"],
            )
        ]  # fmt: skip
        for beat, count in kept:
            beat["seconds"] = count / fps
            beat["_frames"] = count
            beat["_segment"] = number
            if not boards_here and _compose_scene(beat, section_pictures, title, memory):
                boards_here += 1
            used: list[dict[str, Any]] = []
            if beat["kind"] == "footage":
                beat["clip"] = beat["url"]
                used = [by_path[beat["url"]]] if beat["url"] in by_path else []
            for path in beat.get("images") or []:
                if path in by_path:
                    used.append(by_path[path])
            beat["_assets"] = used
            credits = [web_sources.on_screen_credit(u) for u in used]
            if any(credits):
                beat["web_credit"] = next(c for c in credits if c)
                if beat["kind"] == "footage":
                    beat["credit"] = ""
            beats.append(beat)
    if not beats:
        beats = [{"kind": "statement", "text": title, "seconds": seconds_total, "_frames": frames,
                  "_segment": 0, "_assets": [], "transition": "cut"}]  # fmt: skip
    cap = float(directives.get("text_share", TEXT_SHARE))
    if memory.get("text_last_section") and "text_share" not in directives:
        cap = 0.0
    beats = limit_text_cards(beats, cap)
    memory["text_last_section"] = any(b.get("kind") in TEXT_KINDS for b in beats)
    repairs = repair_plan(beats, 3 if directives.get("vary") else 4)
    _give_cards_a_backdrop(beats)
    # The first cut of a section continues the sentence in progress: no flourish there.
    if segments and segments[0]["continues_from_previous"]:
        beats[0]["transition"] = "cut"
    elif previous:
        beats[0]["transition"] = "dissolve"
    else:
        beats[0]["transition"] = "cut"
    if directives.get("transitions") == "cuts_only":
        for beat in beats:
            beat["transition"] = "cut"

    # The Creative Director decides camera and transition for every beat from what its
    # sentence is doing and from the reference profile's own mix.
    decisions = director.direct(
        beats,
        sentences=[str(segments[int(b["_segment"])]["text"]) for b in beats],
        chapters=[segments[int(b["_segment"])]["chapter"] for b in beats],
        look=look,
        section_index=section_index,
        first_number=int(memory.get("shot_count") or 0),
        previous_chapter=memory.get("last_chapter"),
        memory=memory,
    )
    if director_plan:
        from app.sections import creative_director

        creative_director.apply(
            beats, decisions, director_plan,
            cuts_only=directives.get("transitions") == "cuts_only",
        )  # fmt: skip
    if directives.get("transitions") == "cuts_only":
        for beat in beats:
            beat["transition"] = "cut"
            beat.pop("transition_seconds", None)
    for beat in beats:
        if beat.get("natural_sound"):
            # A real recording plays as it was shot: cut in, no added camera move.
            beat["transition"] = "cut"
            beat.pop("transition_seconds", None)
            beat.pop("camera", None)
    memory["shot_count"] = int(memory.get("shot_count") or 0) + len(beats)

    shots: list[dict[str, Any]] = []
    cursor = 0
    for number, beat in enumerate(beats):
        count = int(beat.pop("_frames"))
        segment_number = int(beat.pop("_segment"))
        used = beat.pop("_assets")
        segment = segments[segment_number]
        need = needs[segment_number]
        a, b = cursor / fps, (cursor + count) / fps
        words = [w for w in segment["words"] if a <= w["start"] < b]
        kind = str(beat["kind"])
        is_3d = any(u.get("asset_type") == "3d_generated" for u in used)
        notes = KIND_NOTES.get(kind, KIND_NOTES["statement"])
        events = origins.beat_events(beat)
        nxt = beats[number + 1] if number + 1 < len(beats) else None
        shots.append(
            {
                "shot_id": f"S{section_index + 1:03d}-{number + 1:02d}",
                "number": number + 1,
                "kind": kind,
                "start_frame": cursor,
                "end_frame": cursor + count,
                "frames": count,
                "absolute_start_frame": start_frame + cursor,
                "absolute_end_frame": start_frame + cursor + count,
                "start_seconds": round(a, 4),
                "end_seconds": round(b, 4),
                "script_context": {
                    "chapter": segment["chapter"],
                    "scene": segment["scene"],
                    "purpose": segment["scene_purpose"],
                    "sentence_indexes": segment["merged"],
                },
                "narration": " ".join(w["word"] for w in words) or segment["text"],
                "word_alignment": words,
                "word_timing": segment["word_timing"],
                "visual_concept": (
                    f"Procedural 3D environment ({used[0].get('title')})"
                    if is_3d
                    else notes["concept"]
                ),
                "asset_requirement": {
                    "need": need["need"],
                    "wanted": need["wanted"],
                    "identity_required": need["identity_required"],
                },
                "search_plan": need["queries"],
                "assets": [
                    {
                        "asset_id": u.get("asset_id"),
                        "asset_type": u.get("asset_type"),
                        "provider": u.get("provider"),
                        "title": u.get("title"),
                        "licence": u.get("licence_name"),
                        "verification_status": u.get("verification_status"),
                        "reused_from_film": bool(u.get("reused_from_film")),
                    }
                    for u in used
                ],
                "generated_asset": (
                    {"type": "3d", "detail": used[0].get("render")}
                    if is_3d
                    else {"type": "2d_motion_graphic", "template": kind}
                    if notes["type"] not in {"image", "footage"}
                    else None
                ),
                "composition": notes["composition"],
                "camera": "Animated 3D camera move" if is_3d else notes["camera"],
                "motion_graphics": notes["graphics"],
                "lighting": (
                    "Key sun with cool area fill (Cycles)"
                    if is_3d
                    else "Graded to the profile; vignette draws the eye to centre"
                ),
                "colour_grade": {
                    "profile": look.profile,
                    "saturation": look.saturation,
                    "contrast": look.contrast,
                    "grain": look.grain,
                    "accent": list(look.accent),
                },
                "sound_effects": events,
                "voiceover": {
                    "voice": voice.get("voice_id"),
                    "provider": voice.get("provider"),
                    "text": " ".join(w["word"] for w in words) or segment["text"],
                },
                "sound": "clip" if beat.get("natural_sound") else "narration",
                "transition_in": beat.get("transition", "cut"),
                "transition_out": nxt.get("transition", "cut") if nxt else "to_next_section",
                "evidence": {"claims": segment["claims"]},
                "rights": [
                    {
                        "asset_id": u.get("asset_id"),
                        "licence": u.get("licence_name"),
                        "attribution": u.get("attribution"),
                        "commercial_use": u.get("commercial_use"),
                    }
                    for u in used
                ],
                "three_d_requested": need.get("three_d"),
                "three_d_skipped": need.get("three_d_skipped"),
                "direction": decisions[number],
                "beat": beat,
            }
        )
        cursor += count
    if cursor != frames:  # arithmetic guard: the last shot absorbs any difference
        shots[-1]["frames"] += frames - cursor
        shots[-1]["end_frame"] = frames
        shots[-1]["absolute_end_frame"] = start_frame + frames
        shots[-1]["end_seconds"] = round(frames / fps, 4)
    for shot in shots:
        shot["beat"]["seconds"] = shot["frames"] / fps
    kinds: dict[str, int] = {}
    for shot in shots:
        kinds[shot["kind"]] = kinds.get(shot["kind"], 0) + 1
    # Every shot is checked against the SceneSpec schema, frame for frame, before render.
    scene_plan = scene_spec.validate_board(shots, frames, fps)
    return {
        "scene_plan": scene_plan,
        "repairs": repairs,
        "section": section_index + 1,
        "start_frame": start_frame,
        "end_frame": start_frame + frames,
        "frames": frames,
        "fps": fps,
        "seconds": round(frames / fps, 4),
        "segments": [
            {k: v for k, v in s.items() if k != "words"} | {"word_count": len(s["words"])}
            for s in segments
        ],
        "shots": shots,
        "shot_count": len(shots),
        "kinds": kinds,
        "continues_from_previous": bool(segments and segments[0]["continues_from_previous"]),
        "continues_into_next": bool(segments and segments[-1]["continues_into_next"]),
    }


_DIRECTIVES: tuple[tuple[str, re.Pattern[str], dict[str, Any]], ...] = (
    ("No music in this section", re.compile(r"\b(no|remove|without|drop|cut the) music\b", re.I),
     {"music": "none"}),
    ("No sound effects", re.compile(r"\b(no|remove|without) (sound effects|sfx)\b", re.I),
     {"sfx": "none"}),
    ("Fewer sound effects", re.compile(r"\b(fewer|less|reduce) (sound effects|sfx)\b", re.I),
     {"sfx": "fewer"}),
    ("Different visual treatments: no device four times in a row",
     re.compile(r"\b(vary|varied|different) (the )?(visual )?(treatments?|devices?|graphics)\b",
                re.I),
     {"vary": True}),
    ("No 3D shot", re.compile(r"\b(no|remove|without) 3-?d\b", re.I), {"allow_3d": False}),
    ("Less text on screen: pictures instead of text cards",
     re.compile(r"\b(too much|less|fewer|no more|reduce( the)?|cut( the)?) (on-?screen )?"
                r"(text|words|writing|text cards?|title cards?|cards)\b|\btext[- ]heavy\b", re.I),
     {"text_share": 0.08}),
    ("Pictures must match the narration",
     re.compile(r"\b(no|not|bad|poor|wrong)( an?)? (image|picture|visual)s?[ -]"
                r"(alignment|match(ing)?|sync)\b|\bnot a representation\b|"
                r"\b(images?|pictures?|visuals?) (do(es)? not|don'?t) match\b", re.I),
     {"replace_assets": True, "strict_match": True}),
    ("Add a 3D shot", re.compile(r"\b(add|use|include|more) (a )?3-?d\b", re.I),
     {"force_3d": True}),
    ("Replace the pictures", re.compile(r"\b(different|replace|change|new|other|better) "
                                        r"(the )?(pictures?|images?|photos?|footage|clips?|"
                                        r"visuals?)\b", re.I), {"replace_assets": True}),
    ("Use the material you added (where it matches the narration)",
     re.compile(r"\b(use|include|add|put in|with) (my|the|our) (own |added |uploaded |new )*"
                r"(materials?|pictures?|images?|photos?|clips?|footage|files?|uploads?)\b", re.I),
     {"use_materials": True}),
    ("No archive film", re.compile(r"\b(no|remove|without) (footage|video clips?|film)\b", re.I),
     {"allow_footage": False}),
    ("Slower pace", re.compile(r"\b(slower|slow down|fewer cuts|hold longer)\b", re.I),
     {"pace": "slower"}),
    ("Straight cuts only",
     re.compile(r"\b(straight cuts only|cuts only|no transitions|straight cuts)\b", re.I),
     {"transitions": "cuts_only"}),
    ("Quieter music", re.compile(r"\b(quieter|lower|softer) music\b|music (is )?too loud", re.I),
     {"music_gain_db": -5.0}),
    ("Louder music", re.compile(r"\b(louder|raise the) music\b|music (is )?too quiet", re.I),
     {"music_gain_db": 4.0}),
)  # fmt: skip
_MOOD = re.compile(
    r"\bmusic\b[^.]*?\b(tension|tense|warm|solemn|pulse|reveal|ambient)\b|"
    r"\b(tension|tense|warm|solemn|pulse|reveal|ambient)\b[^.]*?\bmusic\b",
    re.I,
)
_TEMPLATE = re.compile(
    r"\b(globe|terrain|city|factory|crowd|historical|institution|archive|network)\b", re.I
)


_QUOTED = re.compile(r"[\"“”']([^\"“”']{6,140})[\"“”']")
_SHOW = re.compile(
    r"\b(?:show|picture of|image of|depict|illustrate)\s+(?:me\s+|us\s+)?(?:the\s+|a\s+)?"
    r"([a-z][^.,;!?\n]{3,80})",
    re.I,
)


def _words_overlap(phrase: str, text: str) -> float:
    wanted = {w for w in re.findall(r"[a-z]{4,}", phrase.casefold())}
    if not wanted:
        return 0.0
    return len(wanted & set(re.findall(r"[a-z]{4,}", text.casefold()))) / len(wanted)


def interpret(instructions: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Revision instructions as concrete directives, and what could not be applied.

    Only stated, recognisable requests are acted on. Anything else is kept verbatim
    under ``not_interpreted`` so the reviewer can see it was not silently dropped.
    """
    directives: dict[str, Any] = {}
    understood: list[str] = []
    remaining = instructions or ""
    for label, pattern, effect in _DIRECTIVES:
        if pattern.search(instructions or ""):
            directives.update(effect)
            understood.append(label)
            remaining = pattern.sub("", remaining)
    mood = _MOOD.search(instructions or "")
    if mood and "music" not in directives:
        value = (mood.group(1) or mood.group(2)).lower()
        directives["music"] = "tension" if value == "tense" else value
        understood.append(f"Music mood: {directives['music']}")
        remaining = _MOOD.sub("", remaining)
    if directives.get("force_3d"):
        template = _TEMPLATE.search(instructions or "")
        if template:
            name = template.group(1).lower()
            directives["force_3d_template"] = (
                "historical_environment" if name == "historical" else name
            )
    # A quoted line from the script, or "show X", is a request to picture that moment.
    show = [m.group(1).strip() for m in _QUOTED.finditer(instructions or "")]
    show += [m.group(1).strip() for m in _SHOW.finditer(instructions or "")]
    show = [p for p in dict.fromkeys(show) if len(p.split()) >= 2]
    if show:
        directives["show"] = show[:4]
        directives.setdefault("replace_assets", True)
        understood.append("Picture what the narration says: " + "; ".join(show[:4]))
        for phrase in show:
            remaining = remaining.replace(phrase, "")
        remaining = _SHOW.sub("", _QUOTED.sub("", remaining)).replace('""', "")
    for key, value in (overrides or {}).items():
        directives[key] = value
        understood.append(f"{key} = {value}")
    leftover = re.sub(r"[\s,.;:]+", " ", remaining).strip()
    directives["understood"] = understood
    directives["not_interpreted"] = leftover if len(leftover) > 3 else ""
    return directives
