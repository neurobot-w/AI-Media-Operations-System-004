"""Does a picture show what the sentence says? A local CLIP check, no API key.

CLIP (OpenAI ViT-B/32, run on the CPU) embeds a picture and a sentence in the same
space. A picture counts as a match when it is closer to the sentence than to a neutral
caption ("a photo") by at least ``MATCH_MARGIN``. That is a measure of visual
similarity, not understanding: it tells a volcano from a ship, but it cannot check a
date or a person's identity, so names and numbers stay on cards and captions.

The model loads once per process (about 600 MB of RAM, 0.25 s per picture). When it is
not installed or turned off, ``text_score`` judges the archive record's title and
description against the sentence instead, and the reason says so.
"""

from __future__ import annotations

import io
import logging
import os
import re
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MODEL_ID = "openai/clip-vit-base-patch32"
BASELINE = "a photo"
MATCH_MARGIN = 0.03
_STATE: dict[str, Any] = {"model": None, "processor": None, "failed": False}
_LOCK = threading.Lock()
_STOP = {
    "the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "with", "was", "were",
    "is", "are", "it", "its", "this", "that", "from", "by", "as", "at", "but", "so", "had",
    "has", "have", "be", "been", "which", "who", "they", "their", "there", "into", "than",
    # Dates and filler words match unrelated records ("March 2003" let a photo of the
    # "Million Indian March" in), so they carry no subject.
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "monday", "tuesday", "wednesday",
    "thursday", "friday", "saturday", "sunday", "year", "years", "day", "days", "night",
    "later", "after", "before", "then", "when", "would", "could", "only", "just", "one",
    "two", "three", "new", "time", "first", "last", "still", "every", "same", "why", "how",
    "what", "where", "not", "no", "you", "your", "she", "her", "his", "him", "he", "we",
}  # fmt: skip


def enabled() -> bool:
    if os.environ.get("VISUAL_CLIP_CHECK", "true").strip().lower() in {"0", "false", "off"}:
        return False
    if _STATE["failed"]:
        return False
    try:
        import importlib.util

        return importlib.util.find_spec("transformers") is not None
    except (ImportError, ValueError):
        return False


def _load(cache_dir: str | None) -> bool:
    with _LOCK:
        if _STATE["model"] is not None:
            return True
        if _STATE["failed"]:
            return False
        try:
            import torch
            from transformers import CLIPModel, CLIPProcessor

            kwargs = {"cache_dir": str(Path(cache_dir).expanduser())} if cache_dir else {}
            model = CLIPModel.from_pretrained(MODEL_ID, dtype=torch.float32, **kwargs).eval()
            _STATE["processor"] = CLIPProcessor.from_pretrained(MODEL_ID, **kwargs)
            _STATE["model"] = model
            return True
        except Exception as exc:  # noqa: BLE001 - no model means the metadata check is used
            _STATE["failed"] = True
            logger.warning("picture_check_unavailable: %s", type(exc).__name__)
            return False


def cache_root() -> str:
    """Where the weights are kept: the container's own disk, never the asset volume.

    The volume is small and holds the user's audio and video; a 600 MB model there
    took room the final audio mix needed. The download repeats after a deploy (~35 s).
    """
    return str(Path(tempfile.gettempdir()) / "neuro-models")


def drop_volume_cache(visual_storage_root: str) -> int:
    """Remove the copy an earlier release put on the volume; returns bytes given back."""
    old = Path(visual_storage_root).expanduser() / "models"
    if not old.is_dir():
        return 0
    size = sum(f.stat().st_size for f in old.rglob("*") if f.is_file() and not f.is_symlink())
    shutil.rmtree(old, ignore_errors=True)
    return size


def warm(legacy_root: str | None = None) -> bool:
    """Load the model ahead of the first check (blocking; run it in a thread)."""
    if legacy_root:
        freed = drop_volume_cache(legacy_root)
        if freed:
            logger.info("picture_check_cache_moved freed_mb=%s", freed // 1_000_000)
    return enabled() and _load(cache_root())


def _image(source: bytes | str | Path) -> Any:
    from PIL import Image

    raw = Image.open(io.BytesIO(source) if isinstance(source, bytes) else source)
    raw.draft("RGB", (448, 448))
    return raw.convert("RGB")


def clip_scores(
    images: list[bytes | str | Path], sentences: list[str], *, cache_dir: str | None = None
) -> list[list[float]] | None:
    """Margin of each picture (rows) against each sentence (columns), or None.

    Blocking: call it in a thread. A picture that cannot be opened scores -1.
    """
    if not images or not sentences or not enabled() or not _load(cache_dir):
        return None
    import torch

    model, processor = _STATE["model"], _STATE["processor"]
    texts = [s[:300] for s in sentences] + [BASELINE]
    opened: list[Any] = []
    usable: list[int] = []
    for index, source in enumerate(images):
        try:
            opened.append(_image(source))
            usable.append(index)
        except Exception:  # noqa: BLE001 - unreadable files never match
            continue
    rows: list[list[float]] = [[-1.0] * len(sentences) for _ in images]
    if not opened:
        return rows
    with _LOCK, torch.no_grad():
        inputs = processor(
            text=texts, images=opened, return_tensors="pt", padding=True, truncation=True
        )
        out = model(**inputs)
        text = out.text_embeds / out.text_embeds.norm(dim=-1, keepdim=True)
        pictures = out.image_embeds / out.image_embeds.norm(dim=-1, keepdim=True)
        sims = (pictures @ text.T).tolist()
    for index, sim in zip(usable, sims, strict=True):
        base = sim[-1]
        rows[index] = [round(value - base, 4) for value in sim[:-1]]
    return rows


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z\-]{2,}", (text or "").casefold()) if w not in _STOP}


def text_score(sentence: str, record: str) -> float:
    """Share of the sentence's content words found in the archive record (0-1)."""
    wanted = _words(sentence)
    if not wanted:
        return 0.0
    return round(len(wanted & _words(record)) / len(wanted), 3)


def judge(
    images: list[bytes | str | Path],
    records: list[str],
    sentences: list[str],
    *,
    cache_dir: str | None = None,
) -> list[dict[str, Any]]:
    """For each picture: does it match, which sentence it fits best, and why.

    Uses CLIP when available, otherwise the archive record's words.
    """
    scores = clip_scores(images, sentences, cache_dir=cache_dir)
    verdicts: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        if scores is not None:
            row = scores[index]
            best = max(range(len(row)), key=row.__getitem__) if row else 0
            value = row[best] if row else -1.0
            verdicts.append(
                {
                    "match": value >= MATCH_MARGIN,
                    "score": value,
                    "sentence": best,
                    "method": "clip",
                    "reason": (
                        f"Picture matches \u201c{sentences[best][:80]}\u201d (CLIP margin "
                        f"{value:+.3f}, needs {MATCH_MARGIN:+.2f})."
                        if value >= MATCH_MARGIN
                        else f"Picture does not show what the narration says (CLIP margin "
                        f"{value:+.3f}, needs {MATCH_MARGIN:+.2f})."
                    ),
                }
            )
            continue
        row = [text_score(s, record) for s in sentences] or [0.0]
        best = max(range(len(row)), key=row.__getitem__)
        value = row[best]
        verdicts.append(
            {
                "match": value >= 0.25,
                "score": value,
                "sentence": best,
                "method": "record_words",
                "reason": (
                    f"Archive record shares {value:.0%} of the sentence's words; the picture "
                    "itself was not checked."
                ),
            }
        )
    return verdicts
