"""One film, one case; one fact, more than one source.

The job-site murder dossier of 2026-12-22 held a shooting in Seattle, an employment
dispute in Brooklyn and an address in Manhattan, because every one of them matched the
word "murder". The script then told them as a single story. Two things were missing
between collecting sources and writing claims:

* ``case_focus`` works out which named case most of the sources are about and sets the
  others aside, so a film about one incident is never researched from three.
* ``corroborations`` looks for the same fact in a second, independent source and returns
  the exact sentence, so "confirmed by two independent sources" is earned by reading
  rather than left at zero.

Both are rules over text already retrieved. They add no fact and call no model.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from app.core.subject_terms import GENERIC, words

# A title about one incident, as opposed to a list or a broad subject.
_INCIDENT = re.compile(
    r"\b(murder(?:ed|er)?|kill(?:ed|ing|er)|shoot(?:ing)?|shot|stabb(?:ed|ing)|homicide|"
    r"manslaughter|disappear(?:ed|ance)|vanish(?:ed|ing)|missing|kidnapp?(?:ed|ing)|"
    r"abduct(?:ed|ion)|heist|robbery|robbed|hijack(?:ed|ing)|assassinat(?:ed|ion)|"
    r"poison(?:ed|ing)|trial|verdict|crash(?:ed)?|collapse(?:d)?|explosion|bombing|"
    r"massacre|siege|scandal|fraud|scam|cold case|true crime)\b",
    re.I,
)
_LIST_TITLE = re.compile(
    r"^\s*(?:top\s+)?\d+\s|\b(?:murders|killings|cases|heists|scandals|mysteries|crimes|"
    r"disappearances|trials|stories|books|films|movies|history of)\b",
    re.I,
)

_NAME = re.compile(
    r"\b[A-Z][a-zA-Z'’\-]+(?:\s+(?:(?:de|van|von)\s+)?(?:[A-Z][a-zA-Z'’\-]+|\d+(?:st|nd|rd|th)))"
    r"{1,3}\b"
)
_SENTENCE_START = re.compile(r"(?:^|[.!?]\s+|[\"“]\s*)([A-Z][a-z]+)\b")

# Capitalised words that open a name without being one ("The Police", "According To").
_LEAD_WORDS = frozenset(
    """the a an in on at by for from with after before during when while where why how
    this that these those his her their its our your he she they it we you but and or
    if as so then there here to according reports police officials authorities prosecutors
    investigators detectives mr mrs ms dr judge officer sergeant detective prosecutor
    attorney monday tuesday wednesday thursday friday saturday sunday january february
    march april may june july august september october november december""".split()
)
# Names every crime report shares; none of them tells one case from another.
_COMMON_NAMES = frozenset(
    {
        "united states", "new york", "new york city", "los angeles", "san francisco",
        "united kingdom", "associated press", "police department", "district attorney",
        "supreme court", "district court", "superior court", "fox news", "cbs news",
        "nbc news", "abc news", "daily news", "new york times", "new york post",
        "washington post", "los angeles times", "wall street journal", "read more",
        "sign up", "getty images", "social media", "white house", "north america",
        "world war",
    }
)  # fmt: skip
_COMMON_NAME_WORDS = frozenset(
    """police department court county city state states united news times post press
    street avenue news daily associated district attorney office officials""".split()
)


def is_single_case(*texts: str) -> bool:
    """True when the film is about one incident rather than a list or a broad subject."""
    joined = " ".join(str(t or "") for t in texts)
    title = str(texts[0] or "") if texts else ""
    return bool(_INCIDENT.search(joined)) and not _LIST_TITLE.search(title)


def proper_names(text: str) -> list[str]:
    """People, firms and places named in a text, lower-cased, in order of appearance."""
    text = " ".join(str(text or "").split())
    found: list[str] = []
    for match in _NAME.finditer(text):
        parts = match.group(0).replace("’", "'").split()
        while parts and parts[0].casefold() in _LEAD_WORDS:
            parts = parts[1:]
        while parts and parts[-1].casefold() in {"of", "de", "the", "and", "&", "van", "von"}:
            parts = parts[:-1]
        if len(parts) < 2:
            continue
        name = " ".join(parts).casefold()
        if name.endswith("'s"):
            name = name[:-2]
        if name in _COMMON_NAMES or all(p.casefold() in _COMMON_NAME_WORDS for p in parts):
            continue
        if all(p.casefold() in GENERIC for p in parts):
            continue
        if name not in found:
            found.append(name)
    return found


def _mentions(name: str, text: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", text) is not None


@dataclass(frozen=True, slots=True)
class FocusSource:
    id: str
    title: str
    excerpt: str
    group: str = ""


@dataclass(slots=True)
class CaseFocus:
    names: list[str] = field(default_factory=list)  # what the case is recognised by
    on_case: set[str] = field(default_factory=set)
    off_case: set[str] = field(default_factory=set)
    basis: str = "none"  # "proposal" | "sources" | "none"

    @property
    def found(self) -> bool:
        return bool(self.names)

    def label(self) -> str:
        return ", ".join(n.title() for n in self.names[:3])


def case_focus(proposal_texts: list[str], sources: list[FocusSource]) -> CaseFocus:
    """Which case the sources are about, and which sources are about another one.

    The case is recognised by the names the proposal gives, or failing that by the name
    the largest number of independent sources share. A source joins when it carries one
    of those names, or two of the names that travel with them. Nothing is decided when
    too few sources agree: a broad subject keeps every source.
    """
    readable = [s for s in sources if (s.title or s.excerpt).strip()]
    if len(readable) < 4:
        return CaseFocus()
    texts = {s.id: f"{s.title}. {s.excerpt}".casefold() for s in readable}
    names_in = {s.id: set(proper_names(f"{s.title}. {s.excerpt}")) for s in readable}
    group_of = {s.id: s.group or s.id for s in readable}
    holders: dict[str, set[str]] = defaultdict(set)
    for source_id, names in names_in.items():
        for name in names:
            holders[name].add(source_id)

    def reach(name: str) -> int:
        return len({group_of[i] for i in holders.get(name, ())})

    proposal_names = [
        n for n in proper_names(" . ".join(str(t or "") for t in proposal_texts))
        if any(_mentions(n, text) for text in texts.values())
    ]  # fmt: skip
    for name in proposal_names:
        holders[name] = {i for i, text in texts.items() if _mentions(name, text)}
    seeds = [n for n in proposal_names if len(holders[n]) >= 2]
    basis = "proposal"
    if not seeds:
        basis = "sources"
        ranked = sorted(
            (n for n in holders if reach(n) >= 3),
            key=lambda n: (-reach(n), -len(holders[n]), n),
        )
        if not ranked:
            return CaseFocus()
        top = ranked[0]
        # Names that travel with the leading one belong to the same case.
        seeds = [top] + [
            n for n in ranked[1:6]
            if len(holders[n] & holders[top]) >= max(2, len(holders[n]) * 0.6)
        ]  # fmt: skip
    core = {i for n in seeds for i in holders[n]}
    companions = [
        n for n, ids in holders.items()
        if n not in seeds and len(ids & core) >= 2 and len(ids & core) >= len(ids) * 0.7
    ]  # fmt: skip
    on_case = set(core)
    for source_id, names in names_in.items():
        if source_id not in on_case and len(names & set(companions)) >= 2:
            on_case.add(source_id)
    if len(on_case) < 3 or len(on_case) < len(readable) * 0.2:
        return CaseFocus()
    off_case = {s.id for s in readable} - on_case
    return CaseFocus(names=seeds[:6], on_case=on_case, off_case=off_case, basis=basis)


def follow_up_queries(focus: CaseFocus, subject: list[str], *, limit: int = 6) -> list[str]:
    """Searches that name the case itself, so the second pass reads more about it and
    finds the second source a claim needs."""
    if not focus.found:
        return []
    lead = focus.names[0]
    topic = " ".join(subject[:2])
    queries = [f'"{lead}" {topic}'.strip()]
    for angle in ("court records charges", "sentenced verdict", "victim family", "timeline",
                  "investigation police"):  # fmt: skip
        queries.append(f'"{lead}" {angle}')
    for other in focus.names[1:3]:
        queries.append(f'"{other}" "{lead}"')
    return list(dict.fromkeys(queries))[:limit]


# --------------------------------------------------------------------- corroboration
_SPLIT = re.compile(r"(?<=[.!?])[\"”’)]?\s+(?=[\"“(]?[A-Z0-9])")
_NUMBER = re.compile(r"\b\d[\d,]*(?:\.\d+)?(?:st|nd|rd|th)?\b")
_STOP = GENERIC | frozenset(
    "said says say told according also been were their there which would could".split()
)


def _facts(text: str) -> tuple[set[str], set[str], set[str]]:
    """Names, figures and content words of a sentence."""
    names = set(proper_names(text))
    surnames = {n.split()[-1] for n in names}
    figures = {re.sub(r"[,]|(?<=\d)(?:st|nd|rd|th)$", "", m.group(0)) for m in _NUMBER.finditer(text)}
    content = {w for w in words(text) if len(w) > 3 and w not in _STOP and not w.isdigit()}
    return names | surnames, figures, content


@dataclass(frozen=True, slots=True)
class Corroboration:
    claim_id: str
    source_id: str
    quote: str
    shared: tuple[str, ...]


def corroborations(
    claims: list[tuple[str, str, set[str]]],
    sources: list[FocusSource],
    *,
    per_claim: int = 2,
) -> list[Corroboration]:
    """For each ``(claim_id, text, groups already citing it)``, the sentence in another
    independent source that states the same fact.

    Two sentences state the same fact when they share a name and a figure, or two names,
    and half of the claim's content words. A sentence that only shares a subject is not
    a second source, and a second page from the same publisher is not independent.
    """
    sentences: list[tuple[str, str, str, tuple[set[str], set[str], set[str]]]] = []
    for source in sources:
        for sentence in _SPLIT.split(" ".join(source.excerpt.split())):
            sentence = sentence.strip()
            if 6 <= len(sentence.split()) <= 60:
                sentences.append((source.id, source.group or source.id, sentence, _facts(sentence)))
    found: list[Corroboration] = []
    for claim_id, text, groups in claims:
        names, figures, content = _facts(text)
        if not content or not (names or figures):
            continue
        scored: list[tuple[float, str, str, str, tuple[str, ...]]] = []
        for source_id, group, sentence, (s_names, s_figures, s_content) in sentences:
            if group in groups:
                continue
            shared_names = names & s_names
            shared_figures = figures & s_figures
            full = {n for n in shared_names if " " in n}
            lone = {n for n in shared_names if " " not in n and not any(n in f.split() for f in full)}
            hard = len(full) + len(lone) + len(shared_figures)
            if hard < 2 and not (shared_names and shared_figures):
                continue
            overlap = len(content & s_content) / len(content)
            if overlap < 0.5:
                continue
            scored.append((hard + overlap, group, source_id, sentence,
                           tuple(sorted(shared_names | shared_figures))))  # fmt: skip
        scored.sort(key=lambda row: -row[0])
        taken: set[str] = set()
        for _, group, source_id, sentence, shared in scored:
            if group in taken:
                continue
            taken.add(group)
            found.append(Corroboration(claim_id, source_id, sentence[:1200], shared))
            if len(taken) >= per_claim:
                break
    return found
