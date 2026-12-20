"""Turn an approved script into the ordered sentences a production is cut from."""

from __future__ import annotations

import re
from typing import Any

from app.core.spoken_text import spoken_text
from app.core.subject_terms import on_subject, subject_terms

_SENTENCE = re.compile(r"(?<=[.!?…])[\"'”’)]*\s+(?=[\"'“‘(]?[A-Z0-9])")
_ABBREVIATIONS = re.compile(r"\b(Mr|Mrs|Ms|Dr|St|Gen|Col|Lt|Sgt|Prof|Jr|Sr|vs|No|U\.S|U\.K)\.$")
_PLACE_HINT = re.compile(
    r"\b(?:in|at|from|near|across|to|of)\s+([A-Z][a-zA-Z]+(?:\s[A-Z][a-zA-Z]+)?)"
)
_NAME = re.compile(r"\b([A-Z][a-z]+(?:\s(?:de|van|von|al|bin|ibn))?(?:\s[A-Z][a-z]+){1,2})\b")
_YEAR = re.compile(r"\b(1[0-9]{3}|20[0-9]{2})\b")
_NUMBER = re.compile(r"\b\d[\d,.]*\s?(?:%|percent|million|billion|thousand|tons?|km|miles)\b", re.I)


def split_sentences(text: str) -> list[str]:
    """Sentences of spoken narration, with editor notes already removed."""
    clean = re.sub(r"\s+", " ", spoken_text(text)).strip()
    if not clean:
        return []
    parts: list[str] = []
    for piece in _SENTENCE.split(clean):
        piece = piece.strip()
        if not piece:
            continue
        if parts and (_ABBREVIATIONS.search(parts[-1]) or len(parts[-1]) < 12):
            parts[-1] = f"{parts[-1]} {piece}"
        else:
            parts.append(piece)
    return parts


def entities(sentence: str) -> dict[str, list[str]]:
    """Names, places, years and figures a sentence mentions (capitalisation based)."""
    from app.sections.subject import clean_names, clean_places

    # "On May 15th" and "But These" are not people: function words and months are dropped.
    names = clean_names(sentence)
    places = clean_places(sentence)
    return {
        "people_or_organisations": names[:4],
        "places": [p for p in places if p not in names][:4],
        "years": list(dict.fromkeys(_YEAR.findall(sentence)))[:4],
        "figures": [m.group(0) for m in _NUMBER.finditer(sentence)][:4],
    }


def from_text(text: str, title: str = "") -> list[dict[str, Any]]:
    """A plain script: blank lines separate paragraphs, ``# Heading`` lines name chapters."""
    out: list[dict[str, Any]] = []
    chapter, chapter_index = title or "Opening", 0
    for block in re.split(r"\n\s*\n", text.strip()):
        block = block.strip()
        if not block:
            continue
        if block.startswith("#"):
            chapter = block.lstrip("# ").strip()[:200] or chapter
            chapter_index += 1 if out else 0
            continue
        for sentence in split_sentences(block):
            out.append(
                {
                    "index": len(out),
                    "text": sentence,
                    "chapter": chapter,
                    "chapter_index": chapter_index,
                    "scene": "",
                    "scene_purpose": "",
                    "visual_intention": "",
                    "claims": [],
                }
            )
    return out


async def from_script_version(session: Any, version_id: Any) -> tuple[str, list[dict[str, Any]]]:
    """The approved script version as ordered sentences with their chapter and scene."""
    from sqlalchemy import select

    from app.models import NarrationBlock, ScriptChapter, ScriptScene, ScriptVersion

    version = await session.get(ScriptVersion, version_id)
    if version is None:
        raise LookupError("That script version does not exist.")
    chapters = (
        await session.scalars(
            select(ScriptChapter)
            .where(ScriptChapter.version_id == version_id)
            .order_by(ScriptChapter.order_index)
        )
    ).all()
    scenes = (
        await session.scalars(select(ScriptScene).where(ScriptScene.version_id == version_id))
    ).all()
    by_block: dict[str, Any] = {}
    for scene in scenes:
        for block_id in scene.narration_block_ids or []:
            by_block.setdefault(str(block_id), scene)
    out: list[dict[str, Any]] = []
    for chapter_index, chapter in enumerate(chapters):
        blocks = (
            await session.scalars(
                select(NarrationBlock)
                .where(NarrationBlock.chapter_id == chapter.id)
                .order_by(NarrationBlock.order_index)
            )
        ).all()
        for block in blocks:
            scene = by_block.get(str(block.id)) or by_block.get(block.block_key)
            for sentence in split_sentences(block.text):
                out.append(
                    {
                        "index": len(out),
                        "text": sentence,
                        "chapter": chapter.title,
                        "chapter_index": chapter_index,
                        "scene": scene.title if scene else "",
                        "scene_purpose": scene.purpose if scene else chapter.purpose,
                        "visual_intention": scene.visual_intention if scene else "",
                        "claims": list(scene.claim_ids or []) if scene else [],
                    }
                )
    return version.title, out


_TOKEN = re.compile(r"[a-z0-9']+")
# The tail of a template question that a split glued onto a real sentence.
_TEMPLATE_TAIL = re.compile(r"\s*\b(?:develop|come about), and which documented forces shaped it\?")


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.casefold().replace("\u2019", "'"))


def _title_head(title: str) -> list[str]:
    """The headline part of a title (before a colon), as words."""
    return _tokens(title.split(":")[0]) if title else []


def _reads_title(sentence: str, head: list[str]) -> bool:
    """True when a sentence splices the title in word for word ("How did A young woman...")."""
    if len(head) < 5:
        return False
    words = _tokens(sentence)
    n = len(head)
    spliced = any(words[i : i + n] == head for i in range(1, max(1, len(words) - n + 1)))
    return spliced and bool(re.match(r"^(how|why|what|so)\b", sentence.strip(), re.I))


def lint(sentences: list[dict[str, Any]], title: str = "") -> tuple[list[dict[str, Any]], list]:
    """Sentences fit to narrate, and those removed with the reason.

    Removes the stock lines and template text a rules-drafted script carries, writer's
    notes, questions that splice the title in word for word, and sentences that repeat an
    earlier one (the same words, or nearly all of them). Nothing is rewritten.
    """
    from app.storytelling.story_shape import stock_phrase

    head = _title_head(title)
    kept: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    seen: list[set[str]] = []
    for sentence in sentences:
        text = _TEMPLATE_TAIL.sub("", str(sentence.get("text") or "")).strip()
        sentence = {**sentence, "text": text}
        reason = None
        phrase = stock_phrase(text)
        if phrase:
            reason = f"stock or template line ({phrase})"
        elif _reads_title(text, head):
            reason = "reads the title aloud"
        else:
            words = {w for w in _tokens(text) if len(w) > 2}
            for earlier in seen:
                if len(words) >= 4 and len(earlier) >= 4:
                    # Share of the shorter sentence found in the other: catches a line
                    # repeated inside a longer one ("As noted, \"<same line>\"").
                    overlap = len(words & earlier) / min(len(words), len(earlier))
                    if overlap >= 0.8:
                        reason = "repeats an earlier sentence"
                        break
            if reason is None:
                seen.append(words)
        if reason:
            removed.append({"index": sentence.get("index"), "text": text[:300], "reason": reason})
            continue
        kept.append({**sentence, "index": len(kept)})
    return kept, removed


# Narration pace used to turn words into seconds (the narrator's measured median).
WORDS_PER_MINUTE = 150
# A script shorter than this share of its target runtime is refused.
SHORTEST_SHARE = 0.4


def length_check(sentences: list[dict[str, Any]], target_minutes: float | None) -> dict[str, Any]:
    """Whether a script is long enough for the film it was written for."""
    words = sum(len(str(item.get("text", "")).split()) for item in sentences)
    seconds = round(words / WORDS_PER_MINUTE * 60, 1)
    target = float(target_minutes or 0)
    short = target > 0 and seconds < target * 60 * SHORTEST_SHARE
    reason = (
        f"it is {words} words, about {seconds:g} s of narration, for a {target:g}-minute film."
        if short
        else ""
    )
    return {"words": words, "seconds": seconds, "target_minutes": target, "short": short,
            "reason": reason}


def subject_check(title: str, sentences: list[dict[str, Any]]) -> dict[str, Any]:
    """Whether the script is about what its title promises.

    "Inside the World's Most Complex Heists" went to render with a script about
    computer security: not one sentence said "heist". A film whose narration never
    names its own subject is refused, and no override lets it through.
    """
    terms = subject_terms(title)
    texts = [str(item.get("text", "")) for item in sentences]
    hits = sum(1 for text in texts if on_subject(text, terms)) if terms else len(texts)
    needed = 1 if len(texts) <= 10 else 2
    off = bool(terms) and hits < needed
    reason = (
        f"the title is about {', '.join(terms[:4])}, and {hits} of {len(texts)} sentences "
        "mention it."
        if off
        else ""
    )
    return {"terms": terms, "sentences_on_subject": hits, "off_subject": off,
            "reason": reason}


def integrity_summary(report: dict[str, Any]) -> dict[str, Any]:
    """Whether the Script Studio's own integrity check lets a script go into production.

    A script is blocked when the check says so, or when it has narration blocks and not
    one of them is tied to a claim in the research dossier.
    """
    if not report:
        return {"status": "not_run", "blocked": False, "reason": ""}
    status = str(report.get("status") or "not_run")
    coverage = report.get("claim_coverage") or {}
    total = int(coverage.get("blocks_total") or 0)
    covered = int(coverage.get("blocks_with_claim_references") or 0)
    reason = ""
    if status.upper().startswith("BLOCKED"):
        reason = f"its status is {status.replace('_', ' ').lower()}."
    elif total and covered == 0:
        reason = f"none of its {total} narration blocks is tied to a researched claim."
    if reason and total:
        reason = f"{covered} of {total} narration blocks are supported by research; " + reason
    return {
        "status": status,
        "blocks_total": total,
        "blocks_supported": covered,
        "issues": len(report.get("issues") or []),
        "blocked": bool(reason),
        "reason": reason,
    }
