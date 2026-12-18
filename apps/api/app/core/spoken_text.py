"""Keep production directions out of anything a viewer hears or reads.

A script model sometimes leaves notes to the editor inside the narration ("Editor note:
show archival photograph of ..."). They are instructions, not narration, so they are
removed before the text is saved, voiced, planned into pictures or captioned.
"""

from __future__ import annotations

import re

_SENTENCE = re.compile(r"(?<=[.!?][\"\u201d])\s+|(?<=[.!?])\s+")
# A sentence that opens with a direction label is a direction to its end.
_LABEL = re.compile(
    r"^\W*(?:editor(?:'s|\u2019s|ial)?\s+notes?|note\s+to\s+(?:the\s+)?editor|director(?:'s|\u2019s)?"
    r"\s+notes?|production\s+notes?|visual\s+(?:note|cue|direction)s?|visuals?|on[\s-]?screen"
    r"(?:\s+text)?|b[\s-]?roll|sfx|sound\s+(?:effect|cue)s?|music(?:\s+cue)?|cut\s+to|fade\s+(?:in|out)"
    r"|voice[\s-]?over|vo|narrator|graphic|caption|lower\s+third|scene\s+\d+|shot\s+\d+)\s*[:\u2014-]",
    re.IGNORECASE,
)
# Bracketed stage directions: [show map], (pause), <b-roll>.
_BRACKETED = re.compile(r"\[[^\]]{0,300}\]|<[^>]{0,300}>|\((?:[^()]{0,200})\)")
_DIRECTION_WORDS = re.compile(
    r"\b(show|display|cut|insert|overlay|b-?roll|fade|zoom|pan|pause|beat|music|sfx|sound|"
    r"graphic|caption|footage|photo(?:graph)?|image|visual|on-?screen|title card)\b",
    re.IGNORECASE,
)


def _drop_bracketed(match: re.Match[str]) -> str:
    inner = match.group(0)
    # Ordinary parentheses in prose ("Mount Kenya (5,199 m)") stay.
    if inner.startswith("(") and not _DIRECTION_WORDS.search(inner):
        return inner
    return " "


def is_direction(sentence: str) -> bool:
    return bool(_LABEL.match(sentence.strip()))


def spoken_text(text: str | None) -> str:
    """The narration without notes to the editor or bracketed stage directions."""
    cleaned = _BRACKETED.sub(_drop_bracketed, str(text or ""))
    kept = [s.strip() for s in _SENTENCE.split(cleaned.strip()) if s.strip()]
    kept = [s for s in kept if not is_direction(s)]
    return re.sub(r"\s+([,.;:!?])", r"\1", re.sub(r"\s+", " ", " ".join(kept))).strip()


def directions_in(text: str | None) -> list[str]:
    """Directions still present in a text, for quality checks."""
    source = str(text or "")
    found = [s.strip() for s in _SENTENCE.split(source.strip()) if is_direction(s)]
    found += [
        m.group(0)
        for m in _BRACKETED.finditer(source)
        if not m.group(0).startswith("(") or _DIRECTION_WORDS.search(m.group(0))
    ]
    return found
