"""The programme mix of a full-length video is stored, and a failed autopilot mix recovers."""

from __future__ import annotations

import hashlib
import io
import uuid
import wave
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from app.audio.providers import GeneratedAudio, PocketTTSProvider
from app.audio.workflow import AudioProductionService, AudioWorkflowError, _mix_byte_limit
from app.core.config import Settings
from app.models import AudioProject
from app.orchestration import handoff
from sqlalchemy import select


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


async def _mix_output(
    service: AudioProductionService, project: AudioProject, mix_id: uuid.UUID, role: str
) -> Any:
    # Distinct lengths keep the content hashes, and so the storage keys, apart.
    seconds = {"master": 0.5, "stem": 0.6}[role]
    return await service._store_generated_asset(
        project,
        generated=GeneratedAudio(
            content=_pcm_wav(seconds),
            content_type="audio/wav",
            provider="ffmpeg",
            model_id="test",
            usage={},
            metadata={"mix_role": role},
        ),
        asset_type=role,
        owner_type="mix",
        owner_id=mix_id,
        rights_status="licensed",
        provenance={},
        source="system",
    )


@pytest.mark.asyncio
async def test_storage_comes_back_from_failed_and_replaced_mixes(app: Any) -> None:
    from app.audio import reclaim
    from app.models.audio import AudioAsset, AudioMixSession
    from apps.api.tests.test_video_editing import seed_video_fixture

    ids = await seed_video_fixture(app, scene_count=1)
    async with app.state.database.session_factory() as session:
        service = AudioProductionService(session, settings=app.state.settings)
        project = await session.get(AudioProject, ids["audio_project_id"])
        kept_master = project.master_asset_id
        mixes: dict[str, uuid.UUID] = {}
        for offset, (name, status) in enumerate(
            [("failed", "failed"), ("old", "review"), ("current", "review")]
        ):
            mix = AudioMixSession(
                id=uuid.uuid4(),
                audio_project_id=project.id,
                status=status,
                config={},
                report={},
                stem_asset_ids=[],
                created_at=datetime.now(UTC) + timedelta(seconds=offset),
            )
            session.add(mix)
            mixes[name] = mix.id
        await session.commit()
        made = {
            (name, role): (await _mix_output(service, project, mix_id, role))
            for name, mix_id in mixes.items()
            for role in ("master", "stem")
        }
        keys = {pair: asset.storage_key for pair, asset in made.items()}
        asset_ids = {pair: asset.id for pair, asset in made.items()}
        project.master_asset_id = asset_ids[("current", "master")]
        await session.commit()

        report = await reclaim.reclaim_mix_storage(session, service.storage)
        root = service.storage.root
        gone = {("failed", "master"), ("failed", "stem"), ("old", "stem")}
        assert report["files"] == 3 and report["freed_bytes"] > 0
        for pair, key in keys.items():
            exists = (root / key).is_file()
            row = await session.scalar(
                select(AudioAsset.id).where(AudioAsset.id == asset_ids[pair])
            )
            assert exists is (pair not in gone), pair
            assert (row is not None) is (pair not in gone), pair
        # The earlier master the fixture made is still a file nobody removed.
        if kept_master is not None:
            assert await session.get(AudioAsset, kept_master) is not None
        # Running it again finds nothing more to remove.
        again = await reclaim.reclaim_mix_storage(session, service.storage)
        assert again["files"] == 0
        await service.close()


@pytest.mark.asyncio
async def test_a_full_disk_is_retried_only_after_a_restart(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.tests.test_video_editing import seed_video_fixture

    ids = await seed_video_fixture(app, scene_count=1)
    calls: list[uuid.UUID] = []

    async def fake_request_mix(self: AudioProductionService, project_id: uuid.UUID) -> Any:
        calls.append(project_id)
        return SimpleNamespace(id=uuid.uuid4())

    monkeypatch.setattr(AudioProductionService, "request_mix", fake_request_mix)
    async with app.state.database.session_factory() as session:
        project = await session.get(AudioProject, ids["audio_project_id"])
        project.status = "failed"
        project.last_error = "[Errno 28] No space left on device"
        # Both ordinary retries were already spent, as in production.
        project.settings = {
            **(project.settings or {}),
            "approve_on_master": {"note": "auto"},
            "auto_mix_retries": 2,
        }
        await session.commit()
        assert await handoff._retry_mix(session, app.state.settings, project) is None
    assert len(await handoff.retry_failed_mixes(app.state.database, app.state.settings)) == 1
    assert calls == [ids["audio_project_id"]]


def test_a_mix_is_sized_before_it_is_rendered(tmp_path: Any) -> None:
    from app.audio import reclaim

    fourteen_minutes = reclaim.mix_bytes_needed(840, sample_rate=48_000, bit_depth=24, tracks=3)
    # A master and three stems of 14 minutes of 24-bit stereo: close to a gigabyte.
    assert 950_000_000 < fourteen_minutes < 1_300_000_000
    free = reclaim.free_bytes(tmp_path / "not" / "made" / "yet")
    assert free is not None and free > 0


@pytest.mark.asyncio
async def test_a_mix_that_fails_keeps_none_of_its_files(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil as _shutil

    from app.models.audio import AudioAsset, AudioJob
    from apps.api.tests.test_video_editing import seed_video_fixture

    if _shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg missing")
    ids = await seed_video_fixture(app, scene_count=1)

    def boom(*args: Any, **kwargs: Any) -> None:
        raise OSError(28, "No space left on device")

    async def fine(*args: Any, **kwargs: Any) -> None:
        return None

    # The fixture has no approved visual style; that gate is not what is tested here.
    monkeypatch.setattr(AudioProductionService, "_validate_visual_project", fine)
    async with app.state.database.session_factory() as session:
        service = AudioProductionService(session, settings=app.state.settings)
        for asset in (
            await session.scalars(
                select(AudioAsset).where(AudioAsset.audio_project_id == ids["audio_project_id"])
            )
        ).all():
            asset.status, asset.rights_status = "ready", "licensed"
            content = await service.storage.read(asset.storage_key)
            asset.sha256, asset.size_bytes = hashlib.sha256(content).hexdigest(), len(content)
        await session.commit()
        try:
            queued = await service.request_mix(ids["audio_project_id"])
        except AudioWorkflowError as exc:
            await service.close()
            pytest.skip(f"fixture cannot be mixed: {exc}")
        job = await session.get(AudioJob, queued.id)
        # Everything is rendered and saved; the very last step then fails.
        monkeypatch.setattr(AudioProductionService, "_create_quality_review", boom)
        with pytest.raises(OSError):
            await service.render_mix(job)
        project = await session.get(AudioProject, ids["audio_project_id"])
        await session.refresh(project)
        assert project.status == "failed"
        assert "No space left" in (project.last_error or "")
        left = (
            await session.scalars(
                select(AudioAsset.storage_key).where(AudioAsset.storage_key.like("%/mix-%"))
            )
        ).all()
        assert list(left) == []
        assert not list(service.storage.root.glob(f"audio/{ids['audio_project_id']}/*/mix-*"))
        await service.close()
