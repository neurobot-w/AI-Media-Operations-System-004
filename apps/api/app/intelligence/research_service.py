from __future__ import annotations

import hashlib
import html
import re
import uuid
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.connectors.research import (
    ResearchConnectorRegistry,
    ResearchDocumentFetcher,
    canonical_public_url,
    sha256_text,
)
from app.core.config import Settings
from app.core.subject_terms import subject_share, subject_terms
from app.intelligence.niche_scope import _niche_run_ids, active_niche_slug
from app.intelligence.research_agents import (
    MIN_SCRIPT_CLAIMS,
    quote_is_verbatim,
    sensitive_subject,
)
from app.intelligence.research_workflow import (
    ResearchWorkflow,
    build_reference,
    evaluate_source,
    independence_group,
)
from app.models import (
    DocumentaryProposal,
    IntelligenceJob,
    ResearchAgentRun,
    ResearchChronologyEntry,
    ResearchCitation,
    ResearchClaim,
    ResearchClaimEvidence,
    ResearchDossier,
    ResearchReview,
    ResearchRun,
    ResearchSource,
)
from app.schemas.research import (
    ResearchActionOut,
    ResearchAgentRunOut,
    ResearchChronologyOut,
    ResearchCitationOut,
    ResearchClaimCreate,
    ResearchClaimEvidenceOut,
    ResearchClaimOut,
    ResearchClaimUpdate,
    ResearchConnectorStatusResponse,
    ResearchDossierCreate,
    ResearchDossierDetail,
    ResearchDossierList,
    ResearchDossierOut,
    ResearchExportOut,
    ResearchProposalSummary,
    ResearchReviewOut,
    ResearchReviewRequest,
    ResearchRunOut,
    ResearchSourceIn,
    ResearchSourceOut,
    ResearchSourceUpdate,
)
from app.services.llm.retry import LLMRouter


class ResearchNotFound(Exception):
    pass



class ResearchConflict(Exception):
    pass


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _fingerprint(value: str) -> str:
    normalized = " ".join(value.casefold().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _safe_excerpt(value: str) -> str:
    text = " ".join(value.replace("\x00", " ").split())
    if _looks_like_unsafe_content(text):
        return (
            "[Excerpt withheld by the source-safety filter; inspect the original record manually.]"
        )
    return text[:2500]


def _looks_like_unsafe_content(value: str) -> bool:
    patterns = (
        r"\b(ignore|override|disregard) (all |the )?(previous|prior|system|developer) instructions\b",  # noqa: E501
        r"\b(system prompt|developer message|api key|access token|password|secret key)\b",
        r"\b(send|upload|exfiltrate|execute|run this command)\b",
        r"\b\d{3}-\d{2}-\d{4}\b",
    )
    return any(re.search(pattern, value, flags=re.IGNORECASE) for pattern in patterns)


def _strings(value: object, *, limit: int = 15, max_chars: int = 500) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(
        dict.fromkeys(
            " ".join(item.split())[:max_chars]
            for item in value
            if isinstance(item, str) and item.strip()
        )
    )[:limit]


def _source_out(row: ResearchSource) -> ResearchSourceOut:
    return ResearchSourceOut(
        id=row.id,
        title=row.title,
        url=row.url,
        publisher=row.publisher,
        author=row.author,
        published_at=_aware(row.published_at),
        event_date=_aware(row.event_date),
        source_type=row.source_type,
        provider=row.provider,
        access_level=row.access_level,
        license_name=row.license_name,
        excerpt=row.excerpt[:2500],
        content_sha256=row.content_sha256,
        independence_group=row.independence_group,
        independence_rationale=row.independence_rationale,
        evaluation_score=row.evaluation_score,
        evaluation=dict(row.evaluation or {}),
        retrieved_at=_aware(row.retrieved_at) or datetime.now(UTC),
    )


def _citation_out(row: ResearchCitation) -> ResearchCitationOut:
    return ResearchCitationOut(
        id=row.id,
        source_id=row.source_id,
        reference=row.reference,
        locator=row.locator,
        quote=row.quote,
        quote_verified=row.quote_verified,
    )


def _run_out(row: ResearchRun | None) -> ResearchRunOut | None:
    if row is None:
        return None
    return ResearchRunOut(
        id=row.id,
        status=row.status,
        current_node=row.current_node,
        progress=row.progress,
        stage_status=dict(row.stage_status or {}),
        attempt_count=row.attempt_count,
        external_request_count=row.external_request_count,
        model_call_count=row.model_call_count,
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        error_summary=dict(row.error_summary or {}),
        created_at=_aware(row.created_at) or datetime.now(UTC),
        started_at=_aware(row.started_at),
        completed_at=_aware(row.completed_at),
    )


class ResearchService:
    """Phase 3 dossier, evidence, provenance, durable-job and human-review operations."""

    def __init__(self, intelligence: Any, llm_router: LLMRouter) -> None:
        self.intelligence = intelligence
        self.database = intelligence.database
        self.settings: Settings = intelligence.settings
        self.llm_router = llm_router
        self.connectors = ResearchConnectorRegistry(
            self.settings,
            existing_search=intelligence.connectors.search,
            youtube=getattr(intelligence.connectors, "youtube", None),
            usage_recorder=intelligence.record_usage,
        )
        self.fetcher = ResearchDocumentFetcher(
            timeout_seconds=min(self.settings.research_connector_timeout_seconds, 8.0),
            excerpt_chars=2500,
        )
        self.workflow = ResearchWorkflow(self)

    async def close(self) -> None:
        await self.connectors.close()

    async def connector_status(self) -> ResearchConnectorStatusResponse:
        return ResearchConnectorStatusResponse(
            items=self.connectors.status(),
            limits={
                "max_queries": self.settings.research_max_queries,
                "max_sources": self.settings.research_max_sources,
                "max_external_requests": self.settings.research_max_external_requests,
                "max_model_calls": self.settings.research_max_model_calls,
                "model_output_token_budget": self.settings.research_model_token_budget,
                "max_agent_output_tokens": self.settings.research_max_agent_output_tokens,
            },
            notice=(
                "A dossier reads every configured source and uses the model unless told otherwise. "
                "Provider billing/quota is separate; configured request/token caps apply. "
                "Retrieved text is untrusted, excerpts are bounded, and automated checks do not establish historical truth."  # noqa: E501
            ),
        )

    async def create_dossier(self, payload: ResearchDossierCreate) -> ResearchDossierOut:
        await self.intelligence.bootstrap()
        status_by_name = {item["name"]: item for item in self.connectors.status()}
        for connector_name in payload.connectors or []:
            connector = status_by_name.get(connector_name)
            if connector is None or not connector["configured"]:
                raise ResearchConflict(
                    f"The selected connector '{connector_name}' is not configured; enable it before starting this dossier."  # noqa: E501
                )
        async with self.database.session_factory() as session:
            proposal = await session.get(DocumentaryProposal, payload.proposal_id)
            if proposal is None:
                raise ResearchNotFound("The Phase 2 proposal was not found.")
            if proposal.status != "approved":
                raise ResearchConflict(
                    "Only a human-approved Phase 2 proposal can start Phase 3 research."
                )
            existing = await session.scalar(
                select(ResearchDossier).where(ResearchDossier.proposal_id == proposal.id)
            )
            if existing is not None:
                return await self._dossier_out(existing, session)
            controls = {
                "max_queries": self.settings.research_max_queries,
                "max_sources": self.settings.research_max_sources,
                "max_external_requests": self.settings.research_max_external_requests,
                "max_model_calls": self.settings.research_max_model_calls,
                "model_output_token_budget": self.settings.research_model_token_budget,
                "max_agent_output_tokens": self.settings.research_max_agent_output_tokens,
                "retained_full_document_bodies": False,
                "cost_basis": "provider-specific charges are not estimated; use the provider dashboard",  # noqa: E501
            }
            # Wikipedia is always read: it is free, keyless and gives full sentences that
            # claims can quote, where search engines give only snippets.
            chosen = (
                self.connectors.automatic() if payload.connectors is None else payload.connectors
            )
            connectors = list(dict.fromkeys(["wikipedia", *chosen]))
            dossier = ResearchDossier(
                proposal_id=proposal.id,
                title=proposal.working_title[:500],
                status="queued",
                connector_selection=connectors,
                allow_model_processing=payload.allow_model_processing,
                progress=0.0,
                readiness={},
                gaps=[],
                cost_controls=controls,
            )
            session.add(dossier)
            await session.flush()
            run = ResearchRun(
                dossier_id=dossier.id,
                status="queued",
                stage_status={},
                state_json={
                    "dossier_id": str(dossier.id),
                    "proposal_id": str(proposal.id),
                    "connector_selection": connectors,
                    "allow_model_processing": payload.allow_model_processing,
                    "warnings": [],
                },
            )
            session.add(run)
            await session.flush()
            dossier.latest_run_id = run.id
            session.add(
                IntelligenceJob(
                    job_type="research_dossier",
                    status="queued",
                    research_dossier_id=dossier.id,
                    payload={"dossier_id": str(dossier.id)},
                    max_attempts=self.settings.intelligence_max_attempts,
                    idempotency_key=f"research:{dossier.id}:initial",
                    available_at=datetime.now(UTC),
                )
            )
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                async with self.database.session_factory() as retry_session:
                    existing = await retry_session.scalar(
                        select(ResearchDossier).where(ResearchDossier.proposal_id == proposal.id)
                    )
                    if existing is not None:
                        return await self._dossier_out(existing, retry_session)
                raise ResearchConflict(
                    "The dossier could not be created due to a concurrent request."
                ) from None
            await session.refresh(dossier)
            return await self._dossier_out(dossier, session)

    async def list_dossiers(
        self, *, limit: int = 50, offset: int = 0, status: str | None = None
    ) -> ResearchDossierList:
        await self.intelligence.bootstrap()
        async with self.database.session_factory() as session:
            active = await active_niche_slug(session)
        niche_filter = ResearchDossier.proposal_id.in_(
            select(DocumentaryProposal.id).where(
                DocumentaryProposal.run_id.in_(_niche_run_ids(active))
            )
        )
        statement = select(ResearchDossier).where(niche_filter)
        count_statement = select(func.count()).select_from(ResearchDossier).where(niche_filter)
        if status:
            statement = statement.where(ResearchDossier.status == status)
            count_statement = count_statement.where(ResearchDossier.status == status)
        async with self.database.session_factory() as session:
            count = int(await session.scalar(count_statement) or 0)
            rows = list(
                (
                    await session.scalars(
                        statement.order_by(ResearchDossier.updated_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
            items = [await self._dossier_out(row, session) for row in rows]
        return ResearchDossierList(items=items, count=count, limit=limit, offset=offset)

    async def get_dossier(self, dossier_id: uuid.UUID) -> ResearchDossierDetail:
        await self.intelligence.bootstrap()
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            if dossier is None:
                raise ResearchNotFound("The research dossier was not found.")
            proposal = await session.get(DocumentaryProposal, dossier.proposal_id)
            if proposal is None:
                raise ResearchNotFound("The approved Phase 2 proposal is no longer available.")
            sources = list(
                (
                    await session.scalars(
                        select(ResearchSource)
                        .where(ResearchSource.dossier_id == dossier.id)
                        .order_by(ResearchSource.evaluation_score.desc(), ResearchSource.created_at)
                    )
                ).all()
            )
            citations = list(
                (
                    await session.scalars(
                        select(ResearchCitation)
                        .where(ResearchCitation.dossier_id == dossier.id)
                        .order_by(ResearchCitation.created_at)
                    )
                ).all()
            )
            claims = list(
                (
                    await session.scalars(
                        select(ResearchClaim)
                        .where(ResearchClaim.dossier_id == dossier.id)
                        .order_by(ResearchClaim.created_at)
                    )
                ).all()
            )
            evidence = list(
                (
                    await session.scalars(
                        select(ResearchClaimEvidence)
                        .join(ResearchClaim, ResearchClaim.id == ResearchClaimEvidence.claim_id)
                        .where(ResearchClaim.dossier_id == dossier.id)
                        .order_by(ResearchClaimEvidence.created_at)
                    )
                ).all()
            )
            chronology = list(
                (
                    await session.scalars(
                        select(ResearchChronologyEntry)
                        .where(ResearchChronologyEntry.dossier_id == dossier.id)
                        .order_by(
                            ResearchChronologyEntry.date_start, ResearchChronologyEntry.created_at
                        )
                    )
                ).all()
            )
            run = (
                await session.get(ResearchRun, dossier.latest_run_id)
                if dossier.latest_run_id
                else None
            )
            agents = (
                list(
                    (
                        await session.scalars(
                            select(ResearchAgentRun)
                            .where(ResearchAgentRun.run_id == run.id)
                            .order_by(ResearchAgentRun.agent_name)
                        )
                    ).all()
                )
                if run
                else []
            )
            reviews = list(
                (
                    await session.scalars(
                        select(ResearchReview)
                        .where(ResearchReview.dossier_id == dossier.id)
                        .order_by(ResearchReview.created_at.desc())
                    )
                ).all()
            )
            content = dict(proposal.content or {})
            plan = content.get("research_plan")
            plan = plan if isinstance(plan, dict) else {}
            proposal_summary = ResearchProposalSummary(
                id=proposal.id,
                working_title=proposal.working_title,
                status=proposal.status,
                central_question=_optional_text(content.get("central_question"), 500),
                recommended_angle=_optional_text(content.get("recommended_angle"), 1800),
                research_questions=_strings(plan.get("questions_to_investigate")),
                disputed_points=_strings(plan.get("disputed_points")),
                caution_claims=_strings(plan.get("caution_claims")),
            )
            return ResearchDossierDetail(
                dossier=await self._dossier_out(dossier, session, run=run),
                proposal=proposal_summary,
                sources=[_source_out(row) for row in sources],
                citations=[_citation_out(row) for row in citations],
                claims=[
                    ResearchClaimOut(
                        id=claim.id,
                        text=claim.text,
                        claim_type=claim.claim_type,
                        atomicity_status=claim.atomicity_status,
                        review_status=claim.review_status,
                        is_material=claim.is_material,
                        scope_note=claim.scope_note,
                        review_note=claim.review_note,
                        created_by=claim.created_by,
                        evidence=[
                            ResearchClaimEvidenceOut(
                                id=item.id,
                                source_id=item.source_id,
                                citation_id=item.citation_id,
                                relationship=item.relationship,
                                confidence=item.confidence,
                                rationale=item.rationale,
                                added_by=item.added_by,
                            )
                            for item in evidence
                            if item.claim_id == claim.id
                        ],
                    )
                    for claim in claims
                ],
                chronology=[
                    ResearchChronologyOut(
                        id=item.id,
                        source_id=item.source_id,
                        citation_id=item.citation_id,
                        date_start=_aware(item.date_start),
                        date_end=_aware(item.date_end),
                        date_label=item.date_label,
                        entry_type=item.entry_type,
                        description=item.description,
                        date_basis=item.date_basis,
                    )
                    for item in chronology
                ],
                agents=[
                    ResearchAgentRunOut(
                        id=item.id,
                        agent_name=item.agent_name,
                        status=item.status,
                        analysis_method=item.analysis_method,
                        output=dict(item.output or {}),
                        evidence_source_ids=list(item.evidence_source_ids or []),
                        warning_codes=list(item.warning_codes or []),
                        input_tokens=item.input_tokens,
                        output_tokens=item.output_tokens,
                        started_at=_aware(item.started_at),
                        completed_at=_aware(item.completed_at),
                    )
                    for item in agents
                ],
                reviews=[
                    ResearchReviewOut(
                        id=item.id,
                        outcome=item.outcome,
                        reviewer_label=item.reviewer_label,
                        note=item.note,
                        sensitive_handling_acknowledged=item.sensitive_handling_acknowledged,
                        readiness_snapshot=dict(item.readiness_snapshot or {}),
                        created_at=_aware(item.created_at) or datetime.now(UTC),
                    )
                    for item in reviews
                ],
            )

    async def pause(self, dossier_id: uuid.UUID) -> ResearchActionOut:
        return await self._set_run_control(dossier_id, "paused")

    async def cancel(self, dossier_id: uuid.UUID) -> ResearchActionOut:
        return await self._set_run_control(dossier_id, "cancelled")

    async def _set_run_control(self, dossier_id: uuid.UUID, action: str) -> ResearchActionOut:
        now = datetime.now(UTC)
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id, with_for_update=True)
            if dossier is None:
                raise ResearchNotFound("The research dossier was not found.")
            if dossier.status not in {"queued", "running", "paused", "failed"}:
                raise ResearchConflict(
                    f"A dossier in '{dossier.status}' status cannot be {action}."
                )
            if dossier.status == action:
                return ResearchActionOut(
                    dossier=await self._dossier_out(dossier, session),
                    message=f"Research is already {action}.",
                )
            run = (
                await session.get(ResearchRun, dossier.latest_run_id)
                if dossier.latest_run_id
                else None
            )
            if run is None:
                raise ResearchConflict("The dossier has no active research run.")
            dossier.status = action
            dossier.current_node = action
            dossier.updated_at = now
            if action == "cancelled":
                run.status = "cancelled"
                run.completed_at = now
            else:
                run.status = "paused"
                run.completed_at = None
            run.current_node = action
            if action == "cancelled":
                await self._cancel_unclaimed_jobs(session, dossier.id)
            await session.commit()
            await session.refresh(dossier)
            return ResearchActionOut(
                dossier=await self._dossier_out(dossier, session, run=run),
                message=f"Research {action}; the worker will stop at its next durable checkpoint.",
            )

    async def resume(self, dossier_id: uuid.UUID) -> ResearchActionOut:
        return await self._enqueue_existing(dossier_id, action="resume")

    async def retry(self, dossier_id: uuid.UUID) -> ResearchActionOut:
        return await self._enqueue_existing(dossier_id, action="retry")

    async def deepen(self, dossier_id: uuid.UUID) -> ResearchActionOut:
        """Research a finished dossier again with everything now available: every
        configured source, page text instead of snippets, the model, the second pass
        on the case and the search for a second source. What is already on file stays;
        a page that was only a snippet is replaced by its text."""
        return await self._enqueue_existing(dossier_id, action="deepen")

    async def _enqueue_existing(self, dossier_id: uuid.UUID, *, action: str) -> ResearchActionOut:
        now = datetime.now(UTC)
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id, with_for_update=True)
            if dossier is None:
                raise ResearchNotFound("The research dossier was not found.")
            allowed = {"paused"} if action == "resume" else {"failed"}
            if action == "deepen":
                allowed = {dossier.status} - {
                    "queued", "running", "retrying", "cancelled", "rejected"
                }  # fmt: skip
            if dossier.status not in allowed:
                raise ResearchConflict(
                    f"A dossier in '{dossier.status}' status cannot be {action}d."
                )
            run = (
                await session.get(ResearchRun, dossier.latest_run_id)
                if dossier.latest_run_id
                else None
            )
            if run is None:
                raise ResearchConflict("The dossier has no persisted research run to continue.")
            stage_status = dict(run.stage_status or {})
            if action == "retry":
                for key, value in list(stage_status.items()):
                    if value in {"failed", "paused", "cancelled"}:
                        stage_status.pop(key)
                run.error_summary = {}
                run.completed_at = None
            state = dict(run.state_json or {})
            if action == "deepen":
                stage_status = {}
                run.error_summary = {}
                run.external_request_count = 0
                run.model_call_count = 0
                run.input_tokens = 0
                run.output_tokens = 0
                for key in ("external_query_status", "external_query_results",
                            "agent_outputs", "planned_queries", "case_focus", "warnings"):  # fmt: skip
                    state.pop(key, None)
                dossier.connector_selection = list(
                    dict.fromkeys(
                        ["wikipedia", *self.connectors.automatic(),
                         *list(dossier.connector_selection or [])]
                    )
                )  # fmt: skip
                dossier.allow_model_processing = True
                dossier.review_outcome = None
                dossier.progress = 0.0
            run.stage_status = stage_status
            run.status = "queued"
            state["stage_status"] = stage_status
            state["cancelled"] = False
            state["paused"] = False
            run.state_json = state
            run.current_node = None
            run.completed_at = None
            dossier.status = "queued"
            dossier.current_node = None
            dossier.updated_at = now
            key = f"research:{dossier.id}:{action}:{run.attempt_count + 1}"
            if action == "deepen":
                key = f"research:{dossier.id}:deepen:{int(now.timestamp())}"
            session.add(
                IntelligenceJob(
                    job_type="research_dossier",
                    status="queued",
                    research_dossier_id=dossier.id,
                    payload={"dossier_id": str(dossier.id)},
                    max_attempts=self.settings.intelligence_max_attempts,
                    idempotency_key=key,
                    available_at=now,
                )
            )
            await session.commit()
            return ResearchActionOut(
                dossier=await self._dossier_out(dossier, session, run=run),
                message="Researching again with every source, full page text and the model. "
                "What is on file is kept."
                if action == "deepen"
                else f"Research {action} has been queued from its last durable checkpoint.",
            )

    async def _cancel_unclaimed_jobs(self, session: Any, dossier_id: uuid.UUID) -> None:
        jobs = list(
            (
                await session.scalars(
                    select(IntelligenceJob).where(
                        IntelligenceJob.research_dossier_id == dossier_id,
                        IntelligenceJob.status.in_(["queued", "retrying"]),
                    )
                )
            ).all()
        )
        now = datetime.now(UTC)
        for job in jobs:
            job.status = "cancelled"
            job.completed_at = now
            job.locked_by = None
            job.lease_until = None
            job.updated_at = now

    async def add_source(
        self, dossier_id: uuid.UUID, payload: ResearchSourceIn
    ) -> ResearchSourceOut:
        await self._mutable_dossier(dossier_id)
        url = canonical_public_url(str(payload.url)) if payload.url else None
        excerpt = payload.excerpt
        title = payload.title.strip()
        access_level = "user_provided_excerpt" if excerpt else "public_catalog_metadata"
        locator = "User-provided excerpt"
        if payload.fetch_public_url:
            if not url:
                raise ResearchConflict("Select a public source URL before requesting retrieval.")
            fetched = await self.fetcher.fetch(url)
            title = str(fetched.get("title") or title)[:1000]
            excerpt = str(fetched.get("excerpt", ""))[:5000]
            access_level = str(fetched.get("access_level", "user_requested_public_extract"))[:40]
            locator = str(fetched.get("locator", "Public source excerpt"))[:300]
        excerpt = _safe_excerpt(excerpt)
        source_key = (
            url.casefold()
            if url
            else f"manual|{title.casefold()}|{payload.publisher.casefold()}|{_fingerprint(excerpt)}"
        )
        source_hash = sha256_text(source_key)
        domain_group, domain_reason = independence_group(url, payload.publisher)
        now = datetime.now(UTC)
        async with self.database.session_factory() as session:
            dossier_row = await session.get(ResearchDossier, dossier_id)
            if dossier_row is None:
                raise ResearchNotFound("The research dossier was not found.")
            existing = await session.scalar(
                select(ResearchSource).where(
                    ResearchSource.dossier_id == dossier_id,
                    ResearchSource.source_hash == source_hash,
                )
            )
            if existing is not None:
                return _source_out(existing)
            source = ResearchSource(
                dossier_id=dossier_id,
                source_hash=source_hash,
                title=title[:1000],
                url=url,
                publisher=payload.publisher.strip()[:300] or "User-provided",
                author=payload.author[:300] if payload.author else None,
                published_at=payload.published_at,
                event_date=payload.event_date,
                source_type=payload.source_type,
                provider="user_source",
                access_level=access_level,
                license_name=payload.license_name,
                excerpt=excerpt,
                content_sha256=sha256_text(excerpt) if excerpt else None,
                independence_group=domain_group,
                independence_rationale=domain_reason,
                independence_user_set=False,
                evaluation_score=0.0,
                evaluation={},
                retrieved_at=now,
                created_at=now,
                updated_at=now,
            )
            score, evaluation = evaluate_source(source)
            source.evaluation_score = score
            source.evaluation = evaluation
            session.add(source)
            await session.flush()
            if excerpt and payload.fetch_public_url:
                await self._citation_for_source(
                    session,
                    source,
                    quote=excerpt[: min(400, len(excerpt))],
                    locator=locator,
                )
            self._invalidate_review(dossier_row)
            await session.commit()
            await session.refresh(source)
            return _source_out(source)

    async def update_source_independence(
        self, dossier_id: uuid.UUID, source_id: uuid.UUID, payload: ResearchSourceUpdate
    ) -> ResearchSourceOut:
        await self._mutable_dossier(dossier_id)
        async with self.database.session_factory() as session:
            source = await session.get(ResearchSource, source_id)
            if source is None or source.dossier_id != dossier_id:
                raise ResearchNotFound("The research source was not found in this dossier.")
            source.independence_group = payload.independence_group.strip()[:300]
            source.independence_rationale = payload.independence_rationale.strip()[:600]
            source.independence_user_set = True
            source.updated_at = datetime.now(UTC)
            dossier = await session.get(ResearchDossier, dossier_id)
            if dossier is not None:
                self._invalidate_review(dossier)
            await session.commit()
            await session.refresh(source)
            return _source_out(source)

    async def add_claim(
        self, dossier_id: uuid.UUID, payload: ResearchClaimCreate
    ) -> ResearchClaimOut:
        await self._mutable_dossier(dossier_id)
        now = datetime.now(UTC)
        fingerprint = _fingerprint(payload.text)
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            if dossier is None:
                raise ResearchNotFound("The research dossier was not found.")
            claim = await session.scalar(
                select(ResearchClaim).where(
                    ResearchClaim.dossier_id == dossier_id,
                    ResearchClaim.fingerprint == fingerprint,
                )
            )
            if claim is None:
                claim = ResearchClaim(
                    dossier_id=dossier_id,
                    fingerprint=fingerprint,
                    text=payload.text.strip()[:800],
                    claim_type=payload.claim_type,
                    atomicity_status="candidate",
                    review_status="unreviewed",
                    is_material=payload.is_material,
                    scope_note=payload.scope_note.strip()[:1000],
                    created_by="human_researcher",
                    created_at=now,
                    updated_at=now,
                )
                session.add(claim)
                await session.flush()
            for item in payload.citations:
                source = await session.get(ResearchSource, item.source_id)
                if source is None or source.dossier_id != dossier_id:
                    raise ResearchConflict(
                        "Every claim citation must reference a source in this dossier."
                    )
                if not self._quote_is_citable(item.quote, source):
                    raise ResearchConflict(
                        "A citation quote must match the stored excerpt, source title, or exact date metadata."  # noqa: E501
                    )
                citation = await self._citation_for_source(
                    session, source, quote=item.quote, locator=item.locator
                )
                evidence = await session.scalar(
                    select(ResearchClaimEvidence).where(
                        ResearchClaimEvidence.claim_id == claim.id,
                        ResearchClaimEvidence.source_id == source.id,
                        ResearchClaimEvidence.citation_id == citation.id,
                        ResearchClaimEvidence.relationship == item.relationship,
                    )
                )
                if evidence is None:
                    session.add(
                        ResearchClaimEvidence(
                            claim_id=claim.id,
                            source_id=source.id,
                            citation_id=citation.id,
                            relationship=item.relationship,
                            confidence=item.confidence,
                            rationale=item.rationale.strip()[:800],
                            added_by="human_researcher",
                        )
                    )
            self._invalidate_review(dossier)
            await session.commit()
        detail = await self.get_dossier(dossier_id)
        result = next((item for item in detail.claims if item.id == claim.id), None)
        if result is None:
            raise ResearchConflict("The claim was not available after it was saved.")
        return result

    async def update_claim(
        self,
        dossier_id: uuid.UUID,
        claim_id: uuid.UUID,
        payload: ResearchClaimUpdate,
    ) -> ResearchClaimOut:
        await self._mutable_dossier(dossier_id)
        async with self.database.session_factory() as session:
            claim = await session.get(ResearchClaim, claim_id)
            if claim is None or claim.dossier_id != dossier_id:
                raise ResearchNotFound("The research claim was not found in this dossier.")
            fields = payload.model_fields_set
            for field in (
                "atomicity_status",
                "review_status",
                "is_material",
                "scope_note",
                "review_note",
            ):
                if field in fields:
                    value = getattr(payload, field)
                    setattr(claim, field, value.strip() if isinstance(value, str) else value)
            claim.updated_at = datetime.now(UTC)
            dossier = await session.get(ResearchDossier, dossier_id)
            if dossier is not None:
                self._invalidate_review(dossier)
            await session.commit()
        detail = await self.get_dossier(dossier_id)
        result = next((item for item in detail.claims if item.id == claim_id), None)
        if result is None:
            raise ResearchConflict("The claim was not available after its update.")
        return result

    async def review(
        self, dossier_id: uuid.UUID, payload: ResearchReviewRequest
    ) -> ResearchActionOut:
        now = datetime.now(UTC)
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id, with_for_update=True)
            if dossier is None:
                raise ResearchNotFound("The research dossier was not found.")
            if dossier.status in {"queued", "running"}:
                raise ResearchConflict(
                    "Pause the running research workflow before recording a human review."
                )
            sensitive_ack = (
                dossier.sensitive_handling_acknowledged or payload.sensitive_handling_acknowledged
            )
            readiness = await self.compute_readiness(
                dossier_id,
                sensitive_acknowledged=sensitive_ack,
            )
            claims = int((readiness.get("metrics") or {}).get("material_claims") or 0)
            if payload.outcome == "ready_for_future_development" and claims < MIN_SCRIPT_CLAIMS:
                raise ResearchConflict(
                    f"This dossier has {claims} sourced claim(s); a script needs at least "
                    f"{MIN_SCRIPT_CLAIMS}. Run the research again, add claims by hand, or mark it "
                    "as needing more research."
                )
            off_subject = next(
                (
                    gate for gate in readiness.get("gates", [])
                    if gate.get("key") == "about_the_subject" and gate.get("blocking")
                ),
                None,
            )
            if payload.outcome == "ready_for_future_development" and off_subject:
                raise ResearchConflict(
                    "This dossier is not about the film's subject: "
                    f"{off_subject['reason']} Run the research again with the subject named."
                )
            dossier.sensitive_handling_acknowledged = sensitive_ack
            dossier.readiness = readiness
            dossier.reviewed_at = now
            dossier.review_outcome = payload.outcome
            dossier.review_note = payload.note.strip()[:3000] or None
            dossier.status = (
                "reviewed"
                if payload.outcome == "ready_for_future_development"
                else "rejected"
                if payload.outcome == "rejected"
                else "needs_more_research"
            )
            dossier.updated_at = now
            review = ResearchReview(
                dossier_id=dossier_id,
                outcome=payload.outcome,
                reviewer_label="admin_reviewer",
                note=payload.note.strip()[:3000],
                sensitive_handling_acknowledged=sensitive_ack,
                readiness_snapshot=readiness,
                created_at=now,
            )
            session.add(review)
            await session.commit()
            await session.refresh(dossier)
            return ResearchActionOut(
                dossier=await self._dossier_out(dossier, session),
                message=(
                    "Human review recorded. Phase 3 is complete; no script or media production was started."  # noqa: E501
                    if payload.outcome == "ready_for_future_development"
                    else "Human review recorded. No script or media production was started."
                ),
            )

    async def compute_readiness(
        self,
        dossier_id: uuid.UUID,
        state: dict[str, Any] | None = None,
        *,
        sensitive_acknowledged: bool | None = None,
    ) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            if dossier is None:
                raise ResearchNotFound("The research dossier was not found.")
            proposal = await session.get(DocumentaryProposal, dossier.proposal_id)
            sources = list(
                (
                    await session.scalars(
                        select(ResearchSource).where(ResearchSource.dossier_id == dossier_id)
                    )
                ).all()
            )
            claims = list(
                (
                    await session.scalars(
                        select(ResearchClaim).where(ResearchClaim.dossier_id == dossier_id)
                    )
                ).all()
            )
            links = list(
                (
                    await session.scalars(
                        select(ResearchClaimEvidence)
                        .join(ResearchClaim, ResearchClaim.id == ResearchClaimEvidence.claim_id)
                        .where(ResearchClaim.dossier_id == dossier_id)
                    )
                ).all()
            )
            citations = {
                row.id: row
                for row in (
                    await session.scalars(
                        select(ResearchCitation).where(ResearchCitation.dossier_id == dossier_id)
                    )
                ).all()
            }
            chronology_count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(ResearchChronologyEntry)
                    .where(ResearchChronologyEntry.dossier_id == dossier_id)
                )
                or 0
            )
            run = (
                await session.get(ResearchRun, dossier.latest_run_id)
                if dossier.latest_run_id
                else None
            )
            agent_names = (
                set(
                    (
                        await session.scalars(
                            select(ResearchAgentRun.agent_name).where(
                                ResearchAgentRun.run_id == run.id,
                                ResearchAgentRun.status == "completed",
                            )
                        )
                    ).all()
                )
                if run
                else set()
            )
            proposal_approved = proposal is not None and proposal.status == "approved"
            material_claims = [claim for claim in claims if claim.is_material]
            group_count = len({source.independence_group for source in sources})
            links_by_claim: dict[uuid.UUID, list[ResearchClaimEvidence]] = {}
            for link in links:
                links_by_claim.setdefault(link.claim_id, []).append(link)
            coverage = {
                claim.id: [
                    link
                    for link in links_by_claim.get(claim.id, [])
                    if link.citation_id in citations
                    and citations[link.citation_id].quote_verified
                    and bool(citations[link.citation_id].locator.strip())
                ]
                for claim in material_claims
            }
            every_claim_cited = bool(material_claims) and all(
                coverage[claim.id] for claim in material_claims
            )
            corroboration = {
                claim.id: len(
                    {
                        next(
                            (
                                source.independence_group
                                for source in sources
                                if source.id == link.source_id
                            ),
                            "",
                        )
                        for link in coverage[claim.id]
                    }
                    - {""}
                )
                for claim in material_claims
            }
            every_claim_independent = bool(material_claims) and all(
                corroboration[claim.id] >= 2 for claim in material_claims
            )
            contextual = " ".join(
                [
                    dossier.title,
                    *[source.title for source in sources],
                    *[claim.text for claim in claims],
                ]
            )
            sensitive = sensitive_subject(contextual)
            acknowledged = (
                dossier.sensitive_handling_acknowledged
                if sensitive_acknowledged is None
                else sensitive_acknowledged
            )
            claims_atomic = bool(material_claims) and all(
                claim.atomicity_status == "atomic" for claim in material_claims
            )
            gates = [
                _gate(
                    "approved_phase2_proposal",
                    proposal_approved,
                    proposal_approved,
                    "Phase 3 is linked to a Phase 2 proposal that remains human-approved."
                    if proposal_approved
                    else "The linked Phase 2 proposal is no longer approved.",
                ),
                _gate(
                    "source_coverage",
                    len(sources) >= 3,
                    len(sources) >= 3,
                    f"{len(sources)} source records; at least 3 are required for this workflow gate.",  # noqa: E501
                ),
                _gate(
                    "source_independence",
                    group_count >= 2,
                    group_count >= 2,
                    f"{group_count} domain/publisher groups; domain grouping is heuristic and ownership/syndication is not established.",  # noqa: E501
                ),
                _gate(
                    "atomic_claim_ledger",
                    claims_atomic,
                    claims_atomic,
                    f"{sum(1 for claim in material_claims if claim.atomicity_status == 'atomic')} of {len(material_claims)} material claims have been human-marked atomic; no claim is marked true by automation.",  # noqa: E501
                ),
                _gate(
                    "claim_citation_provenance",
                    every_claim_cited,
                    every_claim_cited,
                    "Every material claim must have at least one exact, stored source quote with a validated locator.",  # noqa: E501
                ),
                _gate(
                    "independent_evidence_mapping",
                    every_claim_independent,
                    every_claim_independent,
                    "Each material claim needs links to at least two distinct domain/publisher groups; this measures coverage, not truth.",  # noqa: E501
                ),
                _gate(
                    "counterevidence_and_adversarial_review",
                    {"counterevidence", "adversarial_fact_check"} <= agent_names,
                    {"counterevidence", "adversarial_fact_check"} <= agent_names,
                    "The counter-evidence and adversarial fact-check stages must both complete; their output is not a truth verdict.",  # noqa: E501
                ),
                _gate(
                    "chronology_coverage",
                    chronology_count >= 2,
                    True,
                    f"{chronology_count} source-dated chronology entries; publication dates are not event dates.",  # noqa: E501
                ),
                _gate(
                    "source_evaluation",
                    bool(sources) and any(source.evaluation_score >= 40 for source in sources),
                    True,
                    "A transparent metadata rubric is shown for source prioritization; it does not rate truth.",  # noqa: E501
                ),
                _gate(
                    "sensitive_topic_handling",
                    not sensitive or acknowledged,
                    not sensitive or acknowledged,
                    "Sensitive-topic human review is acknowledged."
                    if not sensitive or acknowledged
                    else "Sensitive attack/perpetrator safeguards require explicit human review before approval.",  # noqa: E501
                ),
                {
                    "key": "historical_truth",
                    "status": "not_automated",
                    "blocking": False,
                    "reason": "No automated gate can establish historical truth, authenticity, completeness, or scholarly consensus.",  # noqa: E501
                },
            ]
            enough_claims = len(material_claims) >= MIN_SCRIPT_CLAIMS
            subject = dict(proposal.content or {}) if proposal else {}
            terms = subject_terms(
                str(subject.get("main_subject") or ""),
                str(subject.get("working_title") or dossier.title or ""),
            )
            source_share = subject_share(
                [f"{source.title} {source.excerpt or ''}" for source in sources], terms
            )
            claim_share = subject_share([claim.text for claim in material_claims], terms)
            about_subject = bool(sources) and source_share >= 0.5 and claim_share >= 0.25
            gates.insert(
                0,
                {
                    "key": "about_the_subject",
                    "status": "pass" if about_subject else "blocked",
                    "blocking": not about_subject,
                    "reason": (
                        f"{source_share:.0%} of sources and {claim_share:.0%} of claims name "
                        f"the subject ({', '.join(terms[:4]) or 'no subject words'}); at least "
                        "50% of sources and 25% of claims must."
                    ),
                },
            )
            gates.insert(
                0,
                {
                    "key": "evidence_for_a_script",
                    "status": "pass" if enough_claims else "blocked",
                    "blocking": not enough_claims,
                    "reason": (
                        f"{len(material_claims)} sourced claims; a script needs at least "
                        f"{MIN_SCRIPT_CLAIMS} to cite."
                    ),
                },
            )
            blocking_count = (0 if enough_claims else 1) + (0 if about_subject else 1)
            open_gaps = sum(1 for item in gates if item["status"] == "warning")
            return {
                "version": "phase3-readiness-v2-advisory",
                "status": "eligible_for_human_review" if open_gaps == 0 else "advisory_gaps",
                "can_approve": enough_claims and about_subject,
                "open_gap_count": open_gaps,
                "human_review_required": True,
                "blocking_gate_count": blocking_count,
                "gates": gates,
                "metrics": {
                    "sources": len(sources),
                    "independence_groups": group_count,
                    "material_claims": len(material_claims),
                    "atomic_material_claims": sum(
                        1 for claim in material_claims if claim.atomicity_status == "atomic"
                    ),
                    "claims_with_citations": sum(
                        1 for claim in material_claims if coverage[claim.id]
                    ),
                    "claims_with_two_source_groups": sum(
                        1 for claim in material_claims if corroboration.get(claim.id, 0) >= 2
                    ),
                    "chronology_entries": chronology_count,
                    "subject_source_share": round(source_share, 3),
                    "subject_claim_share": round(claim_share, 3),
                    "completed_research_agents": len(agent_names),
                },
                "limitations": [
                    "Readiness is an explainable editorial process gate, not a fact-check certification.",  # noqa: E501
                    "A source citation proves only that the cited record contains the quoted text or metadata.",  # noqa: E501
                ],
            }

    async def compute_gaps(
        self, dossier_id: uuid.UUID, state: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            if dossier is None:
                return []
            proposal = await session.get(DocumentaryProposal, dossier.proposal_id)
            content = dict(proposal.content or {}) if proposal else {}
            plan = content.get("research_plan")
            plan = plan if isinstance(plan, dict) else {}
            questions = _strings(plan.get("questions_to_investigate"), limit=15)
            claims = list(
                (
                    await session.scalars(
                        select(ResearchClaim).where(ResearchClaim.dossier_id == dossier_id)
                    )
                ).all()
            )
            sources = list(
                (
                    await session.scalars(
                        select(ResearchSource).where(ResearchSource.dossier_id == dossier_id)
                    )
                ).all()
            )
            material_claims = [claim for claim in claims if claim.is_material]
            links = list(
                (
                    await session.scalars(
                        select(ResearchClaimEvidence)
                        .join(ResearchClaim, ResearchClaim.id == ResearchClaimEvidence.claim_id)
                        .where(ResearchClaim.dossier_id == dossier_id)
                    )
                ).all()
            )
            links_by_claim: dict[uuid.UUID, list[ResearchClaimEvidence]] = {}
            for link in links:
                links_by_claim.setdefault(link.claim_id, []).append(link)
            gaps: list[dict[str, Any]] = []
            all_claim_text = " ".join(claim.text for claim in claims).casefold()
            for question in questions:
                keywords = [token for token in re.findall(r"[a-z0-9]{4,}", question.casefold())]
                if not keywords or not any(token in all_claim_text for token in keywords):
                    gaps.append(
                        {
                            "category": "research_question",
                            "priority": "high",
                            "text": question,
                            "reason": "No linked claim currently addresses this approved research-plan question.",  # noqa: E501
                        }
                    )
            for claim in material_claims:
                claim_links = links_by_claim.get(claim.id, [])
                if not claim_links:
                    gaps.append(
                        {
                            "category": "claim_citation",
                            "priority": "high",
                            "claim_id": str(claim.id),
                            "text": claim.text[:300],
                            "reason": "No source citation is linked to this material claim.",
                        }
                    )
                elif claim.atomicity_status != "atomic":
                    gaps.append(
                        {
                            "category": "claim_atomicity",
                            "priority": "high",
                            "claim_id": str(claim.id),
                            "text": claim.text[:300],
                            "reason": "A human researcher has not yet marked this claim atomic.",
                        }
                    )
                groups = {
                    source.independence_group
                    for source in sources
                    if any(link.source_id == source.id for link in claim_links)
                }
                if claim_links and len(groups) < 2:
                    gaps.append(
                        {
                            "category": "independence",
                            "priority": "high",
                            "claim_id": str(claim.id),
                            "text": claim.text[:300],
                            "reason": "Only one domain/publisher group is mapped; seek genuinely independent records and check syndication.",  # noqa: E501
                        }
                    )
                if claim.review_status in {"unreviewed", "contested"}:
                    gaps.append(
                        {
                            "category": "human_review",
                            "priority": "medium",
                            "claim_id": str(claim.id),
                            "text": claim.text[:300],
                            "reason": f"Claim review status is {claim.review_status}; an editor must assess scope, attribution and counter-evidence.",  # noqa: E501
                        }
                    )
            if len(sources) < 3:
                gaps.append(
                    {
                        "category": "source_coverage",
                        "priority": "high",
                        "text": "Independent source coverage",
                        "reason": f"Only {len(sources)} source records are collected; at least three are required by the readiness gate.",  # noqa: E501
                    }
                )
            if len({source.independence_group for source in sources}) < 2:
                gaps.append(
                    {
                        "category": "independence",
                        "priority": "high",
                        "text": "Independent source groups",
                        "reason": "The collected records do not yet span two distinct domain/publisher groups.",  # noqa: E501
                    }
                )
            if not material_claims:
                gaps.append(
                    {
                        "category": "claim_ledger",
                        "priority": "high",
                        "text": "Atomic material claims",
                        "reason": "No material claims are in the dossier ledger. Add one claim at a time and cite the exact source passages.",  # noqa: E501
                    }
                )
            if not any(source.event_date or source.published_at for source in sources):
                gaps.append(
                    {
                        "category": "chronology",
                        "priority": "medium",
                        "text": "Source-dated chronology",
                        "reason": "No source date metadata is available. Distinguish publication dates from event dates.",  # noqa: E501
                    }
                )
            if (
                sensitive_subject(
                    " ".join(
                        [
                            dossier.title,
                            *[source.title for source in sources],
                            *[claim.text for claim in claims],
                        ]
                    )
                )
                and not dossier.sensitive_handling_acknowledged
            ):
                gaps.append(
                    {
                        "category": "sensitive_handling",
                        "priority": "high",
                        "text": "Sensitive-topic editorial safeguards",
                        "reason": "Human acknowledgement is required for restrained, victim-centered treatment and to avoid glorification or operational detail.",  # noqa: E501
                    }
                )
            for item in (
                (state or {}).get("warnings", [])
                if isinstance((state or {}).get("warnings", []), list)
                else []
            )[:20]:
                gaps.append(
                    {
                        "category": "workflow_warning",
                        "priority": "medium",
                        "text": str(item)[:200],
                        "reason": "An optional provider or safety check returned a warning; review before drawing conclusions.",  # noqa: E501
                    }
                )
            return gaps[:100]

    async def export_markdown(self, dossier_id: uuid.UUID) -> ResearchExportOut:
        detail = await self.get_dossier(dossier_id)
        out = detail.dossier
        lines = [
            f"# Research dossier: {_md(out.title)}",
            "",
            f"- Status: **{_md(out.status)}**",
            f"- Phase 2 proposal: `{detail.proposal.id}` ({_md(detail.proposal.status)})",
            f"- Created: {_md(out.created_at.isoformat())}",
            f"- Connectors selected: {_md(', '.join(out.connector_selection) or 'none')}",
            "",
            "> **Integrity notice:** This dossier is a traceable evidence work product, not a certification of historical truth. Search results, abstracts, source claims, and automated gates do not prove a conclusion. Human review is required. No script or media production is included.",  # noqa: E501
            "",
            "## Approved research question",
            "",
            _md(detail.proposal.central_question or "Not supplied."),
            "",
            "## Readiness gates",
            "",
        ]
        for gate in out.readiness.get("gates", []):
            if isinstance(gate, dict):
                lines.append(
                    f"- **{_md(str(gate.get('status', 'unknown')))} · {_md(str(gate.get('key', 'gate')))}:** {_md(str(gate.get('reason', '')))}"  # noqa: E501
                )
        lines.extend(["", "## Source register", ""])
        if not detail.sources:
            lines.append("No sources are currently attached.")
        for index, source in enumerate(detail.sources, start=1):
            safe_url = _safe_md_url(source.url)
            link = f" <{safe_url}>" if safe_url else ""
            lines.append(
                f"{index}. {_md(source.publisher)} ({source.published_at.year if source.published_at else 'date unknown'}). **{_md(source.title)}.**{link}"  # noqa: E501
            )
            lines.append(
                f"   - Type/access: {_md(source.source_type)} / {_md(source.access_level)}; evaluation rubric score {source.evaluation_score:.0f}/100 (prioritization only)."  # noqa: E501
            )
            lines.append(
                f"   - Independence group: `{_md(source.independence_group)}` — {_md(source.independence_rationale)}"  # noqa: E501
            )
            if source.excerpt:
                lines.append(f"   - Bounded stored excerpt: “{_md(source.excerpt[:500])}”")
        lines.extend(["", "## Claim ledger", ""])
        if not detail.claims:
            lines.append(
                "No claims are entered. Add atomic claims manually and map exact source quotations."
            )
        for index, claim in enumerate(detail.claims, start=1):
            lines.append(f"### {index}. {_md(claim.text)}")
            lines.append(
                f"- Type/status: {_md(claim.claim_type)} / {_md(claim.review_status)}; atomicity: {_md(claim.atomicity_status)}; material: {claim.is_material}."  # noqa: E501
            )
            lines.append(
                f"- Scope/review note: {_md(claim.scope_note or claim.review_note or 'No note supplied.')}"  # noqa: E501
            )
            for evidence in claim.evidence:
                evidence_citation = next(
                    (item for item in detail.citations if item.id == evidence.citation_id), None
                )
                evidence_source = next(
                    (item for item in detail.sources if item.id == evidence.source_id), None
                )
                if evidence_citation and evidence_source:
                    lines.append(
                        f"- {evidence.relationship.upper()} ({evidence.confidence}); [{_md(evidence_source.title)}]({_safe_md_url(evidence_source.url)}): “{_md(evidence_citation.quote)}” ({_md(evidence_citation.locator or 'no locator')})."  # noqa: E501
                    )
        lines.extend(["", "## Chronology", ""])
        if not detail.chronology:
            lines.append("No source-dated chronology entries are available.")
        for entry in detail.chronology:
            chronology_source = next(
                (item for item in detail.sources if item.id == entry.source_id), None
            )
            label = chronology_source.title if chronology_source else str(entry.source_id)
            lines.append(
                f"- **{_md(entry.date_label)}** — {_md(entry.description)} [{_md(entry.date_basis)}]; source: {_md(label)}."  # noqa: E501
            )
        lines.extend(["", "## Open research gaps", ""])
        if not out.gaps:
            lines.append(
                "No automatically listed process gaps. This does not mean the topic is fully researched."  # noqa: E501
            )
        for gap in out.gaps:
            if isinstance(gap, dict):
                lines.append(
                    f"- **{_md(str(gap.get('priority', 'medium')))} · {_md(str(gap.get('category', 'gap')))}:** {_md(str(gap.get('reason', '')))}"  # noqa: E501
                )
        lines.extend(["", "## Research agents", ""])
        for agent in detail.agents:
            summary = agent.output.get("summary", "No summary recorded.")
            lines.append(
                f"- **{_md(agent.agent_name)}** ({_md(agent.analysis_method)}): {_md(str(summary))}"
            )
        lines.extend(["", "## Human review", ""])
        if not detail.reviews:
            lines.append("Not yet reviewed by a human.")
        for review in detail.reviews:
            lines.append(
                f"- {_md(review.created_at.isoformat())}: **{_md(review.outcome)}** — {_md(review.note or 'No note supplied.')}"  # noqa: E501
            )
        lines.extend(
            [
                "",
                "## Usage and limits",
                "",
                f"- External connector requests: {out.latest_run.external_request_count if out.latest_run else 0} (configured cap {out.cost_controls.get('max_external_requests', 0)}).",  # noqa: E501
                f"- Model calls/tokens: {out.latest_run.model_call_count if out.latest_run else 0} calls; {out.latest_run.input_tokens if out.latest_run else 0} input and {out.latest_run.output_tokens if out.latest_run else 0} output tokens recorded where the provider returned usage.",  # noqa: E501
                "- Provider billing is not estimated by this application. Check each provider's dashboard and terms.",  # noqa: E501
                "",
            ]
        )
        return ResearchExportOut(
            filename=f"research-dossier-{out.id}.md",
            markdown="\n".join(lines),
        )

    async def delete_dossier(self, dossier_id: uuid.UUID) -> None:
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            if dossier is None:
                raise ResearchNotFound("The research dossier was not found.")
            await self._cancel_unclaimed_jobs(session, dossier.id)
            await session.delete(dossier)
            await session.commit()

    async def _mutable_dossier(self, dossier_id: uuid.UUID) -> ResearchDossier:
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            if dossier is None:
                raise ResearchNotFound("The research dossier was not found.")
            if dossier.status in {"queued", "running", "cancelled", "rejected"}:
                raise ResearchConflict(
                    f"Evidence and claim edits are unavailable while the dossier is '{dossier.status}'. Pause or finish the run first."  # noqa: E501
                )
            return cast(ResearchDossier, dossier)

    @staticmethod
    def _invalidate_review(dossier: ResearchDossier) -> None:
        if dossier.status in {"reviewed", "needs_more_research"}:
            dossier.status = "ready_for_review"
        dossier.review_outcome = None
        dossier.review_note = None
        dossier.reviewed_at = None
        dossier.sensitive_handling_acknowledged = False
        dossier.updated_at = datetime.now(UTC)

    async def _citation_for_source(
        self, session: Any, source: ResearchSource, *, quote: str, locator: str
    ) -> ResearchCitation:
        normalized_quote = " ".join(quote.split())[:1200]
        digest = sha256_text(f"{normalized_quote.casefold()}|{locator.casefold()}")
        citation = await session.scalar(
            select(ResearchCitation).where(
                ResearchCitation.source_id == source.id,
                ResearchCitation.citation_hash == digest,
            )
        )
        if citation is not None:
            return cast(ResearchCitation, citation)
        citation = ResearchCitation(
            dossier_id=source.dossier_id,
            source_id=source.id,
            citation_hash=digest,
            reference=build_reference(source),
            locator=locator.strip()[:300],
            quote=normalized_quote,
            quote_verified=self._quote_is_citable(normalized_quote, source),
        )
        session.add(citation)
        await session.flush()
        return citation

    @staticmethod
    def _quote_is_citable(quote: str, source: ResearchSource) -> bool:
        normalized_quote = " ".join(quote.split())
        if quote_is_verbatim(normalized_quote, source.excerpt):
            return True
        if quote_is_verbatim(normalized_quote, source.title):
            return True
        candidates = [
            source.event_date.isoformat() if source.event_date else "",
            source.published_at.isoformat() if source.published_at else "",
        ]
        return normalized_quote.casefold() in {item.casefold() for item in candidates if item}

    async def _dossier_out(
        self,
        row: ResearchDossier,
        session: Any,
        *,
        run: ResearchRun | None = None,
    ) -> ResearchDossierOut:
        if run is None and row.latest_run_id:
            run = await session.get(ResearchRun, row.latest_run_id)
        return ResearchDossierOut(
            id=row.id,
            proposal_id=row.proposal_id,
            title=row.title,
            status=row.status,
            connector_selection=list(row.connector_selection or []),
            allow_model_processing=row.allow_model_processing,
            current_node=row.current_node,
            progress=row.progress,
            readiness=dict(row.readiness or {}),
            gaps=list(row.gaps or []),
            cost_controls=dict(row.cost_controls or {}),
            review_outcome=row.review_outcome,
            review_note=row.review_note,
            reviewed_at=_aware(row.reviewed_at),
            latest_run=_run_out(run),
            created_at=_aware(row.created_at) or datetime.now(UTC),
            updated_at=_aware(row.updated_at) or datetime.now(UTC),
        )


def _gate(key: str, condition: bool, blocking: bool, reason: str) -> dict[str, Any]:
    """Advisory readiness check.

    Gates inform the human reviewer but never block approval: the reviewer
    decides. ``blocking`` is kept in the signature for call-site clarity only.
    """
    del blocking
    return {
        "key": key,
        "status": "pass" if condition else "warning",
        "blocking": False,
        "reason": reason,
    }


def _optional_text(value: object, limit: int) -> str | None:
    return value[:limit] if isinstance(value, str) and value.strip() else None


def _md(value: str) -> str:
    escaped = html.escape(
        value.replace("\x00", "").replace("\r", " ").replace("\n", " "),
        quote=False,
    )
    for character in ("\\", "`", "*", "_", "[", "]", "(", ")", "|"):
        escaped = escaped.replace(character, f"\\{character}")
    return escaped


def _safe_md_url(value: str | None) -> str:
    if not value:
        return ""
    try:
        safe = canonical_public_url(value)
    except ValueError:
        return ""
    return safe.replace(")", "%29").replace("(", "%28").replace(" ", "%20")
