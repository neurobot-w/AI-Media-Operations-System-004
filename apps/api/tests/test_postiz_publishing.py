"""Publishing through Postiz: channels, upload, post now or schedule, list and cancel."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from app.services.publishing.postiz import PostizClient, post_settings
from apps.api.tests.test_publishing import seed_longform
from pydantic import SecretStr

CHANNELS = [
    {"id": "yt1", "name": "Docs Channel", "identifier": "youtube", "disabled": False},
    {"id": "tt1", "name": "docs.tok", "identifier": "tiktok", "disabled": False},
    {"id": "li1", "name": "Docs Page", "identifier": "linkedin-page", "disabled": False},
]


def _fake_postiz() -> tuple[PostizClient, list[dict[str, Any]]]:
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "pz-test-key"
        path = request.url.path.removeprefix("/public/v1")
        calls.append({"method": request.method, "path": path, "body": request.content})
        if path == "/is-connected":
            return httpx.Response(200, json={"connected": True})
        if path == "/integrations":
            return httpx.Response(200, json=CHANNELS)
        if path == "/integrations/connect":
            return httpx.Response(201, json={"url": "https://platform.postiz.com/connect/abc"})
        if path == "/upload":
            return httpx.Response(
                200, json={"id": "m1", "path": "https://uploads.postiz.com/v.mp4"}
            )
        if path == "/posts" and request.method == "POST":
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json=[
                    {"postId": f"p-{p['integration']['id']}", "integration": p["integration"]["id"]}
                    for p in body["posts"]
                ],
            )
        if path == "/posts" and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "posts": [
                        {
                            "id": "p-yt1",
                            "content": "caption",
                            "publishDate": "2026-12-20T10:00:00Z",
                            "state": "QUEUE",
                            "integration": {
                                "id": "yt1",
                                "providerIdentifier": "youtube",
                                "name": "Docs",
                            },
                        }
                    ]
                },
            )
        if path.startswith("/posts/") and request.method == "DELETE":
            return httpx.Response(404, json={"message": "gone"})
        return httpx.Response(404)

    client = PostizClient(
        base_url="https://api.postiz.com/public/v1",
        api_key=SecretStr("pz-test-key"),
        transport=httpx.MockTransport(handler),
    )
    return client, calls


def test_platform_settings_carry_required_fields() -> None:
    youtube = post_settings("youtube", "A" * 150)
    assert youtube["__type"] == "youtube" and len(youtube["title"]) == 100
    assert youtube["type"] == "public" and youtube["made_with_ai"] is True
    tiktok = post_settings("tiktok", "B" * 150, made_with_ai=False)
    assert len(tiktok["title"]) == 90 and tiktok["content_posting_method"] == "DIRECT_POST"
    assert tiktok["video_made_with_ai"] is False
    assert post_settings("bluesky", "x") == {"__type": "bluesky"}
    # A self-hosted address gets the API path added.
    assert (
        PostizClient(base_url="https://postiz.example.com", api_key=SecretStr("k")).base_url
        == "https://postiz.example.com/api/public/v1"
    )


@pytest.mark.asyncio
async def test_status_without_key_says_what_is_missing(client, app, admin_headers) -> None:
    response = await client.get("/api/v1/publishing/postiz/status", headers=admin_headers)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["configured"] is False and "POSTIZ_API_KEY" in data["message"]


@pytest.mark.asyncio
async def test_final_video_posts_to_every_chosen_channel(client, app, admin_headers) -> None:
    fake, calls = _fake_postiz()
    app.state.postiz_client = fake
    try:
        seeded = await seed_longform(app)
        status = (
            await client.get("/api/v1/publishing/postiz/status", headers=admin_headers)
        ).json()
        assert status["data"]["connected"] is True

        channels = (
            await client.get("/api/v1/publishing/postiz/channels", headers=admin_headers)
        ).json()["data"]["items"]
        assert {c["platform"] for c in channels} == {"youtube", "tiktok", "linkedin-page"}

        link = await client.post(
            "/api/v1/publishing/postiz/connect",
            json={"platform": "instagram"},
            headers=admin_headers,
        )
        assert link.json()["data"]["url"].startswith("https://platform.postiz.com/")

        created = await client.post(
            "/api/v1/publishing/postiz/posts",
            json={
                "source_type": "longform",
                "source_project_id": str(seeded["project_id"]),
                "channel_ids": ["yt1", "tt1", "li1"],
                "caption": "New documentary out now",
                "when": "schedule",
                "publish_at": "2099-01-01T10:00:00Z",
            },
            headers=admin_headers,
        )
        assert created.status_code == 201, created.text
        assert len(created.json()["data"]["posts"]) == 3
        post_call = next(c for c in calls if c["path"] == "/posts" and c["method"] == "POST")
        body = json.loads(post_call["body"])
        assert body["type"] == "schedule"
        assert body["posts"][0]["value"][0]["image"][0]["path"].endswith("v.mp4")
        assert body["posts"][0]["settings"]["title"] == "Publishing test documentary"
        assert any(c["path"] == "/upload" for c in calls)

        past = await client.post(
            "/api/v1/publishing/postiz/posts",
            json={
                "source_type": "longform",
                "source_project_id": str(seeded["project_id"]),
                "channel_ids": ["yt1"],
                "when": "schedule",
                "publish_at": "2001-01-01T10:00:00Z",
            },
            headers=admin_headers,
        )
        assert past.status_code == 400

        listed = (
            await client.get("/api/v1/publishing/postiz/posts", headers=admin_headers)
        ).json()["data"]["items"]
        assert listed[0]["state"] == "QUEUE" and listed[0]["channel"]["platform"] == "youtube"

        removed = await client.delete(
            "/api/v1/publishing/postiz/posts/p-yt1", headers=admin_headers
        )
        assert removed.status_code == 200
    finally:
        app.state.postiz_client = None
