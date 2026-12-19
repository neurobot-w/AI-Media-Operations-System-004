from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from app import storage_manager
from app.core.config import get_settings
from app.models import (
    AudioJob,
    AudioProject,
    ResearchDossier,
    ScriptProject,
    VideoProject,
    VisualProject,
)
from app.models.publishing import PublishQueueItem


async def _seed(app: Any, client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    from apps.api.tests.test_video_editing import seed_video_fixture

    ids: dict[str, Any] = dict(await seed_video_fixture(app))
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Storage test film",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
            "target_duration_seconds": 12,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    ids["video_project_id"] = uuid.UUID(created.json()["id"])
    settings = get_settings()
    folders = {
        "visual": storage_manager._visual_dir(settings, ids["visual_project_id"]),
        "audio": storage_manager._audio_dir(settings, ids["audio_project_id"]),
        "video": storage_manager._video_dir(settings, ids["video_project_id"]),
    }
    for name, folder in folders.items():
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.bin").write_bytes(b"x" * 4096)
    ids["folders"] = folders
    return ids


def _production(body: dict[str, Any], script_id: uuid.UUID) -> dict[str, Any]:
    return next(p for p in body["productions"] if p["id"] == str(script_id))


@pytest.mark.asyncio
async def test_overview_lists_each_production_with_its_size(
    app: Any, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    ids = await _seed(app, client, admin_headers)
    response = await client.get("/api/v1/storage", headers=admin_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["disk"]["total_bytes"] > 0
    production = _production(body, ids["script_project_id"])
    kinds = {item["kind"]: item for item in production["items"]}
    assert set(kinds) == {"video", "audio", "visual", "script", "dossier"}
    assert kinds["video"]["bytes"] >= 4096
    assert kinds["audio"]["bytes"] >= 4096
    assert kinds["visual"]["bytes"] >= 4096
    assert production["bytes"] >= 3 * 4096


@pytest.mark.asyncio
async def test_deleting_visuals_removes_files_and_keeps_the_rest(
    app: Any, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    ids = await _seed(app, client, admin_headers)
    response = await client.delete(
        f"/api/v1/storage/visual/{ids['visual_project_id']}", headers=admin_headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["freed_bytes"] >= 4096
    assert not ids["folders"]["visual"].exists()
    assert ids["folders"]["audio"].exists()
    async with app.state.database.session_factory() as session:
        assert await session.get(VisualProject, ids["visual_project_id"]) is None
        assert await session.get(AudioProject, ids["audio_project_id"]) is not None
        video = await session.get(VideoProject, ids["video_project_id"])
        assert video is not None and video.visual_project_id is None


@pytest.mark.asyncio
async def test_deleting_a_dossier_removes_everything_made_from_it(
    app: Any, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    ids = await _seed(app, client, admin_headers)
    async with app.state.database.session_factory() as session:
        script = await session.get(ScriptProject, ids["script_project_id"])
        dossier_id = script.research_dossier_id
    response = await client.delete(f"/api/v1/storage/dossier/{dossier_id}", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()["freed_bytes"] >= 3 * 4096
    for folder in ids["folders"].values():
        assert not folder.exists()
    async with app.state.database.session_factory() as session:
        assert await session.get(ResearchDossier, dossier_id) is None
        assert await session.get(ScriptProject, ids["script_project_id"]) is None
        assert await session.get(VideoProject, ids["video_project_id"]) is None
        assert await session.get(AudioProject, ids["audio_project_id"]) is None
        assert await session.get(VisualProject, ids["visual_project_id"]) is None


@pytest.mark.asyncio
async def test_nothing_is_deleted_while_in_production_or_scheduled(
    app: Any, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    from datetime import UTC, datetime, timedelta

    ids = await _seed(app, client, admin_headers)
    async with app.state.database.session_factory() as session:
        session.add(
            AudioJob(audio_project_id=ids["audio_project_id"], job_type="mix", status="processing")
        )
        session.add(
            PublishQueueItem(
                platform="youtube",
                source_type="longform",
                source_project_id=str(ids["video_project_id"]),
                media_key="video/x.mp4",
                publish_at=datetime.now(UTC) + timedelta(days=1),
                status="scheduled",
            )
        )
        await session.commit()
    busy = await client.delete(
        f"/api/v1/storage/audio/{ids['audio_project_id']}", headers=admin_headers
    )
    assert busy.status_code == 409, busy.text
    scheduled = await client.delete(
        f"/api/v1/storage/video/{ids['video_project_id']}", headers=admin_headers
    )
    assert scheduled.status_code == 409, scheduled.text
    assert "scheduled to publish" in scheduled.text
    # A script cannot go either, and the refusal leaves every file and record in place.
    script = await client.delete(
        f"/api/v1/storage/script/{ids['script_project_id']}", headers=admin_headers
    )
    assert script.status_code == 409, script.text
    for folder in ids["folders"].values():
        assert folder.exists()
    async with app.state.database.session_factory() as session:
        assert await session.get(VideoProject, ids["video_project_id"]) is not None
    overview = (await client.get("/api/v1/storage", headers=admin_headers)).json()
    kinds = {i["kind"]: i for i in _production(overview, ids["script_project_id"])["items"]}
    assert kinds["audio"]["busy"] and kinds["video"]["scheduled"] and kinds["script"]["busy"]


@pytest.mark.asyncio
async def test_cleanup_removes_folders_of_projects_that_no_longer_exist(
    app: Any, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    import os
    import time

    ids = await _seed(app, client, admin_headers)
    settings = get_settings()
    orphan = storage_manager._visual_dir(settings, uuid.uuid4())
    orphan.mkdir(parents=True)
    (orphan / "old.bin").write_bytes(b"x" * 2048)
    old = time.time() - 3600
    os.utime(orphan, (old, old))
    overview = (await client.get("/api/v1/storage", headers=admin_headers)).json()
    assert overview["leftover_bytes"] >= 2048
    response = await client.post("/api/v1/storage/cleanup", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()["freed_bytes"] >= 2048
    assert not orphan.exists()
    assert ids["folders"]["visual"].exists()


@pytest.mark.asyncio
async def test_deleting_a_video_removes_its_production_studio_film(
    app: Any, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    from app.models.sections import SectionProduction

    ids = await _seed(app, client, admin_headers)
    settings = get_settings()
    async with app.state.database.session_factory() as session:
        handed = SectionProduction(
            title="Handed-off film", status="approved", video_project_id=ids["video_project_id"]
        )
        pasted = SectionProduction(title="Pasted-script film", status="awaiting_final_approval")
        session.add_all([handed, pasted])
        await session.commit()
        handed_id, pasted_id = handed.id, pasted.id
    folder = storage_manager._production_dir(settings, handed_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "final.mp4").write_bytes(b"x" * 2048)

    listed = (await client.get("/api/v1/storage", headers=admin_headers)).json()
    films = [
        item for group in listed["productions"] for item in group["items"]
        if item["kind"] == "production"
    ]
    assert {item["id"] for item in films} >= {str(handed_id), str(pasted_id)}

    response = await client.delete(
        f"/api/v1/storage/video/{ids['video_project_id']}", headers=admin_headers
    )
    assert response.status_code == 200, response.text
    assert not folder.exists()
    productions = (
        await client.get("/api/v1/sections/productions", headers=admin_headers)
    ).json()["productions"]
    assert str(handed_id) not in {p["id"] for p in productions}

    # A film with no video of its own can be deleted from Storage directly.
    response = await client.delete(
        f"/api/v1/storage/production/{pasted_id}", headers=admin_headers
    )
    assert response.status_code == 200, response.text
    async with app.state.database.session_factory() as session:
        assert await session.get(SectionProduction, pasted_id) is None
