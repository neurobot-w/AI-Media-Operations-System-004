from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.spoken_text import spoken_text
from app.database.engine import Database
from app.intelligence.case_focus import FocusSource, case_focus, is_single_case
from app.models import (
    AudioAsset,
    AudioNarration,
    DocumentaryProposal,
    IntelligenceJob,
    NarrationBlock,
    ResearchChronologyEntry,
    ResearchCitation,
    ResearchClaim,
    ResearchClaimEvidence,
    ResearchDossier,
    ResearchRun,
    ResearchSource,
    ScriptAgentRun,
    ScriptApprovalEvent,
    ScriptChapter,
    ScriptClaimReference,
    ScriptEditorialReview,
    ScriptProject,
    ScriptRun,
    ScriptScene,
    ScriptSupplementalResearchRequest,
    ScriptVersion,
)
from app.schemas.storytelling import (
    NarrativeRevisionIn,
    ScriptActionOut,
    ScriptApprovalIn,
    ScriptChapterOut,
    ScriptExportOut,
    ScriptImportIn,
    ScriptPageOut,
    ScriptProjectConfigIn,
    ScriptProjectCreate,
    ScriptProjectDetail,
    ScriptProjectList,
    ScriptProjectOut,
    ScriptResearchRequestIn,
    ScriptResearchRequestOut,
    ScriptResearchResolutionIn,
    ScriptRevisionIn,
    ScriptRunOut,
    ScriptSceneOut,
    ScriptVersionOut,
)
from app.services.llm.retry import LLMRouter
from app.storytelling import editorial_engine, imported
from app.storytelling.agents import (
    AgentResult,
    ChapterDraft,
    NarrativeArchitecture,
    NarrativeResearchBrief,
    RetentionBlueprint,
    SceneAndSequencePlannerAgent,
    _fallback_chapter,
    estimated_runtime_minutes,
    fit_runtime_to_evidence,
    word_count,
)
from app.storytelling.story_shape import choose_shape
from app.storytelling.workflow import ScriptDevelopmentWorkflow

APPROVABLE_SCRIPT_STATUSES = frozenset(
    {
        "awaiting_final_approval",
        "requires_correction",
        "awaiting_research",
        "blocked_research",
        "failed",
    }
)


def _failure_reason(error_summary: dict[str, Any] | None) -> str:
    """One plain sentence on why a run stopped, for the reviewer to judge."""
    for stage, detail in (error_summary or {}).items():
        if isinstance(detail, dict):
            message = str(detail.get("message") or detail.get("category") or "").strip()
            label = str(stage).replace("_", " ")
            return f"The {label} stage failed: {message or 'no detail recorded'}."[:600]
    return "No failure detail was recorded."


def _draft_chapters_from_structure(state: dict[str, Any]) -> list[ChapterDraft]:
    """Structural narration for every chapter when the model wrote none."""
    try:
        architecture = NarrativeArchitecture.model_validate(state["architecture"])
        brief = NarrativeResearchBrief.model_validate(state["research_brief"])
        retention = RetentionBlueprint.model_validate(state["retention_blueprint"])
    except (KeyError, ValueError):
        return []
    drafts: list[ChapterDraft] = []
    total = len(architecture.chapters)
    shape = (state.get("context") or {}).get("config", {}).get("story_shape")
    used: set[str] = set()
    for position, chapter in enumerate(architecture.chapters):
        narration = _fallback_chapter(
            chapter,
            brief,
            retention,
            position=(position, total),
            shape=shape if isinstance(shape, dict) else None,
            used_claim_ids=used,
        )
        blocks = []
        for index, block in enumerate(narration.narration):
            item = block.model_dump(mode="json")
            item["block_key"] = f"{chapter.chapter_key}:{block.block_key}"[:100]
            item["paragraph_order"] = index
            blocks.append(item)
        drafts.append(
            ChapterDraft(
                chapter_key=chapter.chapter_key,
                opening=narration.narration[0].text[:1000],
                blocks=blocks,
                ending=narration.chapter_ending or chapter.transition_to_next,
            )
        )
    return drafts


# Fewest sourced claims a dossier needs before a script can be written from it.
MIN_SCRIPT_CLAIMS = 6


class ScriptNotFound(LookupError):
    pass


class ScriptConflict(RuntimeError):
    """A request the project's current state refuses. Retrying the same job cannot help."""

    category = "script_conflict"
    retryable = False


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _aware_iso(value: datetime | None) -> str | None:
    parsed = _aware(value)
    return parsed.isoformat() if parsed else None


def _json_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return _aware_iso(value)
    return value


def _content_hash(value: object) -> str:
    normalized = json.dumps(
        _json_value(value), ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _tokens(value: str) -> set[str]:
    return {part.casefold() for part in re.findall(r"[\w]{3,}", value, flags=re.UNICODE)}


class DocumentaryScriptService:
    def __init__(self, intelligence_service: Any, llm_router: LLMRouter) -> None:
        self.intelligence = intelligence_service
        self.database: Database = intelligence_service.database
        self.settings: Settings = intelligence_service.settings
        self.router = llm_router
        self.workflow = ScriptDevelopmentWorkflow(self, llm_router)

    async def _narrator_pace(self, session: AsyncSession) -> int:
        """Words a minute the narrator really speaks, measured from finished narration.

        A script is sized in words, so the pace decides how long the film runs. Once
        narration has been produced its measured pace replaces the configured default.
        """
        default = int(self.settings.script_words_per_minute)
        try:
            rows = (
                await session.execute(
                    select(AudioNarration.text, AudioAsset.duration_seconds)
                    .join(AudioAsset, AudioAsset.id == AudioNarration.generated_asset_id)
                    .where(AudioAsset.duration_seconds > 1.0)
                    .order_by(AudioAsset.created_at.desc())
                    .limit(200)
                )
            ).all()
        except Exception:  # noqa: BLE001 - a missing measurement must never block a script
            return default
        words = sum(len(str(text or "").split()) for text, _ in rows)
        seconds = sum(float(duration or 0.0) for _, duration in rows)
        if len(rows) < 20 or words < 400 or seconds <= 0:
            return default
        return int(min(max(round(words * 60 / seconds), 130), 200))

    async def create_project(self, payload: ScriptProjectCreate) -> ScriptProjectOut:
        await self.intelligence.bootstrap()
        async with self.database.session_factory() as session:
            proposal = await session.get(DocumentaryProposal, payload.proposal_id)
            if proposal is None:
                raise ScriptNotFound("The Phase 2 documentary proposal was not found.")
            if proposal.status != "approved":
                raise ScriptConflict(
                    "Only a human-approved Phase 2 proposal can enter script development."
                )
            dossier = await session.get(ResearchDossier, payload.research_dossier_id)
            if dossier is None:
                raise ScriptNotFound("The selected Phase 3 research dossier was not found.")
            if dossier.proposal_id != proposal.id:
                raise ScriptConflict(
                    "The selected dossier does not belong to this Phase 2 proposal."
                )
            readiness = await self._readiness_in_session(session, proposal, dossier)
            if readiness["status"] != "ready_for_script_development":
                raise ScriptConflict(readiness["reason"])
            if not payload.config.allow_model_processing:
                raise ScriptConflict(
                    "Explicitly enable model processing before creating a "
                    "script project; no proposal or dossier content is sent "
                    "otherwise."
                )
            existing = await session.scalar(
                select(ScriptProject).where(ScriptProject.proposal_id == proposal.id)
            )
            if existing is not None:
                if existing.research_dossier_id != dossier.id:
                    raise ScriptConflict(
                        "A script project already exists for this proposal with a "
                        "different dossier."
                    )
                return self._project_out(existing, readiness)
            config = payload.config.model_dump(mode="json")
            if "target_runtime_minutes" not in payload.config.model_fields_set:
                config["target_runtime_minutes"] = self.settings.script_default_runtime_minutes
            if payload.config.words_per_minute is None:
                config["words_per_minute"] = await self._narrator_pace(session)
            config["length_margin"] = self.settings.script_length_margin
            if int(config["target_runtime_minutes"]) > self.settings.script_max_runtime_minutes:
                raise ScriptConflict("The requested runtime exceeds the configured script limit.")
            if int(config["preferred_chapter_count"]) > self.settings.script_max_chapters:
                raise ScriptConflict(
                    "The requested chapter count exceeds the configured script limit."
                )
            row = ScriptProject(
                proposal_id=proposal.id,
                research_dossier_id=dossier.id,
                title=(payload.title or proposal.working_title)[:500],
                status="draft",
                progress=0.0,
                config=config,
                research_cutoff_at=readiness["research_cutoff_at"],
                integrity_status="not_run",
                error_summary={},
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                existing = await session.scalar(
                    select(ScriptProject).where(ScriptProject.proposal_id == proposal.id)
                )
                if existing is not None and existing.research_dossier_id == dossier.id:
                    return self._project_out(existing, readiness)
                raise ScriptConflict(
                    "A concurrent request created a different script project for this proposal."
                ) from None
            await session.refresh(row)
            return self._project_out(row, readiness)

    async def list_projects(
        self, *, limit: int = 50, offset: int = 0, status: str | None = None
    ) -> ScriptProjectList:
        await self.intelligence.bootstrap()
        statement = select(ScriptProject)
        count_statement = select(func.count()).select_from(ScriptProject)
        if status:
            statement = statement.where(ScriptProject.status == status)
            count_statement = count_statement.where(ScriptProject.status == status)
        async with self.database.session_factory() as session:
            count = int(await session.scalar(count_statement) or 0)
            rows = list(
                (
                    await session.scalars(
                        statement.order_by(ScriptProject.updated_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
            items: list[ScriptProjectOut] = []
            for row in rows:
                proposal = await session.get(DocumentaryProposal, row.proposal_id)
                dossier = await session.get(ResearchDossier, row.research_dossier_id)
                readiness = (
                    await self._readiness_in_session(session, proposal, dossier)
                    if proposal and dossier
                    else self._missing_readiness()
                )
                items.append(self._project_out(row, readiness))
        return ScriptProjectList(items=items, count=count, limit=limit, offset=offset)

    async def get_project(self, project_id: uuid.UUID) -> ScriptProjectDetail:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            proposal = await session.get(DocumentaryProposal, project.proposal_id)
            dossier = await session.get(ResearchDossier, project.research_dossier_id)
            if proposal is None or dossier is None:
                raise ScriptConflict(
                    "The proposal or research dossier linked to this project is unavailable."
                )
            readiness = await self._readiness_in_session(session, proposal, dossier)
            version_rows = list(
                (
                    await session.scalars(
                        select(ScriptVersion)
                        .where(ScriptVersion.project_id == project_id)
                        .order_by(ScriptVersion.version_number.desc())
                        .limit(20)
                    )
                ).all()
            )
            version_details = [await self._version_out(session, item) for item in version_rows]
            active = next(
                (item for item in version_details if item.id == project.active_version_id), None
            )
            latest_run = (
                await session.get(ScriptRun, project.active_run_id)
                if project.active_run_id
                else None
            )
            run_agents = []
            if latest_run is not None:
                run_agents = list(
                    (
                        await session.scalars(
                            select(ScriptAgentRun)
                            .where(ScriptAgentRun.run_id == latest_run.id)
                            .order_by(ScriptAgentRun.started_at, ScriptAgentRun.agent_name)
                        )
                    ).all()
                )
            approvals = list(
                (
                    await session.scalars(
                        select(ScriptApprovalEvent)
                        .where(ScriptApprovalEvent.project_id == project_id)
                        .order_by(ScriptApprovalEvent.created_at)
                    )
                ).all()
            )
            requests = list(
                (
                    await session.scalars(
                        select(ScriptSupplementalResearchRequest)
                        .where(ScriptSupplementalResearchRequest.project_id == project_id)
                        .order_by(ScriptSupplementalResearchRequest.created_at.desc())
                    )
                ).all()
            )
            reviews = (
                list(
                    (
                        await session.scalars(
                            select(ScriptEditorialReview)
                            .where(ScriptEditorialReview.version_id == project.active_version_id)
                            .order_by(ScriptEditorialReview.created_at.desc())
                            .limit(1)
                        )
                    ).all()
                )
                if project.active_version_id
                else []
            )
            coverage = await self._claim_coverage(session, project, project.active_version_id)
            return ScriptProjectDetail(
                project=self._project_out(project, readiness),
                proposal={
                    "id": str(proposal.id),
                    "working_title": proposal.working_title,
                    "status": proposal.status,
                    "content": _json_value(proposal.content or {}),
                },
                research_readiness=readiness,
                latest_run=self._run_out(latest_run) if latest_run else None,
                active_version=active,
                versions=version_details,
                agents=[self._agent_out(item) for item in run_agents],
                approvals=[self._approval_out(item) for item in approvals],
                research_requests=[self._research_request_out(item) for item in requests],
                editorial_review=(
                    {
                        "summary": reviews[0].summary,
                        "analysis_method": reviews[0].analysis_method,
                        "issues": _json_value(reviews[0].issues),
                        "created_at": _aware_iso(reviews[0].created_at),
                    }
                    if reviews
                    else {"summary": "No editorial review has been recorded.", "issues": []}
                ),
                claim_coverage=coverage,
            )

    async def start(self, project_id: uuid.UUID) -> ScriptActionOut:
        readiness = await self._validate_project_readiness(project_id)
        if readiness["status"] != "ready_for_script_development":
            raise ScriptConflict(readiness["reason"])
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            if project.status not in {"draft", "blocked_research"}:
                raise ScriptConflict(f"A project in '{project.status}' cannot be started.")
            if not bool((project.config or {}).get("allow_model_processing", False)):
                raise ScriptConflict(
                    "Explicitly enable model processing in the project "
                    "configuration before starting script generation."
                )
            run = await self._create_run(session, project, state={"story_approved": False})
            project.status = "queued"
            project.current_node = "queued"
            project.progress = 0.0
            project.error_summary = {}
            await self._enqueue(session, project, run, "initial")
            await session.commit()
            readiness = await self._readiness_in_session(
                session,
                await session.get(DocumentaryProposal, project.proposal_id),
                await session.get(ResearchDossier, project.research_dossier_id),
            )
            return ScriptActionOut(
                project=self._project_out(project, readiness),
                message=(
                    "Documentary writing workflow queued; the approved proposal "
                    "and Phase 3 dossier will be revalidated by the worker."
                ),
            )

    async def approve_narrative(
        self, project_id: uuid.UUID, payload: ScriptApprovalIn
    ) -> ScriptActionOut:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            if project.status != "awaiting_story_approval" or project.active_version_id is None:
                raise ScriptConflict(
                    "Story approval is available only after the narrative architecture checkpoint."
                )
            version = await session.get(ScriptVersion, project.active_version_id)
            run = (
                await session.get(ScriptRun, project.active_run_id)
                if project.active_run_id
                else None
            )
            if version is None or run is None or version.status == "approved":
                raise ScriptConflict("The current narrative draft is not editable or available.")
            state = dict(run.state_json or {})
            state["story_approved"] = True
            run.state_json = state
            run.status = "queued"
            run.completed_at = None
            await session.flush()
            project.status = "queued"
            project.updated_at = datetime.now(UTC)
            session.add(
                ScriptApprovalEvent(
                    project_id=project.id,
                    version_id=version.id,
                    checkpoint="story",
                    action="approved",
                    note=payload.note.strip()[:3000],
                )
            )
            await self._enqueue(session, project, run, "story-approved")
            await session.commit()
            readiness = await self._readiness_in_session(
                session,
                await session.get(DocumentaryProposal, project.proposal_id),
                await session.get(ResearchDossier, project.research_dossier_id),
            )
            return ScriptActionOut(
                project=self._project_out(project, readiness),
                message=(
                    "Story architecture approved; bounded chapter-level "
                    "narration generation is queued."
                ),
            )

    async def revise_narrative(
        self, project_id: uuid.UUID, payload: NarrativeRevisionIn
    ) -> ScriptActionOut:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            if project.status != "awaiting_story_approval" or project.active_version_id is None:
                raise ScriptConflict(
                    "Narrative revisions are available at the story approval checkpoint."
                )
            if project.version_number >= 1 + self.settings.script_max_revision_attempts:
                raise ScriptConflict(
                    "The configured maximum number of script revisions has been reached."
                )
            version = await session.get(ScriptVersion, project.active_version_id)
            run = (
                await session.get(ScriptRun, project.active_run_id)
                if project.active_run_id
                else None
            )
            if version is None or run is None or version.status == "approved":
                raise ScriptConflict("The current narrative draft cannot be changed.")
            architecture = NarrativeArchitecture.model_validate(version.architecture or {})
            update: dict[str, Any] = {}
            for field_name in ("central_question", "selected_approach", "premise", "thesis"):
                provided_name = (
                    "narrative_approach" if field_name == "selected_approach" else field_name
                )
                value = getattr(payload, provided_name)
                if value is not None:
                    update[field_name] = value
            if payload.chapters is not None:
                update["chapters"] = payload.chapters
            updated = architecture.model_copy(update=update)
            updated = NarrativeArchitecture.model_validate(updated.model_dump(mode="json"))
            allowed_claims = await self._dossier_claim_ids(session, project.research_dossier_id)
            for chapter in updated.chapters:
                if not set(chapter.essential_claim_ids) <= allowed_claims:
                    raise ScriptConflict(
                        "The revised outline contains claim IDs outside the linked dossier."
                    )
            now = datetime.now(UTC)
            version_number = project.version_number + 1
            revision = ScriptVersion(
                project_id=project.id,
                version_number=version_number,
                status="draft",
                title=version.title,
                central_question=updated.central_question,
                narrative_approach=updated.selected_approach,
                intended_runtime_minutes=version.intended_runtime_minutes,
                word_count=0,
                estimated_runtime_minutes=0.0,
                narrative_brief=dict(version.narrative_brief or {}),
                architecture=updated.model_dump(mode="json"),
                retention_blueprint={},
                integrity_report={},
                revision_notes=payload.revision_note.strip()[:2000],
                content_hash="",
            )
            session.add(revision)
            await session.flush()
            version.status = "superseded"
            project.version_number = version_number
            project.active_version_id = revision.id
            project.integrity_status = "pending_review"
            project.updated_at = now
            state = dict(run.state_json or {})
            state.update(
                {
                    "architecture": updated.model_dump(mode="json"),
                    "story_approved": False,
                    "version_id": str(revision.id),
                    "revision_version_id": str(revision.id),
                    "model_call_count": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "reserved_output_tokens": 0,
                }
            )
            for key in (
                "retention_blueprint",
                "chapters",
                "scene_plan",
                "editorial_review",
                "integrity_report",
            ):
                state.pop(key, None)
            stages = {
                name: "completed" for name in ("research_to_narrative", "narrative_architecture")
            }
            run.status = "superseded"
            run.completed_at = now
            new_run = await self._create_run(
                session,
                project,
                state=state,
                stage_status=stages,
            )
            project.active_run_id = new_run.id
            project.status = "queued"
            session.add(
                ScriptApprovalEvent(
                    project_id=project.id,
                    version_id=version.id,
                    checkpoint="story",
                    action="changes_requested",
                    note=payload.revision_note.strip()[:2000],
                )
            )
            session.add(
                ScriptApprovalEvent(
                    project_id=project.id,
                    version_id=revision.id,
                    checkpoint="story",
                    action="revision_created",
                    note=payload.revision_note.strip()[:2000],
                )
            )
            await self._enqueue(session, project, new_run, "story-revised")
            await session.commit()
            readiness = await self._readiness_in_session(
                session,
                await session.get(DocumentaryProposal, project.proposal_id),
                await session.get(ResearchDossier, project.research_dossier_id),
            )
            return ScriptActionOut(
                project=self._project_out(project, readiness),
                message=(
                    "Narrative changes saved to the unapproved draft; retention "
                    "planning and story approval will be regenerated."
                ),
            )

    async def get_narrative(self, project_id: uuid.UUID) -> dict[str, Any]:
        detail = await self.get_project(project_id)
        version = detail.active_version
        if version is None:
            raise ScriptConflict("Narrative architecture has not been generated.")
        return {
            "project": detail.project.model_dump(mode="json"),
            "narrative": version.architecture,
            "alternatives": version.architecture.get("alternatives", []),
            "retention_blueprint": version.retention_blueprint,
            "approval_events": [
                item.model_dump(mode="json")
                for item in detail.approvals
                if item.checkpoint == "story"
            ],
        }

    async def get_scenes(self, project_id: uuid.UUID) -> ScriptPageOut:
        detail = await self.get_project(project_id)
        return ScriptPageOut(
            project_id=project_id,
            version=detail.active_version,
            items=[
                item.model_dump(mode="json")
                for item in (detail.active_version.scenes if detail.active_version else [])
            ],
        )

    async def get_integrity(self, project_id: uuid.UUID) -> dict[str, Any]:
        detail = await self.get_project(project_id)
        version = detail.active_version
        return {
            "project_id": str(project_id),
            "version_id": str(version.id) if version else None,
            "status": version.integrity_report.get("status", "not_run") if version else "not_run",
            "report": version.integrity_report if version else {},
            "claim_coverage": detail.claim_coverage,
            "unresolved_issues": [
                item
                for item in version.integrity_report.get("issues", [])
                if item.get("severity") in {"critical", "major"}
            ]
            if version
            else [],
            "required_qualifications": version.integrity_report.get("required_qualifications", [])
            if version
            else [],
            "notice": (
                "Claim linkage and editorial review do not certify "
                "historical truth. Human review is required."
            ),
        }

    async def get_quality(self, project_id: uuid.UUID) -> dict[str, Any]:
        """The editorial assessment of the active version, for the dashboard."""
        detail = await self.get_project(project_id)
        version = detail.active_version
        quality = (version.integrity_report or {}).get("editorial_quality") if version else None
        overrides = [
            {"note": item.note, "at": item.created_at}
            for item in detail.approvals
            if "editorial override:" in (item.note or "")
            and (version is None or item.version_id == version.id)
        ]
        return {
            "project_id": str(project_id),
            "version_id": str(version.id) if version else None,
            "version_number": version.version_number if version else None,
            "version_status": version.status if version else None,
            "assessed": isinstance(quality, dict),
            "approved": bool(isinstance(quality, dict) and quality.get("approved")),
            "status": quality.get("status")
            if isinstance(quality, dict)
            else "NOT ASSESSED",
            "quality": quality if isinstance(quality, dict) else {},
            "override": overrides[0] if overrides else None,
            "pass_total": editorial_engine.PASS_TOTAL,
            "max_revision_cycles": editorial_engine.MAX_REVISION_CYCLES,
            "notice": (
                "A version written before the editorial engine existed has no assessment. "
                "Save an edit or retry the run to have it assessed."
                if not isinstance(quality, dict)
                else ""
            ),
        }

    async def get_versions(self, project_id: uuid.UUID) -> list[ScriptVersionOut]:
        detail = await self.get_project(project_id)
        return detail.versions

    async def get_version(self, version_id: uuid.UUID) -> ScriptVersionOut:
        async with self.database.session_factory() as session:
            version = await session.get(ScriptVersion, version_id)
            if version is None:
                raise ScriptNotFound("The script version was not found.")
            return await self._version_out(session, version)

    async def revise_script(
        self, project_id: uuid.UUID, payload: ScriptRevisionIn
    ) -> ScriptActionOut:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            base = await session.get(ScriptVersion, payload.base_version_id)
            if base is None or base.project_id != project.id:
                raise ScriptNotFound("The base version does not belong to this script project.")
            if base.id != project.active_version_id:
                raise ScriptConflict(
                    "Revisions must be based on the active version to avoid "
                    "overwriting newer edits."
                )
            if project.status in {"queued", "running", "cancelled", "rejected"}:
                raise ScriptConflict(f"A project in '{project.status}' cannot be revised.")
            if project.version_number >= 1 + self.settings.script_max_revision_attempts:
                raise ScriptConflict(
                    "The configured maximum number of script revisions has been reached."
                )
            changes = {item.block_id: item for item in payload.changes}
            source_chapters = list(
                (
                    await session.scalars(
                        select(ScriptChapter)
                        .where(ScriptChapter.version_id == base.id)
                        .order_by(ScriptChapter.order_index)
                    )
                ).all()
            )
            source_blocks = [
                block
                for chapter in source_chapters
                for block in (
                    await session.scalars(
                        select(NarrationBlock)
                        .where(NarrationBlock.chapter_id == chapter.id)
                        .order_by(NarrationBlock.order_index)
                    )
                ).all()
            ]
            if set(changes) - {block.id for block in source_blocks}:
                raise ScriptConflict(
                    "A narration block in the requested revision was not found "
                    "in the active version."
                )
            claim_ids = await self._dossier_claim_ids(session, project.research_dossier_id)
            for revision_change in payload.changes:
                if (
                    revision_change.claim_ids is not None
                    and not {str(value) for value in revision_change.claim_ids} <= claim_ids
                ):
                    raise ScriptConflict(
                        "A revision referenced a claim outside the linked Phase 3 dossier."
                    )
            version_number = project.version_number + 1
            version = ScriptVersion(
                project_id=project.id,
                version_number=version_number,
                status="draft",
                title=base.title,
                central_question=base.central_question,
                narrative_approach=base.narrative_approach,
                intended_runtime_minutes=base.intended_runtime_minutes,
                word_count=base.word_count,
                estimated_runtime_minutes=base.estimated_runtime_minutes,
                narrative_brief=dict(base.narrative_brief or {}),
                architecture=dict(base.architecture or {}),
                retention_blueprint=dict(base.retention_blueprint or {}),
                integrity_report={},
                revision_notes=payload.revision_notes.strip()[:3000],
                content_hash="",
            )
            session.add(version)
            await session.flush()
            chapter_map: dict[uuid.UUID, ScriptChapter] = {}
            old_to_new_block_ids: dict[uuid.UUID, uuid.UUID] = {}
            for old_chapter in source_chapters:
                new_chapter = ScriptChapter(
                    version_id=version.id,
                    chapter_key=old_chapter.chapter_key,
                    order_index=old_chapter.order_index,
                    title=old_chapter.title,
                    purpose=old_chapter.purpose,
                    opening_question=old_chapter.opening_question,
                    ending=old_chapter.ending,
                    estimated_duration_seconds=old_chapter.estimated_duration_seconds,
                    word_allocation=old_chapter.word_allocation,
                    scene_ids=[],
                )
                session.add(new_chapter)
                await session.flush()
                chapter_map[old_chapter.id] = new_chapter
                old_chapter_blocks = list(
                    (
                        await session.scalars(
                            select(NarrationBlock)
                            .where(NarrationBlock.chapter_id == old_chapter.id)
                            .order_by(NarrationBlock.order_index)
                        )
                    ).all()
                )
                for old_block in old_chapter_blocks:
                    block_change = changes.get(old_block.id)
                    new_block = NarrationBlock(
                        chapter_id=new_chapter.id,
                        block_key=old_block.block_key,
                        order_index=old_block.order_index,
                        text=(block_change.text.strip() if block_change else old_block.text),
                        delivery_notes=(
                            block_change.delivery_notes.strip()
                            if block_change and block_change.delivery_notes is not None
                            else old_block.delivery_notes
                        ),
                        scene_ids=[],
                        word_count=(
                            word_count(block_change.text) if block_change else old_block.word_count
                        ),
                    )
                    session.add(new_block)
                    await session.flush()
                    old_to_new_block_ids[old_block.id] = new_block.id
                    refs = list(
                        (
                            await session.scalars(
                                select(ScriptClaimReference).where(
                                    ScriptClaimReference.narration_block_id == old_block.id
                                )
                            )
                        ).all()
                    )
                    if block_change and block_change.claim_ids is not None:
                        ref_ids = list(dict.fromkeys(block_change.claim_ids))
                        existing_qualifications = list(
                            dict.fromkeys(
                                item.qualification for item in refs if item.qualification.strip()
                            )
                        )
                        selected_qualifications = (
                            block_change.qualifications
                            if block_change.qualifications is not None
                            else existing_qualifications
                        )
                        qualification = " ".join(selected_qualifications)[:2000]
                        for claim_id in ref_ids:
                            session.add(
                                ScriptClaimReference(
                                    version_id=version.id,
                                    claim_id=claim_id,
                                    chapter_id=new_chapter.id,
                                    narration_block_id=new_block.id,
                                    relationship="supports",
                                    qualification=qualification,
                                )
                            )
                    else:
                        for reference in refs:
                            qualification = reference.qualification
                            if block_change and block_change.qualifications is not None:
                                qualification = " ".join(block_change.qualifications)[:2000]
                            session.add(
                                ScriptClaimReference(
                                    version_id=version.id,
                                    claim_id=reference.claim_id,
                                    chapter_id=new_chapter.id,
                                    narration_block_id=new_block.id,
                                    relationship=reference.relationship,
                                    qualification=qualification,
                                )
                            )
            old_scene_rows = list(
                (
                    await session.scalars(
                        select(ScriptScene).where(ScriptScene.version_id == base.id)
                    )
                ).all()
            )
            for old_scene in old_scene_rows:
                chapter = chapter_map.get(old_scene.chapter_id)
                if chapter is None:
                    continue
                mapped_blocks = [
                    str(old_to_new_block_ids[uuid.UUID(value)])
                    for value in old_scene.narration_block_ids
                    if value and uuid.UUID(value) in old_to_new_block_ids
                ]
                session.add(
                    ScriptScene(
                        version_id=version.id,
                        chapter_id=chapter.id,
                        scene_key=old_scene.scene_key,
                        order_index=old_scene.order_index,
                        title=old_scene.title,
                        purpose=old_scene.purpose,
                        narration_block_ids=mapped_blocks,
                        visual_intention=old_scene.visual_intention,
                        visual_category=old_scene.visual_category,
                        estimated_duration_seconds=old_scene.estimated_duration_seconds,
                        claim_ids=list(old_scene.claim_ids or []),
                        factual_constraints=list(old_scene.factual_constraints or []),
                        animation_opportunities=list(old_scene.animation_opportunities or []),
                        transition=old_scene.transition,
                    )
                )
            project.version_number = version_number
            project.active_version_id = version.id
            project.integrity_status = "pending_review"
            project.updated_at = datetime.now(UTC)
            await session.flush()
            await self._copy_chapter_level_references(session, base.id, version.id, chapter_map)
            await session.flush()
            chapters_for_run = await self._load_draft_chapters(session, version.id)
            previous_state: dict[str, Any] = {}
            previous_run = (
                await session.get(ScriptRun, project.active_run_id)
                if project.active_run_id
                else None
            )
            if previous_run is not None:
                previous_state = dict(previous_run.state_json or {})
            open_count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(ScriptSupplementalResearchRequest)
                    .where(
                        ScriptSupplementalResearchRequest.project_id == project.id,
                        ScriptSupplementalResearchRequest.status == "open",
                    )
                )
                or 0
            )
            story_approved = bool(
                project.status == "awaiting_research"
                or base.status == "approved"
                or previous_state.get("story_approved")
            )
            run_state = {
                **previous_state,
                "project_id": str(project.id),
                "proposal_id": str(project.proposal_id),
                "dossier_id": str(project.research_dossier_id),
                "revision_version_id": str(version.id),
                "version_id": str(version.id),
                "chapters": chapters_for_run,
                "scene_plan": {},
                "editorial_review": {},
                "integrity_report": {},
                "story_approved": story_approved,
                "model_call_count": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "reserved_output_tokens": 0,
                "integrity_blocked": False,
            }
            stages = dict(previous_run.stage_status or {}) if previous_run is not None else {}
            for stage in (
                "load_context",
                "scene_sequence_planner",
                "editorial_voice_quality",
                "script_integrity",
                "editorial_approval",
                "persist_version",
            ):
                stages.pop(stage, None)
            run = await self._create_run(session, project, state=run_state, stage_status=stages)
            project.active_run_id = run.id
            project.status = "awaiting_research" if open_count else "queued"
            project.current_node = "editorial_recheck"
            session.add(
                ScriptApprovalEvent(
                    project_id=project.id,
                    version_id=version.id,
                    checkpoint="final",
                    action="revision_created",
                    note=payload.revision_notes.strip()[:3000],
                )
            )
            if not open_count:
                await self._enqueue(session, project, run, "revision")
            await session.commit()
            readiness = await self._readiness_in_session(
                session,
                await session.get(DocumentaryProposal, project.proposal_id),
                await session.get(ResearchDossier, project.research_dossier_id),
            )
            return ScriptActionOut(
                project=self._project_out(project, readiness),
                message=(
                    "A new immutable revision draft was created. Claim "
                    "references were preserved or revalidated; editorial and "
                    "integrity review will run before final approval."
                ),
            )

    async def import_script(self, payload: ScriptImportIn) -> ScriptActionOut:
        """Take a script written elsewhere and send it through the usual review.

        The author's words are kept as they are. The script becomes a new draft version of
        the idea's script project, then scene planning, the editorial review and the
        integrity check run on it, and it waits for the same final approval.
        """
        text = payload.script_text
        if payload.file_base64:
            try:
                data = base64.b64decode(payload.file_base64, validate=True)
            except (binascii.Error, ValueError):
                raise ScriptConflict("The uploaded file did not arrive intact.") from None
            try:
                text = imported.text_from_upload(payload.filename or "", data)
            except imported.ScriptImportError as exc:
                raise ScriptConflict(str(exc)) from None
        try:
            parsed = imported.parse_script(text)
        except imported.ScriptImportError as exc:
            raise ScriptConflict(str(exc)) from None
        await self.intelligence.bootstrap()
        async with self.database.session_factory() as session:
            proposal = await session.get(DocumentaryProposal, payload.proposal_id)
            if proposal is None:
                raise ScriptNotFound("The approved idea was not found.")
            if proposal.status != "approved":
                raise ScriptConflict("Approve the idea in the Opportunity Radar first.")
            dossier = await session.get(ResearchDossier, payload.research_dossier_id)
            if dossier is None:
                raise ScriptNotFound("The research for this idea was not found.")
            if dossier.proposal_id != proposal.id:
                raise ScriptConflict("That research belongs to a different idea.")
            readiness = await self._readiness_in_session(session, proposal, dossier)
            if readiness["status"] != "ready_for_script_development":
                raise ScriptConflict(readiness["reason"])
            project = await session.scalar(
                select(ScriptProject)
                .where(ScriptProject.proposal_id == proposal.id)
                .with_for_update()
            )
            if project is not None and project.research_dossier_id != dossier.id:
                raise ScriptConflict(
                    "A script already exists for this idea with different research."
                )
            if project is not None and project.status in {"queued", "running"}:
                raise ScriptConflict(
                    "A script for this idea is being worked on right now. Wait for it to "
                    "stop, then upload yours."
                )
            if (
                project is not None
                and project.version_number >= 1 + self.settings.script_max_revision_attempts
            ):
                raise ScriptConflict(
                    "The configured maximum number of script versions has been reached."
                )
            pace = await self._narrator_pace(session)
            claims = [
                (str(row.id), row.text)
                for row in (
                    await session.scalars(
                        select(ResearchClaim).where(ResearchClaim.dossier_id == dossier.id)
                    )
                ).all()
            ]
            title = (payload.title or proposal.working_title)[:500]
            package = imported.build_package(title, parsed, claims, words_per_minute=pace)
            runtime = max(1, round(package["word_count"] / max(1, pace)))
            if runtime > self.settings.script_max_runtime_minutes:
                raise ScriptConflict(
                    f"The script runs about {runtime} minutes, over the "
                    f"{self.settings.script_max_runtime_minutes}-minute limit."
                )
            config = {
                **ScriptProjectConfigIn().model_dump(mode="json"),
                **(dict(project.config or {}) if project is not None else {}),
                "target_runtime_minutes": runtime,
                "words_per_minute": pace,
                "length_margin": self.settings.script_length_margin,
                "preferred_chapter_count": len(parsed),
                "allow_model_processing": bool(payload.allow_model_processing),
                "script_source": "upload",
            }
            if project is None:
                project = ScriptProject(
                    proposal_id=proposal.id,
                    research_dossier_id=dossier.id,
                    title=title,
                    status="draft",
                    progress=0.0,
                    config=config,
                    research_cutoff_at=readiness["research_cutoff_at"],
                    integrity_status="not_run",
                    error_summary={},
                )
                session.add(project)
                await session.flush()
            else:
                await self._cancel_queued_jobs(session, project.id)
                project.config = config
                project.title = title
                project.error_summary = {}
            number = project.version_number + 1
            version = ScriptVersion(
                project_id=project.id,
                version_number=number,
                status="draft",
                title=title,
                central_question=title[:1000],
                narrative_approach="chronological",
                intended_runtime_minutes=runtime,
                word_count=package["word_count"],
                estimated_runtime_minutes=estimated_runtime_minutes(package["word_count"], pace),
                narrative_brief={},
                architecture=package["architecture"],
                retention_blueprint={},
                integrity_report={},
                revision_notes="Uploaded by the author.",
                content_hash="",
            )
            session.add(version)
            await session.flush()
            project.version_number = number
            project.active_version_id = version.id
            project.integrity_status = "pending_review"
            project.progress = 0.0
            project.updated_at = datetime.now(UTC)
            run_state = {
                "project_id": str(project.id),
                "proposal_id": str(proposal.id),
                "dossier_id": str(dossier.id),
                "version_id": str(version.id),
                "revision_version_id": str(version.id),
                "architecture": package["architecture"],
                "chapters": package["chapters"],
                "scene_plan": {},
                "editorial_review": {},
                "integrity_report": {},
                "story_approved": True,
                "script_source": "upload",
                "model_call_count": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "reserved_output_tokens": 0,
                "integrity_blocked": False,
            }
            # The writing stages are done: the author did them.
            stages = dict.fromkeys(
                (
                    "research_to_narrative",
                    "narrative_architecture",
                    "audience_retention",
                    "story_approval_checkpoint",
                    "documentary_scriptwriter",
                ),
                "completed",
            )
            run = await self._create_run(session, project, state=run_state, stage_status=stages)
            project.status = "queued"
            project.current_node = "editorial_recheck"
            session.add(
                ScriptApprovalEvent(
                    project_id=project.id,
                    version_id=version.id,
                    checkpoint="final",
                    action="revision_created",
                    note="Script uploaded by the author.",
                )
            )
            await self._enqueue(session, project, run, "import")
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ScriptConflict(
                    "Another request created a script for this idea at the same time. "
                    "Open it and upload again."
                ) from None
            await session.refresh(project)
            return ScriptActionOut(
                project=self._project_out(project, readiness),
                message=(
                    f"Your script was taken in as written: {len(parsed)} chapters, "
                    f"{package['word_count']} words, about {runtime} min. "
                    f"{package['blocks_linked']} of {package['blocks']} paragraphs match the "
                    "research. The review is running; approve the script when it finishes."
                ),
            )

    async def approve_project(
        self, project_id: uuid.UUID, payload: ScriptApprovalIn
    ) -> ScriptActionOut:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            if project.status not in APPROVABLE_SCRIPT_STATUSES:
                raise ScriptConflict(
                    f"A script that is '{project.status}' cannot be approved; wait for "
                    "the run to stop first."
                )
            run = (
                await session.get(ScriptRun, project.active_run_id)
                if project.active_run_id
                else None
            )
            state = dict(run.state_json or {}) if run else {}
            reason = _failure_reason(
                project.error_summary
                or state.get("error_summary")
                or (dict(run.error_summary or {}) if run else {})
            )
            if project.active_version_id is None:
                raise ScriptConflict(
                    "Nothing was written yet, so there is nothing to approve. "
                    + reason
                    + " Retry the run once the issue is fixed."
                )
            advisories: list[str] = []
            if project.status == "failed":
                advisories.append("run failed: " + reason)
                chapter_count = int(
                    await session.scalar(
                        select(func.count())
                        .select_from(ScriptChapter)
                        .where(ScriptChapter.version_id == project.active_version_id)
                    )
                    or 0
                )
                if not chapter_count:
                    drafts = [
                        ChapterDraft.model_validate(item) for item in state.get("chapters", [])
                    ]
                    written_by_model = bool(drafts)
                    if not drafts:
                        drafts = _draft_chapters_from_structure(state)
                    if not drafts:
                        raise ScriptConflict(
                            "The run stopped before the story structure existed, so there "
                            "is nothing to approve. " + reason + " Retry the run."
                        )
                    scene_plan = dict(state.get("scene_plan") or {})
                    if not scene_plan.get("scenes") and state.get("architecture"):
                        planned = await SceneAndSequencePlannerAgent().run(
                            drafts,
                            NarrativeArchitecture.model_validate(state["architecture"]),
                            router=None,
                            max_output_tokens=self.settings.script_max_output_tokens,
                        )
                        scene_plan = planned.output.model_dump(mode="json")
                    version_id = uuid.UUID(
                        str(state.get("version_id") or project.active_version_id)
                    )
                    project_config = dict(project.config or {})
                    await session.rollback()
                    await self._persist_script_package(
                        project_id=project_id,
                        version_id=version_id,
                        config=project_config,
                        chapters=drafts,
                        scene_plan=scene_plan,
                        editorial_review=dict(state.get("editorial_review") or {}),
                        integrity_report=dict(state.get("integrity_report") or {}),
                    )
                    note_suffix = (
                        "\n[Approved after a failed run: " + reason + "]"
                        if written_by_model
                        else "\n[Approved after a failed run: " + reason + " The narration is "
                        "a structural draft written without a language model; rewrite it "
                        "before recording.]"
                    )
                    return await self.approve_project(
                        project_id,
                        ScriptApprovalIn(
                            note=(payload.note.strip() + note_suffix)[:3000],
                            override=payload.override,
                            override_reason=payload.override_reason,
                        ),
                    )
            elif project.status != "awaiting_final_approval":
                advisories.append(f"approved while '{project.status}'")
            version = await session.get(ScriptVersion, project.active_version_id)
            if version is None:
                raise ScriptConflict("The active script version is unavailable.")
            # Integrity, editorial and supplemental-research findings are advisory:
            # they are recorded with the approval but the human reviewer decides.
            report = dict(version.integrity_report or {})
            if report.get("status") not in {"PASS", "PASS_WITH_REQUIRED_QUALIFICATIONS"}:
                advisories.append(
                    f"integrity report status {report.get('status') or 'unavailable'}"
                )
            open_requests = int(
                await session.scalar(
                    select(func.count())
                    .select_from(ScriptSupplementalResearchRequest)
                    .where(
                        ScriptSupplementalResearchRequest.project_id == project.id,
                        ScriptSupplementalResearchRequest.status == "open",
                    )
                )
                or 0
            )
            if open_requests:
                advisories.append(f"{open_requests} open supplemental research request(s)")
            latest_editorial = await session.scalar(
                select(ScriptEditorialReview)
                .where(ScriptEditorialReview.version_id == version.id)
                .order_by(ScriptEditorialReview.created_at.desc())
                .limit(1)
            )
            editorial_blockers = [
                item
                for item in (latest_editorial.issues if latest_editorial else [])
                if isinstance(item, dict) and item.get("severity") in {"critical", "major"}
            ]
            if editorial_blockers:
                advisories.append(f"{len(editorial_blockers)} major/critical editorial finding(s)")
            if version.status == "approved":
                raise ScriptConflict("This script version is already approved and immutable.")
            # The editorial engine decides whether a script is ready. A person can still
            # send an unapproved one to production, but only by saying so and why.
            quality = report.get("editorial_quality")
            passed = isinstance(quality, dict) and bool(quality.get("approved"))
            if not passed:
                verdict = (
                    f"{editorial_engine.NOT_APPROVED} ({quality.get('total', 0)}/100). "
                    + " ".join(str(r) for r in (quality.get("reasons") or [])[:6])
                    if isinstance(quality, dict)
                    else "This version has not been through the editorial assessment."
                )
                reason_given = payload.override_reason.strip()
                if not payload.override or len(reason_given) < 10:
                    raise ScriptConflict(
                        verdict + " Correct the script and save a new version, or approve "
                        "it with an override and a written reason of at least ten characters."
                    )
                advisories.append("editorial override: " + reason_given)
            version.status = "approved"
            version.approved_at = datetime.now(UTC)
            project.status = "approved"
            project.updated_at = datetime.now(UTC)
            session.add(
                ScriptApprovalEvent(
                    project_id=project.id,
                    version_id=version.id,
                    checkpoint="final",
                    action="approved_for_production",
                    note=(
                        payload.note.strip()
                        + (
                            "\n[Approved with advisories: " + "; ".join(advisories) + "]"
                            if advisories
                            else ""
                        )
                    ).strip()[:3000],
                )
            )
            await session.commit()
            readiness = await self._readiness_in_session(
                session,
                await session.get(DocumentaryProposal, project.proposal_id),
                await session.get(ResearchDossier, project.research_dossier_id),
            )
            return ScriptActionOut(
                project=self._project_out(project, readiness),
                message=(
                    "Final human approval recorded. The version is immutable "
                    "and ready for the later visual-production phase; no media "
                    "assets or video were generated."
                ),
            )

    async def reject_project(
        self, project_id: uuid.UUID, payload: ScriptApprovalIn
    ) -> ScriptActionOut:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            if project.status == "approved":
                raise ScriptConflict(
                    "An approved version is immutable. Create a revision "
                    "instead of rejecting it in place."
                )
            project.status = "rejected"
            project.updated_at = datetime.now(UTC)
            if project.active_version_id:
                version = await session.get(ScriptVersion, project.active_version_id)
                if version and version.status != "approved":
                    version.status = "rejected"
                version_id = project.active_version_id
            else:
                version_id = None
            session.add(
                ScriptApprovalEvent(
                    project_id=project.id,
                    version_id=version_id,
                    checkpoint="final",
                    action="rejected",
                    note=payload.note.strip()[:3000],
                )
            )
            await self._cancel_queued_jobs(session, project.id)
            await session.commit()
            readiness = await self._readiness_in_session(
                session,
                await session.get(DocumentaryProposal, project.proposal_id),
                await session.get(ResearchDossier, project.research_dossier_id),
            )
            return ScriptActionOut(
                project=self._project_out(project, readiness),
                message="Draft rejected. No production job was created.",
            )

    async def request_changes(
        self, project_id: uuid.UUID, payload: ScriptApprovalIn
    ) -> ScriptActionOut:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            if project.status not in {
                "awaiting_final_approval",
                "requires_correction",
                "awaiting_research",
            }:
                raise ScriptConflict(
                    "Final script changes can be requested only after a draft package exists."
                )
            project.status = "requires_correction"
            project.updated_at = datetime.now(UTC)
            session.add(
                ScriptApprovalEvent(
                    project_id=project.id,
                    version_id=project.active_version_id,
                    checkpoint="final",
                    action="changes_requested",
                    note=payload.note.strip()[:3000],
                )
            )
            await session.commit()
            readiness = await self._readiness_in_session(
                session,
                await session.get(DocumentaryProposal, project.proposal_id),
                await session.get(ResearchDossier, project.research_dossier_id),
            )
            return ScriptActionOut(
                project=self._project_out(project, readiness),
                message=(
                    "Editorial changes requested. Create a new version through "
                    "the revision endpoint; approved versions are never "
                    "overwritten."
                ),
            )

    async def create_research_request(
        self, project_id: uuid.UUID, payload: ScriptResearchRequestIn
    ) -> ScriptResearchRequestOut:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            if project.status in {"approved", "rejected", "cancelled"}:
                raise ScriptConflict(
                    "Supplemental research cannot be requested for a terminal script project."
                )
            if project.active_version_id is None:
                raise ScriptConflict(
                    "A script package is required before supplemental research can be requested."
                )
            has_narration = await session.scalar(
                select(ScriptChapter.id)
                .where(ScriptChapter.version_id == project.active_version_id)
                .limit(1)
            )
            if has_narration is None:
                raise ScriptConflict(
                    "Supplemental research requests are available after narration has been written."
                )
            if payload.version_id:
                version = await session.get(ScriptVersion, payload.version_id)
                if version is None or version.project_id != project.id:
                    raise ScriptNotFound("The research request's script version was not found.")
            if payload.claim_id and not await self._claim_belongs_to_dossier(
                session, payload.claim_id, project.research_dossier_id
            ):
                raise ScriptConflict(
                    "The research request references a claim outside the linked dossier."
                )
            request = ScriptSupplementalResearchRequest(
                project_id=project.id,
                dossier_id=project.research_dossier_id,
                version_id=payload.version_id or project.active_version_id,
                claim_id=payload.claim_id,
                chapter_key=payload.chapter_key,
                request_text=payload.request_text.strip()[:3000],
                status="open",
                related_claim_ids=[str(item) for item in payload.related_claim_ids],
            )
            session.add(request)
            project.status = "awaiting_research"
            project.updated_at = datetime.now(UTC)
            session.add(
                ScriptApprovalEvent(
                    project_id=project.id,
                    version_id=project.active_version_id,
                    checkpoint="research",
                    action="supplemental_research_requested",
                    note=payload.request_text.strip()[:3000],
                )
            )
            await session.commit()
            await session.refresh(request)
            return self._research_request_out(request)

    async def resolve_research_request(
        self, project_id: uuid.UUID, request_id: uuid.UUID, payload: ScriptResearchResolutionIn
    ) -> ScriptActionOut:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            request = await session.get(
                ScriptSupplementalResearchRequest, request_id, with_for_update=True
            )
            if project is None or request is None or request.project_id != project_id:
                raise ScriptNotFound(
                    "The script project or supplemental research request was not found."
                )
            if request.status != "open":
                raise ScriptConflict("The supplemental research request is already resolved.")
            if project.active_version_id is None:
                raise ScriptConflict(
                    "A script version is required to resolve the evidence request."
                )
            if payload.resolution_type == "evidence_added":
                readiness = await self._validate_project_readiness(project_id)
                if readiness.get("status") != "ready_for_script_development":
                    raise ScriptConflict(
                        "The Phase 3 dossier must be re-reviewed and ready before "
                        "supplemental evidence can be used."
                    )
                if not payload.related_claim_ids:
                    raise ScriptConflict(
                        "Link at least one new or existing dossier claim to resolve "
                        "an evidence request."
                    )
                if not all(
                    [
                        await self._claim_belongs_to_dossier(
                            session, claim_id, project.research_dossier_id
                        )
                        for claim_id in payload.related_claim_ids
                    ]
                ):
                    raise ScriptConflict(
                        "A linked supplemental claim is outside the project's research dossier."
                    )
                references = list(
                    (
                        await session.scalars(
                            select(ScriptClaimReference.claim_id).where(
                                ScriptClaimReference.version_id == project.active_version_id
                            )
                        )
                    ).all()
                )
                if not {str(item) for item in payload.related_claim_ids} <= {
                    str(item) for item in references
                }:
                    raise ScriptConflict(
                        "The active script version must link the supplemental "
                        "claims before the request can be closed."
                    )
                project.research_cutoff_at = readiness["research_cutoff_at"]
            elif payload.resolution_type == "claim_removed":
                if request.claim_id is None:
                    raise ScriptConflict("This removal request is not linked to a claim.")
                reference = await session.scalar(
                    select(ScriptClaimReference.id).where(
                        ScriptClaimReference.version_id == project.active_version_id,
                        ScriptClaimReference.claim_id == request.claim_id,
                    )
                )
                if reference is not None:
                    raise ScriptConflict(
                        "Remove the linked claim and its unsupported narration from "
                        "a new script version before closing this request."
                    )
            elif payload.resolution_type == "claim_qualified":
                if request.claim_id is None:
                    raise ScriptConflict("This qualification request is not linked to a claim.")
                refs = list(
                    (
                        await session.scalars(
                            select(ScriptClaimReference).where(
                                ScriptClaimReference.version_id == project.active_version_id,
                                ScriptClaimReference.claim_id == request.claim_id,
                            )
                        )
                    ).all()
                )
                if not refs or not any(item.qualification.strip() for item in refs):
                    raise ScriptConflict(
                        "A new script version must preserve an explicit "
                        "qualification for this claim before closing the request."
                    )
            request.status = "resolved"
            request.resolution_type = payload.resolution_type
            request.resolution_note = payload.resolution_note.strip()[:3000]
            request.related_claim_ids = [str(item) for item in payload.related_claim_ids]
            request.updated_at = datetime.now(UTC)
            project.updated_at = datetime.now(UTC)
            session.add(
                ScriptApprovalEvent(
                    project_id=project.id,
                    version_id=project.active_version_id,
                    checkpoint="research",
                    action=f"research_request_{payload.resolution_type}",
                    note=payload.resolution_note.strip()[:3000],
                )
            )
            remaining = int(
                await session.scalar(
                    select(func.count())
                    .select_from(ScriptSupplementalResearchRequest)
                    .where(
                        ScriptSupplementalResearchRequest.project_id == project.id,
                        ScriptSupplementalResearchRequest.status == "open",
                    )
                )
                or 0
            )
            if remaining == 0:
                await self._queue_integrity_rerun(session, project)
            await session.commit()
            readiness = await self._readiness_in_session(
                session,
                await session.get(DocumentaryProposal, project.proposal_id),
                await session.get(ResearchDossier, project.research_dossier_id),
            )
            return ScriptActionOut(
                project=self._project_out(project, readiness),
                message=(
                    "Supplemental research resolution saved. The affected "
                    "script sections will be rechecked before approval."
                ),
            )

    async def get_research_requests(self, project_id: uuid.UUID) -> list[ScriptResearchRequestOut]:
        detail = await self.get_project(project_id)
        return detail.research_requests

    async def pause(self, project_id: uuid.UUID) -> ScriptActionOut:
        return await self._control_action(
            project_id, "paused", "Workflow paused at the next durable stage boundary."
        )

    async def cancel(self, project_id: uuid.UUID) -> ScriptActionOut:
        return await self._control_action(
            project_id,
            "cancelled",
            "Workflow cancellation recorded; completed draft work remains persisted.",
        )

    async def resume(self, project_id: uuid.UUID) -> ScriptActionOut:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            if project.status != "paused":
                raise ScriptConflict("Only a paused script workflow can be resumed.")
            run = (
                await session.get(ScriptRun, project.active_run_id)
                if project.active_run_id
                else None
            )
            if run is None:
                raise ScriptConflict("The project has no durable workflow state to resume.")
            project.status = "queued"
            run.status = "queued"
            project.updated_at = datetime.now(UTC)
            await self._enqueue(session, project, run, "resume")
            await session.commit()
            readiness = await self._readiness_in_session(
                session,
                await session.get(DocumentaryProposal, project.proposal_id),
                await session.get(ResearchDossier, project.research_dossier_id),
            )
            return ScriptActionOut(
                project=self._project_out(project, readiness),
                message="Workflow resume queued from the last durable checkpoint.",
            )

    async def retry(self, project_id: uuid.UUID) -> ScriptActionOut:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            if project.status not in {"failed", "requires_correction"}:
                raise ScriptConflict("Only a failed or correction-required project can be retried.")
            readiness = await self._readiness_in_session(
                session,
                await session.get(DocumentaryProposal, project.proposal_id),
                await session.get(ResearchDossier, project.research_dossier_id),
            )
            if readiness["status"] != "ready_for_script_development":
                raise ScriptConflict(readiness["reason"])
            run = (
                await session.get(ScriptRun, project.active_run_id)
                if project.active_run_id
                else None
            )
            if run is None:
                run = await self._create_run(session, project, state={"story_approved": False})
            run.status = "queued"
            run.completed_at = None
            run.error_summary = {}
            project.status = "queued"
            project.error_summary = {}
            project.updated_at = datetime.now(UTC)
            await self._enqueue(session, project, run, "retry")
            await session.commit()
            return ScriptActionOut(
                project=self._project_out(project, readiness),
                message=(
                    "Retry queued from completed durable stages; failed stages "
                    "will be retried within configured limits."
                ),
            )

    async def export_json(self, project_id: uuid.UUID) -> ScriptExportOut:
        detail = await self.get_project(project_id)
        if detail.active_version is None:
            raise ScriptConflict("There is no structured script version to export.")
        content = {
            "project": detail.project.model_dump(mode="json"),
            "proposal": detail.proposal,
            "research_readiness": detail.research_readiness,
            "research_cutoff_at": detail.project.research_cutoff_at.isoformat(),
            "version": detail.active_version.model_dump(mode="json"),
            "agents": [item.model_dump(mode="json") for item in detail.agents],
            "integrity_disclaimer": (
                "Claim linkage and process checks are not certification of historical truth."
            ),
        }
        return ScriptExportOut(
            filename=f"documentary-script-{project_id}-v{detail.active_version.version_number}.json",
            content=content,
        )

    async def _validate_project_readiness(self, project_id: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            proposal = await session.get(DocumentaryProposal, project.proposal_id)
            dossier = await session.get(ResearchDossier, project.research_dossier_id)
            return await self._readiness_in_session(session, proposal, dossier)

    async def _readiness_in_session(
        self, session: Any, proposal: DocumentaryProposal | None, dossier: ResearchDossier | None
    ) -> dict[str, Any]:
        if proposal is None:
            return self._missing_readiness("The Phase 2 proposal is unavailable.")
        if dossier is None:
            return self._missing_readiness("The Phase 3 research dossier is unavailable.")
        run = (
            await session.get(ResearchRun, dossier.latest_run_id) if dossier.latest_run_id else None
        )
        cutoff = _aware(run.completed_at if run else None) or _aware(dossier.reviewed_at)
        readiness = dict(dossier.readiness or {})
        conditions = [
            (proposal.status == "approved", "The Phase 2 proposal must remain human-approved."),
            (dossier.status == "reviewed", "The Phase 3 dossier must complete human review."),
            (
                dossier.review_outcome == "ready_for_future_development",
                "The Phase 3 reviewer must mark the dossier ready for future development.",
            ),
            # Readiness gates are advisory; the human review outcome is the decision.
            (cutoff is not None, "A Phase 3 research cut-off timestamp is required."),
        ]
        # A script is written from the dossier's claims; with too few it can only be filler
        # (the D.B. Cooper dossier had none and its "5-minute" script came out 32 words).
        claim_count = int(
            await session.scalar(
                select(func.count(ResearchClaim.id)).where(
                    ResearchClaim.dossier_id == dossier.id,
                    ResearchClaim.is_material.is_(True),
                )
            )
            or 0
        )
        conditions.append(
            (
                claim_count >= MIN_SCRIPT_CLAIMS,
                f"The dossier has {claim_count} sourced claim(s); a script needs at least "
                f"{MIN_SCRIPT_CLAIMS}. Run the research again or add claims before writing.",
            )
        )
        off_subject = next(
            (
                gate for gate in (readiness.get("gates") or [])
                if isinstance(gate, dict)
                and gate.get("key") == "about_the_subject" and gate.get("blocking")
            ),
            None,
        )
        conditions.append(
            (
                off_subject is None,
                "The dossier is not about the film's subject: "
                f"{(off_subject or {}).get('reason', '')}",
            )
        )
        missing = [reason for passed, reason in conditions if not passed]
        return {
            "status": "ready_for_script_development" if not missing else "blocked",
            "ready": not missing,
            "reason": "Ready for script development." if not missing else " ".join(missing),
            "proposal_status": proposal.status,
            "dossier_status": dossier.status,
            "review_outcome": dossier.review_outcome,
            "reviewed_at": _aware_iso(dossier.reviewed_at),
            "research_cutoff_at": cutoff,
            "readiness": readiness,
            "limitations": list(readiness.get("limitations", []))[:40],
            "critical_claims": readiness.get("critical_claims", []),
            "gaps": list(dossier.gaps or [])[:100],
        }

    @staticmethod
    def _missing_readiness(
        reason: str = "The linked research input is not ready.",
    ) -> dict[str, Any]:
        return {
            "status": "blocked",
            "ready": False,
            "reason": reason,
            "limitations": [],
            "gaps": [],
        }

    async def _mark_project_blocked(self, project_id: uuid.UUID, readiness: dict[str, Any]) -> None:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id)
            if project is not None and project.status not in {"approved", "rejected", "cancelled"}:
                project.status = "blocked_research"
                project.current_node = "research_readiness_gate"
                project.error_summary = {
                    "reason": str(readiness.get("reason", "Research readiness is blocked."))[:1000]
                }
                project.updated_at = datetime.now(UTC)
                if project.active_run_id:
                    run = await session.get(ScriptRun, project.active_run_id)
                    if run is not None:
                        run.status = "blocked_research"
                        run.current_node = "research_readiness_gate"
                        run.completed_at = datetime.now(UTC)
                await session.commit()

    async def _build_project_context(
        self, project_id: uuid.UUID
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            proposal = await session.get(DocumentaryProposal, project.proposal_id)
            dossier = await session.get(ResearchDossier, project.research_dossier_id)
            readiness = await self._readiness_in_session(session, proposal, dossier)
            if proposal is None or dossier is None:
                return {}, readiness
            if readiness["status"] != "ready_for_script_development":
                return {
                    "proposal": {"id": str(proposal.id)},
                    "dossier": {"id": str(dossier.id)},
                    "config": dict(project.config or {}),
                }, readiness
            question = str((proposal.content or {}).get("central_question", ""))
            query_terms = _tokens(
                f"{proposal.working_title} {question} "
                f"{str((proposal.content or {}).get('recommended_angle', ''))}"
            )
            claim_rows = list(
                (
                    await session.scalars(
                        select(ResearchClaim)
                        .where(ResearchClaim.dossier_id == dossier.id)
                        .order_by(ResearchClaim.is_material.desc(), ResearchClaim.created_at)
                        .limit(200)
                    )
                ).all()
            )
            claim_rows.sort(
                key=lambda row: (
                    row.is_material,
                    row.review_status in {"resolved", "in_review"},
                    len(_tokens(row.text) & query_terms),
                ),
                reverse=True,
            )
            claim_rows = claim_rows[:120]
            claim_ids = [row.id for row in claim_rows]
            evidence_map: dict[uuid.UUID, list[dict[str, Any]]] = {row.id: [] for row in claim_rows}
            source_map: dict[uuid.UUID, ResearchSource] = {}
            if claim_ids:
                evidence_rows = (
                    await session.execute(
                        select(ResearchClaimEvidence, ResearchCitation, ResearchSource)
                        .join(
                            ResearchCitation,
                            ResearchCitation.id == ResearchClaimEvidence.citation_id,
                        )
                        .join(ResearchSource, ResearchSource.id == ResearchClaimEvidence.source_id)
                        .where(
                            ResearchClaimEvidence.claim_id.in_(claim_ids),
                            ResearchSource.dossier_id == dossier.id,
                        )
                        .order_by(ResearchClaimEvidence.created_at)
                        .limit(1200)
                    )
                ).all()
                for evidence, citation, source in evidence_rows:
                    source_map[source.id] = source
                    evidence_map[evidence.claim_id].append(
                        {
                            "source_id": str(source.id),
                            "source_title": source.title[:300],
                            "publisher": source.publisher[:160],
                            "source_url": source.url,
                            "quote": citation.quote[:900],
                            "locator": citation.locator[:300],
                            "quote_verified": citation.quote_verified,
                            "relationship": evidence.relationship,
                            "confidence": evidence.confidence,
                            "rationale": evidence.rationale[:500],
                            "independence_group": source.independence_group[:160],
                            "date_basis": "event_date"
                            if source.event_date
                            else "publication_date"
                            if source.published_at
                            else "unknown",
                        }
                    )
            claim_data = [
                {
                    "id": str(row.id),
                    "text": row.text[:1000],
                    "claim_type": row.claim_type,
                    "review_status": row.review_status,
                    "atomicity_status": row.atomicity_status,
                    "is_material": row.is_material,
                    "scope_note": row.scope_note[:900],
                    "review_note": row.review_note[:800] if row.review_note else None,
                    "evidence": evidence_map.get(row.id, [])[:12],
                }
                for row in claim_rows
            ]
            # One film, one case. A dossier collected before sources were sorted by
            # case can hold claims about a different incident that shares a word with
            # the title; a script written from them tells three stories as one.
            content = dict(proposal.content or {})
            set_aside = 0
            if is_single_case(
                proposal.working_title, str(content.get("main_subject", "")), question
            ):
                every_source = list(
                    (
                        await session.scalars(
                            select(ResearchSource).where(ResearchSource.dossier_id == dossier.id)
                        )
                    ).all()
                )
                focus = case_focus(
                    [proposal.working_title, str(content.get("main_subject", "")), question,
                     str(content.get("recommended_angle", ""))],
                    [FocusSource(str(r.id), r.title, r.excerpt or "", r.independence_group)
                     for r in every_source],
                )  # fmt: skip
                if focus.found:
                    on_case_claims = [
                        claim
                        for claim in claim_data
                        if not claim["evidence"]
                        or any(e["source_id"] not in focus.off_case for e in claim["evidence"])
                    ]
                    if len(on_case_claims) >= 8:
                        set_aside = len(claim_data) - len(on_case_claims)
                        claim_data = on_case_claims
                        for claim in claim_data:
                            claim["evidence"] = [
                                e for e in claim["evidence"]
                                if e["source_id"] not in focus.off_case
                            ]  # fmt: skip
                        source_map = {
                            key: row for key, row in source_map.items()
                            if str(key) not in focus.off_case
                        }  # fmt: skip
            source_rows = list(
                (
                    await session.scalars(
                        select(ResearchSource)
                        .where(ResearchSource.id.in_(list(source_map) or [uuid.uuid4()]))
                        .order_by(ResearchSource.evaluation_score.desc())
                        .limit(120)
                    )
                ).all()
            )
            source_data = [
                {
                    "id": str(row.id),
                    "title": row.title[:400],
                    "publisher": row.publisher[:200],
                    "author": row.author[:200] if row.author else None,
                    "source_type": row.source_type,
                    "url": row.url,
                    "published_at": _aware_iso(row.published_at),
                    "event_date": _aware_iso(row.event_date),
                    "excerpt": row.excerpt[:700],
                    "independence_group": row.independence_group[:200],
                    "access_level": row.access_level,
                    "evaluation_score": row.evaluation_score,
                    "license_note": row.license_name,
                }
                for row in source_rows
            ]
            chronology_rows = list(
                (
                    await session.scalars(
                        select(ResearchChronologyEntry)
                        .where(ResearchChronologyEntry.dossier_id == dossier.id)
                        .order_by(
                            ResearchChronologyEntry.date_start, ResearchChronologyEntry.created_at
                        )
                        .limit(100)
                    )
                ).all()
            )
            chronology = [
                {
                    "id": str(row.id),
                    "source_id": str(row.source_id),
                    "citation_id": str(row.citation_id) if row.citation_id else None,
                    "date_label": row.date_label,
                    "date_basis": row.date_basis,
                    "description": row.description[:1000],
                }
                for row in chronology_rows
            ]
            content = dict(proposal.content or {})
            plan = (
                content.get("research_plan")
                if isinstance(content.get("research_plan"), dict)
                else {}
            )
            # One story shape per film (genre, hook, body arc, ending), chosen once and kept,
            # and steered away from the shapes the most recent scripts used.
            shape = dict((project.config or {}).get("story_shape") or {})
            if not shape.get("hook"):
                recent_configs = (
                    await session.scalars(
                        select(ScriptProject.config)
                        .where(ScriptProject.id != project.id)
                        .order_by(ScriptProject.created_at.desc())
                        .limit(6)
                    )
                ).all()
                recent = [
                    c["story_shape"]
                    for c in reversed(recent_configs)
                    if isinstance(c, dict) and isinstance(c.get("story_shape"), dict)
                ]
                shape = choose_shape(
                    proposal.working_title,
                    " ".join(
                        [question, str(content.get("recommended_angle", ""))]
                        + [str(item.get("text", "")) for item in claim_data[:40]]
                    ),
                    recent=recent,
                )
                project.config = {**dict(project.config or {}), "story_shape": shape}
                await session.commit()
            context = {
                "project_id": str(project.id),
                "config": dict(project.config or {}),
                "proposal": {
                    "id": str(proposal.id),
                    "working_title": proposal.working_title[:500],
                    "status": proposal.status,
                    "central_question": str(content.get("central_question", ""))[:1000],
                    "recommended_angle": str(content.get("recommended_angle", ""))[:1600],
                    "research_questions": [
                        str(value)[:500] for value in plan.get("questions_to_investigate", [])[:20]
                    ]
                    if isinstance(plan, dict)
                    else [],
                    "disputed_points": [
                        str(value)[:500] for value in plan.get("disputed_points", [])[:20]
                    ]
                    if isinstance(plan, dict)
                    else [],
                    "caution_claims": [
                        str(value)[:500] for value in plan.get("caution_claims", [])[:20]
                    ]
                    if isinstance(plan, dict)
                    else [],
                },
                "dossier": {
                    "id": str(dossier.id),
                    "status": dossier.status,
                    "review_outcome": dossier.review_outcome,
                    "research_cutoff_at": _aware_iso(readiness["research_cutoff_at"]),
                    "readiness": dict(dossier.readiness or {}),
                    "gaps": list(dossier.gaps or [])[:50],
                    "limitations": list((dossier.readiness or {}).get("limitations", []))[:30],
                    "claims_set_aside_as_another_case": set_aside,
                },
                "claims": claim_data,
                "sources": source_data,
                "chronology": chronology,
            }
            context = self._bound_context(context)
            context["config"] = fit_runtime_to_evidence(
                context["config"], list(context.get("claims") or [])
            )
            return context, readiness

    def _bound_context(self, context: dict[str, Any]) -> dict[str, Any]:
        """Fit the research context under the model input cap, keeping the best claims.

        Each step keeps fewer claims and shorter quotes. It used to stop at 20 claims with
        four full quotes each, and a dossier of verbatim rule claims (long quotes, long
        search URLs) overflowed and failed the script at "load context". It now shrinks
        down to the fewest claims a script may be written from before giving up.
        """
        max_chars = self.settings.script_max_context_chars
        all_claims = list(context.get("claims", []))
        # (claims kept, evidence per claim, quote chars, claim chars, excerpt chars)
        steps = [
            (120, 12, 900, 1000, 700),
            (80, 4, 500, 500, 300),
            (60, 3, 400, 400, 240),
            (40, 2, 320, 360, 200),
            (30, 2, 260, 320, 160),
            (20, 1, 220, 300, 120),
            (14, 1, 200, 260, 100),
            (10, 1, 180, 240, 80),
            (MIN_SCRIPT_CLAIMS, 1, 160, 220, 60),
        ]
        for claim_count, per_claim, quote_chars, text_chars, excerpt_chars in steps:
            if claim_count > len(all_claims) and claim_count != steps[0][0]:
                claim_count = len(all_claims)
            claims = []
            for item in all_claims[:claim_count]:
                claim = dict(item)
                claim["text"] = str(claim.get("text", ""))[:text_chars]
                claim["scope_note"] = str(claim.get("scope_note", ""))[: text_chars // 2]
                if claim.get("review_note"):
                    claim["review_note"] = str(claim["review_note"])[: text_chars // 2]
                evidence = []
                for entry in list(claim.get("evidence", []))[:per_claim]:
                    if not isinstance(entry, dict):
                        continue
                    entry = dict(entry)
                    entry["quote"] = str(entry.get("quote", ""))[:quote_chars]
                    entry["source_title"] = str(entry.get("source_title", ""))[:160]
                    entry["source_url"] = str(entry.get("source_url", ""))[:240]
                    entry["locator"] = str(entry.get("locator", ""))[:120]
                    entry["rationale"] = str(entry.get("rationale", ""))[:160]
                    evidence.append(entry)
                claim["evidence"] = evidence
                claims.append(claim)
            used_sources = {
                str(evidence.get("source_id"))
                for item in claims
                for evidence in item.get("evidence", [])
                if evidence.get("source_id")
            }
            sources = []
            for item in context.get("sources", []):
                if str(item.get("id")) not in used_sources:
                    continue
                source = dict(item)
                source["excerpt"] = str(source.get("excerpt", ""))[:excerpt_chars]
                source["url"] = str(source.get("url", ""))[:240]
                source["title"] = str(source.get("title", ""))[:200]
                sources.append(source)
            source_ids = {str(source.get("id")) for source in sources}
            bounded = dict(context)
            bounded["claims"] = claims
            bounded["sources"] = sources[:100]
            bounded["chronology"] = [
                item
                for item in context.get("chronology", [])
                if str(item.get("source_id")) in source_ids
            ][: max(20, claim_count)]
            if claim_count < 120:
                dossier = dict(bounded.get("dossier") or {})
                dossier["gaps"] = list(dossier.get("gaps", []))[:10]
                dossier["limitations"] = list(dossier.get("limitations", []))[:10]
                readiness = dict(dossier.get("readiness") or {})
                readiness.pop("gates", None)
                dossier["readiness"] = readiness
                bounded["dossier"] = dossier
            if len(json.dumps(bounded, ensure_ascii=True, separators=(",", ":"))) <= max_chars:
                return bounded
        raise ScriptConflict(
            f"Even the {MIN_SCRIPT_CLAIMS} strongest claims with short quotes exceed the "
            f"script input limit of {max_chars} characters; raise SCRIPT_MAX_CONTEXT_CHARS."
        )

    async def _save_story_version(
        self,
        *,
        project_id: uuid.UUID,
        existing_version_id: str | None,
        brief: NarrativeResearchBrief,
        architecture: NarrativeArchitecture,
        retention: RetentionBlueprint,
        config: dict[str, Any],
        research_cutoff_at: str,
    ) -> uuid.UUID:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            version = (
                await session.get(ScriptVersion, uuid.UUID(existing_version_id))
                if existing_version_id
                else None
            )
            if version is not None and version.status == "approved":
                raise ScriptConflict("Approved script versions are immutable.")
            if version is None:
                number = project.version_number + 1
                version = ScriptVersion(
                    project_id=project.id,
                    version_number=number,
                    status="draft",
                    title=project.title,
                    central_question=architecture.central_question,
                    narrative_approach=architecture.selected_approach,
                    intended_runtime_minutes=int(config.get("target_runtime_minutes", 15)),
                    word_count=0,
                    estimated_runtime_minutes=0.0,
                    narrative_brief=brief.model_dump(mode="json"),
                    architecture=architecture.model_dump(mode="json"),
                    retention_blueprint=retention.model_dump(mode="json"),
                    integrity_report={},
                    revision_notes=None,
                    content_hash="",
                )
                session.add(version)
                await session.flush()
                project.version_number = number
                project.active_version_id = version.id
            else:
                version.central_question = architecture.central_question
                version.narrative_approach = architecture.selected_approach
                version.intended_runtime_minutes = int(config.get("target_runtime_minutes", 15))
                version.narrative_brief = brief.model_dump(mode="json")
                version.architecture = architecture.model_dump(mode="json")
                version.retention_blueprint = retention.model_dump(mode="json")
                project.active_version_id = version.id
            project.research_cutoff_at = datetime.fromisoformat(
                research_cutoff_at.replace("Z", "+00:00")
            )
            project.updated_at = datetime.now(UTC)
            await session.commit()
            return version.id

    async def _record_agent_run(
        self, *, run_id: uuid.UUID, agent_name: str, subtask: str, result: AgentResult[Any]
    ) -> None:
        output = result.output.model_dump(mode="json")
        if subtask:
            output = {**output, "subtask": subtask}
        async with self.database.session_factory() as session:
            session.add(
                ScriptAgentRun(
                    run_id=run_id,
                    agent_name=agent_name[:60],
                    subtask=subtask[:100],
                    status="completed",
                    analysis_method=result.analysis_method,
                    prompt_version="phase4-v1",
                    provider=result.provider,
                    model=result.model,
                    output=output,
                    warning_codes=list(result.warnings)[:30],
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens,
                    started_at=datetime.now(UTC),
                    completed_at=datetime.now(UTC),
                )
            )
            await session.commit()

    async def _persist_integrity_requests(
        self,
        *,
        project_id: uuid.UUID,
        version_id: uuid.UUID,
        requests: list[dict[str, Any]],
        issues: list[dict[str, Any]],
    ) -> None:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id)
            if project is None:
                return
            candidates: list[dict[str, Any]] = [item for item in requests if isinstance(item, dict)]
            candidates.extend(
                {
                    "request_text": str(issue.get("required_action", issue.get("finding", ""))),
                    "claim_id": issue.get("claim_id"),
                    "chapter_key": issue.get("chapter_key"),
                }
                for issue in issues
                if isinstance(issue, dict) and issue.get("research_needed")
            )
            for item in candidates[:100]:
                text = str(item.get("request_text", item.get("request", ""))).strip()[:3000]
                if len(text) < 8:
                    continue
                claim_id = None
                try:
                    if item.get("claim_id"):
                        claim_id = uuid.UUID(str(item["claim_id"]))
                        if not await self._claim_belongs_to_dossier(
                            session, claim_id, project.research_dossier_id
                        ):
                            claim_id = None
                except ValueError:
                    claim_id = None
                duplicate = await session.scalar(
                    select(ScriptSupplementalResearchRequest.id).where(
                        ScriptSupplementalResearchRequest.project_id == project.id,
                        ScriptSupplementalResearchRequest.version_id == version_id,
                        ScriptSupplementalResearchRequest.request_text == text,
                        ScriptSupplementalResearchRequest.status == "open",
                    )
                )
                if duplicate is None:
                    session.add(
                        ScriptSupplementalResearchRequest(
                            project_id=project.id,
                            dossier_id=project.research_dossier_id,
                            version_id=version_id,
                            claim_id=claim_id,
                            chapter_key=str(item.get("chapter_key", ""))[:80] or None,
                            request_text=text,
                            status="open",
                            related_claim_ids=[],
                        )
                    )
            await session.commit()

    async def _persist_script_package(
        self,
        *,
        project_id: uuid.UUID,
        version_id: uuid.UUID,
        config: dict[str, Any],
        chapters: list[ChapterDraft],
        scene_plan: dict[str, Any],
        editorial_review: dict[str, Any],
        integrity_report: dict[str, Any],
    ) -> None:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            version = await session.get(ScriptVersion, version_id, with_for_update=True)
            if project is None or version is None or version.project_id != project_id:
                raise ScriptNotFound("The script version or project was not found.")
            if version.status == "approved":
                raise ScriptConflict(
                    "Approved script versions are immutable; create a new revision."
                )
            # Keep the version atomic and retry-safe by replacing only its unapproved child package.
            old_chapters = list(
                (
                    await session.scalars(
                        select(ScriptChapter.id).where(ScriptChapter.version_id == version.id)
                    )
                ).all()
            )
            old_block_ids = list(
                (
                    await session.scalars(
                        select(NarrationBlock.id)
                        .join(ScriptChapter, ScriptChapter.id == NarrationBlock.chapter_id)
                        .where(ScriptChapter.version_id == version.id)
                    )
                ).all()
            )
            await session.execute(
                delete(ScriptClaimReference).where(ScriptClaimReference.version_id == version.id)
            )
            await session.execute(delete(ScriptScene).where(ScriptScene.version_id == version.id))
            if old_block_ids:
                await session.execute(
                    delete(NarrationBlock).where(NarrationBlock.id.in_(old_block_ids))
                )
            if old_chapters:
                await session.execute(
                    delete(ScriptChapter).where(ScriptChapter.id.in_(old_chapters))
                )
            allowed_claim_ids = await self._dossier_claim_ids(session, project.research_dossier_id)
            chapter_rows: dict[str, ScriptChapter] = {}
            block_rows: dict[str, NarrationBlock] = {}
            total_words = 0
            for chapter_index, chapter in enumerate(chapters):
                architecture_chapter: dict[str, Any] = next(
                    (
                        item
                        for item in version.architecture.get("chapters", [])
                        if item.get("chapter_key") == chapter.chapter_key
                    ),
                    {},
                )
                chapter_row = ScriptChapter(
                    version_id=version.id,
                    chapter_key=chapter.chapter_key,
                    order_index=chapter_index,
                    title=str(architecture_chapter.get("title", chapter.chapter_key))[:300],
                    purpose=str(architecture_chapter.get("purpose", ""))[:4000],
                    opening_question=str(architecture_chapter.get("main_question", ""))[:1000],
                    ending=chapter.ending[:4000],
                    estimated_duration_seconds=int(
                        architecture_chapter.get("estimated_duration_seconds", 0)
                    ),
                    word_allocation=int(architecture_chapter.get("word_allocation", 0)),
                    scene_ids=[],
                )
                session.add(chapter_row)
                await session.flush()
                chapter_rows[chapter.chapter_key] = chapter_row
                for block_index, block in enumerate(chapter.blocks):
                    if not set(block.claim_ids) <= allowed_claim_ids:
                        raise ScriptConflict(
                            "A narration block references a claim outside the linked dossier."
                        )
                    # Notes to the editor are never narration; a block that was only a
                    # note is kept empty and skipped by audio, pictures and captions.
                    spoken = spoken_text(block.text)
                    count = word_count(spoken)
                    total_words += count
                    block_row = NarrationBlock(
                        chapter_id=chapter_row.id,
                        block_key=block.block_key,
                        order_index=block_index,
                        text=spoken,
                        delivery_notes=block.delivery_notes.strip()[:500],
                        scene_ids=[],
                        word_count=count,
                    )
                    session.add(block_row)
                    await session.flush()
                    block_rows[block.block_key] = block_row
                    for claim_id in block.claim_ids:
                        session.add(
                            ScriptClaimReference(
                                version_id=version.id,
                                claim_id=uuid.UUID(claim_id),
                                chapter_id=chapter_row.id,
                                narration_block_id=block_row.id,
                                relationship="supports",
                                qualification=" ".join(block.qualifications)[:2000],
                            )
                        )
            raw_scenes = scene_plan.get("scenes", []) if isinstance(scene_plan, dict) else []
            scene_records = [item for item in raw_scenes if isinstance(item, dict)]
            mapped_blocks = {
                str(key) for scene in scene_records for key in scene.get("narration_block_keys", [])
            }
            for chapter in chapters:
                for block in chapter.blocks:
                    if block.block_key not in mapped_blocks:
                        scene_records.append(
                            {
                                "scene_key": f"fallback-{len(scene_records) + 1:04d}",
                                "chapter_key": chapter.chapter_key,
                                "narration_block_keys": [block.block_key],
                                "title": "Factual visual explanation",
                                "purpose": "Support comprehension without adding new facts.",
                                "visual_intention": (
                                    "Use a restrained map, timeline, diagram or on-screen text "
                                    "after asset and historical-accuracy review."
                                ),
                                "visual_category": "on_screen_text",
                                "estimated_duration_seconds": max(
                                    5,
                                    int(
                                        word_count(block.text)
                                        * 60
                                        / int(
                                            config.get(
                                                "words_per_minute",
                                                self.settings.script_words_per_minute,
                                            )
                                        )
                                    ),
                                ),
                                "claim_ids": list(block.claim_ids),
                                "factual_constraints": [
                                    "Do not imply an archival asset exists "
                                    "unless independently verified."
                                ],
                                "animation_opportunities": [],
                                "transition": (
                                    "Follow the script's evidence-linked narrative order."
                                ),
                            }
                        )
            scene_keys_seen: set[str] = set()
            scene_order_by_chapter: dict[str, int] = {}
            for scene in scene_records[:500]:
                chapter_key = str(scene.get("chapter_key", ""))
                scene_chapter_row = chapter_rows.get(chapter_key)
                block_keys = [
                    str(value)
                    for value in scene.get("narration_block_keys", [])
                    if str(value) in block_rows
                ]
                if scene_chapter_row is None or not block_keys:
                    continue
                scene_key = (
                    str(scene.get("scene_key", ""))[:100] or f"scene-{len(scene_keys_seen) + 1:04d}"
                )
                if scene_key in scene_keys_seen:
                    scene_key = f"{scene_key[:85]}-{len(scene_keys_seen) + 1}"
                scene_keys_seen.add(scene_key)
                order = scene_order_by_chapter.get(chapter_key, 0)
                scene_order_by_chapter[chapter_key] = order + 1
                claim_ids = list(
                    dict.fromkeys(
                        str(item)
                        for item in scene.get("claim_ids", [])
                        if str(item) in allowed_claim_ids
                    )
                )
                scene_row = ScriptScene(
                    version_id=version.id,
                    chapter_id=scene_chapter_row.id,
                    scene_key=scene_key,
                    order_index=order,
                    title=str(scene.get("title", "Scene"))[:300],
                    purpose=str(scene.get("purpose", ""))[:4000],
                    narration_block_ids=[str(block_rows[key].id) for key in block_keys],
                    visual_intention=str(scene.get("visual_intention", ""))[:6000],
                    visual_category=str(scene.get("visual_category", "diagram"))[:64],
                    estimated_duration_seconds=max(
                        0, min(3600, int(scene.get("estimated_duration_seconds", 0)))
                    ),
                    claim_ids=claim_ids,
                    factual_constraints=[
                        str(item)[:800] for item in scene.get("factual_constraints", [])[:20]
                    ],
                    animation_opportunities=[
                        item
                        for item in scene.get("animation_opportunities", [])[:10]
                        if isinstance(item, dict)
                    ],
                    transition=str(scene.get("transition", ""))[:2000],
                )
                session.add(scene_row)
                scene_chapter_row.scene_ids.append(scene_key)
                for key in block_keys:
                    block_rows[key].scene_ids.append(scene_key)
            wpm = int(config.get("words_per_minute", self.settings.script_words_per_minute))
            quality = (
                editorial_review.get("quality") if isinstance(editorial_review, dict) else None
            )
            if isinstance(quality, dict):
                # The assessment travels with the version it judged.
                integrity_report = {**integrity_report, "editorial_quality": quality}
            version.word_count = total_words
            version.estimated_runtime_minutes = estimated_runtime_minutes(total_words, wpm)
            version.intended_runtime_minutes = int(config.get("target_runtime_minutes", 15))
            version.integrity_report = _json_value(integrity_report)
            version.content_hash = _content_hash(
                {
                    "title": version.title,
                    "central_question": version.central_question,
                    "architecture": version.architecture,
                    "chapters": [item.model_dump(mode="json") for item in chapters],
                    "scenes": scene_records,
                    "integrity": integrity_report,
                }
            )
            version.status = "draft"
            project.active_version_id = version.id
            project.integrity_status = str(integrity_report.get("status", "not_run"))
            open_requests = int(
                await session.scalar(
                    select(func.count())
                    .select_from(ScriptSupplementalResearchRequest)
                    .where(
                        ScriptSupplementalResearchRequest.project_id == project.id,
                        ScriptSupplementalResearchRequest.status == "open",
                    )
                )
                or 0
            )
            integrity_status = str(integrity_report.get("status", "not_run"))
            editorial_issues = (
                [
                    item
                    for item in editorial_review.get("issues", [])[:200]
                    if isinstance(item, dict)
                ]
                if isinstance(editorial_review, dict)
                else []
            )
            editorial_blockers = any(
                item.get("severity") in {"critical", "major"} for item in editorial_issues
            )
            not_approved = isinstance(quality, dict) and not quality.get("approved")
            project.status = (
                "awaiting_research"
                if open_requests or integrity_status == "BLOCKED_PENDING_ADDITIONAL_RESEARCH"
                else "requires_correction"
                if integrity_status == "REQUIRES_CORRECTION" or editorial_blockers or not_approved
                else "awaiting_final_approval"
            )
            project.progress = 1.0
            project.current_node = "persist_version"
            project.updated_at = datetime.now(UTC)
            if isinstance(editorial_review, dict):
                session.add(
                    ScriptEditorialReview(
                        version_id=version.id,
                        summary=str(editorial_review.get("summary", ""))[:6000],
                        analysis_method=str(editorial_review.get("analysis_method", "rules"))[:24],
                        issues=editorial_issues,
                    )
                )
            await session.commit()

    async def _claim_coverage(
        self, session: Any, project: ScriptProject, version_id: uuid.UUID | None
    ) -> dict[str, Any]:
        if version_id is None:
            return {
                "blocks_total": 0,
                "blocks_with_claim_references": 0,
                "material_claims_in_dossier": 0,
                "linked_claims": 0,
                "coverage_percent": 0.0,
            }
        blocks = list(
            (
                await session.scalars(
                    select(NarrationBlock)
                    .join(ScriptChapter, ScriptChapter.id == NarrationBlock.chapter_id)
                    .where(ScriptChapter.version_id == version_id)
                )
            ).all()
        )
        references = list(
            (
                await session.scalars(
                    select(ScriptClaimReference).where(
                        ScriptClaimReference.version_id == version_id
                    )
                )
            ).all()
        )
        dossier_claim_ids = await self._dossier_claim_ids(session, project.research_dossier_id)
        material_count = int(
            await session.scalar(
                select(func.count())
                .select_from(ResearchClaim)
                .where(
                    ResearchClaim.dossier_id == project.research_dossier_id,
                    ResearchClaim.is_material.is_(True),
                )
            )
            or 0
        )
        linked = {item.claim_id for item in references}
        blocks_with_refs = {
            item.narration_block_id for item in references if item.narration_block_id is not None
        }
        return {
            "blocks_total": len(blocks),
            "blocks_with_claim_references": len(blocks_with_refs),
            "material_claims_in_dossier": material_count,
            "linked_claims": len(linked & dossier_claim_ids),
            "coverage_percent": round(100 * len(blocks_with_refs) / len(blocks), 1)
            if blocks
            else 0.0,
            "notice": "Coverage measures traceability, not historical truth.",
        }

    async def _version_out(self, session: Any, row: ScriptVersion) -> ScriptVersionOut:
        chapters = list(
            (
                await session.scalars(
                    select(ScriptChapter)
                    .where(ScriptChapter.version_id == row.id)
                    .order_by(ScriptChapter.order_index)
                )
            ).all()
        )
        scenes = list(
            (
                await session.scalars(
                    select(ScriptScene)
                    .where(ScriptScene.version_id == row.id)
                    .order_by(ScriptScene.order_index)
                )
            ).all()
        )
        references = list(
            (
                await session.scalars(
                    select(ScriptClaimReference).where(ScriptClaimReference.version_id == row.id)
                )
            ).all()
        )
        refs_by_block: dict[uuid.UUID, list[ScriptClaimReference]] = {}
        refs_by_chapter: dict[uuid.UUID, list[ScriptClaimReference]] = {}
        for reference in references:
            if reference.narration_block_id:
                refs_by_block.setdefault(reference.narration_block_id, []).append(reference)
            if reference.chapter_id:
                refs_by_chapter.setdefault(reference.chapter_id, []).append(reference)
        chapter_out: list[ScriptChapterOut] = []
        chapter_key_by_id: dict[uuid.UUID, str] = {}
        for chapter in chapters:
            chapter_key_by_id[chapter.id] = chapter.chapter_key
            blocks = list(
                (
                    await session.scalars(
                        select(NarrationBlock)
                        .where(NarrationBlock.chapter_id == chapter.id)
                        .order_by(NarrationBlock.order_index)
                    )
                ).all()
            )
            block_out = []
            chapter_claim_ids = {
                reference.claim_id for reference in refs_by_chapter.get(chapter.id, [])
            }
            for block in blocks:
                block_refs = refs_by_block.get(block.id, [])
                claim_ids = list(dict.fromkeys(reference.claim_id for reference in block_refs))
                chapter_claim_ids.update(claim_ids)
                qualifications = list(
                    dict.fromkeys(
                        reference.qualification
                        for reference in block_refs
                        if reference.qualification.strip()
                    )
                )
                block_out.append(
                    {
                        "id": block.id,
                        "block_key": block.block_key,
                        "order_index": block.order_index,
                        "text": block.text,
                        "delivery_notes": block.delivery_notes,
                        "scene_ids": list(block.scene_ids or []),
                        "word_count": block.word_count,
                        "claim_ids": claim_ids,
                        "qualifications": qualifications,
                    }
                )
            chapter_out.append(
                ScriptChapterOut(
                    id=chapter.id,
                    chapter_key=chapter.chapter_key,
                    order_index=chapter.order_index,
                    title=chapter.title,
                    purpose=chapter.purpose,
                    opening_question=chapter.opening_question,
                    ending=chapter.ending,
                    estimated_duration_seconds=chapter.estimated_duration_seconds,
                    word_allocation=chapter.word_allocation,
                    scene_ids=list(chapter.scene_ids or []),
                    narration_blocks=block_out,
                    claim_ids=list(chapter_claim_ids),
                )
            )
        scene_out = [
            ScriptSceneOut(
                id=scene.id,
                scene_key=scene.scene_key,
                chapter_id=scene.chapter_id,
                chapter_key=chapter_key_by_id.get(scene.chapter_id, "unknown"),
                order_index=scene.order_index,
                title=scene.title,
                purpose=scene.purpose,
                narration_block_ids=list(scene.narration_block_ids or []),
                visual_intention=scene.visual_intention,
                visual_category=scene.visual_category,
                estimated_duration_seconds=scene.estimated_duration_seconds,
                claim_ids=list(scene.claim_ids or []),
                factual_constraints=list(scene.factual_constraints or []),
                animation_opportunities=list(scene.animation_opportunities or []),
                transition=scene.transition,
            )
            for scene in scenes
        ]
        return ScriptVersionOut(
            id=row.id,
            project_id=row.project_id,
            version_number=row.version_number,
            status=row.status,
            title=row.title,
            central_question=row.central_question,
            narrative_approach=row.narrative_approach,
            intended_runtime_minutes=row.intended_runtime_minutes,
            word_count=row.word_count,
            estimated_runtime_minutes=row.estimated_runtime_minutes,
            narrative_brief=dict(row.narrative_brief or {}),
            architecture=dict(row.architecture or {}),
            retention_blueprint=dict(row.retention_blueprint or {}),
            integrity_report=dict(row.integrity_report or {}),
            revision_notes=row.revision_notes,
            content_hash=row.content_hash,
            created_at=row.created_at,
            approved_at=row.approved_at,
            chapters=chapter_out,
            scenes=scene_out,
        )

    async def _create_run(
        self,
        session: Any,
        project: ScriptProject,
        *,
        state: dict[str, Any],
        stage_status: dict[str, str] | None = None,
    ) -> ScriptRun:
        latest = await session.scalar(
            select(func.max(ScriptRun.run_number)).where(ScriptRun.project_id == project.id)
        )
        run = ScriptRun(
            project_id=project.id,
            run_number=int(latest or 0) + 1,
            status="queued",
            progress=0.0,
            stage_status=dict(stage_status or {}),
            state_json=_json_value(state),
            attempt_count=0,
            model_call_count=0,
            input_tokens=0,
            output_tokens=0,
            error_summary={},
        )
        session.add(run)
        await session.flush()
        project.active_run_id = run.id
        return run

    async def _enqueue(
        self, session: Any, project: ScriptProject, run: ScriptRun, suffix: str
    ) -> None:
        session.add(
            IntelligenceJob(
                job_type="script_development",
                status="queued",
                script_project_id=project.id,
                payload={"project_id": str(project.id), "run_id": str(run.id)},
                max_attempts=self.settings.intelligence_max_attempts,
                idempotency_key=f"script:{project.id}:{run.id}:{suffix}:{uuid.uuid4().hex[:8]}"[
                    :160
                ],
                available_at=datetime.now(UTC),
            )
        )

    async def _control_action(
        self, project_id: uuid.UUID, status: str, message: str
    ) -> ScriptActionOut:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id, with_for_update=True)
            if project is None:
                raise ScriptNotFound("The script project was not found.")
            if project.status in {"approved", "rejected", "cancelled"}:
                raise ScriptConflict(f"A project in '{project.status}' cannot be changed.")
            project.status = status
            project.updated_at = datetime.now(UTC)
            if project.active_run_id:
                run = await session.get(ScriptRun, project.active_run_id)
                if run is not None:
                    run.status = status
                    run.current_node = status
                    run.completed_at = datetime.now(UTC) if status == "cancelled" else None
            if status == "cancelled":
                await self._cancel_queued_jobs(session, project.id)
            await session.commit()
            readiness = await self._readiness_in_session(
                session,
                await session.get(DocumentaryProposal, project.proposal_id),
                await session.get(ResearchDossier, project.research_dossier_id),
            )
            return ScriptActionOut(project=self._project_out(project, readiness), message=message)

    async def _cancel_queued_jobs(self, session: Any, project_id: uuid.UUID) -> None:
        jobs = list(
            (
                await session.scalars(
                    select(IntelligenceJob).where(
                        IntelligenceJob.script_project_id == project_id,
                        IntelligenceJob.status.in_(["queued", "retrying"]),
                    )
                )
            ).all()
        )
        now = datetime.now(UTC)
        for job in jobs:
            job.status = "cancelled"
            job.completed_at = now
            job.updated_at = now
            job.locked_by = None
            job.lease_until = None

    async def _queue_integrity_rerun(self, session: Any, project: ScriptProject) -> None:
        if project.active_version_id is None:
            raise ScriptConflict("The project has no script version to recheck.")
        version = await session.get(ScriptVersion, project.active_version_id)
        if version is None:
            raise ScriptNotFound("The active version was not found.")
        chapters = await self._load_draft_chapters(session, version.id)
        previous = (
            await session.get(ScriptRun, project.active_run_id) if project.active_run_id else None
        )
        state = dict(previous.state_json or {}) if previous else {}
        story_was_approved = bool(state.get("story_approved", False))
        state.update(
            {
                "project_id": str(project.id),
                "proposal_id": str(project.proposal_id),
                "dossier_id": str(project.research_dossier_id),
                "version_id": str(version.id),
                "revision_version_id": str(version.id),
                "chapters": chapters,
                "story_approved": story_was_approved,
                "scene_plan": {},
                "editorial_review": {},
                "integrity_report": {},
                "model_call_count": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "reserved_output_tokens": 0,
                "integrity_blocked": False,
            }
        )
        stages = dict(previous.stage_status or {}) if previous else {}
        for stage in (
            "load_context",
            "scene_sequence_planner",
            "editorial_voice_quality",
            "script_integrity",
            "editorial_approval",
            "persist_version",
        ):
            stages.pop(stage, None)
        run = await self._create_run(session, project, state=state, stage_status=stages)
        project.status = "queued"
        project.current_node = "supplemental_integrity_recheck"
        await self._enqueue(session, project, run, "research-resolved")

    async def _load_draft_chapters(
        self, session: Any, version_id: uuid.UUID
    ) -> list[dict[str, Any]]:
        chapters = list(
            (
                await session.scalars(
                    select(ScriptChapter)
                    .where(ScriptChapter.version_id == version_id)
                    .order_by(ScriptChapter.order_index)
                )
            ).all()
        )
        output = []
        for chapter in chapters:
            blocks = list(
                (
                    await session.scalars(
                        select(NarrationBlock)
                        .where(NarrationBlock.chapter_id == chapter.id)
                        .order_by(NarrationBlock.order_index)
                    )
                ).all()
            )
            block_items = []
            for block in blocks:
                refs = list(
                    (
                        await session.scalars(
                            select(ScriptClaimReference).where(
                                ScriptClaimReference.narration_block_id == block.id
                            )
                        )
                    ).all()
                )
                block_items.append(
                    {
                        "block_key": block.block_key,
                        "paragraph_order": block.order_index,
                        "text": block.text,
                        "claim_ids": [str(item.claim_id) for item in refs],
                        "qualifications": list(
                            dict.fromkeys(
                                item.qualification for item in refs if item.qualification.strip()
                            )
                        ),
                        "delivery_notes": block.delivery_notes,
                    }
                )
            output.append(
                {
                    "chapter_key": chapter.chapter_key,
                    "opening": block_items[0]["text"][:1000] if block_items else "",
                    "blocks": block_items,
                    "ending": chapter.ending,
                }
            )
        return output

    async def _copy_chapter_level_references(
        self,
        session: Any,
        old_version_id: uuid.UUID,
        new_version_id: uuid.UUID,
        chapter_map: dict[uuid.UUID, ScriptChapter],
    ) -> None:
        refs = list(
            (
                await session.scalars(
                    select(ScriptClaimReference).where(
                        ScriptClaimReference.version_id == old_version_id,
                        ScriptClaimReference.narration_block_id.is_(None),
                    )
                )
            ).all()
        )
        for reference in refs:
            new_chapter = chapter_map.get(reference.chapter_id) if reference.chapter_id else None
            session.add(
                ScriptClaimReference(
                    version_id=new_version_id,
                    claim_id=reference.claim_id,
                    chapter_id=new_chapter.id if new_chapter else None,
                    narration_block_id=None,
                    relationship=reference.relationship,
                    qualification=reference.qualification,
                )
            )

    async def _dossier_claim_ids(self, session: Any, dossier_id: uuid.UUID) -> set[str]:
        return {
            str(value)
            for value in (
                await session.scalars(
                    select(ResearchClaim.id).where(ResearchClaim.dossier_id == dossier_id)
                )
            ).all()
        }

    async def _claim_belongs_to_dossier(
        self, session: Any, claim_id: uuid.UUID, dossier_id: uuid.UUID
    ) -> bool:
        return (
            await session.scalar(
                select(ResearchClaim.id).where(
                    ResearchClaim.id == claim_id, ResearchClaim.dossier_id == dossier_id
                )
            )
            is not None
        )

    async def _set_project_status(
        self, project_id: uuid.UUID, status: str, *, current_node: str | None = None
    ) -> None:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id)
            if project is not None:
                project.status = status
                project.current_node = current_node
                project.updated_at = datetime.now(UTC)
                await session.commit()

    async def _current_project_status(self, project_id: uuid.UUID) -> str:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id)
            return project.status if project else "not_found"

    def _project_out(self, row: ScriptProject, readiness: dict[str, Any]) -> ScriptProjectOut:
        return ScriptProjectOut(
            id=row.id,
            proposal_id=row.proposal_id,
            research_dossier_id=row.research_dossier_id,
            title=row.title,
            status=row.status,
            current_node=row.current_node,
            progress=row.progress,
            config=dict(row.config or {}),
            research_readiness=str(readiness.get("status", "blocked")),
            research_cutoff_at=_aware(row.research_cutoff_at) or datetime.now(UTC),
            active_run_id=row.active_run_id,
            active_version_id=row.active_version_id,
            version_number=row.version_number,
            integrity_status=row.integrity_status,
            created_at=_aware(row.created_at) or datetime.now(UTC),
            updated_at=_aware(row.updated_at) or datetime.now(UTC),
        )

    def _run_out(self, row: ScriptRun) -> ScriptRunOut:
        return ScriptRunOut(
            id=row.id,
            run_number=row.run_number,
            status=row.status,
            current_node=row.current_node,
            progress=row.progress,
            stage_status=dict(row.stage_status or {}),
            attempt_count=row.attempt_count,
            model_call_count=row.model_call_count,
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            error_summary=dict(row.error_summary or {}),
            created_at=_aware(row.created_at) or datetime.now(UTC),
            started_at=_aware(row.started_at),
            completed_at=_aware(row.completed_at),
        )

    def _agent_out(self, row: ScriptAgentRun) -> Any:
        return {
            "id": row.id,
            "agent_name": row.agent_name,
            "status": row.status,
            "analysis_method": row.analysis_method,
            "prompt_version": row.prompt_version,
            "provider": row.provider,
            "model": row.model,
            "output": dict(row.output or {}),
            "warning_codes": list(row.warning_codes or []),
            "input_tokens": row.input_tokens,
            "output_tokens": row.output_tokens,
            "started_at": _aware(row.started_at),
            "completed_at": _aware(row.completed_at),
        }

    def _approval_out(self, row: ScriptApprovalEvent) -> Any:
        return {
            "id": row.id,
            "checkpoint": row.checkpoint,
            "action": row.action,
            "note": row.note,
            "version_id": row.version_id,
            "created_at": _aware(row.created_at) or datetime.now(UTC),
        }

    def _research_request_out(
        self, row: ScriptSupplementalResearchRequest
    ) -> ScriptResearchRequestOut:
        return ScriptResearchRequestOut(
            id=row.id,
            project_id=row.project_id,
            dossier_id=row.dossier_id,
            version_id=row.version_id,
            claim_id=row.claim_id,
            chapter_key=row.chapter_key,
            request_text=row.request_text,
            status=row.status,
            resolution_type=row.resolution_type,
            resolution_note=row.resolution_note,
            related_claim_ids=list(row.related_claim_ids or []),
            created_at=_aware(row.created_at) or datetime.now(UTC),
            updated_at=_aware(row.updated_at) or datetime.now(UTC),
        )
