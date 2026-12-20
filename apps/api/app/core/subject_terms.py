"""What a film is about, as a handful of words every stage can check against.

The heists film of 2026-12-19 was researched, written and produced about computer
security because nothing between the idea and the render asked whether a source, a
claim or a sentence mentioned the subject. These helpers give each stage the same
short list of subject words ("heist", "cooper", "hijacker") and the same test.
"""

from __future__ import annotations

import re

# Words that appear in many titles but say nothing about the subject.
_GENERIC_WORDS = """
a an the and or but of in on at to for from by with without into inside behind
about after before during over under between against through who what when where
why how which that this these those it its is was were are be been being has had
have do does did can could will would should may might must not no yes than then
so very most more much many some any all every each one two three four five six
seven eight nine ten hundred thousand million billion first last top greatest
great biggest big largest best worst ever never world worlds world's real really
true truth untold story stories history historic secret secrets hidden complex
complete full whole entire mystery mysteries case cases file files documentary
film video explained explain incredible amazing shocking strange weird insane
crazy famous infamous notorious legendary ultimate rise fall new old modern
ancient life lives day days year years time times out vs versus part chapter
episode
"""
GENERIC = frozenset(_GENERIC_WORDS.split())  # noqa: SIM905

_WORD = re.compile(r"[a-z0-9][a-z0-9'\-]*")


def _singular(word: str) -> str:
    word = word.strip("'-")
    if word.endswith("'s"):
        word = word[:-2]
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("ses", "xes", "zes", "ches", "shes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def words(text: str) -> list[str]:
    """Lower-case, singular words of a text, apostrophes and possessives removed."""
    return [_singular(w) for w in _WORD.findall(str(text or "").casefold())]


def subject_terms(*texts: str, limit: int = 8) -> list[str]:
    """Distinctive words of the subject, in order of first appearance.

    Pass the most specific text first (main subject, then the title). Generic title
    words ("world's", "most", "complex", "inside") and numbers are dropped.
    """
    seen: list[str] = []
    for text in texts:
        for word in words(text):
            if len(word) < 3 or word.isdigit() or word in GENERIC or word in seen:
                continue
            seen.append(word)
    return seen[:limit]


def mentions(text: str, terms: list[str]) -> int:
    """How many of the subject terms appear as whole words in the text."""
    if not terms:
        return 0
    present = set(words(text))
    return sum(1 for term in terms if term in present)


def on_subject(text: str, terms: list[str]) -> bool:
    """True when the text names at least one subject term (always true without terms)."""
    return not terms or mentions(text, terms) > 0


def subject_share(texts: list[str], terms: list[str]) -> float:
    """Share of texts that mention the subject; 1.0 when there is nothing to check."""
    if not texts or not terms:
        return 1.0
    return sum(1 for text in texts if on_subject(text, terms)) / len(texts)


def search_queries(main_subject: str, title: str, extra: list[str], *, limit: int) -> list[str]:
    """Short search queries that name the subject, most specific first.

    Long questions make search engines match on their incidental words ("real",
    "world", "execute"), which is how a heists dossier came back about computer
    security. Every query here is a few words, and each extra query carries the
    subject words so it cannot drift.
    """
    terms = subject_terms(main_subject, title)
    queries: list[str] = []

    def add(query: str) -> None:
        query = " ".join(str(query or "").split()).strip(" ?.!,:;")
        if len(query) >= 3 and query.casefold() not in {q.casefold() for q in queries}:
            queries.append(query[:200])

    add(main_subject if len(words(main_subject)) <= 8 else " ".join(terms[:5]))
    add(" ".join(t for t in subject_terms(title)) or title)
    add(" ".join(terms[:4]))
    anchor = " ".join(terms[:2])
    for item in extra:
        focus = [w for w in subject_terms(item) if w not in terms][:4]
        if focus:
            add(f"{anchor} {' '.join(focus)}")
    return queries[:limit]
