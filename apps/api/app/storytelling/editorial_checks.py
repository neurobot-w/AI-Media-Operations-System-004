"""Checks a script must pass before it goes to the video: lessons from editorial review.

An outside review of the Alexee Trevizo script scored it 3.5/10. The research was
there; the storytelling was not. It repeated the autopsy three times, opened on
atmosphere instead of the case's legal twist, jumped back and forth in time, asked
questions that created no suspense, read like a court database ("court records
show...") and used loaded words ("confessions") for what the sources call
statements. Each of those is checked here, by rule, so every script is held to them
whether or not a language model wrote it:

``restatements``      a sentence that says again what an earlier one already said
``record_formulas``   "court records show", "official documents reveal" and the like
``weak_questions``    questions that ask for a fact instead of opening a conflict
``chronology_jumps``  a body chapter going back to a year the film already left
``loaded_terms``      a charged word ("confession", "murderer") that no source uses
``drop_restatements`` removes restated sentences from a new chapter before it is kept
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_STOP = frozenset(
    {
        "a", "an", "the", "and", "or", "but", "so", "of", "in", "on", "at", "to", "for",
        "with", "from", "by", "as", "is", "was", "were", "be", "been", "are", "it", "its",
        "this", "that", "these", "those", "he", "she", "they", "his", "her", "their",
        "him", "them", "had", "has", "have", "not", "no", "did", "does", "do", "would",
        "could", "will", "into", "about", "after", "before", "then", "than", "which",
        "who", "what", "when", "where", "why", "how", "there", "here", "still", "just",
    }
)  # fmt: skip
_WORD = re.compile(r"[a-z0-9][a-z0-9'’-]*")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_YEAR = re.compile(r"\b(1[6-9]\d\d|20\d\d)\b")

# Reading the database aloud instead of telling the story.
RECORD_FORMULA = re.compile(
    r"\b(?:(?:court|official|legal|police|public|the)\s+)?"
    r"(?:records?|files?|filings?|documents?|proceedings|paperwork)\s+"
    r"(?:show|shows|showed|reveal|reveals|revealed|indicate|indicates|confirm|confirms|"
    r"state|states|say|says|sets?|point|points)\b"
    r"|\bevery document points\b|\baccording to (?:court|official) (?:records|documents)\b",
    re.I,
)
# One attribution formula per film is a voice; more is a database being read out.
RECORD_FORMULA_LIMIT = 1

# Charged words a pending case or a disputed account must not carry unless a source does.
LOADED = (
    "confession", "confessed", "confesses", "murderer", "killer", "cold-blooded",
    "monster", "cover-up", "covered up", "guilty", "evil", "heartless", "slaughter",
)  # fmt: skip

# A question that only asks for the next fact: "What did the court decide?"
_FLAT_QUESTION = re.compile(
    r"^(?:so\s+)?(?:what|which|when|where|how)\s+(?:did|does|do|will|would|is|was|are|were|"
    r"further|other|exactly|actually)\b",
    re.I,
)
_TENSION = re.compile(
    r"\b(why|but|despite|even though|still|yet|if|without|instead|against|never|only)\b", re.I
)


@dataclass(frozen=True)
class Restatement:
    block_key: str
    earlier_key: str
    sentence: str
    overlap: float


def words(text: str) -> set[str]:
    return {
        w.strip("'’-")
        for w in _WORD.findall(text.lower())
        if w not in _STOP and (len(w) > 2 or w[0].isdigit())
    }


def _numbers(bag: set[str]) -> set[str]:
    return {w for w in bag if w[0].isdigit()}


def _same_fact(a: set[str], b: set[str]) -> float:
    """How much of one sentence the other already says; 0 when their numbers differ,
    since "detail number 2" and "detail number 4" are two facts, not one told twice."""
    if _numbers(a) and _numbers(b) and _numbers(a) != _numbers(b):
        return 0.0
    return _overlap(a, b)


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(" ".join(str(text or "").split())) if s.strip()]


def _overlap(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    # Share of the shorter sentence's meaning words that the other one already said.
    return len(a & b) / min(len(a), len(b))


def restatements(
    blocks: list[tuple[str, str]], *, threshold: float = 0.7, minimum: int = 5
) -> list[Restatement]:
    """Sentences that say again what an earlier block already said.

    ``blocks`` are (block_key, text) in running order. A sentence counts when at least
    ``threshold`` of its meaning words (or the earlier sentence's, whichever is shorter)
    were already in one earlier sentence of another block, and it has ``minimum`` of them.
    """
    seen: list[tuple[str, set[str]]] = []
    found: list[Restatement] = []
    for key, text in blocks:
        mine: list[tuple[str, set[str]]] = []
        for sentence in sentences(text):
            bag = words(sentence)
            if len(bag) >= minimum:
                best = max(
                    ((other_key, _same_fact(bag, other)) for other_key, other in seen
                     if other_key != key and len(other) >= minimum),
                    key=lambda item: item[1],
                    default=("", 0.0),
                )  # fmt: skip
                if best[1] >= threshold:
                    found.append(Restatement(key, best[0], sentence, round(best[1], 2)))
            mine.append((key, bag))
        seen.extend(mine)
    return found


def drop_restatements(text: str, already_said: str, *, threshold: float = 0.75) -> str:
    """``text`` without the sentences that only repeat something in ``already_said``."""
    earlier = [words(s) for s in sentences(already_said)]
    earlier = [bag for bag in earlier if len(bag) >= 5]
    kept = []
    for sentence in sentences(text):
        bag = words(sentence)
        if len(bag) >= 5 and any(_same_fact(bag, other) >= threshold for other in earlier):
            continue
        kept.append(sentence)
        earlier.append(bag)
    return " ".join(kept)


def record_formulas(text: str) -> list[str]:
    return [m.group(0) for m in RECORD_FORMULA.finditer(text)]


def weak_questions(text: str) -> list[str]:
    """Questions that ask for a fact without a conflict in them."""
    out = []
    for sentence in sentences(text):
        if (
            sentence.endswith("?")
            and _FLAT_QUESTION.search(sentence)
            and not _TENSION.search(sentence)
        ):
            out.append(sentence)
    return out


def chronology_jumps(chapters: list[str]) -> list[str]:
    """Body sentences that go back to a year the film had already moved past.

    The opening may start at the latest twist and rewind; after that the story runs
    forward. A sentence naming a year earlier than the latest year already narrated
    after the opening, which the film has also already covered, is a jump back.
    """
    if len(chapters) < 2:
        return []
    mentioned = {int(y) for y in _YEAR.findall(chapters[0])}
    latest = 0
    out = []
    for chapter in chapters[1:]:
        for sentence in sentences(chapter):
            years = [int(y) for y in _YEAR.findall(sentence)]
            if not years:
                continue
            first = years[0]
            if latest and first < latest and first in mentioned:
                out.append(sentence)
            latest = max(latest, first)
            mentioned.update(years)
    return out


def loaded_terms(narration: str, research: str) -> list[str]:
    """Charged words in the narration that no supplied source uses."""
    said, known = narration.lower(), research.lower()
    return [t for t in LOADED if re.search(rf"\b{re.escape(t)}\b", said) and t not in known]


def editorial_notes(chapters: list[str], research: str = "") -> list[str]:
    """Editor-facing notes on the whole script, one line per problem found."""
    text = " ".join(chapters)
    notes = []
    blocks = [(f"chapter-{i}", chapter) for i, chapter in enumerate(chapters)]
    repeated = restatements(blocks)
    if repeated:
        notes.append(
            f"{len(repeated)} sentence(s) repeat an earlier chapter, e.g. "
            f"'{repeated[0].sentence[:90]}'"
        )
    formulas = record_formulas(text)
    if len(formulas) > RECORD_FORMULA_LIMIT:
        notes.append(
            f"reads like a court database: '{formulas[0]}' and {len(formulas) - 1} more; "
            "tell what happened and attribute once"
        )
    flat = weak_questions(text)
    if flat:
        notes.append(f"question without a conflict: '{flat[0][:90]}'")
    jumps = chronology_jumps(chapters)
    if jumps:
        notes.append(f"{len(jumps)} jump(s) back in time after the opening: '{jumps[0][:90]}'")
    if research:
        loaded = loaded_terms(text, research)
        if loaded:
            notes.append("loaded words no source uses: " + ", ".join(loaded))
    return notes


# ------------------------------------------------------------------- grounding
# The job-site script of 2026-12-22 put the shooting on "the 37th floor", gave it a
# time of day and counted "three intermediate firms". None of it was in the research.
# A sentence may only carry a figure, a counted thing or a name the research carries.
_FIGURE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_NUMBER_WORDS = {
    "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
    "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
    "thirteen": "13", "fourteen": "14", "fifteen": "15", "sixteen": "16",
    "seventeen": "17", "eighteen": "18", "nineteen": "19", "twenty": "20",
    "thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70",
    "eighty": "80", "ninety": "90", "hundred": "100", "thousand": "1000",
    "dozen": "12", "second": "", "third": "3", "fourth": "4", "fifth": "5",
}  # fmt: skip
_COUNT_WORD = re.compile(r"\b(" + "|".join(w for w in _NUMBER_WORDS if w != "second") + r")\b", re.I)
# "the two men", "four shots": a counted noun. "one of the two things we know" is not
# a claim about the world, so a count is only checked when a noun follows it.
_COUNTED = re.compile(
    r"\b(" + "|".join(w for w, d in _NUMBER_WORDS.items() if d) + r")\s+(?:[a-z]+\s+)?[a-z]{3,}",
    re.I,
)


_DAY_OF_MONTH = re.compile(
    r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?\b",
    re.I,
)


def _figures(text: str) -> set[str]:
    return {m.group(0).replace(",", "").rstrip(".") for m in _FIGURE.finditer(text)}


def ungrounded(sentence: str, research: str, known_words: set[str] | None = None) -> list[str]:
    """Figures, counts and names in ``sentence`` that ``research`` never gives."""
    from app.sections.subject import clean_names

    low = research.casefold()
    known = known_words if known_words is not None else set(re.findall(r"[a-z]+", low))
    research_figures = _figures(research) | {
        _NUMBER_WORDS[m.group(1).casefold()] for m in _COUNT_WORD.finditer(research)
    }
    missing = [f for f in _figures(sentence) if f not in research_figures]
    # "March 3" does not make "three firms" a researched count.
    counts = _figures(_DAY_OF_MONTH.sub(" ", research))
    for match in _COUNTED.finditer(sentence):
        word = match.group(1).casefold()
        if word not in known and _NUMBER_WORDS[word] not in counts:
            missing.append(word)
    for name in clean_names(sentence):
        parts = [w for w in re.findall(r"[a-z]+", name.casefold()) if len(w) > 2]
        if parts and parts[-1] not in known:
            missing.append(name)
    return list(dict.fromkeys(missing))


def ground(text: str, research: str) -> tuple[str, list[str]]:
    """``text`` without the sentences that state something the research does not hold,
    and what was taken out of each. Without research there is nothing to check against
    and the text comes back whole."""
    if not research.strip():
        return text, []
    known = set(re.findall(r"[a-z]+", research.casefold()))
    kept: list[str] = []
    removed: list[str] = []
    for sentence in sentences(text):
        missing = ungrounded(sentence, research, known)
        if missing:
            removed.append(", ".join(missing[:4]))
        else:
            kept.append(sentence)
    return " ".join(kept), removed
