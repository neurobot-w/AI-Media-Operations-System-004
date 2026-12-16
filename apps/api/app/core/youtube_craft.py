"""YouTube packaging and script craft rules shared by the AI agents.

Distilled from three open skill collections the team chose as references:
Jakeschincariol/youtube-agent-skill (yt-package title lint, yt-script hook
formulas and beat shape, yt-retention), Mohcen56/ytb-research-skills (hook
machine, script patterns, audience bullseye) and ZeroPointRepo/youtube-skills
(transcript and data access; its rules about reading real winners informed the
"specific beats big" guidance). The rules are rewritten here, not copied.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

DESKTOP_LIMIT = 60
MOBILE_LIMIT = 40
HARD_LIMIT = 100

VAGUE_WORDS = frozenset(
    {
        "amazing",
        "incredible",
        "insane",
        "crazy",
        "huge",
        "massive",
        "ultimate",
        "powerful",
        "revolutionary",
        "mindblowing",
        "epic",
        "perfect",
        "complete",
        "everything",
        "latest",
        "decoding",
        "exploring",
        "overview",
        "introduction",
    }
)
STOP_WORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "of",
        "for",
        "to",
        "in",
        "on",
        "and",
        "or",
        "is",
        "are",
        "with",
        "your",
        "you",
        "my",
        "i",
        "this",
        "that",
        "it",
        "how",
        "what",
        "why",
    }
)
# Phrases that make narration sound machine-written; flagged for the editor.
AI_TELLS = (
    "in this video",
    "let's dive in",
    "dive into",
    "delve",
    "in today's world",
    "it's important to note",
    "tapestry",
    "game-changer",
    "buckle up",
    "without further ado",
    "don't forget to subscribe",
    "smash that like",
    "in conclusion",
    "testament to",
    "navigate the complexities",
)

TITLE_RULES = (
    "Packaging rules (title and thumbnail are one unit): keep every title under "
    f"{DESKTOP_LIMIT} characters and put the subject inside the first {MOBILE_LIMIT} "
    "so a mobile feed still shows it; front-load a named subject, never filler; "
    "a number, a name or a date beats any adjective; at most two all-caps words; "
    "no vague hype words (amazing, insane, ultimate, epic, decoding, latest); "
    "open one question the viewer cannot close without watching, but never "
    "promise what the evidence cannot deliver; the thumbnail text (three words "
    "maximum) must say something the title does not. Write ten options internally "
    "and return only the strongest, each built on a different hook formula."
)

HOOK_FORMULAS = (
    "the statistic (a sourced number, then its consequence)",
    "the mistake (the error the viewer is probably making)",
    "contrarian flip (the accepted view, then the evidence against it)",
    "then versus now (how it used to be, then the turn)",
    "story in motion (open mid-scene at the decisive moment)",
    "the unanswered question (a gap the record still leaves open)",
    "someone else's result (a named person or place and what happened)",
    "the stakes (what was about to be lost, and who stood to lose it)",
)

SCRIPT_RULES = (
    "Retention craft: the first 15 seconds confirm what the title promised, open "
    "a question the viewer cannot close, and prove the payoff exists; never open "
    "with a greeting, a channel intro or a subscribe request. Right after the hook "
    "say in one sentence what the video will do and start doing it. One idea per "
    "beat; link beats with 'but' or 'so', never 'and then'. Re-hook roughly every "
    "two to three minutes with a new open question. Pay off the hook explicitly "
    "near the end, then close with a single short ask. Plain words, one idea per "
    "sentence, mostly short sentences with one longer reflective line per section, "
    "no sentence over 25 words, at most one list of three per section, no neat "
    "moral at the end of every section, an example instead of a definition. Write "
    "proof notes for the editor where a document, map or chart should be on screen. "
    "Never invent a number, a quote or a source. Avoid machine phrasing such as "
    "'in this video', 'let's dive in', 'delve', 'tapestry' or 'testament to'. "
    "Hook formulas to choose from: " + "; ".join(HOOK_FORMULAS) + "."
)


@dataclass(frozen=True)
class TitleCheck:
    title: str
    score: int
    issues: list[str] = field(default_factory=list)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def lint_title(title: str) -> TitleCheck:
    """Score a title 0-100 against the packaging rules above."""
    text = " ".join(title.split())
    issues: list[str] = []
    good = 0
    length = len(text)
    if length > HARD_LIMIT:
        issues.append(f"{length} characters; YouTube's hard limit is {HARD_LIMIT}")
    elif length > DESKTOP_LIMIT:
        issues.append(f"{length} characters; desktop search cuts near {DESKTOP_LIMIT}")
    else:
        good += 1
    caps = [word for word in text.split() if len(word) > 2 and word.isupper()]
    if len(caps) > 2:
        issues.append("more than two all-caps words reads as spam")
    vague = sorted({word for word in _words(text) if word in VAGUE_WORDS})
    if vague:
        issues.append("vague words: " + ", ".join(vague))
    if re.search(r"\d", text):
        good += 1
    if text.endswith("?"):
        good += 1
    if not [word for word in _words(text)[:3] if word not in STOP_WORDS]:
        issues.append("first three words are filler; move the subject forward")
    if re.search(r"\b[A-Za-z]$", text) and not re.search(r"\b(I|A)$", text):
        issues.append("ends on a cut-off word")
    score = max(0, min(100, 100 - 14 * len(issues) + 4 * good))
    return TitleCheck(text, score, issues)


def rank_titles(titles: list[str]) -> list[TitleCheck]:
    """Highest-scoring first; ties keep the original order."""
    checks = [lint_title(title) for title in titles]
    return sorted(checks, key=lambda check: -check.score)


def clean_subject(topic: str, limit: int = 38) -> str:
    """A short, whole-word subject for a title; never cut mid-word.

    "UFO Sightings: Decoding The Latest News And Theories" -> "UFO Sightings".
    """
    text = " ".join(str(topic or "").split())
    for separator in (":", " - ", " – ", " — ", "|", "("):
        head = text.split(separator, 1)[0].strip()
        if len(head) >= 3:
            text = head
    if len(text) <= limit:
        return text
    words = text.split()
    kept: list[str] = []
    for word in words:
        if len(" ".join([*kept, word])) > limit:
            break
        kept.append(word)
    while kept and kept[-1].lower() in STOP_WORDS:
        kept.pop()
    return " ".join(kept) or words[0][:limit]


def fit_title(title: str, limit: int = DESKTOP_LIMIT) -> str:
    """Shorten an over-long title on a word boundary instead of mid-word."""
    text = " ".join(title.split())
    if len(text) <= limit:
        return text
    kept: list[str] = []
    for word in text.split():
        if len(" ".join([*kept, word])) > limit:
            break
        kept.append(word)
    while kept and (kept[-1].lower() in STOP_WORDS or kept[-1].endswith((":", ","))):
        kept[-1] = kept[-1].rstrip(":,")
        if kept[-1].lower() in STOP_WORDS or not kept[-1]:
            kept.pop()
        else:
            break
    return " ".join(kept)


def script_craft_warnings(text: str) -> list[str]:
    """Editor-facing notes on narration that breaks the craft rules."""
    lowered = text.lower()
    notes = [f"machine phrasing: '{phrase}'" for phrase in AI_TELLS if phrase in lowered]
    long_sentences = [
        sentence for sentence in re.split(r"(?<=[.!?])\s+", text) if len(sentence.split()) > 25
    ]
    if long_sentences:
        notes.append(f"{len(long_sentences)} sentence(s) over 25 words")
    if " and then " in lowered:
        notes.append("beats linked with 'and then'; use 'but' or 'so'")
    return notes
