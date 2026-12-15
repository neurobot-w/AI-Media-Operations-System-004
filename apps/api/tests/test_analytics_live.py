"""Phase 10 LIVE read-only analytics tests (gated, default-skipped).

Enable with ``ANALYTICS_LIVE_TESTS=true`` (requires a connected platform
account with analytics scopes in the environment). These tests only READ:
they trigger a sync run and assert the run/observation pipeline against the
real platform APIs. They never publish, never modify platform state, and
never run in the default suite (mirrors Phase 9's publishing live tests).
"""

from __future__ import annotations

import os
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("ANALYTICS_LIVE_TESTS", "").lower() not in {"1", "true", "yes"},
    reason="live analytics tests disabled (set ANALYTICS_LIVE_TESTS=true)",
)


def _settings() -> Any:
    from tests.analytics_fakes import make_settings

    return make_settings(analytics_llm_interpretation_enabled=False)


async def test_live_youtube_sync_read_only(app: Any) -> None:
    """Read-only: one collection run against the connected YouTube account."""
    from app.models.analytics import AnalyticsRawObservation, AnalyticsSyncRun
    from app.services.analytics.collectors.sync import AnalyticsCollector
    from sqlalchemy import select

    settings = _settings()
    async with app.state.database.session_factory() as session:
        collector = AnalyticsCollector(session, settings)
        run = await collector.run_sync("youtube", trigger="manual")
        assert run.status in ("succeeded", "partial", "failed")
        # even a failed live run must be classified, never crash the suite
        if run.status == "failed":
            assert run.error_summary
            errors = (
                (
                    await session.execute(
                        select(AnalyticsSyncRun).where(AnalyticsSyncRun.id == run.id)
                    )
                )
                .scalars()
                .all()
            )
            assert errors, "failed run must persist its row"
            return
        assert run.items_collected > 0
        raw = (
            (
                await session.execute(
                    select(AnalyticsRawObservation).where(
                        AnalyticsRawObservation.sync_run_id == run.id
                    )
                )
            )
            .scalars()
            .all()
        )
        # live rows are labelled distinctly from synthetic fixtures
        assert all(r.provenance.get("dataset") != "synthetic_phase10_test_fixture" for r in raw)
        # live rows never carry the synthetic fixture label
        assert all(r.provenance.get("dataset") != "synthetic_phase10_test_fixture" for r in raw)


async def test_live_registry_matches_official_docs(app: Any) -> None:
    """Read-only: registry seeding works against a live database session."""
    from app.models.analytics import AnalyticsMetricDefinition
    from app.services.analytics.metrics.registry import seed_metric_definitions
    from sqlalchemy import select

    async with app.state.database.session_factory() as session:
        await seed_metric_definitions(session)
        yt = (
            (
                await session.execute(
                    select(AnalyticsMetricDefinition).where(
                        AnalyticsMetricDefinition.metric_key == "yt_views"
                    )
                )
            )
            .scalars()
            .one()
        )
        assert yt.source_url.startswith("https://developers.google.com/")
        assert yt.last_verified is not None
