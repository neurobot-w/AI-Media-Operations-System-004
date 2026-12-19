"""Measured scores, social signals, multi-voice audio and the produced cut."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from app.core.youtube_craft import CHAPTER_ROLES, chapter_role
from app.intelligence.social_signals import (
    SocialSignalCollector,
    TopicMeasurement,
    competition_value,
    demand_value,
    keyword_query,
    parse_age_days,
    parse_view_count,
    timeliness_value,
)
from apps.api.tests.test_studio_autopilot import _tone_wav
from httpx import AsyncClient


def test_view_counts_and_ages_are_read_from_public_text() -> None:
    assert parse_view_count("1.2M views") == 1_200_000
    assert parse_view_count("845K views") == 845_000
    assert parse_view_count("312 views") == 312
    assert parse_view_count("no figure here") is None
    assert parse_age_days("3 weeks ago") == 21
    assert parse_age_days("Streamed 2 days ago") == 2
    assert keyword_query("The truth about index funds and why they win")


def test_scores_come_from_measured_figures_and_stay_unknown_without_them() -> None:
    empty = TopicMeasurement(query="index funds")
    assert demand_value(empty, 0, 0) is None
    assert competition_value(empty) is None
    assert timeliness_value(empty) is None

    quiet = TopicMeasurement(
        query="index funds",
        news_articles_7d=1,
        youtube_results=2,
        youtube_median_views=4_000,
        youtube_top_views=9_000,
        youtube_recent_uploads_30d=0,
    )
    busy = TopicMeasurement(
        query="index funds",
        news_articles_7d=40,
        news_newest_age_days=0.2,
        wikipedia_article="Index fund",
        wikipedia_daily_views_30d=6_500,
        wikipedia_views_change_7d_pct=30.0,
        youtube_results=14,
        youtube_median_views=900_000,
        youtube_top_views=4_000_000,
        youtube_recent_uploads_30d=6,
    )
    quiet_demand = demand_value(quiet, 0, 0)
    busy_demand = demand_value(busy, 12_000, 9)
    assert quiet_demand and busy_demand and busy_demand[0] > quiet_demand[0]
    assert "900,000" in busy_demand[1]
    # More recent uploads on the same topic leave less room for a new video.
    assert competition_value(quiet)[0] > competition_value(busy)[0]  # type: ignore[index]
    assert timeliness_value(busy)[0] > timeliness_value(quiet)[0]  # type: ignore[index]
    assert "40 news article(s)" in timeliness_value(busy)[1]  # type: ignore[index]


@pytest.mark.asyncio
async def test_social_collector_never_raises_when_every_source_is_down() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(503, text="busy"))
    collector = SocialSignalCollector(transport=transport, timeout_seconds=2)
    assert await collector.trending("personal finance") == []
    measured = await collector.measure("index funds")
    assert measured.youtube_results is None and measured.news_articles_7d is None
    platforms = {item["platform"]: item for item in collector.platforms()}
    assert "x" not in platforms and platforms["google_trends"]["configured"] is True


def test_chapters_get_a_role_by_position() -> None:
    assert chapter_role(0, 4) == CHAPTER_ROLES["opening"]
    assert chapter_role(2, 4) == CHAPTER_ROLES["middle"]
    assert chapter_role(3, 4) == CHAPTER_ROLES["closing"]


async def _save_voice(client: AsyncClient, headers: dict[str, str], name: str) -> dict[str, Any]:
    saved = await client.post(
        "/api/v1/audio/house-voice",
        headers={
            **headers,
            "Content-Type": "audio/wav",
            "X-Audio-Filename": "sample.wav",
            "X-Voice-Name": name,
            "X-Voice-Consent": "true",
            "X-Voice-Clone": "false",
        },
        content=_tone_wav(6.0),
    )
    assert saved.status_code in {200, 201}, saved.text
    return saved.json()["voice"]


@pytest.mark.asyncio
async def test_several_voices_are_kept_and_one_is_the_default(
    client: AsyncClient, admin_headers: dict[str, str]
) -> None:
    first = await _save_voice(client, admin_headers, "Host")
    second = await _save_voice(client, admin_headers, "Guest")

    library = (await client.get("/api/v1/audio/voices", headers=admin_headers)).json()
    names = {item["name"]: item for item in library["saved"]}
    assert set(names) == {"Host", "Guest"}
    assert names["Guest"]["is_default"] is True and names["Host"]["is_default"] is False

    switched = await client.post(
        f"/api/v1/audio/house-voice/{first['id']}/default", headers=admin_headers
    )
    assert switched.status_code == 200, switched.text
    assert {item["name"]: item["is_default"] for item in switched.json()["saved"]} == {
        "Host": True,
        "Guest": False,
    }
    sample = await client.get(
        f"/api/v1/audio/voices/preview?voice=house:{second['id']}", headers=admin_headers
    )
    assert sample.status_code == 200 and len(sample.content) > 1000

    removed = await client.delete(f"/api/v1/audio/house-voice/{first['id']}", headers=admin_headers)
    assert removed.status_code == 200, removed.text
    left = removed.json()["saved"]
    assert [item["name"] for item in left] == ["Guest"] and left[0]["is_default"] is True


@pytest.mark.asyncio
async def test_video_autopilot_produces_captions_and_starts_the_render(
    client: AsyncClient, admin_headers: dict[str, str], app: Any
) -> None:
    from apps.api.tests.test_video_editing import seed_video_fixture

    ids = await seed_video_fixture(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={"title": "Produced cut", "script_id": str(ids["script_project_id"])},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]
    produced = await client.post(
        f"/api/v1/video/projects/{project_id}/autopilot?produce=true", headers=admin_headers
    )
    assert produced.status_code == 200, produced.text
    result = produced.json()
    assert result["render_scope"] in {"final", "preview"}, result
    assert result["render_job_id"]
    # A render on the project must not crash the eight-agent analysis.
    analysis = await client.post(
        f"/api/v1/video/projects/{project_id}/analysis", headers=admin_headers
    )
    assert analysis.status_code == 200, analysis.text
