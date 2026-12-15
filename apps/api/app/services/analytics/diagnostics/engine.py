"""Performance intelligence & diagnostics (Phase 10).

Deterministic classification against a statistical baseline, then
evidence-backed hypotheses. Every hypothesis carries:
- ``evidence``: the actual numbers used (observed, baseline, sample sizes),
- ``alternatives``: competing explanations that fit the same numbers,
- ``confidence``: a function of sample size + baseline age, never vibes.

Correlation-style hypotheses are labelled ``association_only``. Optional LLM
interpretation may only restate already-computed numbers (settings flag);
the maths itself is never delegated to a model.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings
from app.models.analytics import (
    AnalyticsDiagnostic,
    AnalyticsNormalisedObservation,
)
from app.services.analytics.baselines import stats
from app.services.analytics.baselines.compute import best_baseline_for
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

# Classification thresholds (percent delta vs baseline median).
THRESHOLDS = {
    "well_above": 50.0,
    "above": 15.0,
    "below": -15.0,
    "well_below": -50.0,
}


def classify_delta(delta_pct: float | None) -> str:
    if delta_pct is None:
        return "insufficient_data"
    if delta_pct >= THRESHOLDS["well_above"]:
        return "well_above_baseline"
    if delta_pct >= THRESHOLDS["above"]:
        return "above_baseline"
    if delta_pct <= THRESHOLDS["well_below"]:
        return "well_below_baseline"
    if delta_pct <= THRESHOLDS["below"]:
        return "below_baseline"
    return "within_baseline_range"


def confidence_for(*, observation_count: int, baseline_sample: int, min_sample: int) -> float:
    """0.1..0.9 deterministic confidence from evidence volume."""
    if baseline_sample < min_sample or observation_count < 1:
        return 0.1
    base = 0.3
    base += min(baseline_sample, 50) / 50.0 * 0.3  # up to +0.3
    base += min(observation_count, 20) / 20.0 * 0.3  # up to +0.3
    return round(min(base, 0.9), 2)


# hypothesis templates: (metric_prefix, direction) → list of templates.
# Each template: {title, detail, alternatives, association_only}
_TEMPLATES: dict[tuple[str, str], list[dict[str, Any]]] = {
    ("views", "below"): [
        {
            "title": "Packaging underperformed the channel norm",
            "detail": (
                "Views are below the {scope} median for {metric}. Thumbnail/"
                "title click-through is the first thing to check if reach "
                "report data exists."
            ),
            "alternatives": [
                "Publish-time audience availability differed from the norm",
                "Distribution mix shifted (browse vs suggested vs external)",
                "Reporting delay still settling for part of the window",
            ],
            "association_only": True,
        },
        {
            "title": "Distribution timing mismatch",
            "detail": (
                "Observed views ({observed}) sit {delta}% from the {scope} "
                "median ({baseline}, n={n}); publish-hour differences are a "
                "plausible co-factor, not a proven cause."
            ),
            "alternatives": [
                "Topic interest cycle differs for this subject",
                "Competing releases in the same window",
            ],
            "association_only": True,
        },
    ],
    ("views", "above"): [
        {
            "title": "Outlier distribution event",
            "detail": (
                "Views are {delta}% above the {scope} median — check traffic "
                "sources before treating this as a repeatable pattern."
            ),
            "alternatives": [
                "External share spike outside NEURO's channels",
                "Platform recommendation-test pickup",
            ],
            "association_only": True,
        },
    ],
    ("engagement_rate", "below"): [
        {
            "title": "Audience interaction weaker than norm",
            "detail": (
                "Engagement rate is {delta}% vs the {scope} median; "
                "consider whether the call-to-action matches viewer intent."
            ),
            "alternatives": [
                "Audience composition differs (new vs returning viewers)",
                "Comment sentiment driven by topic, not format",
            ],
            "association_only": True,
        },
    ],
    ("retention", "below"): [
        {
            "title": "Retention curve below similar-length norm",
            "detail": (
                "Retention at sampled points is below the relative "
                "performance median; inspect the largest drop segment "
                "(mapped to scenes/narration in the Audience screen)."
            ),
            "alternatives": [
                "Opening pacing mismatch for this audience",
                "Chapter structure differs from comparable videos",
            ],
            "association_only": True,
        },
    ],
    ("followers", "below"): [
        {
            "title": "Audience growth soft relative to norm",
            "detail": ("Follower/subscription movement is below the {scope} median for {metric}."),
            "alternatives": [
                "Follower base already saturated for this niche",
                "Platform-wide seasonal slowdown",
            ],
            "association_only": True,
        },
    ],
}


def _template_group(metric_key: str, direction: str) -> str:
    for prefix in (
        "engagement_rate",
        "retention",
        "followers",
        "subscribers",
        "views",
    ):
        if metric_key.startswith(prefix) or prefix in metric_key:
            return prefix
    return "views"


def build_hypotheses(
    *,
    metric_key: str,
    classification: str,
    observed: float,
    baseline_median: float | None,
    delta_pct: float | None,
    scope: str,
    sample_size: int,
    confidence: float,
) -> list[dict[str, Any]]:
    if classification in ("insufficient_data", "within_baseline_range"):
        return [
            {
                "title": "No significant deviation detected",
                "detail": (
                    f"{metric_key} ({observed}) is within the normal range "
                    f"of the {scope} baseline — no intervention indicated."
                ),
                "alternatives": [],
                "confidence": confidence,
                "association_only": True,
            }
        ]
    direction = "above" if "above" in classification else "below"
    group = _template_group(metric_key, direction)
    templates = _TEMPLATES.get((group, direction)) or _TEMPLATES.get(("views", direction), [])
    delta_text = f"{delta_pct:+.1f}%" if delta_pct is not None else "n/a"
    out: list[dict[str, Any]] = []
    for template in templates:
        detail = template["detail"].format(
            scope=scope,
            metric=metric_key,
            observed=observed,
            baseline=baseline_median if baseline_median is not None else "n/a",
            delta=delta_text,
            n=sample_size,
        )
        out.append(
            {
                "title": template["title"],
                "detail": detail,
                "alternatives": list(template["alternatives"]),
                "confidence": confidence,
                "association_only": template["association_only"],
                "evidence": {
                    "observed": observed,
                    "baseline_median": baseline_median,
                    "delta_pct": delta_pct,
                    "baseline_sample_size": sample_size,
                    "metric": metric_key,
                    "scope": scope,
                },
            }
        )
    return out


async def _maybe_interpret(settings: Settings, diagnostic: AnalyticsDiagnostic) -> None:
    """Optional LLM restatement of computed numbers (never math).

    Uses the established ProviderRegistry/LLMRouter stack; any failure is
    swallowed because interpretation is best-effort decoration on top of
    deterministic diagnostics.
    """
    if not settings.analytics_llm_interpretation_enabled:
        return
    prompt = (
        "You are summarising ALREADY-COMPUTED analytics numbers for an "
        "operator. Do not compute, estimate, or invent any number. Do not "
        "promise outcomes. Two sentences max.\n"
        f"metric={diagnostic.metric_key} "
        f"observed={diagnostic.observed_value} "
        f"baseline_median={diagnostic.baseline_median} "
        f"delta_pct={diagnostic.delta_pct} "
        f"classification={diagnostic.classification} "
        f"confidence={diagnostic.confidence}"
    )
    registry = None
    try:
        from app.services.llm.base import LLMMessage, LLMRequest
        from app.services.llm.registry import build_provider_registry
        from app.services.llm.retry import LLMRouter

        registry = build_provider_registry(settings)
        router = LLMRouter(registry=registry, max_retries=1, retry_backoff_seconds=0.5)
        request = LLMRequest(
            messages=(LLMMessage(role="user", content=prompt),),
            purpose="analytics_interpretation",
            max_output_tokens=160,
        )
        response = await asyncio.wait_for(router.generate(request), timeout=15)
        text = (response.content or "").strip()
        if text:
            diagnostic.hypotheses = list(diagnostic.hypotheses) + [
                {
                    "title": "AI interpretation (numbers only)",
                    "detail": text,
                    "alternatives": [],
                    "confidence": diagnostic.confidence,
                    "association_only": True,
                    "evidence": "restates computed values only",
                }
            ]
    except TimeoutError:  # noqa: BLE001 — optional path
        return
    except Exception:  # noqa: BLE001 — optional path
        return
    finally:
        if registry is not None:
            import contextlib

            with contextlib.suppress(Exception):
                await registry.close()


async def latest_value(
    session: AsyncSession,
    *,
    platform: str,
    metric_key: str,
    content_ref: str | None = None,
    account_ref: str | None = None,
) -> tuple[float | None, int]:
    """Latest windowed value + how many observations back it (count)."""
    stmt = select(AnalyticsNormalisedObservation).where(
        AnalyticsNormalisedObservation.platform == platform,
        AnalyticsNormalisedObservation.metric_key == metric_key,
    )
    if content_ref:
        stmt = stmt.where(AnalyticsNormalisedObservation.content_ref == content_ref)
    if account_ref:
        stmt = stmt.where(AnalyticsNormalisedObservation.account_ref == account_ref)
    rows = (
        (await session.execute(stmt.order_by(AnalyticsNormalisedObservation.created_at.desc())))
        .scalars()
        .all()
    )
    if not rows:
        return None, 0
    # Latest non-null value (values are non-null by construction).
    return rows[0].value, len(rows)


async def diagnose(
    session: AsyncSession,
    *,
    settings: Settings,
    target_type: str,
    target_ref: str,
    platform: str,
    metric_key: str,
    account_ref: str | None = None,
    window_label: str = "7d",
    persist: bool = True,
) -> AnalyticsDiagnostic | None:
    """Build (and optionally persist) one diagnostic."""
    observed, count = await latest_value(
        session,
        platform=platform,
        metric_key=metric_key,
        content_ref=target_ref if target_type == "content" else None,
        account_ref=target_ref if target_type == "account" else None,
    )
    if observed is None:
        observed2, count2 = await latest_value(
            session,
            platform=platform,
            metric_key=metric_key,
            account_ref=account_ref,
        )
        observed, count = observed2, count2
    if observed is None:
        return None

    baseline = await best_baseline_for(
        session,
        platform=platform,
        metric_key=metric_key,
        account_ref=account_ref,
        window_label=window_label,
    )
    baseline_median = baseline.median if baseline else None
    baseline_sample = baseline.sample_size if baseline else 0
    delta = stats.relative_delta(observed, baseline_median)
    classification = classify_delta(delta)
    confidence = confidence_for(
        observation_count=count,
        baseline_sample=baseline_sample,
        min_sample=settings.analytics_min_sample_size,
    )
    scope = (
        f"channel:{account_ref}"
        if account_ref and baseline and baseline.scope == "channel"
        else f"platform:{platform}"
    )
    hypotheses = build_hypotheses(
        metric_key=metric_key,
        classification=classification,
        observed=observed,
        baseline_median=baseline_median,
        delta_pct=delta,
        scope=scope,
        sample_size=baseline_sample,
        confidence=confidence,
    )
    evidence = [
        {
            "metric": metric_key,
            "observed": observed,
            "observations_used": count,
            "baseline_id": baseline.id if baseline else None,
            "baseline_median": baseline_median,
            "baseline_sample_size": baseline_sample,
            "baseline_min_sample_met": baseline.min_sample_met if baseline else False,
            "delta_pct": delta,
            "classification": classification,
            "computed_at": datetime.now(UTC).isoformat(),
        }
    ]
    diagnostic = AnalyticsDiagnostic(
        id=(f"diag-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}"),
        target_type=target_type,
        target_ref=target_ref,
        platform=platform,
        metric_key=metric_key,
        observed_value=observed,
        baseline_id=baseline.id if baseline else None,
        baseline_median=baseline_median,
        delta_pct=delta,
        classification=classification,
        confidence=confidence,
        hypotheses=hypotheses,
        evidence=evidence,
        agent_version="1.0.0",
    )
    await _maybe_interpret(settings, diagnostic)
    if persist:
        session.add(diagnostic)
        await session.commit()
    return diagnostic


async def diagnose_content_batch(
    session: AsyncSession,
    *,
    settings: Settings,
    platform: str,
    content_refs: list[str],
    metric_keys: list[str],
    account_ref: str | None = None,
    window_label: str = "7d",
) -> list[AnalyticsDiagnostic]:
    out: list[AnalyticsDiagnostic] = []
    for content_ref in content_refs:
        for metric_key in metric_keys:
            diagnostic = await diagnose(
                session,
                settings=settings,
                target_type="content",
                target_ref=content_ref,
                platform=platform,
                metric_key=metric_key,
                account_ref=account_ref,
                window_label=window_label,
            )
            if diagnostic is not None:
                out.append(diagnostic)
    return out
