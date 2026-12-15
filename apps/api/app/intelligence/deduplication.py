from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Protocol

_STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "by",
        "for",
        "from",
        "how",
        "in",
        "into",
        "of",
        "on",
        "or",
        "the",
        "to",
        "was",
        "were",
        "what",
        "when",
        "why",
        "with",
    }
)


class EmbeddingProvider(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


def normalize_topic(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value.casefold())
    ascii_text = "".join(
        character for character in normalized if not unicodedata.combining(character)
    )
    tokens = [token for token in re.findall(r"[a-z0-9]+", ascii_text) if token not in _STOP_WORDS]
    return " ".join(tokens)[:240]


def lexical_similarity(left: str, right: str) -> float:
    left_key = normalize_topic(left)
    right_key = normalize_topic(right)
    if not left_key or not right_key:
        return 0.0
    if left_key == right_key:
        return 1.0
    left_tokens = set(left_key.split())
    right_tokens = set(right_key.split())
    if len(left_tokens) < 2 or len(right_tokens) < 2:
        return 0.0
    overlap = len(left_tokens & right_tokens) / len(left_tokens | right_tokens)
    sequence = SequenceMatcher(None, left_key, right_key, autojunk=False).ratio()
    return 0.65 * overlap + 0.35 * sequence


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    norm_left = sum(value * value for value in left) ** 0.5
    norm_right = sum(value * value for value in right) ** 0.5
    if norm_left == 0 or norm_right == 0:
        return 0.0
    return float(dot / (norm_left * norm_right))


async def topic_similarity(
    left: str,
    right: str,
    *,
    embedder: EmbeddingProvider | None = None,
) -> tuple[float, str]:
    lexical = lexical_similarity(left, right)
    if lexical == 1.0 or embedder is None:
        return lexical, "lexical"
    try:
        vectors = await embedder.embed([left, right])
        if len(vectors) == 2:
            semantic = cosine_similarity(vectors[0], vectors[1])
            return max(lexical, semantic), "embedding"
    except Exception:
        pass
    return lexical, "lexical"


def candidate_cluster_threshold(left: str, right: str) -> float:
    tokens = min(len(normalize_topic(left).split()), len(normalize_topic(right).split()))
    return 0.82 if tokens >= 3 else 0.9
