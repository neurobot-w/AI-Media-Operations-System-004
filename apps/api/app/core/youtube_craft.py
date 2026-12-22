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
    "moral at the end of every section, an example instead of a definition. Every "
    "word of narration is spoken aloud: never write a note to the editor, a stage "
    "direction, 'on screen', or an instruction such as 'detail the' or 'show the' in "
    "it, and never announce what 'this film will' do. Never invent a number, a quote, "
    "a source, a name, a street, a date or an amount: a person, organisation, place, "
    "date or figure may appear only if it is in the supplied claims. Do not put "
    "'about' in front of a figure unless the claim says it is approximate. Vary how "
    "sentences open: at most one sentence in three may open with a date, and never "
    "repeat one sentence pattern (date, then figure, then 'but', then 'so') beat after "
    "beat. Avoid machine phrasing such as "
    "'in this video', 'let's dive in', 'delve', 'tapestry' or 'testament to'. "
    "Hook formulas to choose from: " + "; ".join(HOOK_FORMULAS) + "."
)

# The house voice. The film's structure (hook, arc, ending) is chosen per film from its
# genre by app.storytelling.story_shape, so scripts on different subjects do not share
# one template or catchphrase. SIGNATURE_LINE is kept only so old drafts can be cleaned.
SIGNATURE_LINE = "Let's open the case."
HOUSE_STYLE = (
    "House voice: calm and clear at about 145 words a minute. Never reuse a stock line or "
    "catchphrase from another film, and never read the title aloud. "
    "Narrate dated events in the PRESENT tense ('On August 18th, 2008, "
    "someone registers a domain.'). Short declarative sentences. Repeat a key word across "
    "two or three sentences for rhythm. Give every stake as a concrete number with its "
    "unit. Read primary-source quotes word for word, inside quotation marks, and say who "
    "said it and when; never paraphrase inside quotation marks and never invent a quote. "
    "Explain each mechanism in one plain sentence before using its name. For each "
    "explanation or suspect give the evidence for it, then the evidence against it. Write "
    "so the screen can show it: a date, a number, a name, a place, a quote or a document "
    "in every beat, and describe what can be seen, because the edit cuts real pictures "
    "and footage to the words."
)
# Lessons from an outside editorial review of one of our scripts (Alexee Trevizo, scored
# 3.5/10: strong research, weak storytelling). Checked by rule in
# app.storytelling.editorial_checks as well as asked for here.
EDITORIAL_STANDARD = (
    "Editorial standard: every paragraph must add a new fact, change what the viewer "
    "understands, open a conflict or resolve a question; otherwise cut it. Say each fact "
    "once (an autopsy, an arrest, a ruling is explained one time, then only referred to "
    "when it adds something new), and never open a chapter by recapping the last one. "
    "Organise the whole film around one central question that gives it a destination. "
    "If the most extraordinary fact is the latest development (a ruling, a twist), open on "
    "it in the first ten seconds, then rewind and tell the rest forward in time, so the "
    "viewer always knows when they are. A question to the viewer must hold a conflict "
    "('Why would a court throw out what she said?'), never just ask for the next fact "
    "('What did the court decide?'); at most one per chapter. Tell the story in a human "
    "voice: cause and effect, contrast, the telling detail. Do not read the database "
    "aloud: 'court records show', 'official documents reveal', 'the record sets the "
    "timeline' may appear once in the whole film at most; attribute in passing ('her "
    "lawyers argued', 'the court ruled'). Attribute every allegation, ruling and disputed "
    "claim to who makes it, and give competing accounts as competing accounts, never as "
    "settled while a case is open. Use neutral, sourced words: 'statements' not "
    "'confessions', 'accused' not 'killer', unless a source itself uses the word. Get "
    "dates, counts and charges exactly as the sources give them, keep separate events "
    "separate (a ruling and a later motion are two events), and give a person's age at "
    "the event apart from their age now. No sensory or physical detail a source does not "
    "give (no 'heavier-than-usual bag'). Leave out a date or event that needs a long "
    "explanation the film cannot spare. End by answering the central question as far as "
    "the evidence allows and naming what is still open."
)
SCRIPT_RULES = SCRIPT_RULES + " " + HOUSE_STYLE + " " + EDITORIAL_STANDARD

# What each part of the script has to do, by its position in the running order.
CHAPTER_ROLES = {
    "opening": (
        "OPENING CHAPTER. Line one is the hook: the single most surprising documented fact "
        "or the decisive moment, stated concretely, with no warm-up. Line two raises the "
        "stakes: who it affects and what is lost or gained. Line three opens the question "
        "the whole video answers. Then one sentence of promise: what the viewer will "
        "understand by the end. Only after that give the minimum context needed, and end "
        "the chapter on a turn ('but', 'until', 'except') that pulls into the next one. "
        "There is no fixed running order: follow the story shape chosen for THIS film (its "
        "hook, arc and ending are given with the brief) and let the material decide how it "
        "opens. A sourced quote, a dated moment, a number, a place or a contradiction can "
        "each open a film; use the one this story is strongest in, and do not open the "
        "way a previous film opened. Plant one concrete image or object in the opening "
        "(a room, a document, a machine, a map line) that the film can return to."
    ),
    "middle": (
        "BODY CHAPTER. Open by answering or sharpening the question the previous chapter "
        "left open, in one line. Build in escalating beats: claim, the evidence for it on "
        "screen, what it changes. Every beat must raise the stakes or reverse an "
        "expectation; cut any beat that only adds detail. Use one concrete example, name, "
        "date or figure per beat. Put a pattern interrupt mid-chapter: a short direct "
        "question to the viewer, a contrast, or a one-line reversal. End on a new open "
        "question, not a summary. Order the scenes the way the story shape asks (forward in "
        "time, backwards from the outcome, or side by side for a comparison); say the date "
        "when the date matters, and do not open every scene with one. Return once to the "
        "image planted in the opening, changed by what the viewer now knows."
    ),
    "closing": (
        "CLOSING CHAPTER. Pay off the opening hook explicitly: return to its fact or moment "
        "and say what the evidence now shows. State the answer to the central question in "
        "plain words, including what remains uncertain. Give the one idea the viewer should "
        "carry away, tied to their own life or the present day. Finish with a single short "
        "ask that follows from the story (what to watch or consider next). No 'in "
        "conclusion', no moral, no thanks-for-watching. Name what is established and what "
        "is still open, once each, without a stock phrase. Call back to the opening image "
        "and to the two or three key facts of the film in one line each, so the ending is "
        "built from what the viewer has already seen."
    ),
}

# The edit draws what the sentence gives it. A sentence shaped like one of these becomes
# a moving graphic of its own; a film written only in flat statements becomes text cards.
WRITE_FOR_PICTURES = (
    "Write for pictures. In every chapter give the edit at least three sentences it can "
    "draw, each short and complete on its own: a comparison of two amounts of the same "
    "kind in one sentence ('$400 billion to America and $30 billion to Europe'); a count "
    "of things ('9 of the 27 members'); a list of three to five named things ('steel, "
    "aluminium and cars'); a correction ('This was not a trade dispute. It was a "
    "divorce.'); a span between two years; a named place; a dated document; a word-for-"
    "word quote. Name the person, place or object in the sentence that is about it, "
    "never only 'he', 'it' or 'there', so the right picture can be found. Vary which of "
    "these you use from chapter to chapter, and never use the same device twice in a row."
)
SCRIPT_RULES = SCRIPT_RULES + " " + WRITE_FOR_PICTURES

SPOKEN_STYLE = (
    "Write for the ear. Second person where natural. Vary rhythm: two or three short "
    "sentences, then one longer one. Use contractions. Prefer active verbs and concrete "
    "nouns. Introduce every figure with what it means ('about one in five', then the "
    "number). Each narration block is one beat of 2 to 5 sentences. Use the full word "
    "allocation: a chapter that is much shorter than its allocation is unfinished."
)


def chapter_role(index: int, total: int) -> str:
    """Structural instructions for the chapter at ``index`` of ``total``."""
    if total <= 1:
        return CHAPTER_ROLES["opening"] + " " + CHAPTER_ROLES["closing"]
    if index <= 0:
        return CHAPTER_ROLES["opening"]
    if index >= total - 1:
        return CHAPTER_ROLES["closing"]
    return CHAPTER_ROLES["middle"]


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
    from app.storytelling import editorial_checks as ed

    formulas = ed.record_formulas(text)
    if len(formulas) > ed.RECORD_FORMULA_LIMIT:
        notes.append(f"reads the record aloud {len(formulas)} times ('{formulas[0]}')")
    flat = ed.weak_questions(text)
    if flat:
        notes.append(f"question without a conflict: '{flat[0][:80]}'")
    long_sentences = [
        sentence for sentence in re.split(r"(?<=[.!?])\s+", text) if len(sentence.split()) > 25
    ]
    if long_sentences:
        notes.append(f"{len(long_sentences)} sentence(s) over 25 words")
    if " and then " in lowered:
        notes.append("beats linked with 'and then'; use 'but' or 'so'")
    return notes


# ------------------------------------------------ descriptions and Shorts captions
# From the same repositories as the title rules: yt-seo (description, tags, query
# test), yt-chapters (YouTube's chapter rules) and yt-shorts (a Short must survive
# without the video around it). Rewritten, not copied.

DESCRIPTION_RULES = (
    "Description rules: the first two lines are the only ones anyone reads (they show "
    "above '...more' and are the search snippet), so they say what the video gives the "
    "viewer in the words they would type, and they contain the named subject from the "
    "title. Then chapters, then the long version: what is covered, who it is for, what "
    "it assumes, and the sources. Tags only disambiguate (names, spellings, "
    "abbreviations), fifteen at most. Never invent a number, a result or a source."
)
CHAPTER_RULES = (
    "Chapter rules YouTube enforces: the first entry is 0:00, there are at least three, "
    "each lasts at least 10 seconds; each title is the promise of its section in three "
    "to five words, not topic words."
)
SHORTS_CAPTION_RULES = (
    "Shorts caption rules: the first line is new and stands on its own (no 'he', 'this' "
    "or 'it' that needs the long video), names the subject, and sets up a turn; the "
    "on-screen text for the first two seconds uses different words from the spoken line; "
    "the last line loops back to the first."
)
MAX_TAGS = 15
_DANGLING_START = re.compile(r"^(he|she|it|they|this|that|these|those|then|but|and|so)\b", re.I)


def search_queries(title: str, names: list[str], limit: int = 3) -> list[str]:
    """The searches the video should win (yt-seo's query test), from the title and names."""
    subject = clean_subject(title).lower()
    queries = [subject]
    for name in names:
        lowered = name.lower()
        if lowered not in subject:
            queries.append(f"{subject} {lowered}".strip())
    queries.append(f"{subject} explained")
    return list(dict.fromkeys(q for q in queries if q))[:limit]


def query_words(queries: list[str]) -> set[str]:
    return {w for q in queries for w in _words(q) if w not in STOP_WORDS and w != "explained"}


def lint_description(description: str, queries: list[str]) -> list[str]:
    """Issues against the description rules (empty list means it passes)."""
    issues: list[str] = []
    top = " ".join(description.strip().splitlines()[:2]).lower()
    missing = sorted(w for w in query_words(queries) if w not in top)
    if missing:
        issues.append("first two lines miss search words: " + ", ".join(missing))
    lowered = description.lower()
    issues += [f"machine phrasing: '{p}'" for p in AI_TELLS if p in lowered]
    if len(description) > 5000:
        issues.append("over YouTube's 5000-character limit")
    return issues


def valid_chapters(marks: list[tuple[float, str]], duration: float) -> list[tuple[float, str]]:
    """Chapters YouTube will render, or [] when the list cannot be made valid."""
    if not marks:
        return []
    ordered = sorted(marks, key=lambda m: m[0])
    ordered[0] = (0.0, ordered[0][1])
    kept: list[tuple[float, str]] = []
    for start, name in ordered:
        if kept and start - kept[-1][0] < 10:
            continue
        kept.append((start, name))
    if kept and duration and duration - kept[-1][0] < 10:
        kept.pop()
    return kept if len(kept) >= 3 else []


def lint_short_caption(line: str, on_screen: str) -> list[str]:
    issues: list[str] = []
    if _DANGLING_START.match(line.strip()):
        issues.append("opens on a word that needs the long video for context")
    if on_screen and set(_words(on_screen)) <= set(_words(line)):
        issues.append("on-screen text repeats the spoken words")
    if len(line) > 150:
        issues.append("over 150 characters")
    return issues
