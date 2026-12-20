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
episode gripping thrilling chilling captivating fascinating compelling stunning
unmissable unforgettable must-read must-see essential
"""
GENERIC = frozenset(_GENERIC_WORDS.split())  # noqa: SIM905

# Filler dropped from a title before it is used as a search query; genre words such as
# "mystery" and a year stay, because "murder mystery books 2026" finds the books and
# "murder book" finds the police term and a TV series.
_QUERY_FILLER_WORDS = """
a an the and or of in on at to for from by with into inside behind about that this
these those its is was were are you your our we top best greatest ever most
gripping thrilling chilling captivating fascinating compelling
"""
_QUERY_FILLER = frozenset(_QUERY_FILLER_WORDS.split())  # noqa: SIM905
_YEAR = re.compile(r"^(1[5-9]\d\d|20\d\d)$")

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


def title_query(title: str) -> str:
    """The title as a search query: list counts and filler dropped, genre and year kept.

    "9 Murder Mystery Books From 2026" becomes "murder mystery books 2026".
    """
    kept = [
        word
        for word in re.findall(r"[a-z0-9][a-z0-9'\-]*", str(title or "").casefold())
        if word not in _QUERY_FILLER and (not word.isdigit() or _YEAR.match(word))
    ]
    return " ".join(kept)


def title_years(title: str) -> list[str]:
    """Years named in a title ("2026"), which every query should keep."""
    return [w for w in re.findall(r"\d+", str(title or "")) if _YEAR.match(w)]


def search_queries(main_subject: str, title: str, extra: list[str], *, limit: int) -> list[str]:
    """Short search queries that name the subject, most specific first.

    Long questions make search engines match on their incidental words ("real",
    "world", "execute"), which is how a heists dossier came back about computer
    security. Every query here is a few words, and each extra query carries the
    subject words so it cannot drift.
    """
    terms = subject_terms(main_subject, title)
    years = title_years(title)
    queries: list[str] = []

    def add(query: str) -> None:
        query = " ".join(str(query or "").split()).strip(" ?.!,:;")
        if query and years and not any(year in query for year in years):
            # A film about the books of 2026 must not research every murder book ever.
            query = f"{query} {years[0]}"
        if len(query) >= 3 and query.casefold() not in {q.casefold() for q in queries}:
            queries.append(query[:200])

    add(main_subject if len(words(main_subject)) <= 8 else " ".join(terms[:5]))
    add(title_query(title))
    add(" ".join(t for t in subject_terms(title)) or title)
    add(" ".join(terms[:4]))
    anchor = " ".join(terms[:2])
    for item in extra:
        focus = [w for w in subject_terms(item) if w not in terms][:4]
        if focus:
            add(f"{anchor} {' '.join(focus)}")
    return queries[:limit]
