"""Phase 10 core tests — metric governance, statistics, normalisation,
baselines, diagnostics, retention, creative, experiments, strategy,
learning, reporting, alerts, nine-node workflow, and API surface.

Deterministic: no network, no LLM (interpretation disabled), synthetic
fixtures only (see analytics_fakes.SYNTHETIC_DATASET).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from app.models.analytics import (
    AnalyticsDataQuality,
    AnalyticsNormalisedObservation,
    AnalyticsRetentionPoint,
)
from app.services.analytics.baselines import stats
from app.services.analytics.metrics.registry import (
    derived_formulas,
    metric_seed_keys,
    seed_metric_definitions,
)

from tests.analytics_fakes import (
    IG_REEL,
    SYNTHETIC_DATASET,
    WINDOW_END,
    WINDOW_START,
    YT_CONTENT,
    YT_LONG,
    YT_SHORT_1,
    YT_SHORT_2,
    all_fake_providers,
    fake_token_resolver,
    make_settings,
)


# ─────────────────────────────────────────────────────────────────────────
# Metric registry & governance
# ─────────────────────────────────────────────────────────────────────────
async def test_seed_metric_definitions_is_idempotent(database: Any) -> None:
    async with database.session_factory() as session:
        first = await seed_metric_definitions(session)
        second = await seed_metric_definitions(session)
        assert first > 30
        assert second == 0  # no duplicates on re-seed


async def test_registry_has_sources_and_verification_dates(
    database: Any,
) -> None:
    async with database.session_factory() as session:
        await seed_metric_definitions(session)
        from app.models.analytics import AnalyticsMetricDefinition
        from sqlalchemy import select

        rows = (await session.execute(select(AnalyticsMetricDefinition))).scalars().all()
        by_key = {r.metric_key: r for r in rows}
        # core platform metrics carry official source URLs + verified date
        for key in ("yt_views", "ig_views", "tt_views"):
            assert by_key[key].source_url.startswith("https://")
            assert by_key[key].last_verified is not None
        # categories are from the governed set
        from app.models.analytics import METRIC_CATEGORIES

        assert all(r.category in METRIC_CATEGORIES for r in rows)
        # honest availability: retention curves for IG/TT are unavailable
        assert by_key["ig_retention_curve"].availability == "unavailable"
        assert by_key["tt_retention_curve"].availability == "unavailable"
        assert by_key["ig_impressions"].availability == "deprecated"


async def test_registry_capabilities_include_research_api_forbidden(
    database: Any,
) -> None:
    async with database.session_factory() as session:
        await seed_metric_definitions(session)
        from app.models.analytics import AnalyticsPlatformCapability
        from sqlalchemy import select

        rows = (
            (
                await session.execute(
                    select(AnalyticsPlatformCapability).where(
                        AnalyticsPlatformCapability.platform == "tiktok"
                    )
                )
            )
            .scalars()
            .all()
        )
        by_key = {r.capability_key: r for r in rows}
        assert "research_api" in by_key
        assert by_key["research_api"].supported is False
        assert "FORBIDDEN" in by_key["research_api"].detail


def test_derived_formulas_are_documented() -> None:
    formulas = derived_formulas()
    assert "engagement_rate_percent" in formulas
    assert "/ views * 100" in formulas["engagement_rate_percent"]
    assert len(metric_seed_keys()) > 30


# ─────────────────────────────────────────────────────────────────────────
# Deterministic statistics
# ─────────────────────────────────────────────────────────────────────────
def test_percentile_and_median_linear_interpolation() -> None:
    values = [1.0, 2.0, 3.0, 4.0]
    assert stats.median(values) == 2.5
    assert stats.percentile(values, 0) == 1.0
    assert stats.percentile(values, 100) == 4.0
    assert stats.percentile([], 50) is None


def test_mean_ci95_and_summary() -> None:
    values = [10.0, 12.0, 14.0, 11.0, 13.0]
    summary = stats.summary(values)
    assert summary["sample_size"] == 5
    assert summary["median"] == 12.0
    assert summary["ci95_low"] < 12.0 < summary["ci95_high"]


def test_outlier_flags_modified_zscore() -> None:
    values = [10.0, 11.0, 9.0, 10.5, 100.0]
    flags = stats.outlier_flags(values)
    assert flags == [False, False, False, False, True]


def test_two_proportion_z_test_known_shape() -> None:
    result = stats.two_proportion_z_test(80, 100, 50, 100)
    assert result["p_value"] is not None and result["p_value"] < 0.001
    equal = stats.two_proportion_z_test(50, 100, 50, 100)
    assert equal["p_value"] == pytest.approx(1.0)


def test_mean_difference_test_and_correlation() -> None:
    a = [10.0, 11.0, 12.0, 10.5, 11.5]
    b = [20.0, 21.0, 19.0, 20.5, 20.0]
    result = stats.mean_difference_test(a, b)
    assert result["difference"] is not None and result["difference"] < 0
    assert result["p_value"] is not None and result["p_value"] < 0.01
    r = stats.pearson_correlation([1, 2, 3, 4], [2, 4, 6, 8])
    assert r == pytest.approx(1.0)
    assert stats.relative_delta(150, 100) == pytest.approx(50.0)
    assert stats.relative_delta(10, 0) is None


# ─────────────────────────────────────────────────────────────────────────
# Normalisation: missing ≠ zero, registry enforcement, validation
# ─────────────────────────────────────────────────────────────────────────
async def _seed_and_collect(database: Any) -> tuple[Any, Any]:
    from app.services.analytics.collectors.sync import AnalyticsCollector

    settings = make_settings()
    async with database.session_factory() as session:
        await seed_metric_definitions(session)
        collector = AnalyticsCollector(
            session,
            settings,
            token_resolver=fake_token_resolver,
            provider_overrides=all_fake_providers(),
        )
        run = await collector.run_sync("youtube", trigger="manual")
        return session, run


async def test_collection_produces_raw_and_normalised_rows(
    database: Any,
) -> None:
    session, run = await _seed_and_collect(database)
    try:
        assert run.status in ("succeeded", "partial")
        assert run.items_collected > 10
        raw = (
            (
                await session.execute(
                    __import__("sqlalchemy")
                    .select(
                        __import__(
                            "app.models.analytics", fromlist=["AnalyticsRawObservation"]
                        ).AnalyticsRawObservation
                    )
                    .where(
                        __import__(
                            "app.models.analytics", fromlist=["AnalyticsRawObservation"]
                        ).AnalyticsRawObservation.sync_run_id
                        == run.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(raw) == run.items_collected
        # provenance carries the synthetic label on every raw row
        assert all(r.provenance.get("dataset") == SYNTHETIC_DATASET for r in raw)
        # raw rows store payload hashes (integrity)
        assert all(len(r.payload_hash) == 64 for r in raw)
    finally:
        await session.close()


async def test_missing_value_never_becomes_zero(database: Any) -> None:
    session, run = await _seed_and_collect(database)
    try:
        from sqlalchemy import select

        # YT_SHORT_2 comments is None in the fixture.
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
        assert leaked == []  # no zero row fabricated
        quality = (
            (
                await session.execute(
                    select(AnalyticsDataQuality).where(
                        AnalyticsDataQuality.issue_type == "missing_value",
                        AnalyticsDataQuality.scope_ref.contains(YT_SHORT_2),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert quality, "missing value must raise a data-quality warning"
        assert "NOT zero" in quality[0].detail
        # but a genuine value did normalise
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
            .first()
        )
        assert views is not None and views.value == 900.0
    finally:
        await session.close()


async def test_unknown_metric_is_rejected(database: Any) -> None:
    settings = make_settings()
    async with database.session_factory() as session:
        await seed_metric_definitions(session)
        from app.services.analytics.normalisation.engine import (
            normalise_samples,
        )
        from app.services.analytics.providers.base import MetricSample

        sample = MetricSample(
            metric_key="yt_invented_metric",
            value=42.0,
            content_ref="x",
            provenance={"dataset": SYNTHETIC_DATASET},
        )
        written = await normalise_samples(session, [sample], sync_run_id=None, settings=settings)
        assert written == 0
        quality = (
            (
                await session.execute(
                    __import__("sqlalchemy")
                    .select(AnalyticsDataQuality)
                    .where(AnalyticsDataQuality.issue_type == "unknown_metric")
                )
            )
            .scalars()
            .all()
        )
        assert quality and "cannot invent" in quality[0].detail


async def test_normalisation_dedupe_updates_not_duplicates(
    database: Any,
) -> None:
    settings = make_settings()
    async with database.session_factory() as session:
        await seed_metric_definitions(session)
        from app.services.analytics.normalisation.engine import (
            normalise_samples,
        )
        from app.services.analytics.providers.base import MetricSample

        def build() -> MetricSample:
            return MetricSample(
                metric_key="yt_views",
                value=100.0,
                content_ref="dedupe-content",
                window_start=WINDOW_START,
                window_end=WINDOW_END,
                provenance={"dataset": SYNTHETIC_DATASET},
            )

        first = await normalise_samples(session, [build()], sync_run_id=None, settings=settings)
        second = await normalise_samples(session, [build()], sync_run_id=None, settings=settings)
        assert first == 1 and second == 1
        from sqlalchemy import select

        rows = (
            (
                await session.execute(
                    select(AnalyticsNormalisedObservation).where(
                        AnalyticsNormalisedObservation.content_ref == "dedupe-content"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1


# ─────────────────────────────────────────────────────────────────────────
# Baselines
# ─────────────────────────────────────────────────────────────────────────
async def test_baseline_min_sample_gate(database: Any) -> None:
    session, _run = await _seed_and_collect(database)
    try:
        from app.services.analytics.baselines.compute import (
            compute_baselines,
        )

        settings = make_settings(analytics_min_sample_size=100)
        strict = await compute_baselines(session, platform="youtube", settings=settings)
        views = next(b for b in strict if b.metric_key == "yt_views")
        assert views.min_sample_met is False
        assert views.median is None  # not published below min sample

        lenient = await compute_baselines(
            session,
            platform="youtube",
            settings=make_settings(analytics_min_sample_size=2),
        )
        views2 = next(b for b in lenient if b.metric_key == "yt_views")
        assert views2.min_sample_met is True
        assert views2.sample_size >= 2
        assert views2.median is not None
    finally:
        await session.close()


async def test_baseline_scope_channel_preferred(database: Any) -> None:
    session, _run = await _seed_and_collect(database)
    try:
        from app.services.analytics.baselines.compute import (
            best_baseline_for,
            compute_baselines,
        )

        settings = make_settings(analytics_min_sample_size=1)
        await compute_baselines(session, platform="youtube", settings=settings, scope="platform")
        await compute_baselines(
            session,
            platform="youtube",
            settings=settings,
            scope="channel",
            scope_value="synthetic-yt-channel",
        )
        best = await best_baseline_for(
            session,
            platform="youtube",
            metric_key="yt_views",
            account_ref="synthetic-yt-channel",
        )
        assert best is not None
        assert best.scope == "channel"
    finally:
        await session.close()


# ─────────────────────────────────────────────────────────────────────────
# Diagnostics
# ─────────────────────────────────────────────────────────────────────────
def test_classify_delta_thresholds() -> None:
    from app.services.analytics.diagnostics.engine import classify_delta

    assert classify_delta(-60.0) == "well_below_baseline"
    assert classify_delta(-20.0) == "below_baseline"
    assert classify_delta(0.0) == "within_baseline_range"
    assert classify_delta(30.0) == "above_baseline"
    assert classify_delta(80.0) == "well_above_baseline"
    assert classify_delta(None) == "insufficient_data"


def test_confidence_grows_with_evidence() -> None:
    from app.services.analytics.diagnostics.engine import confidence_for

    weak = confidence_for(observation_count=1, baseline_sample=1, min_sample=5)
    strong = confidence_for(observation_count=20, baseline_sample=50, min_sample=5)
    assert weak < strong <= 0.9


async def test_diagnose_produces_evidence_backed_hypotheses(
    database: Any,
) -> None:
    session, _run = await _seed_and_collect(database)
    try:
        from app.services.analytics.baselines.compute import (
            compute_baselines,
        )
        from app.services.analytics.diagnostics.engine import diagnose

        settings = make_settings(analytics_min_sample_size=2)
        await compute_baselines(session, platform="youtube", settings=settings)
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
        assert diagnostic.evidence, "must cite actual numbers"
        evidence = diagnostic.evidence[0]
        assert evidence["observed"] == 400.0
        assert "baseline_median" in evidence
        for hypothesis in diagnostic.hypotheses:
            assert hypothesis["association_only"] is True
            assert "confidence" in hypothesis
            if hypothesis["title"] != "No significant deviation detected":
                assert hypothesis["alternatives"], "must offer alternatives"
        assert diagnostic.confidence >= 0.1
    finally:
        await session.close()


# ─────────────────────────────────────────────────────────────────────────
# Audience & retention mapping
# ─────────────────────────────────────────────────────────────────────────
async def _seed_script_scenes(app: Any) -> None:
    import uuid

    from apps.api.tests.test_storytelling import seed_ready_research_input

    proposal_id, dossier_id, _claim_id = await seed_ready_research_input(app)
    now = datetime.now(UTC)
    async with app.state.database.session_factory() as session:
        # script scene timeline (Phase 4/7 models)
        from app.models.storytelling import (
            ScriptChapter,
            ScriptProject,
            ScriptVersion,
        )

        project = ScriptProject(
            id=uuid.uuid4(),
            proposal_id=proposal_id,
            research_dossier_id=dossier_id,
            title="Synthetic retention fixture",
            status="approved",
            progress=1.0,
            config={},
            research_cutoff_at=now,
            version_number=1,
            integrity_status="PASS",
            created_at=now,
            updated_at=now,
        )
        session.add(project)
        await session.flush()
        version = ScriptVersion(
            id=uuid.uuid4(),
            project_id=project.id,
            version_number=1,
            title="Synthetic version",
        )
        session.add(version)
        await session.flush()
        chapter = ScriptChapter(
            id=uuid.uuid4(),
            version_id=version.id,
            chapter_key="synthetic-chapter",
            order_index=0,
            title="Synthetic chapter",
        )
        session.add(chapter)
        await session.flush()
        from app.models.storytelling import ScriptScene

        for i, duration in enumerate((300, 300)):
            session.add(
                ScriptScene(
                    id=uuid.uuid4(),
                    version_id=version.id,
                    chapter_id=chapter.id,
                    scene_key=f"synthetic-scene-{i}",
                    order_index=i,
                    title=f"Synthetic Scene {i + 1}",
                    purpose="test fixture",
                    narration_block_ids=[],
                    visual_intention="test",
                    visual_category="archive",
                    estimated_duration_seconds=duration,
                    claim_ids=[],
                    factual_constraints=[],
                    animation_opportunities=[],
                    transition="",
                )
            )
        await session.commit()


async def _seed_retention_points(app: Any) -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    async with app.state.database.session_factory() as session:
        for i in range(10):
            ratio = round(0.05 + i * 0.1, 2)
            session.add(
                AnalyticsRetentionPoint(
                    id=f"ret-synthetic-{i}",
                    platform="youtube",
                    content_ref=YT_LONG,
                    ratio=ratio,
                    segment_index=i,
                    audience_watch_ratio=round(0.95 - i * 0.065, 3),
                    relative_retention_performance=round(0.62 - i * 0.035, 3),
                    collected_at=now,
                )
            )
        await session.commit()


async def _seed_retention(app: Any) -> None:
    await _seed_script_scenes(app)
    await _seed_retention_points(app)


async def test_retention_maps_to_scenes_with_biggest_drop(
    app: Any,
) -> None:
    await _seed_retention(app)
    async with app.state.database.session_factory() as session:
        from app.services.analytics.audience.retention import (
            map_retention_to_scenes,
        )

        mapping = await map_retention_to_scenes(session, platform="youtube", content_ref=YT_LONG)
        assert mapping["status"] == "ok"
        assert len(mapping["scenes"]) == 2
        assert mapping["curve_points"] == 10
        # declining curve → scene 2 (later) has the bigger drop
        assert mapping["biggest_drop_scene_id"] is not None
        assert mapping["biggest_drop_pct"] > 0
        assert "causal" in mapping["note"]


async def test_retention_unavailable_when_no_curve(database: Any) -> None:
    async with database.session_factory() as session:
        from app.services.analytics.audience.retention import (
            map_retention_to_scenes,
        )

        mapping = await map_retention_to_scenes(session, platform="instagram", content_ref=IG_REEL)
        assert mapping["status"] == "unavailable"
        assert mapping["reason"] == "no_retention_curve_for_content"


# ─────────────────────────────────────────────────────────────────────────
# Creative intelligence
# ─────────────────────────────────────────────────────────────────────────
def test_extract_features_deterministic() -> None:
    from app.services.analytics.creative.features import (
        duration_bucket,
        extract_features,
    )
    from app.services.analytics.providers.base import ContentInfo

    info = ContentInfo(
        content_ref="c1",
        title="5 things you missed?",
        published_at=datetime(2026, 1, 1, 14, 30),
        duration_seconds=45,
        extra={"caption": "hello #one #two"},
    )
    features = extract_features(info, platform="youtube")
    assert features["has_question_in_title"] is True
    assert features["has_number_in_title"] is True
    assert features["hashtag_count"] == 2
    assert features["duration_bucket"] == "30-60s"
    assert features["publish_hour_utc"] == 14
    assert duration_bucket(1000) == "600s+"


async def test_creative_patterns_are_association_only(
    database: Any,
) -> None:
    session, _run = await _seed_and_collect(database)
    try:
        from app.services.analytics.creative.features import (
            capture_features,
            compute_patterns,
        )

        settings = make_settings(analytics_min_sample_size=1)
        await capture_features(session, platform="youtube", contents=YT_CONTENT)
        patterns = await compute_patterns(
            session,
            platform="youtube",
            metric_key="views",
            settings=settings,
            min_sample=1,
        )
        assert patterns, "features differ across fixture content"
        for pattern in patterns:
            assert pattern.association_only is True
            assert pattern.min_sample is not None
            assert "Association only" in pattern.evidence.get("note", "")
    finally:
        await session.close()


# ─────────────────────────────────────────────────────────────────────────
# Experiments
# ─────────────────────────────────────────────────────────────────────────
def test_experiment_lifecycle_and_approval_gate() -> None:
    from app.services.analytics.experiments.service import (
        ExperimentTransitionError,
        approve,
        create_experiment,
        start,
        submit_for_approval,
        transition,
    )

    experiment = create_experiment(
        name="Synthetic packaging test",
        hypothesis="Variant B title increases views",
        objective="Test packaging",
        design="controlled",
    )
    assert experiment.status == "draft"
    submit_for_approval(experiment)
    assert experiment.status == "awaiting_approval"
    # gate: cannot start before approval
    with pytest.raises(ExperimentTransitionError):
        start(experiment)
    approve(experiment, actor="ops-lead")
    assert experiment.approval_actor == "ops-lead"
    assert experiment.approval_at is not None
    start(experiment)
    assert experiment.status == "running"
    transition(experiment, "completed")
    assert experiment.status == "completed"
    # illegal move
    with pytest.raises(ExperimentTransitionError):
        transition(experiment, "running")


def test_experiment_reject_requires_actor() -> None:
    from app.services.analytics.experiments.service import (
        create_experiment,
        reject,
        submit_for_approval,
    )

    experiment = create_experiment(name="x", hypothesis="y", objective="z")
    submit_for_approval(experiment)
    with pytest.raises(ValueError):
        reject(experiment, actor="  ")
    reject(experiment, actor="reviewer", reason="weak hypothesis")
    assert experiment.status == "rejected"
    assert experiment.notes == "weak hypothesis"


async def test_experiment_evaluation_statistics(database: Any) -> None:
    from app.services.analytics.experiments.service import (
        approve,
        create_experiment,
        evaluate,
        start,
        submit_for_approval,
    )

    experiment = create_experiment(
        name="Synthetic A/B",
        hypothesis="B beats A",
        objective="views",
        design="observational",
    )
    submit_for_approval(experiment)
    approve(experiment, actor="human-reviewer")
    start(experiment)
    async with database.session_factory() as session:
        session.add(experiment)
        await session.commit()
        rows = await evaluate(
            session,
            experiment,
            metric_key="yt_views",
            values_a=[100.0, 110.0, 105.0, 108.0],
            values_b=[140.0, 150.0, 145.0, 148.0],
        )
        assert len(rows) == 2
        b_row = next(r for r in rows if r.variant == "b")
        a_row = next(r for r in rows if r.variant == "a")
        assert b_row.value > a_row.value
        assert b_row.ci_low is not None and b_row.ci_high is not None
        assert b_row.p_value is not None and b_row.p_value < 0.05
        assert b_row.significant is True
        # observational design labels its constraint honestly
        assert "associations, not causal" in (b_row.notes or "")


def test_experiment_interpretation_constraints() -> None:
    from app.services.analytics.experiments.service import (
        create_experiment,
        interpretation_constraints,
    )

    obs = create_experiment(name="n", hypothesis="h", objective="o", design="observational")
    constraints = interpretation_constraints(obs)
    assert constraints["causal_claims_allowed"] is False
    assert constraints["guarantees_allowed"] is False
    assert constraints["requires_approval_to_start"] is True


# ─────────────────────────────────────────────────────────────────────────
# Strategy
# ─────────────────────────────────────────────────────────────────────────
async def test_recommendations_carry_no_guarantee(database: Any) -> None:
    session, _run = await _seed_and_collect(database)
    try:
        from app.services.analytics.baselines.compute import (
            compute_baselines,
        )
        from app.services.analytics.diagnostics.engine import diagnose
        from app.services.analytics.strategy.service import (
            decide,
            generate_recommendations,
        )

        settings = make_settings(analytics_min_sample_size=2)
        await compute_baselines(session, platform="youtube", settings=settings)
        await diagnose(
            session,
            settings=settings,
            target_type="content",
            target_ref=YT_LONG,
            platform="youtube",
            metric_key="yt_views",
            account_ref="synthetic-yt-channel",
        )
        # baseline median will be near the fixture values; force spread by
        # diagnosing against a raised threshold through min_abs_delta=0
        recommendations = await generate_recommendations(session, min_abs_delta=0.0)
        for rec in recommendations:
            assert rec.measurement_plan.get("no_guarantee")
            assert rec.risks, "every recommendation states risks"
            assert rec.rationale, "must cite diagnostic evidence"
            assert 0.1 <= rec.confidence <= 0.9
            assert "guarantee" not in rec.recommendation.lower()
        if recommendations:
            rec = recommendations[0]
            decide(rec, action="accepted", actor="ops-lead")
            assert rec.status == "accepted"
            assert rec.decided_by == "ops-lead"
            with pytest.raises(ValueError):
                decide(rec, action="rejected", actor="x")
        # idempotent: second generate does not duplicate open recommendations
        again = await generate_recommendations(session, min_abs_delta=0.0)
        assert len(again) == 0
    finally:
        await session.close()


# ─────────────────────────────────────────────────────────────────────────
# Content learning: 8-state lifecycle, versioning, controlled feedback
# ─────────────────────────────────────────────────────────────────────────
async def test_learning_full_lifecycle_and_reversibility(
    database: Any,
) -> None:
    from app.services.analytics.learning.service import (
        LIFECYCLE_STATES,
        LearningTransitionError,
        act,
        build_feedback_patch,
        propose,
        record_patch_decision,
    )

    assert len(LIFECYCLE_STATES) == 8
    async with database.session_factory() as session:
        learning = await propose(
            session,
            learning_key="synthetic.opening_pacing",
            title="Front-load the hook",
            statement="Open with the strongest visual within 3 seconds.",
            evidence=[{"metric": "yt_audience_watch_ratio", "delta": -0.18}],
            applies_to=[4, 5],
            actor="analyst",
        )
        assert learning.lifecycle_state == "draft"
        assert learning.version == 1

        # draft → proposed → under_review → approved → active
        await act(session, learning, "propose", actor="analyst")
        await act(session, learning, "start_review", actor="editor")
        await act(session, learning, "approve", actor="editor-lead")
        await act(session, learning, "activate", actor="editor-lead")
        assert learning.lifecycle_state == "active"

        # illegal moves rejected
        with pytest.raises(LearningTransitionError):
            await act(session, learning, "activate", actor="x")

        # feedback patch only for active + allowed phase
        patch = build_feedback_patch(learning, 4)
        assert patch is not None
        assert patch["requires_approval"] is True
        assert patch["reversible"] is True
        assert patch["applied"] is False
        assert build_feedback_patch(learning, 7) is None  # phase not allowed
        assert build_feedback_patch(learning, 3) is None

        # audited patch decision
        approval = await record_patch_decision(
            session, learning, phase=4, actor="script-lead", applied=True
        )
        assert approval.action == "apply_patch"
        assert approval.payload["phase"] == 4

        # reversal path: active → reversed → draft (reversible approvals)
        await act(session, learning, "reverse", actor="editor-lead", reason="evidence overturned")
        assert learning.lifecycle_state == "reversed"
        await act(session, learning, "reopen", actor="analyst")
        assert learning.lifecycle_state == "draft"


async def test_learning_versioning_supersedes_old(database: Any) -> None:
    from app.services.analytics.learning.service import (
        act,
        propose,
        versions_for,
    )

    async with database.session_factory() as session:
        v1 = await propose(
            session,
            learning_key="synthetic.cta_style",
            title="CTA v1",
            statement="Ask for comments with an open question.",
            evidence=[],
            applies_to=[4],
            actor="analyst",
        )
        for action in ("propose", "start_review", "approve", "activate"):
            await act(session, v1, action, actor="editor")
        assert v1.lifecycle_state == "active"

        v2 = await propose(
            session,
            learning_key="synthetic.cta_style",
            title="CTA v2",
            statement="Ask for saves with a concrete payoff.",
            evidence=[{"metric": "ig_saved", "delta": 12}],
            applies_to=[4],
            actor="analyst",
        )
        assert v2.version == 2
        assert v2.parent_id == v1.id
        for action in ("propose", "start_review", "approve", "activate"):
            await act(session, v2, action, actor="editor")
        # activating v2 supersedes v1
        assert v1.lifecycle_state == "superseded"
        assert v1.superseded_by == v2.id
        versions = await versions_for(session, "synthetic.cta_style")
        assert [v.version for v in versions] == [1, 2]


async def test_learning_approval_audit_trail(database: Any) -> None:
    from app.services.analytics.learning.service import (
        act,
        approvals_for,
        propose,
    )

    async with database.session_factory() as session:
        learning = await propose(
            session,
            learning_key="synthetic.audit",
            title="Audit",
            statement="s",
            evidence=[],
            applies_to=[],
            actor="analyst",
        )
        await act(session, learning, "propose", actor="analyst")
        await act(session, learning, "start_review", actor="editor")
        approvals = await approvals_for(session, learning.id)
        actions = [a.action for a in approvals]
        assert actions == ["create_version", "propose", "start_review"]
        assert all(a.actor for a in approvals)


# ─────────────────────────────────────────────────────────────────────────
# Reporting: exactly 8 sections + provenance
# ─────────────────────────────────────────────────────────────────────────
async def test_report_has_exactly_eight_sections(database: Any) -> None:
    from app.services.analytics.reporting.service import (
        SECTION_KEYS,
        generate_report,
        validate_report_sections,
    )

    settings = make_settings()
    async with database.session_factory() as session:
        report = await generate_report(session, settings=settings, window_label="7d")
        assert len(SECTION_KEYS) == 8
        assert len(report.sections) == 8
        assert validate_report_sections(report) is True
        keys = [s["key"] for s in report.sections]
        assert keys == SECTION_KEYS
        # provenance with metric source URLs + verification dates
        provenance = report.provenance
        assert provenance["normalisation_version"] == (settings.analytics_normalisation_version)
        assert provenance["section_keys"] == SECTION_KEYS
        assert "analytics_metric_definitions" in provenance["sources"]


# ─────────────────────────────────────────────────────────────────────────
# Alerts: threshold + cooldown + dedupe + digest
# ─────────────────────────────────────────────────────────────────────────
async def test_alert_fires_once_per_cooldown_and_dedupe(
    database: Any,
) -> None:
    settings = make_settings()
    async with database.session_factory() as session:
        await seed_metric_definitions(session)
        from app.services.analytics.alerts.service import (
            build_digest,
            create_config,
            evaluate_alerts,
        )
        from app.services.analytics.normalisation.engine import (
            normalise_samples,
        )
        from app.services.analytics.providers.base import MetricSample

        now = datetime.now(UTC).replace(tzinfo=None)
        sample = MetricSample(
            metric_key="yt_views",
            value=10.0,
            content_ref="alert-content",
            account_ref="synthetic-yt-channel",
            window_start=now - timedelta(days=7),
            window_end=now - timedelta(days=2),
            provenance={"dataset": SYNTHETIC_DATASET},
        )
        await normalise_samples(
            session,
            [sample],
            sync_run_id=None,
            settings=settings,
            platform="youtube",
        )
        config = create_config(
            name="Views floor",
            metric_key="yt_views",
            threshold=50.0,
            direction="below",
            platform="youtube",
            account_ref="synthetic-yt-channel",
            cooldown_minutes=60,
            settings=settings,
        )
        session.add(config)
        await session.commit()

        first = await evaluate_alerts(session, settings=settings)
        assert len(first) == 1
        assert first[0].value == 10.0
        assert "crossed below threshold" in first[0].message

        # cooldown: second evaluation fires nothing
        second = await evaluate_alerts(session, settings=settings)
        assert second == []

        # digest lists exactly one firing (no duplicates)
        digest = await build_digest(session, since_hours=24)
        assert digest["enabled_configs"] == 1
        assert len(digest["alerts"]) == 1
        assert "never creates new alerts" in digest["note"]


async def test_alert_not_fired_on_missing_data(database: Any) -> None:
    """Missing ≠ zero: absent values must not trigger threshold alerts."""
    settings = make_settings()
    async with database.session_factory() as session:
        await seed_metric_definitions(session)
        from app.services.analytics.alerts.service import (
            create_config,
            evaluate_alerts,
        )

        config = create_config(
            name="Ghost",
            metric_key="yt_views",
            threshold=1_000_000.0,
            direction="below",
            platform="youtube",
            settings=settings,
        )
        session.add(config)
        await session.commit()
        fired = await evaluate_alerts(session, settings=settings)
        assert fired == []  # no data → no alert (never a zero-value alert)


# ─────────────────────────────────────────────────────────────────────────
# Nine-node workflow
# ─────────────────────────────────────────────────────────────────────────
async def test_nine_node_workflow_runs_end_to_end(app: Any) -> None:
    from app.services.analytics.workflow import (
        GraphContext,
        run_workflow,
        workflow_node_names,
    )

    names = workflow_node_names()
    assert names == [
        "analytics_collection",
        "metrics_normalisation",
        "performance_diagnostics",
        "audience_retention",
        "creative_intelligence",
        "experimentation",
        "growth_strategy",
        "content_learning",
        "reporting_alerts",
    ]
    settings = make_settings(analytics_min_sample_size=2)
    await _seed_script_scenes(app)
    async with app.state.database.session_factory() as session:
        await seed_metric_definitions(session)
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
                "account_ref": None,
                "trigger": "test",
                "diagnostic_content_refs": [YT_LONG, YT_SHORT_1],
                "diagnostic_metric_keys": ["yt_views", "yt_likes"],
                "retention_content_refs": [YT_LONG],
                "creative_metric_key": "views",
                "window_label": "7d",
            },
        )
        assert state["final_status"] == "completed"
        assert len(state["stage_log"]) == 9
        assert state["sync_status"] in ("succeeded", "partial")
        assert state["integrity_ok"] is True
        assert state["missing_not_zero"] >= 1  # fixture missing comment
        assert len(state["diagnostic_ids"]) >= 2
        assert len(state["retention_mappings"]) == 1
        assert state["association_only"] is True
        assert state["experiment_gate_enforced"] is True
        assert state["report_sections_valid"] is True
        assert state["active_learning_count"] >= 0
        # stage log names every node in order
        stage_names = [entry.split(":")[0] for entry in state["stage_log"]]
        assert stage_names == names


async def test_workflow_survives_missing_platform(app: Any) -> None:
    from app.services.analytics.workflow import (
        GraphContext,
        run_workflow,
    )

    settings = make_settings()
    async with app.state.database.session_factory() as session:
        ctx = GraphContext(session=session, settings=settings)
        state = await run_workflow(ctx, {})
        assert state["final_status"] == "completed"
        assert state["sync_status"] == "skipped"
        assert state["report_sections_valid"] is True  # report still built


# ─────────────────────────────────────────────────────────────────────────
# API surface (via ASGI client)
# ─────────────────────────────────────────────────────────────────────────
async def test_analytics_admin_guard(client: Any) -> None:
    response = await client.get("/api/v1/analytics/platforms")
    assert response.status_code in (401, 403)


async def test_platforms_endpoint_lists_metrics(client: Any, admin_headers: dict[str, str]) -> None:
    response = await client.get("/api/v1/analytics/platforms", headers=admin_headers)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["platforms"] == ["youtube", "instagram", "tiktok"]
    assert len(data["metrics"]) > 30
    assert data["research_api_forbidden"] is True
    yt = next(m for m in data["metrics"] if m["metric_key"] == "yt_views")
    assert yt["source_url"].startswith("https://")
    assert yt["last_verified"] is not None
    # no token material anywhere in the payload
    assert "access_token" not in response.text
    assert "encrypted_token" not in response.text


async def test_content_list_validates_window(client: Any, admin_headers: dict[str, str]) -> None:
    response = await client.get("/api/v1/analytics/content?window=bogus", headers=admin_headers)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_window"


async def test_invalid_platform_rejected(client: Any, admin_headers: dict[str, str]) -> None:
    response = await client.get(
        "/api/v1/analytics/accounts/peers/performance",
        headers=admin_headers,
    )
    assert response.status_code == 400


async def test_experiment_api_flow_with_human_approval(
    client: Any, admin_headers: dict[str, str]
) -> None:
    # create
    response = await client.post(
        "/api/v1/analytics/experiments",
        headers=admin_headers,
        json={
            "name": "Synthetic API experiment",
            "hypothesis": "New title format lifts views",
            "objective": "packaging",
            "design": "controlled",
            "platform": "youtube",
        },
    )
    assert response.status_code == 201
    experiment = response.json()["data"]
    exp_id = experiment["id"]
    assert experiment["status"] == "draft"
    assert experiment["interpretation_constraints"]["guarantees_allowed"] is False

    # cannot start without approval
    await client.post(
        f"/api/v1/analytics/experiments/{exp_id}/submit",
        headers=admin_headers,
    )
    response = await client.post(
        f"/api/v1/analytics/experiments/{exp_id}/start",
        headers=admin_headers,
    )
    assert response.status_code == 409

    # approve with named actor, then start
    response = await client.post(
        f"/api/v1/analytics/experiments/{exp_id}/approve",
        headers={**admin_headers, "X-Actor": "ops-lead"},
        json={"actor": "ops-lead"},
    )
    assert response.status_code == 200
    assert response.json()["data"]["approval_actor"] == "ops-lead"
    response = await client.post(
        f"/api/v1/analytics/experiments/{exp_id}/start",
        headers=admin_headers,
    )
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "running"

    # evaluate with synthetic sample values
    response = await client.post(
        f"/api/v1/analytics/experiments/{exp_id}/evaluate",
        headers=admin_headers,
        json={
            "metric_key": "yt_views",
            "values_a": [100, 110, 105],
            "values_b": [150, 160, 155],
        },
    )
    assert response.status_code == 201
    items = response.json()["data"]["items"]
    assert len(items) == 2
    assert items[0]["p_value"] is not None

    # complete + read back with results
    response = await client.post(
        f"/api/v1/analytics/experiments/{exp_id}/complete",
        headers=admin_headers,
    )
    assert response.status_code == 200
    response = await client.get(f"/api/v1/analytics/experiments/{exp_id}", headers=admin_headers)
    payload = response.json()["data"]
    assert payload["status"] == "completed"
    assert len(payload["results"]) == 2
    assert payload["constraints"]["human_approval_actor"] == "ops-lead"


async def test_invalid_experiment_design_rejected(
    client: Any, admin_headers: dict[str, str]
) -> None:
    response = await client.post(
        "/api/v1/analytics/experiments",
        headers=admin_headers,
        json={
            "name": "bad",
            "hypothesis": "bad",
            "design": "astrology",
        },
    )
    assert response.status_code == 400


async def test_learning_api_flow(client: Any, admin_headers: dict[str, str]) -> None:
    response = await client.post(
        "/api/v1/analytics/learning/propose",
        headers={**admin_headers, "X-Actor": "analyst"},
        json={
            "learning_key": "synthetic.api_flow",
            "title": "API flow learning",
            "statement": "Test statement for API lifecycle.",
            "evidence": [{"metric": "yt_views", "delta": -10}],
            "applies_to": [4],
        },
    )
    assert response.status_code == 201
    learning = response.json()["data"]
    assert learning["lifecycle_state"] == "draft"
    lid = learning["id"]

    for action, actor in (
        ("propose", "analyst"),
        ("start_review", "editor"),
        ("approve", "editor-lead"),
        ("activate", "editor-lead"),
    ):
        response = await client.post(
            f"/api/v1/analytics/learning/{lid}/act",
            headers=admin_headers,
            json={"action": action, "actor": actor},
        )
        assert response.status_code == 200, response.text
    assert response.json()["data"]["lifecycle_state"] == "active"

    # illegal transition → 409
    response = await client.post(
        f"/api/v1/analytics/learning/{lid}/act",
        headers=admin_headers,
        json={"action": "approve", "actor": "x"},
    )
    assert response.status_code == 409

    # feedback patches for phase 4 (gated)
    response = await client.get("/api/v1/analytics/learning/feedback/4", headers=admin_headers)
    assert response.status_code == 200
    patches = response.json()["data"]["items"]
    assert any(p["learning_id"] == lid for p in patches)
    assert all(p["requires_approval"] for p in patches)

    # invalid phase rejected
    response = await client.get("/api/v1/analytics/learning/feedback/7", headers=admin_headers)
    assert response.status_code == 400

    # version history
    response = await client.get(
        "/api/v1/analytics/learning/versions/synthetic.api_flow",
        headers=admin_headers,
    )
    assert response.status_code == 200
    assert len(response.json()["data"]["items"]) == 1


async def test_report_generation_api(client: Any, admin_headers: dict[str, str]) -> None:
    response = await client.post(
        "/api/v1/analytics/reports/generate",
        headers=admin_headers,
        json={"window": "7d"},
    )
    assert response.status_code == 201
    payload = response.json()["data"]
    assert payload["sections_valid"] is True
    assert payload["section_count"] == 8
    assert len(payload["sections"]) == 8
    assert payload["provenance"]["metric_sources"]

    # read back
    report_id = payload["id"]
    response = await client.get(f"/api/v1/analytics/reports/{report_id}", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["data"]["sections_valid"] is True

    # list endpoint
    response = await client.get("/api/v1/analytics/reports", headers=admin_headers)
    assert response.status_code == 200
    assert len(response.json()["data"]["items"]) >= 1

    # invalid window
    response = await client.post(
        "/api/v1/analytics/reports/generate",
        headers=admin_headers,
        json={"window": "forever"},
    )
    assert response.status_code == 400


async def test_alert_config_api_flow(client: Any, admin_headers: dict[str, str]) -> None:
    response = await client.post(
        "/api/v1/analytics/alerts/configs",
        headers=admin_headers,
        json={
            "name": "IG reach floor",
            "metric_key": "ig_reach",
            "threshold": 100,
            "direction": "below",
            "platform": "instagram",
        },
    )
    assert response.status_code == 201
    config = response.json()["data"]
    assert config["enabled"] is True
    assert config["cooldown_minutes"] > 0

    # disable → enabled toggle
    response = await client.post(
        f"/api/v1/analytics/alerts/configs/{config['id']}/enabled",
        headers=admin_headers,
        json={"enabled": False},
    )
    assert response.status_code == 200
    assert response.json()["data"]["enabled"] is False

    # evaluate + digest endpoints respond
    response = await client.post("/api/v1/analytics/alerts/evaluate", headers=admin_headers)
    assert response.status_code == 201
    response = await client.get("/api/v1/analytics/alerts/digest?hours=24", headers=admin_headers)
    assert response.status_code == 200
    assert "alerts" in response.json()["data"]

    # bad direction rejected
    response = await client.post(
        "/api/v1/analytics/alerts/configs",
        headers=admin_headers,
        json={
            "name": "bad",
            "metric_key": "yt_views",
            "threshold": 1,
            "direction": "sideways",
        },
    )
    assert response.status_code == 400


async def test_governance_read_endpoints(client: Any, admin_headers: dict[str, str]) -> None:
    for path in (
        "/api/v1/analytics/quality",
        "/api/v1/analytics/errors",
        "/api/v1/analytics/observations",
        "/api/v1/analytics/diagnostics",
        "/api/v1/analytics/baselines",
        "/api/v1/analytics/sync/runs",
        "/api/v1/analytics/creative/features",
        "/api/v1/analytics/creative/patterns",
        "/api/v1/analytics/strategy/recommendations",
        "/api/v1/analytics/learning",
        "/api/v1/analytics/experiments",
        "/api/v1/analytics/alerts/configs",
        "/api/v1/analytics/alerts/history",
        "/api/v1/analytics/accounts",
        "/api/v1/analytics/content",
    ):
        response = await client.get(path, headers=admin_headers)
        assert response.status_code == 200, f"{path} → {response.status_code}"
        assert "data" in response.json()


async def test_sync_run_endpoint_records_failure_without_tokens(
    client: Any, admin_headers: dict[str, str]
) -> None:
    """No connected account → run fails gracefully; envelope intact."""
    response = await client.post(
        "/api/v1/analytics/sync/run",
        headers=admin_headers,
        json={"platform": "youtube"},
    )
    assert response.status_code == 201
    payload = response.json()["data"]
    assert payload["status"] == "failed"
    assert payload["error_summary"]
    # no secrets leak in the failure payload
    assert "token" not in response.text.lower() or "no connected" in (
        payload["error_summary"].lower()
    )
    # run is queryable
    response = await client.get(
        f"/api/v1/analytics/sync/runs/{payload['id']}",
        headers=admin_headers,
    )
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "failed"
