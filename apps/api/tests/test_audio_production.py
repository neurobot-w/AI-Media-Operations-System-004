from __future__ import annotations

import struct
import subprocess
import uuid
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from app.audio.agents import (
    AudioQualityAndRightsAgent,
    PronunciationAndNarrationPreparationAgent,
    VoiceCastingAndDirectionAgent,
)
from app.audio.processing import FFmpegAudioProcessor
from app.audio.providers import build_audio_providers
from app.audio.worker import AudioBackgroundWorker
from app.core.config import Settings
from app.models import (
    AudioCue,
    AudioJob,
    NarrationBlock,
    ScriptChapter,
    ScriptProject,
    ScriptScene,
    ScriptVersion,
)
from apps.api.tests.test_storytelling import seed_ready_research_input
from httpx import AsyncClient


def _write_test_wave(path: Path, *, sample_rate: int = 48_000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame_count = sample_rate
    sample = struct.pack("<h", 4_000)
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(2)
        audio.setsampwidth(2)
        audio.setframerate(sample_rate)
        audio.writeframes(sample * frame_count * 2)


async def seed_approved_audio_script(app: Any) -> dict[str, uuid.UUID]:
    proposal_id, dossier_id, _ = await seed_ready_research_input(app)
    now = datetime.now(UTC)
    script_project_id = uuid.uuid4()
    script_version_id = uuid.uuid4()
    chapter_id = uuid.uuid4()
    narration_block_id = uuid.uuid4()
    scene_id = uuid.uuid4()
    async with app.state.database.session_factory() as session:
        session.add(
            ScriptProject(
                id=script_project_id,
                proposal_id=proposal_id,
                research_dossier_id=dossier_id,
                title="Audio workflow test documentary",
                status="approved",
                progress=1.0,
                config={"allow_model_processing": False},
                research_cutoff_at=now,
                active_version_id=script_version_id,
                version_number=1,
                integrity_status="PASS",
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()
        session.add(
            ScriptVersion(
                id=script_version_id,
                project_id=script_project_id,
                version_number=1,
                status="approved",
                title="Audio workflow test documentary",
                central_question="What does the source show?",
                narrative_approach="Evidence-led documentary narration.",
                intended_runtime_minutes=1,
                word_count=12,
                estimated_runtime_minutes=0.1,
                narrative_brief={},
                architecture={},
                retention_blueprint={},
                integrity_report={"status": "PASS"},
                content_hash="d" * 64,
                created_at=now,
                approved_at=now,
            )
        )
        await session.flush()
        session.add(
            ScriptChapter(
                id=chapter_id,
                version_id=script_version_id,
                chapter_key="chapter-01",
                order_index=0,
                title="The source",
                purpose="Introduce a bounded source record.",
                opening_question="What can this document tell us?",
                ending="Keep the record's limits visible.",
                estimated_duration_seconds=20,
                word_allocation=30,
                scene_ids=[str(scene_id)],
            )
        )
        await session.flush()
        session.add(
            NarrationBlock(
                id=narration_block_id,
                chapter_id=chapter_id,
                block_key="block-01",
                order_index=0,
                text="On 28 June 1914, the record described a documented event.",
                delivery_notes="Measured and clear.",
                scene_ids=[str(scene_id)],
                word_count=11,
            )
        )
        await session.flush()
        session.add(
            ScriptScene(
                id=scene_id,
                version_id=script_version_id,
                chapter_id=chapter_id,
                scene_key="scene-01",
                order_index=0,
                title="A dated document",
                purpose="Show the record without adding unsupported detail.",
                narration_block_ids=[str(narration_block_id)],
                visual_intention="A source page with a visible date.",
                visual_category="archival_document",
                estimated_duration_seconds=20,
                claim_ids=[],
                factual_constraints=["Do not treat this source as proof beyond its scope."],
                animation_opportunities=[],
                transition="Return to the source wording.",
            )
        )
        await session.commit()
    return {
        "script_project_id": script_project_id,
        "script_version_id": script_version_id,
        "chapter_id": chapter_id,
        "narration_block_id": narration_block_id,
        "scene_id": scene_id,
    }


@pytest.mark.asyncio
async def test_audio_project_routes_sync_approved_script_and_report_total(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app: Any,
) -> None:
    source = await seed_approved_audio_script(app)
    created = await client.post(
        "/api/v1/audio/projects",
        headers=admin_headers,
        json={"script_project_id": str(source["script_project_id"])},
    )
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]
    assert created.json()["settings"]["sample_rate"] == 48_000

    listing = await client.get("/api/v1/audio/projects?limit=1", headers=admin_headers)
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert len(listing.json()["items"]) == 1

    snapshot = await client.get(f"/api/v1/audio/projects/{project_id}", headers=admin_headers)
    assert snapshot.status_code == 200
    body = snapshot.json()
    assert len(body["narrations"]) == 1
    assert body["narrations"][0]["source_narration_block_id"] == str(source["narration_block_id"])
    assert body["narrations"][0]["scene_id"] == str(source["scene_id"])
    assert body["phase_integration"]["phase4_narration_block_count"] == 1

    style = await client.post(
        f"/api/v1/audio/projects/{project_id}/style",
        headers=admin_headers,
        json={"preferences": {"identity": "Original, restrained documentary sound."}},
    )
    assert style.status_code == 201, style.text
    assert style.json()["status"] == "draft"
    assert "do not copy" in style.json()["style_bible"]["originality_note"].casefold()


@pytest.mark.asyncio
async def test_audio_cue_editing_is_limited_to_drafts_and_ignores_null_updates(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app: Any,
) -> None:
    source = await seed_approved_audio_script(app)
    project_response = await client.post(
        "/api/v1/audio/projects",
        headers=admin_headers,
        json={"script_project_id": str(source["script_project_id"])},
    )
    assert project_response.status_code == 201, project_response.text
    project_id = project_response.json()["id"]

    cue_response = await client.post(
        f"/api/v1/audio/projects/{project_id}/cues",
        headers=admin_headers,
        json={
            "cue_type": "ambience",
            "description": "Quiet source-room tone",
            "scene_id": str(source["scene_id"]),
            "start_seconds": 2,
            "duration_seconds": 8,
        },
    )
    assert cue_response.status_code == 201, cue_response.text
    cue_id = cue_response.json()["id"]

    updated = await client.patch(
        f"/api/v1/audio/projects/{project_id}/cues/{cue_id}",
        headers=admin_headers,
        json={"description": "  Revised room tone  ", "start_seconds": 5},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["description"] == "Revised room tone"
    assert updated.json()["start_seconds"] == 5

    unchanged = await client.patch(
        f"/api/v1/audio/projects/{project_id}/cues/{cue_id}",
        headers=admin_headers,
        json={"start_seconds": None},
    )
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["start_seconds"] == 5

    async with app.state.database.session_factory() as session:
        cue = await session.get(AudioCue, uuid.UUID(cue_id))
        assert cue is not None
        cue.status = "completed"
        await session.commit()
    immutable = await client.patch(
        f"/api/v1/audio/projects/{project_id}/cues/{cue_id}",
        headers=admin_headers,
        json={"description": "Do not rewrite a generated cue"},
    )
    assert immutable.status_code == 409


@pytest.mark.asyncio
async def test_audio_worker_claims_and_records_permanent_job_failure(
    app: Any,
) -> None:
    source = await seed_approved_audio_script(app)
    from app.audio.workflow import AudioProductionService

    async with app.state.database.session_factory() as session:
        project = await AudioProductionService(session, settings=app.state.settings).create_project(
            source["script_project_id"]
        )
        job = AudioJob(
            id=uuid.uuid4(),
            audio_project_id=project.id,
            job_type="unsupported-test-job",
            status="queued",
            payload={},
            result={},
            idempotency_key=None,
            requested_by=None,
            priority=0,
            attempts=0,
            max_attempts=1,
            scheduled_at=datetime.now(UTC),
            cancel_requested=False,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        session.add(job)
        await session.commit()
        job_id = job.id

    worker = AudioBackgroundWorker(
        app.state.database,
        settings=app.state.settings,
        worker_id="audio-test-worker",
    )
    assert await worker.run_once() is True
    async with app.state.database.session_factory() as session:
        saved = await session.get(AudioJob, job_id)
    assert saved is not None
    assert saved.status == "failed"
    assert saved.attempts == 1
    assert saved.error_code == "AudioWorkflowError"


def test_audio_agents_preserve_uncertainty_and_rights_review() -> None:
    prepared, transformations = PronunciationAndNarrationPreparationAgent.prepare_text(
        "On 28 June 1914, the source mentions Nyerere.",
        [
            {
                "term": "Nyerere",
                "spoken_form": "Nyeh-reh-reh",
                "status": "approved",
            }
        ],
    )
    assert "twenty-eighth of June" in prepared
    assert "nineteen fourteen" in prepared
    assert "Nyeh-reh-reh" in prepared
    assert {item["rule"] for item in transformations} == {"calendar_date", "approved_lexicon"}

    candidate = VoiceCastingAndDirectionAgent.evaluate_voice(
        {"voice_id": "voice-a", "language": "en", "accent": "East African English"},
        language="en",
        accent="East African",
    )
    assert candidate["fit_score"] == 0.75
    assert candidate["acoustic_quality"] == "not_assessed_listen_to_audition"
    assert candidate["human_audition_required"] is True

    findings = AudioQualityAndRightsAgent.rights_findings(
        [
            {
                "id": "cleared",
                "rights_status": "licensed",
                "rights_record": {"commercial_use": True},
            },
            {"id": "unknown", "rights_status": "unverified"},
        ]
    )
    assert len(findings) == 2
    assert {item["asset_id"] for item in findings} == {"unknown"}


def test_audio_qa_inspects_pcm_but_still_requires_human_review(tmp_path: Path) -> None:
    source = tmp_path / "clean-audio.wav"
    _write_test_wave(source)
    report = AudioQualityAndRightsAgent.inspect_wave(str(source), expected_sample_rate=48_000)
    assert report["status"] == "requires_human_review"
    assert report["checks"]["hard_clipping"] is True
    assert report["measurements"]["sample_rate"] == 48_000
    assert report["reviewer_type"] == "automated_pcm_signal_checks"


def test_mix_keeps_unmastered_editable_stems_for_each_nonempty_bus(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processor = FFmpegAudioProcessor(Settings(environment="test"))
    output_dir = tmp_path / "mix"
    source_paths = {
        "voice-asset": tmp_path / "voice.wav",
        "music-asset": tmp_path / "music.wav",
    }
    measurements = {
        "input_i": "-20.0",
        "input_tp": "-1.0",
        "input_lra": "5.0",
        "input_thresh": "-30.0",
        "target_offset": "1.0",
    }

    def fake_run(command: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        for value in command:
            if not value.endswith(".wav"):
                continue
            path = Path(value)
            if path.parent == output_dir:
                _write_test_wave(path)
        return subprocess.CompletedProcess(command, 0, b"", b"{}")

    monkeypatch.setattr(processor, "_require_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(processor, "_has_filter", lambda _: True)
    monkeypatch.setattr(processor, "_has_encoder", lambda _: False)
    monkeypatch.setattr(processor, "probe", lambda _: {"duration_seconds": 1.0})
    monkeypatch.setattr(processor, "_run", fake_run)
    monkeypatch.setattr(processor, "_measure_loudness", lambda *_, **__: measurements)
    monkeypatch.setattr(processor, "_extract_loudnorm_json", lambda _: measurements)
    monkeypatch.setattr(processor, "version", lambda: "test-ffmpeg")

    result = processor.mix_project(
        entries=[
            {"audio_asset_id": "voice-asset", "track_type": "narration"},
            {"audio_asset_id": "music-asset", "track_type": "music"},
        ],
        asset_paths={key: str(value) for key, value in source_paths.items()},
        output_directory=output_dir,
        config={"sample_rate": 48_000, "bit_depth": 16},
    )
    assert {"master", "stem-narration", "stem-music"} <= set(result["outputs"])
    assert Path(result["outputs"]["stem-narration"]).is_file()
    assert Path(result["outputs"]["stem-music"]).is_file()


def test_audio_provider_registry_does_not_enable_unconfigured_adapters() -> None:
    assert build_audio_providers(Settings(environment="test")) == {}


def test_audio_style_bible_adapts_to_niche_context() -> None:
    from app.audio.agents import AudioDirectorAgent

    bible = AudioDirectorAgent().generate_style_bible(
        title="Border rivers",
        subject="How rivers shaped contested borders.",
        preferences={"niche_context": "audience: geopolitics viewers"},
    )
    assert "Tuned for audience: geopolitics viewers" in bible["identity"]
    assert bible["audience_context"] == "audience: geopolitics viewers"
