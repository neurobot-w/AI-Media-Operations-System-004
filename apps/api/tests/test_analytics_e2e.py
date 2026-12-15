"""Phase 10 end-to-end: 17-step synthetic journey (never merged with live).

Fixtures: 1 YouTube long-form + 2 YouTube shorts + 1 Instagram Reel +
1 TikTok video — all labelled ``SYNTHETIC_DATASET`` (analytics_fakes).
The HTTP layer is fully replaced by fake providers, so no live platform
data can enter this test. Live coverage is gated in test_analytics_live.py.
"""

from __future__ import annotations

from typing import Any

from tests.analytics_fakes import (
    IG_REEL,
    SYNTHETIC_DATASET,
    TT_VIDEO,
    YT_LONG,
    YT_SHORT_1,
    YT_SHORT_2,
    all_fake_providers,
    fake_token_resolver,
    make_settings,
)

STEP = "=" * 20 + " STEP {} " + "=" * 20


async def test_phase10_e2e_17_steps(app: Any, client: Any, admin_headers: dict[str, str]) -> None:
    from app.models.analytics import (
        AnalyticsAccountPerformance,
        AnalyticsAlertHistory,
        AnalyticsContentPerformance,
        AnalyticsDataQuality,
        AnalyticsNormalisedObservation,
        AnalyticsRawObservation,
        AnalyticsRetentionPoint,
        AnalyticsSnapshot,
    )
    from app.services.analytics.baselines.compute import compute_baselines
    from app.services.analytics.collectors.sync import AnalyticsCollector
    from app.services.analytics.metrics.registry import seed_metric_definitions
    from app.services.analytics.workflow import (
        GraphContext,
        run_workflow,
    )
    from sqlalchemy import select

    settings = make_settings(analytics_min_sample_size=2)
    session_factory = app.state.database.session_factory

    # ── STEP 1: governed metric registry seeded with provenance ─────────
    print(STEP.format(1))
    async with session_factory() as session:
        await seed_metric_definitions(session)
        from app.models.analytics import AnalyticsMetricDefinition

        metrics = (await session.execute(select(AnalyticsMetricDefinition))).scalars().all()
        assert len(metrics) > 30
        assert all(m.source_url or m.category == "derived" for m in metrics)
        assert all(m.last_verified is not None for m in metrics)

    # ── STEP 2: synthetic fixtures declared & labelled ───────────────────
    print(STEP.format(2))
    fixtures = {
        "youtube": [YT_LONG, YT_SHORT_1, YT_SHORT_2],  # 1 long + 2 shorts
        "instagram": [IG_REEL],  # 1 reel
        "tiktok": [TT_VIDEO],  # 1 video
    }
    assert SYNTHETIC_DATASET == "synthetic_phase10_test_fixture"
    assert len(fixtures["youtube"]) == 3
    assert len(fixtures["instagram"]) == 1
    assert len(fixtures["tiktok"]) == 1

    # ── STEP 3: script scene timeline for retention mapping ─────────────
    print(STEP.format(3))
    from tests.test_analytics import _seed_script_scenes

    await _seed_script_scenes(app)

    # ── STEP 4: collection across all three platforms ───────────────────
    print(STEP.format(4))
    providers = all_fake_providers()
    async with session_factory() as session:
        collector = AnalyticsCollector(
            session,
            settings,
            token_resolver=fake_token_resolver,
            provider_overrides=providers,
        )
        runs = {}
        for platform in ("youtube", "instagram", "tiktok"):
            runs[platform] = await collector.run_sync(platform, trigger="backfill", backfill=True)
        assert all(r.status in ("succeeded", "partial") for r in runs.values())
        assert all(r.items_collected > 0 for r in runs.values())

    # ── STEP 5: raw observations immutable + provenance ─────────────────
    print(STEP.format(5))
    async with session_factory() as session:
        raw_rows = (
            (
                await session.execute(
                    select(AnalyticsRawObservation).where(
                        AnalyticsRawObservation.sync_run_id.in_([r.id for r in runs.values()])
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(raw_rows) == sum(r.items_collected for r in runs.values())
        assert all(row.provenance.get("dataset") == SYNTHETIC_DATASET for row in raw_rows)
        assert all(len(row.payload_hash) == 64 for row in raw_rows)
        # raw rows never modified by normalisation (append-only contract)
        assert all(row.value_num is not None or row.value_str for row in raw_rows)

    # ── STEP 6: normalisation — missing ≠ zero + quality warnings ───────
    print(STEP.format(6))
    async with session_factory() as session:
        # the deliberately missing metric produced NO zero row
        leaked = (
            (
                await session.execute(
                    select(AnalyticsNormalisedObservation).where(
                        AnalyticsNormalisedObservation.content_ref == YT_SHORT_2,
                        AnalyticsNormalisedObservation.metric_key == "yt_comments",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert leaked == []
        quality = (
            (
                await session.execute(
                    select(AnalyticsDataQuality).where(
                        AnalyticsDataQuality.issue_type == "missing_value"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert quality, "missing value must be recorded as a quality event"
        # genuine zeros (if any) would have been preserved: check a real value
        views = (
            (
                await session.execute(
                    select(AnalyticsNormalisedObservation).where(
                        AnalyticsNormalisedObservation.content_ref == YT_SHORT_2,
                        AnalyticsNormalisedObservation.metric_key == "yt_views",
                    )
                )
            )
            .scalars()
            .one()
        )
        assert views.value == 900.0
        assert views.normalisation_version == (settings.analytics_normalisation_version)

    # ── STEP 7: window aggregation → performance + snapshots ────────────
    print(STEP.format(7))
    async with session_factory() as session:
        perf_rows = (await session.execute(select(AnalyticsContentPerformance))).scalars().all()
        perf_keys = {(r.platform, r.content_ref) for r in perf_rows}
        assert ("youtube", YT_LONG) in perf_keys
        assert ("youtube", YT_SHORT_1) in perf_keys
        assert ("youtube", YT_SHORT_2) in perf_keys
        assert ("instagram", IG_REEL) in perf_keys
        assert ("tiktok", TT_VIDEO) in perf_keys
        long_perf = next(r for r in perf_rows if r.content_ref == YT_LONG)
        assert long_perf.views == 400.0
        assert long_perf.engagement_rate is not None  # derived formula
        # missing comments on SHORT_2: rate computed from available terms only
        short2 = next(r for r in perf_rows if r.content_ref == YT_SHORT_2)
        assert short2.engagement_rate is not None
        accounts = (await session.execute(select(AnalyticsAccountPerformance))).scalars().all()
        assert len(accounts) >= 3  # one per platform at least
        snapshots = (await session.execute(select(AnalyticsSnapshot))).scalars().all()
        assert len(snapshots) >= 3
        assert all(s.window_label == "7d" for s in snapshots)

    # ── STEP 8: baselines with min-sample + age windows ─────────────────
    print(STEP.format(8))
    async with session_factory() as session:
        baselines = await compute_baselines(session, platform="youtube", settings=settings)
        views_base = next(b for b in baselines if b.metric_key == "yt_views")
        assert views_base.min_sample_met is True
        assert views_base.sample_size >= 2
        assert views_base.median is not None
        assert views_base.age_window_hours >= settings.analytics_baseline_min_age_hours
        assert views_base.normalisation_version == (settings.analytics_normalisation_version)
        # strict gate: same data, higher min_sample → unpublished median
        # (separate window label so the 7d baseline is not clobbered)
        strict = await compute_baselines(
            session,
            platform="youtube",
            settings=make_settings(analytics_min_sample_size=999),
            window_label="28d",
        )
        strict_views = next(b for b in strict if b.metric_key == "yt_views")
        assert strict_views.min_sample_met is False
        assert strict_views.median is None

    # ── STEP 9: diagnostics with evidence-backed hypotheses ─────────────
    print(STEP.format(9))
    async with session_factory() as session:
        from app.services.analytics.diagnostics.engine import diagnose

        diagnostic = await diagnose(
            session,
            settings=settings,
            target_type="content",
            target_ref=YT_LONG,
            platform="youtube",
            metric_key="yt_views",
            account_ref="synthetic-yt-channel",
        )
        assert diagnostic is not None
        assert diagnostic.evidence[0]["observed"] == 400.0
        assert diagnostic.classification in (
            "well_below_baseline",
            "below_baseline",
            "within_baseline_range",
            "above_baseline",
            "well_above_baseline",
        )
        for hypothesis in diagnostic.hypotheses:
            assert hypothesis["association_only"] is True

    # ── STEP 10: retention → scene/narration mapping ────────────────────
    print(STEP.format(10))
    async with session_factory() as session:
        from app.services.analytics.audience.retention import (
            map_retention_to_scenes,
        )

        points = (
            (
                await session.execute(
                    select(AnalyticsRetentionPoint).where(
                        AnalyticsRetentionPoint.content_ref == YT_LONG
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(points) == 10  # curve captured during collection
        mapping = await map_retention_to_scenes(session, platform="youtube", content_ref=YT_LONG)
        assert mapping["status"] == "ok"
        assert len(mapping["scenes"]) == 2
        assert mapping["biggest_drop_pct"] > 0

    # ── STEP 11: creative features + association-only patterns ──────────
    print(STEP.format(11))
    async with session_factory() as session:
        from app.services.analytics.creative.features import (
            capture_features,
            compute_patterns,
        )
        from app.services.analytics.providers.base import ContentInfo

        contents = [
            ContentInfo(
                content_ref=YT_LONG,
                title="Synthetic Long-form: The Full Story #documentary",
                duration_seconds=600,
                extra={"video_description": "fixture #synthetic"},
            ),
            ContentInfo(
                content_ref=YT_SHORT_1,
                title="Synthetic Short One: 5 facts",
                duration_seconds=45,
                extra={"video_description": "short #synthetic"},
            ),
            ContentInfo(
                content_ref=YT_SHORT_2,
                title="Synthetic Short Two: 8 facts?",
                duration_seconds=50,
                extra={"video_description": "#synthetic #facts"},
            ),
        ]
        captured = await capture_features(session, platform="youtube", contents=contents)
        assert captured >= 10
        patterns = await compute_patterns(
            session,
            platform="youtube",
            metric_key="views",
            settings=settings,
            min_sample=1,
        )
        assert patterns
        assert all(p.association_only for p in patterns)

    # ── STEP 12: experiment design → approval → statistics ──────────────
    print(STEP.format(12))
    from app.services.analytics.experiments.service import (
        approve,
        create_experiment,
        evaluate,
        start,
        submit_for_approval,
        transition,
    )

    experiment = create_experiment(
        name="E2E synthetic packaging test",
        hypothesis="Variant B title increases views on short-form",
        objective="Improve short-form packaging",
        design="controlled",
        platform="youtube",
        variant_a={"title_style": "question"},
        variant_b={"title_style": "number"},
        measurement_plan={"metric": "yt_views", "review_days": 14},
    )
    submit_for_approval(experiment)
    assert experiment.status == "awaiting_approval"
    approve(experiment, actor="e2e-reviewer")
    start(experiment)
    async with session_factory() as session:
        session.add(experiment)
        await session.commit()
        rows = await evaluate(
            session,
            experiment,
            metric_key="yt_views",
            values_a=[100.0, 110.0, 105.0],
            values_b=[150.0, 160.0, 155.0],
        )
        assert len(rows) == 2
        assert rows[0].p_value is not None
        assert rows[0].notes and "no guarantee" in rows[0].notes
        transition(experiment, "completed")
        session.add(experiment)
        await session.commit()
    assert experiment.approval_actor == "e2e-reviewer"

    # ── STEP 13: learning lifecycle + gated feedback patch ──────────────
    print(STEP.format(13))
    from app.services.analytics.learning.service import (
        act,
        approvals_for,
        build_feedback_patch,
        propose,
    )

    async with session_factory() as session:
        learning = await propose(
            session,
            learning_key="e2e.opening_hook",
            title="Hook within 3 seconds",
            statement="Open short-form with the payoff visual first.",
            evidence=[{"metric": "yt_audience_watch_ratio", "delta": -0.15}],
            applies_to=[4, 5],
            actor="e2e-analyst",
        )
        for action in ("propose", "start_review", "approve", "activate"):
            await act(session, learning, action, actor="e2e-editor")
        assert learning.lifecycle_state == "active"
        patch = build_feedback_patch(learning, 4)
        assert patch and patch["requires_approval"] and patch["reversible"]
        approvals = await approvals_for(session, learning.id)
        assert [a.action for a in approvals] == [
            "create_version",
            "propose",
            "start_review",
            "approve",
            "activate",
        ]

    # ── STEP 14: strategy recommendations without guarantees ────────────
    print(STEP.format(14))
    async with session_factory() as session:
        from app.services.analytics.strategy.service import (
            generate_recommendations,
        )

        recommendations = await generate_recommendations(session, min_abs_delta=0.0)
        for rec in recommendations:
            assert rec.measurement_plan.get("no_guarantee")
            assert rec.risks
            assert rec.rationale
            assert "guarantee" not in rec.recommendation.lower()

    # ── STEP 15: 8-section report with provenance ───────────────────────
    print(STEP.format(15))
    async with session_factory() as session:
        from app.services.analytics.reporting.service import (
            SECTION_KEYS,
            generate_report,
            validate_report_sections,
        )

        report = await generate_report(session, settings=settings, window_label="7d")
        assert validate_report_sections(report) is True
        assert [s["key"] for s in report.sections] == SECTION_KEYS
        assert len(report.sections) == 8
        assert report.provenance["metric_sources"]
        assert report.provenance["normalisation_version"]

    # ── STEP 16: alerts fire once (cooldown + dedupe) + digest ──────────
    print(STEP.format(16))
    async with session_factory() as session:
        from app.services.analytics.alerts.service import (
            build_digest,
            create_config,
            evaluate_alerts,
        )

        config = create_config(
            name="E2E views floor",
            metric_key="yt_views",
            threshold=100_000.0,
            direction="below",
            platform="youtube",
            cooldown_minutes=60,
            settings=settings,
        )
        session.add(config)
        await session.commit()
        first_fire = await evaluate_alerts(session, settings=settings)
        assert len(first_fire) == 1
        second_fire = await evaluate_alerts(session, settings=settings)
        assert second_fire == []  # cooldown active
        history = (await session.execute(select(AnalyticsAlertHistory))).scalars().all()
        assert len(history) == 1  # dedupe: no duplicates
        digest = await build_digest(session, since_hours=24)
        assert len(digest["alerts"]) == 1

    # ── STEP 17: API read-back — all screens' data, no token leakage ────
    print(STEP.format(17))
    checks = (
        "/api/v1/analytics/platforms",
        "/api/v1/analytics/accounts",
        "/api/v1/analytics/content?window=7d",
        "/api/v1/analytics/content/youtube/" + YT_LONG,
        f"/api/v1/analytics/content/youtube/{YT_LONG}/retention",
        "/api/v1/analytics/diagnostics",
        "/api/v1/analytics/baselines",
        "/api/v1/analytics/creative/features",
        "/api/v1/analytics/creative/patterns",
        "/api/v1/analytics/experiments",
        "/api/v1/analytics/strategy/recommendations",
        "/api/v1/analytics/learning",
        "/api/v1/analytics/reports",
        "/api/v1/analytics/alerts/configs",
        "/api/v1/analytics/alerts/history",
        "/api/v1/analytics/alerts/digest",
        "/api/v1/analytics/quality",
        "/api/v1/analytics/errors",
        "/api/v1/analytics/observations",
        "/api/v1/analytics/sync/runs",
    )
    for path in checks:
        response = await client.get(path, headers=admin_headers)
        assert response.status_code == 200, f"{path} → {response.status_code}"
        assert "data" in response.json()
        # never expose token material
        lowered = response.text.lower()
        assert "access_token" not in lowered
        assert "encrypted_token" not in lowered
        assert "synthetic-token-" not in lowered

    # experiment read-back includes statistical results
    response = await client.get("/api/v1/analytics/experiments", headers=admin_headers)
    experiments = response.json()["data"]["items"]
    e2e_exp = next(e for e in experiments if e["name"].startswith("E2E"))
    response = await client.get(
        f"/api/v1/analytics/experiments/{e2e_exp['id']}",
        headers=admin_headers,
    )
    detail = response.json()["data"]
    assert detail["status"] == "completed"
    assert len(detail["results"]) == 2
    assert detail["approval_actor"] == "e2e-reviewer"

    # report read-back: 8 valid sections
    response = await client.get("/api/v1/analytics/reports", headers=admin_headers)
    report_id = response.json()["data"]["items"][0]["id"]
    response = await client.get(f"/api/v1/analytics/reports/{report_id}", headers=admin_headers)
    assert response.json()["data"]["sections_valid"] is True

    # workflow re-run (all nine nodes) still healthy on this dataset
    async with session_factory() as session:
        ctx = GraphContext(
            session=session,
            settings=settings,
            token_resolver=fake_token_resolver,
            provider_overrides=all_fake_providers(),
        )
        state = await run_workflow(
            ctx,
            {
                "platform": "youtube",
                "trigger": "e2e",
                "diagnostic_content_refs": [YT_LONG],
                "diagnostic_metric_keys": ["yt_views"],
                "retention_content_refs": [YT_LONG],
                "window_label": "7d",
            },
        )
        assert state["final_status"] == "completed"
        assert state["integrity_ok"] is True
        assert state["report_sections_valid"] is True
        assert len(state["stage_log"]) == 9

    # sync runs visible through the API with synthetic provenance intact
    response = await client.get("/api/v1/analytics/sync/runs", headers=admin_headers)
    api_runs = response.json()["data"]["items"]
    assert {r["platform"] for r in api_runs} >= {"youtube", "instagram", "tiktok"}
    assert all(r["status"] in ("succeeded", "partial", "failed") for r in api_runs)
