from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from httpx import AsyncClient

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.asyncio
async def test_langgraph_foundation_workflow_executes_and_persists(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    response = await client.post(
        "/api/v1/orchestration/test",
        headers=admin_headers,
        json={"task": "Return a short foundation acknowledgement."},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["workflow_name"] == "foundation_test"
    assert payload["status"] == "success"
    assert payload["provider"] == "openai"
    assert payload["fallback_used"] is False
    assert payload["persistence_status"] == "persisted"
    assert payload["response"] == "openai test response"

    from app.models import WorkflowRun
    from sqlalchemy import select

    async with app.state.database.session_factory() as session:
        run = await session.scalar(select(WorkflowRun))
    assert run is not None
    assert run.status == "success"
    assert run.workflow_name == "foundation_test"


@pytest.mark.asyncio
async def test_workflow_retries_to_ollama_and_records_fallback(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    from app.services.llm.errors import ErrorCategory, ProviderError

    app.state.test_providers["openai"].behavior = lambda _: ProviderError(
        "openai", ErrorCategory.TIMEOUT
    )
    response = await client.post(
        "/api/v1/orchestration/test",
        headers=admin_headers,
        json={"task": "Exercise fallback."},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["provider"] == "ollama"
    assert payload["fallback_used"] is True
    assert payload["status"] == "success"

    from app.models import AIRequestLog
    from sqlalchemy import select

    async with app.state.database.session_factory() as session:
        rows = list((await session.scalars(select(AIRequestLog))).all())
    assert [(row.provider_name, row.status, row.fallback_used) for row in rows] == [
        ("openai", "failed", False),
        ("ollama", "success", True),
    ]


@pytest.mark.asyncio
async def test_workflow_failure_returns_failure_not_fake_success(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    from app.services.llm.errors import ErrorCategory, ProviderError

    app.state.test_providers["openai"].behavior = lambda _: ProviderError(
        "openai", ErrorCategory.AUTHENTICATION
    )
    response = await client.post(
        "/api/v1/orchestration/test",
        headers=admin_headers,
        json={"task": "This must fail honestly."},
    )
    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "failed"
    assert payload["response"] is None
    assert payload["error_category"] == "authentication"
    assert "credential" in payload["error_message"].lower()


@pytest.mark.asyncio
async def test_workflow_failure_with_unavailable_fallback_is_recorded(
    client: AsyncClient,
    admin_headers: dict[str, str],
    app,
) -> None:
    from app.services.llm.errors import ErrorCategory, ProviderError

    app.state.test_providers["openai"].behavior = lambda _: ProviderError(
        "openai", ErrorCategory.TIMEOUT
    )
    app.state.test_providers["ollama"].behavior = lambda _: ProviderError(
        "ollama", ErrorCategory.NETWORK
    )
    response = await client.post(
        "/api/v1/orchestration/test",
        headers=admin_headers,
        json={"task": "Both providers fail."},
    )
    assert response.status_code == 503
    assert response.json()["status"] == "failed"
    assert response.json()["fallback_used"] is True
    assert response.json()["error_category"] == "network"


@pytest.mark.asyncio
async def test_activity_contains_metadata_without_prompt_text(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    private_task = "SENSITIVE USER TEXT MUST NOT BE PERSISTED"
    await client.post(
        "/api/v1/orchestration/test",
        headers=admin_headers,
        json={"task": private_task},
    )
    response = await client.get("/api/v1/system/activity", headers=admin_headers)
    assert response.status_code == 200
    body = response.text
    assert "foundation_test" in body
    assert private_task not in body


def test_alembic_upgrade_creates_foundation_tables(tmp_path: Path) -> None:
    database_path = tmp_path / "migration.sqlite3"
    url = f"sqlite+aiosqlite:///{database_path}"
    environment = os.environ.copy()
    environment["DATABASE_URL"] = url
    environment["ENVIRONMENT"] = "test"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head"],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    with sqlite3.connect(database_path) as connection:
        table_names = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        narration_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(audio_narrations)")
        }
        rights_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(audio_rights_records)")
        }
    assert {
        "workflow_runs",
        "ai_request_logs",
        "system_audit_events",
        "script_projects",
        "script_runs",
        "script_versions",
        "script_supplemental_research_requests",
        "alembic_version",
    } <= table_names
    assert {
        "audio_projects",
        "audio_style_versions",
        "audio_voice_profiles",
        "audio_assets",
        "audio_narrations",
        "audio_cues",
        "audio_timeline_entries",
        "audio_stems",
        "audio_jobs",
        "audio_voice_auditions",
        "audio_rights_records",
        "audio_pronunciations",
        "audio_alignment_records",
        "audio_mix_sessions",
        "audio_quality_reviews",
        "audio_agent_runs",
        "audio_cost_records",
        "audio_approval_events",
        "audio_provider_health",
    } <= table_names
    assert {"source_asset_ids", "voice_profile_id"} <= narration_columns
    assert "voice_profile_id" in rights_columns
    assert {
        "video_projects",
        "video_timeline_versions",
        "video_timeline_tracks",
        "video_timeline_clips",
        "video_transition_presets",
        "video_subtitle_tracks",
        "video_subtitle_segments",
        "video_render_profiles",
        "video_render_workers",
        "video_render_jobs",
        "video_render_outputs",
        "video_qa_reports",
        "video_qc_findings",
        "video_editorial_revisions",
        "video_approvals",
        "video_delivery_packages",
    } <= table_names
    with sqlite3.connect(database_path) as connection:
        profile_keys = {
            row[0] for row in connection.execute("SELECT key FROM video_render_profiles")
        }
        preset_keys = {
            row[0] for row in connection.execute("SELECT key FROM video_transition_presets")
        }
    assert {"youtube_1080p", "proxy_preview", "review_1080p"} <= profile_keys
    assert {"cut", "dissolve", "fade_to_black", "fade_from_black", "wipe_left"} <= preset_keys


def test_phase4_migration_downgrade_is_sqlite_compatible(tmp_path: Path) -> None:
    database_path = tmp_path / "phase4-migration.sqlite3"
    url = f"sqlite+aiosqlite:///{database_path}"
    environment = os.environ.copy()
    environment["DATABASE_URL"] = url
    environment["ENVIRONMENT"] = "test"
    upgrade = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head"],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert upgrade.returncode == 0, upgrade.stdout + upgrade.stderr

    with sqlite3.connect(database_path) as connection:
        table_names = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        job_columns = {row[1] for row in connection.execute("PRAGMA table_info(intelligence_jobs)")}
    assert "script_projects" in table_names
    assert "script_scenes" in table_names
    assert {
        "visual_projects",
        "visual_style_versions",
        "visual_assets",
        "visual_asset_sources",
        "visual_render_jobs",
        "visual_quality_reports",
        "visual_approval_events",
        "visual_cost_records",
        "visual_render_workers",
    } <= table_names
    assert "script_project_id" in job_columns

    downgrade = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "apps/api/alembic.ini",
            "downgrade",
            "5d0a9c47f2b1",
        ],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert downgrade.returncode == 0, downgrade.stdout + downgrade.stderr

    with sqlite3.connect(database_path) as connection:
        table_names = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        job_columns = {row[1] for row in connection.execute("PRAGMA table_info(intelligence_jobs)")}
    assert "script_projects" not in table_names
    assert "script_scenes" not in table_names
    assert "research_dossiers" in table_names
    assert not any(name.startswith("visual_") for name in table_names)
    assert not any(name.startswith("audio_") for name in table_names)
    assert "script_project_id" not in job_columns


def test_phase7_migration_downgrade_is_sqlite_compatible(tmp_path: Path) -> None:
    database_path = tmp_path / "phase7-migration.sqlite3"
    url = f"sqlite+aiosqlite:///{database_path}"
    environment = os.environ.copy()
    environment["DATABASE_URL"] = url
    environment["ENVIRONMENT"] = "test"
    upgrade = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head"],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert upgrade.returncode == 0, upgrade.stdout + upgrade.stderr
    with sqlite3.connect(database_path) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert "video_render_jobs" in tables

    downgrade = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "apps/api/alembic.ini",
            "downgrade",
            "b8cb3e6b5a0e",
        ],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert downgrade.returncode == 0, downgrade.stdout + downgrade.stderr
    with sqlite3.connect(database_path) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert "video_render_jobs" not in tables
    assert "audio_projects" in tables

    reupgrade = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head"],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert reupgrade.returncode == 0, reupgrade.stdout + reupgrade.stderr
