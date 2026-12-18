"""The programme mix of a full-length video is stored, and a failed autopilot mix recovers."""

from __future__ import annotations

import io
import uuid
import wave
from types import SimpleNamespace
from typing import Any

import pytest
from app.audio.providers import GeneratedAudio, PocketTTSProvider
from app.audio.workflow import AudioProductionService, AudioWorkflowError, _mix_byte_limit
from app.core.config import Settings
from app.models import AudioProject
from app.orchestration import handoff


def _pcm_wav(seconds: float, rate: int = 48_000) -> bytes:
    target = io.BytesIO()
    with wave.open(target, "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(3)
        out.setframerate(rate)
        out.writeframes(b"\x00" * int(rate * seconds) * 6)
    return target.getvalue()


def test_mix_cap_fits_the_longest_allowed_programme() -> None:
    settings = Settings(environment="test")
    config = {"sample_rate": 48_000, "bit_depth": 24}
    ten_minutes = 48_000 * 2 * 3 * 600
    # The old 100 MB cap rejected any 24-bit master longer than about 5.8 minutes.
    assert ten_minutes > settings.audio_max_generated_bytes
    assert _mix_byte_limit(settings, config) > 48_000 * 2 * 3 * settings.audio_max_duration_seconds


@pytest.mark.asyncio
async def test_a_master_over_the_download_cap_is_still_stored(app: Any) -> None:
    from apps.api.tests.test_video_editing import seed_video_fixture

    ids = await seed_video_fixture(app, scene_count=1)
    small = app.state.settings.model_copy(update={"audio_max_generated_bytes": 50_000})
    content = _pcm_wav(1.0)
    assert len(content) > 50_000
    generated = GeneratedAudio(
        content=content,
        content_type="audio/wav",
        provider="ffmpeg",
        model_id="test",
        usage={},
        metadata={"mix_role": "master"},
    )
    async with app.state.database.session_factory() as session:
        service = AudioProductionService(session, settings=small)
        project = await session.get(AudioProject, ids["audio_project_id"])
        kwargs: dict[str, Any] = {
            "generated": generated,
            "asset_type": "master",
            "owner_type": "mix",
            "owner_id": uuid.uuid4(),
            "rights_status": "licensed",
            "provenance": {},
            "source": "system",
        }
        with pytest.raises(AudioWorkflowError):
            await service._store_generated_asset(project, **kwargs)
        limit = _mix_byte_limit(small, {"sample_rate": 48_000, "bit_depth": 24})
        asset = await service._store_generated_asset(project, max_bytes=limit, **kwargs)
        assert asset.size_bytes == len(content)
        await service.close()


@pytest.mark.asyncio
async def test_failed_autopilot_mix_is_queued_again_at_most_twice(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.tests.test_video_editing import seed_video_fixture

    ids = await seed_video_fixture(app, scene_count=1)
    calls: list[uuid.UUID] = []

    async def fake_request_mix(self: AudioProductionService, project_id: uuid.UUID) -> Any:
        calls.append(project_id)
        project = await self.get_project(project_id)
        project.status = "failed"  # the retried mix fails again
        await self.db.commit()
        return SimpleNamespace(id=uuid.uuid4())

    monkeypatch.setattr(AudioProductionService, "request_mix", fake_request_mix)
    async with app.state.database.session_factory() as session:
        project = await session.get(AudioProject, ids["audio_project_id"])
        project.status = "failed"
        project.settings = {**(project.settings or {}), "approve_on_master": {"note": "auto"}}
        await session.commit()

    database, settings = app.state.database, app.state.settings
    assert len(await handoff.retry_failed_mixes(database, settings)) == 1
    assert len(await handoff.retry_failed_mixes(database, settings)) == 1
    assert await handoff.retry_failed_mixes(database, settings) == []
    assert calls == [ids["audio_project_id"]] * 2


@pytest.mark.asyncio
async def test_a_mix_nobody_asked_to_finalise_is_left_alone(app: Any) -> None:
    from apps.api.tests.test_video_editing import seed_video_fixture

    ids = await seed_video_fixture(app, scene_count=1)
    async with app.state.database.session_factory() as session:
        project = await session.get(AudioProject, ids["audio_project_id"])
        project.status = "failed"
        await session.commit()
    assert await handoff.retry_failed_mixes(app.state.database, app.state.settings) == []


def test_narrator_model_is_loaded_once_per_process(tmp_path: Any) -> None:
    settings = Settings(environment="test", audio_storage_root=str(tmp_path))
    first, second = PocketTTSProvider(settings), PocketTTSProvider(settings)
    marker = object()
    previous = first._model
    try:
        first._model = marker
        assert second._model is marker
        assert first._lock is second._lock
    finally:
        first._model = previous
