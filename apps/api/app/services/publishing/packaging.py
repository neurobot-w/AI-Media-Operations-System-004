"""Content Packaging and Metadata Agent (Agent 4).

Builds and validates platform-specific metadata against versioned
`publishing_platform_profiles` specs (source URL + verified date). Supports
long-form YouTube, Shorts, Instagram Reels, and TikTok packages.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from app.services.publishing.errors import PublishingError


def utf16_len(text: str) -> int:
    """Length in UTF-16 code units (TikTok caption limits use UTF-16 runes)."""
    return len(text.encode("utf-16-le")) // 2


def word_boundary_truncate(text: str, limit: int, *, utf16: bool = False) -> str:
    """Truncate at a word boundary without inventing words."""
    if utf16:
        if utf16_len(text) <= limit:
            return text
        cut = ""
        for word in text.split(" "):
            candidate = f"{cut} {word}".strip()
            if utf16_len(candidate) > limit:
                break
            cut = candidate
        return cut or text[: limit // 2]
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    return cut[:space].strip() if space > 0 else cut.strip()


def strip_unsupported(text: str, platform: str) -> str:
    if platform == "youtube":
        # YouTube rejects < and > in title/description.
        return text.replace("<", "").replace(">", "")
    # Normalise unicode to NFC so hashtags/mentions parse predictably.
    return unicodedata.normalize("NFC", text)


def default_metadata(
    package_title: str, package_description: str, *, content_type: str
) -> dict[str, Any]:
    return {
        "youtube": {
            "title": word_boundary_truncate(strip_unsupported(package_title, "youtube"), 100),
            "description": strip_unsupported(package_description, "youtube")[:4900],
            "tags": ["documentary", "history", "geopolitics", "world affairs"],
            "category_id": "28",
            "default_language": "en",
            "privacy": "private",
        },
        "instagram": {
            "caption": word_boundary_truncate(package_description or package_title, 2200),
            "share_to_feed": True,
            "privacy": "public",
        },
        "tiktok": {
            "title": word_boundary_truncate(package_title, 2200, utf16=True),
            "privacy": "SELF_ONLY",
            "disable_comment": False,
            "disable_duet": False,
            "disable_stitch": False,
            "post_mode": "DIRECT_POST",
        },
    }


def validate_metadata(
    platform: str, metadata: dict[str, Any], spec: dict[str, Any]
) -> list[dict[str, str]]:
    """Return issues [{code, severity, message}] for the target platform spec."""
    issues: list[dict[str, str]] = []
    limits = (spec.get("limits") or {}) if spec else {}

    if platform == "youtube":
        title = str(metadata.get("title") or "")
        description = str(metadata.get("description") or "")
        if not title.strip():
            issues.append(_issue("title_required", "Title is required."))
        if len(title) > int(limits.get("title_max_chars", 100)):
            issues.append(
                _issue(
                    "title_too_long",
                    f"Title exceeds {limits.get('title_max_chars', 100)} characters.",
                )
            )
        if "<" in title or ">" in title or "<" in description or ">" in description:
            issues.append(_issue("unsupported_characters", "Title/description contain '<' or '>'."))
        max_bytes = int(limits.get("description_max_bytes", 5000))
        if len(description.encode("utf-8")) > max_bytes:
            issues.append(
                _issue("description_too_long", f"Description exceeds {max_bytes} UTF-8 bytes.")
            )
        tags = metadata.get("tags") or []
        if isinstance(tags, list) and tags:
            joined = ",".join(str(t) for t in tags)
            if len(joined) > int(limits.get("tags_max_chars", 500)):
                issues.append(_issue("tags_too_long", "Combined tags exceed the platform limit."))
        if str(metadata.get("privacy", "")) not in {"private", "unlisted", "public"}:
            issues.append(
                _issue("invalid_privacy", "privacy must be private, unlisted, or public.")
            )
        if metadata.get("category_id") is None and limits.get("category_id_required"):
            issues.append(_issue("category_required", "categoryId is required on insert."))

    elif platform == "instagram":
        caption = str(metadata.get("caption") or "")
        if not caption.strip():
            issues.append(_issue("caption_required", "Caption is required."))
        if len(caption) > int(limits.get("caption_max_chars", 2200)):
            issues.append(_issue("caption_too_long", "Caption exceeds2200 characters."))
        hashtags = [w for w in caption.split() if w.startswith("#")]
        if len(hashtags) > int(limits.get("hashtags_max", 30)):
            issues.append(_issue("too_many_hashtags", "Caption exceeds the hashtag limit."))
        for tag in hashtags:
            if not re.fullmatch(r"#[^\s#]+", tag):
                issues.append(_issue("invalid_hashtag", f"Malformed hashtag {tag!r}."))
                break
        mentions = [w for w in caption.split() if w.startswith("@")]
        if len(mentions) > int(limits.get("mentions_max", 20)):
            issues.append(_issue("too_many_mentions", "Caption exceeds the mention limit."))

    elif platform == "tiktok":
        title = str(metadata.get("title") or "")
        if utf16_len(title) > int(limits.get("title_max_utf16", 2200)):
            issues.append(_issue("title_too_long", "Caption exceeds2200 UTF-16 characters."))
        privacy = str(metadata.get("privacy") or "")
        allowed = (spec.get("flow") or {}).get("privacy_values") or []
        if allowed and privacy and privacy not in allowed:
            issues.append(
                _issue("invalid_privacy", f"privacy must be one of {', '.join(allowed)}.")
            )
        if str(metadata.get("post_mode") or "DIRECT_POST") not in {"DIRECT_POST", "MEDIA_UPLOAD"}:
            issues.append(
                _issue("invalid_post_mode", "post_mode must be DIRECT_POST or MEDIA_UPLOAD.")
            )
        for flag in ("disable_comment", "disable_duet", "disable_stitch"):
            if flag in metadata and not isinstance(metadata[flag], bool):
                issues.append(_issue("invalid_flag", f"{flag} must be a boolean."))
    return issues


def merge_metadata(
    package_title: str,
    package_description: str,
    *,
    content_type: str,
    existing: dict[str, Any] | None,
) -> dict[str, Any]:
    """Merge stored user edits over generated defaults, per platform."""
    base = default_metadata(package_title, package_description, content_type=content_type)
    merged: dict[str, Any] = {}
    for platform, defaults in base.items():
        stored = dict((existing or {}).get(platform) or {})
        # User edits win; missing keys fall back to defaults.
        merged[platform] = {**defaults, **{k: v for k, v in stored.items() if v is not None}}
    # Keep any extra platforms the user created.
    for platform, values in (existing or {}).items():
        if platform not in merged:
            merged[platform] = dict(values or {})
    return merged


def apply_metadata_update(
    current: dict[str, Any], platform: str, patch: dict[str, Any]
) -> dict[str, Any]:
    if platform not in {"youtube", "instagram", "tiktok"}:
        raise PublishingError(
            f"Unsupported platform {platform!r}.", status_code=400, code="unsupported_platform"
        )
    updated = dict(current or {})
    platform_meta = dict(updated.get(platform) or {})
    platform_meta.update(patch)
    updated[platform] = platform_meta
    return updated


def disclosure_payload_for(platform: str, disclosures: dict[str, Any]) -> dict[str, Any]:
    """Map recorded disclosure decisions to provider submission fields.

    YouTube: status.containsSyntheticMedia (set only when decision says the
    content meets the altered/synthetic criteria). TikTok: post_info.is_aigc.
    Instagram: no API disclosure field — manual platform action is required.
    """
    decision = str(disclosures.get("ai_content_decision") or "")
    synthetic = decision in {"disclosure_required", "disclosure_submitted"}
    if platform == "youtube":
        return {"contains_synthetic_media": synthetic} if decision != "unresolved" else {}
    if platform == "tiktok":
        return {"is_aigc": synthetic}
    return {}  # instagram: disclosure handled platform-side / manual


def _issue(code: str, message: str) -> dict[str, str]:
    return {"code": code, "severity": "blocking", "message": message}
