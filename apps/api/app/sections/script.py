"""Turn an approved script into the ordered sentences a production is cut from."""

from __future__ import annotations

import re
from typing import Any

from app.core.spoken_text import spoken_text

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
    names = [n for n in dict.fromkeys(_NAME.findall(sentence)) if len(n.split()) >= 2]
    places = list(dict.fromkeys(_PLACE_HINT.findall(sentence)))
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
