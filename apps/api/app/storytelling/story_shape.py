"""The shape of a story: genre, hook, body arc and ending, chosen per film.

Every film used to get the same "case file" order and the same stock lines, so
scripts on different subjects came out nearly identical. This module reads the
subject, decides what kind of story it is, and picks one hook pattern, one body
arc and one ending from that genre's repertoire. The choice is deterministic for
a title (a rerun gives the same shape) and steers away from the shapes the most
recent films used.

The arcs are written for this project. The idea of topic-to-arc archetypes
(hook, setup, escalation, turn, button) comes from stickman-video-director's
narrative blueprints (MIT) and ViMax's genre-specific script prompts (MIT); the
"misconception first" and "build up to payoff" patterns are common explainer
structures. No wording is copied from those projects.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Pattern:
    key: str
    instruction: str


HOOKS: dict[str, Pattern] = {
    p.key: p
    for p in (
        Pattern(
            "inside_the_moment",
            "Open inside the decisive moment, in the present tense, with its time and place. "
            "No context first: the viewer arrives mid-event.",
        ),
        Pattern(
            "the_wrong_detail",
            "Open on one small physical detail from the record that does not fit the official "
            "account. Name the detail exactly, then say why it should not be there.",
        ),
        Pattern(
            "two_facts_that_clash",
            "Open with two documented facts, one sentence each, that cannot both be the whole "
            "story. Let the viewer feel the contradiction before you name it.",
        ),
        Pattern(
            "the_exact_number",
            "Open on one exact number from the evidence, said plainly, then what it measures "
            "and why it is strange.",
        ),
        Pattern(
            "last_known_moment",
            "Open on the last moment the record can account for: the last sighting, message, "
            "signal or entry. Then the silence after it.",
        ),
        Pattern(
            "ordinary_before",
            "Open on the ordinary hours before it happened, concrete and calm, so the turn "
            "lands harder. Signal the turn in the third sentence.",
        ),
        Pattern(
            "ending_first",
            "Tell how it ends in the first two sentences, then rewind: the question is not "
            "what happened but how it came to that.",
        ),
        Pattern(
            "what_everyone_believes",
            "Open on what most people believe about the subject, in one line, then the "
            "documented fact that breaks it.",
        ),
        Pattern(
            "sourced_voice",
            "Open on a short real quote from the record, word for word, then who said it, "
            "when, and why it matters. Use this only if a sourced quote exists; otherwise "
            "open on the most striking dated fact.",
        ),
        Pattern(
            "human_scale",
            "Open at human scale, something the viewer can hold or picture, then jump to the "
            "real scale of the subject in one step.",
        ),
        Pattern(
            "direct_question",
            "Open with one direct question to the viewer that the film will answer, built "
            "from a concrete detail, never a vague 'have you ever wondered'.",
        ),
    )
}

OUTROS: dict[str, Pattern] = {
    p.key: p
    for p in (
        Pattern(
            "callback",
            "Return to the exact image or detail of the opening and show how it reads now, "
            "after everything the viewer has learned.",
        ),
        Pattern(
            "open_question",
            "Say plainly what is established and what is not, then leave the single "
            "question the record cannot answer yet. Do not resolve what is unresolved.",
        ),
        Pattern(
            "what_changed",
            "End on what changed because of it: a law, a practice, a map, a habit, with its "
            "date. The story's consequence is the last beat.",
        ),
        Pattern(
            "where_it_is_now",
            "End on where it stands today: the place, the case file, the object, the people "
            "left. Concrete and present-tense.",
        ),
        Pattern(
            "human_cost",
            "End on the people it affected, by name where the record names them, and what "
            "it cost them. Quiet, no moral.",
        ),
        Pattern(
            "two_endings",
            "Lay out the two ways the story can still be read, each with its best evidence, "
            "and leave the choice open.",
        ),
        Pattern(
            "the_takeaway",
            "Give the one idea the viewer can carry away and use, tied to their own life, in "
            "a single plain sentence.",
        ),
    )
}


@dataclass(frozen=True)
class Arc:
    key: str
    label: str
    beats: tuple[str, ...]


ARCS: dict[str, Arc] = {
    a.key: a
    for a in (
        Arc(
            "reconstruction",
            "Reconstruction",
            (
                "Set the scene: who, where, when, in dated order.",
                "The discovery and the official account.",
                "The evidence that does not sit right with it.",
                "The people and what each of them said, attributed.",
                "What later evidence changed, and what it did not.",
            ),
        ),
        Arc(
            "clue_trail",
            "Clue trail",
            (
                "The first anomaly, small and specific.",
                "Each clue in the order it surfaced, with its source.",
                "The pattern the clues make together.",
                "The grounded reality behind the pattern.",
                "Verified facts separated from open questions.",
            ),
        ),
        Arc(
            "ticking_clock",
            "Ticking clock",
            (
                "A precise time stamp on a calm moment.",
                "The weak point nobody acted on.",
                "Hour by hour, the choices that narrowed the window.",
                "The single human decision that decided it.",
                "What was fixed afterwards and what was not.",
            ),
        ),
        Arc(
            "rise_and_fall",
            "Rise and fall",
            (
                "Where it started, with the constraint that shaped it.",
                "The edge that made it succeed.",
                "The cost of that edge, growing quietly.",
                "The moment it broke, dated.",
                "What was left and who paid.",
            ),
        ),
        Arc(
            "wrong_then_right",
            "Wrong, then right",
            (
                "The common belief, stated fairly.",
                "Why it seems right.",
                "The case that breaks it.",
                "The hidden assumption, named.",
                "The better explanation and what it predicts.",
            ),
        ),
        Arc(
            "build_to_payoff",
            "Build to the payoff",
            (
                "One simple piece the viewer can picture.",
                "The second piece, and how it connects.",
                "The full mechanism working together.",
                "The surprising result it produces.",
                "Where else the same idea shows up.",
            ),
        ),
        Arc(
            "two_sides",
            "Two sides",
            (
                "The shared starting point both sides agree on.",
                "Side one: its real grievance and evidence.",
                "Side two: its real grievance and evidence.",
                "The escalation, step by step.",
                "How it ended, and how close it came to ending differently.",
            ),
        ),
        Arc(
            "life_in_turns",
            "A life in turns",
            (
                "The defining moment, out of order.",
                "Origins that explain it.",
                "The first turn and its cost.",
                "The second turn, higher stakes.",
                "The legacy, measured concretely.",
            ),
        ),
    )
}


@dataclass(frozen=True)
class Genre:
    key: str
    label: str
    words: tuple[str, ...]
    tone: str
    hooks: tuple[str, ...]
    arcs: tuple[str, ...]
    outros: tuple[str, ...]
    music: dict[str, str] = field(default_factory=dict)
    look: dict[str, Any] = field(default_factory=dict)


GENRES: dict[str, Genre] = {
    g.key: g
    for g in (
        Genre(
            "true_crime",
            "True crime",
            (
                "murder", "murdered", "killed", "killer", "homicide", "body", "dead",
                "death", "police", "detective", "investigators", "suspect", "victim",
                "crime", "missing", "disappearance", "autopsy", "coroner", "case",
                "trial", "convicted", "evidence", "compactor", "strangled", "shot",
            ),
            "Restrained and exact. Respect for the victim; no gore, no relish. Short "
            "sentences in the present tense for the night itself. Facts first, theories "
            "attributed to whoever holds them.",
            ("the_wrong_detail", "last_known_moment", "ordinary_before", "two_facts_that_clash",
             "inside_the_moment", "sourced_voice"),
            ("reconstruction", "clue_trail", "ticking_clock"),
            ("open_question", "human_cost", "two_endings", "callback"),
            {"hook": "tension", "body": "pulse", "turn": "tension", "close": "solemn"},
            {"motif": "human", "accent": "red", "grade": "cold, low saturation, deep blacks"},
        ),
        Genre(
            "mystery",
            "Mystery",
            (
                "mystery", "mysterious", "unexplained", "unsolved", "vanished", "strange",
                "anomaly", "signal", "sighting", "legend", "secret", "hidden", "cipher",
            ),
            "Curious and careful. Let the viewer weigh each clue; separate what is known "
            "from what is claimed.",
            ("the_wrong_detail", "direct_question", "last_known_moment", "what_everyone_believes"),
            ("clue_trail", "wrong_then_right", "reconstruction"),
            ("open_question", "two_endings", "callback"),
            {"hook": "tension", "body": "ambient", "turn": "reveal", "close": "ambient"},
            {"motif": "archive", "accent": "amber", "grade": "muted, warm shadows"},
        ),
        Genre(
            "disaster",
            "Disaster",
            (
                "disaster", "explosion", "collapse", "crash", "sank", "sinking", "flood",
                "earthquake", "eruption", "fire", "meltdown", "derailed", "accident",
                "tsunami", "hurricane", "casualties",
            ),
            "Measured, minute by minute. The physics and the decisions, never spectacle.",
            ("inside_the_moment", "ordinary_before", "the_exact_number", "ending_first"),
            ("ticking_clock", "reconstruction"),
            ("what_changed", "human_cost", "where_it_is_now"),
            {"hook": "tension", "body": "pulse", "turn": "tension", "close": "solemn"},
            {"motif": "industrial", "accent": "orange", "grade": "high contrast, ash grey"},
        ),
        Genre(
            "war",
            "War and conflict",
            (
                "war", "battle", "army", "soldiers", "invasion", "troops", "siege", "front",
                "regiment", "general", "treaty", "bombing", "empire", "rebellion", "revolution",
            ),
            "Sober and fair to every side's documented grievances. Scale through one person "
            "or one place.",
            ("inside_the_moment", "the_exact_number", "human_scale", "sourced_voice"),
            ("two_sides", "ticking_clock", "rise_and_fall"),
            ("human_cost", "what_changed", "callback"),
            {"hook": "tension", "body": "pulse", "turn": "tension", "close": "solemn"},
            {"motif": "cartographic", "accent": "red", "grade": "desaturated, film grain"},
        ),
        Genre(
            "history",
            "History",
            (
                "century", "ancient", "king", "queen", "dynasty", "medieval", "colonial",
                "kingdom", "pharaoh", "roman", "victorian", "history", "historic", "canal",
                "expedition", "voyage", "built", "discovered",
            ),
            "Vivid and grounded. Put the viewer in the period with concrete objects, prices "
            "and places; dates do the pacing.",
            ("inside_the_moment", "what_everyone_believes", "human_scale", "sourced_voice",
             "ending_first"),
            ("rise_and_fall", "reconstruction", "two_sides", "life_in_turns"),
            ("what_changed", "where_it_is_now", "callback"),
            {"hook": "reveal", "body": "ambient", "turn": "tension", "close": "warm"},
            {"motif": "archive", "accent": "amber", "grade": "sepia-leaning, soft contrast"},
        ),
        Genre(
            "biography",
            "Biography",
            (
                "born", "childhood", "life", "career", "founder", "artist", "inventor",
                "singer", "writer", "biography", "legacy", "married", "died",
            ),
            "Close and human. The person's own words where sourced; turning points, not a "
            "list of dates.",
            ("sourced_voice", "ending_first", "inside_the_moment", "the_wrong_detail"),
            ("life_in_turns", "rise_and_fall"),
            ("human_cost", "callback", "where_it_is_now"),
            {"hook": "reveal", "body": "warm", "turn": "tension", "close": "warm"},
            {"motif": "human", "accent": "amber", "grade": "warm, gentle contrast"},
        ),
        Genre(
            "science",
            "Science",
            (
                "scientists", "experiment", "physics", "biology", "chemistry", "cells",
                "atoms", "species", "planet", "universe", "galaxy", "theory", "research",
                "study", "brain", "climate", "molecule", "quantum",
            ),
            "Clear and wondering. One mechanism at a time, each explained in a plain "
            "sentence before its name.",
            ("human_scale", "what_everyone_believes", "the_exact_number", "direct_question"),
            ("build_to_payoff", "wrong_then_right"),
            ("the_takeaway", "callback", "open_question"),
            {"hook": "reveal", "body": "ambient", "turn": "reveal", "close": "warm"},
            {"motif": "cosmic", "accent": "cyan", "grade": "clean, cool highlights"},
        ),
        Genre(
            "technology",
            "Technology",
            (
                "software", "computer", "internet", "app", "algorithm", "data", "engineers",
                "chip", "network", "ai", "robot", "startup", "hackers", "code", "machine",
            ),
            "Precise and brisk. Show the system working, then the moment it surprised its "
            "makers.",
            ("the_exact_number", "what_everyone_believes", "human_scale", "ending_first"),
            ("build_to_payoff", "rise_and_fall", "wrong_then_right"),
            ("what_changed", "the_takeaway", "where_it_is_now"),
            {"hook": "pulse", "body": "pulse", "turn": "tension", "close": "reveal"},
            {"motif": "technical", "accent": "cyan", "grade": "cool, crisp"},
        ),
        Genre(
            "business",
            "Business and money",
            (
                "company", "billion", "million", "market", "investors", "shares", "bank",
                "fraud", "profit", "revenue", "brand", "ceo", "bankrupt", "economy", "heist",
            ),
            "Sharp and concrete. Every claim with its figure and its date; follow the money.",
            ("the_exact_number", "ending_first", "two_facts_that_clash", "what_everyone_believes"),
            ("rise_and_fall", "clue_trail"),
            ("what_changed", "human_cost", "the_takeaway"),
            {"hook": "pulse", "body": "pulse", "turn": "tension", "close": "ambient"},
            {"motif": "industrial", "accent": "amber", "grade": "neutral, clean contrast"},
        ),
        Genre(
            "nature",
            "Nature",
            (
                "animals", "forest", "ocean", "river", "wildlife", "predator", "migration",
                "island", "desert", "mountain", "volcano", "reef", "whale", "birds",
            ),
            "Patient and sensory. Let places breathe; one creature or place carries the "
            "story.",
            ("human_scale", "ordinary_before", "the_exact_number", "inside_the_moment"),
            ("build_to_payoff", "ticking_clock"),
            ("where_it_is_now", "the_takeaway", "callback"),
            {"hook": "ambient", "body": "warm", "turn": "reveal", "close": "warm"},
            {"motif": "cartographic", "accent": "acid", "grade": "natural, rich greens"},
        ),
        Genre(
            "general",
            "Documentary",
            (),
            "Intelligent and accessible, original and evidence-conscious.",
            ("what_everyone_believes", "inside_the_moment", "the_exact_number", "direct_question",
             "the_wrong_detail"),
            ("reconstruction", "build_to_payoff", "wrong_then_right"),
            ("callback", "what_changed", "the_takeaway"),
            {"hook": "reveal", "body": "ambient", "turn": "tension", "close": "warm"},
            {"motif": "archive", "accent": "amber", "grade": "balanced"},
        ),
    )
}  # fmt: skip

_WORD = re.compile(r"[a-z]+")


def genre_scores(*texts: str) -> dict[str, int]:
    words: dict[str, int] = {}
    for word in _WORD.findall(" ".join(t or "" for t in texts).casefold()):
        words[word] = words.get(word, 0) + 1
    return {key: sum(words.get(w, 0) for w in g.words) for key, g in GENRES.items()}


def detect_genre(title: str, text: str = "") -> str:
    """The genre a subject reads as. The title counts three times over the body text."""
    scores = genre_scores(title, title, title, text[:20000])
    best = max(scores, key=lambda k: (scores[k], -list(GENRES).index(k)))
    return best if scores[best] >= 2 else "general"


def _seed(text: str) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16)


def _pick(options: tuple[str, ...], seed: int, avoid: set[str]) -> str:
    fresh = [o for o in options if o not in avoid] or list(options)
    return fresh[seed % len(fresh)]


def choose_shape(
    title: str,
    text: str = "",
    *,
    recent: list[dict[str, Any]] | None = None,
    genre: str | None = None,
) -> dict[str, Any]:
    """Genre, hook, arc and ending for one film, varied against ``recent`` shapes."""
    key = genre if genre in GENRES else detect_genre(title, text)
    spec = GENRES[key]
    recent = [r for r in recent or [] if isinstance(r, dict)][-4:]
    seed = _seed(f"{key}:{title.strip().casefold()}")
    hook = _pick(spec.hooks, seed, {str(r.get("hook")) for r in recent})
    arc = _pick(spec.arcs, seed // 7, {str(r.get("arc")) for r in recent[-2:]})
    outro = _pick(spec.outros, seed // 49, {str(r.get("outro")) for r in recent[-2:]})
    return {
        "genre": key,
        "genre_label": spec.label,
        "tone": spec.tone,
        "hook": hook,
        "hook_instruction": HOOKS[hook].instruction,
        "arc": arc,
        "arc_label": ARCS[arc].label,
        "arc_beats": list(ARCS[arc].beats),
        "outro": outro,
        "outro_instruction": OUTROS[outro].instruction,
        "music": dict(spec.music),
        "look": dict(spec.look),
        "banned_phrases": list(BANNED_PHRASES),
    }


def role(shape: dict[str, Any] | None, index: int, total: int) -> str:
    """What the chapter at ``index`` of ``total`` must do in this film's shape."""
    if not shape:
        from app.core.youtube_craft import chapter_role

        return chapter_role(index, total)
    beats = list(shape.get("arc_beats") or [])
    tone = f"Tone for this {shape.get('genre_label', 'documentary').lower()}: {shape.get('tone')}"
    if total <= 1:
        span = beats
    else:
        # Spread the arc's beats over the chapters in order.
        lo = round(index * len(beats) / total)
        hi = max(lo + 1, round((index + 1) * len(beats) / total))
        span = beats[lo:hi]
    body = " Body beats for this chapter: " + " ".join(span) if span else ""
    opening = (
        "OPENING. The first two or three sentences are the hook. Hook pattern: "
        f"{shape.get('hook_instruction')} Then the stakes in one concrete line and the "
        "question the film answers, in your own words, never the title read aloud. No "
        "'in this video', no promise of what the viewer will learn, no catchphrase."
    )
    closing = (
        f"CLOSING. Ending pattern: {shape.get('outro_instruction')} The last sentence is "
        "short and specific. No summary of earlier chapters, no 'in conclusion', no moral, "
        "no thanks for watching."
    )
    middle = (
        "BODY. Start on new ground, not a recap. Every beat adds a fact, a reversal or a "
        "consequence the viewer has not heard yet; never restate an earlier sentence. "
        "Put a turn in the middle ('but', 'until', 'except'). End on a new open question "
        "drawn from the evidence."
    )
    if total <= 1:
        part = f"{opening} {middle} {closing}"
    elif index <= 0:
        part = opening
    elif index >= total - 1:
        part = closing
    else:
        part = middle
    return f"{part}{body} {tone}".strip()


# Stock lines and template text that made every script sound the same, and writer-
# facing notes that leaked into narration. None of these may be spoken.
BANNED_PHRASES = (
    "let's open the case",
    "here is what we know",
    "by the end of this",
    "back to where this started",
    "raises a question that still has no simple answer",
    "what the record still can't settle",
    "that's what the evidence supports",
    "what you make of the gap",
    "in this video",
    "let's dive in",
    "buckle up",
    "stay tuned",
    "smash that like",
    "without further ado",
    "in conclusion",
    "little did they know",
    "delve",
    "tapestry",
    "testament to",
    "proof note",
    "for the editor",
    "note to the editor",
    "this film will",
    "this documentary will",
    "this video will",
    "display on screen",
)

# Template and meta text (from rules-drafted briefs and plans) that is never narration.
META_PATTERNS = re.compile(
    r"(claim ids?|phase \d|this brief|certify truth|source authenticity|interpretive tension|"
    r"omit artificial suspense|documented forces shaped it|structural draft|rewrite with ai|"
    r"word allocation|narration block|editor note|b-roll|on screen:|\[(?:music|sfx|cut)|"
    r"^so: what did the evidence change|the record so far leaves this open|"
    r"that leaves the harder part of the story still to come|a documented choice, consequence|"
    # An instruction to the writer or editor, spoken by mistake ("Detail the systemic…").
    r"^(?:detail|display|outline|summari[sz]e|highlight|illustrate|depict|insert|overlay|"
    r"cut to|fade to|establish|reconstruct) (?:the|a|an|how|why|what|where|on)\b|"
    r"\bon[- ]screen\b|\b(?:display|show|put)s? .{0,60} on (?:the )?screen)",
    re.I,
)


def stock_phrase(sentence: str) -> str | None:
    """The banned stock phrase or meta pattern a sentence contains, if any."""
    low = sentence.casefold().replace("\u2019", "'")
    for phrase in BANNED_PHRASES:
        if phrase in low:
            return phrase
    match = META_PATTERNS.search(sentence)
    return match.group(0).lower() if match else None


# How the picture is made for each genre, on top of the motif's own graphics. True crime
# and mystery never get generated people (a fabricated face next to a real victim's name
# is a falsehood) and no 3D reconstructions of the scene.
_AI_STYLE = {
    "true_crime": "documentary photograph of the location only, empty of people, low light, "
    "film grain, muted colour",
    "mystery": "documentary photograph of the place, empty of people, overcast light, film grain",
    "disaster": "archival news photograph style, wide view of the site, no identifiable people",
    "war": "archival black and white photograph style, landscape and equipment, film grain",
    "biography": "period photograph style of the places and objects of the life, no faces",
}
_NO_3D = {"true_crime", "biography"}


def genre_look(shape: dict[str, Any]) -> dict[str, Any]:
    """Creative-brief keys that direct a film by its genre (motif, accent, grade, AI look)."""
    from app.visual.direction import ACCENTS, MOTIFS

    genre = str(shape.get("genre") or "general")
    look = dict(shape.get("look") or {})
    motif = look.get("motif") if look.get("motif") in MOTIFS else "archive"
    accent = look.get("accent") if look.get("accent") in ACCENTS else "amber"
    out: dict[str, Any] = {
        "genre": genre,
        "genre_label": shape.get("genre_label"),
        "motif": motif,
        "accent_name": accent,
        "accent": list(ACCENTS[accent]),
        "signatures": list(MOTIFS[motif]["signatures"]),
        "ai_style": _AI_STYLE.get(genre, MOTIFS[motif]["ai"]),
        "grade": look.get("grade", "balanced"),
        "tone": shape.get("tone"),
    }
    if genre in _NO_3D:
        out["allow_3d"] = False
    out["reasons"] = [f"{shape.get('genre_label', 'Documentary')}: look and music set by genre"]
    return out
