# ruff: noqa: SIM905
"""Who and what a film is about: the anchors every picture search starts from.

The review film searched for "Boy Wasn't Missed" and "On May" because queries were cut
from the title's first words and from any two capitalised words in a sentence. Here the
subject is worked out once for the whole film: the people it names again and again, the
places it happens in, and the years it covers. A picture is "about the subject" only
when its own source record names one of those anchors.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

# Capitalised words that open a sentence or a date, never a name.
NOT_NAMES = frozenset(
    """
    a about after again all also although an and another any as at because before behind
    between both but by despite during each either even every exactly finally first for from
    he her here his how however if in inside instead into it its just later many meanwhile
    more most much neither never no nobody none not nothing now of on once one only or other
    our over perhaps second she since so some soon still such than that the their then there
    these they third this those though through thus to today together two under until what
    when where whether which while who why with within without yet you zero
    january february march april may june july august september october november december
    monday tuesday wednesday thursday friday saturday sunday
    mr mrs ms dr sir
    """.split()
)
_MONTHS = (
    "january february march april may june july august september october november december"
).split()
_NAME = re.compile(
    r"\b([A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)?(?:\s(?:de|van|von|al|bin|ibn|del|la))?"
    r"(?:\s[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)?){1,2})\b"
)
_PLACE = re.compile(
    r"\b(?:in|at|from|near|outside|across|to|of)\s+"
    r"([A-Z][a-zA-Z]+(?:\s[A-Z][a-zA-Z]+)?(?:,\s[A-Z][a-zA-Z]+)?)"
)
_YEAR = re.compile(r"\b(1[0-9]{3}|20[0-4][0-9])\b")
_ORG_WORDS = re.compile(
    r"\b(Department|Agency|Bureau|Office|Court|Police|Sheriff|Company|Corporation|Bank|"
    r"University|Ministry|Committee|Commission|Council|Services|Institute|Authority|Army|"
    r"Navy|Force|Party|Union|Association|Foundation|Hospital|School|Church|Group)\b"
)
_BODY = re.compile(
    r"\b((?:[A-Z][a-z]+\s){1,3}(?:Department|Agency|Bureau|Office|Company|Corporation|"
    r"Commission|Committee|Council|Authority|Ministry|Institute|Association|Foundation)"
    r"(?:\sof(?:\s[A-Z][a-z]+){1,3})?)"
)
# A named thing that is a place: "St. Francis Dam", "San Francisquito Canyon".
_THING = re.compile(
    r"\b((?:St\.\s)?[A-Z][a-z]+(?:\s[A-Z][a-z]+){0,2}\s"
    r"(?:Dam|Canyon|Bridge|River|Valley|Mine|Prison|Tunnel|Reservoir|Harbor|Harbour|Canal|"
    r"Mill|Factory|Plant|Station|Airport|Island|Mountain|Lake|Creek|Fort|Camp|Tower|Hotel))\b"
)
_STREET = re.compile(r"\b(Street|Avenue|Road|Lane|Drive|Boulevard|Highway|Square)\b")
_STOP = frozenset(
    """
    about after also among been being both could does down each even ever every from have
    into just like made make many more most much must never only other over said same some
    such than that their them then there these they this those through under until very
    were what when where which while will with within without would your film story video
    documentary really what's wasn't didn't doesn't don't
    """.split()
)


# Family words before a first name: a form of address, not part of the name.
_KIN = frozenset(
    "uncle aunt auntie cousin brother sister grandpa grandma papa mama".split()
)
# First names that are also ordinary words: not trusted where a sentence starts.
_ALSO_WORDS = frozenset(
    "will mark may grace hope faith bill rose art chase drew grant frank rich miles pat "
    "joy sue dawn guy jack rob".split()
)


def full_names(sentence: str, subject: dict[str, Any] | None) -> list[str]:
    """The film's people a sentence mentions, by their full names.

    "Idris" and "Uncle Denzel" are Idris Elba and Denzel Washington when the film names
    them so. A part shared by two people of the film ("Herrman") points to neither.
    """
    people = [str(p) for p in (subject or {}).get("people") or [] if len(str(p).split()) >= 2]
    owners: dict[str, set[str]] = {}
    for person in people:
        for part in person.split():
            owners.setdefault(part.casefold(), set()).add(person)
    found: list[tuple[int, str]] = []
    for word in re.finditer(r"\b[A-Z][A-Za-z-]{2,}", sentence or ""):
        part = word.group(0).casefold()
        whole = [p for p in owners.get(part, ()) if p.casefold() in (sentence or "").casefold()]
        who = whole or list(owners.get(part, ()))
        if len(who) != 1:
            continue
        opens = not sentence[: word.start()].strip(" \"'\u201c\u2018") or bool(
            re.search(r"[.!?]\W*$", sentence[: word.start()])
        )
        if opens and not whole and (part in _ALSO_WORDS or part in NOT_NAMES):
            continue
        if who[0] not in [name for _, name in found]:
            found.append((word.start(), who[0]))
    return [name for _, name in found]


def clean_names(text: str) -> list[str]:
    """Proper names in a sentence: two or three capitalised words, none a function word.

    "On May 15th" is a date and "But These" opens a sentence; neither is a person.
    """
    out: list[str] = []
    for raw in _NAME.findall(text or ""):
        words = raw.split()
        while words and words[0].casefold() in NOT_NAMES:
            words = words[1:]
        while words and words[-1].casefold() in NOT_NAMES:
            words = words[:-1]
        if len(words) == 2 and words[0].casefold() in _KIN:
            continue  # "Uncle Denzel" is a nickname; no source record is filed under it
        if len(words) < 2:
            continue
        name = " ".join(words)
        if name not in out:
            out.append(name)
    return out


def clean_places(text: str) -> list[str]:
    out: list[str] = []
    for raw in _PLACE.findall(text or ""):
        first = raw.split()[0].strip(",").casefold()
        if first in NOT_NAMES or first in _MONTHS:
            continue
        place = raw.strip(" ,")
        if place not in out:
            out.append(place)
    return out


def _kind(name: str) -> str:
    if _ORG_WORDS.search(name):
        return "organisation"
    if _STREET.search(name):
        return "place"
    return "person"


def _topic_words(text: str, limit: int = 6) -> list[str]:
    words = [
        w.casefold()
        for w in re.findall(r"[A-Za-z][A-Za-z'\-]{3,}", text or "")
        if w.casefold() not in _STOP and w.casefold() not in NOT_NAMES
    ]
    return [w for w, _ in Counter(words).most_common(limit)]


def film_subject(
    title: str,
    sentences: list[str],
    brief: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The anchors of a film. ``brief`` is the script studio's brief when there is one.

    Every field says where it came from, so the studio can show why a search was made.
    """
    brief = brief or {}
    text = " ".join(sentences)
    counts: Counter[str] = Counter()
    for sentence in sentences:
        for name in clean_names(sentence):
            counts[name] += 1
    # A title name counts only when the script says it too ("Wasn't Missed" is no one).
    spoken = text.casefold()
    title_names: list[str] = []
    for found in clean_names(re.sub(r"['\u2019]s\b", ",", title)):
        # "Adam Herrman Disappearance" → "Adam Herrman": the longest part the script says.
        words = found.split()
        while len(words) >= 2 and " ".join(words).casefold() not in spoken:
            words = words[:-1]
        if len(words) >= 2 and " ".join(words) not in title_names:
            title_names.append(" ".join(words))
    people: list[str] = []
    organisations: list[str] = []
    basis: dict[str, str] = {}
    for name in [str(n) for n in brief.get("key_figures") or [] if str(n).strip()]:
        if name not in people:
            people.append(name.strip())
            basis[name.strip()] = "script brief"
    for name in [str(n) for n in brief.get("institutions") or [] if str(n).strip()]:
        if name not in organisations:
            organisations.append(name.strip())
            basis[name.strip()] = "script brief"
    for name in title_names:
        target = people if _kind(name) == "person" else organisations
        if _kind(name) != "place" and name not in target:
            target.append(name)
            basis[name] = "title"
    # A name said once may be a passer-by; one the script returns to is who it is about.
    # "William Mulholland" once and "Mulholland" again is the same man, said twice.
    things = {t.casefold() for t in _THING.findall(f"{title}. {text}")}
    for name in list(counts):
        if _kind(name) != "person":
            continue
        surname = name.split()[-1]
        alone = len(re.findall(rf"\b{re.escape(surname)}\b", text)) - len(
            re.findall(rf"\b{re.escape(name)}\b", text)
        )
        if alone > 0 and sum(1 for n in counts if n.split()[-1] == surname) == 1:
            counts[name] += alone
    # A body with "Bureau" or "Company" in its name is specific enough said once.
    repeated = [
        n for n, c in counts.most_common() if c >= 2 or _kind(n) == "organisation"
    ]
    for raw in _BODY.findall(text):
        body = re.sub(r"^(?:The|A|An)\s", "", raw)
        if body not in organisations and len(organisations) < 6:
            organisations.append(body)
            basis[body] = "named body in the script"
    for name in repeated:
        if any(name in body for body in organisations):
            continue
        kind = _kind(name)
        if kind == "place" or any(name.casefold() in t for t in things):
            continue
        target = people if kind == "person" else organisations
        if name not in target and len(target) < 6:
            target.append(name)
            basis[name] = f"named {counts[name]} times in the script"
    # A surname shared with a listed person is the same family, kept once.
    from app.visual import origins

    places: list[str] = []
    for place in origins.find_places(f"{title}. {text}", limit=6):
        if place["name"] not in places:
            places.append(place["name"])
            basis[place["name"]] = "place on the atlas named in the script"
    for thing in _THING.findall(f"{title}. {text}"):
        thing = re.sub(r"^(?:The|A|An|That|This)\s", "", thing)
        if " " not in thing:
            continue
        if thing not in places and len(places) < 6:
            places.append(thing)
            basis[thing] = "named place in the script"
    place_counts: Counter[str] = Counter()
    for sentence in [title, *sentences]:
        for place in clean_places(sentence):
            place_counts[place] += 1
    for place, count in place_counts.most_common(8):
        known = {p.casefold() for p in places}
        named = {n.casefold() for n in people + organisations}
        if place.casefold() in known or place.casefold() in named:
            continue
        if any(place.casefold() in n for n in named):
            continue
        if count >= 2 or "," in place:
            places.append(place)
            basis[place] = f"named {count} time(s) in the script"
    regions = [p.split(",")[-1].strip() for p in places if "," in p]
    years = sorted({int(y) for y in _YEAR.findall(f"{title} {text}")})
    era = [years[0], years[-1]] if years else None
    topic = _topic_words(f"{title} {title} {text}")
    return {
        "people": people[:6],
        "organisations": organisations[:6],
        "places": places[:6],
        "regions": list(dict.fromkeys(regions))[:3],
        "years": years[:12],
        "era": era,
        "modern": bool(era and era[1] >= 1950),
        "topic": topic,
        "basis": basis,
    }


def anchors(subject: dict[str, Any] | None) -> list[str]:
    """The names a source record must contain to count as being about the film."""
    subject = subject or {}
    return [
        str(a)
        for a in [
            *(subject.get("people") or []),
            *(subject.get("organisations") or []),
            *(subject.get("places") or []),
        ]
        if str(a).strip()
    ]


def anchor_match(subject: dict[str, Any] | None, record: str) -> tuple[float, str]:
    """1.0 and the anchor when the record names a person, organisation or place of the film.

    A person needs the full name (surname and first name) or the surname together with a
    place of the film; a place needs every word of its name.
    """
    subject = subject or {}
    words = set(re.findall(r"[a-z0-9]+", (record or "").casefold()))
    if not words:
        return 0.0, ""
    places = [str(p) for p in subject.get("places") or []]
    place_hit = ""
    for place in places:
        parts = [w for w in re.findall(r"[a-z0-9]+", place.casefold()) if len(w) > 2]
        if parts and all(p in words for p in parts):
            place_hit = place
            break
    for name in [*(subject.get("people") or []), *(subject.get("organisations") or [])]:
        parts = [w for w in re.findall(r"[a-z0-9]+", str(name).casefold()) if len(w) > 2]
        if not parts:
            continue
        if all(p in words for p in parts):
            return 1.0, str(name)
        if place_hit and len(parts[-1]) > 4 and parts[-1] in words:
            return 1.0, f"{name} ({place_hit})"
    if place_hit:
        return 1.0, place_hit
    for region in subject.get("regions") or []:
        parts = [w for w in re.findall(r"[a-z0-9]+", str(region).casefold()) if len(w) > 2]
        if parts and all(p in words for p in parts):
            # The wider region alone is context, not the subject: half weight.
            return 0.5, str(region)
    return 0.0, ""


def queries_for(
    sentence: str,
    subject: dict[str, Any] | None,
    *,
    keywords: str = "",
    limit: int = 6,
) -> list[str]:
    """Search phrases for one sentence, most specific first.

    Names the sentence itself says come first, then the film's own people and places, and
    only then the sentence's content words tied to an anchor. A bare phrase such as
    "payments continue" is never searched alone: it would match any payments anywhere.
    """
    subject = subject or {}
    people = [str(p) for p in subject.get("people") or []]
    orgs = [str(p) for p in subject.get("organisations") or []]
    places = [str(p) for p in subject.get("places") or []]
    said_names = full_names(sentence, subject)
    said_names += [n for n in clean_names(sentence) if n not in said_names]
    said_places = clean_places(sentence)
    years = _YEAR.findall(sentence)
    era = subject.get("era") or []
    year = years[0] if years else (str(era[0]) if era else "")
    place = (said_places or places or [""])[0]
    lead = (people or orgs or [""])[0]
    out: list[str] = []

    def add(*parts: str) -> None:
        query = " ".join(" ".join(p for p in parts if p).replace(",", " ").split())
        if len(query) > 3 and query.casefold() not in (q.casefold() for q in out):
            out.append(query)

    # A named thing is the most specific search there is: "St. Francis Dam" finds the dam,
    # "California 1928" finds a football team.
    basis = subject.get("basis") or {}
    things = [p for p in places if basis.get(p) == "named place in the script"]
    for thing in things:
        if thing.casefold() in sentence.casefold():
            add(thing)
            add(thing, year)
    known = {n.casefold() for n in people + orgs}
    for name in said_names[:2]:
        if name.casefold() in known or _kind(name) != "person":
            add(name, place if name.casefold() not in place.casefold() else "")
            add(name)
    for found in said_places[:1]:
        add(found, year)
    for thing in things[:1]:
        add(thing)
    if lead:
        add(lead, place)
        add(lead)
    if place:
        add(place, year)
        if keywords:
            add(place, " ".join(keywords.split()[:2]))
    for org in orgs[:1]:
        add(org)
    for region in (subject.get("regions") or [])[:1]:
        add(region, " ".join(keywords.split()[:2]) or year)
    if not out and keywords:
        add(keywords)
    return out[:limit]
