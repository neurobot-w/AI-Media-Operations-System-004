# ruff: noqa: E501
"""Deterministic 'would anyone click this?' scoring for topic candidates.

This is a transparent heuristic, not audience data. It rewards the traits of
topics people actually watch (specific, conflict/stakes, curiosity gap, recent
reason-to-watch, a concrete named subject) and penalises generic overviews, so
mediocre topics stop reaching the proposal stage when stronger ones exist.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_GENERIC = re.compile(
    r"^(an? )?(introduction|overview|guide|history|basics|summary|list|top \d+|news|update)\b",
    re.I,
)
_CONFLICT = re.compile(
    r"\b(war|ban|banned|scandal|collapse|crash|fraud|secret|hidden|lie|fail|failed|"
    r"fall|betray|rivalry|feud|crisis|controvers\w*|backlash|leak\w*|exposed|"
    r"mystery|vanish\w*|shock\w*|record|biggest|worst|first|last|never|truth)\b",
    re.I,
)
_CURIOSITY = re.compile(
    r"\b(why|how|what really|truth|secret|untold|real story|nobody|inside)\b|\?", re.I
)
_RECENT = re.compile(r"\b(this week|today|just|new|latest|breaking|announced|2025|2026)\b", re.I)
_NUMBER = re.compile(r"\b\d[\d,.]*\b")


@dataclass(frozen=True, slots=True)
class Watchability:
    score: float
    reasons: tuple[str, ...]


def score_watchability(
    title: str,
    *,
    trend_types: list[str] | tuple[str, ...] = (),
    source_count: int = 0,
) -> Watchability:
    text = " ".join(title.split())
    words = text.split()
    score = 40.0
    reasons: list[str] = []
    if _CONFLICT.search(text):
        score += 16
        reasons.append("stakes or conflict")
    if _CURIOSITY.search(text):
        score += 10
        reasons.append("curiosity gap")
    if _NUMBER.search(text):
        score += 5
        reasons.append("concrete number")
    capitalised = sum(1 for w in words[1:] if w[:1].isupper())
    if capitalised >= 1:
        score += 8
        reasons.append("named subject")
    if _RECENT.search(text) or {"trending_now", "recent_context"} & set(trend_types):
        score += 12
        reasons.append("reason to watch now")
    if 4 <= len(words) <= 14:
        score += 4
    if len(words) < 3:
        score -= 12
        reasons.append("too vague")
    if _GENERIC.search(text):
        score -= 15
        reasons.append("generic overview framing")
    if source_count >= 3:
        score += 5
    return Watchability(round(max(0.0, min(100.0, score)), 1), tuple(reasons))
