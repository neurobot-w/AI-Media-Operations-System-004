"""Agent 1 — Opportunity Discovery (LangGraph `discovery`).

Finds standalone short-form candidates inside an approved documentary
transcript. Detection is deterministic and explainable:

* candidates start at sentence boundaries **and** chapter boundaries,
* windows expand with surrounding context until the configured duration
  band is satisfied (never silently truncated below the minimum),
* scoring uses the configurable weighted table
  (hook/completeness/educational/significance/visual/clarity/integrity),
* every score component carries a human-readable rationale,
* deduplication + diversity rules drop overlapping or same-chapter clones —
  and the agent **never** fills a quota with weak candidates.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.shorts.transcript import SentenceSpan, Transcript

QUESTION_WORDS = ("?", "why", "how", "what", "when", "where", "who", "which")
HOOK_STARTERS = (
    "why",
    "how",
    "what",
    "imagine",
    "most",
    "nobody",
    "every",
    "the story",
    "this is",
    "there is",
    "there was",
)
NUMBER_WORDS = re.compile(
    r"\d|%|percent|million|billion|thousand|hundred|years|century|times|first|last|only",
    re.IGNORECASE,
)
SUPERLATIVES = re.compile(
    r"\b(largest|biggest|smallest|only|first|last|never|fastest|slowest|oldest|newest|"
    r"most|least|record|secret|hidden|truth)\b",
    re.IGNORECASE,
)
STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "has",
        "have",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "there",
        "they",
        "this",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
        "not",
        "no",
        "do",
        "does",
        "did",
        "can",
        "could",
        "would",
        "should",
    ]
)


@dataclass(frozen=True)
class ScoringWeights:
    hook: float = 0.20
    completeness: float = 0.20
    educational: float = 0.15
    significance: float = 0.15
    visual: float = 0.10
    clarity: float = 0.10
    integrity: float = 0.10

    @classmethod
    def from_mapping(cls, raw: dict[str, Any] | None) -> ScoringWeights:
        if not raw:
            return cls()
        known = set(cls.__dataclass_fields__)
        return cls(**{k: float(v) for k, v in raw.items() if k in known})

    def as_dict(self) -> dict[str, float]:
        return {
            "hook": self.hook,
            "completeness": self.completeness,
            "educational": self.educational,
            "significance": self.significance,
            "visual": self.visual,
            "clarity": self.clarity,
            "integrity": self.integrity,
        }


@dataclass(frozen=True)
class DiscoveryConfig:
    weights: ScoringWeights = field(default_factory=ScoringWeights)
    candidate_count: int = 8
    min_score: float = 0.35
    min_duration_seconds: float = 15.0
    max_duration_seconds: float = 60.0
    max_candidates_per_chapter: int = 4
    diversity_max_iou: float = 0.35
    diversity_max_similarity: float = 0.60


@dataclass(frozen=True)
class OpportunityCandidate:
    label: str
    start_frame: int
    end_frame: int
    boundary: str  # "sentence" | "chapter"
    chapter_title: str
    scores: dict[str, float]
    score: float
    rationale: tuple[str, ...]
    sentence_indexes: tuple[int, ...]
    claim_ids: tuple[str, ...]
    hook_seeds: tuple[str, ...]

    @property
    def duration_frames(self) -> int:
        return max(0, self.end_frame - self.start_frame)


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[A-Za-z0-9']+", text.lower()) if w not in STOPWORDS]


def _content_similarity(a: str, b: str) -> float:
    wa, wb = set(_words(a)), set(_words(b))
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def _frame_iou(a: tuple[int, int], b: tuple[int, int]) -> float:
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    if inter <= 0:
        return 0.0
    union = (a[1] - a[0]) + (b[1] - b[0]) - inter
    return inter / union if union else 0.0


# ------------------------------------------------------------------ scoring


def _score_hook(window: list[SentenceSpan]) -> tuple[float, str]:
    head = " ".join(sentence.text for sentence in window[:2]).lower()
    hits = 0
    reasons: list[str] = []
    if any(
        word in head.split()[:4] or head.startswith(word) for word in QUESTION_WORDS if word != "?"
    ):
        hits += 1
        reasons.append("opens with a question frame")
    if head.startswith(HOOK_STARTERS):
        hits += 1
        reasons.append("starts with an attention opener")
    if NUMBER_WORDS.search(head):
        hits += 1
        reasons.append("leads with a concrete number/date")
    if SUPERLATIVES.search(head):
        hits += 1
        reasons.append("uses a superlative/stake marker")
    score = min(1.0, hits / 3.0)
    return score, ("hook: " + (", ".join(reasons) if reasons else "neutral opening"))


def _score_completeness(
    window: list[SentenceSpan], has_claim: bool, chapter_boundary: bool
) -> tuple[float, str]:
    score = 0.35
    reasons: list[str] = []
    if len(window) >= 2:
        score += 0.25
        reasons.append("multi-sentence arc")
    if has_claim:
        score += 0.2
        reasons.append("carries an approved claim")
    if chapter_boundary:
        score += 0.2
        reasons.append("aligned to a chapter boundary")
    first, last = window[0], window[-1]
    if first.start_frame == first.end_frame:
        score -= 0.1
    text = f"{first.text} {last.text}".lower()
    if any(text.startswith(w) for w in ("and", "but", "so", "then", "however")):
        score -= 0.15
        reasons.append("starts mid-discourse")
    else:
        reasons.append("self-contained opening/closing")
    return max(0.0, min(1.0, score)), "completeness: " + ", ".join(reasons)


def _score_educational(window: list[SentenceSpan]) -> tuple[float, str]:
    text = " ".join(sentence.text for sentence in window)
    hits = len(NUMBER_WORDS.findall(text))
    explainers = len(
        re.findall(
            r"\b(because|means|means that|caused|led to|resulted|"
            r"compared|ratio|average|rate|evidence|shows|records)\b",
            text,
            re.IGNORECASE,
        )
    )
    score = min(1.0, hits / 4.0 * 0.6 + explainers / 3.0 * 0.4)
    return score, f"educational: {hits} number/time markers, {explainers} explainer cues"


def _score_significance(
    window: list[SentenceSpan], claims: dict[str, dict[str, Any]]
) -> tuple[float, str]:
    text = " ".join(sentence.text for sentence in window)
    supers = len(SUPERLATIVES.findall(text))
    material = sum(
        1
        for cid in {c for s in window for c in s.claim_ids}
        if claims.get(cid, {}).get("is_material", True)
    )
    score = min(1.0, supers / 3.0 * 0.5 + min(material, 3) / 3.0 * 0.5)
    return score, f"significance: {supers} stake markers, {material} material claims"


def _score_visual(window: list[SentenceSpan]) -> tuple[float, str]:
    with_scene = sum(1 for s in window if s.scene_id is not None)
    distinct = len({s.scene_id for s in window if s.scene_id is not None})
    ratio = with_scene / len(window) if window else 0.0
    score = min(1.0, ratio * 0.7 + min(distinct, 3) / 3.0 * 0.3)
    return (
        score,
        f"visual: {with_scene}/{len(window)} sentences map to scenes ({distinct} distinct)",
    )


def _score_clarity(window: list[SentenceSpan], fps: float) -> tuple[float, str]:
    lengths = [len(_words(s.text)) for s in window]
    avg = sum(lengths) / len(lengths) if lengths else 0.0
    longest = max(lengths, default=0)
    cps_values = []
    for sentence in window:
        duration = sentence.duration_frames / fps if fps else 0.0
        if duration > 0:
            cps_values.append(len(sentence.text) / duration)
    cps = sum(cps_values) / len(cps_values) if cps_values else 0.0
    score = 1.0
    reasons: list[str] = []
    if avg < 6:
        score -= 0.25
        reasons.append("very short sentences")
    elif avg > 24:
        score -= 0.25
        reasons.append("long average sentences")
    if longest > 40:
        score -= 0.2
        reasons.append("one run-on sentence")
    if cps > 20:
        score -= 0.2
        reasons.append(f"fast delivery ({cps:.1f} cps)")
    if not reasons:
        reasons.append("natural pacing")
    return max(0.0, min(1.0, score)), "clarity: " + ", ".join(reasons)


def _score_integrity(
    window: list[SentenceSpan], claims: dict[str, dict[str, Any]]
) -> tuple[float, str]:
    referenced = [cid for s in window for cid in s.claim_ids]
    if not referenced:
        return 0.5, "integrity: no claim references in window (neutral-low)"
    resolved = [cid for cid in referenced if cid in claims]
    unresolved = len(referenced) - len(resolved)
    reviewed = sum(
        1
        for cid in set(resolved)
        if claims[cid].get("review_status") in {"approved", "verified", "accepted", "reviewed"}
    )
    score = 0.6 * (len(resolved) / len(referenced)) + 0.4 * (
        reviewed / len(set(resolved)) if resolved else 0.0
    )
    if unresolved:
        return max(0.0, score - 0.1 * unresolved), (
            f"integrity: {unresolved} unresolved claim reference(s)"
        )
    return min(1.0, score), f"integrity: all {len(set(resolved))} claim reference(s) resolve"


def score_window(
    transcript: Transcript,
    window: list[SentenceSpan],
    weights: ScoringWeights,
    *,
    chapter_boundary: bool,
) -> tuple[float, dict[str, float], tuple[str, ...]]:
    """Deterministic weighted score for one candidate window."""
    claims = {claim["id"]: claim for claim in transcript.claims}
    has_claim = any(sentence.claim_ids for sentence in window)
    components: dict[str, float] = {}
    rationale: list[str] = []

    component_fns = {
        "hook": lambda: _score_hook(window),
        "completeness": lambda: _score_completeness(window, has_claim, chapter_boundary),
        "educational": lambda: _score_educational(window),
        "significance": lambda: _score_significance(window, claims),
        "visual": lambda: _score_visual(window),
        "clarity": lambda: _score_clarity(window, transcript.fps),
        "integrity": lambda: _score_integrity(window, claims),
    }
    total = 0.0
    weight_map = weights.as_dict()
    for name, fn in component_fns.items():
        value, note = fn()
        components[name] = round(value, 4)
        weight = weight_map[name]
        total += value * weight
        rationale.append(f"{note} [w={weight:g} -> {value * weight:.3f}]")
    return round(total, 4), components, tuple(rationale)


# --------------------------------------------------------------- detection


def detect_windows(
    transcript: Transcript, config: DiscoveryConfig
) -> list[tuple[str, list[SentenceSpan], bool]]:
    """Sentence- and chapter-boundary windows inside the duration band."""
    fps = transcript.fps
    sentences = transcript.sentences
    windows: list[tuple[str, list[SentenceSpan], bool]] = []
    if not sentences:
        return windows

    min_frames = int(config.min_duration_seconds * fps)
    max_frames = int(config.max_duration_seconds * fps)

    chapter_starts: set[int] = set()
    for chapter in transcript.chapters:
        for index in chapter.sentence_indexes:
            chapter_starts.add(index)
            break

    # Sentence-boundary anchors with forward context expansion.
    for anchor in range(len(sentences)):
        window: list[SentenceSpan] = []
        total = 0
        for sentence in sentences[anchor:]:
            addition = sentence.duration_frames
            if total + addition > max_frames:
                break
            window.append(sentence)
            total += addition
        if not window or total < min_frames:
            continue
        boundary = "chapter" if anchor in chapter_starts else "sentence"
        windows.append((boundary, window, anchor in chapter_starts))

    # Chapter-boundary windows (start at the chapter's first sentence).
    for chapter in transcript.chapters:
        if not chapter.sentence_indexes:
            continue
        window = [sentences[i] for i in chapter.sentence_indexes]
        total = sum(s.duration_frames for s in window)
        if total < min_frames:
            continue
        if total > max_frames:
            # clip to the band from the chapter start (context stays aligned)
            trimmed: list[SentenceSpan] = []
            trimmed_total = 0
            for sentence in window:
                if trimmed_total + sentence.duration_frames > max_frames:
                    break
                trimmed.append(sentence)
                trimmed_total += sentence.duration_frames
            if trimmed_total < min_frames:
                continue
            window = trimmed
        windows.append(("chapter", window, True))

    return windows


def _hook_seeds(window: list[SentenceSpan]) -> tuple[str, ...]:
    """Real-text hook seeds (quotes from the transcript — never invented)."""
    seeds: list[str] = []
    first = window[0].text.strip()
    if first:
        seeds.append(first)
    question = next((s.text.strip() for s in window if "?" in s.text), "")
    if question and question != first:
        seeds.append(question)
    claim_sentence = next((s.text.strip() for s in window if s.claim_ids), "")
    if claim_sentence and claim_sentence not in seeds:
        seeds.append(claim_sentence)
    return tuple(seeds[:3])


def discover_opportunities(
    transcript: Transcript, config: DiscoveryConfig
) -> list[OpportunityCandidate]:
    """Run detection + scoring + dedup/diversity. Deterministic."""
    scored: list[OpportunityCandidate] = []
    seq = 0
    for boundary, window, chapter_boundary in detect_windows(transcript, config):
        score, components, rationale = score_window(
            transcript, window, config.weights, chapter_boundary=chapter_boundary
        )
        if score < config.min_score:
            continue
        seq += 1
        chapter_title = next((s.chapter_title for s in window if s.chapter_title), "")
        scored.append(
            OpportunityCandidate(
                label=f"opportunity-{seq:03d}",
                start_frame=window[0].start_frame,
                end_frame=window[-1].end_frame,
                boundary=boundary,
                chapter_title=chapter_title,
                scores=components,
                score=score,
                rationale=rationale,
                sentence_indexes=tuple(s.index for s in window),
                claim_ids=tuple(dict.fromkeys(cid for s in window for cid in s.claim_ids)),
                hook_seeds=_hook_seeds(window),
            )
        )

    # Rank deterministically: score desc, then start_frame asc.
    scored.sort(key=lambda c: (-c.score, c.start_frame, c.label))

    kept: list[OpportunityCandidate] = []
    per_chapter: dict[str, int] = {}
    for candidate in scored:
        if len(kept) >= config.candidate_count:
            break
        chapter_key = candidate.chapter_title or "__no_chapter__"
        if per_chapter.get(chapter_key, 0) >= config.max_candidates_per_chapter:
            continue
        duplicate = False
        for other in kept:
            iou = _frame_iou(
                (candidate.start_frame, candidate.end_frame),
                (other.start_frame, other.end_frame),
            )
            if iou > config.diversity_max_iou:
                duplicate = True
                break
            similarity = _content_similarity(
                " ".join(
                    s.text for s in transcript.window(candidate.start_frame, candidate.end_frame)
                ),
                " ".join(s.text for s in transcript.window(other.start_frame, other.end_frame)),
            )
            if similarity > config.diversity_max_similarity:
                duplicate = True
                break
        if duplicate:
            continue
        per_chapter[chapter_key] = per_chapter.get(chapter_key, 0) + 1
        kept.append(candidate)
    return kept
