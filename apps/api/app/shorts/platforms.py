"""Agent 3 — Platform Strategy (LangGraph `platforms`).

Validates a candidate against versioned, editable platform profiles (seeded
from official documentation with source URL + last-verified date) and derives
per-platform copy: differentiated titles, captions, hashtags and CTAs.

No publishing API is ever called here — this is local validation + strategy
only (upload/publish belongs to a later phase).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.shorts.errors import ShortsWorkflowError
from app.shorts.story import Story

# Neutral CTA templates — factual claims about the source documentary only.
DEFAULT_CTA = "Watch the full source documentary."


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    severity: str  # "blocking" | "warning"
    detail: str
    profile_key: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "detail": self.detail,
            "profile_key": self.profile_key,
        }


@dataclass(frozen=True)
class PlatformCopy:
    platform_key: str
    title: str
    caption: str
    hashtags: tuple[str, ...]
    cta: str
    reuse_reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "platform_key": self.platform_key,
            "title": self.title,
            "caption": self.caption,
            "hashtags": list(self.hashtags),
            "cta": self.cta,
            "reuse_reason": self.reuse_reason,
        }


def _truncate(text: str, limit: int) -> str:
    """Word-boundary truncation for length-limited fields (never mid-word)."""
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    cut = cleaned[: max(1, limit - 1)]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(",.;:!?") + "…"


def _hashtags_for(story: Story, platform_key: str, limit: int) -> tuple[str, ...]:
    """Deterministic hashtags from real story words only (no invented terms)."""
    words: list[str] = []
    for beat in story.beats:
        for raw in beat.text.replace("#", " ").split():
            token = "".join(ch for ch in raw if ch.isalnum())
            if len(token) >= 5 and token.lower() not in {w.lower() for w in words}:
                words.append(token)
    tags = tuple(f"#{word[:24]}" for word in words[: max(1, limit)])
    return tags


def validate_clip(
    profile_key: str,
    spec: dict[str, Any],
    *,
    duration_seconds: float,
    width: int,
    height: int,
    fps: float,
    container: str,
    file_bytes: int | None,
    title: str,
    caption: str,
    hashtag_count: int,
    active_rights_claim: bool,
) -> list[ValidationIssue]:
    """Validate rendered media + metadata against one platform profile."""
    issues: list[ValidationIssue] = []
    notes = spec.get("duration_notes") or ""

    min_duration = float(spec.get("min_duration_seconds") or 0)
    max_duration = float(spec.get("max_duration_seconds") or 0)
    if min_duration and duration_seconds < min_duration:
        issues.append(
            ValidationIssue(
                "duration_too_short",
                "blocking",
                f"{duration_seconds:.1f}s < minimum {min_duration:g}s ({notes})",
                profile_key,
            )
        )
    if max_duration and duration_seconds > max_duration:
        issues.append(
            ValidationIssue(
                "duration_too_long",
                "blocking",
                f"{duration_seconds:.1f}s > maximum {max_duration:g}s ({notes})",
                profile_key,
            )
        )

    aspects = spec.get("aspect_ratios") or []
    if aspects and not _matches_aspect(width, height, aspects):
        issues.append(
            ValidationIssue(
                "aspect_ratio",
                "blocking",
                f"{width}x{height} not in {aspects}",
                profile_key,
            )
        )

    fps_list = spec.get("fps") or []
    if fps_list and round(fps) not in {int(v) for v in fps_list}:
        api = spec.get("api") or {}
        fps_min, fps_max = int(api.get("fps_min") or 0), int(api.get("fps_max") or 0)
        if not (fps_min and fps_min <= fps <= fps_max):
            issues.append(
                ValidationIssue(
                    "fps",
                    "blocking",
                    f"{fps:g} fps not permitted ({fps_list} / api {fps_min}-{fps_max})",
                    profile_key,
                )
            )

    expected_container = str(spec.get("container") or "").lower()
    if expected_container and container.lower() != expected_container:
        issues.append(
            ValidationIssue(
                "container",
                "blocking",
                f"container {container} != {expected_container}",
                profile_key,
            )
        )

    api = spec.get("api") or {}
    max_bytes = api.get("max_bytes") or spec.get("max_file_bytes")
    if max_bytes and file_bytes and file_bytes > int(max_bytes):
        issues.append(
            ValidationIssue(
                "file_size",
                "blocking",
                f"{file_bytes} bytes > {int(max_bytes)}",
                profile_key,
            )
        )

    title_max = int(spec.get("title_max_chars") or 0)
    if title_max and len(title) > title_max:
        issues.append(
            ValidationIssue(
                "title_too_long",
                "blocking",
                f"title {len(title)} chars > {title_max}",
                profile_key,
            )
        )

    caption_max = int(spec.get("caption_max_chars") or 0)
    if caption_max and len(caption) > caption_max:
        issues.append(
            ValidationIssue(
                "caption_too_long",
                "warning",
                f"caption {len(caption)} chars > {caption_max} (will be truncated)",
                profile_key,
            )
        )

    hashtags_max = int(spec.get("hashtags_max") or 0)
    if hashtags_max and hashtag_count > hashtags_max:
        issues.append(
            ValidationIssue(
                "hashtags_too_many",
                "warning",
                f"{hashtag_count} hashtags > {hashtags_max}",
                profile_key,
            )
        )

    flag_over = spec.get("content_id_flag_over_seconds")
    if flag_over and active_rights_claim and duration_seconds > float(flag_over):
        issues.append(
            ValidationIssue(
                "content_id_block_risk",
                "blocking",
                str(spec.get("content_id_rule") or "active claim over threshold"),
                profile_key,
            )
        )

    boost_over = spec.get("boost_max_seconds")
    if boost_over and duration_seconds > float(boost_over):
        issues.append(
            ValidationIssue(
                "boost_ineligible",
                "warning",
                f"{duration_seconds:.1f}s exceeds boost window {boost_over}s",
                profile_key,
            )
        )

    return issues


def _matches_aspect(width: int, height: int, aspects: list[Any]) -> bool:
    ratio = width / height if height else 0.0
    for entry in aspects:
        text = str(entry)
        if ":" in text:
            try:
                w, h = text.split(":", 1)
                target = float(w) / float(h)
            except (ValueError, ZeroDivisionError):
                continue
            if abs(ratio - target) <= 0.02:
                return True
        elif text.endswith("x"):  # e.g. "9x16"
            try:
                w, h = text.split("x", 1)
                target = float(w) / float(h)
            except ValueError:
                continue
            if abs(ratio - target) <= 0.02:
                return True
    return False


def build_platform_copy(
    profile_key: str,
    spec: dict[str, Any],
    story: Story,
    *,
    hook_text: str,
    shared_master: bool = False,
    shared_reason: str = "",
) -> PlatformCopy:
    """Differentiated per-platform title/caption/hashtags/CTA (deterministic)."""
    title_max = int(spec.get("title_max_chars") or 2200)
    caption_max = int(spec.get("caption_max_chars") or 2200)
    hashtags_max = int(spec.get("hashtags_max") or 5)
    cta = str(spec.get("cta_text") or DEFAULT_CTA)

    title = _truncate(hook_text, title_max)
    hashtags = _hashtags_for(story, profile_key, hashtags_max)

    ending = next((beat.text for beat in story.beats if beat.key == "ending"), "")
    base_caption = " ".join(part for part in (hook_text, ending) if part)
    caption_body = _truncate(
        base_caption, max(1, caption_max - 1 - sum(len(t) + 1 for t in hashtags))
    )
    caption = " ".join(part for part in (caption_body, *hashtags) if part)
    if len(caption) > caption_max:
        caption = _truncate(caption, caption_max)

    return PlatformCopy(
        platform_key=profile_key,
        title=title,
        caption=caption,
        hashtags=hashtags,
        cta=cta,
        reuse_reason=shared_reason if shared_master else "",
    )


@dataclass
class PlatformStrategy:
    """Per-clip strategy across all configured profiles."""

    profiles: list[dict[str, Any]] = field(default_factory=list)
    copies: list[PlatformCopy] = field(default_factory=list)
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def blocking_issues(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "blocking"]

    def as_dict(self) -> dict[str, Any]:
        return {
            "profiles": [
                {
                    "platform_key": p.get("platform_key"),
                    "name": p.get("name"),
                    "spec_version": p.get("spec_version"),
                    "documentation_url": p.get("documentation_url"),
                    "last_verified": str(p.get("last_verified") or ""),
                }
                for p in self.profiles
            ],
            "copies": [copy.as_dict() for copy in self.copies],
            "issues": [issue.as_dict() for issue in self.issues],
            "blocking": len(self.blocking_issues),
        }


def require_publishable(strategy: PlatformStrategy) -> None:
    """Raise when blocking platform issues remain (before 'final' renders)."""
    if strategy.blocking_issues:
        first = strategy.blocking_issues[0]
        raise ShortsWorkflowError(
            f"Platform validation blocked {first.profile_key}: {first.detail}",
            status_code=409,
            code=first.code,
        )
