"""Burned-caption styling from a production profile.

The profile's ``captions`` section (position, size, words per chunk, weight,
box, colour) becomes an ASS ``force_style`` for FFmpeg's subtitles filter, and
long subtitle cues are re-cut into short chunks timed in proportion to their
words, so on-screen captions read like the reference's short centred phrases.
"""

from __future__ import annotations

import re
from typing import Any

# libass scales styles against a 288-line script by default (PlayResY).
_ASS_HEIGHT = 288


def _ass_colour(rgb: Any, alpha: int = 0) -> str:
    try:
        r, g, b = (max(0, min(int(c), 255)) for c in list(rgb)[:3])
    except (TypeError, ValueError):
        r, g, b = 244, 244, 240
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def force_style(captions: dict[str, Any] | None) -> str:
    """ASS overrides for the subtitles filter; empty input gives the house style."""
    c = dict(captions or {})
    if not c:
        return (
            "FontName=DejaVu Sans,FontSize=13,Bold=1,"
            "PrimaryColour=&H00F4F4F0,OutlineColour=&H00101010,BackColour=&H96000000,"
            "BorderStyle=1,Outline=1.6,Shadow=1,MarginV=20,MarginL=40,MarginR=40"
        )
    size = float(c.get("size") or 0.036)  # line height as a share of frame height
    font_size = max(8, round(size * _ASS_HEIGHT / 1.15))
    bottom = float(c.get("position_y") or 0.9)  # bottom edge of the caption
    margin_v = max(4, round((1.0 - min(max(bottom, 0.5), 0.99)) * _ASS_HEIGHT))
    bold = 1 if str(c.get("weight") or "bold") == "bold" else 0
    box = str(c.get("box") or "outline")
    if box == "box":
        border = "BorderStyle=3,Outline=2,Shadow=0,BackColour=&H64000000"
    elif box == "none":
        border = "BorderStyle=1,Outline=0.6,Shadow=0.6,BackColour=&H96000000"
    else:
        border = "BorderStyle=1,Outline=1.6,Shadow=1,BackColour=&H96000000"
    return (
        f"FontName=DejaVu Sans,FontSize={font_size},Bold={bold},"
        f"PrimaryColour={_ass_colour(c.get('colour'))},OutlineColour=&H00101010,"
        f"{border},Alignment=2,MarginV={margin_v},MarginL=60,MarginR=60"
    )


_CUE = re.compile(
    r"(\d+)\s*\n(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*\n(.*?)(?:\n\n|\Z)",
    re.S,
)


def _seconds(stamp: str) -> float:
    h, m, rest = stamp.replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)


def _stamp(value: float) -> str:
    value = max(value, 0.0)
    h, rem = divmod(value, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:06.3f}".replace(".", ",")


def chunk_words(words: list[str], max_words: int) -> list[list[str]]:
    """Split into chunks of at most ``max_words``, breaking after punctuation first."""
    max_words = max(1, int(max_words))
    chunks: list[list[str]] = []
    current: list[str] = []
    for word in words:
        current.append(word)
        ends = word[-1:] in {".", ",", "?", "!", ";", ":"}
        if len(current) >= max_words or (ends and len(current) >= max(2, max_words // 2)):
            chunks.append(current)
            current = []
    if current:
        if chunks and len(current) == 1 and len(chunks[-1]) < max_words + 1:
            chunks[-1].append(current[0])
        else:
            chunks.append(current)
    return chunks


def rechunk_srt(text: str, max_words: int, case: str = "sentence") -> str:
    """Re-cut every cue into short chunks timed by word share."""
    out: list[str] = []
    number = 0
    for match in _CUE.finditer(text.replace("\r\n", "\n")):
        start, end = _seconds(match.group(2)), _seconds(match.group(3))
        words = match.group(4).split()
        if not words:
            continue
        chunks = chunk_words(words, max_words)
        total = sum(len(" ".join(c)) for c in chunks) or 1
        t = start
        for chunk in chunks:
            line = " ".join(chunk)
            span = (end - start) * len(line) / total
            if case == "upper":
                line = line.upper()
            elif case == "lower":
                line = line.lower()
            number += 1
            out.append(f"{number}\n{_stamp(t)} --> {_stamp(t + span)}\n{line}\n")
            t += span
    return "\n".join(out)
