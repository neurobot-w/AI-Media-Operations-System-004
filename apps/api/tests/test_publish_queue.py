"""The built-in publish queue: schedule, become ready when due, download, mark posted."""

from __future__ import annotations

import pytest
from apps.api.tests.test_publishing import seed_longform


@pytest.mark.asyncio
async def test_queue_schedules_and_hands_over_a_ready_post(client, app, admin_headers) -> None:
    seeded = await seed_longform(app)
    platforms = (
        await client.get("/api/v1/publishing/planner/platforms", headers=admin_headers)
    ).json()["data"]["items"]
    assert {"youtube", "tiktok", "instagram"} <= {p["key"] for p in platforms}

    base = {"source_type": "longform", "source_project_id": str(seeded["project_id"])}
    later = await client.post(
        "/api/v1/publishing/planner",
        json={
            **base,
            "platforms": ["youtube", "tiktok", "youtube"],
            "caption": "New documentary out now",
            "publish_at": "2099-01-01T10:00:00Z",
        },
        headers=admin_headers,
    )
    assert later.status_code == 201, later.text
    made = later.json()["data"]["items"]
    assert [item["platform"] for item in made] == ["youtube", "tiktok"]
    assert all(item["status"] == "scheduled" for item in made)
    assert made[0]["title"] == "Publishing test documentary"

    now = await client.post(
        "/api/v1/publishing/planner", json={**base, "platforms": ["x"]}, headers=admin_headers
    )
    due = now.json()["data"]["items"][0]
    assert due["status"] == "ready" and due["upload_url"].startswith("https://x.com")

    listed = (await client.get("/api/v1/publishing/planner", headers=admin_headers)).json()["data"]
    assert listed["ready"] == 1 and listed["scheduled"] == 2

    media = await client.get(f"/api/v1/publishing/planner/{due['id']}/media", headers=admin_headers)
    assert media.status_code == 200 and media.content[4:8] == b"ftyp"

    posted = await client.post(
        f"/api/v1/publishing/planner/{due['id']}/posted",
        json={"posted_url": "https://x.com/docs/status/1"},
        headers=admin_headers,
    )
    assert posted.json()["data"]["status"] == "posted"
    assert posted.json()["data"]["posted_url"] == "https://x.com/docs/status/1"

    removed = await client.delete(
        f"/api/v1/publishing/planner/{made[0]['id']}", headers=admin_headers
    )
    assert removed.status_code == 200
    left = (await client.get("/api/v1/publishing/planner", headers=admin_headers)).json()["data"]
    assert len(left["items"]) == 2


@pytest.mark.asyncio
async def test_queue_refuses_unknown_platform_and_unrendered_video(
    client, app, admin_headers
) -> None:
    seeded = await seed_longform(app)
    bad = await client.post(
        "/api/v1/publishing/planner",
        json={
            "source_type": "longform",
            "source_project_id": str(seeded["project_id"]),
            "platforms": ["myspace"],
        },
        headers=admin_headers,
    )
    assert bad.status_code == 400
    missing = await client.post(
        "/api/v1/publishing/planner",
        json={
            "source_type": "longform",
            "source_project_id": "00000000-0000-0000-0000-000000000000",
            "platforms": ["youtube"],
        },
        headers=admin_headers,
    )
    assert missing.status_code == 404
