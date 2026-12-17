"""Distribution Director Agent (Agent 1) — content discovery, planning, and
the LangGraph publication pipeline (compliance → packaging → gate → queue).

Direct uploads never run inside a request handler: the pipeline only prepares
and queues durable work executed by the publishing worker.
"""

from __future__ import annotations

import uuid
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.publishing import (
    Publication,
    PublishingAccount,
    PublishingEvent,
    PublishingPackage,
)
from app.models.shorts import (
    ShortApproval,
    ShortClip,
    ShortClipAsset,
    ShortClipStory,
    ShortFormProject,
)
from app.models.video import VideoApproval, VideoProject, VideoRenderJob, VideoRenderOutput
from app.services.publishing.compliance import evaluate_package
from app.services.publishing.errors import PublishingError
from app.services.publishing.monitoring import (
    APPROVED,
    BLOCKED,
    DRAFT,
    READY_FOR_REVIEW,
    UPLOAD_QUEUED,
    transition,
)
from app.services.publishing.packaging import (
    disclosure_payload_for,
    merge_metadata,
    validate_metadata,
)

STRATEGIES = (
    "longform_first",
    "clip_followup",
    "cross_platform_clips",
    "campaign_sequence",
    "single_publication",
)


# --------------------------------------------------------------------- content
async def list_publishable_content(session: AsyncSession) -> list[dict[str, Any]]:
    """Approved Phase 7 documentaries and approved Phase 8 clips."""
    items: list[dict[str, Any]] = []

    finals = (
        await session.execute(
            select(VideoRenderJob, VideoRenderOutput, VideoProject)
            .join(
                VideoRenderOutput,
                (VideoRenderOutput.render_job_id == VideoRenderJob.id)
                & (VideoRenderOutput.output_kind == "master"),
            )
            .join(VideoProject, VideoProject.id == VideoRenderJob.video_project_id)
            .where(VideoRenderJob.job_type == "final", VideoRenderJob.status == "completed")
            .order_by(VideoRenderJob.created_at.desc())
        )
    ).all()
    seen_projects: set[uuid.UUID] = set()
    for _job, output, project in finals:
        if project.id in seen_projects:
            continue
        seen_projects.add(project.id)
        approved = (
            await session.scalars(
                select(VideoApproval)
                .where(
                    VideoApproval.video_project_id == project.id,
                    VideoApproval.action.in_(["approve", "approved"]),
                )
                .order_by(VideoApproval.created_at.desc())
            )
        ).first()
        items.append(
            {
                "source_type": "longform",
                "source_project_id": str(project.id),
                "source_clip_id": None,
                "content_type": "documentary",
                "title": project.title,
                "approved": approved is not None,
                "media_key": output.storage_key,
                "duration_seconds": output.duration_seconds,
            }
        )

    clips = (
        await session.execute(
            select(ShortClip, ShortFormProject)
            .join(ShortFormProject, ShortFormProject.id == ShortClip.short_project_id)
            .order_by(ShortClip.created_at.desc())
        )
    ).all()
    for clip, project in clips:
        if clip.status not in {"rendered", "human_review", "approved"}:
            continue
        approval = (
            await session.scalars(
                select(ShortApproval)
                .where(ShortApproval.clip_id == clip.id, ShortApproval.action == "approve")
                .order_by(ShortApproval.created_at.desc())
            )
        ).first()
        video_asset = (
            await session.scalars(
                select(ShortClipAsset).where(
                    ShortClipAsset.clip_id == clip.id, ShortClipAsset.kind == "video"
                )
            )
        ).first()
        items.append(
            {
                "source_type": "short",
                "source_project_id": str(project.id),
                "source_clip_id": str(clip.id),
                "content_type": "short",
                "title": clip.title,
                "approved": approval is not None,
                "media_key": video_asset.storage_key if video_asset else "",
                "duration_seconds": clip.duration_seconds,
            }
        )
    return items


async def prepare_package(
    session: AsyncSession,
    *,
    source_type: str,
    source_project_id: uuid.UUID,
    source_clip_id: uuid.UUID | None,
    actor: str,
    settings: Settings,
) -> PublishingPackage:
    """Assemble a distribution package from Phase 7/8 deliverables."""
    del settings
    if source_type == "longform":
        project = await session.get(VideoProject, source_project_id)
        if project is None:
            raise PublishingError(
                "Source documentary not found.", code="source_missing", status_code=404
            )
        job = (
            await session.scalars(
                select(VideoRenderJob)
                .where(
                    VideoRenderJob.video_project_id == project.id,
                    VideoRenderJob.job_type == "final",
                    VideoRenderJob.status == "completed",
                )
                .order_by(VideoRenderJob.created_at.desc())
            )
        ).first()
        media_key = ""
        if job is not None:
            output = (
                await session.scalars(
                    select(VideoRenderOutput).where(
                        VideoRenderOutput.render_job_id == job.id,
                        VideoRenderOutput.output_kind == "master",
                    )
                )
            ).first()
            media_key = output.storage_key if output else ""
        # The upload wording made after the final render (titles, description built
        # from the approved script under the craft rules); a picked title wins.
        presentation = dict((project.project_metadata or {}).get("presentation") or {})
        long_words = dict(dict(presentation.get("captions") or {}).get("long") or {})
        chosen = dict(presentation.get("chosen") or {})
        title = str(chosen.get("title") or project.title)
        description = str(long_words.get("description") or "") or (
            "A documentary produced with NEURO Documentary AI. "
            "Sources and rights manifests are recorded with the production package."
        )
        tags = [str(t) for t in long_words.get("tags") or []]
        content_type = "documentary"
        clip_id = None
    else:
        clip = await session.get(ShortClip, source_clip_id) if source_clip_id else None
        if clip is None:
            raise PublishingError("Source clip not found.", code="source_missing", status_code=404)
        approval = (
            await session.scalars(
                select(ShortApproval)
                .where(ShortApproval.clip_id == clip.id, ShortApproval.action == "approve")
                .order_by(ShortApproval.created_at.desc())
            )
        ).first()
        if approval is None:
            raise PublishingError(
                "Short clips require human approval before a publishing package exists.",
                code="clip_not_approved",
                status_code=409,
            )
        video_asset = (
            await session.scalars(
                select(ShortClipAsset).where(
                    ShortClipAsset.clip_id == clip.id, ShortClipAsset.kind == "video"
                )
            )
        ).first()
        media_key = video_asset.storage_key if video_asset else ""
        title = clip.title
        story = await session.get(ShortClipStory, clip.story_id) if clip.story_id else None
        description = title
        tags = []
        if story is not None and story.narration_text:
            from app.video.presentation import caption_options

            words = caption_options(clip.title, str(story.narration_text))
            items = words["shorts"]["items"]
            if items:
                description = str(items[0]["caption"])
            tags = [str(t) for t in words["long"].get("tags") or []]
        content_type = "short"
        clip_id = clip.id

    package = PublishingPackage(
        id=uuid.uuid4(),
        source_type=source_type,
        source_project_id=source_project_id,
        source_clip_id=clip_id,
        content_type=content_type,
        title=title,
        description=description,
        media_storage_key=media_key,
        status=DRAFT,
        created_by=actor,
        disclosures={
            "ai_content_decision": "unresolved",
            "paid_partnership": False,
            "commercial_confirmed": False,
            "made_for_kids": None if content_type == "documentary" else None,
        },
        rights={"status": "pending_review"},
        platform_metadata={},
        metadata_history=[],
    )
    package.platform_metadata = merge_metadata(
        title, description, content_type=content_type, existing=None
    )
    if tags and "youtube" in package.platform_metadata:
        youtube = dict(package.platform_metadata["youtube"])
        youtube["tags"] = list(dict.fromkeys([*tags, "documentary"]))[:15]
        package.platform_metadata = {**package.platform_metadata, "youtube": youtube}
    session.add(package)
    await session.flush()
    session.add(
        PublishingEvent(
            id=uuid.uuid4(),
            event_type="package.prepared",
            actor=actor,
            payload={
                "package_id": str(package.id),
                "source_type": source_type,
                "source_project_id": str(source_project_id),
            },
        )
    )
    return package


# --------------------------------------------------------------------- planning
async def plan_distribution(
    session: AsyncSession,
    *,
    package: PublishingPackage,
    targets: list[dict[str, Any]],
    strategy: str = "single_publication",
    actor: str,
) -> list[Publication]:
    """Create draft publications with explicit planning rationale and guardrails."""
    if strategy not in STRATEGIES:
        raise PublishingError(
            f"Unknown distribution strategy {strategy!r}.",
            code="invalid_strategy",
            status_code=400,
        )
    if package.status == "rejected":
        raise PublishingError(
            "Rejected content can never be scheduled or published.",
            code="content_rejected",
            status_code=409,
        )
    if not targets:
        raise PublishingError("At least one platform target is required.", code="targets_required")

    notes: list[str] = [f"strategy={strategy}"]
    if strategy == "longform_first" and package.source_type != "longform":
        raise PublishingError(
            "longform_first strategy requires a long-form package.",
            code="invalid_strategy",
            status_code=400,
        )
    if strategy == "clip_followup":
        parent = (
            await session.scalars(
                select(Publication).where(
                    Publication.content_type == "documentary",
                    Publication.state.in_(
                        {"PUBLISHED", "SCHEDULED_BY_PLATFORM", "SCHEDULED_IN_NEURO"}
                    ),
                )
            )
        ).first()
        if parent is None:
            raise PublishingError(
                "clip_followup requires the parent documentary to be published or "
                "scheduled first (campaign order guard).",
                code="parent_not_published",
                status_code=409,
            )
        notes.append(f"parent_publication={parent.id}")

    from app.services.publishing.monitoring import assert_no_duplicate

    created: list[Publication] = []
    for target in targets:
        platform = str(target.get("platform") or "")
        account_id = target.get("account_id")
        if platform not in {"youtube", "instagram", "tiktok"} or not account_id:
            raise PublishingError(
                "Each target needs a supported platform and account_id.",
                code="invalid_target",
                status_code=400,
            )
        account = await session.get(PublishingAccount, uuid.UUID(str(account_id)))
        if account is None or account.platform != platform:
            raise PublishingError(
                "Target account not found for the given platform.",
                code="account_not_found",
                status_code=404,
            )
        if account.revocation_state != "active":
            raise PublishingError(
                "Target account is not connected (revoked or disconnected).",
                code="account_unauthorized",
                status_code=409,
            )
        await assert_no_duplicate(
            session,
            package_id=package.id,
            account_id=account.id,
            platform=platform,
        )
        spec_meta = (package.platform_metadata or {}).get(platform) or {}
        publication = Publication(
            id=uuid.uuid4(),
            package_id=package.id,
            account_id=account.id,
            platform=platform,
            content_type=package.content_type,
            state=DRAFT,
            privacy=str(spec_meta.get("privacy") or "private"),
            timezone=str(target.get("timezone") or "Africa/Nairobi"),
            platform_metadata=dict(spec_meta),
            disclosures=disclosure_payload_for(platform, package.disclosures or {}),
            planning_notes=list(notes)
            + [
                f"target={platform}/{account.display_name or account.platform_account_id}",
                "human approval required before execution",
            ],
            approval_required=True,
            idempotency_key=f"{package.id}:{account.id}:{platform}:{uuid.uuid4().hex[:8]}",
            created_by=actor,
            max_attempts=3,
        )
        session.add(publication)
        created.append(publication)
    await session.flush()
    for publication in created:
        session.add(
            PublishingEvent(
                id=uuid.uuid4(),
                event_type="publication.planned",
                publication_id=publication.id,
                account_id=publication.account_id,
                actor=actor,
                payload={"strategy": strategy, "platform": publication.platform},
            )
        )
    return created


# -------------------------------------------------------------- LangGraph nodes
class PublishPipelineState(TypedDict, total=False):
    publication_id: str
    compliance: dict[str, Any]
    metadata: dict[str, Any]
    metadata_issues: list[dict[str, str]]
    gate: dict[str, Any]
    queued: bool
    error: str


class PipelineContext:
    def __init__(self, session: AsyncSession, settings: Settings, actor: str) -> None:
        self.session = session
        self.settings = settings
        self.actor = actor


async def node_compliance(
    state: PublishPipelineState, *, ctx: PipelineContext
) -> PublishPipelineState:
    publication = await _load_publication(ctx.session, state["publication_id"])
    package = await ctx.session.get(PublishingPackage, publication.package_id)
    assert package is not None
    result = await evaluate_package(ctx.session, package, platform=publication.platform)
    publication.compliance_status = result.status
    state["compliance"] = result.as_dict()
    if result.status == "blocked":
        await transition(
            ctx.session,
            publication,
            BLOCKED,
            reason="; ".join(i.message for i in result.blocking)[:400],
            actor=ctx.actor,
        )
    return state


async def node_packaging(
    state: PublishPipelineState, *, ctx: PipelineContext
) -> PublishPipelineState:
    publication = await _load_publication(ctx.session, state["publication_id"])
    if publication.state == BLOCKED:
        state["metadata"] = {}
        state["metadata_issues"] = []
        return state
    package = await ctx.session.get(PublishingPackage, publication.package_id)
    assert package is not None
    from app.services.publishing.packaging import apply_metadata_update

    merged = apply_metadata_update(
        package.platform_metadata or {}, publication.platform, publication.platform_metadata or {}
    )
    publication.platform_metadata = merged.get(publication.platform) or {}
    profile = await _platform_spec(ctx.session, publication.platform)
    issues = validate_metadata(publication.platform, publication.platform_metadata, profile)
    state["metadata"] = dict(publication.platform_metadata)
    state["metadata_issues"] = issues
    if issues:
        await transition(
            ctx.session,
            publication,
            BLOCKED,
            reason="; ".join(i["message"] for i in issues)[:400],
            actor=ctx.actor,
        )
    return state


async def node_approval_gate(
    state: PublishPipelineState, *, ctx: PipelineContext
) -> PublishPipelineState:
    publication = await _load_publication(ctx.session, state["publication_id"])
    if publication.state == BLOCKED:
        state["gate"] = {"passed": False, "reason": "blocked"}
        return state
    package = await ctx.session.get(PublishingPackage, publication.package_id)
    assert package is not None
    package_ok = package.status == "approved"
    pub_ok = (not publication.approval_required) or publication.approved_at is not None
    compliance_ok = publication.compliance_status in {"approved", "approved_with_qualifications"}
    passed = package_ok and pub_ok and compliance_ok
    state["gate"] = {
        "passed": passed,
        "package_status": package.status,
        "publication_approved": pub_ok,
        "compliance": publication.compliance_status,
        "reason": "" if passed else "human approval and compliance are required before queueing",
    }
    if passed:
        if publication.state in {DRAFT, READY_FOR_REVIEW, APPROVED}:
            await transition(
                ctx.session, publication, APPROVED, reason="gate passed", actor=ctx.actor
            )
    elif publication.state == DRAFT:
        await transition(
            ctx.session, publication, READY_FOR_REVIEW, reason="awaiting approval", actor=ctx.actor
        )
    return state


async def node_enqueue(
    state: PublishPipelineState, *, ctx: PipelineContext
) -> PublishPipelineState:
    publication = await _load_publication(ctx.session, state["publication_id"])
    if publication.state != APPROVED:
        state["queued"] = False
        return state
    if publication.scheduled_at is None:
        # Immediate publishing → queue now; scheduled items are moved by the
        # scheduler when their UTC time arrives (SCHEDULED_IN_NEURO).
        publication.available_at = None
        await transition(
            ctx.session,
            publication,
            UPLOAD_QUEUED,
            reason="immediate publishing queued",
            actor=ctx.actor,
        )
        state["queued"] = True
    else:
        state["queued"] = False
    return state


def build_publish_graph(ctx: PipelineContext) -> Any:
    from functools import partial

    from langgraph.graph import START

    graph = StateGraph(PublishPipelineState)
    graph.add_node("compliance", partial(node_compliance, ctx=ctx))
    graph.add_node("packaging", partial(node_packaging, ctx=ctx))
    graph.add_node("approval_gate", partial(node_approval_gate, ctx=ctx))
    graph.add_node("enqueue", partial(node_enqueue, ctx=ctx))
    graph.add_edge(START, "compliance")
    graph.add_edge("compliance", "packaging")
    graph.add_edge("packaging", "approval_gate")

    def route_after_gate(state: PublishPipelineState) -> str:
        if (
            state.get("gate", {}).get("passed")
            and state.get("compliance", {}).get("status") != "blocked"
        ):
            return "enqueue"
        return END

    graph.add_conditional_edges("approval_gate", route_after_gate, {"enqueue": "enqueue", END: END})
    graph.add_edge("enqueue", END)
    return graph.compile()


async def run_publication_pipeline(
    session: AsyncSession, settings: Settings, publication_id: uuid.UUID, *, actor: str
) -> dict[str, Any]:
    """Execute the publication preparation graph (no uploads here)."""
    ctx = PipelineContext(session, settings, actor)
    graph = build_publish_graph(ctx)
    final_state: dict[str, Any] = {}
    async for step in graph.astream({"publication_id": str(publication_id)}):
        for _node, value in step.items():
            final_state.update(value or {})
    await session.commit()
    return final_state


# ------------------------------------------------------------------- helpers
async def _load_publication(session: AsyncSession, publication_id: str) -> Publication:
    publication = await session.get(Publication, uuid.UUID(publication_id))
    if publication is None:
        raise PublishingError("Publication not found.", status_code=404, code="not_found")
    return publication


async def _platform_spec(session: AsyncSession, platform: str) -> dict[str, Any]:
    from app.models.publishing import PublishingPlatformProfile

    profile = await session.get(PublishingPlatformProfile, platform)
    return dict(profile.spec) if profile else {}
