"""Creative & packaging intelligence (Phase 10).

Feature store: deterministic features extracted from *published* creative
metadata (titles, descriptions, durations, publish times). Patterns compare
metric distributions across feature values with sample-size gates and are
always labelled ``association_only`` — never causal, and this module never
rewrites creative (no auto-rewrite, by design).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings
from app.models.analytics import (
    AnalyticsContentPerformance,
    AnalyticsCreativeFeature,
    AnalyticsCreativePattern,
    _utcnow,
)
from app.services.analytics.baselines import stats
from app.services.analytics.providers.base import ContentInfo
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

_HASHTAG = re.compile(r"#\w+")
_DURATION_BUCKETS = (
    (0, 30, "0-30s"),
    (30, 60, "30-60s"),
    (60, 180, "60-180s"),
    (180, 600, "180-600s"),
    (600, 10**9, "600s+"),
)


def duration_bucket(seconds: int | None) -> str | None:
    if seconds is None:
        return None
    for low, high, label in _DURATION_BUCKETS:
        if low <= seconds < high:
            return label
    return None


def extract_features(info: ContentInfo, *, platform: str) -> dict[str, Any]:
    """Pure feature extraction from published metadata."""
    title = info.title or ""
    extra = info.extra or {}
    description = str(extra.get("video_description") or extra.get("caption") or "")
    features: dict[str, Any] = {
        "title_length": len(title),
        "description_length": len(description),
        "hashtag_count": len(_HASHTAG.findall(description)) + len(_HASHTAG.findall(title)),
        "has_question_in_title": "?" in title,
        "has_number_in_title": bool(re.search(r"\d", title)),
        "duration_bucket": duration_bucket(info.duration_seconds),
        "publish_hour_utc": (info.published_at.hour if info.published_at is not None else None),
        "platform": platform,
    }
    return {k: v for k, v in features.items() if v is not None}


async def capture_features(
    session: AsyncSession,
    *,
    platform: str,
    contents: list[ContentInfo],
) -> int:
    """Upsert feature rows for the given published content."""
    changed = 0
    for info in contents:
        features = extract_features(info, platform=platform)
        for feature_key, value in features.items():
            if feature_key == "platform":
                continue
            existing = (
                (
                    await session.execute(
                        select(AnalyticsCreativeFeature).where(
                            AnalyticsCreativeFeature.platform == platform,
                            AnalyticsCreativeFeature.content_ref == info.content_ref,
                            AnalyticsCreativeFeature.feature_key == feature_key,
                        )
                    )
                )
                .scalars()
                .first()
            )
            if existing is None:
                session.add(
                    AnalyticsCreativeFeature(
                        id=(f"feat-{platform}-{info.content_ref}-{feature_key}")[:150],
                        platform=platform,
                        content_ref=info.content_ref,
                        feature_key=feature_key,
                        feature_value=value,
                        source="observed",
                        captured_at=_utcnow(),
                    )
                )
                changed += 1
            elif existing.feature_value != value:
                existing.feature_value = value
                existing.captured_at = _utcnow()
                changed += 1
    await session.commit()
    return changed


async def compute_patterns(
    session: AsyncSession,
    *,
    platform: str,
    metric_key: str,
    settings: Settings,
    min_sample: int | None = None,
) -> list[AnalyticsCreativePattern]:
    """Compare metric values across boolean/categorical feature values.

    For each feature with >=2 distinct values, group contents by value,
    compute medians, and record an association-only pattern when both sides
    meet the minimum sample size.
    """
    gate = min_sample or settings.analytics_min_sample_size
    features = (
        (
            await session.execute(
                select(AnalyticsCreativeFeature).where(
                    AnalyticsCreativeFeature.platform == platform
                )
            )
        )
        .scalars()
        .all()
    )
    perf_rows = (
        (
            await session.execute(
                select(AnalyticsContentPerformance).where(
                    AnalyticsContentPerformance.platform == platform
                )
            )
        )
        .scalars()
        .all()
    )
    perf_by_content = {row.content_ref: row for row in perf_rows}

    by_key: dict[str, dict[str, list[str]]] = {}
    for feature in features:
        value = feature.feature_value
        # Keep only scalar feature values (bools included).
        if not isinstance(value, (bool, str, int)):
            continue
        bucket = str(value)
        by_key.setdefault(feature.feature_key, {}).setdefault(bucket, []).append(
            feature.content_ref
        )

    out: list[AnalyticsCreativePattern] = []
    for feature_key, groups in sorted(by_key.items()):
        if len(groups) < 2:
            continue
        # Only compare boolean-ish or low-cardinality keys.
        if len(groups) > 6:
            continue
        medians: dict[str, tuple[float | None, int]] = {}
        for value, content_refs in groups.items():
            values: list[float] = []
            for ref in content_refs:
                row = perf_by_content.get(ref)
                if row is None:
                    continue
                raw = None
                if metric_key == "engagement_rate_percent":
                    raw = row.engagement_rate
                elif metric_key == "views":
                    raw = row.views
                else:
                    raw = (row.metrics or {}).get(metric_key)
                if isinstance(raw, (int, float)):
                    values.append(float(raw))
            medians[value] = (stats.median(values), len(values))
        # Compare the first value group against the pooled rest.
        values_list = list(groups.keys())
        anchor = values_list[0]
        anchor_median, anchor_n = medians[anchor]
        rest_refs: list[str] = []
        for value in values_list[1:]:
            rest_refs.extend(groups[value])
        rest_values: list[float] = []
        for ref in rest_refs:
            row = perf_by_content.get(ref)
            if row is None:
                continue
            raw = None
            if metric_key == "engagement_rate_percent":
                raw = row.engagement_rate
            elif metric_key == "views":
                raw = row.views
            else:
                raw = (row.metrics or {}).get(metric_key)
            if isinstance(raw, (int, float)):
                rest_values.append(float(raw))
        rest_median = stats.median(rest_values)
        rest_n = len(rest_values)
        if anchor_median is None or rest_median is None:
            continue
        delta = stats.relative_delta(anchor_median, rest_median)
        min_met = anchor_n >= gate and rest_n >= gate
        pattern_key = f"{feature_key}={anchor}|{metric_key}"
        existing = (
            (
                await session.execute(
                    select(AnalyticsCreativePattern).where(
                        AnalyticsCreativePattern.platform == platform,
                        AnalyticsCreativePattern.pattern_key == pattern_key,
                    )
                )
            )
            .scalars()
            .first()
        )
        pattern = existing or AnalyticsCreativePattern(
            id=f"pat-{platform}-{pattern_key}".replace(" ", "-")[:150],
            platform=platform,
            pattern_key=pattern_key,
            feature_key=feature_key,
            feature_value=anchor,
            metric_key=metric_key,
        )
        pattern.direction = "above" if (delta or 0) >= 0 else "below"
        pattern.delta_pct = round(delta, 2) if delta is not None else 0.0
        pattern.sample_size = anchor_n + rest_n
        pattern.min_sample = gate
        pattern.min_sample_met = min_met
        pattern.association_only = True
        pattern.evidence = {
            "group_value": anchor,
            "group_median": anchor_median,
            "group_n": anchor_n,
            "rest_median": rest_median,
            "rest_n": rest_n,
            "note": (
                "Association only — differing medians do not establish that "
                "the feature caused the difference."
            ),
            "computed_at": datetime.now(UTC).isoformat(),
        }
        pattern.computed_at = _utcnow()
        if existing is None:
            session.add(pattern)
        out.append(pattern)
    await session.commit()
    return out
