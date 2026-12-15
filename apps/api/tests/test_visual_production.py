from __future__ import annotations

import asyncio
import base64
import os
import sys
import threading
import time
import uuid
from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace
from typing import Any

import pytest
from app.models import (
    ResearchCitation,
    ResearchClaimEvidence,
    ResearchSource,
    ScriptChapter,
    ScriptProject,
    ScriptScene,
    ScriptVersion,
    VisualAsset,
    VisualProject,
    VisualRenderJob,
)
from app.visual.agents import (
    ArchivalAssetResearchAgent,
    SceneToAssetPlanningAgent,
    VisualDirectorAgent,
    VisualQualityAgent,
)
from app.visual.providers import OpenAIImageGenerationProvider
from app.visual.renderers import RenderCancelled, _run_cancellable_process
from app.visual.storage import LocalAssetStorage, StorageError
from app.visual.worker import VisualRenderWorker
from apps.api.tests.test_storytelling import seed_ready_research_input
from httpx import AsyncClient
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import select


async def seed_approved_script(app: Any) -> dict[str, uuid.UUID]:
    proposal_id, dossier_id, claim_id = await seed_ready_research_input(app)
    now = datetime.now(UTC)
    project_id = uuid.uuid4()
    version_id = uuid.uuid4()
    chapter_id = uuid.uuid4()
    scene_id = uuid.uuid4()
    source_id = uuid.uuid4()
    citation_id = uuid.uuid4()
    async with app.state.database.session_factory() as session:
        project = ScriptProject(
            id=project_id,
            proposal_id=proposal_id,
            research_dossier_id=dossier_id,
            title="Visual production test documentary",
            status="approved",
            progress=1.0,
            config={"allow_model_processing": True},
            research_cutoff_at=now,
            active_version_id=version_id,
            version_number=1,
            integrity_status="PASS",
            created_at=now,
            updated_at=now,
        )
        session.add(project)
        await session.flush()
        session.add(
            ScriptVersion(
                id=version_id,
                project_id=project_id,
                version_number=1,
                status="approved",
                title="Visual production test documentary",
                central_question="What can this dated source support?",
                narrative_approach="evidence-led",
                intended_runtime_minutes=1,
                word_count=100,
                estimated_runtime_minutes=1.0,
                narrative_brief={},
                architecture={},
                retention_blueprint={},
                integrity_report={"status": "PASS"},
                content_hash="a" * 64,
                created_at=now,
                approved_at=now,
            )
        )
        await session.flush()
        session.add(
            ScriptChapter(
                id=chapter_id,
                version_id=version_id,
                chapter_key="chapter-01",
                order_index=0,
                title="The source record",
                purpose="Set a bounded historical context.",
                opening_question="What does the record show?",
                ending="Keep the source limits visible.",
                estimated_duration_seconds=15,
                word_allocation=35,
                scene_ids=[str(scene_id)],
            )
        )
        await session.flush()
        session.add(
            ScriptScene(
                id=scene_id,
                version_id=version_id,
                chapter_id=chapter_id,
                scene_key="scene-01",
                order_index=0,
                title="A dated route",
                purpose="Show a source-backed route without adding unsourced borders.",
                narration_block_ids=[],
                visual_intention="A route map with a cited date and explicit boundary limitations.",
                visual_category="map",
                estimated_duration_seconds=12,
                claim_ids=[str(claim_id)],
                factual_constraints=["Do not add territorial borders not present in the source."],
                animation_opportunities=[],
                transition="Return to the cited record.",
            )
        )
        session.add(
            ResearchSource(
                id=source_id,
                dossier_id=dossier_id,
                source_hash="b" * 64,
                title="Dated route register",
                url="https://example.org/archive/route-register",
                publisher="Example Historical Archive",
                author="Archive staff",
                published_at=now,
                event_date=datetime(1914, 6, 28, tzinfo=UTC),
                source_type="archival_record",
                provider="user_source",
                access_level="metadata_only",
                license_name=None,
                excerpt="A route register describing a documented movement.",
                independence_group="archive-record",
                independence_rationale="A source record entered for an isolated visual test.",
                evaluation_score=0.8,
                evaluation={"reviewed": True},
                retrieved_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()
        session.add(
            ResearchCitation(
                id=citation_id,
                dossier_id=dossier_id,
                source_id=source_id,
                citation_hash="c" * 64,
                reference="Register, entry 14",
                locator="folio 14r",
                quote="A dated route entry recorded on 28 June 1914.",
                quote_verified=True,
                created_at=now,
            )
        )
        await session.flush()
        session.add(
            ResearchClaimEvidence(
                claim_id=claim_id,
                source_id=source_id,
                citation_id=citation_id,
                relationship="supports",
                confidence="medium",
                rationale="This record supports the cited scene context.",
                added_by="human",
                created_at=now,
            )
        )
        await session.commit()
    return {
        "script_project_id": project_id,
        "script_version_id": version_id,
        "scene_id": scene_id,
        "claim_id": claim_id,
        "source_id": source_id,
        "citation_id": citation_id,
        "dossier_id": dossier_id,
    }


def test_visual_agents_preserve_style_provenance_and_block_unknown_rights() -> None:
    style = VisualDirectorAgent().generate_style_bible(
        title="Documentary test",
        subject="A dated source with explicit uncertainty.",
    )
    assert style["agent_version"] == "phase5-style-v1"
    assert style["text_layout_rules"]["safe_area_fraction"] == 0.07
    assert "do not copy" in style["originality_note"].casefold()

    plan = SceneToAssetPlanningAgent().plan(
        {
            "scene_key": "scene-01",
            "title": "A changing border",
            "purpose": "Show a historically dated route without unsourced territorial claims.",
            "visual_category": "map",
            "claim_ids": ["claim-1"],
            "estimated_duration_seconds": 12,
        }
    )
    assert plan["production_method"] == "animated_map"
    assert plan["claim_ids"] == ["claim-1"]
    assert "dated_geographic_dataset" in plan["dependencies"]

    rights = ArchivalAssetResearchAgent()
    assert rights.classify_license(None, None) == "unknown"
    assert rights.classify_license("All rights reserved", None) == "restricted"
    assert (
        rights.classify_license("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/")
        == "cc_by"
    )
    assert not rights.can_enter_commercial_package("unknown")


def test_local_asset_storage_round_trip_and_rejects_traversal(tmp_path) -> None:
    storage = LocalAssetStorage(tmp_path / "assets")
    key = "visual/project/asset/v1.gif"
    assert storage._path(key).is_relative_to(storage.root)
    with pytest.raises(StorageError):
        storage._path("visual/../../outside.txt")

    import asyncio

    payload = b"isolated visual test"
    assert asyncio.run(storage.put(key, payload, "application/octet-stream")) == key
    assert asyncio.run(storage.read(key)) == payload
    asyncio.run(storage.delete(key))
    with pytest.raises(FileNotFoundError):
        asyncio.run(storage.read(key))


def test_openai_image_adapter_uses_mock_sdk_response_without_live_request(monkeypatch) -> None:
    image_buffer = BytesIO()
    Image.new("RGB", (16, 12), (42, 90, 80)).save(image_buffer, format="PNG")
    expected = image_buffer.getvalue()
    calls: list[dict[str, Any]] = []

    class FakeImages:
        async def generate(self, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return SimpleNamespace(
                data=[SimpleNamespace(b64_json=base64.b64encode(expected).decode("ascii"))]
            )

    provider = OpenAIImageGenerationProvider(
        api_key=SecretStr("not-a-real-key"),
        model="mock-image-model",
        enabled=True,
    )
    monkeypatch.setattr(provider, "_client", SimpleNamespace(images=FakeImages()))

    import asyncio

    result = asyncio.run(
        provider.generate(
            prompt="A bounded, original scene illustration.",
            size="1024x1024",
            quality="low",
            output_format="png",
        )
    )
    assert result.content == expected
    assert result.model == "mock-image-model"
    assert calls[0]["n"] == 1
    assert calls[0]["response_format"] == "b64_json"


def test_renderer_stops_child_process_after_cancellation(tmp_path) -> None:
    cancellation_event = threading.Event()
    timer = threading.Timer(0.1, cancellation_event.set)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(RenderCancelled):
            _run_cancellable_process(
                [sys.executable, "-c", "import time; time.sleep(20)"],
                cwd=str(tmp_path),
                env=os.environ.copy(),
                timeout_seconds=5,
                cancel_event=cancellation_event,
            )
    finally:
        timer.cancel()
    assert time.monotonic() - started < 5


def test_visual_continuity_agent_blocks_style_and_claim_provenance_mismatches() -> None:
    report = VisualQualityAgent.inspect_continuity(
        scenes=[{"id": "scene-1", "claim_ids": ["claim-1", "claim-2"]}],
        assets=[
            {
                "id": "asset-1",
                "script_scene_id": "scene-1",
                "style_version_id": "old-style",
                "claim_ids": ["claim-1"],
                "asset_metadata": {},
                "approval_status": "approved",
                "status": "approved",
                "production_method": "animated_map",
                "rights_status": "original_work",
            },
            {
                "id": "asset-2",
                "script_scene_id": "scene-1",
                "style_version_id": "current-style",
                "claim_ids": ["claim-1", "claim-2"],
                "asset_metadata": {
                    "source_record": {"citation_id": "citation-1", "claim_id": "claim-other"}
                },
                "approval_status": "approved",
                "status": "approved",
                "production_method": "data_visualization",
                "rights_status": "original_work",
            },
        ],
        active_style_version_id="current-style",
        rights_eligible={"original_work"},
    )
    assert report["status"] == "blocked"
    assert report["critical_finding_count"] == 4
    codes = {item["code"] for item in report["findings"]}
    assert "approved_asset_style_version_mismatch" in codes
    assert "approved_asset_missing_scene_claim_links" in codes
    assert "approved_dated_visual_missing_phase3_citation" in codes
    assert "approved_dated_visual_citation_claim_mismatch" in codes


def test_visual_quality_agent_reports_real_animated_image_metadata(tmp_path) -> None:
    output = tmp_path / "qa.gif"
    frames = [
        Image.effect_noise((80, 45), 45).convert("RGB"),
        Image.effect_noise((80, 45), 90).convert("RGB"),
    ]
    frames[0].save(output, format="GIF", save_all=True, append_images=frames[1:], duration=100)
    for frame in frames:
        frame.close()

    result = VisualQualityAgent.inspect_image(str(output), expected_width=80, expected_height=45)
    assert result["status"] == "requires_human_review"
    assert result["checks"]["valid_image"] is True
    assert result["checks"]["frame_count"] == 2
    assert result["checks"]["all_frames_decodable"] is True
    assert result["score"] is None


@pytest.mark.asyncio
async def test_visual_api_requires_approved_style_and_runs_persistent_map_preview(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app: Any,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = await seed_approved_script(app)
    app.state.visual_service.storage = LocalAssetStorage(tmp_path / "visual-assets")

    create = await client.post(
        "/api/v1/visual/projects",
        headers={**admin_headers, "Idempotency-Key": "phase5-project-create"},
        json={
            "script_project_id": str(ids["script_project_id"]),
            "script_version_id": str(ids["script_version_id"]),
        },
    )
    assert create.status_code == 201, create.text
    project_id = create.json()["id"]

    plan_before_style = await client.post(
        f"/api/v1/visual/scenes/{ids['scene_id']}/plan?visual_project_id={project_id}",
        headers={**admin_headers, "Idempotency-Key": "phase5-plan-before-style"},
        json={"method_override": None, "note": ""},
    )
    assert plan_before_style.status_code == 409

    generated_style = await client.post(
        f"/api/v1/visual/projects/{project_id}/style/generate",
        headers={**admin_headers, "Idempotency-Key": "phase5-style-generate"},
        json={"preferences": {}, "revision_note": ""},
    )
    assert generated_style.status_code == 201, generated_style.text
    assert generated_style.json()["status"] == "draft"

    approved_style = await client.post(
        f"/api/v1/visual/projects/{project_id}/style/approve",
        headers={**admin_headers, "Idempotency-Key": "phase5-style-approve"},
        json={"note": "Human approved the visual language for the isolated test."},
    )
    assert approved_style.status_code == 200, approved_style.text
    assert approved_style.json()["status"] == "approved"

    workflow = await client.post(
        f"/api/v1/visual/projects/{project_id}/plan",
        headers={**admin_headers, "Idempotency-Key": "phase5-plan-project"},
    )
    assert workflow.status_code == 200, workflow.text
    assert workflow.json()["status"] == "planned"
    assert workflow.json()["completed_count"] == 1

    scene_response = await client.get(
        f"/api/v1/visual/projects/{project_id}/scenes", headers=admin_headers
    )
    assert scene_response.status_code == 200, scene_response.text
    scene = scene_response.json()["items"][0]
    assert scene["source_references"][0]["source_reference"] == str(ids["citation_id"])
    assert scene["source_references"][0]["event_date"].startswith("1914-06-28")

    early_approval = await client.post(
        f"/api/v1/visual/projects/{project_id}/approve",
        headers={**admin_headers, "Idempotency-Key": "phase5-approve-before-assets"},
        json={"note": "Should remain blocked."},
    )
    assert early_approval.status_code == 409

    unlinked_source = await client.post(
        "/api/v1/visual/maps/generate",
        headers={**admin_headers, "Idempotency-Key": "phase5-map-unlinked-source"},
        json={
            "visual_project_id": project_id,
            "scene_id": str(ids["scene_id"]),
            "title": "Dated route",
            "source_reference": "https://example.org/unlinked-source",
            "date_context": "28 June 1914",
            "boundary_status": "No political boundary layer is shown.",
            "points": [
                {"longitude": 36.82, "latitude": -1.29},
                {"longitude": 39.67, "latitude": -4.04},
            ],
        },
    )
    assert unlinked_source.status_code == 409

    map_response = await client.post(
        "/api/v1/visual/maps/generate",
        headers={**admin_headers, "Idempotency-Key": "phase5-map-render"},
        json={
            "visual_project_id": project_id,
            "scene_id": str(ids["scene_id"]),
            "title": "Dated route",
            "source_reference": str(ids["citation_id"]),
            "date_context": "28 June 1914",
            "boundary_status": "No political boundary layer is shown.",
            "points": [
                {"longitude": 36.82, "latitude": -1.29},
                {"longitude": 39.67, "latitude": -4.04},
            ],
            "width": 320,
            "height": 180,
            "frame_rate": 2,
            "duration_seconds": 1,
        },
    )
    assert map_response.status_code == 202, map_response.text
    job_id = map_response.json()["id"]
    asset_id = map_response.json()["asset_id"]

    worker = VisualRenderWorker(app.state.visual_service, worker_id="phase5-test-worker")
    assert await worker.run_once() is True

    job_response = await client.get(f"/api/v1/visual/render-jobs/{job_id}", headers=admin_headers)
    assert job_response.status_code == 200
    assert job_response.json()["status"] == "completed"

    asset_response = await client.get(f"/api/v1/visual/assets/{asset_id}", headers=admin_headers)
    assert asset_response.status_code == 200, asset_response.text
    asset = asset_response.json()
    assert asset["status"] == "draft"
    assert asset["rights_status"] == "original_work"
    assert asset["content_type"] == "image/gif"
    assert asset["file_sha256"]
    assert asset["asset_metadata"]["source_reference_id"] == str(ids["citation_id"])
    assert asset["asset_metadata"]["source_record"]["source_id"] == str(ids["source_id"])

    file_response = await client.get(
        f"/api/v1/visual/assets/{asset_id}/file", headers=admin_headers
    )
    assert file_response.status_code == 200
    assert file_response.headers["content-type"].startswith("image/gif")
    assert file_response.content.startswith((b"GIF87a", b"GIF89a"))
    with Image.open(BytesIO(file_response.content)) as rendered:
        assert rendered.size == (320, 180)
        assert rendered.n_frames >= 2

    chart_response = await client.post(
        "/api/v1/visual/visualizations/generate",
        headers={**admin_headers, "Idempotency-Key": "phase5-chart-render"},
        json={
            "visual_project_id": project_id,
            "scene_id": str(ids["scene_id"]),
            "title": "Reviewed comparison",
            "subtitle": "A sourced chart preview",
            "source_reference": str(ids["citation_id"]),
            "date_context": "1914 source record",
            "values": [
                {"label": "Entry 1", "value": 12},
                {"label": "Entry 2", "value": 18},
            ],
            "width": 320,
            "height": 180,
            "frame_rate": 2,
            "duration_seconds": 1,
        },
    )
    assert chart_response.status_code == 202, chart_response.text
    assert await worker.run_once() is True
    chart_asset_id = chart_response.json()["asset_id"]
    chart_asset = await client.get(f"/api/v1/visual/assets/{chart_asset_id}", headers=admin_headers)
    assert chart_asset.status_code == 200
    assert chart_asset.json()["content_type"] == "image/gif"
    assert chart_asset.json()["asset_metadata"]["render_result"]["template"] == "chart"
    chart_file = await client.get(
        f"/api/v1/visual/assets/{chart_asset_id}/file", headers=admin_headers
    )
    assert chart_file.status_code == 200
    with Image.open(BytesIO(chart_file.content)) as rendered_chart:
        assert rendered_chart.size == (320, 180)
        assert rendered_chart.n_frames >= 2

    cancellation_response = await client.post(
        "/api/v1/visual/maps/generate",
        headers={**admin_headers, "Idempotency-Key": "phase5-map-cancel"},
        json={
            "visual_project_id": project_id,
            "scene_id": str(ids["scene_id"]),
            "title": "Cancellable route preview",
            "source_reference": str(ids["citation_id"]),
            "date_context": "1914 source record",
            "boundary_status": "Illustrative route only.",
            "points": [
                {"longitude": 36.82, "latitude": -1.29},
                {"longitude": 39.67, "latitude": -4.04},
            ],
            "width": 320,
            "height": 180,
            "frame_rate": 2,
            "duration_seconds": 1,
        },
    )
    assert cancellation_response.status_code == 202, cancellation_response.text
    cancellation_job_id = cancellation_response.json()["id"]
    cancellation_asset_id = cancellation_response.json()["asset_id"]
    render_started = asyncio.Event()

    async def wait_for_cancellation(
        job_id: uuid.UUID,
        *,
        cancellation_event: threading.Event | None = None,
        cancellation_async_event: asyncio.Event | None = None,
    ) -> None:
        assert cancellation_event is not None
        assert cancellation_async_event is not None
        render_started.set()
        await cancellation_async_event.wait()
        raise RenderCancelled(f"Render {job_id} was cancelled by operator.")

    monkeypatch.setattr(app.state.visual_service, "process_render_job", wait_for_cancellation)
    cancellation_worker = VisualRenderWorker(
        app.state.visual_service, worker_id="phase5-cancel-test-worker"
    )
    cancellation_task = asyncio.create_task(cancellation_worker.run_once())
    await asyncio.wait_for(render_started.wait(), timeout=3)
    cancel_request = await client.post(
        f"/api/v1/visual/render-jobs/{cancellation_job_id}/cancel", headers=admin_headers
    )
    assert cancel_request.status_code == 200, cancel_request.text
    assert cancel_request.json()["status"] == "cancel_requested"
    assert await asyncio.wait_for(cancellation_task, timeout=5) is True
    cancelled_job = await client.get(
        f"/api/v1/visual/render-jobs/{cancellation_job_id}", headers=admin_headers
    )
    cancelled_asset = await client.get(
        f"/api/v1/visual/assets/{cancellation_asset_id}", headers=admin_headers
    )
    assert cancelled_job.json()["status"] == "cancelled"
    assert cancelled_asset.json()["status"] == "cancelled"

    quality_response = await client.get(
        f"/api/v1/visual/assets/{asset_id}/quality", headers=admin_headers
    )
    assert quality_response.status_code == 200
    assert quality_response.json()["current_status"] == "requires_human_review"
    assert quality_response.json()["reports"][0]["checks"]["all_frames_decodable"] is True

    approved_asset = await client.post(
        f"/api/v1/visual/assets/{asset_id}/review",
        headers={**admin_headers, "Idempotency-Key": "phase5-asset-review"},
        json={"action": "approve", "note": "Preview, cited source, and rights reviewed."},
    )
    assert approved_asset.status_code == 200, approved_asset.text
    assert approved_asset.json()["approval_status"] == "approved"

    project_quality = await client.get(
        f"/api/v1/visual/projects/{project_id}/quality", headers=admin_headers
    )
    assert project_quality.status_code == 200
    assert project_quality.json()["continuity"]["status"] == "clear_for_final_human_review"
    assert project_quality.json()["continuity"]["critical_finding_count"] == 0

    approved_project = await client.post(
        f"/api/v1/visual/projects/{project_id}/approve",
        headers={**admin_headers, "Idempotency-Key": "phase5-final-visual-approval"},
        json={"note": "The only scene has a reviewed source-backed preview."},
    )
    assert approved_project.status_code == 200, approved_project.text
    assert approved_project.json()["status"] == "approved"

    async with app.state.database.session_factory() as session:
        final_asset = await session.get(VisualAsset, uuid.UUID(asset_id))
        stored_project = await session.get(VisualProject, uuid.UUID(project_id))
        stored_job = await session.get(VisualRenderJob, uuid.UUID(job_id))
        assert final_asset is not None and final_asset.file_size_bytes > 100
        assert stored_project is not None and stored_project.status == "approved"
        assert stored_job is not None and stored_job.attempt_count == 1
        count = len((await session.scalars(select(VisualAsset))).all())
        assert count >= 2  # the durable plan brief and rendered preview are separate assets


def test_visual_style_bible_adapts_to_niche_context() -> None:
    bible = VisualDirectorAgent().generate_style_bible(
        title="Border rivers",
        subject="How rivers shaped contested borders.",
        preferences={"niche_context": "audience: geopolitics viewers; focus areas: Borders"},
    )
    assert "Calibrated for audience: geopolitics viewers" in bible["visual_concept"]
    assert bible["audience_context"] == ("audience: geopolitics viewers; focus areas: Borders")
    # An explicit user concept always wins over the niche-derived default.
    explicit = VisualDirectorAgent().generate_style_bible(
        title="Border rivers",
        subject="How rivers shaped contested borders.",
        preferences={
            "visual_concept": "Hand-inked atlas style.",
            "niche_context": "audience: anyone",
        },
    )
    assert explicit["visual_concept"] == "Hand-inked atlas style."
