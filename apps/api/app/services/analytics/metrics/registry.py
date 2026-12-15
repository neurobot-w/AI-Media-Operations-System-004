"""Phase 10 metric governance registry.

Seeds ``AnalyticsMetricDefinition`` + ``AnalyticsPlatformCapability`` rows with
official documentation source URLs and a ``last_verified`` date. Every metric
has an honest category (observed / estimate / derived / statistical /
ai_assessment / unavailable) and availability state. Derived metrics carry
their formula in ``derivation``. Unavailable metrics (e.g. platform retention
curves Instagram/TikTok do not expose) are registered as unavailable so the UI
can say "not available from this platform" instead of showing zeros.

All source URLs were last verified on 2026-12-11 (see docs).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from app.models.analytics import AnalyticsMetricDefinition, AnalyticsPlatformCapability
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

VERIFIED = date(2026, 12, 11)

_YT_METRICS = "https://developers.google.com/youtube/analytics/metrics"
_YT_CHANNEL_REPORTS = "https://developers.google.com/youtube/analytics/channel_reports"
_YT_REPORTING_INTRO = "https://developers.google.com/youtube/reporting"
_IG_INSIGHTS = "https://developers.facebook.com/docs/instagram-platform/insights/"
_IG_MEDIA_INSIGHTS = (
    "https://developers.facebook.com/documentation/instagram-platform/"
    "reference/instagram-media/insights"
)
_TT_VIDEO_QUERY = "https://developers.tiktok.com/docs/en/tiktok-api-v2-video-query"
_TT_VIDEO_OBJECT = "https://developers.tiktok.com/docs/en/tiktok-api-v2-video-object"
_TT_DISPLAY_OVERVIEW = "https://developers.tiktok.com/docs/en/display-api-overview"

# (metric_key, platform, category, unit, display_name, description,
#  source_url, availability, reporting_delay_hours, derivation, notes)
_METRIC_SEEDS: list[tuple[Any, ...]] = [
    # ── YouTube (Analytics API v2) ────────────────────────────────────────
    (
        "yt_views",
        "youtube",
        "observed",
        "count",
        "Views",
        "Video plays from the first frame (includes autoplay).",
        _YT_METRICS,
        "available",
        48,
        None,
        None,
    ),
    (
        "yt_engaged_views",
        "youtube",
        "observed",
        "count",
        "Engaged views",
        "Plays continued past the first frame or click-to-play.",
        _YT_METRICS,
        "available",
        48,
        None,
        None,
    ),
    (
        "yt_estimated_minutes_watched",
        "youtube",
        "observed",
        "minutes",
        "Estimated minutes watched",
        "Minutes watched including co-watches on TV.",
        _YT_METRICS,
        "available",
        48,
        None,
        None,
    ),
    (
        "yt_average_view_duration_seconds",
        "youtube",
        "observed",
        "seconds",
        "Average view duration",
        "Average length of video playbacks in seconds.",
        _YT_METRICS,
        "available",
        48,
        None,
        None,
    ),
    (
        "yt_average_view_percentage",
        "youtube",
        "observed",
        "percent",
        "Average view percentage",
        "Average percentage of the video watched per playback.",
        _YT_METRICS,
        "available",
        48,
        None,
        None,
    ),
    (
        "yt_likes",
        "youtube",
        "observed",
        "count",
        "Likes",
        "Number of likes.",
        _YT_CHANNEL_REPORTS,
        "available",
        48,
        None,
        None,
    ),
    (
        "yt_comments",
        "youtube",
        "observed",
        "count",
        "Comments",
        "Number of comments.",
        _YT_CHANNEL_REPORTS,
        "available",
        48,
        None,
        None,
    ),
    (
        "yt_shares",
        "youtube",
        "observed",
        "count",
        "Shares",
        "Number of shares.",
        _YT_CHANNEL_REPORTS,
        "available",
        48,
        None,
        None,
    ),
    (
        "yt_subscribers_gained",
        "youtube",
        "observed",
        "count",
        "Subscribers gained",
        "Subscribers gained in the window.",
        _YT_METRICS,
        "available",
        48,
        None,
        None,
    ),
    (
        "yt_subscribers_lost",
        "youtube",
        "observed",
        "count",
        "Subscribers lost",
        "Subscribers lost in the window.",
        _YT_METRICS,
        "available",
        48,
        None,
        None,
    ),
    (
        "yt_audience_watch_ratio",
        "youtube",
        "observed",
        "ratio",
        "Audience watch ratio",
        "Absolute ratio of viewers watching at a given elapsed-video point; can "
        "exceed 1.0 when segments are re-watched. Single-video report only.",
        _YT_CHANNEL_REPORTS,
        "limited",
        72,
        None,
        "Retention report requires filters=video==<one id>.",
    ),
    (
        "yt_relative_retention_performance",
        "youtube",
        "observed",
        "ratio",
        "Relative retention performance",
        "Retention at a point versus all YouTube videos of similar length (0..1, 0.5 = median).",
        _YT_CHANNEL_REPORTS,
        "limited",
        72,
        None,
        "Single-video report only.",
    ),
    (
        "yt_started_watching",
        "youtube",
        "observed",
        "count",
        "Started watching",
        "Times a segment was the first seen during a playback.",
        _YT_METRICS,
        "limited",
        72,
        None,
        "Retention report only.",
    ),
    (
        "yt_stopped_watching",
        "youtube",
        "observed",
        "count",
        "Stopped watching",
        "Times a segment was the last seen during a playback.",
        _YT_METRICS,
        "limited",
        72,
        None,
        "Retention report only.",
    ),
    (
        "yt_total_segment_impressions",
        "youtube",
        "observed",
        "count",
        "Total segment impressions",
        "Times a video segment was viewed.",
        _YT_METRICS,
        "limited",
        72,
        None,
        "Retention report only.",
    ),
    (
        "yt_thumbnail_impressions",
        "youtube",
        "observed",
        "count",
        "Thumbnail impressions",
        "Feed-level thumbnail impressions (Reporting API reach reports).",
        _YT_REPORTING_INTRO,
        "limited",
        72,
        None,
        "Bulk Reporting API job; 30-day backfill at job creation.",
    ),
    (
        "yt_thumbnail_ctr_percent",
        "youtube",
        "observed",
        "percent",
        "Thumbnail CTR",
        "Impressions-weighted click-through rate on thumbnails.",
        _YT_REPORTING_INTRO,
        "limited",
        72,
        None,
        "video_thumbnail_impressions_ctr via Reporting API.",
    ),
    # ── Instagram (Graph API insights) ────────────────────────────────────
    (
        "ig_views",
        "instagram",
        "observed",
        "count",
        "Views",
        "Times content was played or displayed (reels, posts, stories).",
        _IG_MEDIA_INSIGHTS,
        "available",
        48,
        None,
        "Replaced plays/impressions (deprecated 2025-04-21).",
    ),
    (
        "ig_reach",
        "instagram",
        "estimate",
        "count",
        "Reach",
        "Unique accounts that saw the content at least once. Platform-labelled estimate.",
        _IG_MEDIA_INSIGHTS,
        "available",
        48,
        None,
        'Meta: "Metric is estimated."',
    ),
    (
        "ig_likes",
        "instagram",
        "observed",
        "count",
        "Likes",
        "Number of likes.",
        _IG_MEDIA_INSIGHTS,
        "available",
        48,
        None,
        None,
    ),
    (
        "ig_comments",
        "instagram",
        "observed",
        "count",
        "Comments",
        "Number of comments.",
        _IG_MEDIA_INSIGHTS,
        "available",
        48,
        None,
        None,
    ),
    (
        "ig_shares",
        "instagram",
        "observed",
        "count",
        "Shares",
        "Number of shares.",
        _IG_MEDIA_INSIGHTS,
        "available",
        48,
        None,
        None,
    ),
    (
        "ig_saved",
        "instagram",
        "observed",
        "count",
        "Saves",
        "Number of saves (API spelling: saved).",
        _IG_MEDIA_INSIGHTS,
        "available",
        48,
        None,
        None,
    ),
    (
        "ig_total_interactions",
        "instagram",
        "observed",
        "count",
        "Total interactions",
        "Likes + saves + comments + shares minus unlikes/unaves/deleted comments.",
        _IG_MEDIA_INSIGHTS,
        "available",
        48,
        None,
        None,
    ),
    (
        "ig_reels_avg_watch_time_seconds",
        "instagram",
        "observed",
        "seconds",
        "Average reel watch time",
        "Average time spent playing the reel.",
        _IG_MEDIA_INSIGHTS,
        "available",
        48,
        None,
        "REELS only.",
    ),
    (
        "ig_reels_video_view_total_time_seconds",
        "instagram",
        "observed",
        "seconds",
        "Total reel view time",
        "Total time the reel was played including replays.",
        _IG_MEDIA_INSIGHTS,
        "available",
        48,
        None,
        "REELS only; marked in development by Meta.",
    ),
    (
        "ig_reels_skip_rate_percent",
        "instagram",
        "estimate",
        "percent",
        "Reels skip rate",
        "Share of views that skipped in the first 3 seconds. Platform estimate, in development.",
        _IG_MEDIA_INSIGHTS,
        "limited",
        48,
        None,
        'Meta: "Metric is estimated and in development."',
    ),
    (
        "ig_accounts_engaged",
        "instagram",
        "estimate",
        "count",
        "Accounts engaged",
        "Accounts that interacted with content. Platform estimate.",
        _IG_INSIGHTS,
        "available",
        48,
        None,
        "Account insights; estimated.",
    ),
    (
        "ig_follower_count",
        "instagram",
        "observed",
        "count",
        "Followers",
        "Follower count at collection time.",
        _IG_INSIGHTS,
        "limited",
        48,
        None,
        "Unavailable below 100 followers (Meta policy).",
    ),
    (
        "ig_impressions",
        "instagram",
        "observed",
        "count",
        "Impressions",
        "Times content was seen. Deprecated for media created after "
        "2024-07-02 (all versions from 2025-04-21).",
        _IG_MEDIA_INSIGHTS,
        "deprecated",
        48,
        None,
        "Requests for newer media return errors — registered as deprecated.",
    ),
    (
        "ig_retention_curve",
        "instagram",
        "unavailable",
        "ratio",
        "Audience retention curve",
        "Instagram does not expose a retention curve through the insights API.",
        _IG_INSIGHTS,
        "unavailable",
        None,
        None,
        "Platform capability gap — never synthesised.",
    ),
    # ── TikTok (Display API video/query) ──────────────────────────────────
    (
        "tt_views",
        "tiktok",
        "observed",
        "count",
        "Views",
        "Video view count from Display API video/query.",
        _TT_VIDEO_OBJECT,
        "available",
        24,
        None,
        None,
    ),
    (
        "tt_likes",
        "tiktok",
        "observed",
        "count",
        "Likes",
        "Video like count (like_count).",
        _TT_VIDEO_OBJECT,
        "available",
        24,
        None,
        None,
    ),
    (
        "tt_comments",
        "tiktok",
        "observed",
        "count",
        "Comments",
        "Video comment count (comment_count).",
        _TT_VIDEO_OBJECT,
        "available",
        24,
        None,
        None,
    ),
    (
        "tt_shares",
        "tiktok",
        "observed",
        "count",
        "Shares",
        "Video share count (share_count).",
        _TT_VIDEO_OBJECT,
        "available",
        24,
        None,
        None,
    ),
    (
        "tt_duration_seconds",
        "tiktok",
        "observed",
        "seconds",
        "Video duration",
        "Published video duration in seconds (duration).",
        _TT_VIDEO_OBJECT,
        "available",
        24,
        None,
        None,
    ),
    (
        "tt_retention_curve",
        "tiktok",
        "unavailable",
        "ratio",
        "Audience retention curve",
        "TikTok Display API does not expose retention curves; Research API is "
        "forbidden by NEURO policy.",
        _TT_DISPLAY_OVERVIEW,
        "unavailable",
        None,
        None,
        "Never requested from the Research API.",
    ),
    # ── Derived (documented formulas) ─────────────────────────────────────
    (
        "engagement_rate_percent",
        "all",
        "derived",
        "percent",
        "Engagement rate",
        "Engagements divided by views, as a percentage.",
        "",
        "available",
        None,
        "(likes + comments + shares + saves) / views * 100; terms that the "
        "platform cannot supply are omitted from the numerator, and the "
        "omission is recorded as a data-quality note.",
        "Denominator unavailable → metric is unavailable, never 0.",
    ),
    (
        "engagements_total",
        "all",
        "derived",
        "count",
        "Engagements",
        "Sum of available engagement counters for the platform.",
        "",
        "available",
        None,
        "likes + comments + shares + saves (only counters the platform actually supplies).",
        None,
    ),
]


def _capability_seeds() -> list[dict[str, Any]]:
    return [
        # ── YouTube ───────────────────────────────────────────────────────
        {
            "platform": "youtube",
            "capability_key": "analytics_reports_v2",
            "supported": True,
            "detail": "GET https://youtubeanalytics.googleapis.com/v2/reports "
            "(scope yt-analytics.readonly); metric/dimension "
            "compatibility enforced per report table.",
            "source_url": "https://developers.google.com/youtube/analytics/reference/reports/query",
            "constraints": {"date_timezone": "America/Los_Angeles"},
        },
        {
            "platform": "youtube",
            "capability_key": "audience_retention_report",
            "supported": True,
            "detail": "dimensions=elapsedVideoTimeRatio, single video filter, "
            "metrics audienceWatchRatio/relativeRetentionPerformance/"
            "startedWatching/stoppedWatching/totalSegmentImpressions; "
            "100 points 0.01..1.0 (exclusive interval ends).",
            "source_url": _YT_CHANNEL_REPORTS,
            "constraints": {"points": 100, "video_filter": "single"},
        },
        {
            "platform": "youtube",
            "capability_key": "thumbnail_reach_reporting_api",
            "supported": True,
            "detail": "Reporting API reach reports (channel_reach_basic_a1) "
            "with video_thumbnail_impressions and "
            "video_thumbnail_impressions_ctr; bulk CSV job; "
            "30-day backfill at job creation.",
            "source_url": _YT_REPORTING_INTRO,
            "constraints": {"backfill_days": 30},
        },
        {
            "platform": "youtube",
            "capability_key": "competitor_private_metrics",
            "supported": False,
            "detail": "No competitor private metrics exist or are requested; "
            "only public stats would ever be considered.",
            "source_url": _YT_METRICS,
            "constraints": {},
        },
        # ── Instagram ─────────────────────────────────────────────────────
        {
            "platform": "instagram",
            "capability_key": "account_insights",
            "supported": True,
            "detail": "GET /{ig-user-id}/insights?metric=...&period=day"
            "&metric_type=total_value|time_series&since&until "
            "(scope instagram_business_manage_insights); "
            "empty dataset means unavailable, never zero.",
            "source_url": _IG_INSIGHTS,
            "constraints": {
                "empty_means_unavailable": True,
                "min_followers_for_some_metrics": 100,
                "user_metric_retention_days": 90,
            },
        },
        {
            "platform": "instagram",
            "capability_key": "media_insights",
            "supported": True,
            "detail": "GET /{media-id}/insights?metric=views,reach,likes,"
            "comments,shares,saved,...; data can be delayed up to "
            "48 hours; media metrics stored up to 2 years.",
            "source_url": _IG_MEDIA_INSIGHTS,
            "constraints": {"delay_hours_max": 48, "impressions_deprecated_after": "2024-07-02"},
        },
        {
            "platform": "instagram",
            "capability_key": "audience_retention_curve",
            "supported": False,
            "detail": "Instagram insights expose no retention curve; "
            "ig_retention_curve stays unavailable.",
            "source_url": _IG_INSIGHTS,
            "constraints": {},
        },
        # ── TikTok ────────────────────────────────────────────────────────
        {
            "platform": "tiktok",
            "capability_key": "video_query_display",
            "supported": True,
            "detail": "POST https://open.tiktokapis.com/v2/video/query/ "
            "(scope video.list) with fields id,create_time,"
            "like_count,comment_count,share_count,view_count,"
            "duration,title,video_description; max 20 ids/request.",
            "source_url": _TT_VIDEO_QUERY,
            "constraints": {"max_video_ids": 20},
        },
        {
            "platform": "tiktok",
            "capability_key": "video_list_display",
            "supported": True,
            "detail": "POST /v2/video/list/ paginated (cursor + has_more, "
            "max_count<=20) for enumerating owned public videos.",
            "source_url": "https://developers.tiktok.com/docs/en/tiktok-api-v2-video-list",
            "constraints": {"max_count": 20},
        },
        {
            "platform": "tiktok",
            "capability_key": "research_api",
            "supported": False,
            "detail": "FORBIDDEN by NEURO policy — the Research API "
            "(/v2/research/video/query/, scope research.data.basic) "
            "is never called by this system.",
            "source_url": "https://developers.tiktok.com/docs/en/research-api-overview",
            "constraints": {"policy": "forbidden"},
        },
        {
            "platform": "tiktok",
            "capability_key": "audience_retention_curve",
            "supported": False,
            "detail": "Display API exposes no retention curve; only "
            "aggregate counters are available.",
            "source_url": _TT_DISPLAY_OVERVIEW,
            "constraints": {},
        },
    ]


async def seed_metric_definitions(session: AsyncSession) -> int:
    """Idempotent upsert of the metric registry + capability table.

    Returns the number of rows inserted or updated.
    """
    changed = 0
    existing_defs = {
        row.metric_key: row
        for row in (await session.execute(select(AnalyticsMetricDefinition))).scalars()
    }
    for seed in _METRIC_SEEDS:
        (
            metric_key,
            platform,
            category,
            unit,
            display_name,
            description,
            source_url,
            availability,
            delay,
            derivation,
            notes,
        ) = seed
        row = existing_defs.get(metric_key)
        if row is None:
            row = AnalyticsMetricDefinition(
                id=f"metric-{metric_key}",
                metric_key=metric_key,
                platform=platform,
                category=category,
                unit=unit,
                display_name=display_name,
            )
            session.add(row)
            changed += 1
        row.description = description
        row.source_url = source_url
        row.last_verified = VERIFIED
        row.availability = availability
        row.reporting_delay_hours = delay
        row.derivation = derivation
        row.notes = notes

    existing_caps = {
        (row.platform, row.capability_key): row
        for row in (await session.execute(select(AnalyticsPlatformCapability))).scalars()
    }
    for cap in _capability_seeds():
        key = (cap["platform"], cap["capability_key"])
        cap_row = existing_caps.get(key)
        if cap_row is None:
            cap_row = AnalyticsPlatformCapability(
                id=f"cap-{cap['platform']}-{cap['capability_key']}",
                platform=cap["platform"],
                capability_key=cap["capability_key"],
            )
            session.add(cap_row)
            changed += 1
        cap_row.supported = cap["supported"]
        cap_row.detail = cap["detail"]
        cap_row.source_url = cap["source_url"]
        cap_row.last_verified = VERIFIED
        cap_row.constraints = cap["constraints"]
        cap_row.checked_at = datetime.now(UTC).replace(tzinfo=None)

    await session.commit()
    return changed


def metric_seed_keys() -> list[str]:
    """Metric keys present in the registry (for tests / docs generation)."""
    return [seed[0] for seed in _METRIC_SEEDS]


def derived_formulas() -> dict[str, str]:
    """Documented derived-metric formulas (metric_key → formula)."""
    return {seed[0]: seed[9] for seed in _METRIC_SEEDS if seed[2] == "derived" and seed[9]}
