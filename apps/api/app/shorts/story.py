"""Agent 2 — Storytelling (LangGraph `story`).

Builds a standalone mini-documentary narrative from a discovery candidate:
hook → context → development → payoff → ending. Every narration unit is a
**verbatim sentence from the approved transcript** (with its source sentence
index and claim IDs attached), so the reconstruction stays traceable — no
invented lines, no fabricated statistics.

Hook alternatives (>= 5 per candidate) are quoted material from the window
(claim text, chapter title, transcript sentences), optionally wrapped in
neutral editorial frames that add no factual content. Each alternative keeps
a `source` descriptor so QA can verify the quote against the transcript.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.shorts.discovery import OpportunityCandidate
from app.shorts.errors import ShortsWorkflowError
from app.shorts.transcript import SentenceSpan, Transcript

BEAT_KEYS = ("hook", "context", "development", "payoff", "ending")
# Frame percentages of the candidate window (sums to 1.0).
BEAT_FRACTIONS = {
    "hook": 0.12,
    "context": 0.18,
    "development": 0.35,
    "payoff": 0.25,
    "ending": 0.10,
}
# Neutral editorial frames: opinion/framing words only, zero factual content.
NEUTRAL_FRAMES = (
    "",
    "Here's the thing: ",
    "Most people miss this: ",
    "The part that matters: ",
    "Wait for it: ",
    "This is the story: ",
    "What actually happened: ",
)


@dataclass(frozen=True)
class NarrationUnit:
    text: str
    source_sentence_index: int
    beat: str
    claim_ids: tuple[str, ...]
    source: str  # "transcript_sentence"


@dataclass(frozen=True)
class HookAlternative:
    text: str
    source: str  # e.g. "sentence:12", "claim:<id>", "chapter:<title>", + "+frame:<i>"
    quote_verified: bool  # quoted span exists verbatim in the transcript


def _band_from(raw: Any) -> tuple[float, float]:
    values = [float(v) for v in raw or (15.0, 60.0)]
    if len(values) < 2:
        return (15.0, 60.0)
    return (values[0], values[1])


@dataclass(frozen=True)
class StoryBeat:
    key: str
    text: str
    sentence_indexes: tuple[int, ...]
    claim_ids: tuple[str, ...]
    start_frame: int
    end_frame: int


@dataclass(frozen=True)
class Story:
    candidate_label: str
    duration_seconds: float
    duration_band: tuple[float, float]
    beats: tuple[StoryBeat, ...]
    hook_alternatives: tuple[HookAlternative, ...]
    narration_units: tuple[NarrationUnit, ...]
    chosen_hook_index: int
    integrity_notes: tuple[str, ...]
    claim_ids: tuple[str, ...]
    word_count: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate_label": self.candidate_label,
            "duration_seconds": self.duration_seconds,
            "duration_band": list(self.duration_band),
            "beats": [
                {
                    "key": beat.key,
                    "text": beat.text,
                    "sentence_indexes": list(beat.sentence_indexes),
                    "claim_ids": list(beat.claim_ids),
                    "start_frame": beat.start_frame,
                    "end_frame": beat.end_frame,
                }
                for beat in self.beats
            ],
            "hook_alternatives": [
                {"text": hook.text, "source": hook.source, "quote_verified": hook.quote_verified}
                for hook in self.hook_alternatives
            ],
            "chosen_hook_index": self.chosen_hook_index,
            "narration_units": [
                {
                    "text": unit.text,
                    "source_sentence_index": unit.source_sentence_index,
                    "beat": unit.beat,
                    "claim_ids": list(unit.claim_ids),
                    "source": unit.source,
                }
                for unit in self.narration_units
            ],
            "integrity_notes": list(self.integrity_notes),
            "claim_ids": list(self.claim_ids),
            "word_count": self.word_count,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Story:
        return cls(
            candidate_label=str(data.get("candidate_label") or ""),
            duration_seconds=float(data.get("duration_seconds") or 0.0),
            duration_band=_band_from(data.get("duration_band")),
            beats=tuple(
                StoryBeat(
                    key=str(beat.get("key")),
                    text=str(beat.get("text")),
                    sentence_indexes=tuple(int(i) for i in beat.get("sentence_indexes") or ()),
                    claim_ids=tuple(str(c) for c in beat.get("claim_ids") or ()),
                    start_frame=int(beat.get("start_frame") or 0),
                    end_frame=int(beat.get("end_frame") or 0),
                )
                for beat in data.get("beats") or ()
            ),
            hook_alternatives=tuple(
                HookAlternative(
                    text=str(hook.get("text")),
                    source=str(hook.get("source")),
                    quote_verified=bool(hook.get("quote_verified")),
                )
                for hook in data.get("hook_alternatives") or ()
            ),
            narration_units=tuple(
                NarrationUnit(
                    text=str(unit.get("text")),
                    source_sentence_index=int(unit.get("source_sentence_index") or 0),
                    beat=str(unit.get("beat")),
                    claim_ids=tuple(str(c) for c in unit.get("claim_ids") or ()),
                    source=str(unit.get("source") or "transcript_sentence"),
                )
                for unit in data.get("narration_units") or ()
            ),
            chosen_hook_index=int(data.get("chosen_hook_index") or 0),
            integrity_notes=tuple(str(n) for n in data.get("integrity_notes") or ()),
            claim_ids=tuple(str(c) for c in data.get("claim_ids") or ()),
            word_count=int(data.get("word_count") or 0),
        )


def _quote_in_transcript(quote: str, transcript: Transcript) -> bool:
    needle = " ".join(quote.split()).lower()
    if not needle:
        return False
    corpus = " ".join(" ".join(s.text.split()).lower() for s in transcript.sentences)
    claim_corpus = " ".join(
        " ".join(str(c.get("text", "")).split()).lower() for c in transcript.claims
    )
    chapter_corpus = " ".join(
        " ".join(ch.title.split()).lower() for ch in transcript.chapters if ch.title
    )
    return needle in corpus or needle in claim_corpus or needle in chapter_corpus


def _build_hooks(
    transcript: Transcript,
    window: list[SentenceSpan],
    candidate: OpportunityCandidate,
    min_hooks: int,
) -> tuple[HookAlternative, ...]:
    sources: list[tuple[str, str]] = []  # (source, text)
    for sentence in window[:4]:
        sources.append((f"sentence:{sentence.index}", sentence.text.strip()))
    claim_ids = list(candidate.claim_ids)
    for claim in transcript.claims:
        if claim["id"] in claim_ids:
            sources.append((f"claim:{claim['id']}", str(claim.get("text") or "").strip()))
    if candidate.chapter_title:
        sources.append((f"chapter:{candidate.chapter_title}", candidate.chapter_title.strip()))

    hooks: list[HookAlternative] = []
    seen: set[str] = set()
    # Pass 1: raw quotes.
    for source, text in sources:
        normalized = " ".join(text.split()).lower()
        if text and normalized not in seen:
            seen.add(normalized)
            hooks.append(
                HookAlternative(
                    text=text,
                    source=source,
                    quote_verified=_quote_in_transcript(text, transcript),
                )
            )
        if len(hooks) >= min_hooks:
            break
    # Pass 2: neutral frames around real quotes (no factual additions).
    frame_index = 0
    base_hooks = list(hooks)
    while len(hooks) < min_hooks and base_hooks and frame_index < len(NEUTRAL_FRAMES):
        frame = NEUTRAL_FRAMES[frame_index]
        frame_index += 1
        if not frame:
            continue
        for base in base_hooks:
            text = f"{frame}{base.text}"
            normalized = " ".join(text.split()).lower()
            if normalized in seen:
                continue
            seen.add(normalized)
            hooks.append(
                HookAlternative(
                    text=text,
                    source=f"{base.source}+frame:{frame_index - 1}",
                    quote_verified=_quote_in_transcript(base.text, transcript),
                )
            )
            if len(hooks) >= min_hooks:
                break
    return tuple(hooks)


def build_story(
    transcript: Transcript,
    candidate: OpportunityCandidate,
    *,
    duration_band: tuple[float, float],
    min_hooks: int = 5,
) -> Story:
    """Reconstruct the mini-documentary narrative for one candidate."""
    fps = transcript.fps
    window = [
        sentence
        for sentence in transcript.sentences
        if sentence.index in set(candidate.sentence_indexes)
    ]
    if not window:
        raise ShortsWorkflowError(
            "Candidate has no sentences to narrate.",
            status_code=409,
            code="candidate_empty",
        )

    duration_seconds = sum(s.duration_frames for s in window) / fps if fps else 0.0
    low, high = duration_band
    if duration_seconds < low or duration_seconds > high:
        raise ShortsWorkflowError(
            f"Candidate duration {duration_seconds:.1f}s outside band {low:g}-{high:g}s.",
            status_code=409,
            code="duration_band_exceeded",
        )

    total_frames = sum(s.duration_frames for s in window) or 1
    beats: list[StoryBeat] = []
    narration_units: list[NarrationUnit] = []
    cursor = 0
    for key in BEAT_KEYS:
        target = int(total_frames * BEAT_FRACTIONS[key])
        beat_sentences: list[SentenceSpan] = []
        accumulated = 0
        while cursor < len(window) and (
            accumulated < target or (key == "ending" and cursor < len(window))
        ):
            sentence = window[cursor]
            if key != "ending" and accumulated >= target and beat_sentences:
                break
            beat_sentences.append(sentence)
            accumulated += sentence.duration_frames
            cursor += 1
            if key != "ending" and accumulated >= target:
                break
        # guarantee every beat has at least the next sentence when available
        if not beat_sentences and window and cursor < len(window):
            beat_sentences.append(window[cursor])
            cursor += 1
        if not beat_sentences:
            continue
        beat_text = " ".join(s.text.strip() for s in beat_sentences)
        start = beat_sentences[0].start_frame
        end = beat_sentences[-1].end_frame
        claim_ids = tuple(dict.fromkeys(c for s in beat_sentences for c in s.claim_ids))
        beats.append(
            StoryBeat(
                key=key,
                text=beat_text,
                sentence_indexes=tuple(s.index for s in beat_sentences),
                claim_ids=claim_ids,
                start_frame=start,
                end_frame=end,
            )
        )
        for sentence in beat_sentences:
            narration_units.append(
                NarrationUnit(
                    text=sentence.text.strip(),
                    source_sentence_index=sentence.index,
                    beat=key,
                    claim_ids=sentence.claim_ids,
                    source="transcript_sentence",
                )
            )

    # Every beat must exist even for short windows: later beats reuse the
    # closing sentence as their view (no duplicate narration units).
    if beats and len(beats) < len(BEAT_KEYS):
        present = {beat.key for beat in beats}
        closing = window[-1]
        existing = list(beats)
        for key in BEAT_KEYS:
            if key in present:
                continue
            existing.append(
                StoryBeat(
                    key=key,
                    text=closing.text.strip(),
                    sentence_indexes=(closing.index,),
                    claim_ids=closing.claim_ids,
                    start_frame=closing.start_frame,
                    end_frame=closing.end_frame,
                )
            )
        order = {key: index for index, key in enumerate(BEAT_KEYS)}
        existing.sort(key=lambda beat: order[beat.key])
        beats = existing

    hooks = _build_hooks(transcript, window, candidate, min_hooks)
    if len(hooks) < min_hooks:
        raise ShortsWorkflowError(
            f"Could only derive {len(hooks)} hook alternatives (need {min_hooks}).",
            status_code=409,
            code="insufficient_hook_alternatives",
        )

    integrity_notes: list[str] = []
    claim_ids = tuple(dict.fromkeys(c for s in window for c in s.claim_ids))
    known = {claim["id"] for claim in transcript.claims}
    unresolved = [cid for cid in claim_ids if cid not in known]
    if unresolved:
        integrity_notes.append(f"unresolved claim references: {', '.join(unresolved)}")
    if not claim_ids:
        integrity_notes.append("window carries no claim references (QA must confirm scope)")
    if not transcript.word_timings_available:
        integrity_notes.append(
            "word-level timings unavailable; captions will use segment boundaries"
        )
    unverified = [h.source for h in hooks if not h.quote_verified]
    if unverified:
        integrity_notes.append(f"hooks with unverified quotes: {', '.join(unverified)}")

    return Story(
        candidate_label=candidate.label,
        duration_seconds=round(duration_seconds, 3),
        duration_band=duration_band,
        beats=tuple(beats),
        hook_alternatives=hooks,
        narration_units=tuple(narration_units),
        chosen_hook_index=0,
        integrity_notes=tuple(integrity_notes),
        claim_ids=claim_ids,
        word_count=sum(len(unit.text.split()) for unit in narration_units),
    )
