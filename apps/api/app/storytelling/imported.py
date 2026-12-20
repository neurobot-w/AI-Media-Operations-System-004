"""A script the user wrote elsewhere, brought into the same shape as a written one.

Nothing here writes or rewrites narration. The text is split into chapters and
paragraphs exactly as the author laid it out, each paragraph is matched to the research
claims it repeats, and a plain structure is built around it so the usual review stages
(scene planning, editorial review, integrity check) can run on it unchanged.
"""

from __future__ import annotations

import io
import re
import zipfile
from typing import Any
from xml.etree import ElementTree

MAX_CHARS = 200_000
MIN_WORDS = 120
MIN_PARAGRAPHS = 2
PART_PARAGRAPHS = 6
MAX_CHAPTERS = 30
MAX_BLOCKS = 100
EXTENSIONS = (".txt", ".md", ".markdown", ".docx")

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’-]*")
# Where one sentence may end: after . ! ? (or one of them and a closing quote), before a
# capital, a digit or an opening quote. Titles such as "Mr." are joined back afterwards.
_SENTENCE_END = re.compile(r"(?:(?<=[.!?])|(?<=[.!?][\"'’”)]))\s+(?=[\"'“‘(]?[A-Z0-9])")
_TITLES = ("Mr.", "Mrs.", "Ms.", "Dr.", "St.", "Prof.", "Gen.", "Col.", "Sgt.", "Jr.", "Sr.")
# A long paragraph is cut into blocks of about this many words, at sentence ends.
BLOCK_WORDS = 90
_HEADING_MARK = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_HEADING_WORD = re.compile(
    r"^\s*(chapter|part|section|act|intro|introduction|outro|conclusion|epilogue|prologue|"
    r"cold open|hook)\b[\s\d.:–—-]*.{0,80}$",
    re.IGNORECASE,
)
_STOP = frozenset(
    [
        "about",
        "after",
        "again",
        "also",
        "because",
        "been",
        "before",
        "being",
        "between",
        "both",
        "could",
        "does",
        "during",
        "each",
        "from",
        "have",
        "having",
        "here",
        "into",
        "just",
        "more",
        "most",
        "much",
        "only",
        "other",
        "over",
        "same",
        "should",
        "some",
        "such",
        "than",
        "that",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "under",
        "until",
        "very",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "will",
        "with",
        "would",
        "your",
    ]
)
_DOCX_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class ScriptImportError(ValueError):
    """The uploaded text cannot be used as a script; the message says why."""


def text_from_upload(filename: str, data: bytes) -> str:
    """Plain text from a .txt, .md or .docx file."""
    name = filename.lower().strip()
    if not name.endswith(EXTENSIONS):
        raise ScriptImportError("Upload a .txt, .md or .docx file, or paste the script as text.")
    if name.endswith(".docx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if archive.getinfo("word/document.xml").file_size > 20_000_000:
                    raise ScriptImportError("The document is too large to read.")
                root = ElementTree.fromstring(archive.read("word/document.xml"))  # noqa: S314
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError):
            raise ScriptImportError("The .docx file could not be read.") from None
        lines = []
        for paragraph in root.iter(f"{_DOCX_NS}p"):
            text = "".join(node.text or "" for node in paragraph.iter(f"{_DOCX_NS}t")).strip()
            style = paragraph.find(f"{_DOCX_NS}pPr/{_DOCX_NS}pStyle")
            heading = style is not None and "heading" in (style.get(f"{_DOCX_NS}val") or "").lower()
            if text:
                lines.append(f"# {text}" if heading else text)
        return "\n\n".join(lines)
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ScriptImportError("The file is not readable text.")


def _heading(line: str) -> str | None:
    marked = _HEADING_MARK.match(line)
    if marked:
        return marked.group(1).strip(" *_")
    bare = line.strip().strip("*_ ").strip()
    if not bare or len(bare) > 90:
        return None
    if _HEADING_WORD.match(bare) and not bare.endswith((".", "?", "!", ",")):
        return bare.rstrip(":")
    letters = [char for char in bare if char.isalpha()]
    if len(letters) >= 4 and bare.upper() == bare and len(bare.split()) <= 10:
        return bare.rstrip(":").title()
    return None


def _clean(paragraph: str) -> str:
    text = re.sub(r"\s+", " ", paragraph).strip()
    # Drop a leading speaker label such as "NARRATOR:" or "VO:"; it is not spoken.
    return re.sub(r"^(narrator|narration|voice ?over|v\.?o\.?)\s*[:\-–—]\s*", "", text, flags=re.I)


def split_long(paragraph: str, *, size: int = BLOCK_WORDS) -> list[str]:
    """Cut a long paragraph into blocks of about ``size`` words, never inside a sentence."""
    if len(_WORD.findall(paragraph)) <= size * 1.5:
        return [paragraph]
    blocks: list[str] = []
    current: list[str] = []
    count = 0
    sentences: list[str] = []
    for piece in _SENTENCE_END.split(paragraph):
        piece = piece.strip()
        if not piece:
            continue
        if sentences and sentences[-1].endswith(_TITLES):
            sentences[-1] = f"{sentences[-1]} {piece}"
        else:
            sentences.append(piece)
    for sentence in sentences:
        current.append(sentence)
        count += len(_WORD.findall(sentence))
        if count >= size:
            blocks.append(" ".join(current))
            current, count = [], 0
    if current:
        if blocks and count < size // 3:
            blocks[-1] = f"{blocks[-1]} {' '.join(current)}"
        else:
            blocks.append(" ".join(current))
    return blocks


def parse_script(text: str) -> list[dict[str, Any]]:
    """Split the author's text into chapters of paragraphs, in the author's order."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise ScriptImportError("The script is empty.")
    if len(text) > MAX_CHARS:
        raise ScriptImportError(
            f"The script is longer than {MAX_CHARS:,} characters. Shorten it and upload again."
        )
    chapters: list[dict[str, Any]] = []
    current: dict[str, Any] = {"title": "", "paragraphs": []}
    for chunk in re.split(r"\n\s*\n", text):
        lines = [line for line in chunk.split("\n") if line.strip()]
        if not lines:
            continue
        title = _heading(lines[0])
        if title is not None:
            if current["paragraphs"]:
                chapters.append(current)
            current = {"title": title[:200], "paragraphs": []}
            lines = lines[1:]
        body = _clean(" ".join(lines))
        if body and not re.fullmatch(r"[-–—*_=#\s]+", body):
            current["paragraphs"].append(body[:20000])
    if current["paragraphs"]:
        chapters.append(current)
    for chapter in chapters:
        # A script pasted as one long run of text has no paragraphs of its own;
        # cut it at sentence ends so every block can be checked against the research.
        chapter["paragraphs"] = [
            block for paragraph in chapter["paragraphs"] for block in split_long(paragraph)
        ]
    paragraphs = [item for chapter in chapters for item in chapter["paragraphs"]]
    if len(paragraphs) == 1:
        # One short run of text: two halves, still cut at a sentence end.
        half = max(20, len(_WORD.findall(paragraphs[0])) // 2)
        chapters[0]["paragraphs"] = split_long(paragraphs[0], size=half)
        paragraphs = chapters[0]["paragraphs"]
    words = sum(len(_WORD.findall(item)) for item in paragraphs)
    if len(paragraphs) < MIN_PARAGRAPHS or words < MIN_WORDS:
        raise ScriptImportError(
            f"The script is too short to review: it has {words} words and needs at least "
            f"{MIN_WORDS}."
        )
    if len(chapters) < 2:
        # No headings: cut the text into parts so every later stage has chapters to work on.
        size = max(1, min(PART_PARAGRAPHS, (len(paragraphs) + 1) // 2))
        chapters = [
            {"title": "", "paragraphs": paragraphs[start : start + size]}
            for start in range(0, len(paragraphs), size)
        ]
    if len(chapters) > MAX_CHAPTERS:
        head, tail = chapters[: MAX_CHAPTERS - 1], chapters[MAX_CHAPTERS - 1 :]
        merged = [item for chapter in tail for item in chapter["paragraphs"]]
        chapters = [*head, {"title": tail[0]["title"], "paragraphs": merged}]
    for number, chapter in enumerate(chapters, start=1):
        chapter["title"] = chapter["title"] or f"Part {number}"
        if len(chapter["paragraphs"]) > MAX_BLOCKS:
            kept = chapter["paragraphs"][: MAX_BLOCKS - 1]
            kept.append(" ".join(chapter["paragraphs"][MAX_BLOCKS - 1 :])[:20000])
            chapter["paragraphs"] = kept
    return chapters


def _terms(text: str) -> set[str]:
    return {
        word.lower().strip("'’-")
        for word in _WORD.findall(text)
        if (len(word) >= 4 or word.isdigit()) and word.lower() not in _STOP
    }


def link_claims(paragraph: str, claims: list[tuple[str, str]], *, limit: int = 3) -> list[str]:
    """The research claims a paragraph repeats, best match first.

    A claim counts when at least three of its telling words, and half of them, appear in
    the paragraph. It is a word match, not a judgement that the paragraph is true.
    """
    spoken = _terms(paragraph)
    scored: list[tuple[float, str]] = []
    for claim_id, statement in claims:
        wanted = _terms(statement)
        if not wanted:
            continue
        shared = len(wanted & spoken)
        if shared >= 3 and shared / len(wanted) >= 0.5:
            scored.append((shared / len(wanted), claim_id))
    scored.sort(key=lambda item: -item[0])
    return [claim_id for _score, claim_id in scored[:limit]]


def build_package(
    title: str,
    chapters: list[dict[str, Any]],
    claims: list[tuple[str, str]],
    *,
    words_per_minute: int,
) -> dict[str, Any]:
    """Chapter drafts and a plain structure for an uploaded script."""
    drafts: list[dict[str, Any]] = []
    structure: list[dict[str, Any]] = []
    total_words = 0
    linked = 0
    blocks = 0
    for number, chapter in enumerate(chapters, start=1):
        key = f"chapter-{number:02d}"
        chapter_blocks = []
        chapter_claims: list[str] = []
        chapter_words = 0
        for order, paragraph in enumerate(chapter["paragraphs"]):
            claim_ids = link_claims(paragraph, claims)
            chapter_claims.extend(claim_ids)
            chapter_words += len(_WORD.findall(paragraph))
            linked += bool(claim_ids)
            blocks += 1
            chapter_blocks.append(
                {
                    "block_key": f"{key}-block-{order + 1:03d}",
                    "paragraph_order": order,
                    "text": paragraph,
                    "claim_ids": claim_ids,
                    "qualifications": [],
                    "delivery_notes": "",
                }
            )
        total_words += chapter_words
        drafts.append(
            {
                "chapter_key": key,
                "opening": chapter["paragraphs"][0][:1000],
                "blocks": chapter_blocks,
                "ending": chapter["paragraphs"][-1][:1500],
            }
        )
        structure.append(
            {
                "chapter_key": key,
                "title": chapter["title"][:300],
                "purpose": "A chapter of the uploaded script, kept as its author wrote it.",
                "main_question": "",
                "event_summaries": [],
                "essential_claim_ids": list(dict.fromkeys(chapter_claims))[:30],
                "audience_understanding": "What this chapter of the uploaded script says.",
                "emotional_or_intellectual_function": "",
                "transition_to_next": "",
                "estimated_duration_seconds": min(
                    7200, int(chapter_words * 60 / max(1, words_per_minute))
                ),
                "word_allocation": min(25000, chapter_words),
            }
        )
    note = "The script was uploaded by its author, so the system did not choose a structure."
    architecture = {
        "selected_approach": "chronological",
        "approach_rationale": note,
        "central_question": title[:1000],
        "premise": title[:2000],
        "thesis": title[:2000],
        "viewer_takeaway": "Set by the author of the uploaded script.",
        "storytelling_perspective": "The author's own narration.",
        "narrative_boundaries": [],
        "establishes": [],
        "unresolved_uncertainties": [],
        "alternatives": [
            {"approach": "investigative", "rationale": note, "tradeoff": "Not considered."},
            {"approach": "question_driven", "rationale": note, "tradeoff": "Not considered."},
        ],
        "opening_hook_direction": chapters[0]["paragraphs"][0][:1000],
        "opening_sequence": chapters[0]["paragraphs"][0][:2000],
        "ending_concept": chapters[-1]["paragraphs"][-1][:1500],
        "chapters": structure,
        "analysis_method": "rules",
    }
    return {
        "chapters": drafts,
        "architecture": architecture,
        "word_count": total_words,
        "blocks": blocks,
        "blocks_linked": linked,
    }
