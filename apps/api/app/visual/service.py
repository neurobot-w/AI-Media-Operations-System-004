from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import shutil
import tempfile
import threading
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.niche_context import load_niche_summary, niche_context_text
from app.database.engine import Database
from app.models import (
    ResearchCitation,
    ResearchClaimEvidence,
    ResearchSource,
    ScriptChapter,
    ScriptProject,
    ScriptScene,
    ScriptVersion,
    VisualApprovalEvent,
    VisualAsset,
    VisualAssetSource,
    VisualCostRecord,
    VisualProject,
    VisualQualityReport,
    VisualRenderJob,
    VisualRenderWorker,
    VisualStyleVersion,
)
from app.schemas.visual import (
    AssetReviewIn,
    AssetRightsReviewIn,
    VisualAssetOut,
    VisualProjectCreateIn,
    VisualProjectListOut,
    VisualProjectOut,
    VisualRenderJobListOut,
    VisualRenderJobOut,
    VisualSceneListOut,
    VisualSceneOut,
)
from app.visual import origins
from app.visual.agents import (
    ArchivalAssetResearchAgent,
    BlenderProductionAgent,
    GeoDataVisualizationAgent,
    ImageGenerationAgent,
    MotionGraphicsAgent,
    SceneToAssetPlanningAgent,
    VisualDirectorAgent,
    VisualQualityAgent,
)
from app.visual.connectors import (
    ArchivalCandidate,
    SmithsonianOpenAccessVisualConnector,
    WikimediaCommonsVisualConnector,
)
from app.visual.free_sources import FreeArchiveSearch
from app.visual.origins import MAX_SCENE_SECONDS, OriginsRenderer
from app.visual.providers import (
    AIHordeImageProvider,
    FallbackImageProvider,
    GeminiImageGenerationProvider,
    ImageGenerationProvider,
    OpenAIImageGenerationProvider,
    PollinationsImageProvider,
)
from app.visual.renderers import (
    BlenderCliRenderer,
    ManimCliRenderer,
    PillowMotionGraphicsRenderer,
    RenderCancelled,
    RenderFailed,
)
from app.visual.storage import build_asset_storage

logger = logging.getLogger(__name__)


class VisualNotFound(LookupError):
    pass


class VisualConflict(ValueError):
    pass


class VisualConfigurationError(RuntimeError):
    pass


def utc_now() -> datetime:
    return datetime.now(UTC)


def _json_hash(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _asset_out(row: VisualAsset) -> VisualAssetOut:
    return VisualAssetOut(
        id=row.id,
        visual_project_id=row.visual_project_id,
        script_scene_id=row.script_scene_id,
        style_version_id=row.style_version_id,
        asset_key=row.asset_key,
        title=row.title,
        asset_type=row.asset_type,
        production_method=row.production_method,
        source_type=row.source_type,
        status=row.status,
        rights_status=row.rights_status,
        qa_status=row.qa_status,
        approval_status=row.approval_status,
        storage_key=row.storage_key,
        content_type=row.content_type,
        file_sha256=row.file_sha256,
        file_size_bytes=row.file_size_bytes,
        width=row.width,
        height=row.height,
        duration_seconds=row.duration_seconds,
        frame_rate=row.frame_rate,
        aspect_ratio=row.aspect_ratio,
        source_url=row.source_url,
        provider=row.provider,
        model=row.model,
        claim_ids=list(row.claim_ids or []),
        asset_metadata=dict(row.asset_metadata or {}),
        version_number=row.version_number,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _job_out(row: VisualRenderJob) -> VisualRenderJobOut:
    return VisualRenderJobOut(
        id=row.id,
        visual_project_id=row.visual_project_id,
        asset_id=row.asset_id,
        job_type=row.job_type,
        renderer=row.renderer,
        status=row.status,
        priority=row.priority,
        progress=row.progress,
        attempt_count=row.attempt_count,
        max_attempts=row.max_attempts,
        error_category=row.error_category,
        error_message=row.error_message,
        estimated_cost_usd=row.estimated_cost_usd,
        actual_cost_usd=row.actual_cost_usd,
        output_location=row.output_location,
        created_at=row.created_at,
        started_at=row.started_at,
        completed_at=row.completed_at,
    )


class VisualProductionService:
    """Phase 5 project, approval, asset and asynchronous rendering orchestration."""

    RIGHTS_ELIGIBLE = {
        "public_domain",
        "cc0",
        "cc_by",
        "cc_by_sa",
        "licensed_permission",
        "original_work",
        "provider_terms_reviewed",
    }

    def __init__(
        self,
        database: Database,
        settings: Settings,
        *,
        storage: Any | None = None,
        image_provider: ImageGenerationProvider | None = None,
        wikimedia: WikimediaCommonsVisualConnector | None = None,
        smithsonian: SmithsonianOpenAccessVisualConnector | None = None,
    ) -> None:
        self.database = database
        self.settings = settings
        self.storage = storage or build_asset_storage(settings)
        if image_provider is not None:
            self.image_provider = image_provider
            keyed = None
        elif settings.gemini_api_key.get_secret_value().strip():
            keyed = GeminiImageGenerationProvider(
                api_key=settings.gemini_api_key,
                model=settings.visual_gemini_image_model,
                base_url=settings.gemini_base_url,
                timeout_seconds=settings.visual_image_request_timeout_seconds,
                max_response_bytes=settings.visual_image_max_generation_bytes,
            )
        else:
            keyed = OpenAIImageGenerationProvider(
                api_key=settings.visual_openai_api_key,
                model=settings.visual_openai_image_model,
                enabled=settings.visual_openai_enabled,
                timeout_seconds=settings.visual_image_request_timeout_seconds,
                max_response_bytes=settings.visual_image_max_generation_bytes,
            )
        if keyed is not None:
            # Free, keyless generators stand behind the keyed one, so pictures keep
            # coming when Gemini is out of quota, refuses a prompt, or has no key.
            free: list[ImageGenerationProvider] = []
            if settings.visual_free_image_fallback:
                timeout = settings.visual_image_request_timeout_seconds
                limit = settings.visual_image_max_generation_bytes
                free = [
                    PollinationsImageProvider(timeout_seconds=timeout, max_response_bytes=limit),
                    AIHordeImageProvider(max_response_bytes=limit),
                ]
            self.image_provider = FallbackImageProvider([keyed, *free])
        self.wikimedia = wikimedia or WikimediaCommonsVisualConnector(
            timeout_seconds=settings.research_connector_timeout_seconds
        )
        self.smithsonian = smithsonian or SmithsonianOpenAccessVisualConnector(
            api_key=settings.smithsonian_api_key,
            enabled=settings.visual_smithsonian_enabled,
            timeout_seconds=settings.research_connector_timeout_seconds,
        )
        self.free_archive = FreeArchiveSearch(
            wikimedia=self.wikimedia,
            smithsonian_api_key=settings.smithsonian_api_key,
            pixabay_api_key=settings.pixabay_api_key,
            timeout_seconds=settings.research_connector_timeout_seconds,
        )
        self.origins_renderer = OriginsRenderer()
        # Archive film for scenes (NASA, Internet Archive, Wikimedia Commons, and Pixabay
        # when its key is set). Off in tests,
        # which never reach the network.
        from app.visual.footage import FootageSearch

        self.footage_search: FootageSearch | None = (
            FootageSearch(pixabay_api_key=settings.pixabay_api_key.get_secret_value())
            if settings.environment != "test"
            else None
        )
        self.style_agent = VisualDirectorAgent()
        self.planner_agent = SceneToAssetPlanningAgent()
        self.archival_agent = ArchivalAssetResearchAgent()
        self.geo_agent = GeoDataVisualizationAgent()
        self.image_agent = ImageGenerationAgent()
        self.motion_agent = MotionGraphicsAgent()
        self.blender_agent = BlenderProductionAgent()
        self.qa_agent = VisualQualityAgent()
        self.motion_renderer = PillowMotionGraphicsRenderer()
        self.blender_renderer = BlenderCliRenderer(settings.visual_blender_executable)
        self.manim_renderer = ManimCliRenderer(settings.visual_manim_executable)

    async def close(self) -> None:
        await asyncio.gather(
            self.image_provider.close(),
            self.free_archive.close(),
            self.wikimedia.close(),
            self.smithsonian.close(),
            self.storage.close(),
            return_exceptions=True,
        )

    async def create_project(self, payload: VisualProjectCreateIn) -> VisualProjectOut:
        async with self.database.session_factory() as session:
            script_project = await session.get(ScriptProject, payload.script_project_id)
            if script_project is None:
                raise VisualNotFound("The Phase 4 script project was not found.")
            version_id = payload.script_version_id or script_project.active_version_id
            if version_id is None:
                raise VisualConflict("The script project has no approved active version.")
            version = await session.get(ScriptVersion, version_id)
            if version is None or version.project_id != script_project.id:
                raise VisualNotFound(
                    "The requested script version does not belong to this project."
                )
            if script_project.status != "approved" or version.status != "approved":
                raise VisualConflict("Visual production requires a human-approved Phase 4 script.")
            if script_project.active_version_id != version.id:
                raise VisualConflict(
                    "Visual production must reference the active approved script version."
                )
            existing = await session.scalar(
                select(VisualProject).where(VisualProject.script_version_id == version.id)
            )
            if existing is not None:
                return await self._project_out(session, existing)
            row = VisualProject(
                script_project_id=script_project.id,
                script_version_id=version.id,
                title=(payload.title or version.title)[:500],
                status="awaiting_style",
                config={
                    "aspect_ratio": "16:9",
                    "width": self.settings.visual_default_width,
                    "height": self.settings.visual_default_height,
                    "frame_rate": self.settings.visual_default_frame_rate,
                    "safe_area_fraction": 0.07,
                    "short_form_reframing": "safe_area_only_not_implemented",
                },
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                existing = await session.scalar(
                    select(VisualProject).where(VisualProject.script_version_id == version.id)
                )
                if existing is None:
                    raise VisualConflict("The visual project could not be created.") from None
                return await self._project_out(session, existing)
            await session.refresh(row)
            return await self._project_out(session, row)

    async def list_projects(self, *, limit: int = 50, offset: int = 0) -> VisualProjectListOut:
        async with self.database.session_factory() as session:
            rows = list(
                (
                    await session.scalars(
                        select(VisualProject)
                        .order_by(VisualProject.updated_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
            total = int(await session.scalar(select(func.count(VisualProject.id))) or 0)
            items = [await self._project_out(session, row) for row in rows]
        return VisualProjectListOut(items=items, count=total, limit=limit, offset=offset)

    async def get_project(self, project_id: uuid.UUID) -> VisualProjectOut:
        async with self.database.session_factory() as session:
            project = await session.get(VisualProject, project_id)
            if project is None:
                raise VisualNotFound("The visual project was not found.")
            return await self._project_out(session, project)

    async def _project_out(self, session: Any, project: VisualProject) -> VisualProjectOut:
        scene_count = int(
            await session.scalar(
                select(func.count(ScriptScene.id)).where(
                    ScriptScene.version_id == project.script_version_id
                )
            )
            or 0
        )
        asset_count = int(
            await session.scalar(
                select(func.count(VisualAsset.id)).where(
                    VisualAsset.visual_project_id == project.id
                )
            )
            or 0
        )
        approved = int(
            await session.scalar(
                select(func.count(VisualAsset.id)).where(
                    VisualAsset.visual_project_id == project.id,
                    VisualAsset.approval_status == "approved",
                )
            )
            or 0
        )
        queued = int(
            await session.scalar(
                select(func.count(VisualRenderJob.id)).where(
                    VisualRenderJob.visual_project_id == project.id,
                    VisualRenderJob.status.in_(["queued", "retrying", "running"]),
                )
            )
            or 0
        )
        failed = int(
            await session.scalar(
                select(func.count(VisualRenderJob.id)).where(
                    VisualRenderJob.visual_project_id == project.id,
                    VisualRenderJob.status == "failed",
                )
            )
            or 0
        )
        review = int(
            await session.scalar(
                select(func.count(VisualAsset.id)).where(
                    VisualAsset.visual_project_id == project.id,
                    VisualAsset.approval_status == "pending",
                    VisualAsset.status.in_(["candidate", "draft", "needs_correction"]),
                )
            )
            or 0
        )
        return VisualProjectOut(
            id=project.id,
            script_project_id=project.script_project_id,
            script_version_id=project.script_version_id,
            title=project.title,
            status=project.status,
            active_style_version_id=project.active_style_version_id,
            scene_count=scene_count,
            asset_count=asset_count,
            approved_asset_count=approved,
            queued_render_count=queued,
            failed_render_count=failed,
            awaiting_review_count=review,
            config=dict(project.config or {}),
            created_at=project.created_at,
            updated_at=project.updated_at,
        )

    async def get_style(self, project_id: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            rows = list(
                (
                    await session.scalars(
                        select(VisualStyleVersion)
                        .where(VisualStyleVersion.visual_project_id == project.id)
                        .order_by(VisualStyleVersion.version_number.desc())
                    )
                ).all()
            )
            return {
                "visual_project_id": project.id,
                "active_style_version_id": project.active_style_version_id,
                "versions": [self._style_dict(row) for row in rows],
            }

    async def generate_style(
        self,
        project_id: uuid.UUID,
        preferences: dict[str, Any] | None = None,
        *,
        revision_note: str = "",
    ) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            version = await session.get(ScriptVersion, project.script_version_id)
            if version is None:
                raise VisualConflict("The linked Phase 4 script version is no longer available.")
            current_rows = list(
                (
                    await session.scalars(
                        select(VisualStyleVersion)
                        .where(VisualStyleVersion.visual_project_id == project.id)
                        .order_by(VisualStyleVersion.version_number.desc())
                    )
                ).all()
            )
            preference_payload = dict(preferences or {})
            if not preference_payload.get("niche_context"):
                context = niche_context_text(
                    await load_niche_summary(session), include_editing_style=True
                )
                if context:
                    preference_payload["niche_context"] = context
            style_bible = self.style_agent.generate_style_bible(
                title=project.title,
                subject=f"{version.central_question}. {version.narrative_approach}",
                preferences=preference_payload,
            )
            if current_rows and revision_note:
                style_bible["revision_context"] = revision_note[:1200]
            version_number = current_rows[0].version_number + 1 if current_rows else 1
            row = VisualStyleVersion(
                visual_project_id=project.id,
                version_number=version_number,
                status="draft",
                style_bible=style_bible,
                revision_note=revision_note[:1200],
                prompt_hash=_json_hash(
                    {"agent": self.style_agent.version, "preferences": preference_payload}
                ),
            )
            session.add(row)
            await session.flush()
            project.active_style_version_id = row.id
            project.status = "awaiting_style_approval"
            project.updated_at = utc_now()
            session.add(
                VisualApprovalEvent(
                    visual_project_id=project.id,
                    style_version_id=row.id,
                    checkpoint="visual_style",
                    action="generated",
                    note=revision_note[:2000],
                )
            )
            await session.commit()
            await session.refresh(row)
            return self._style_dict(row)

    async def approve_style(self, project_id: uuid.UUID, note: str = "") -> dict[str, Any]:
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            if project.active_style_version_id is None:
                raise VisualConflict("Generate a visual style bible before approving it.")
            row = await session.get(VisualStyleVersion, project.active_style_version_id)
            if row is None:
                raise VisualConflict("The current visual style version is missing.")
            row.status = "approved"
            row.approved_at = utc_now()
            project.status = "ready_for_planning"
            project.updated_at = utc_now()
            session.add(
                VisualApprovalEvent(
                    visual_project_id=project.id,
                    style_version_id=row.id,
                    checkpoint="visual_style",
                    action="approved",
                    note=note[:2000],
                )
            )
            await session.commit()
            await session.refresh(row)
            return self._style_dict(row)

    async def get_scenes(self, project_id: uuid.UUID) -> VisualSceneListOut:
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            style_id = (
                str(project.active_style_version_id) if project.active_style_version_id else None
            )
            query = (
                select(ScriptScene, ScriptChapter)
                .join(ScriptChapter, ScriptChapter.id == ScriptScene.chapter_id)
                .where(ScriptScene.version_id == project.script_version_id)
                .order_by(ScriptChapter.order_index, ScriptScene.order_index)
            )
            rows = list((await session.execute(query)).all())
            items: list[VisualSceneOut] = []
            for scene, chapter in rows:
                assets = list(
                    (
                        await session.scalars(
                            select(VisualAsset)
                            .where(
                                VisualAsset.visual_project_id == project.id,
                                VisualAsset.script_scene_id == scene.id,
                            )
                            .order_by(VisualAsset.created_at.desc())
                        )
                    ).all()
                )
                recommended = self.planner_agent.plan(
                    self._scene_dict(scene, chapter), style_version_id=style_id
                )
                source_references = await self._scene_source_references(session, project, scene)
                items.append(
                    VisualSceneOut(
                        **self._scene_dict(scene, chapter),
                        recommended_plan=recommended,
                        source_references=source_references,
                        assets=[_asset_out(asset) for asset in assets],
                    )
                )
            return VisualSceneListOut(items=items, count=len(items))

    async def plan_scene(
        self,
        project_id: uuid.UUID,
        scene_id: uuid.UUID,
        *,
        method_override: str | None = None,
        note: str = "",
    ) -> VisualAssetOut:
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            style = await self._approved_style(session, project)
            scene, chapter = await self._scene(session, project, scene_id)
            plan = self.planner_agent.plan(
                self._scene_dict(scene, chapter), style_version_id=str(style.id)
            )
            if method_override:
                plan["production_method"] = method_override
                plan["asset_type"] = (
                    "video"
                    if method_override
                    in {"animated_map", "data_visualization", "2d_motion_graphics"}
                    else "image"
                )
                plan["method_override_note"] = note[:1200]
            plan["approved_style_version_id"] = str(style.id)
            asset_key = str(plan["asset_key"])[:180]
            existing = await session.scalar(
                select(VisualAsset).where(
                    VisualAsset.visual_project_id == project.id,
                    VisualAsset.asset_key == asset_key,
                )
            )
            if existing is not None:
                return _asset_out(existing)
            asset = VisualAsset(
                visual_project_id=project.id,
                script_scene_id=scene.id,
                style_version_id=style.id,
                asset_key=asset_key,
                title=f"{scene.title} — visual brief"[:500],
                asset_type=str(plan["asset_type"]),
                production_method=str(plan["production_method"]),
                source_type="planned",
                status="planned",
                rights_status="unknown",
                qa_status="not_run",
                approval_status="pending",
                claim_ids=list(plan["claim_ids"]),
                asset_metadata={"brief": plan, "render_spec": None},
            )
            session.add(asset)
            project.status = "planning"
            project.updated_at = utc_now()
            await session.commit()
            await session.refresh(asset)
            return _asset_out(asset)

    async def list_assets(
        self,
        project_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
    ) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            await self._project(session, project_id)
            query = select(VisualAsset).where(VisualAsset.visual_project_id == project_id)
            count_query = select(func.count(VisualAsset.id)).where(
                VisualAsset.visual_project_id == project_id
            )
            if status:
                query = query.where(VisualAsset.status == status)
                count_query = count_query.where(VisualAsset.status == status)
            rows = list(
                (
                    await session.scalars(
                        query.order_by(VisualAsset.created_at.desc()).limit(limit).offset(offset)
                    )
                ).all()
            )
            count = int(await session.scalar(count_query) or 0)
        return {
            "items": [_asset_out(row) for row in rows],
            "count": count,
            "limit": limit,
            "offset": offset,
        }

    async def get_asset(self, asset_id: uuid.UUID) -> VisualAssetOut:
        async with self.database.session_factory() as session:
            row = await session.get(VisualAsset, asset_id)
            if row is None:
                raise VisualNotFound("The visual asset was not found.")
            return _asset_out(row)

    async def get_asset_file(self, asset_id: uuid.UUID) -> tuple[bytes, str]:
        async with self.database.session_factory() as session:
            row = await session.get(VisualAsset, asset_id)
            if row is None or not row.storage_key or not row.content_type:
                raise VisualNotFound("The visual asset has no stored preview file.")
            key, content_type = row.storage_key, row.content_type
        data = await self.storage.read(key)
        if len(data) > self.settings.visual_max_upload_bytes * 4:
            raise VisualConflict("The stored file exceeds the configured download limit.")
        return data, content_type

    async def search_archival(
        self,
        *,
        project_id: uuid.UUID,
        scene_id: uuid.UUID,
        query: str,
        provider: str,
        limit: int = 8,
    ) -> list[VisualAssetOut]:
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            await self._approved_style(session, project)
            scene, _ = await self._scene(session, project, scene_id)
            claim_ids = list(scene.claim_ids or [])
        if provider == "wikimedia_commons":
            candidates = await self.wikimedia.search(query, limit=limit)
        elif provider == "smithsonian_open_access":
            candidates = await self.smithsonian.search(query, limit=limit)
        else:
            raise ValueError("The archival asset provider is not supported.")
        ranked = sorted(
            candidates,
            key=lambda item: self._candidate_score(item, query),
            reverse=True,
        )
        output: list[VisualAssetOut] = []
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            for rank, candidate in enumerate(ranked, start=1):
                external_hash = hashlib.sha256(
                    f"{candidate.provider}:{candidate.external_id}:{candidate.source_url}".encode()
                ).hexdigest()[:20]
                asset_key = f"{scene.scene_key}:archive:{external_hash}"[:180]
                row = await session.scalar(
                    select(VisualAsset).where(
                        VisualAsset.visual_project_id == project.id,
                        VisualAsset.asset_key == asset_key,
                    )
                )
                if row is not None:
                    output.append(_asset_out(row))
                    continue
                metadata = {
                    **candidate.metadata,
                    "rank": rank,
                    "relevance_score": self._candidate_score(candidate, query),
                    "query": query[:500],
                    "commercial_approval_blocked_until_rights_review": candidate.rights_status
                    not in self.RIGHTS_ELIGIBLE,
                }
                row = VisualAsset(
                    visual_project_id=project.id,
                    script_scene_id=scene.id,
                    style_version_id=project.active_style_version_id,
                    asset_key=asset_key,
                    title=candidate.title[:500],
                    asset_type="archival_candidate",
                    production_method="licensed_archival",
                    source_type=candidate.provider,
                    status="candidate",
                    rights_status=candidate.rights_status,
                    qa_status="not_run",
                    approval_status="pending",
                    width=candidate.width,
                    height=candidate.height,
                    aspect_ratio=(
                        f"{candidate.width}:{candidate.height}"
                        if candidate.width and candidate.height
                        else None
                    ),
                    source_url=candidate.source_url,
                    claim_ids=claim_ids,
                    asset_metadata=metadata,
                )
                session.add(row)
                await session.flush()
                session.add(
                    VisualAssetSource(
                        asset_id=row.id,
                        provider=candidate.provider,
                        external_id=candidate.external_id[:500] or None,
                        title=candidate.title[:1000],
                        creator=candidate.creator,
                        source_url=candidate.source_url,
                        file_url=candidate.file_url,
                        license_name=candidate.license_name,
                        license_url=candidate.license_url,
                        attribution_text=candidate.attribution_text[:2000],
                        rights_status=candidate.rights_status,
                        source_metadata=metadata,
                    )
                )
                output.append(_asset_out(row))
            await session.commit()
        return output

    async def enqueue_image_generation(
        self,
        *,
        project_id: uuid.UUID,
        scene_id: uuid.UUID,
        user_direction: str,
        size: str,
        quality: str,
        output_format: str,
        confirm_cost: bool,
        idempotency_key: str | None = None,
    ) -> VisualRenderJobOut:
        if not confirm_cost:
            raise VisualConflict(
                "Explicit cost confirmation is required before queuing image generation."
            )
        if not self.image_provider.configured:
            raise VisualConfigurationError(
                "Image generation is not configured. Set a separate visual API key, enable the "
                "provider, and configure its image model ID."
            )
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            style = await self._approved_style(session, project)
            scene, chapter = await self._scene(session, project, scene_id)
            scene_data = self._scene_dict(scene, chapter)
            brief = self.planner_agent.plan(scene_data, style_version_id=str(style.id))
            prompt = self.image_agent.compile_prompt(
                asset_brief=brief,
                style_bible=dict(style.style_bible or {}),
                factual_context=list(scene.factual_constraints or []),
                user_direction=user_direction,
            )
            asset_id = uuid.uuid4()
            asset = VisualAsset(
                id=asset_id,
                visual_project_id=project.id,
                script_scene_id=scene.id,
                style_version_id=style.id,
                asset_key=f"{scene.scene_key}:ai-image:{asset_id.hex[:10]}"[:180],
                title=f"{scene.title} — generated illustration"[:500],
                asset_type="image",
                production_method="ai_image_generation",
                source_type="ai_generated",
                status="queued",
                rights_status="provider_terms_review_required",
                qa_status="not_run",
                approval_status="pending",
                provider=self.image_provider.name,
                model=self.image_provider.model,
                prompt_version=self.image_agent.version,
                prompt_hash=self.image_agent.prompt_hash(prompt),
                claim_ids=list(scene.claim_ids or []),
                asset_metadata={
                    "brief": brief,
                    "generation_mode": "preview",
                    "requested_size": size,
                    "requested_quality": quality,
                    "output_format": output_format,
                    "commercial_clearance_required": True,
                },
            )
            session.add(asset)
            job = VisualRenderJob(
                visual_project_id=project.id,
                asset_id=asset.id,
                job_type="generate_image",
                renderer=self.image_provider.name,
                status="queued",
                payload={
                    "prompt": prompt,
                    "size": size,
                    "quality": quality,
                    "output_format": output_format,
                    "cost_consent_at": utc_now().isoformat(),
                },
                idempotency_key=idempotency_key,
                max_attempts=self.settings.visual_worker_max_attempts,
            )
            session.add(job)
            session.add(
                VisualApprovalEvent(
                    visual_project_id=project.id,
                    asset_id=asset.id,
                    style_version_id=style.id,
                    checkpoint="generation_cost",
                    action="consented",
                    note=(
                        "User explicitly confirmed a provider-billed preview request; no price "
                        "was quoted."
                    ),
                )
            )
            project.status = "in_production"
            project.updated_at = utc_now()
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                if idempotency_key:
                    existing = await session.scalar(
                        select(VisualRenderJob).where(
                            VisualRenderJob.idempotency_key == idempotency_key
                        )
                    )
                    if existing is not None:
                        return _job_out(existing)
                raise VisualConflict("The image generation job could not be queued.") from None
            await session.refresh(job)
            return _job_out(job)

    async def enqueue_2d_animation(
        self,
        *,
        project_id: uuid.UUID,
        scene_id: uuid.UUID,
        payload: dict[str, Any],
        template: str,
        idempotency_key: str | None = None,
    ) -> VisualRenderJobOut:
        spec_input = {**payload, "template": template}
        spec = self.motion_agent.build_render_spec(spec_input)
        if template == "route_map":
            self.geo_agent.validate_map_payload(spec)
            method = "animated_map"
        elif template == "chart":
            self.geo_agent.validate_chart_payload(spec)
            method = "data_visualization"
        elif template == "timeline":
            if len(spec.get("events", [])) < 2 or not spec.get("source_reference"):
                raise ValueError(
                    "Timeline animation requires at least two dated events and a source reference."
                )
            method = "2d_motion_graphics"
        elif template == "diagram":
            if len(spec.get("events", [])) < 2:
                raise ValueError("Diagram animation requires at least two reviewed steps.")
            method = "2d_motion_graphics"
        else:
            method = "2d_motion_graphics"
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            style = await self._approved_style(session, project)
            scene, _ = await self._scene(session, project, scene_id)
            if payload.get("style"):
                raise ValueError(
                    "Visual styles are inherited from the approved style bible, not client "
                    "overrides."
                )
            if template in {"route_map", "chart", "timeline"}:
                source_reference = str(spec.get("source_reference", "")).strip()
                source_record = await self._resolve_scene_source_reference(
                    session, project, scene, source_reference
                )
                spec["source_reference_id"] = source_reference
                spec["source_record"] = source_record
                spec["source_reference"] = str(
                    source_record.get("url")
                    or source_record.get("reference")
                    or source_record.get("title")
                )[:600]
                if template == "chart":
                    date_context = str(spec.get("date_context", "")).strip()
                    spec["subtitle"] = (f"{spec.get('subtitle', '')} · {date_context}".strip(" ·"))[
                        :240
                    ]
            spec["style"] = dict(style.style_bible or {})
            asset, job = await self._queue_render(
                session,
                project=project,
                scene=scene,
                style=style,
                asset_type="video",
                production_method=method,
                source_type="original",
                title=f"{scene.title} — {template} animation",
                job_type="render_2d",
                renderer="pillow-gif",
                payload={"render_spec": spec},
                asset_key_suffix=f"2d:{template}:{uuid.uuid4().hex[:10]}",
                idempotency_key=idempotency_key,
            )
            project.status = "in_production"
            project.updated_at = utc_now()
            await session.commit()
            await session.refresh(job)
            return _job_out(job)

    async def enqueue_map(
        self,
        *,
        project_id: uuid.UUID,
        scene_id: uuid.UUID,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> VisualRenderJobOut:
        return await self.enqueue_2d_animation(
            project_id=project_id,
            scene_id=scene_id,
            payload=payload,
            template="route_map",
            idempotency_key=idempotency_key,
        )

    async def enqueue_chart(
        self,
        *,
        project_id: uuid.UUID,
        scene_id: uuid.UUID,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> VisualRenderJobOut:
        return await self.enqueue_2d_animation(
            project_id=project_id,
            scene_id=scene_id,
            payload=payload,
            template="chart",
            idempotency_key=idempotency_key,
        )

    async def enqueue_3d_animation(
        self,
        *,
        project_id: uuid.UUID,
        scene_id: uuid.UUID,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> VisualRenderJobOut:
        if (
            not payload.get("source_reference")
            or not payload.get("reconstruction_basis")
            or not payload.get("uncertainty_notes")
        ):
            raise ValueError(
                "3D historical scenes require source, reconstruction basis, and uncertainty notes."
            )
        spec = self.blender_agent.validate_scene_spec(payload)
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            style = await self._approved_style(session, project)
            scene, _ = await self._scene(session, project, scene_id)
            spec["reconstruction_basis"] = str(payload["reconstruction_basis"])[:1200]
            spec["uncertainty_notes"] = str(payload["uncertainty_notes"])[:1200]
            source_reference = str(payload["source_reference"]).strip()
            source_record = await self._resolve_scene_source_reference(
                session, project, scene, source_reference
            )
            spec["source_reference_id"] = source_reference
            spec["source_record"] = source_record
            spec["source_reference"] = str(
                source_record.get("url")
                or source_record.get("reference")
                or source_record.get("title")
            )[:600]
            spec["title"] = str(payload.get("title", scene.title))[:160]
            spec["style_palette"] = (style.style_bible or {}).get("palette", {})
            _, job = await self._queue_render(
                session,
                project=project,
                scene=scene,
                style=style,
                asset_type="video",
                production_method="blender_3d",
                source_type="original_reconstruction",
                title=f"{scene.title} — Blender reconstruction preview",
                job_type="render_blender",
                renderer="blender-cli",
                payload={"scene_spec": spec},
                asset_key_suffix=f"blender:{uuid.uuid4().hex[:12]}",
                idempotency_key=idempotency_key,
            )
            project.status = "in_production"
            project.updated_at = utc_now()
            await session.commit()
            await session.refresh(job)
            return _job_out(job)

    async def _fetch_footage(
        self, beat: dict[str, Any], folder: Path, number: int
    ) -> dict[str, Any]:
        """Cut the archive film for a footage beat; without it, the beat reads its label."""
        from app.visual import footage

        target = folder / f"clip-{number}.mp4"
        seconds = float(beat.get("seconds") or 4.0) + 0.5
        ok = await asyncio.to_thread(
            footage.fetch_segment,
            str(beat.get("url") or ""),
            target,
            start=float(beat.get("start") or 0),
            seconds=seconds,
            width=origins.WIDTH,
            height=origins.HEIGHT,
        )
        if ok:
            return {**beat, "clip": str(target)}
        logger.warning("footage_unavailable url=%s", str(beat.get("url"))[:200])
        text = str(beat.get("label") or "").strip() or "Archive film"
        return {k: v for k, v in beat.items() if k not in {"url", "clip"}} | {
            "kind": "statement",
            "text": text,
        }

    async def enqueue_origins_scene(
        self,
        *,
        project_id: uuid.UUID,
        scene_id: uuid.UUID,
        beats: list[dict[str, Any]],
        tag: str = "",
        source_asset_ids: list[str] | None = None,
        idempotency_key: str | None = None,
        music_mood: str = "",
        look: dict[str, Any] | None = None,
        brief: dict[str, Any] | None = None,
    ) -> VisualRenderJobOut:
        """Queue one scene in the house style: beats on a dark frame, rendered to MP4.

        Pictures inside a beat are storage keys of stills already saved for this project.
        """
        clean = [dict(beat) for beat in beats if isinstance(beat, dict) and beat.get("kind")]
        if not clean:
            raise ValueError("A scene needs at least one beat.")
        total = sum(float(beat.get("seconds") or 0) for beat in clean)
        if total <= 0 or total > MAX_SCENE_SECONDS + 0.5:
            raise ValueError("A scene render must be between 1 and 90 seconds long.")
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            style = await self._approved_style(session, project)
            scene, _ = await self._scene(session, project, scene_id)
            spec = {
                "template": "origins",
                "tag": tag[:60],
                "beats": clean,
                "width": origins.WIDTH,
                "height": origins.HEIGHT,
                "frame_rate": origins.FPS,
                "music_mood": music_mood[:24],
                "duration_seconds": round(total, 2),
                "source_asset_ids": list(source_asset_ids or []),
            }
            if look:
                spec["look"] = dict(look)
            if brief:
                spec["brief"] = {
                    k: brief[k] for k in ("motif", "accent", "accent_name") if k in brief
                }
            asset, job = await self._queue_render(
                session,
                project=project,
                scene=scene,
                style=style,
                asset_type="video",
                production_method="2d_motion_graphics",
                source_type="original",
                title=f"{scene.title} — scene film",
                job_type="render_2d",
                renderer="origins-mp4",
                payload={"render_spec": spec},
                asset_key_suffix=f"2d:origins:{uuid.uuid4().hex[:10]}",
                idempotency_key=idempotency_key,
            )
            # Archive film cut into the scene keeps its licence on the scene film.
            for beat in clean:
                source = beat.get("source") if beat.get("kind") == "footage" else None
                if not isinstance(source, dict) or not beat.get("url"):
                    continue
                session.add(
                    VisualAssetSource(
                        asset_id=asset.id,
                        provider=str(source.get("provider") or "archive")[:80],
                        external_id=str(source.get("external_id") or "")[:500] or None,
                        title=str(source.get("title") or beat.get("label") or "")[:1000],
                        creator=str(beat.get("credit") or "")[:500] or None,
                        source_url=str(source.get("source_url") or beat["url"])[:2000],
                        file_url=str(beat["url"]),
                        license_name=str(source.get("license_name") or "")[:160] or None,
                        license_url=None,
                        attribution_text=str(beat.get("credit") or "")[:2000],
                        rights_status=str(source.get("rights_status") or "unverified")[:40],
                        source_metadata={
                            "autopilot": True,
                            "kind": "footage",
                            "match": str(source.get("reason") or "")[:300],
                        },
                    )
                )
            project.status = "in_production"
            project.updated_at = utc_now()
            await session.commit()
            await session.refresh(job)
            return _job_out(job)

    async def _queue_render(
        self,
        session: Any,
        *,
        project: VisualProject,
        scene: ScriptScene,
        style: VisualStyleVersion,
        asset_type: str,
        production_method: str,
        source_type: str,
        title: str,
        job_type: str,
        renderer: str,
        payload: dict[str, Any],
        asset_key_suffix: str,
        idempotency_key: str | None,
    ) -> tuple[VisualAsset, VisualRenderJob]:
        if idempotency_key:
            existing_job = await session.scalar(
                select(VisualRenderJob).where(VisualRenderJob.idempotency_key == idempotency_key)
            )
            if existing_job is not None:
                if existing_job.visual_project_id != project.id:
                    raise VisualConflict(
                        "The idempotency key was already used for another project."
                    )
                existing_asset = await session.get(VisualAsset, existing_job.asset_id)
                if existing_asset is None:
                    raise VisualConflict("The idempotent render job has no linked asset.")
                return existing_asset, existing_job
        asset_id = uuid.uuid4()
        asset = VisualAsset(
            id=asset_id,
            visual_project_id=project.id,
            script_scene_id=scene.id,
            style_version_id=style.id,
            asset_key=f"{scene.scene_key}:{asset_key_suffix}"[:180],
            title=title[:500],
            asset_type=asset_type,
            production_method=production_method,
            source_type=source_type,
            status="queued",
            rights_status="original_work",
            qa_status="not_run",
            approval_status="pending",
            claim_ids=list(scene.claim_ids or []),
            asset_metadata={
                "render_spec": payload.get("render_spec") or payload.get("scene_spec"),
                "source_reference": payload.get("render_spec", {}).get("source_reference")
                if isinstance(payload.get("render_spec"), dict)
                else payload.get("scene_spec", {}).get("source_reference", ""),
                "source_reference_id": payload.get("render_spec", {}).get("source_reference_id")
                if isinstance(payload.get("render_spec"), dict)
                else payload.get("scene_spec", {}).get("source_reference_id"),
                "source_record": payload.get("render_spec", {}).get("source_record")
                if isinstance(payload.get("render_spec"), dict)
                else payload.get("scene_spec", {}).get("source_record"),
                "claim_ids": list(scene.claim_ids or []),
                "reconstruction_notes": payload.get("scene_spec", {}).get("uncertainty_notes", "")
                if isinstance(payload.get("scene_spec"), dict)
                else "",
            },
        )
        session.add(asset)
        await session.flush()
        job = VisualRenderJob(
            visual_project_id=project.id,
            asset_id=asset.id,
            job_type=job_type,
            renderer=renderer,
            status="queued",
            payload=payload,
            idempotency_key=idempotency_key,
            max_attempts=self.settings.visual_worker_max_attempts,
        )
        session.add(job)
        await session.flush()
        return asset, job

    async def queue_asset_preview(
        self, asset_id: uuid.UUID, *, idempotency_key: str | None = None
    ) -> VisualRenderJobOut:
        async with self.database.session_factory() as session:
            asset = await session.get(VisualAsset, asset_id)
            if asset is None:
                raise VisualNotFound("The visual asset was not found.")
            project = await self._project(session, asset.visual_project_id)
            style = await self._approved_style(session, project)
            scene = (
                await session.get(ScriptScene, asset.script_scene_id)
                if asset.script_scene_id
                else None
            )
            if scene is None:
                raise VisualConflict("A scene-level asset requires a linked Phase 4 scene.")
            spec = (asset.asset_metadata or {}).get("render_spec")
            if not isinstance(spec, dict):
                raise VisualConflict("This asset has no validated preview render specification.")
            if asset.production_method in {
                "animated_map",
                "data_visualization",
                "2d_motion_graphics",
            }:
                job_type, renderer, payload = "render_2d", "pillow-gif", {"render_spec": spec}
            elif asset.production_method == "blender_3d":
                job_type, renderer, payload = "render_blender", "blender-cli", {"scene_spec": spec}
            else:
                raise VisualConflict(
                    "This production method has no configured local preview renderer."
                )
            if asset.status == "approved":
                raise VisualConflict(
                    "Approved assets are immutable; create a new asset version to rerender."
                )
            job = VisualRenderJob(
                visual_project_id=project.id,
                asset_id=asset.id,
                job_type=job_type,
                renderer=renderer,
                status="queued",
                payload=payload,
                idempotency_key=idempotency_key,
                max_attempts=self.settings.visual_worker_max_attempts,
            )
            asset.status = "queued"
            asset.updated_at = utc_now()
            asset.style_version_id = style.id
            session.add(job)
            await session.commit()
            await session.refresh(job)
            return _job_out(job)

    async def list_render_jobs(
        self,
        *,
        project_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> VisualRenderJobListOut:
        async with self.database.session_factory() as session:
            query = select(VisualRenderJob)
            count_query = select(func.count(VisualRenderJob.id))
            if project_id is not None:
                query = query.where(VisualRenderJob.visual_project_id == project_id)
                count_query = count_query.where(VisualRenderJob.visual_project_id == project_id)
            rows = list(
                (
                    await session.scalars(
                        query.order_by(VisualRenderJob.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
            count = int(await session.scalar(count_query) or 0)
        return VisualRenderJobListOut(
            items=[_job_out(row) for row in rows], count=count, limit=limit, offset=offset
        )

    async def get_render_job(self, job_id: uuid.UUID) -> VisualRenderJobOut:
        async with self.database.session_factory() as session:
            row = await session.get(VisualRenderJob, job_id)
            if row is None:
                raise VisualNotFound("The render job was not found.")
            return _job_out(row)

    async def cancel_render_job(self, job_id: uuid.UUID) -> VisualRenderJobOut:
        async with self.database.session_factory() as session:
            row = await session.get(VisualRenderJob, job_id)
            if row is None:
                raise VisualNotFound("The render job was not found.")
            if row.status in {"completed", "failed", "cancelled"}:
                raise VisualConflict("A terminal render job cannot be cancelled.")
            if row.status in {"queued", "retrying"}:
                row.status = "cancelled"
                row.completed_at = utc_now()
                if row.asset_id is not None:
                    asset = await session.get(VisualAsset, row.asset_id)
                    if asset is not None and asset.status == "queued":
                        asset.status = "cancelled"
                        asset.updated_at = utc_now()
            else:
                row.cancel_requested = True
                row.status = "cancel_requested"
            row.updated_at = utc_now()
            await session.commit()
            await session.refresh(row)
            return _job_out(row)

    async def retry_render_job(self, job_id: uuid.UUID) -> VisualRenderJobOut:
        async with self.database.session_factory() as session:
            row = await session.get(VisualRenderJob, job_id)
            if row is None:
                raise VisualNotFound("The render job was not found.")
            if row.status not in {"failed", "cancelled"} or row.attempt_count >= row.max_attempts:
                raise VisualConflict(
                    "This render job is not retryable or has exhausted its retry limit."
                )
            row.status = "retrying"
            row.available_at = utc_now()
            row.completed_at = None
            row.error_category = None
            row.error_message = None
            row.cancel_requested = False
            row.updated_at = utc_now()
            if row.asset_id is not None:
                asset = await session.get(VisualAsset, row.asset_id)
                if asset is not None:
                    asset.status = "queued"
                    asset.updated_at = utc_now()
            await session.commit()
            await session.refresh(row)
            return _job_out(row)

    async def process_render_job(
        self,
        job_id: uuid.UUID,
        *,
        cancellation_event: threading.Event | None = None,
        cancellation_async_event: asyncio.Event | None = None,
    ) -> None:
        async with self.database.session_factory() as session:
            job = await session.get(VisualRenderJob, job_id)
            if job is None:
                raise VisualNotFound("The render job was not found.")
            if job.cancel_requested or job.status in {"cancelled", "cancel_requested"}:
                job.status = "cancelled"
                job.completed_at = utc_now()
                job.lease_until = None
                job.locked_by = None
                if job.asset_id is not None:
                    cancelled_asset = await session.get(VisualAsset, job.asset_id)
                    if cancelled_asset is not None and cancelled_asset.status in {
                        "queued",
                        "rendering",
                        "generating",
                    }:
                        cancelled_asset.status = "cancelled"
                        cancelled_asset.updated_at = utc_now()
                await session.commit()
                return
            if job.asset_id is None:
                raise VisualConflict("The render job has no linked asset record.")
            asset = await session.get(VisualAsset, job.asset_id)
            project = await session.get(VisualProject, job.visual_project_id)
            if asset is None or project is None:
                raise VisualConflict("The render job's project or asset is missing.")
            style = (
                await session.get(VisualStyleVersion, asset.style_version_id)
                if asset.style_version_id
                else None
            )
            payload = dict(job.payload or {})
            job.status = "running"
            job.progress = max(job.progress, 0.05)
            job.started_at = job.started_at or utc_now()
            job.updated_at = utc_now()
            asset.status = "generating" if job.job_type == "generate_image" else "rendering"
            asset.updated_at = utc_now()
            await session.commit()
            style_bible = dict(style.style_bible or {}) if style is not None else {}

        started = asyncio.get_running_loop().time()
        with tempfile.TemporaryDirectory(prefix="neuro-visual-job-") as temp_dir:
            if job.job_type == "render_2d":
                spec = payload.get("render_spec")
                if not isinstance(spec, dict):
                    raise VisualConflict("The queued 2D render payload is invalid.")
                if spec.get("template") == "origins":
                    output_path = Path(temp_dir) / "scene.mp4"
                    local_spec = dict(spec)
                    local_beats = []
                    for number, beat in enumerate(spec.get("beats") or []):
                        beat = dict(beat)
                        paths: list[str] = []
                        for position, key in enumerate(beat.get("images") or []):
                            try:
                                picture = await self.storage.read(str(key))
                            except Exception:  # noqa: BLE001 - a lost still shows as a "?" card
                                continue
                            target = Path(temp_dir) / f"still-{number}-{position}"
                            await asyncio.to_thread(target.write_bytes, picture)
                            paths.append(str(target))
                        if beat.get("images"):
                            beat["images"] = paths
                        if beat.get("kind") == "footage":
                            beat = await self._fetch_footage(beat, Path(temp_dir), number)
                        local_beats.append(beat)
                    local_spec["beats"] = local_beats
                    metadata = await asyncio.to_thread(
                        self.origins_renderer.render_mp4,
                        local_spec,
                        output_path=output_path,
                        cancel_event=cancellation_event,
                    )
                    data = await asyncio.to_thread(output_path.read_bytes)
                    if b"ftyp" not in data[:64]:
                        raise RenderFailed("The scene film is not a recognizable MP4 file.")
                    content_type, extension = "video/mp4", "mp4"
                    qa = {
                        "status": "requires_human_review",
                        "score": None,
                        "checks": {"container_header": True, "beats": metadata["beats"]},
                        "findings": [{"severity": "info", "code": "video_requires_human_review"}],
                        "reviewer_type": "automated_container_check",
                    }
                    width, height = int(metadata["width"]), int(metadata["height"])
                    frame_rate = float(metadata["frame_rate"])
                    duration = float(metadata["duration_seconds"])
                else:
                    output_path = Path(temp_dir) / "preview.gif"
                    metadata = await asyncio.to_thread(
                        self.motion_renderer.render_gif,
                        spec,
                        style_bible=style_bible,
                        output_path=output_path,
                        max_frame_count=self.settings.visual_max_frame_count,
                        cancel_event=cancellation_event,
                    )
                    data = await asyncio.to_thread(output_path.read_bytes)
                    content_type = "image/gif"
                    extension = "gif"
                    qa = await asyncio.to_thread(
                        self.qa_agent.inspect_image,
                        str(output_path),
                        expected_width=int(spec["width"]),
                        expected_height=int(spec["height"]),
                    )
                    width, height = int(spec["width"]), int(spec["height"])
                    frame_rate = float(metadata["frame_rate"])
                    duration = float(metadata["duration_seconds"])
            elif job.job_type == "generate_image":
                prompt = payload.get("prompt")
                if not isinstance(prompt, str):
                    raise VisualConflict("The queued image generation prompt is invalid.")
                generate = self.image_provider.generate(
                    prompt=prompt,
                    size=str(payload.get("size", "1024x1024")),
                    quality=str(payload.get("quality", "low")),
                    output_format=str(payload.get("output_format", "png")),
                )
                generated = await self._await_cancellable_generation(
                    generate, cancellation_async_event
                )
                data = generated.content
                content_type = generated.content_type
                extension = content_type.split("/", 1)[-1]
                output_path = Path(temp_dir) / f"image.{extension}"
                await asyncio.to_thread(output_path.write_bytes, data)
                width, height = self._validate_image_bytes(data)
                qa = await asyncio.to_thread(
                    self.qa_agent.inspect_image,
                    str(output_path),
                    expected_width=width,
                    expected_height=height,
                )
                frame_rate, duration = None, None
                metadata = {
                    "format": extension,
                    "width": width,
                    "height": height,
                    "provider": generated.provider,
                    "model": generated.model,
                    "cost_source": generated.cost_source,
                    "estimated_cost_usd": generated.estimated_cost_usd,
                    "actual_cost_usd": generated.actual_cost_usd,
                }
            elif job.job_type == "render_blender":
                spec = payload.get("scene_spec")
                if not isinstance(spec, dict):
                    raise VisualConflict("The queued Blender scene specification is invalid.")
                output_path = Path(temp_dir) / "scene.mp4"
                metadata = await asyncio.to_thread(
                    self.blender_renderer.render,
                    spec,
                    output_path=output_path,
                    timeout_seconds=self.settings.visual_max_render_seconds,
                    cancel_event=cancellation_event,
                )
                data = await asyncio.to_thread(output_path.read_bytes)
                if not data.startswith(b"\x00\x00\x00") and b"ftyp" not in data[:64]:
                    raise RenderFailed("The Blender output is not a recognizable MP4 container.")
                content_type, extension = "video/mp4", "mp4"
                width, height = int(spec["width"]), int(spec["height"])
                frame_rate, duration = float(spec["frame_rate"]), float(spec["duration_seconds"])
                qa = {
                    "status": "requires_human_review",
                    "score": None,
                    "checks": {
                        "container_header": b"ftyp" in data[:64],
                        "resolution_from_render_config": [width, height],
                        "duration_from_render_config": duration,
                        "ffprobe_available": bool(shutil.which("ffprobe")),
                    },
                    "findings": [
                        {
                            "severity": "info",
                            "code": "video_requires_frame_probe_and_human_visual_review",
                        }
                    ],
                    "reviewer_type": "automated_container_check",
                }
            elif job.job_type == "render_manim":
                spec = payload.get("render_spec")
                if not isinstance(spec, dict):
                    raise VisualConflict("The queued Manim render specification is invalid.")
                output_path = Path(temp_dir) / "scene.mp4"
                metadata = await asyncio.to_thread(
                    self.manim_renderer.render,
                    spec,
                    output_path=output_path,
                    timeout_seconds=self.settings.visual_max_render_seconds,
                    cancel_event=cancellation_event,
                )
                data = await asyncio.to_thread(output_path.read_bytes)
                if b"ftyp" not in data[:64]:
                    raise RenderFailed("The Manim output is not a recognizable MP4 container.")
                content_type, extension = "video/mp4", "mp4"
                width, height = int(spec.get("width", 0)), int(spec.get("height", 0))
                frame_rate, duration = float(spec.get("frame_rate", 0)), None
                qa = {
                    "status": "requires_human_review",
                    "score": None,
                    "checks": {
                        "container_header": True,
                        "ffprobe_available": bool(shutil.which("ffprobe")),
                    },
                    "findings": [{"severity": "info", "code": "video_requires_human_review"}],
                    "reviewer_type": "automated_container_check",
                }
            else:
                raise VisualConflict(
                    "The requested render job type is not supported by this worker."
                )

            if len(data) > self.settings.visual_max_upload_bytes * 4:
                raise RenderFailed("Rendered output exceeds the configured maximum file size.")
            if (
                cancellation_event is not None and cancellation_event.is_set()
            ) or await self.is_cancelled(job_id):
                await self.mark_job_cancelled(job_id)
                return
            storage_key = f"visual/{job.visual_project_id}/{job.asset_id}/v1.{extension}"
            await self.storage.put(storage_key, data, content_type)
            digest = hashlib.sha256(data).hexdigest()
            render_seconds = round(asyncio.get_running_loop().time() - started, 3)
            async with self.database.session_factory() as session:
                current_job = await session.get(VisualRenderJob, job_id)
                current_asset = await session.get(VisualAsset, job.asset_id)
                project = await session.get(VisualProject, job.visual_project_id)
                if current_job is None or current_asset is None or project is None:
                    await self.storage.delete(storage_key)
                    raise VisualConflict(
                        "The render job or output asset was removed during rendering."
                    )
                if current_job.cancel_requested:
                    current_job.status = "cancelled"
                    current_job.completed_at = utc_now()
                    current_job.lease_until = None
                    current_job.locked_by = None
                    current_job.updated_at = utc_now()
                    current_asset.status = "cancelled"
                    current_asset.updated_at = utc_now()
                    await self.storage.delete(storage_key)
                    await session.commit()
                    return
                current_asset.status = "draft"
                current_asset.approval_status = "pending"
                current_asset.qa_status = str(qa["status"])
                current_asset.storage_key = storage_key
                current_asset.content_type = content_type
                current_asset.file_sha256 = digest
                current_asset.file_size_bytes = len(data)
                current_asset.width = width
                current_asset.height = height
                current_asset.duration_seconds = duration
                current_asset.frame_rate = frame_rate
                current_asset.aspect_ratio = f"{width}:{height}" if width and height else None
                current_asset.updated_at = utc_now()
                current_asset.asset_metadata = {
                    **dict(current_asset.asset_metadata or {}),
                    "render_result": metadata,
                    "technical_qa": qa,
                    "render_seconds": render_seconds,
                    "file_hash_algorithm": "sha256",
                    "silent": True,
                }
                if job.job_type == "generate_image":
                    current_asset.rights_status = "provider_terms_review_required"
                    current_asset.provider = self.image_provider.name
                    current_asset.model = self.image_provider.model
                    prompt = str(payload.get("prompt", ""))
                    current_asset.prompt_hash = self.image_agent.prompt_hash(prompt)
                else:
                    current_asset.rights_status = "original_work"
                session.add(
                    VisualQualityReport(
                        asset_id=current_asset.id,
                        status=str(qa["status"]),
                        score=qa.get("score"),
                        checks=dict(qa.get("checks", {})),
                        findings=list(qa.get("findings", [])),
                        reviewer_type=str(qa.get("reviewer_type", "automated_technical")),
                    )
                )
                current_job.status = "completed"
                current_job.progress = 1.0
                current_job.output_location = storage_key
                current_job.completed_at = utc_now()
                current_job.updated_at = utc_now()
                if job.job_type == "generate_image":
                    generated_estimate = metadata.get("estimated_cost_usd")
                    generated_actual = metadata.get("actual_cost_usd")
                    current_job.estimated_cost_usd = generated_estimate
                    current_job.actual_cost_usd = generated_actual
                    session.add(
                        VisualCostRecord(
                            visual_project_id=project.id,
                            asset_id=current_asset.id,
                            render_job_id=current_job.id,
                            provider=self.image_provider.name,
                            model=self.image_provider.model,
                            request_count=1,
                            image_count=1,
                            estimated_cost_usd=generated_estimate,
                            actual_cost_usd=generated_actual,
                            cost_source=str(metadata.get("cost_source", "not_returned")),
                        )
                    )
                project.status = "awaiting_asset_review"
                project.updated_at = utc_now()
                await session.commit()

    async def mark_job_cancelled(self, job_id: uuid.UUID) -> None:
        async with self.database.session_factory() as session:
            job = await session.get(VisualRenderJob, job_id)
            if job is None or job.status in {"completed", "failed"}:
                return
            asset = await session.get(VisualAsset, job.asset_id) if job.asset_id else None
            now = utc_now()
            job.status = "cancelled"
            job.cancel_requested = True
            job.completed_at = now
            job.lease_until = None
            job.locked_by = None
            job.updated_at = now
            if asset is not None and asset.status in {"queued", "rendering", "generating"}:
                asset.status = "cancelled"
                asset.updated_at = now
            await session.commit()

    async def _await_cancellable_generation(
        self, operation: Any, event: asyncio.Event | None
    ) -> Any:
        if event is None:
            return await operation
        operation_task = asyncio.create_task(operation)
        cancel_task = asyncio.create_task(event.wait())
        try:
            done, _ = await asyncio.wait(
                {operation_task, cancel_task}, return_when=asyncio.FIRST_COMPLETED
            )
            if cancel_task in done and event.is_set():
                operation_task.cancel()
                with suppress(asyncio.CancelledError):
                    await operation_task
                raise RenderCancelled("Image generation was cancelled by the operator.")
            return await operation_task
        except BaseException:
            if not operation_task.done():
                operation_task.cancel()
                with suppress(asyncio.CancelledError):
                    await operation_task
            raise
        finally:
            cancel_task.cancel()
            with suppress(asyncio.CancelledError):
                await cancel_task

    async def mark_job_failed(
        self, job_id: uuid.UUID, *, category: str, message: str, retryable: bool
    ) -> None:
        async with self.database.session_factory() as session:
            job = await session.get(VisualRenderJob, job_id)
            if job is None:
                return
            asset = await session.get(VisualAsset, job.asset_id) if job.asset_id else None
            now = utc_now()
            if job.cancel_requested:
                job.status = "cancelled"
                job.completed_at = now
                if asset is not None and asset.status in {"queued", "rendering", "generating"}:
                    asset.status = "cancelled"
                    asset.updated_at = now
            elif retryable and job.attempt_count < job.max_attempts:
                job.status = "retrying"
                job.available_at = now
                job.error_category = category[:80]
                job.error_message = message[:500]
            else:
                job.status = "failed"
                job.error_category = category[:80]
                job.error_message = message[:500]
                job.completed_at = now
                if asset is not None:
                    asset.status = "failed"
                    asset.updated_at = now
            job.lease_until = None
            job.locked_by = None
            job.updated_at = now
            await session.commit()

    async def is_cancelled(self, job_id: uuid.UUID) -> bool:
        async with self.database.session_factory() as session:
            job = await session.get(VisualRenderJob, job_id)
            return (
                job is None
                or job.cancel_requested
                or job.status in {"cancelled", "cancel_requested"}
            )

    async def review_rights(
        self, asset_id: uuid.UUID, payload: AssetRightsReviewIn
    ) -> VisualAssetOut:
        async with self.database.session_factory() as session:
            asset = await session.get(VisualAsset, asset_id)
            if asset is None:
                raise VisualNotFound("The visual asset was not found.")
            if asset.approval_status == "approved":
                raise VisualConflict(
                    "Rights metadata for approved assets is immutable; create a new asset version."
                )
            if (
                payload.rights_status
                in {
                    "cc0",
                    "cc_by",
                    "cc_by_sa",
                    "public_domain",
                    "licensed_permission",
                    "provider_terms_reviewed",
                }
                and not payload.license_name
            ):
                raise ValueError(
                    "A license or documented permission label is required for this rights status."
                )
            if payload.license_url and not payload.license_url.startswith("https://"):
                raise ValueError("License URLs must use HTTPS.")
            asset.rights_status = payload.rights_status
            asset.asset_metadata = {
                **dict(asset.asset_metadata or {}),
                "rights_review": {
                    "status": payload.rights_status,
                    "license_name": payload.license_name,
                    "license_url": payload.license_url,
                    "attribution_text": payload.attribution_text,
                    "note": payload.note,
                    "reviewed_at": utc_now().isoformat(),
                },
            }
            source = await session.scalar(
                select(VisualAssetSource).where(VisualAssetSource.asset_id == asset.id)
            )
            if source is not None:
                source.rights_status = payload.rights_status
                source.license_name = payload.license_name or source.license_name
                source.license_url = payload.license_url or source.license_url
                source.attribution_text = payload.attribution_text or source.attribution_text
                source.modifications = str(asset.asset_metadata.get("modifications", ""))[:1000]
            asset.updated_at = utc_now()
            session.add(
                VisualApprovalEvent(
                    visual_project_id=asset.visual_project_id,
                    asset_id=asset.id,
                    style_version_id=asset.style_version_id,
                    checkpoint="rights_review",
                    action="reviewed",
                    note=payload.note,
                )
            )
            await session.commit()
            await session.refresh(asset)
            return _asset_out(asset)

    async def review_asset(self, asset_id: uuid.UUID, payload: AssetReviewIn) -> VisualAssetOut:
        async with self.database.session_factory() as session:
            asset = await session.get(VisualAsset, asset_id)
            if asset is None:
                raise VisualNotFound("The visual asset was not found.")
            if asset.approval_status == "approved":
                raise VisualConflict(
                    "Approved assets are immutable; create a new asset version for changes."
                )
            project = await self._project(session, asset.visual_project_id)
            if payload.action == "approve":
                if asset.status != "draft" or not asset.storage_key:
                    raise VisualConflict(
                        "Only a successfully rendered draft asset can be approved."
                    )
                if asset.qa_status in {"needs_correction", "not_run"}:
                    raise VisualConflict(
                        "Run technical QA and resolve blockers before approving this asset."
                    )
                if asset.rights_status not in self.RIGHTS_ELIGIBLE:
                    raise VisualConflict(
                        "Asset rights are unknown, restricted, or awaiting human clearance."
                    )
                if payload.note.strip() == "":
                    raise ValueError("An approval note is required for visual assets.")
                asset.status = "approved"
                asset.approval_status = "approved"
            elif payload.action == "reject":
                asset.status = "rejected"
                asset.approval_status = "rejected"
            else:
                asset.status = "needs_correction"
                asset.approval_status = "pending"
            asset.updated_at = utc_now()
            session.add(
                VisualApprovalEvent(
                    visual_project_id=project.id,
                    asset_id=asset.id,
                    style_version_id=asset.style_version_id,
                    checkpoint="asset_preview",
                    action=payload.action,
                    note=payload.note,
                )
            )
            project.status = "awaiting_asset_review"
            project.updated_at = utc_now()
            await session.commit()
            await session.refresh(asset)
            return _asset_out(asset)

    def _continuity_report(
        self,
        *,
        project: VisualProject,
        scenes: list[ScriptScene],
        assets: list[VisualAsset],
    ) -> dict[str, Any]:
        return self.qa_agent.inspect_continuity(
            scenes=[
                {"id": str(scene.id), "claim_ids": list(scene.claim_ids or [])} for scene in scenes
            ],
            assets=[
                {
                    "id": str(asset.id),
                    "script_scene_id": (
                        str(asset.script_scene_id) if asset.script_scene_id else None
                    ),
                    "style_version_id": (
                        str(asset.style_version_id) if asset.style_version_id else None
                    ),
                    "claim_ids": list(asset.claim_ids or []),
                    "asset_metadata": dict(asset.asset_metadata or {}),
                    "approval_status": asset.approval_status,
                    "status": asset.status,
                    "production_method": asset.production_method,
                    "rights_status": asset.rights_status,
                }
                for asset in assets
            ],
            active_style_version_id=(
                str(project.active_style_version_id) if project.active_style_version_id else None
            ),
            rights_eligible=self.RIGHTS_ELIGIBLE,
        )

    async def get_project_quality(self, project_id: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            scenes = list(
                (
                    await session.scalars(
                        select(ScriptScene)
                        .join(ScriptChapter, ScriptChapter.id == ScriptScene.chapter_id)
                        .where(ScriptScene.version_id == project.script_version_id)
                        .order_by(ScriptChapter.order_index, ScriptScene.order_index)
                    )
                ).all()
            )
            assets = list(
                (
                    await session.scalars(
                        select(VisualAsset)
                        .where(VisualAsset.visual_project_id == project.id)
                        .order_by(VisualAsset.created_at)
                    )
                ).all()
            )
            continuity = self._continuity_report(project=project, scenes=scenes, assets=assets)
            asset_ids = [asset.id for asset in assets]
            reports = (
                list(
                    (
                        await session.scalars(
                            select(VisualQualityReport)
                            .where(VisualQualityReport.asset_id.in_(asset_ids))
                            .order_by(VisualQualityReport.created_at.desc())
                        )
                    ).all()
                )
                if asset_ids
                else []
            )
        reports_by_asset: dict[uuid.UUID, list[dict[str, Any]]] = {
            asset_id: [] for asset_id in asset_ids
        }
        for report in reports:
            reports_by_asset[report.asset_id].append(
                {
                    "id": report.id,
                    "status": report.status,
                    "score": report.score,
                    "checks": report.checks,
                    "findings": report.findings,
                    "reviewer_type": report.reviewer_type,
                    "created_at": report.created_at,
                }
            )
        return {
            "visual_project_id": project_id,
            "status": continuity["status"],
            "continuity": continuity,
            "items": [
                {
                    "asset_id": asset.id,
                    "current_status": asset.qa_status,
                    "reports": reports_by_asset[asset.id],
                }
                for asset in assets
            ],
        }

    async def get_asset_quality(self, asset_id: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            asset = await session.get(VisualAsset, asset_id)
            if asset is None:
                raise VisualNotFound("The visual asset was not found.")
            reports = list(
                (
                    await session.scalars(
                        select(VisualQualityReport)
                        .where(VisualQualityReport.asset_id == asset_id)
                        .order_by(VisualQualityReport.created_at.desc())
                    )
                ).all()
            )
        return {
            "asset_id": asset_id,
            "current_status": asset.qa_status,
            "reports": [
                {
                    "id": report.id,
                    "status": report.status,
                    "score": report.score,
                    "checks": report.checks,
                    "findings": report.findings,
                    "reviewer_type": report.reviewer_type,
                    "created_at": report.created_at,
                }
                for report in reports
            ],
        }

    async def approve_project(self, project_id: uuid.UUID, note: str = "") -> VisualProjectOut:
        async with self.database.session_factory() as session:
            project = await self._project(session, project_id)
            await self._approved_style(session, project)
            scenes = list(
                (
                    await session.scalars(
                        select(ScriptScene)
                        .join(ScriptChapter, ScriptChapter.id == ScriptScene.chapter_id)
                        .where(ScriptScene.version_id == project.script_version_id)
                        .order_by(ScriptChapter.order_index, ScriptScene.order_index)
                    )
                ).all()
            )
            scene_ids = {scene.id for scene in scenes}
            if not scene_ids:
                raise VisualConflict("The approved script has no scene-level production plan.")
            assets = list(
                (
                    await session.scalars(
                        select(VisualAsset).where(VisualAsset.visual_project_id == project.id)
                    )
                ).all()
            )
            approved_scene_ids = {
                asset.script_scene_id
                for asset in assets
                if asset.approval_status == "approved"
                and asset.status == "approved"
                and asset.rights_status in self.RIGHTS_ELIGIBLE
            }
            missing = scene_ids - approved_scene_ids
            advisories: list[str] = []
            if missing:
                # The reviewer decides; scenes without an approved asset are
                # recorded with the approval instead of blocking the next phase.
                advisories.append(
                    f"{len(missing)} of {len(scene_ids)} scenes have no approved, "
                    "rights-cleared asset"
                )
            blocked = [
                asset
                for asset in assets
                if asset.approval_status == "approved"
                and asset.rights_status not in self.RIGHTS_ELIGIBLE
            ]
            # Rights and continuity findings are advisory; the reviewer decides.
            del blocked
            self._continuity_report(project=project, scenes=scenes, assets=assets)
            project.status = "approved"
            project.updated_at = utc_now()
            session.add(
                VisualApprovalEvent(
                    visual_project_id=project.id,
                    checkpoint="final_visual_package",
                    action="approved",
                    note=(
                        note.strip()
                        + (
                            "\n[Approved with advisories: " + "; ".join(advisories) + "]"
                            if advisories
                            else ""
                        )
                    ).strip()[:2000],
                )
            )
            await session.commit()
            await session.refresh(project)
            return await self._project_out(session, project)

    async def get_providers(self) -> dict[str, Any]:
        image_configured = self.image_provider.configured
        async with self.database.session_factory() as session:
            workers = list(
                (
                    await session.scalars(
                        select(VisualRenderWorker).order_by(VisualRenderWorker.last_seen_at.desc())
                    )
                ).all()
            )
        return {
            "items": [
                {
                    "provider": self.image_provider.name,
                    "configured": image_configured,
                    "status": "configured_not_live_tested"
                    if image_configured
                    else "not_configured",
                    "model": self.image_provider.model or None,
                    "capabilities": {
                        "image_generation": True,
                        "image_editing": False,
                        "reference_images": False,
                        "sizes": ["1024x1024", "1536x1024", "1024x1536"],
                        "quality_levels": ["low", "medium", "high"],
                        "output_formats": ["png", "jpeg", "webp"],
                        "live_tested": False,
                        "cost_quote": "not_available",
                    },
                },
                {
                    "provider": "pillow_motion_graphics",
                    "configured": True,
                    "status": "available",
                    "model": None,
                    "capabilities": {"formats": ["animated_gif"], "output_is_silent": True},
                },
                {
                    "provider": "blender_cli",
                    "configured": self.blender_renderer.available(),
                    "status": "available"
                    if self.blender_renderer.available()
                    else "renderer_not_installed",
                    "model": None,
                    "capabilities": {"formats": ["mp4"], "actual_render_tested": False},
                },
                {
                    "provider": "manim_cli",
                    "configured": self.manim_renderer.available(),
                    "status": "available"
                    if self.manim_renderer.available()
                    else "renderer_not_installed",
                    "model": None,
                    "capabilities": {"formats": ["mp4"], "actual_render_tested": False},
                },
                {
                    "provider": "ffmpeg_cli",
                    "configured": shutil.which(self.settings.visual_ffmpeg_executable) is not None,
                    "status": "available"
                    if shutil.which(self.settings.visual_ffmpeg_executable)
                    else "renderer_not_installed",
                    "model": None,
                    "capabilities": {"encoding": "external executable; not bundled"},
                },
                {
                    "provider": "wikimedia_commons",
                    "configured": True,
                    "status": "configured_not_live_tested",
                    "model": None,
                    "capabilities": {
                        "search": True,
                        "file_level_license_metadata": True,
                        "download": False,
                    },
                },
                {
                    "provider": "smithsonian_open_access",
                    "configured": self.smithsonian.configured,
                    "status": "configured_not_live_tested"
                    if self.smithsonian.configured
                    else "not_configured",
                    "model": None,
                    "capabilities": {"search": True, "rights_item_level": True, "download": False},
                },
            ],
            "workers": [
                {
                    "worker_id": worker.worker_id,
                    "status": worker.status,
                    "capabilities": worker.capabilities,
                    "active_jobs": worker.active_jobs,
                    "last_seen_at": worker.last_seen_at,
                }
                for worker in workers
            ],
        }

    async def heartbeat_worker(
        self, worker_id: str, *, status: str, capabilities: dict[str, Any], active_jobs: int
    ) -> None:
        now = utc_now()
        async with self.database.session_factory() as session:
            worker = await session.get(VisualRenderWorker, worker_id)
            if worker is None:
                worker = VisualRenderWorker(worker_id=worker_id, started_at=now)
                session.add(worker)
            worker.status = status
            worker.capabilities = capabilities
            worker.active_jobs = active_jobs
            worker.last_seen_at = now
            worker.updated_at = now
            await session.commit()

    async def _project(self, session: Any, project_id: uuid.UUID) -> VisualProject:
        project = await session.get(VisualProject, project_id)
        if project is None:
            raise VisualNotFound("The visual project was not found.")
        return cast(VisualProject, project)

    async def _approved_style(self, session: Any, project: VisualProject) -> VisualStyleVersion:
        if project.active_style_version_id is None:
            raise VisualConflict("Generate and approve the visual style bible before production.")
        style = await session.get(VisualStyleVersion, project.active_style_version_id)
        if style is None or style.status != "approved":
            raise VisualConflict(
                "Generate and approve the current style version before production."
            )
        return cast(VisualStyleVersion, style)

    async def _scene(
        self, session: Any, project: VisualProject, scene_id: uuid.UUID
    ) -> tuple[ScriptScene, ScriptChapter]:
        scene = await session.get(ScriptScene, scene_id)
        if scene is None or scene.version_id != project.script_version_id:
            raise VisualNotFound("The Phase 4 scene was not found in this approved script version.")
        chapter = await session.get(ScriptChapter, scene.chapter_id)
        if chapter is None:
            raise VisualConflict("The linked Phase 4 chapter is unavailable.")
        return scene, chapter

    @staticmethod
    def _scene_dict(scene: ScriptScene, chapter: ScriptChapter) -> dict[str, Any]:
        return {
            "id": scene.id,
            "scene_key": scene.scene_key,
            "chapter_id": scene.chapter_id,
            "chapter_key": chapter.chapter_key,
            "order_index": scene.order_index,
            "title": scene.title,
            "purpose": scene.purpose,
            "narration_block_ids": list(scene.narration_block_ids or []),
            "visual_intention": scene.visual_intention,
            "visual_category": scene.visual_category,
            "estimated_duration_seconds": scene.estimated_duration_seconds,
            "claim_ids": list(scene.claim_ids or []),
            "factual_constraints": list(scene.factual_constraints or []),
            "animation_opportunities": list(scene.animation_opportunities or []),
            "transition": scene.transition,
        }

    async def _scene_source_references(
        self, session: Any, project: VisualProject, scene: ScriptScene
    ) -> list[dict[str, Any]]:
        claim_ids: list[uuid.UUID] = []
        for value in scene.claim_ids or []:
            try:
                claim_ids.append(uuid.UUID(str(value)))
            except ValueError:
                continue
        if not claim_ids:
            return []
        script_project = await session.get(ScriptProject, project.script_project_id)
        if script_project is None:
            return []
        rows = list(
            (
                await session.execute(
                    select(ResearchSource, ResearchCitation, ResearchClaimEvidence)
                    .join(
                        ResearchClaimEvidence, ResearchClaimEvidence.source_id == ResearchSource.id
                    )
                    .join(
                        ResearchCitation, ResearchCitation.id == ResearchClaimEvidence.citation_id
                    )
                    .where(
                        ResearchSource.dossier_id == script_project.research_dossier_id,
                        ResearchClaimEvidence.claim_id.in_(claim_ids),
                        ResearchClaimEvidence.relationship.in_(["supports", "context"]),
                    )
                    .order_by(ResearchSource.event_date, ResearchCitation.created_at)
                )
            ).all()
        )
        output: list[dict[str, Any]] = []
        seen: set[tuple[uuid.UUID, uuid.UUID, uuid.UUID]] = set()
        for source, citation, evidence in rows:
            identity = (source.id, citation.id, evidence.claim_id)
            if identity in seen:
                continue
            seen.add(identity)
            output.append(
                {
                    "source_reference": str(citation.id),
                    "source_id": str(source.id),
                    "citation_id": str(citation.id),
                    "claim_id": str(evidence.claim_id),
                    "title": source.title,
                    "publisher": source.publisher,
                    "url": source.url,
                    "event_date": (
                        source.event_date.isoformat() if source.event_date is not None else None
                    ),
                    "reference": citation.reference,
                    "locator": citation.locator,
                    "quote": citation.quote,
                    "relationship": evidence.relationship,
                    "confidence": evidence.confidence,
                }
            )
        return output

    async def _resolve_scene_source_reference(
        self,
        session: Any,
        project: VisualProject,
        scene: ScriptScene,
        source_reference: str,
    ) -> dict[str, Any]:
        if not source_reference:
            raise VisualConflict("Use a Phase 3 citation linked to this scene's reviewed claims.")
        references = await self._scene_source_references(session, project, scene)
        match = next(
            (item for item in references if item["source_reference"] == source_reference), None
        )
        if match is None:
            raise VisualConflict(
                "The selected visual source must be a Phase 3 citation linked to this "
                "scene's claims."
            )
        return match

    @staticmethod
    def _style_dict(row: VisualStyleVersion) -> dict[str, Any]:
        return {
            "id": row.id,
            "visual_project_id": row.visual_project_id,
            "version_number": row.version_number,
            "status": row.status,
            "style_bible": dict(row.style_bible or {}),
            "revision_note": row.revision_note,
            "prompt_hash": row.prompt_hash,
            "created_at": row.created_at,
            "approved_at": row.approved_at,
        }

    @staticmethod
    def _candidate_score(candidate: ArchivalCandidate, query: str) -> float:
        tokens = {token.casefold() for token in query.split() if len(token) > 2}
        title_tokens = {token.casefold() for token in candidate.title.split()}
        text_score = len(tokens & title_tokens) / max(len(tokens), 1)
        resolution_score = min((candidate.width or 0) * (candidate.height or 0) / 4_000_000, 1.0)
        rights_score = (
            0.25 if candidate.rights_status in VisualProductionService.RIGHTS_ELIGIBLE else 0.0
        )
        return round(text_score * 0.55 + resolution_score * 0.25 + rights_score * 0.20, 4)

    @staticmethod
    def _validate_image_bytes(data: bytes) -> tuple[int, int]:
        if not data:
            raise ValueError("Image provider returned an empty file.")
        try:
            with Image.open(__import__("io").BytesIO(data)) as image:
                width, height = image.size
                if image.format not in {"PNG", "JPEG", "WEBP"}:
                    raise ValueError("Image provider output format is not supported.")
                if width < 64 or height < 64 or width * height > 50_000_000:
                    raise ValueError("Image provider output dimensions are outside safe bounds.")
                image.verify()
        except (OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise ValueError(
                f"Image provider returned an invalid image ({type(exc).__name__})."
            ) from None
        return width, height
