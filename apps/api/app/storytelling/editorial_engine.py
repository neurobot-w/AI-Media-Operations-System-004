# ruff: noqa: E501
"""The editorial engine: a script earns approval, it is not approved for being finished.

Research decides what can be said. The story architecture decides what should be said
and when. Narration decides how. This module decides whether the result is good enough
to film, and sends it back when it is not.

It runs after the writer, the scene planner, the voice editor and the integrity agent,
on the whole script at once:

``dossier``            every claim classified (verified fact, official allegation,
                       prosecution or defence position, witness account, ...), with
                       corroboration, dispute and date basis. Read-only for the writer.
``story_design``       premise, central question, viewer promise, event map, turning
                       points and the blocks the film could lose
``hook``               the opening scored, against other openings found in the script
``coverage``           a script-wide map of where each fact is first explained and where
                       it is said again; restated sentences, repeated chapter openings
``chronology``         time order, ages against dates, the ending against the latest year
``audit``              allegations stated as fact, a filing told as a finding, guilt by
                       appearing in a record, research metadata or glued sentences in
                       the narration, material assertions no claim supports
``visuals``            what each block can show, and whether it needs archive or a
                       reconstruction
``assess``             all of the above as ten scores out of ten, weighted to 100, with
                       mandatory minimums, a checklist and the exact blocks at fault
``revise``             the rule corrections (cut restatements, metadata, stock openers,
                       record formulas); a model rewrite of flagged blocks is layered on
                       by ``review_and_revise`` when a model is available
``review_and_revise``  assess, revise, assess again: three cycles at most, then
                       NOT APPROVED — EDITORIAL REVIEW REQUIRED

The independent reviewer is a separate prompt on a separate model call from the writer
(``INDEPENDENT_EDITOR``). It can only lower a rule score, never raise one, so a generous
model cannot wave a script through.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.storytelling import editorial_checks as checks

logger = logging.getLogger(__name__)

NOT_APPROVED = "NOT APPROVED — EDITORIAL REVIEW REQUIRED"
APPROVED = "APPROVED"
MAX_REVISION_CYCLES = 3

# category: (weight out of 100, minimum score out of 10 or None)
CATEGORIES: dict[str, tuple[str, int, int | None]] = {
    "research": ("Research quality and source reliability", 15, 7),
    "factual": ("Factual accuracy and attribution", 20, 7),
    "hook": ("Opening hook and audience curiosity", 10, 6),
    "architecture": ("Narrative architecture and story progression", 15, 6),
    "retention": ("Audience retention and information escalation", 10, 6),
    "narration": ("Narration quality and readability", 10, 6),
    "chronology": ("Chronology and logical consistency", 5, None),
    "originality": ("Originality and avoidance of generic writing", 5, None),
    "visual": ("Visual storytelling opportunities", 5, None),
    "ending": ("Ending, payoff and completeness", 5, None),
}
PASS_TOTAL = 70  # set by the channel owner, 2026-12-21
REPETITION_CODES = frozenset(
    {"repeated_paragraph", "restated_fact", "fact_explained_twice", "chapter_reopens_story"}
)

CLASSIFICATIONS = (
    "verified_fact", "official_allegation", "prosecutorial_position", "defence_position",
    "witness_account", "expert_interpretation", "media_report", "unverified_claim",
    "disputed_information", "unknown_or_unresolved",
)  # fmt: skip

_SENT = re.compile(r"(?<=[.!?…])[\"”’)]?\s+")
_YEAR = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")
_MONEY = re.compile(r"[$£€]\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:million|billion|trillion))?", re.I)
_BIGNUM = re.compile(r"\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b|\b\d+(?:\.\d+)?\s?(?:million|billion|percent|%)", re.I)
_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_FULLDATE = re.compile(
    rf"\b(?:(?:{_MONTHS})\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?|\d{{1,2}}(?:st|nd|rd|th)?"
    rf"\s+(?:of\s+)?(?:{_MONTHS})(?:\s+\d{{4}})?|(?:{_MONTHS})\s+(?:of\s+)?\d{{4}})\b"
)
_NAME = re.compile(r"\b([A-Z][a-z]+(?:\s+(?:[A-Z]\.\s+)?[A-Z][a-z]+){1,2})\b")
_NOT_NAMES = {
    "The", "This", "That", "These", "Those", "But", "And", "When", "Then", "After", "Before",
    "In", "On", "At", "By", "For", "From", "With", "Without", "Chapter", "It", "He", "She",
    "They", "His", "Her", "Their", "What", "Why", "How", "Where", "Who", "If", "So", "Yet",
    "Now", "Still", "One", "Two", "Three", "There", "Here", "Every", "Each", "No", "Not",
    "Was", "Is", "Had", "Has", "Did", "Does", "According", "Court", "Fellow",
}  # fmt: skip
_MONTH_WORDS = set(_MONTHS.split("|"))

GENERIC_OPENERS = re.compile(
    r"have you ever wondered|what happened next (?:shocked|stunned|surprised)|"
    r"let'?s take a closer look|to understand this(?: story)?,? we (?:must|have to|need to) go "
    r"back|in this video|in today'?s video|welcome back|buckle up|picture this|imagine a world|"
    r"little did (?:he|she|they|anyone) know|this is the story of|it was a day like any other|"
    r"since the dawn of|throughout history|in a world where",
    re.I,
)
GENERIC_ENDINGS = re.compile(
    r"only time will tell|the rest is history|one thing is (?:certain|clear)|"
    r"remains to be seen|thanks for watching|don'?t forget to (?:like|subscribe)|"
    r"and that'?s the story of|in conclusion|to sum up|at the end of the day",
    re.I,
)
FILLER = re.compile(
    r"it'?s (?:important|worth) (?:to note|noting) that|needless to say|as (?:we|you) (?:all )?know|"
    r"at this point in time|in order to|the fact of the matter is|make no mistake|"
    r"it goes without saying|when all is said and done|a testament to|sent shockwaves|"
    r"changed everything|would never be the same|shrouded in mystery|rich tapestry|"
    r"delve into|deep dive|game[- ]changer",
    re.I,
)
CLIFFHANGER = re.compile(
    r"(?:but|and) (?:that|this) was (?:only|just) the beginning|what (?:came|happened) next|"
    r"but (?:things were|it was) about to (?:change|get worse)|(?:no one|nobody) (?:could have )?"
    r"(?:knew|known|predicted|imagined) what|little did|the worst was yet to come|"
    r"everything was about to change",
    re.I,
)
METADATA = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|claim[_ ]?id|"
    r"\bclaim\s*#?\d+\b|\[(?:source|citation|claim|ref)[^\]]*\]|\(source:[^)]*\)|"
    r"https?://\S+|www\.\S+|review_status|is_material|confidence:\s*[\d.]+|"
    r"\bPasted text\b|^#{1,6}\s|\*\*|```|\{\{|\}\}|<[a-z/][^>]*>|\bTODO\b|\bTBD\b|"
    r"\b(?:block|chapter)[_-]?key\b|\bsource[_ ]id\b|\bdossier\b|\bn/a\b|\bundefined\b|\bnull\b",
    re.I | re.M,
)
GLUED = re.compile(r"[a-z]{2}[.!?][A-Z][a-z]|[a-z]{3}[A-Z][a-z]{2}|\b(?!(?:had|that)\b)([a-z]{2,})\s+\1\b|[,;:]\.|\.\.(?!\.)")
ACCUSATION = re.compile(
    r"\b(murder(?:ed|er|s)?|kill(?:ed|er|s)|rap(?:ed|ist)|abus(?:ed|er|ing)|traffick(?:ed|er|ing)|"
    r"stole|stolen|embezzl\w+|defraud\w+|fraud(?:ster|ulent)?|brib\w+|laundered|assault(?:ed)?|"
    r"molest\w+|conspir\w+|corrupt(?:ion)?|guilty|criminal|complicit|covered up|cover-up|"
    r"smuggl\w+|extort\w+|blackmail\w+|poison(?:ed)?|strangl\w+|stabb\w+|shot dead)\b",
    re.I,
)
ATTRIBUTION = re.compile(
    r"\b(alleg\w+|accus\w+|charg(?:ed|es)|according to|prosecut\w+|police sa(?:id|y)|"
    r"investigators|indict\w+|convicted|pleaded|pled|found (?:guilty|liable|that)|"
    r"jury|judge|court (?:found|ruled|held)|ruled|verdict|sentenced|admitted|confessed in|"
    r"testif\w+|claim(?:ed|s)|denie[ds]|den(?:y|ied)|said|says|told|wrote|reported|"
    r"the (?:state|defen[cs]e|complaint|lawsuit|affidavit|report) (?:says|said|argues|argued|"
    r"alleges|states)|suspected|reportedly|is said to)\b",
    re.I,
)
ASSOCIATION = re.compile(
    r"\b(?:appear(?:s|ed|ing)?|named|listed|mentioned|show(?:s|ed)? up|turn(?:s|ed)? up|"
    r"featured|included)\s+(?:\w+\s+){0,3}in\s+(?:the\s+|his\s+|her\s+|those\s+|these\s+)?"
    r"(?:\w+\s+){0,2}(?:files?|documents?|records?|flight logs?|logs?|contact (?:book|list)|"
    r"black book|address book|photographs?|photos?|emails?|ledger|list)\b",
    re.I,
)
ASSOCIATION_GUILT = re.compile(
    r"\b(involved|complicit|implicat\w+|part of (?:the|his|her) (?:ring|scheme|network|"
    r"operation|crimes?)|client|accomplice|took part|participated|knew about|guilty|"
    r"exposed|caught|tied to (?:the )?(?:crimes?|abuse|trafficking)|proof|proves|proving)\b",
    re.I,
)
ASSOCIATION_CAVEAT = re.compile(
    r"not (?:been )?(?:accused|charged)|no (?:evidence|allegation|accusation|charge)|"
    r"does not (?:mean|prove|show|establish)|is not (?:proof|evidence)|"
    r"doesn'?t (?:mean|prove)|not (?:proof|evidence) of|den(?:y|ies|ied)|no wrongdoing",
    re.I,
)
# (what the narration says, what the research must also say for that to be allowed,
#  the weaker thing the research may really be describing, how to explain it)
LEGAL_TRAPS: tuple[tuple[re.Pattern[str], re.Pattern[str], re.Pattern[str], str], ...] = (
    (
        re.compile(r"\b(?:case|charges?|indictment|lawsuit|suit)\s+(?:was|were|has been|have been|got)\s+(?:dismissed|dropped|thrown out)\b", re.I),
        re.compile(r"\b(?:was|were|has been|have been)\s+(?:dismissed|dropped|thrown out)\b|\bdismissed the\b|\bgranted the motion\b", re.I),
        re.compile(r"\b(?:motion|request|asked|sought|moved|filed)\b[^.]{0,60}\bdismiss", re.I),
        "A request to dismiss is told as a dismissal.",
    ),
    (
        re.compile(r"\b(?:court|judge|jury)\s+(?:found|ruled|held|decided|determined|concluded)\b", re.I),
        re.compile(r"\b(?:court|judge|jury|justices?)\s+(?:found|ruled|held|decided|determined|concluded)\b|\bruling\b|\bverdict\b|\bopinion\b", re.I),
        re.compile(r"\b(?:filing|filed|motion|brief|complaint|petition|argued|argues)\b", re.I),
        "A court filing is told as a judicial finding.",
    ),
    (
        re.compile(r"\b(?:became|is now|was signed into|passed into|enacted (?:as|into))\s+law\b|\bnew law\b", re.I),
        re.compile(r"\bsigned\b|\benacted\b|\bbecame law\b|\bpassed (?:both|the senate and)\b|\bin effect\b", re.I),
        re.compile(r"\b(?:bill|proposal|proposed|introduced|draft)\b", re.I),
        "A legislative proposal is told as an enacted law.",
    ),
    (
        re.compile(r"\b(?:met with|met|meeting took place|sat down with)\b", re.I),
        re.compile(r"\b(?:met|meeting took place|attended|sat down)\b", re.I),
        re.compile(r"\b(?:scheduled|planned|calendar|arranged|was to meet|set to meet|appointment)\b", re.I),
        "A scheduled meeting is told as a meeting that happened.",
    ),
    (
        re.compile(r"\b(?:flew|travell?ed|visited|went) to\b", re.I),
        re.compile(r"\b(?:flew|travell?ed|visited|went|arrived|landed|stayed)\b", re.I),
        re.compile(r"\b(?:proposed|planned|invited|itinerary|booked|intended)\b[^.]{0,40}\b(?:trip|visit|travel|flight)\b|\b(?:trip|visit|flight)\b[^.]{0,40}\b(?:proposed|planned)\b", re.I),
        "A proposed trip is told as a trip that happened.",
    ),
)
MOTIVE = re.compile(
    r"\b(?:because (?:he|she|they) (?:wanted|feared|hated|needed|was jealous|were jealous)|"
    r"(?:he|she|they) (?:must have|surely|obviously|clearly) (?:known|felt|wanted|thought)|"
    r"driven by (?:greed|jealousy|rage|fear)|out of (?:greed|jealousy|spite))\b",
    re.I,
)
TENSION = re.compile(
    r"\b(but|yet|despite|even though|although|instead|until|except|however|still|never|"
    r"nobody|no one|only|refused|vanished|missing|secret|hidden|dead|died|killed|arrested|"
    r"charged|banned|lost|collapsed|against|without|impossible|wrong|lied|denied)\b",
    re.I,
)


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    category: str
    severity: Literal["minor", "major", "critical"]
    location: str = ""  # block key, or "chapter:<key>", or "script"
    chapter: str = ""
    excerpt: str = ""
    problem: str
    harm: str = ""
    fix: str = ""
    related: list[str] = Field(default_factory=list)


class ReviewerScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal[
        "research", "factual", "hook", "architecture", "retention", "narration",
        "chronology", "originality", "visual", "ending",
    ]  # fmt: skip
    score: int = Field(ge=0, le=10)
    explanation: str = Field(max_length=600)


class ReviewerFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal[
        "research", "factual", "hook", "architecture", "retention", "narration",
        "chronology", "originality", "visual", "ending",
    ]  # fmt: skip
    severity: Literal["minor", "major", "critical"]
    block_key: str = Field(default="", max_length=100)
    problem: str = Field(max_length=600)
    harm: str = Field(default="", max_length=400)
    fix: str = Field(default="", max_length=600)


class IndependentReview(BaseModel):
    """What the independent editor returns. Validated before anything is saved."""

    model_config = ConfigDict(extra="forbid")

    verdict: Literal["approve", "revise", "reject"]
    scores: list[ReviewerScore] = Field(max_length=10)
    findings: list[ReviewerFinding] = Field(default_factory=list, max_length=40)
    weakest_section: str = Field(default="", max_length=400)
    summary: str = Field(max_length=1200)


class BlockRewrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    block_key: str = Field(max_length=100)
    text: str = Field(max_length=20000)


class RevisionDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    blocks: list[BlockRewrite] = Field(max_length=60)


INDEPENDENT_EDITOR = (
    "You are the commissioning editor of a documentary channel held to the standard of "
    "Fern, Lume and OriginsDocus. You did not write this script and you owe its writer "
    "nothing. Your job is to find the reasons to reject it. Read it as a viewer would hear "
    "it, once, with a thumb on the skip button.\n"
    "Score each of the ten categories from 0 to 10. Length, detail and correct grammar earn "
    "nothing. A script that explains the same fact twice cannot score above 6 for "
    "architecture or retention. An opening that could introduce any film cannot score "
    "above 5 for hook. An allegation stated as fact, or a person presented as a wrongdoer "
    "for appearing in a record, caps factual at 4 and must be a critical finding. A filing "
    "is not a finding; a request to dismiss is not a dismissal; a bill is not a law; a "
    "scheduled meeting or proposed trip did not necessarily happen.\n"
    "Check every material claim against the research dossier you are given: the dossier's "
    "classification of each claim is fixed and the narration may not upgrade it.\n"
    "For every weakness give the block_key responsible, why it harms the film and the "
    "exact correction. Do not praise. Do not inflate scores to encourage anyone: 8 means "
    "a professional editor would air it unchanged."
)
REVISER = (
    "You are a documentary script editor carrying out an editor's corrections. Rewrite "
    "ONLY the blocks you are given, fixing exactly the listed problems. Keep every fact, "
    "name, number, date and quotation that the dossier supports; add no fact that is not "
    "in the block or the dossier; never turn an allegation into a fact. Do not restate "
    "anything listed under already_explained_elsewhere: refer to it in a clause at most, "
    "and only to add its consequence. Natural spoken English, no headings, no stage "
    "directions, no source ids. Return each block_key with its new text. A block that "
    "should be cut entirely is returned with one short linking sentence."
)


# --------------------------------------------------------------------------- helpers
def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT.split(" ".join(str(text).split())) if s.strip()]


def _blocks(chapters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every narration block in running order, with where it sits."""
    out: list[dict[str, Any]] = []
    for number, chapter in enumerate(chapters):
        rows = chapter.get("blocks") or []
        for position, block in enumerate(rows):
            out.append(
                {
                    "key": str(block.get("block_key") or f"c{number + 1}-b{position + 1}"),
                    "chapter": str(chapter.get("chapter_key") or f"chapter-{number + 1}"),
                    "chapter_number": number,
                    "position": position,
                    "last_in_chapter": position == len(rows) - 1,
                    "text": " ".join(str(block.get("text") or "").split()),
                    "raw": str(block.get("text") or ""),
                    "claim_ids": [str(c) for c in block.get("claim_ids") or []],
                }
            )
    return out


def _names(text: str) -> list[str]:
    found = []
    for match in _NAME.finditer(text):
        name = match.group(1)
        first, last = name.split()[0], name.split()[-1]
        if first in _NOT_NAMES or first in _MONTH_WORDS or last in _MONTH_WORDS:
            continue
        found.append(name)
    return found


def fact_keys(sentence: str) -> set[str]:
    """The hard facts a sentence carries: sums, large numbers, full dates, full names."""
    keys = {"$" + re.sub(r"[^\d.a-z]", "", m.group(0).lower()) for m in _MONEY.finditer(sentence)}
    keys |= {"#" + re.sub(r"[\s,]", "", m.group(0).lower()) for m in _BIGNUM.finditer(sentence)}
    keys |= {"@" + re.sub(r"(?<=\d)(?:st|nd|rd|th)\b|,|\bof\b", "", m.group(0).lower()).replace("  ", " ").strip()
             for m in _FULLDATE.finditer(sentence)}  # fmt: skip
    keys |= {"&" + name.lower() for name in _names(sentence)}
    return keys


def _digits(text: str) -> set[str]:
    """Every number written in figures, commas removed."""
    return set(re.findall(r"\d+(?:\.\d+)?", text.replace(",", "")))


def _excerpt(text: str, limit: int = 180) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# --------------------------------------------------------------------------- stage A
def classify_claim(claim: dict[str, Any]) -> str:
    """One of CLASSIFICATIONS, from the research record. Never upgraded by narration."""
    text = str(claim.get("text") or "").lower()
    kind = str(claim.get("claim_type") or "").lower()
    status = str(claim.get("review_status") or "").lower()
    evidence = [e for e in claim.get("evidence") or [] if isinstance(e, dict)]
    relations = {str(e.get("relationship") or "").lower() for e in evidence}
    if status in {"disputed", "contested"} or "contradicts" in relations or "disputes" in relations:
        return "disputed_information"
    if re.search(r"\bprosecut\w+|\bdistrict attorney\b|\bthe state (?:says|said|argues|alleges)", text):
        return "prosecutorial_position"
    if re.search(r"\bdefen[cs]e (?:says|said|argues|argued|attorney|lawyer|team|motion|filed|asked|moved|sought|requested)|\b(?:his|her|their) (?:lawyer|attorney)s?\b", text):
        return "defence_position"
    if re.search(r"\balleg\w+|\baccus\w+|\bcharged with\b|\bindict\w+|\bcomplaint (?:says|alleges)|\bpolice (?:say|said|believe)", text) or kind in {"allegation", "accusation"}:
        return "official_allegation"
    if re.search(r"\bwitness\w*|\btestif\w+|\brecalled\b|\bremembered\b|\btold (?:police|investigators|reporters)", text) or kind in {"testimony", "witness"}:
        return "witness_account"
    if re.search(r"\bexperts?\b|\banalysts?\b|\bhistorians?\b|\bprofessor\b|\bscholars?\b", text) or kind in {"interpretation", "analysis", "opinion"}:
        return "expert_interpretation"
    if not evidence:
        return "unknown_or_unresolved" if status in {"open", "unresolved", "unknown"} else "unverified_claim"
    groups = {str(e.get("independence_group") or e.get("source_id") or "") for e in evidence}
    verified = any(e.get("quote_verified") for e in evidence)
    if status in {"resolved", "verified", "approved", "accepted"} and (verified or len(groups) >= 2):
        return "verified_fact"
    if re.search(r"\breport(?:ed|s|edly)\b|\baccording to\b", text) or len(groups) < 2:
        return "media_report" if status not in {"resolved", "verified"} or not verified else "verified_fact"
    return "verified_fact"


def dossier(claims: list[dict[str, Any]]) -> dict[str, Any]:
    """The structured research record the writer works from and may not alter."""
    entries: list[dict[str, Any]] = []
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        evidence = [e for e in claim.get("evidence") or [] if isinstance(e, dict)]
        groups = {str(e.get("independence_group") or e.get("source_id") or "") for e in evidence} - {""}
        first = evidence[0] if evidence else {}
        classification = classify_claim(claim)
        entries.append(
            {
                "claim_id": str(claim.get("id") or claim.get("claim_id") or ""),
                "statement": str(claim.get("text") or "")[:600],
                "classification": classification,
                "source": str(first.get("source_title") or first.get("publisher") or ""),
                "source_url": str(first.get("source_url") or ""),
                "passage": str(first.get("quote") or "")[:400],
                "date_basis": str(first.get("date_basis") or "unknown"),
                "sources": len(evidence),
                "independently_corroborated": len(groups) >= 2,
                "disputed": classification == "disputed_information",
                "requires_qualification": classification
                not in {"verified_fact"}
                or bool(claim.get("scope_note")),
                "material": bool(claim.get("is_material")),
                "quote_verified": any(e.get("quote_verified") for e in evidence),
            }
        )
    material = [e for e in entries if e["material"]] or entries
    by_class: dict[str, int] = defaultdict(int)
    for entry in entries:
        by_class[entry["classification"]] += 1
    return {
        "claims": entries,
        "counts": dict(by_class),
        "total": len(entries),
        "material": len(material),
        "material_with_source": sum(1 for e in material if e["sources"]),
        "material_corroborated": sum(1 for e in material if e["independently_corroborated"]),
        "material_verified_quote": sum(1 for e in material if e["quote_verified"]),
        "unknown_date_basis": sum(1 for e in material if e["sources"] and e["date_basis"] == "unknown"),
        "limitations": [
            text
            for text, hit in (
                ("Some material claims rest on a single source.",
                 any(e["sources"] == 1 for e in material)),
                ("Some material claims have no source attached.",
                 any(not e["sources"] for e in material)),
                ("Some sources carry only a publication date, not the date of the event.",
                 any(e["date_basis"] == "publication_date" for e in material)),
            )
            if hit
        ],  # fmt: skip
    }


# --------------------------------------------------------------------------- stage C
def hook_score(text: str) -> tuple[int, list[str]]:
    """An opening out of ten, with what it lacks. Judged on its first three sentences."""
    opening = _sentences(text)[:3]
    joined = " ".join(opening)
    if not joined:
        return 0, ["There is no opening."]
    score, notes = 4, []
    if GENERIC_OPENERS.search(joined):
        score -= 3
        notes.append("It opens on a stock line that could start any film.")
    if TENSION.search(joined):
        score += 2
    else:
        notes.append("Nothing is in conflict in the first three sentences.")
    specifics = len(fact_keys(joined)) + len(_YEAR.findall(joined))
    if specifics:
        score += min(2, specifics)
    else:
        notes.append("No name, number or date: the opening is atmosphere, not the story.")
    if len(opening[0].split()) <= 24:
        score += 1
    else:
        notes.append("The first sentence is too long to land in one breath.")
    if re.search(r"\?|\bwhy\b|\bhow\b|\bwho\b|\bnobody\b|\bno one\b|\bnever\b|\bstill\b", joined, re.I):
        score += 1
    else:
        notes.append("It leaves no open question for the viewer to stay for.")
    if FILLER.search(joined) or CLIFFHANGER.search(joined):
        score -= 2
        notes.append("It manufactures drama instead of stating what is extraordinary.")
    if re.match(r"\s*(?:in|on|during|by)\s+(?:the\s+)?(?:early|late|mid|spring|summer|autumn|winter)?\s*\d{4}", joined, re.I) and not TENSION.search(opening[0]):
        score -= 1
        notes.append("It starts with a date and background instead of the central conflict.")
    return max(0, min(10, score)), notes


def opening_concepts(chapters: list[dict[str, Any]], limit: int = 4) -> list[dict[str, Any]]:
    """Other openings already in the script: its most arresting sentences, scored the same
    way, so the strongest true statement leads instead of the first one written."""
    rows = _blocks(chapters)
    candidates: list[tuple[int, int, str, str]] = []
    for row in rows:
        lines = _sentences(row["text"])
        for index, sentence in enumerate(lines):
            if not 6 <= len(sentence.split()) <= 30:
                continue
            follow = " ".join(lines[index : index + 2])
            score, _ = hook_score(follow)
            candidates.append((score, -row["chapter_number"], row["key"], follow))
    candidates.sort(reverse=True)
    seen, out = set(), []
    for score, _, key, text in candidates:
        if text in seen:
            continue
        seen.add(text)
        out.append({"block_key": key, "text": _excerpt(text, 260), "score": score})
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------- stage F
def coverage(chapters: list[dict[str, Any]]) -> dict[str, Any]:
    """Where each hard fact is first explained and every place it is said again."""
    rows = _blocks(chapters)
    places: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        for sentence in _sentences(row["text"]):
            for key in fact_keys(sentence):
                if not places[key] or places[key][-1]["block_key"] != row["key"]:
                    places[key].append({"block_key": row["key"], "chapter": row["chapter"],
                                        "sentence": sentence, "words": checks.words(sentence)})  # fmt: skip
    repeated: list[dict[str, Any]] = []
    for key, mentions in places.items():
        if len(mentions) < 2:
            continue
        first = mentions[0]
        again = []
        for later in mentions[1:]:
            new_words = later["words"] - first["words"]
            shared = len(later["words"] & first["words"]) / max(1, min(len(later["words"]), len(first["words"])))
            # A later mention is fair when it mostly says something new about the fact.
            if shared >= 0.5 or len(new_words) < 4:
                again.append(later | {"overlap": round(shared, 2)})
        kind = key[0]
        # A name is said many times in a film about that person; a sum or a date is not.
        threshold = 3 if kind == "&" else 2
        if again and (len(mentions) >= threshold):
            repeated.append(
                {
                    "fact": key[1:],
                    "kind": {"$": "sum", "#": "figure", "@": "date", "&": "person"}[kind],
                    "primary": {"block_key": first["block_key"], "chapter": first["chapter"],
                                "sentence": _excerpt(first["sentence"])},
                    "repeats": [
                        {"block_key": m["block_key"], "chapter": m["chapter"],
                         "sentence": _excerpt(m["sentence"]), "overlap": m["overlap"]}
                        for m in again
                    ],
                    "mentions": len(mentions),
                }
            )  # fmt: skip
    restated = checks.restatements([(r["key"], r["text"]) for r in rows], threshold=0.7)
    exact: list[dict[str, Any]] = []
    seen_text: dict[str, str] = {}
    for row in rows:
        normal = re.sub(r"[^a-z0-9 ]", "", row["text"].lower())
        if len(normal.split()) >= 8:
            if normal in seen_text:
                exact.append({"block_key": row["key"], "earlier": seen_text[normal],
                              "sentence": _excerpt(row["text"])})  # fmt: skip
            else:
                seen_text[normal] = row["key"]
    openings: list[dict[str, Any]] = []
    firsts = [(r["chapter"], r["key"], _sentences(r["text"])[:2]) for r in rows if r["position"] == 0]
    for index, (chapter, key, lines) in enumerate(firsts):
        mine = checks.words(" ".join(lines))
        for other_chapter, other_key, other_lines in firsts[:index]:
            theirs = checks.words(" ".join(other_lines))
            if len(mine) >= 5 and len(theirs) >= 5 and len(mine & theirs) / min(len(mine), len(theirs)) >= 0.6:
                openings.append({"chapter": chapter, "block_key": key, "earlier_chapter": other_chapter,
                                 "earlier": other_key, "sentence": _excerpt(" ".join(lines))})  # fmt: skip
                break
    return {
        "facts_tracked": len(places),
        "repeated_facts": sorted(repeated, key=lambda r: -len(r["repeats"])),
        "restated_sentences": [
            {"block_key": r.block_key, "earlier": r.earlier_key, "sentence": _excerpt(r.sentence),
             "overlap": r.overlap}
            for r in restated
        ],  # fmt: skip
        "exact_repeats": exact,
        "repeated_chapter_openings": openings,
    }


# --------------------------------------------------------------------------- stage G
_AGE = re.compile(
    r"\b([A-Z][a-z]+(?:\s[A-Z][a-z]+)?),?\s+(?:who\s+was\s+|then\s+|aged\s+|age\s+)?(\d{1,3})(?:,|\s+years?\s+old\b|-year-old\b)"
    r"|\b(\d{1,3})-year-old\s+([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)\b"
)


_MONTH_YEAR = re.compile(rf"\b({_MONTHS})\s+(?:\d{{1,2}}(?:st|nd|rd|th)?,?\s+)?(?:of\s+)?(\d{{4}})\b")


def _latest_moment(text: str) -> tuple[int, int, str]:
    """The latest point in time a text names: (year, month or 0, how it was written)."""
    months = _MONTHS.split("|")
    best = (0, 0, "")
    for match in _MONTH_YEAR.finditer(text):
        best = max(best, (int(match.group(2)), months.index(match.group(1)) + 1,
                          f"{match.group(1)} {match.group(2)}"))  # fmt: skip
    for year in _YEAR.findall(text):
        if int(year) > best[0]:
            best = (int(year), 0, year)
    return best


def chronology(chapters: list[dict[str, Any]], claims_text: str = "") -> list[Finding]:
    rows = _blocks(chapters)
    found: list[Finding] = []
    per_chapter: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        per_chapter[row["chapter"]].append(row["text"])
    for note in checks.chronology_jumps([" ".join(v) for v in per_chapter.values()]):
        found.append(Finding(
            code="time_jump", category="chronology", severity="minor", location="script",
            problem=note, harm="Viewers lose the order of events.",
            fix="Tell it once in order, or mark the return to the earlier year on purpose.",
        ))  # fmt: skip
    ages: dict[str, dict[int, tuple[str, set[str]]]] = defaultdict(dict)
    for row in rows:
        for sentence in _sentences(row["text"]):
            years = set(_YEAR.findall(sentence))
            for match in _AGE.finditer(sentence):
                name = (match.group(1) or match.group(4) or "").split()[-1]
                age = int(match.group(2) or match.group(3) or 0)
                if not name or name in _NOT_NAMES or name in _MONTH_WORDS or not 0 < age < 120:
                    continue
                ages[name].setdefault(age, (row["key"], years))
    for name, seen in ages.items():
        if len(seen) < 2:
            continue
        low, high = min(seen), max(seen)
        years_low, years_high = seen[low][1], seen[high][1]
        explained = (
            years_low and years_high
            and abs((int(max(years_high)) - int(min(years_low))) - (high - low)) <= 1
        )  # fmt: skip
        if not explained:
            found.append(Finding(
                code="conflicting_ages", category="chronology", severity="major",
                location=seen[high][0], related=[seen[low][0]],
                problem=f"{name} is {low} in one place and {high} in another, and the dates "
                "given do not account for the difference.",
                harm="A viewer who notices stops trusting every other number.",
                fix="Give each age with the date it applies to, or correct the wrong one.",
            ))  # fmt: skip
    # Two different full dates attached to the same event words.
    events: dict[frozenset[str], dict[str, str]] = {}
    for row in rows:
        for sentence in _sentences(row["text"]):
            dates = [m.group(0) for m in _FULLDATE.finditer(sentence) if re.search(r"\d{1,2}", m.group(0).replace(m.group(0)[-4:], "") if m.group(0)[-4:].isdigit() else m.group(0))]
            if len(dates) != 1:
                continue
            key_words = frozenset(sorted(checks.words(_FULLDATE.sub("", sentence)) - {w for w in checks.words(sentence) if w.isdigit()})[:40])
            for other, seen_dates in events.items():
                if len(key_words) >= 5 and len(key_words & other) / min(len(key_words), len(other)) >= 0.75:
                    normal = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b|,", "", dates[0].lower())
                    if seen_dates and normal not in seen_dates:
                        found.append(Finding(
                            code="conflicting_dates", category="chronology", severity="major",
                            location=row["key"], related=list(seen_dates.values())[:1],
                            excerpt=_excerpt(sentence),
                            problem=f"The same event is dated {dates[0]} here and "
                            f"{next(iter(seen_dates))} earlier.",
                            harm="One of the two dates is wrong.",
                            fix="Check the dossier and keep the supported date.",
                        ))  # fmt: skip
                    seen_dates.setdefault(normal, row["key"])
                    break
            else:
                if len(key_words) >= 5:
                    events[key_words] = {re.sub(r"(?<=\d)(?:st|nd|rd|th)\b|,", "", dates[0].lower()): row["key"]}
    if rows:
        all_years = [int(y) for row in rows for y in _YEAR.findall(row["text"])]
        research_years = [int(y) for y in _YEAR.findall(claims_text)]
        latest = max(all_years + research_years, default=0)
        ending_text = " ".join(r["text"] for r in rows[-2:])
        told_year, told_month, told_label = _latest_moment(" ".join(r["text"] for r in rows))
        known_year, known_month, known_label = _latest_moment(claims_text)
        # Later by a year, or by a month where both name the month.
        if research_years and (
            known_year > told_year
            or (known_year == told_year and told_month and known_month > told_month)
        ):
            found.append(Finding(
                code="stale_ending", category="chronology", severity="major", location=rows[-1]["key"],
                problem=f"The research runs to {known_label} but the script stops at "
                f"{told_label or 'an undated point'}.",
                harm="The film ends on an out-of-date position and leaves out what happened next.",
                fix=f"State where things stand as of {known_label}.",
            ))  # fmt: skip
        elif latest and len(set(all_years)) >= 3 and str(latest) not in ending_text and not re.search(r"\b(today|now|still|as of|so far|to this day|remains?)\b", ending_text, re.I):
            found.append(Finding(
                code="ending_not_latest", category="chronology", severity="minor",
                location=rows[-1]["key"],
                problem=f"The script reaches {latest} but the ending does not say where "
                "things stand at the latest point.",
                harm="The viewer is left without the current position.",
                fix="Close on the latest verified state of the story.",
            ))  # fmt: skip
    return found


# --------------------------------------------------------------------------- stage H
def audit(chapters: list[dict[str, Any]], record: dict[str, Any],
          integrity_report: dict[str, Any] | None = None,
          author_supplied: bool = False) -> list[Finding]:  # fmt: skip
    """Factual and legal faults in the narration, block by block."""
    rows = _blocks(chapters)
    entries = record.get("claims") or []
    research = " ".join(f"{e['statement']} {e['passage']}" for e in entries)
    by_id = {e["claim_id"]: e for e in entries}
    claim_bags = [(e, checks.words(e["statement"])) for e in entries]
    found: list[Finding] = []
    for row in rows:
        text = row["text"]
        raw = row["raw"]
        leak = METADATA.search(raw)
        if leak:
            found.append(Finding(
                code="metadata_in_narration", category="narration", severity="critical",
                location=row["key"], chapter=row["chapter"], excerpt=_excerpt(leak.group(0), 80),
                problem=f"Research metadata is in the narration: “{_excerpt(leak.group(0), 60)}”.",
                harm="The narrator would read a source id, a link or a label aloud.",
                fix="Remove it; the narration carries only what is spoken.",
            ))  # fmt: skip
        glued = GLUED.search(text)
        if glued:
            found.append(Finding(
                code="malformed_sentence", category="narration", severity="major",
                location=row["key"], chapter=row["chapter"], excerpt=_excerpt(glued.group(0), 60),
                problem=f"Two sentences are run together or words are doubled near “{glued.group(0)}”.",
                harm="The narrator stumbles and the caption is wrong.",
                fix="Separate the sentences and remove the doubled word.",
            ))  # fmt: skip
        linked = [by_id[c] for c in row["claim_ids"] if c in by_id]
        for sentence in _sentences(text):
            bag = checks.words(sentence)
            accusation = ACCUSATION.search(sentence)
            if accusation and _names(sentence) and not ATTRIBUTION.search(sentence):
                support = [e for e, words in claim_bags
                           if len(bag & words) >= max(3, int(0.5 * min(len(bag), len(words))))]  # fmt: skip
                if not any(e["classification"] == "verified_fact" and accusation.group(0).lower()[:5] in e["statement"].lower() for e in support + linked):
                    found.append(Finding(
                        code="allegation_as_fact", category="factual", severity="critical",
                        location=row["key"], chapter=row["chapter"], excerpt=_excerpt(sentence),
                        problem=f"“{accusation.group(0)}” is stated about a named person as fact, "
                        "with no attribution and no verified finding in the dossier.",
                        harm="An accusation presented as established is defamatory and wrong.",
                        fix="Say who alleges it and what stage the case is at, or cut it.",
                    ))  # fmt: skip
            if ASSOCIATION.search(sentence) and _names(sentence):
                window = sentence
                if ASSOCIATION_GUILT.search(window) and not ASSOCIATION_CAVEAT.search(text):
                    found.append(Finding(
                        code="guilt_by_association", category="factual", severity="critical",
                        location=row["key"], chapter=row["chapter"], excerpt=_excerpt(sentence),
                        problem="A person is presented as a wrongdoer for appearing in a record.",
                        harm="Appearing in a document, a photograph or a log proves nothing.",
                        fix="Say what the record shows and that it is not an accusation, with "
                        "the person's response if there is one.",
                    ))  # fmt: skip
            for says, needs, weaker, message in LEGAL_TRAPS:
                if not says.search(sentence):
                    continue
                # Only the research that speaks about the same thing counts.
                about = " ".join(
                    f"{e['statement']} {e['passage']}" for e, words in claim_bags
                    if len(bag & words) >= 3 or e in linked
                )  # fmt: skip
                if about and weaker.search(about) and not needs.search(about):
                    found.append(Finding(
                        code="legal_overstatement", category="factual", severity="critical",
                        location=row["key"], chapter=row["chapter"], excerpt=_excerpt(sentence),
                        problem=message + " The research supports only the weaker statement.",
                        harm="The legal position of the case is misreported.",
                        fix="Describe the procedural step exactly as the source does.",
                    ))  # fmt: skip
                    break
            if MOTIVE.search(sentence) and not ATTRIBUTION.search(sentence):
                found.append(Finding(
                    code="invented_motive", category="factual", severity="major",
                    location=row["key"], chapter=row["chapter"], excerpt=_excerpt(sentence),
                    problem="A motive or state of mind is asserted with no source.",
                    harm="It is speculation told as knowledge.",
                    fix="Attribute it to who said so, or cut it.",
                ))  # fmt: skip
        # A block of hard facts that nothing in the dossier supports.
        hard = {k for s in _sentences(text) for k in fact_keys(s) if k[0] in "$#@"}
        if hard and entries and not author_supplied:
            block_bag = checks.words(text)
            best = max((len(block_bag & words) / max(1, min(len(block_bag), len(words))) for _, words in claim_bags), default=0.0)
            unsupported = sorted(n for n in _digits(text) - _digits(research) if len(n) >= 2)
            if not linked and best < 0.3:
                found.append(Finding(
                    code="unsupported_material_claim", category="factual", severity="critical",
                    location=row["key"], chapter=row["chapter"], excerpt=_excerpt(text),
                    problem="This block states figures or dates that no claim in the dossier supports.",
                    harm="A material statement with no source cannot be published.",
                    fix="Link it to its claim, or remove the unsupported detail.",
                ))  # fmt: skip
            elif unsupported:
                found.append(Finding(
                    code="figure_not_in_research", category="factual", severity="major",
                    location=row["key"], chapter=row["chapter"], excerpt=_excerpt(text),
                    problem=f"The figure {unsupported[0]} does not appear anywhere in the research.",
                    harm="A number the research never gives may be invented or mistyped.",
                    fix="Use the figure the source gives, or cut it.",
                ))  # fmt: skip
        for entry in linked:
            if entry["classification"] in {"official_allegation", "prosecutorial_position", "defence_position", "witness_account", "unverified_claim", "disputed_information"} and not ATTRIBUTION.search(text):
                found.append(Finding(
                    code="classification_upgraded", category="factual", severity="critical",
                    location=row["key"], chapter=row["chapter"], excerpt=_excerpt(text),
                    problem=f"The dossier classes this as {entry['classification'].replace('_', ' ')}, "
                    "but the narration states it flatly, with no attribution.",
                    harm="The writer has upgraded an allegation or one side's position into fact.",
                    fix="Attribute it to the party who says it.",
                ))  # fmt: skip
                break
    for issue in (integrity_report or {}).get("issues") or []:
        severity = str(issue.get("severity") or "minor")
        if severity not in {"major", "critical"}:
            continue
        category = str(issue.get("category") or "")
        found.append(Finding(
            code=f"integrity_{category}"[:60], category="chronology" if category in {"chronology", "date_mismatch"} else "factual",
            severity="critical" if severity == "critical" else "major",
            location=str(issue.get("block_key") or "script"),
            problem=str(issue.get("finding") or "")[:500],
            harm="The integrity check could not match this to the evidence.",
            fix=str(issue.get("required_action") or "")[:400],
        ))  # fmt: skip
    return found


# --------------------------------------------------------------------------- stage B/D
def story_design(chapters: list[dict[str, Any]], architecture: dict[str, Any] | None,
                 record: dict[str, Any]) -> dict[str, Any]:  # fmt: skip
    """The story as designed and as written: premise, question, promise, the event map,
    the turns, and what each chapter adds."""
    architecture = architecture or {}
    rows = _blocks(chapters)
    events: list[dict[str, Any]] = []
    for row in rows:
        for sentence in _sentences(row["text"]):
            year = _YEAR.search(sentence)
            if year:
                date = _FULLDATE.search(sentence)
                events.append({"year": int(year.group(1)), "when": date.group(0) if date else year.group(1),
                               "what": _excerpt(sentence, 160), "block_key": row["key"]})  # fmt: skip
    seen_when: set[str] = set()
    event_map = []
    for event in sorted(events, key=lambda e: e["year"]):
        if event["when"] not in seen_when:
            seen_when.add(event["when"])
            event_map.append(event)
    turns = [
        {"block_key": row["key"], "text": _excerpt(sentence, 180)}
        for row in rows for sentence in _sentences(row["text"])
        if re.search(r"^(?:but|then|until|instead)\b|\b(?:changed|reversed|overturned|ruled|"
                     r"discovered|revealed|admitted|collapsed|arrested|vanished|turned out)\b",
                     sentence, re.I)
    ][:8]  # fmt: skip
    seen_words: set[str] = set()
    seen_keys: set[str] = set()
    sections = []
    chapter_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        chapter_rows[row["chapter"]].append(row)
    planned = {str(c.get("chapter_key")): c for c in architecture.get("chapters") or [] if isinstance(c, dict)}
    previous_last = ""
    for number, (key, members) in enumerate(chapter_rows.items()):
        text = " ".join(m["text"] for m in members)
        bag = checks.words(text)
        keys = {k for s in _sentences(text) for k in fact_keys(s)}
        new_share = len(bag - seen_words) / max(1, len(bag))
        new_keys = keys - seen_keys
        first = _sentences(text)[:1]
        last = _sentences(text)[-1:] or [""]
        questions = [s for s in _sentences(text) if s.endswith("?")]
        linked = bool(previous_last) and len(checks.words(first[0] if first else "") & checks.words(previous_last)) >= 1
        sections.append(
            {
                "chapter": key,
                "purpose": str((planned.get(key) or {}).get("purpose") or ""),
                "new_information_share": round(new_share, 2),
                "new_facts": sorted(k[1:] for k in new_keys)[:8],
                "question_created": _excerpt(questions[-1], 160) if questions else "",
                "connects_to_previous": linked if number else True,
                "sets_up_next": bool(TENSION.search(last[0])) or last[0].endswith("?"),
                "advances": number == 0 or new_share >= 0.35 and bool(new_keys) or new_share >= 0.5,
                "words": len(text.split()),
            }
        )
        seen_words |= bag
        seen_keys |= keys
        previous_last = " ".join(_sentences(text)[-2:])
    removable = [
        {"block_key": row["key"], "why": "Carries no name, number, date or turn the film has not already given."}
        for index, row in enumerate(rows)
        if index and not {k for s in _sentences(row["text"]) for k in fact_keys(s)}
        - {k for earlier in rows[:index] for s in _sentences(earlier["text"]) for k in fact_keys(s)}
        and not TENSION.search(row["text"]) and len(row["text"].split()) >= 25
    ][:10]  # fmt: skip
    premise = str(architecture.get("premise") or "")
    question = str(architecture.get("central_question") or "")
    return {
        "premise": premise,
        "central_question": question,
        "viewer_promise": str(architecture.get("thesis") or "")
        or (f"By the end you will know the answer to: {question}" if question else ""),
        "approach": str(architecture.get("selected_approach") or ""),
        "event_map": event_map[:30],
        "turning_points": turns,
        "sections": sections,
        "removable": removable,
        "unresolved": [e["statement"][:200] for e in record.get("claims") or []
                       if e["classification"] in {"unknown_or_unresolved", "disputed_information"}][:6],
    }  # fmt: skip


# --------------------------------------------------------------------------- visuals
_VISUALS: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"[“\"][^”\"]{12,}[”\"]"), "Quote set in type with the speaker named", "graphic"),
    (_MONEY, "Animated statistic: the sum counting up", "graphic"),
    (_BIGNUM, "Animated statistic", "graphic"),
    (re.compile(r"\b(memo|ruling|filing|motion|indictment|affidavit|report|letter|email|order|opinion|complaint|autopsy|transcript|contract|warrant|verdict|lawsuit)\b", re.I),
     "Document animation with the key line shown", "archive"),
    (_FULLDATE, "Date card on the documentary timeline", "graphic"),
    (re.compile(r"\b(?:in|at|near|from|across|outside)\s+[A-Z][a-z]+(?:\s[A-Z][a-z]+)?(?:,\s[A-Z][a-z]+)?"),
     "Animated map locating the place", "graphic"),
    (re.compile(r"\b(courtroom|hospital|prison|street|house|hotel|bank|bridge|river|island|factory|stadium|airport|office|school|church)\b", re.I),
     "Photograph or footage of the place; a 3D reconstruction if none exists", "archive_or_reconstruction"),
    (_NAME, "Archival photograph of the person named", "archive"),
)


def visuals(chapters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for row in _blocks(chapters):
        treatments, needs = [], set()
        for pattern, treatment, need in _VISUALS:
            if pattern.search(row["text"]) and treatment not in treatments:
                treatments.append(treatment)
                needs.add(need)
            if len(treatments) >= 3:
                break
        out.append(
            {
                "block_key": row["key"],
                "chapter": row["chapter"],
                "treatments": treatments or ["Motion graphic of the sentence's key words"],
                "specific": bool(treatments),
                "requires_archive": "archive" in needs or "archive_or_reconstruction" in needs,
                "may_need_reconstruction": "archive_or_reconstruction" in needs,
                "note": "A reconstruction must be labelled as one; it is never shown as "
                "authentic footage." if "archive_or_reconstruction" in needs else "",
            }
        )
    return out


# --------------------------------------------------------------------------- runtime
def runtime(chapters: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    words = sum(len(r["text"].split()) for r in _blocks(chapters))
    wpm = max(80, int(config.get("words_per_minute") or 150))
    requested = float(config.get("target_runtime_minutes") or 0)
    estimated = words / wpm
    target = round(requested * wpm)
    # A film may come in a little under: a script cut clean of repetition that runs
    # ten and a half minutes of twelve is a better film than one padded to the mark.
    low, high = round(target * 0.85), round(target * 1.15)
    asked = float(config.get("requested_runtime_minutes") or requested)
    return {
        "asked_minutes": asked,
        "evidence_minutes": config.get("evidence_runtime_minutes"),
        "fitted_to_evidence": bool(asked and requested and requested < asked),
        "note": str(config.get("runtime_note") or ""),
        "narration_words": words,
        "words_per_minute": wpm,
        "estimated_minutes": round(estimated, 2),
        "requested_minutes": requested,
        "target_words": target,
        "acceptable_words": [low, high] if requested else [],
        "within_range": not requested or low <= words <= high,
        "assumption": f"Runtime assumes this narrator's measured pace of {wpm} words a minute, "
        "pauses included. A typical documentary read is 125 to 145; change the pace in the "
        "project settings and the target changes with it.",
    }


# --------------------------------------------------------------------------- scoring
def _narration_findings(chapters: list[dict[str, Any]]) -> list[Finding]:
    rows = _blocks(chapters)
    found: list[Finding] = []
    formulas = [(row, hit) for row in rows for hit in checks.record_formulas(row["text"])]
    for row, hit in formulas[checks.RECORD_FORMULA_LIMIT :]:
        found.append(Finding(
            code="record_formula", category="narration",
            severity="major" if len(formulas) > 3 else "minor",
            location=row["key"], chapter=row["chapter"], excerpt=_excerpt(str(hit), 80),
            problem=f"“{hit}” again: the script reads the record aloud ({len(formulas)} times).",
            harm="It sounds like a database, not a storyteller.",
            fix="State the fact; name the source only when the source itself matters.",
        ))  # fmt: skip
    opener_count: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        lines = _sentences(row["text"])
        if lines:
            opener_count[" ".join(lines[0].lower().split()[:3])].append(row["key"])
        for sentence in lines:
            if len(sentence.split()) > 45:
                found.append(Finding(
                    code="overlong_sentence", category="narration", severity="minor",
                    location=row["key"], chapter=row["chapter"], excerpt=_excerpt(sentence, 120),
                    problem=f"A sentence of {len(sentence.split())} words.",
                    harm="It cannot be spoken in one breath or followed by ear.",
                    fix="Split it at its turn.",
                ))  # fmt: skip
        for question in checks.weak_questions(row["text"]):
            found.append(Finding(
                code="weak_question", category="retention", severity="minor",
                location=row["key"], chapter=row["chapter"], excerpt=_excerpt(question, 120),
                problem="A question that only asks for the next fact.",
                harm="It opens no conflict, so it creates no reason to keep watching.",
                fix="Ask what is at stake, or state the fact.",
            ))  # fmt: skip
        filler = FILLER.search(row["text"])
        if filler:
            found.append(Finding(
                code="generic_phrase", category="originality", severity="minor",
                location=row["key"], chapter=row["chapter"], excerpt=filler.group(0),
                problem=f"Stock phrase: “{filler.group(0)}”.",
                harm="It is a phrase every generated script uses.",
                fix="Say the specific thing instead.",
            ))  # fmt: skip
    for start, keys in opener_count.items():
        if len(keys) >= 3 and len(start.split()) == 3:
            found.append(Finding(
                code="repeated_sentence_opener", category="originality", severity="minor",
                location=keys[2], related=keys[:2],
                problem=f"{len(keys)} paragraphs open with “{start}…”.",
                harm="The narration falls into a template.", fix="Vary how paragraphs begin.",
            ))  # fmt: skip
    cliffs = [row for row in rows if CLIFFHANGER.search(" ".join(_sentences(row["text"])[-1:]))]
    if len(cliffs) >= 3 or (rows and len(cliffs) / len(rows) > 0.3 and len(cliffs) >= 2):
        found.append(Finding(
            code="artificial_cliffhangers", category="retention", severity="major",
            location=cliffs[-1]["key"], related=[c["key"] for c in cliffs[:-1]],
            problem=f"{len(cliffs)} paragraphs end on a manufactured cliffhanger.",
            harm="Promised drama that the next line does not deliver teaches the viewer to leave.",
            fix="Let the next fact carry the momentum; keep one at most.",
        ))  # fmt: skip
    return found


def _ending_findings(chapters: list[dict[str, Any]], design: dict[str, Any]) -> list[Finding]:
    rows = _blocks(chapters)
    if not rows:
        return []
    last = rows[-1]
    text = last["text"]
    lines = _sentences(text)
    found: list[Finding] = []
    promise = checks.words(f"{design.get('central_question', '')} {design.get('premise', '')} "
                           + " ".join(_sentences(rows[0]["text"])[:3]))  # fmt: skip
    ending_bag = checks.words(" ".join(r["text"] for r in rows[-2:]))
    if not text.rstrip().endswith((".", "!", "”", '"', "’")) or (lines and lines[-1].endswith("?")):
        found.append(Finding(
            code="incomplete_ending", category="ending", severity="critical", location=last["key"],
            excerpt=_excerpt(lines[-1] if lines else text, 120),
            problem="The script stops mid-thought or on a question it never answers.",
            harm="The film has no ending.", fix="Write the close: what is now known, and what is not.",
        ))  # fmt: skip
    if len(text.split()) < 25:
        found.append(Finding(
            code="thin_ending", category="ending", severity="major", location=last["key"],
            problem="The ending is a single short line.",
            harm="There is no payoff for the time the viewer spent.",
            fix="Answer the opening question and state where things stand.",
        ))  # fmt: skip
    if GENERIC_ENDINGS.search(text):
        found.append(Finding(
            code="generic_ending", category="ending", severity="major", location=last["key"],
            excerpt=GENERIC_ENDINGS.search(text).group(0),  # type: ignore[union-attr]
            problem="The film closes on a stock line.",
            harm="A generic close throws away the payoff.",
            fix="End on the specific fact or image that answers the opening.",
        ))  # fmt: skip
    if promise and len(promise & ending_bag) < 2 and len(rows) > 2:
        found.append(Finding(
            code="ending_ignores_opening", category="ending", severity="major", location=last["key"],
            problem="The ending does not return to what the opening promised.",
            harm="The central question is left hanging.",
            fix="Close the loop the opening opened.",
        ))  # fmt: skip
    return found


def _deduct(findings: list[Finding], category: str, *, minor: float = 0.5, major: float = 1.5,
            critical: float = 4.0, cap_minor: float = 2.0) -> float:  # fmt: skip
    mine = [f for f in findings if f.category == category]
    minors = min(cap_minor, minor * sum(1 for f in mine if f.severity == "minor"))
    return (minors + major * sum(1 for f in mine if f.severity == "major")
            + critical * sum(1 for f in mine if f.severity == "critical"))  # fmt: skip


def assess(
    chapters: list[dict[str, Any]],
    *,
    claims: list[dict[str, Any]] | None = None,
    architecture: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    integrity_report: dict[str, Any] | None = None,
    review: IndependentReview | None = None,
    reviewer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The full editorial assessment of a script. Deterministic for the same inputs;
    ``review`` (the independent editor's answer) can only lower a score."""
    config = dict(config or {})
    author_supplied = config.get("script_source") == "upload"
    record = dossier(list(claims or []))
    rows = _blocks(chapters)
    design = story_design(chapters, architecture, record)
    cover = coverage(chapters)
    time = runtime(chapters, config)
    shots = visuals(chapters)
    findings: list[Finding] = []

    # ---- repetition
    for item in cover["exact_repeats"]:
        findings.append(Finding(
            code="repeated_paragraph", category="architecture", severity="critical",
            location=item["block_key"], related=[item["earlier"]], excerpt=item["sentence"],
            problem="This paragraph is a copy of an earlier one.",
            harm="The viewer hears the same paragraph twice.", fix="Cut it.",
        ))  # fmt: skip
    restated_blocks: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in cover["restated_sentences"]:
        restated_blocks[item["block_key"]].append(item)
    for key, items in restated_blocks.items():
        findings.append(Finding(
            code="restated_fact", category="architecture",
            severity="major",
            location=key, related=sorted({i["earlier"] for i in items}),
            excerpt=items[0]["sentence"],
            problem=f"{len(items)} sentence(s) here say again what an earlier block already said.",
            harm="Repetition is where viewers leave: nothing new is arriving.",
            fix="Cut the restatement, or keep one clause and add only its consequence.",
        ))  # fmt: skip
    for item in cover["repeated_facts"]:
        where = [r["block_key"] for r in item["repeats"]]
        findings.append(Finding(
            code="fact_explained_twice", category="retention",
            severity="major" if item["kind"] != "person" or len(where) >= 2 else "minor",
            location=where[0], related=[item["primary"]["block_key"], *where[1:]],
            excerpt=item["repeats"][0]["sentence"],
            problem=f"The {item['kind']} “{item['fact']}” is explained in {item['mentions']} "
            f"places; its home is {item['primary']['block_key']}.",
            harm="Each fact should be explained once; a second telling stalls the film.",
            fix="Keep the explanation in its first place and refer back in a few words.",
        ))  # fmt: skip
    for item in cover["repeated_chapter_openings"]:
        findings.append(Finding(
            code="chapter_reopens_story", category="architecture", severity="major",
            location=item["block_key"], related=[item["earlier"]], excerpt=item["sentence"],
            problem=f"Chapter {item['chapter']} opens by retelling how chapter "
            f"{item['earlier_chapter']} opened.",
            harm="The film restarts instead of moving on.",
            fix="Open the chapter on its own new development.",
        ))  # fmt: skip
    stalled = [s for s in design["sections"] if not s["advances"]]
    for section in stalled:
        findings.append(Finding(
            code="chapter_does_not_advance", category="architecture", severity="major",
            location=f"chapter:{section['chapter']}", chapter=section["chapter"],
            problem=f"Only {round(section['new_information_share'] * 100)}% of this chapter is "
            "new, and it introduces no new name, number or date.",
            harm="A chapter that adds nothing is a chapter viewers skip.",
            fix="Give it its own development, or merge what is new into its neighbour.",
        ))  # fmt: skip
    # ---- hook
    opening_text = rows[0]["text"] if rows else ""
    hook_points, hook_notes = hook_score(opening_text)
    concepts = opening_concepts(chapters)
    better = next((c for c in concepts if rows and c["block_key"] != rows[0]["key"] and c["score"] >= hook_points + 2), None)
    if hook_points < 8:
        findings.append(Finding(
            code="weak_hook", category="hook", severity="major" if hook_points < 6 else "minor",
            location=rows[0]["key"] if rows else "script",
            excerpt=_excerpt(" ".join(_sentences(opening_text)[:2])),
            problem="The opening is weak: " + " ".join(hook_notes),
            harm="Most viewers decide in the first fifteen seconds.",
            fix=(f"Open on the strongest true statement in the script, which is in "
                 f"{better['block_key']}: “{better['text']}”" if better else
                 "Open on the central conflict with a name, a number and what is at stake."),
        ))  # fmt: skip
    # ---- narration, ending, chronology, audit
    findings += _narration_findings(chapters)
    findings += _ending_findings(chapters, design)
    claims_text = " ".join(e["statement"] for e in record["claims"])
    findings += chronology(chapters, claims_text)
    findings += audit(chapters, record, integrity_report, author_supplied=author_supplied)
    for term in checks.loaded_terms(" ".join(r["text"] for r in rows), claims_text) if claims_text else []:
        findings.append(Finding(
            code="loaded_term", category="factual", severity="major", location="script",
            problem=str(term), harm="A charged word no source uses prejudges the case.",
            fix="Use the word the sources use.",
        ))  # fmt: skip
    if not time["within_range"]:
        short = time["narration_words"] < time["target_words"]
        findings.append(Finding(
            code="runtime_mismatch", category="architecture", severity="major", location="script",
            problem=f"{time['narration_words']} words is about {time['estimated_minutes']} minutes "
            f"at {time['words_per_minute']} words a minute; {time['requested_minutes']:g} were asked for "
            f"({time['acceptable_words'][0]}–{time['acceptable_words'][1]} words).",
            harm="The film will not run to the length requested.",
            fix="Add a real development; do not pad." if short else "Cut the weakest material; do not rush.",
        ))  # fmt: skip
    if time["fitted_to_evidence"]:
        findings.append(Finding(
            code="runtime_fitted_to_evidence", category="research", severity="minor",
            location="script", problem=time["note"],
            harm="The film is shorter than the length asked for.",
            fix="Research the dossier again to add material, or accept the shorter film.",
        ))  # fmt: skip
    # ---- research
    research_score = 10.0
    material = max(1, record["material"])
    if not record["total"]:
        research_score = 5.0 if author_supplied else 2.0
        findings.append(Finding(
            code="no_research_record", category="research",
            severity="major" if author_supplied else "critical", location="script",
            problem="No research claims are attached to this script.",
            harm="Nothing in it can be checked against a source.",
            fix="Attach the research dossier, or run research for this script.",
        ))  # fmt: skip
    else:
        sourced = record["material_with_source"] / material
        corroborated = record["material_corroborated"] / material
        research_score -= 5.0 * (1 - sourced)
        research_score -= 2.0 * (1 - min(1.0, corroborated / 0.5))
        if sourced < 1:
            findings.append(Finding(
                code="claims_without_source", category="research",
                severity="critical" if sourced < 0.8 else "major", location="script",
                problem=f"{material - record['material_with_source']} of {material} material "
                "claims have no source reference.",
                harm="A central statement cannot be traced to evidence.",
                fix="Attach a source to each, or drop the claim from the script.",
            ))  # fmt: skip
        if corroborated < 0.5:
            findings.append(Finding(
                code="thin_corroboration", category="research", severity="minor", location="script",
                problem=f"Only {record['material_corroborated']} of {material} material claims "
                "are confirmed by two independent sources.",
                harm="Single-source claims carry the film.",
                fix="Find a second independent source, or attribute those claims on screen.",
            ))  # fmt: skip
    # ---- scores
    scores: dict[str, float] = {
        "research": research_score - _deduct([f for f in findings if f.code not in {"claims_without_source", "thin_corroboration", "no_research_record", "runtime_fitted_to_evidence"}], "research"),
        "factual": 10 - _deduct(findings, "factual", major=1.5, critical=6.0),
        "hook": float(hook_points),
        "architecture": 10 - _deduct(findings, "architecture", minor=0.5, major=1.2, critical=4.0),
        "retention": 10 - _deduct(findings, "retention", minor=0.5, major=1.2)
        - 0.6 * len(stalled) - (1.0 if hook_points < 6 else 0.0),
        "narration": 10 - _deduct(findings, "narration", minor=0.4, major=1.5, critical=4.0),
        "chronology": 10 - _deduct(findings, "chronology", minor=1.0, major=3.0, cap_minor=3.0),
        "originality": 10 - _deduct(findings, "originality", minor=1.0, cap_minor=6.0)
        - (2.0 if GENERIC_OPENERS.search(opening_text) else 0.0),
        "visual": 10.0 * (sum(1 for s in shots if s["specific"]) / max(1, len(shots))),
        "ending": 10 - _deduct(findings, "ending", major=3.0, critical=7.0),
    }
    # A film that says the same thing twice is not well built, whatever else it does well.
    if any(f.code in REPETITION_CODES and f.severity != "minor" for f in findings):
        # Repetition is the failure this engine exists to stop: it holds a script
        # below the architecture and retention minimums until it is cut.
        scores["architecture"] = min(scores["architecture"], 5.0)
        scores["retention"] = min(scores["retention"], 5.0)
    if not rows:
        scores = dict.fromkeys(scores, 0.0)
    rule_scores = {k: int(max(0, min(10, round(v)))) for k, v in scores.items()}
    final = dict(rule_scores)
    explanations: dict[str, str] = {}
    if review is not None:
        for item in review.scores:
            # The editor may mark down, never up: a generous model cannot pass a script.
            final[item.category] = min(final[item.category], item.score)
            explanations[item.category] = item.explanation
        known = {r["key"] for r in rows}
        for item in review.findings:
            findings.append(Finding(
                code="editor_note", category=item.category, severity=item.severity,
                location=item.block_key if item.block_key in known else "script",
                problem=item.problem, harm=item.harm, fix=item.fix,
            ))  # fmt: skip
    total = round(sum(final[key] * weight / 10 for key, (_, weight, _) in CATEGORIES.items()))
    critical = [f for f in findings if f.severity == "critical"]
    below = [key for key, (_, _, minimum) in CATEGORIES.items() if minimum is not None and final[key] < minimum]
    approved = total >= PASS_TOTAL and not below and not critical
    reasons = []
    if total < PASS_TOTAL:
        reasons.append(f"Overall {total}/100 is below the {PASS_TOTAL} required.")
    reasons += [f"{CATEGORIES[key][0]} is {final[key]}/10; {CATEGORIES[key][2]} is required." for key in below]
    if critical:
        reasons.append(f"{len(critical)} critical issue(s) remain.")
    band = ("Excellent. Production-ready." if total >= 90 else "Strong. Minor corrections may remain."
            if total >= 80 else "Approved: good enough for production." if total >= PASS_TOTAL
            else "Weak. Significant restructuring required." if total >= 60
            else "Reject and reconsider the narrative approach.")  # fmt: skip
    by_category: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        by_category[finding.category].append(finding)
    return {
        "status": APPROVED if approved else NOT_APPROVED,
        "approved": approved,
        "total": total,
        "band": band,
        "reasons": reasons,
        "categories": [
            {
                "key": key, "name": name, "weight": weight, "score": final[key],
                "rule_score": rule_scores[key], "minimum": minimum,
                "passed": minimum is None or final[key] >= minimum,
                "explanation": explanations.get(key, ""),
                "weaknesses": [f.problem for f in by_category.get(key, [])][:6],
            }
            for key, (name, weight, minimum) in CATEGORIES.items()
        ],  # fmt: skip
        "critical_issues": [f.model_dump() for f in critical],
        "findings": [f.model_dump() for f in sorted(findings, key=lambda f: ("critical", "major", "minor").index(f.severity))][:150],
        "repetition": cover,
        "narrative": {
            **{k: design[k] for k in ("premise", "central_question", "viewer_promise", "approach")},
            "hook": {"score": hook_points, "notes": hook_notes, "opening": _excerpt(" ".join(_sentences(opening_text)[:3]), 320),
                     "other_openings_considered": concepts},
            "sections": design["sections"],
            "weak_sections": [s["chapter"] for s in stalled],
            "turning_points": design["turning_points"],
            "event_map": design["event_map"],
            "removable": design["removable"],
            "unresolved": design["unresolved"],
            "ending": [f.problem for f in by_category.get("ending", [])] or ["The ending answers the opening."],
        },  # fmt: skip
        "sources": {
            **{k: record[k] for k in ("counts", "total", "material", "material_with_source",
                                      "material_corroborated", "limitations")},
            "claims_lacking_evidence": [
                {"claim_id": e["claim_id"], "statement": e["statement"][:240],
                 "classification": e["classification"]}
                for e in record["claims"] if e["material"] and not e["sources"]
            ][:40],
            "unsupported_blocks": [
                {"block_key": f.location, "problem": f.problem, "excerpt": f.excerpt}
                for f in findings if f.code in {"unsupported_material_claim", "figure_not_in_research",
                                                "allegation_as_fact", "classification_upgraded",
                                                "guilt_by_association", "legal_overstatement"}
            ][:40],
        },  # fmt: skip
        "runtime": time,
        "visuals": shots,
        "checklist": checklist(findings, record, time, shots, hook_points, author_supplied),
        "reviewer": reviewer
        or {"method": "rules", "note": "No model was available for the independent read; "
            "the rule assessment stands on its own."},
        "editor_summary": review.summary if review else "",
    }  # fmt: skip


def checklist(findings: list[Finding], record: dict[str, Any], time: dict[str, Any],
              shots: list[dict[str, Any]], hook_points: int,
              author_supplied: bool = False) -> list[dict[str, Any]]:  # fmt: skip
    """Every item PASS, WARNING or FAIL, from the findings."""
    codes: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        codes[finding.code].append(finding)
    by_cat: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        by_cat[finding.category].append(finding)

    def status(*names: str, category: str = "") -> tuple[str, str]:
        hits = [f for name in names for f in codes.get(name, [])]
        hits += [f for f in by_cat.get(category, [])] if category else []
        if any(f.severity == "critical" for f in hits):
            return "FAIL", hits[0].problem
        if any(f.severity == "major" for f in hits):
            return ("FAIL" if len([f for f in hits if f.severity == "major"]) >= 2 else "WARNING"), hits[0].problem
        if hits:
            return "WARNING", hits[0].problem
        return "PASS", ""

    material = max(1, record["material"])
    items: list[tuple[str, str, tuple[str, str]]] = [
        ("Research", "Central claims are supported by credible sources",
         status("claims_without_source", "no_research_record")),
        ("Research", "Important facts are independently corroborated",
         status("thin_corroboration")),
        ("Research", "Current developments are verified", status("stale_ending")),
        ("Research", "Event dates and publication dates are distinguished",
         ("WARNING", f"{record['unknown_date_basis']} material source(s) have no date basis.")
         if record["unknown_date_basis"] else ("PASS", "")),
        ("Research", "Disputed positions are accurately attributed", status("classification_upgraded")),
        ("Research", "Source limitations are disclosed",
         ("WARNING", " ".join(record["limitations"])) if record["limitations"] else ("PASS", "")),
        ("Story", "The opening is compelling",
         ("PASS", "") if hook_points >= 8 else ("FAIL" if hook_points < 6 else "WARNING", f"Hook scores {hook_points}/10.")),
        ("Story", "The narrative progresses; each chapter has its own purpose",
         status("chapter_does_not_advance", "chapter_reopens_story")),
        ("Story", "Revelations arrive once, in the right place", status("fact_explained_twice", "restated_fact", "repeated_paragraph")),
        ("Story", "The ending delivers on the opening",
         status("incomplete_ending", "ending_ignores_opening", "thin_ending", "generic_ending")),
        ("Writing", "The narration sounds natural", status("record_formula", "overlong_sentence", "malformed_sentence")),
        ("Writing", "No repeated facts or ideas", status("restated_fact", "fact_explained_twice", "repeated_paragraph")),
        ("Writing", "No generic expressions or filler", status("generic_phrase", "repeated_sentence_opener", "artificial_cliffhangers")),
        ("Writing", "Nothing but narration is in the narration", status("metadata_in_narration")),
        ("Writing", "The runtime matches the requested duration", status("runtime_mismatch")),
        ("Factual integrity", "Allegations are distinguished from established facts",
         status("allegation_as_fact", "classification_upgraded")),
        ("Factual integrity", "Legal positions are correctly described", status("legal_overstatement")),
        ("Factual integrity", "Numbers and dates are verified",
         status("figure_not_in_research", "conflicting_ages", "conflicting_dates", "unsupported_material_claim")),
        ("Factual integrity", "Individuals are described fairly", status("guilt_by_association", "loaded_term", "invented_motive")),
        ("Factual integrity", "Chronology is consistent", status(category="chronology")),
        ("Production", "Each narration block has a useful visual",
         ("PASS", "") if all(s["specific"] for s in shots) else
         ("WARNING", f"{sum(1 for s in shots if not s['specific'])} block(s) have nothing specific to show.")),
        ("Production", "Archive needs and reconstructions are flagged",
         ("PASS", f"{sum(1 for s in shots if s['requires_archive'])} block(s) need archive; "
          f"{sum(1 for s in shots if s['may_need_reconstruction'])} may need a labelled reconstruction.")),
        ("Production", "The narration can be synchronised with picture and sound",
         status("overlong_sentence", "malformed_sentence", "metadata_in_narration")),
    ]  # fmt: skip
    del material
    return [{"group": group, "item": item, "status": state, "note": note}
            for group, item, (state, note) in items]  # fmt: skip


# --------------------------------------------------------------------------- stage: revise
def revise(chapters: list[dict[str, Any]], assessment: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Rule corrections that need no model: cut copied paragraphs and restated sentences,
    strip research metadata and stock lines, unglue sentences, drop record formulas past
    the first. Returns the new chapters and a list of what was done. Facts are never
    added or changed."""
    findings = assessment.get("findings") or []
    cut_blocks = {f["location"] for f in findings if f["code"] == "repeated_paragraph"}
    restate = {f["location"] for f in findings if f["code"] in {"restated_fact", "fact_explained_twice", "chapter_reopens_story"}}
    done: list[str] = []
    said = ""
    formulas = 0
    out: list[dict[str, Any]] = []
    for chapter in chapters:
        kept_blocks = []
        for block in chapter.get("blocks") or []:
            key = str(block.get("block_key"))
            text = str(block.get("text") or "")
            original = text
            if key in cut_blocks:
                done.append(f"{key}: cut a paragraph that copied an earlier one.")
                continue
            text = METADATA.sub(" ", text)
            text = re.sub(r"([a-z]{2}[.!?])([A-Z][a-z])", r"\1 \2", text)
            text = re.sub(r"\b(?!(?:had|that)\b)([a-z]{2,})\s+\1\b", r"\1", text)
            text = re.sub(r"\s+([,.;:!?])", r"\1", " ".join(text.split()))
            lines = _sentences(text)
            kept = []
            for sentence in lines:
                if GENERIC_OPENERS.search(sentence) or GENERIC_ENDINGS.search(sentence) or (CLIFFHANGER.search(sentence) and len(sentence.split()) <= 14):
                    continue
                if checks.record_formulas(sentence):
                    formulas += 1
                    if formulas > checks.RECORD_FORMULA_LIMIT:
                        stripped = checks.RECORD_FORMULA.sub("", sentence, count=1)
                        stripped = re.sub(r"^\s*(?:that|,)\s*", "", stripped).strip()
                        if len(stripped.split()) >= 4:
                            sentence = stripped[0].upper() + stripped[1:]
                kept.append(sentence)
            text = " ".join(kept)
            if key in restate and said:
                text = checks.drop_restatements(text, said, threshold=0.7)
            if not text.strip() or len(text.split()) < 4:
                done.append(f"{key}: cut; nothing in it was new.")
                said += " " + original
                continue
            if text != " ".join(original.split()):
                done.append(f"{key}: removed repeated, stock or non-narration text.")
            said += " " + text
            kept_blocks.append({**block, "text": text})
        if kept_blocks:
            out.append({**chapter, "blocks": kept_blocks})
        else:
            done.append(f"chapter {chapter.get('chapter_key')}: removed; it added nothing new.")
    return (out or chapters), done


def reviewer_payload(chapters: list[dict[str, Any]], record: dict[str, Any], design: dict[str, Any],
                     time: dict[str, Any]) -> dict[str, Any]:  # fmt: skip
    """Everything the independent editor is given: the whole script, the dossier with its
    fixed classifications, the requested duration and the premise."""
    return {
        "premise": design.get("premise"),
        "central_question": design.get("central_question"),
        "viewer_promise": design.get("viewer_promise"),
        "requested_minutes": time.get("requested_minutes"),
        "narration_words": time.get("narration_words"),
        "script": [
            {"chapter": c.get("chapter_key"),
             "blocks": [{"block_key": b.get("block_key"), "text": str(b.get("text") or "")[:4000],
                         "claim_ids": list(b.get("claim_ids") or [])[:10]}
                        for b in c.get("blocks") or []]}
            for c in chapters
        ],
        "research_dossier": [
            {k: e[k] for k in ("claim_id", "statement", "classification", "source", "source_url",
                               "independently_corroborated", "disputed", "date_basis")}
            for e in (record.get("claims") or [])[:120]
        ],
    }  # fmt: skip


def summary_line(assessment: dict[str, Any]) -> str:
    if assessment.get("approved"):
        return f"Editorial approval: {assessment['total']}/100. {assessment['band']}"
    return f"{NOT_APPROVED}: {assessment['total']}/100. " + " ".join(assessment.get("reasons") or [])


# --------------------------------------------------------------------------- the loop
def _hard_keys(text: str) -> set[str]:
    return {k for s in _sentences(text) for k in fact_keys(s)}


def safe_rewrite(original: str, rewritten: str, research: str) -> bool:
    """A model rewrite is kept only when it brings in no number, date or name that the
    block or the dossier did not already hold, and no metadata."""
    rewritten = " ".join(str(rewritten).split())
    if len(rewritten.split()) < 4 or METADATA.search(rewritten):
        return False
    allowed_text = f"{original} {research}"
    if _digits(rewritten) - _digits(allowed_text):
        return False
    known = allowed_text.lower()
    return all(name.lower() in known for name in _names(rewritten))


def _apply(chapters: list[dict[str, Any]], texts: dict[str, str]) -> list[dict[str, Any]]:
    return [
        {**c, "blocks": [{**b, "text": texts.get(str(b.get("block_key")), b.get("text"))}
                         for b in c.get("blocks") or []]}
        for c in chapters
    ]  # fmt: skip


def _live_report(report: dict[str, Any] | None, chapters: list[dict[str, Any]],
                 changed: set[str]) -> dict[str, Any]:  # fmt: skip
    """The integrity report as it still applies: a finding about a block that was cut or
    rewritten is dropped, because the block it described is gone. The rewritten block is
    audited again by this engine and by the independent editor."""
    report = dict(report or {})
    alive = {r["key"] for r in _blocks(chapters)} - changed
    report["issues"] = [
        i for i in report.get("issues") or []
        if not i.get("block_key") or str(i.get("block_key")) in alive
    ]  # fmt: skip
    return report


async def review_and_revise(
    chapters: list[dict[str, Any]],
    *,
    claims: list[dict[str, Any]] | None = None,
    architecture: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    integrity_report: dict[str, Any] | None = None,
    ask: Any = None,
    max_cycles: int = MAX_REVISION_CYCLES,
) -> dict[str, Any]:
    """Assess, correct, assess again. Three cycles at most; a script that still fails is
    returned NOT APPROVED with what remains.

    ``ask(schema, purpose, instructions, payload)`` is an awaitable that returns a
    validated model answer or None. Without it the rules do all the work. An uploaded
    script is its author's: it is assessed and reported on, never rewritten."""
    config = dict(config or {})
    claims = list(claims or [])
    author_supplied = config.get("script_source") == "upload"
    record = dossier(claims)
    research = " ".join(f"{e['statement']} {e['passage']}" for e in record["claims"])
    reviewer_info: dict[str, Any] = {
        "method": "rules",
        "note": "No model was available for the independent read; the rule assessment "
        "stands on its own.",
    }

    async def independent(current: list[dict[str, Any]]) -> IndependentReview | None:
        nonlocal reviewer_info
        if ask is None:
            return None
        design = story_design(current, architecture, record)
        answer = await ask(
            IndependentReview, "script_independent_editor", INDEPENDENT_EDITOR,
            reviewer_payload(current, record, design, runtime(current, config)),
        )  # fmt: skip
        if isinstance(answer, IndependentReview):
            reviewer_info = {
                "method": "independent_model",
                "verdict": answer.verdict,
                "weakest_section": answer.weakest_section,
                "note": "A separate model call with its own editor prompt; it shares "
                "nothing with the writer. It can lower a score, never raise one.",
            }
            return answer
        reviewer_info = {
            "method": "rules",
            "note": "The independent editor did not return a usable answer; the rule "
            "assessment stands on its own.",
        }
        return None

    def judge(current: list[dict[str, Any]], report: dict[str, Any] | None,
              review: IndependentReview | None) -> dict[str, Any]:  # fmt: skip
        return assess(current, claims=claims, architecture=architecture, config=config,
                      integrity_report=report, review=review, reviewer=reviewer_info)  # fmt: skip

    report = dict(integrity_report or {})
    review = await independent(chapters)
    assessment = judge(chapters, report, review)
    first_total = assessment["total"]
    history: list[dict[str, Any]] = []
    cycles = 0
    changed_ever: set[str] = set()
    while not assessment["approved"] and cycles < max_cycles and not author_supplied:
        cycles += 1
        revised, corrections = revise(chapters, assessment)
        before = {r["key"]: r["text"] for r in _blocks(chapters)}
        if ask is not None:
            flagged: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for finding in assessment["findings"]:
                if finding["severity"] in {"major", "critical"} and finding["location"] in before:
                    flagged[finding["location"]].append(finding)
            current = {r["key"]: r for r in _blocks(revised)}
            targets = [key for key in flagged if key in current][:12]
            if targets:
                primaries = [
                    {"fact": item["fact"], "explained_in": item["primary"]["block_key"]}
                    for item in assessment["repetition"]["repeated_facts"][:30]
                ]
                draft = await ask(
                    RevisionDraft, "script_editorial_revision", REVISER,
                    {
                        "blocks": [
                            {"block_key": key, "text": current[key]["text"],
                             "problems": [{"problem": f["problem"], "fix": f["fix"]}
                                          for f in flagged[key][:6]]}
                            for key in targets
                        ],
                        "already_explained_elsewhere": primaries,
                        "premise": (architecture or {}).get("premise"),
                        "central_question": (architecture or {}).get("central_question"),
                        "dossier": [
                            {k: e[k] for k in ("claim_id", "statement", "classification")}
                            for e in record["claims"][:120]
                        ],
                    },
                )  # fmt: skip
                if isinstance(draft, RevisionDraft):
                    accepted: dict[str, str] = {}
                    for item in draft.blocks:
                        if item.block_key not in targets:
                            continue
                        if safe_rewrite(current[item.block_key]["text"], item.text, research):
                            accepted[item.block_key] = " ".join(item.text.split())
                            corrections.append(f"{item.block_key}: rewritten to the editor's note.")
                        else:
                            corrections.append(
                                f"{item.block_key}: a rewrite was refused because it brought in "
                                "a name or number the research does not hold."
                            )
                    revised = _apply(revised, accepted)
        after = {r["key"]: r["text"] for r in _blocks(revised)}
        if after == before:
            history.append({
                "cycle": cycles, "previous_score": assessment["total"],
                "new_score": assessment["total"],
                "corrections": corrections or ["Nothing more could be corrected automatically."],
                "remaining": assessment["reasons"],
            })  # fmt: skip
            break
        changed_ever |= {key for key in before if after.get(key) != before[key]}
        report = _live_report(integrity_report, revised, changed_ever)
        review = await independent(revised)
        new_assessment = judge(revised, report, review)
        history.append({
            "cycle": cycles, "previous_score": assessment["total"],
            "new_score": new_assessment["total"], "corrections": corrections[:60],
            "remaining": new_assessment["reasons"]
            + [f["problem"] for f in new_assessment["critical_issues"][:8]],
        })  # fmt: skip
        chapters, assessment = revised, new_assessment
    assessment["revision_cycles"] = cycles
    assessment["max_revision_cycles"] = max_cycles
    assessment["first_score"] = first_total
    assessment["history"] = history
    assessment["rewritten"] = not author_supplied and bool(changed_ever)
    if author_supplied and not assessment["approved"]:
        assessment["reasons"].append(
            "This is an uploaded script, so it was assessed and not rewritten. Correct the "
            "listed blocks and save a new version."
        )
    elif not assessment["approved"] and cycles >= max_cycles:
        assessment["reasons"].append(
            f"It still fails after {max_cycles} automatic revision cycles."
        )
    assessment["summary"] = summary_line(assessment)
    return {"chapters": chapters, "assessment": assessment, "changed_blocks": sorted(changed_ever)}
