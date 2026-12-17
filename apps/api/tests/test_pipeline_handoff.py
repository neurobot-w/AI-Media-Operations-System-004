from __future__ import annotations

from typing import Any

import pytest
from app.models import (
    AudioJob,
    AudioProject,
    VideoProject,
    VideoRenderJob,
    VisualAsset,
    VisualProject,
    VisualRenderJob,
)
from app.orchestration import handoff
from sqlalchemy import func, select


async def _seed(app: Any) -> dict[str, Any]:
    from apps.api.tests.test_video_editing import seed_video_fixture

    return await seed_video_fixture(app)


async def _video_projects(app: Any) -> list[VideoProject]:
    async with app.state.database.session_factory() as session:
        return list((await session.scalars(select(VideoProject))).all())


@pytest.mark.asyncio
async def test_video_editing_starts_once_visuals_and_audio_are_approved(app: Any) -> None:
    ids = await _seed(app)
    async with app.state.database.session_factory() as session:
        visual = await session.get(VisualProject, ids["visual_project_id"])
        version_id = visual.script_version_id

    first = await handoff.start_video_if_ready(app.state.database, app.state.settings, version_id)
    assert first["started"] is True, first
    assert first["render_job_id"]
    projects = await _video_projects(app)
    assert len(projects) == 1
    async with app.state.database.session_factory() as session:
        queued = await session.scalar(
            select(func.count())
            .select_from(VideoRenderJob)
            .where(VideoRenderJob.video_project_id == projects[0].id)
        )
    assert queued == 1

    # A second hand-off (the other department finishing later) does not start a second cut.
    again = await handoff.start_video_if_ready(app.state.database, app.state.settings, version_id)
    assert again == {
        "started": False,
        "reason": "already_rendering",
        "project_id": str(projects[0].id),
    }


@pytest.mark.asyncio
async def test_video_waits_for_audio_approval(app: Any) -> None:
    ids = await _seed(app)
    async with app.state.database.session_factory() as session:
        audio = await session.get(AudioProject, ids["audio_project_id"])
        audio.status = "review"
        version_id = audio.script_version_id
        await session.commit()
    result = await handoff.start_video_if_ready(app.state.database, app.state.settings, version_id)
    assert result == {"started": False, "reason": "audio_not_approved"}
    assert await _video_projects(app) == []


@pytest.mark.asyncio
async def test_visual_hand_off_waits_for_the_last_scene_then_starts_video(app: Any) -> None:
    ids = await _seed(app)
    service = app.state.visual_service
    async with app.state.database.session_factory() as session:
        done = VisualRenderJob(
            visual_project_id=ids["visual_project_id"],
            job_type="render_scene",
            renderer="origins",
            status="completed",
        )
        pending = VisualRenderJob(
            visual_project_id=ids["visual_project_id"],
            job_type="render_scene",
            renderer="origins",
            status="running",
        )
        session.add_all([done, pending])
        await session.commit()
        done_id, pending_id = done.id, pending.id

    waiting = await handoff.after_visual_job(service, done_id)
    assert waiting == {"skipped": "still_rendering", "active_jobs": 1}
    assert await _video_projects(app) == []

    async with app.state.database.session_factory() as session:
        job = await session.get(VisualRenderJob, pending_id)
        job.status = "completed"
        await session.commit()
    # The fixture's last scene only has a still picture, not a film: nothing is approved.
    missing = await handoff.after_visual_job(service, pending_id)
    assert missing["skipped"] == "scenes_missing", missing
    assert missing["ready"] == missing["scenes"] - 1
    assert await _video_projects(app) == []

    async with app.state.database.session_factory() as session:
        for asset in (
            await session.scalars(
                select(VisualAsset).where(VisualAsset.visual_project_id == ids["visual_project_id"])
            )
        ).all():
            asset.content_type = "video/mp4"
        await session.commit()

    finished = await handoff.after_visual_job(service, pending_id)
    assert finished["video"]["started"] is True, finished
    assert len(await _video_projects(app)) == 1


@pytest.mark.asyncio
async def test_finished_mix_starts_video(app: Any) -> None:
    ids = await _seed(app)
    async with app.state.database.session_factory() as session:
        job = AudioJob(audio_project_id=ids["audio_project_id"], job_type="mix", status="completed")
        session.add(job)
        await session.commit()
        job_id = job.id
    result = await handoff.after_audio_job(app.state.database, app.state.settings, job_id)
    assert result["video"]["started"] is True, result


@pytest.mark.asyncio
async def test_hand_off_can_be_turned_off(app: Any) -> None:
    ids = await _seed(app)
    settings = app.state.settings
    original = settings.pipeline_auto_approve
    settings.pipeline_auto_approve = False
    try:
        async with app.state.database.session_factory() as session:
            job = AudioJob(
                audio_project_id=ids["audio_project_id"], job_type="mix", status="completed"
            )
            session.add(job)
            await session.commit()
            job_id = job.id
        result = await handoff.after_audio_job(app.state.database, settings, job_id)
        visual = await handoff.after_visual_job(app.state.visual_service, job_id)
    finally:
        settings.pipeline_auto_approve = original
    assert result == {"skipped": "disabled"}
    assert visual == {"skipped": "disabled"}
    assert await _video_projects(app) == []
