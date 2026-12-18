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
    """ASS overrides for the subtitles filter.

    Captions sit low in the frame, in the lower third, medium-small, so they read
    without covering the picture's subject. A profile can ask for the middle of the frame
    with ``layout: center``.
    """
    c = dict(captions or {})
    size = float(c.get("size") or 0.034)  # line height as a share of frame height
    size = min(max(size, 0.026), 0.042)  # medium to small, never a headline
    font_size = max(8, round(size * _ASS_HEIGHT / 1.15))
    bold = 1 if str(c.get("weight") or "regular") == "bold" else 0
    box = str(c.get("box") or "outline")
    if box == "box":
        border = "BorderStyle=3,Outline=2,Shadow=0,BackColour=&H64000000"
    elif box == "none":
        border = "BorderStyle=1,Outline=0.8,Shadow=0.8,BackColour=&H96000000"
    else:
        border = "BorderStyle=1,Outline=1.2,Shadow=0.8,BackColour=&H96000000"
    if str(c.get("layout") or "bottom") != "center":
        bottom = float(c.get("position_y") or 0.9)  # bottom edge of the caption
        # Never higher than the lower fifth, whatever a reference video measured.
        margin_v = max(4, round((1.0 - min(max(bottom, 0.84), 0.96)) * _ASS_HEIGHT))
        placement = f"Alignment=2,MarginV={margin_v}"
    else:
        # SRT styles use the legacy SSA numbering, where 10 is the middle of the frame.
        placement = "Alignment=10,MarginV=0"
    return (
        f"FontName=DejaVu Sans,FontSize={font_size},Bold={bold},"
        f"PrimaryColour={_ass_colour(c.get('colour'))},OutlineColour=&H00101010,"
        f"{border},{placement},MarginL=90,MarginR=90,WrapStyle=0"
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


PHRASE_WORDS = 5
PHRASE_CHARS = 34


def chunk_words(words: list[str], max_words: int, max_chars: int | None = None) -> list[list[str]]:
    """Split into chunks of at most ``max_words``, breaking after punctuation first.

    With ``max_chars`` a chunk also never runs longer than one short line.
    """
    max_words = max(1, int(max_words))
    chunks: list[list[str]] = []
    current: list[str] = []
    for word in words:
        if max_chars and current and len(" ".join([*current, word])) > max_chars:
            chunks.append(current)
            current = []
        current.append(word)
        ends = word.rstrip("\"'\u201d)")[-1:] in {".", ",", "?", "!", ";", ":", "\u2014"}
        if len(current) >= max_words or (ends and len(current) >= max(2, max_words // 2)):
            chunks.append(current)
            current = []
    if current:
        fits = not max_chars or (chunks and len(" ".join([*chunks[-1], current[0]])) <= max_chars)
        if chunks and len(current) == 1 and len(chunks[-1]) < max_words + 1 and fits:
            chunks[-1].append(current[0])
        else:
            chunks.append(current)
    return chunks


def rechunk_srt(
    text: str, max_words: int, case: str = "sentence", max_chars: int | None = None
) -> str:
    """Re-cut every cue into short chunks timed by word share."""
    out: list[str] = []
    number = 0
    for match in _CUE.finditer(text.replace("\r\n", "\n")):
        start, end = _seconds(match.group(2)), _seconds(match.group(3))
        words = match.group(4).split()
        if not words:
            continue
        chunks = chunk_words(words, max_words, max_chars)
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


_SENTENCE_END = (".", "?", "!", ";")


def _split_long(words: list[tuple[str, float, float]], max_words: int):
    """Halve a long sentence at the comma nearest its middle (else the middle word)."""
    if len(words) <= max_words:
        return [words]
    middle = len(words) / 2
    commas = [i + 1 for i, w in enumerate(words[:-1]) if w[0][-1:] in {",", ":", "\u2014"}]
    cut = min(commas, key=lambda i: abs(i - middle)) if commas else round(middle)
    if commas and abs(cut - middle) > len(words) / 3:
        cut = round(middle)
    cut = min(max(cut, 1), len(words) - 1)
    return _split_long(words[:cut], max_words) + _split_long(words[cut:], max_words)


def sentence_srt(text: str, max_words: int = 14, min_words: int = 4) -> str:
    """Re-cut subtitles so each caption is one sentence.

    Words keep the timing of the cue they came from (shared by length inside it), then
    are regrouped at sentence ends. A sentence longer than ``max_words`` is split at its
    most natural comma; a fragment shorter than ``min_words`` joins its neighbour, so a
    caption is never a lone word and never a paragraph.
    """
    timed: list[tuple[str, float, float]] = []
    for match in _CUE.finditer(text.replace("\r\n", "\n")):
        start, end = _seconds(match.group(2)), _seconds(match.group(3))
        words = match.group(4).split()
        if not words or end <= start:
            continue
        total = sum(len(w) + 1 for w in words)
        t = start
        for word in words:
            span = (end - start) * (len(word) + 1) / total
            timed.append((word, t, t + span))
            t += span
    sentences: list[list[tuple[str, float, float]]] = []
    current: list[tuple[str, float, float]] = []
    for item in timed:
        current.append(item)
        if item[0].rstrip("\"'\u201d)")[-1:] in _SENTENCE_END:
            sentences.append(current)
            current = []
    if current:
        sentences.append(current)
    pieces: list[list[tuple[str, float, float]]] = []
    for sentence in sentences:
        parts = _split_long(sentence, max_words)
        for part in parts:
            short = len(part) < min_words
            if short and pieces and len(pieces[-1]) + len(part) <= max_words + 2:
                pieces[-1] = pieces[-1] + part
            else:
                pieces.append(list(part))
    # a short opener joins the caption after it
    merged: list[list[tuple[str, float, float]]] = []
    for piece in pieces:
        if merged and len(merged[-1]) < min_words and len(merged[-1]) + len(piece) <= max_words + 2:
            merged[-1] = merged[-1] + piece
        else:
            merged.append(piece)
    out = []
    for number, piece in enumerate(merged, start=1):
        line = " ".join(w for w, _, _ in piece)
        out.append(f"{number}\n{_stamp(piece[0][1])} --> {_stamp(piece[-1][2])}\n{line}\n")
    return "\n".join(out)
