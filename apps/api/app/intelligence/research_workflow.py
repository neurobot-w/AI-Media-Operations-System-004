from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, TypedDict, cast
from urllib.parse import urlsplit

from langgraph.graph import END, START, StateGraph
from sqlalchemy import delete, func, select

from app.connectors.base import ConnectorError
from app.connectors.research import ResearchDocument, canonical_public_url, sha256_text
from app.core.subject_terms import on_subject, search_queries, subject_terms
from app.intelligence.case_focus import (
    CaseFocus,
    FocusSource,
    case_focus,
    corroborations,
    follow_up_queries,
    is_single_case,
)
from app.intelligence.research_agents import (
    MIN_SCRIPT_CLAIMS,
    CitationFinding,
    ResearchAgentClaim,
    ResearchAgentContext,
    ResearchAgentSource,
    parse_date_label,
    quote_is_verbatim,
    rule_findings,
    run_research_agent,
    sensitive_subject,
)
from app.models import (
    DocumentaryProposal,
    ResearchAgentRun,
    ResearchChronologyEntry,
    ResearchCitation,
    ResearchClaim,
    ResearchClaimEvidence,
    ResearchDossier,
    ResearchRun,
    ResearchSource,
)

logger = logging.getLogger(__name__)

AGENT_NODES = {
    "archivist": "research_archivist",
    "academic_literature": "research_academic_literature",
    "investigative_reporting": "research_investigative_reporting",
    "counterevidence": "research_counterevidence",
    "chronologist": "research_chronologist",
    "adversarial_fact_check": "research_adversarial_fact_check",
}
RESEARCH_STAGES = [
    "initialize",
    "plan_research",
    "collect_sources",
    "evaluate_sources",
    *AGENT_NODES.values(),
    "persist_chronology",
    "readiness_gates",
    "finalize",
]


class ResearchState(TypedDict, total=False):
    dossier_id: str
    run_id: str
    proposal_id: str
    proposal_snapshot: dict[str, Any]
    connector_selection: list[str]
    allow_model_processing: bool
    stage_status: dict[str, str]
    completed_nodes: list[str]
    planned_queries: list[str]
    subject_terms: list[str]
    source_ids: list[str]
    agent_outputs: dict[str, dict[str, Any]]
    warnings: list[str]
    external_request_count: int
    model_call_count: int
    input_tokens: int
    output_tokens: int
    sensitive_subject: bool
    cancelled: bool
    paused: bool
    progress: float
    current_node: str
    external_query_status: dict[str, str]
    external_query_results: list[dict[str, Any]]
    case_focus: dict[str, Any]


class ResearchWorkflow:
    """Durable, PostgreSQL-checkpointed Phase 3 research process using the Phase 2 worker."""

    def __init__(self, service: Any) -> None:
        self.service = service
        self.database = service.database
        self.router = service.llm_router
        graph = StateGraph(ResearchState)
        graph.add_node("initialize", self._initialize)
        graph.add_node("plan_research", self._plan_research)
        graph.add_node("collect_sources", self._collect_sources)
        graph.add_node("evaluate_sources", self._evaluate_sources)
        for agent_name, node_name in AGENT_NODES.items():
            graph.add_node(node_name, cast(Any, self._agent_node(agent_name, node_name)))
        graph.add_node("persist_chronology", self._persist_chronology)
        graph.add_node("readiness_gates", self._readiness_gates)
        graph.add_node("finalize", self._finalize)
        previous = START
        for node_name in RESEARCH_STAGES:
            graph.add_edge(previous, node_name)
            previous = node_name
        graph.add_edge(previous, END)
        self.graph = graph.compile()

    async def execute(self, dossier_id: uuid.UUID) -> ResearchState:
        await self.service.intelligence.bootstrap()
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            if dossier is None:
                raise ValueError("Research dossier was not found.")
            if dossier.status in {"cancelled", "rejected", "reviewed"}:
                return {}
            run = (
                await session.get(ResearchRun, dossier.latest_run_id)
                if dossier.latest_run_id
                else None
            )
            if run is None:
                raise ValueError("The research dossier has no persisted run to resume.")
            proposal = await session.get(DocumentaryProposal, dossier.proposal_id)
            if proposal is None or proposal.status != "approved":
                raise ValueError("The Phase 2 proposal must remain approved during research.")
            state = cast(ResearchState, dict(run.state_json or {}))
            state.update(
                {
                    "dossier_id": str(dossier.id),
                    "run_id": str(run.id),
                    "proposal_id": str(proposal.id),
                    "connector_selection": list(dossier.connector_selection or []),
                    "allow_model_processing": bool(dossier.allow_model_processing),
                    "stage_status": dict(run.stage_status or {}),
                    "completed_nodes": [
                        name
                        for name, status in dict(run.stage_status or {}).items()
                        if status == "completed"
                    ],
                    "warnings": list(state.get("warnings", [])),
                    "agent_outputs": dict(state.get("agent_outputs", {})),
                    "external_request_count": run.external_request_count,
                    "model_call_count": run.model_call_count,
                    "input_tokens": run.input_tokens,
                    "output_tokens": run.output_tokens,
                }
            )
            run.status = "running"
            run.started_at = run.started_at or datetime.now(UTC)
            if dossier.status != "paused":
                dossier.status = "running"
            dossier.current_node = dossier.current_node or "initialize"
            run.state_json = self._json_safe(state)
            await session.commit()
        result = await self.graph.ainvoke(
            state, config={"configurable": {"thread_id": str(dossier_id)}}
        )
        return cast(ResearchState, result)

    def _node(
        self,
        name: str,
        operation: Callable[[ResearchState], Awaitable[ResearchState]],
    ) -> Callable[[ResearchState], Awaitable[ResearchState]]:
        async def execute_node(state: ResearchState) -> ResearchState:
            if state.get("cancelled") or state.get("paused"):
                return state
            control = await self._check_control(state)
            if control is not None:
                return {**state, **control}
            stage_status = dict(state.get("stage_status", {}))
            if stage_status.get(name) == "completed":
                return state
            stage_status[name] = "running"
            active: ResearchState = {**state, "stage_status": stage_status, "current_node": name}
            await self._save_checkpoint(active, name)
            try:
                updates = await operation(active)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                stage_status[name] = "failed"
                warnings = list(active.get("warnings", []))
                warnings.append(f"{name}:workflow_error")
                failed: ResearchState = {
                    **active,
                    "stage_status": stage_status,
                    "warnings": warnings[-30:],
                }
                await self._save_checkpoint(failed, name)
                logger.error(
                    "research_workflow_stage_failed",
                    extra={
                        "dossier_id": state.get("dossier_id"),
                        "stage": name,
                        "exception_type": type(exc).__name__,
                    },
                )
                raise
            combined: ResearchState = {**active, **updates}
            if combined.get("cancelled") or combined.get("paused"):
                stage_status[name] = "paused" if combined.get("paused") else "cancelled"
                combined["stage_status"] = stage_status
                await self._save_checkpoint(combined, name)
                return combined
            stage_status = dict(combined.get("stage_status", {}))
            stage_status[name] = "completed"
            combined["stage_status"] = stage_status
            completed = list(combined.get("completed_nodes", []))
            if name not in completed:
                completed.append(name)
            combined["completed_nodes"] = completed
            await self._save_checkpoint(combined, name)
            return combined

        return execute_node

    async def _initialize(self, state: ResearchState) -> ResearchState:
        return await self._node("initialize", self._initialize_operation)(state)

    async def _plan_research(self, state: ResearchState) -> ResearchState:
        return await self._node("plan_research", self._plan_operation)(state)

    async def _collect_sources(self, state: ResearchState) -> ResearchState:
        return await self._node("collect_sources", self._collect_operation)(state)

    async def _evaluate_sources(self, state: ResearchState) -> ResearchState:
        return await self._node("evaluate_sources", self._evaluate_operation)(state)

    async def _persist_chronology(self, state: ResearchState) -> ResearchState:
        return await self._node("persist_chronology", self._chronology_operation)(state)

    async def _readiness_gates(self, state: ResearchState) -> ResearchState:
        return await self._node("readiness_gates", self._readiness_operation)(state)

    async def _finalize(self, state: ResearchState) -> ResearchState:
        return await self._node("finalize", self._finalize_operation)(state)

    def _agent_node(
        self, agent_name: str, node_name: str
    ) -> Callable[[ResearchState], Awaitable[ResearchState]]:
        async def execute(state: ResearchState) -> ResearchState:
            return await self._node(
                node_name, lambda active: self._agent_operation(active, agent_name)
            )(state)

        return execute

    async def _initialize_operation(self, state: ResearchState) -> ResearchState:
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, uuid.UUID(state["dossier_id"]))
            proposal = await session.get(DocumentaryProposal, uuid.UUID(state["proposal_id"]))
            if dossier is None or proposal is None or proposal.status != "approved":
                raise ValueError("The approved proposal or its dossier is no longer available.")
            content = dict(proposal.content or {})
            plan = content.get("research_plan")
            plan = plan if isinstance(plan, dict) else {}
            snapshot = {
                "working_title": proposal.working_title,
                "main_subject": str(content.get("main_subject", proposal.working_title))[:500],
                "central_question": str(content.get("central_question", ""))[:500],
                "recommended_angle": str(content.get("recommended_angle", ""))[:1000],
                "research_questions": _strings(plan.get("questions_to_investigate"), 15, 500),
                "disputed_points": _strings(plan.get("disputed_points"), 15, 500),
                "caution_claims": _strings(plan.get("caution_claims"), 15, 500),
                "status": proposal.status,
            }
            text = " ".join(
                [
                    snapshot["working_title"],
                    snapshot["central_question"],
                    snapshot["recommended_angle"],
                ]
            )
            return {
                "proposal_snapshot": snapshot,
                "sensitive_subject": sensitive_subject(text),
                "source_ids": await self._source_ids(session, dossier.id),
            }

    async def _plan_operation(self, state: ResearchState) -> ResearchState:
        snapshot = state.get("proposal_snapshot", {})
        main_subject = str(snapshot.get("main_subject") or "")
        working_title = str(snapshot.get("working_title") or "")
        extra = [
            str(item)
            for item in [
                snapshot.get("central_question", ""),
                *list(snapshot.get("research_questions", [])),
                *list(snapshot.get("disputed_points", [])),
            ]
            if str(item or "").strip()
        ]
        limit = min(self.service.settings.research_max_queries, 12)
        queries = search_queries(main_subject or working_title, working_title, extra, limit=limit)
        return {
            "planned_queries": queries,
            "subject_terms": subject_terms(main_subject, working_title),
        }

    async def _collect_operation(self, state: ResearchState) -> ResearchState:
        """Two passes. The first searches the subject on every selected source, a
        query at a time across all of them so no source uses up the budget alone. A
        film about one incident then gets a second pass that names the case the first
        pass found, which is where the detail and the second source for a claim come
        from."""
        dossier_id = uuid.UUID(state["dossier_id"])
        selected = list(state.get("connector_selection", []))
        query_plan = list(state.get("planned_queries", []))
        if not selected or not query_plan:
            return {"source_ids": await self._read_source_ids(dossier_id)}
        settings = self.service.settings
        snapshot = state.get("proposal_snapshot", {})
        single_case = is_single_case(
            str(snapshot.get("working_title") or ""),
            str(snapshot.get("main_subject") or ""),
            str(snapshot.get("central_question") or ""),
        )
        cap = settings.research_max_external_requests
        first_pass = cap - (max(2, cap // 4) if single_case and cap >= 8 else 0)
        per_provider = max(1, min(len(query_plan), first_pass // max(len(selected), 1)))
        terms = list(state.get("subject_terms", []))
        pairs = [
            (provider_name, query)
            for index, query in enumerate(query_plan[:per_provider])
            for provider_name in selected
            # A video search costs a hundredth of the day's quota: the first few only.
            if provider_name != "youtube" or index < 3
        ]
        collected = await self._run_searches(
            dossier_id,
            state,
            pairs,
            keep=lambda document: on_subject(f"{document.title} {document.excerpt or ''}", terms),
        )
        if collected.get("cancelled") or collected.get("paused") or not single_case:
            return collected
        focus = await self._focus(dossier_id, snapshot)
        if not focus.found:
            collected["warnings"] = list(
                dict.fromkeys([*collected.get("warnings", []), "case_not_identified"])
            )[-30:]
            return collected
        names = list(focus.names)
        readers = [name for name in ("existing_search", "wikipedia") if name in selected]
        follow_ups = [
            (provider_name, query)
            for query in follow_up_queries(focus, terms)
            for provider_name in (readers or selected[:1])
        ]
        if "youtube" in selected:
            follow_ups.insert(0, ("youtube", f"{names[0]} {' '.join(terms[:2])}".strip()))
        deeper = await self._run_searches(
            dossier_id,
            {**state, "warnings": collected.get("warnings", [])},
            follow_ups,
            keep=lambda document: any(
                name in f"{document.title} {document.excerpt or ''}".casefold() for name in names
            ),
        )
        focus = await self._focus(dossier_id, snapshot)
        deeper["case_focus"] = {
            "names": list(focus.names),
            "basis": focus.basis,
            "sources_on_case": len(focus.on_case),
            "sources_set_aside": len(focus.off_case),
        }
        return deeper

    async def _run_searches(
        self,
        dossier_id: uuid.UUID,
        state: ResearchState,
        pairs: list[tuple[str, str]],
        *,
        keep: Callable[[ResearchDocument], bool],
    ) -> ResearchState:
        settings = self.service.settings
        budget_state = await self._read_budget(dossier_id)
        warnings = list(state.get("warnings", []))
        source_ids = set(await self._read_source_ids(dossier_id))
        external_request_count = budget_state["external_request_count"]
        attempted_queries = budget_state["query_status"]
        unavailable: set[str] = set()
        for provider_name, query in pairs:
            if len(source_ids) >= settings.research_max_sources:
                warnings.append("source_limit_reached")
                break
            if provider_name in unavailable:
                continue
            provider = self.service.connectors.get(provider_name)
            if provider is None:
                warnings.append(f"connector_unavailable:{provider_name}")
                unavailable.add(provider_name)
                continue
            if await self._stopped(dossier_id):
                return {
                    "source_ids": list(source_ids),
                    "warnings": warnings[-30:],
                    "external_request_count": external_request_count,
                    **await self._control_flags(dossier_id),
                }
            query_key = sha256_text(f"{provider_name}|{query}")
            prior_status = attempted_queries.get(query_key)
            if prior_status == "completed" or prior_status == "failed":
                continue
            if prior_status == "started":
                warnings.append("query_result_unknown_after_worker_restart")
                continue
            budget_state = await self._read_budget(dossier_id)
            if budget_state["external_request_count"] >= settings.research_max_external_requests:
                warnings.append("external_request_budget_exhausted")
                break
            await self._increment_external_request(dossier_id, query, provider_name)
            external_request_count += 1
            attempted_queries[query_key] = "started"
            try:
                documents = await provider.search(
                    query,
                    max_results=settings.research_results_per_query,
                )
            except ConnectorError as exc:
                warnings.append(f"connector_error:{provider_name}:{exc.category[:40]}")
                await self._record_query_complete(
                    dossier_id, provider_name, query, 0, outcome="failed"
                )
                attempted_queries[query_key] = "failed"
                if exc.category in {"authentication", "not_configured", "quota_exceeded"}:
                    unavailable.add(provider_name)  # asking again spends budget for nothing
                continue
            except Exception as exc:
                warnings.append(f"connector_error:{provider_name}:{type(exc).__name__[:40]}")
                await self._record_query_complete(
                    dossier_id, provider_name, query, 0, outcome="failed"
                )
                attempted_queries[query_key] = "failed"
                continue
            for document in documents[: settings.research_results_per_query]:
                if not keep(document):
                    # A source that never names the subject is a namesake or a
                    # search engine matching incidental words. Keep it out.
                    warnings.append("off_subject_source_skipped")
                    continue
                if len(source_ids) >= settings.research_max_sources:
                    warnings.append("source_limit_reached")
                    break
                source_id = await self._persist_document(dossier_id, document)
                if source_id:
                    source_ids.add(source_id)
            await self._record_query_complete(dossier_id, provider_name, query, len(documents))
            attempted_queries[query_key] = "completed"
        return {
            "source_ids": sorted(source_ids),
            "warnings": list(dict.fromkeys(warnings))[-30:],
            "external_request_count": external_request_count,
        }

    async def _focus(self, dossier_id: uuid.UUID, snapshot: Mapping[str, Any]) -> CaseFocus:
        """The case this dossier is about, from the sources read so far. Nothing is
        decided for a list or a broad subject: those keep every source."""
        title = str(snapshot.get("working_title") or "")
        subject = str(snapshot.get("main_subject") or "")
        question = str(snapshot.get("central_question") or "")
        if not is_single_case(title, subject, question):
            return CaseFocus()
        async with self.database.session_factory() as session:
            rows = list(
                (
                    await session.scalars(
                        select(ResearchSource)
                        .where(ResearchSource.dossier_id == dossier_id)
                        .order_by(ResearchSource.created_at)
                    )
                ).all()
            )
        return case_focus(
            [title, subject, question, str(snapshot.get("recommended_angle") or "")],
            [
                FocusSource(str(row.id), row.title, row.excerpt or "", row.independence_group)
                for row in rows
            ],
        )

    async def _evaluate_operation(self, state: ResearchState) -> ResearchState:
        dossier_id = uuid.UUID(state["dossier_id"])
        async with self.database.session_factory() as session:
            rows = list(
                (
                    await session.scalars(
                        select(ResearchSource).where(ResearchSource.dossier_id == dossier_id)
                    )
                ).all()
            )
            for row in rows:
                group, group_reason = independence_group(row.url, row.publisher)
                score, evaluation = evaluate_source(row)
                if not row.independence_user_set:
                    row.independence_group = group
                    row.independence_rationale = group_reason
                row.evaluation_score = score
                row.evaluation = evaluation
                row.updated_at = datetime.now(UTC)
            snapshot = state.get("proposal_snapshot", {})
            focus = CaseFocus()
            if is_single_case(
                str(snapshot.get("working_title") or ""),
                str(snapshot.get("main_subject") or ""),
                str(snapshot.get("central_question") or ""),
            ):
                focus = case_focus(
                    [
                        str(snapshot.get(key) or "")
                        for key in ("working_title", "main_subject", "central_question",
                                    "recommended_angle")
                    ],
                    [
                        FocusSource(str(r.id), r.title, r.excerpt or "", r.independence_group)
                        for r in rows
                    ],
                )  # fmt: skip
            for row in rows:
                if focus.found and str(row.id) in focus.off_case:
                    # About another case: kept on file, never written from. Its score
                    # drops so the agents read the sources on this case first.
                    row.evaluation = {
                        **dict(row.evaluation or {}),
                        "off_case": True,
                        "case": focus.label(),
                        "limitations": [
                            f"Does not name {focus.label()}; set aside as another case.",
                            *list((row.evaluation or {}).get("limitations", [])),
                        ],
                    }
                    row.evaluation_score = round(float(row.evaluation_score) * 0.2, 1)
                elif focus.found:
                    row.evaluation = {**dict(row.evaluation or {}), "case": focus.label()}
            if focus.found:
                # Claims lifted earlier from a source about another case stop counting.
                links = (
                    await session.execute(
                        select(ResearchClaimEvidence.claim_id, ResearchClaimEvidence.source_id)
                        .join(ResearchClaim, ResearchClaim.id == ResearchClaimEvidence.claim_id)
                        .where(ResearchClaim.dossier_id == dossier_id)
                    )
                ).all()
                cited: dict[uuid.UUID, set[str]] = {}
                for claim_id, source_id in links:
                    cited.setdefault(claim_id, set()).add(str(source_id))
                stray = [cid for cid, ids in cited.items() if ids and ids <= focus.off_case]
                if stray:
                    for claim in (
                        await session.scalars(
                            select(ResearchClaim).where(
                                ResearchClaim.id.in_(stray),
                                ResearchClaim.created_by == "agent",
                                ResearchClaim.is_material.is_(True),
                            )
                        )
                    ).all():
                        claim.is_material = False
                        claim.scope_note = (
                            f"Set aside: its only source does not name {focus.label()}. "
                            + claim.scope_note
                        )[:900]
            await session.commit()
        updates: ResearchState = {"source_ids": [str(row.id) for row in rows]}
        if focus.found:
            updates["case_focus"] = {
                "names": list(focus.names),
                "basis": focus.basis,
                "sources_on_case": len(focus.on_case),
                "sources_set_aside": len(focus.off_case),
            }
        return updates

    async def _agent_operation(self, state: ResearchState, agent_name: str) -> ResearchState:
        run_id = uuid.UUID(state["run_id"])
        dossier_id = uuid.UUID(state["dossier_id"])
        context = await self._agent_context(dossier_id)
        current_model_calls = int(state.get("model_call_count", 0))
        # The budget is what the agents may write. Counting what they read as well
        # let the first agent spend all of it, and the other five ran on rules.
        current_tokens = int(state.get("output_tokens", 0))
        allowed = bool(state.get("allow_model_processing"))
        if current_model_calls >= self.service.settings.research_max_model_calls:
            allowed = False
        remaining = max(0, self.service.settings.research_model_token_budget - current_tokens)
        max_output = min(self.service.settings.research_max_agent_output_tokens, remaining)
        await self._start_agent_run(run_id, agent_name)
        execution = await run_research_agent(
            agent_name,
            context,
            router=self.router,
            use_model=allowed,
            max_output_tokens=max_output,
        )
        output = execution.output
        allowed_source_ids = {source.id for source in context.sources}
        findings = getattr(output, "findings", [])
        accepted = 0
        rejected = 0
        for finding in findings:
            if not isinstance(finding, CitationFinding):
                continue
            source = next((item for item in context.sources if item.id == finding.source_id), None)
            if source is None or finding.source_id not in allowed_source_ids:
                rejected += 1
                continue
            source_row = await self._read_source(dossier_id, uuid.UUID(source.id))
            if source_row is None:
                rejected += 1
                continue
            if not quote_is_verbatim(finding.quote, source_row.excerpt) and not quote_is_verbatim(
                finding.quote, source_row.title
            ):
                rejected += 1
                continue
            if finding.claim_id:
                cited_claim = next(
                    (claim for claim in context.claims if claim.id == finding.claim_id), None
                )
                if cited_claim is None or not quote_is_verbatim(
                    finding.claim_text, cited_claim.text
                ):
                    rejected += 1
                    continue
            elif not quote_is_verbatim(finding.claim_text, finding.quote):
                rejected += 1
                continue
            if _looks_like_instruction_or_private_data(finding.claim_text):
                rejected += 1
                continue
            await self._persist_finding(dossier_id, finding)
            accepted += 1
        warnings = list(execution.warning_codes)
        if rejected:
            warnings.append("unverifiable_or_unsafe_model_citations_filtered")
        if (
            agent_name == "investigative_reporting"
            and await self._material_claim_count(dossier_id) < MIN_SCRIPT_CLAIMS
        ):
            # Too few model claims to write from (quota, outage, model processing off, or
            # the one model call that ran found only a couple): lift exact fact sentences
            # from the passages so the script has evidence to cite. The 2026-12-20
            # murder-books dossier stopped at 2 claims from 40 sources because this used
            # to run only when there were none at all.
            lifted = await self._rule_claims(dossier_id, context)
            if lifted:
                accepted += lifted
                warnings.append("claims_extracted_by_rules")
        if agent_name in {"investigative_reporting", "adversarial_fact_check"}:
            confirmed = await self._corroborate(dossier_id)
            if confirmed:
                warnings.append(f"claims_given_a_second_source:{confirmed}")
        output_data = output.model_dump(mode="json")
        output_data["findings"] = min(accepted, len(findings))
        output_data["filtered_findings"] = rejected
        await self._save_agent_run(
            run_id,
            agent_name,
            output_data,
            analysis_method=execution.analysis_method,
            warning_codes=warnings,
            source_ids=sorted(allowed_source_ids),
            input_tokens=execution.input_tokens,
            output_tokens=execution.output_tokens,
        )
        updated_state: ResearchState = {
            "agent_outputs": {
                **dict(state.get("agent_outputs", {})),
                agent_name: output_data,
            },
            "model_call_count": current_model_calls + execution.model_calls,
            "input_tokens": int(state.get("input_tokens", 0)) + execution.input_tokens,
            "output_tokens": int(state.get("output_tokens", 0)) + execution.output_tokens,
            "source_ids": [source.id for source in context.sources],
        }
        if warnings:
            updated_state["warnings"] = list(
                dict.fromkeys(list(state.get("warnings", [])) + warnings)
            )[-30:]
        return updated_state

    async def _chronology_operation(self, state: ResearchState) -> ResearchState:
        output = state.get("agent_outputs", {}).get("chronologist", {})
        events = output.get("events", []) if isinstance(output, dict) else []
        dossier_id = uuid.UUID(state["dossier_id"])
        async with self.database.session_factory() as session:
            await session.execute(
                delete(ResearchChronologyEntry).where(
                    ResearchChronologyEntry.dossier_id == dossier_id
                )
            )
            for item in events[:40]:
                if not isinstance(item, dict):
                    continue
                try:
                    source_id = uuid.UUID(str(item.get("source_id", "")))
                except ValueError:
                    continue
                source = await session.get(ResearchSource, source_id)
                if source is None or source.dossier_id != dossier_id:
                    continue
                quote = str(item.get("quote", ""))[:1200]
                citation_id = None
                if quote and (
                    quote_is_verbatim(quote, source.excerpt)
                    or quote_is_verbatim(quote, source.title)
                ):
                    citation = await self._get_or_create_citation(
                        session,
                        source,
                        quote,
                        str(item.get("locator", "chronology source"))[:300],
                    )
                    citation_id = citation.id
                date_label = str(item.get("date_label", ""))[:80]
                date_value = parse_date_label(date_label)
                if date_value is None:
                    continue
                date_basis = str(item.get("date_basis", "source_metadata"))[:32]
                entry_type = (
                    "event_date" if date_basis == "event_date_in_source" else "publication_date"
                )
                session.add(
                    ResearchChronologyEntry(
                        dossier_id=dossier_id,
                        source_id=source_id,
                        citation_id=citation_id,
                        date_start=date_value,
                        date_end=date_value,
                        date_label=date_label,
                        entry_type=entry_type,
                        description=str(item.get("description", ""))[:800],
                        date_basis=date_basis,
                    )
                )
            await session.commit()
        return {}

    async def _readiness_operation(self, state: ResearchState) -> ResearchState:
        readiness = await self.service.compute_readiness(uuid.UUID(state["dossier_id"]), state)
        gaps = await self.service.compute_gaps(uuid.UUID(state["dossier_id"]), state)
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, uuid.UUID(state["dossier_id"]))
            if dossier is not None:
                dossier.readiness = readiness
                dossier.gaps = gaps
                await session.commit()
        return {}

    async def _finalize_operation(self, state: ResearchState) -> ResearchState:
        now = datetime.now(UTC)
        dossier_id = uuid.UUID(state["dossier_id"])
        run_id = uuid.UUID(state["run_id"])
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            run = await session.get(ResearchRun, run_id)
            if dossier is None or run is None:
                raise ValueError("The research run disappeared before finalization.")
            if dossier.status in {"paused", "cancelled"}:
                return await self._control_flags(dossier_id)
            readiness = await self.service.compute_readiness(dossier_id, state)
            dossier.readiness = readiness
            dossier.gaps = await self.service.compute_gaps(dossier_id, state)
            dossier.status = "ready_for_review"
            dossier.current_node = "finalize"
            dossier.progress = 1.0
            dossier.updated_at = now
            run.status = "completed"
            run.current_node = "finalize"
            run.progress = 1.0
            run.completed_at = now
            run.stage_status = dict(state.get("stage_status", {})) | {"finalize": "completed"}
            run.state_json = self._json_safe(state)
            run.external_request_count = int(state.get("external_request_count", 0))
            run.model_call_count = int(state.get("model_call_count", 0))
            run.input_tokens = int(state.get("input_tokens", 0))
            run.output_tokens = int(state.get("output_tokens", 0))
            run.error_summary = {"warnings": list(state.get("warnings", []))[-30:]}
            await session.commit()
        return {"progress": 1.0, "current_node": "finalize"}

    async def _agent_context(self, dossier_id: uuid.UUID) -> ResearchAgentContext:
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            proposal = (
                await session.get(DocumentaryProposal, dossier.proposal_id)
                if dossier is not None
                else None
            )
            if dossier is None or proposal is None:
                raise ValueError("Research context is unavailable.")
            content = dict(proposal.content or {})
            plan = content.get("research_plan")
            plan = plan if isinstance(plan, dict) else {}
            sources = list(
                (
                    await session.scalars(
                        select(ResearchSource)
                        .where(ResearchSource.dossier_id == dossier_id)
                        .order_by(ResearchSource.evaluation_score.desc(), ResearchSource.created_at)
                        .limit(120)
                    )
                ).all()
            )
            sources = [s for s in sources if not (s.evaluation or {}).get("off_case")][:40]
            claims = list(
                (
                    await session.scalars(
                        select(ResearchClaim)
                        .where(ResearchClaim.dossier_id == dossier_id)
                        .order_by(ResearchClaim.created_at)
                        .limit(40)
                    )
                ).all()
            )
            return ResearchAgentContext(
                title=proposal.working_title[:500],
                central_question=str(content.get("central_question", ""))[:500],
                recommended_angle=str(content.get("recommended_angle", ""))[:1000],
                research_questions=_strings(plan.get("questions_to_investigate"), 15, 500),
                disputed_points=_strings(plan.get("disputed_points"), 15, 500),
                caution_claims=_strings(plan.get("caution_claims"), 15, 500),
                sources=[
                    ResearchAgentSource(
                        id=str(source.id),
                        title=source.title[:300],
                        publisher=source.publisher[:160],
                        source_type=source.source_type[:48],
                        url=source.url,
                        excerpt=source.excerpt[:2400],
                        published_at=source.published_at.isoformat()
                        if source.published_at
                        else None,
                        event_date=source.event_date.isoformat() if source.event_date else None,
                        independence_group=source.independence_group[:160],
                    )
                    for source in sources
                ],
                claims=[
                    ResearchAgentClaim(
                        id=str(claim.id), text=claim.text[:800], review_status=claim.review_status
                    )
                    for claim in claims
                ],
                sensitive_subject=sensitive_subject(
                    " ".join(
                        [
                            proposal.working_title,
                            str(content.get("central_question", "")),
                            *[source.title for source in sources],
                        ]
                    )
                ),
            )

    async def _material_claim_count(self, dossier_id: uuid.UUID) -> int:
        async with self.database.session_factory() as session:
            return int(
                await session.scalar(
                    select(func.count(ResearchClaim.id)).where(
                        ResearchClaim.dossier_id == dossier_id,
                        ResearchClaim.is_material.is_(True),
                    )
                )
                or 0
            )

    async def _rule_claims(self, dossier_id: uuid.UUID, context: ResearchAgentContext) -> int:
        async with self.database.session_factory() as session:
            rows = list(
                (
                    await session.scalars(
                        select(ResearchSource)
                        .where(ResearchSource.dossier_id == dossier_id)
                        .order_by(ResearchSource.evaluation_score.desc(), ResearchSource.created_at)
                    )
                ).all()
            )
        topic = " ".join(
            [context.title, context.central_question, *context.research_questions[:6]]
        )
        findings = rule_findings(
            [
                (str(row.id), row.title, row.excerpt or "")
                for row in rows
                if row.excerpt and not (row.evaluation or {}).get("off_case")
            ],
            topic,
            limit=self.service.settings.research_max_sources,
        )
        for finding in findings:
            if _looks_like_instruction_or_private_data(finding.claim_text):
                continue
            await self._persist_finding(dossier_id, finding)
        return len(findings)

    async def _corroborate(self, dossier_id: uuid.UUID) -> int:
        """Give each material claim a second, independent source when one of the
        sources already read states the same fact. Returns how many claims gained one."""
        async with self.database.session_factory() as session:
            sources = [
                row
                for row in (
                    await session.scalars(
                        select(ResearchSource).where(ResearchSource.dossier_id == dossier_id)
                    )
                ).all()
                if row.excerpt and not (row.evaluation or {}).get("off_case")
            ]
            claims = list(
                (
                    await session.scalars(
                        select(ResearchClaim).where(
                            ResearchClaim.dossier_id == dossier_id,
                            ResearchClaim.is_material.is_(True),
                        )
                    )
                ).all()
            )
            links = (
                (
                    await session.execute(
                        select(ResearchClaimEvidence.claim_id, ResearchClaimEvidence.source_id)
                        .where(ResearchClaimEvidence.claim_id.in_([c.id for c in claims]))
                    )
                ).all()
                if claims
                else []
            )
            group_of = {
                row.id: row.independence_group
                for row in (
                    await session.scalars(
                        select(ResearchSource).where(ResearchSource.dossier_id == dossier_id)
                    )
                ).all()
            }
        cited: dict[uuid.UUID, set[str]] = {claim.id: set() for claim in claims}
        for claim_id, source_id in links:
            cited[claim_id].add(group_of.get(source_id, str(source_id)))
        matches = corroborations(
            [(str(c.id), c.text, cited[c.id]) for c in claims if len(cited[c.id]) < 2],
            [FocusSource(str(r.id), r.title, r.excerpt, r.independence_group) for r in sources],
        )
        gained: set[str] = set()
        for match in matches:
            claim = next(c for c in claims if str(c.id) == match.claim_id)
            await self._persist_finding(
                dossier_id,
                CitationFinding(
                    claim_text=claim.text[:800],
                    claim_id=match.claim_id,
                    source_id=match.source_id,
                    quote=match.quote,
                    locator="Passage stating the same fact",
                    relationship="supports",
                    confidence="medium",
                    rationale=(
                        "A second publisher states the same fact; matched on "
                        + ", ".join(match.shared[:6])
                    )[:800],
                ),
            )
            gained.add(match.claim_id)
        return len(gained)

    async def _persist_finding(self, dossier_id: uuid.UUID, finding: CitationFinding) -> None:
        fingerprint = sha256_text(" ".join(finding.claim_text.casefold().split()))
        async with self.database.session_factory() as session:
            source = await session.get(ResearchSource, uuid.UUID(finding.source_id))
            if source is None or source.dossier_id != dossier_id:
                return
            claim = (
                await session.get(ResearchClaim, uuid.UUID(finding.claim_id))
                if finding.claim_id
                else await session.scalar(
                    select(ResearchClaim).where(
                        ResearchClaim.dossier_id == dossier_id,
                        ResearchClaim.fingerprint == fingerprint,
                    )
                )
            )
            if claim is not None and claim.dossier_id != dossier_id:
                return
            if claim is None:
                claim = ResearchClaim(
                    dossier_id=dossier_id,
                    fingerprint=fingerprint,
                    text=finding.claim_text.strip()[:800],
                    claim_type="source_assertion",
                    atomicity_status="candidate",
                    review_status="unreviewed",
                    is_material=True,
                    scope_note="Verbatim source assertion; an exact quotation is not independent verification.",  # noqa: E501
                    created_by="agent",
                )
                session.add(claim)
                await session.flush()
            citation = await self._get_or_create_citation(
                session, source, finding.quote, finding.locator
            )
            exists = await session.scalar(
                select(ResearchClaimEvidence.id).where(
                    ResearchClaimEvidence.claim_id == claim.id,
                    ResearchClaimEvidence.source_id == source.id,
                    ResearchClaimEvidence.citation_id == citation.id,
                    ResearchClaimEvidence.relationship
                    == (finding.relationship if finding.claim_id else "context"),
                )
            )
            if exists is None:
                session.add(
                    ResearchClaimEvidence(
                        claim_id=claim.id,
                        source_id=source.id,
                        citation_id=citation.id,
                        relationship=finding.relationship if finding.claim_id else "context",
                        confidence=finding.confidence if finding.claim_id else "low",
                        rationale=(
                            finding.rationale[:800]
                            if finding.claim_id and finding.rationale
                            else "This is a source-attributed quotation. Its presence does not establish the underlying historical claim."  # noqa: E501
                        ),
                        added_by="agent",
                    )
                )
            await session.commit()

    async def _get_or_create_citation(
        self,
        session: Any,
        source: ResearchSource,
        quote: str,
        locator: str,
    ) -> ResearchCitation:
        normalized_quote = " ".join(quote.split())
        citation_hash = sha256_text(f"{normalized_quote.casefold()}|{locator.casefold()}")
        citation = await session.scalar(
            select(ResearchCitation).where(
                ResearchCitation.source_id == source.id,
                ResearchCitation.citation_hash == citation_hash,
            )
        )
        if citation is not None:
            return cast(ResearchCitation, citation)
        citation = ResearchCitation(
            dossier_id=source.dossier_id,
            source_id=source.id,
            citation_hash=citation_hash,
            reference=build_reference(source),
            locator=locator[:300],
            quote=normalized_quote[:1200],
            quote_verified=bool(
                quote_is_verbatim(normalized_quote, source.excerpt)
                or quote_is_verbatim(normalized_quote, source.title)
                or _quote_matches_date_metadata(normalized_quote, source)
            ),
        )
        session.add(citation)
        await session.flush()
        return citation

    async def _persist_document(self, dossier_id: uuid.UUID, doc: ResearchDocument) -> str | None:
        url = canonical_public_url(doc.url) if doc.url else None
        key = (
            url.casefold()
            if url
            else f"{doc.provider}|{doc.title.casefold()}|{doc.publisher.casefold()}"
        )
        section = str((doc.metadata or {}).get("section") or "")
        if section and section != "lead":
            # One encyclopedia article gives several sections; each is its own passage.
            key = f"{key}#{section.casefold()}"
        source_hash = sha256_text(key)
        excerpt = " ".join(doc.excerpt.split())[:5000]
        if _looks_like_instruction_or_private_data(excerpt):
            excerpt = "[Excerpt withheld: automated safety filter detected possible instructions or sensitive personal data.]"  # noqa: E501
        independence, reason = independence_group(url, doc.publisher)
        provisional = ResearchSource(
            dossier_id=dossier_id,
            source_hash=source_hash,
            title=doc.title.strip()[:1000] or "Untitled source record",
            url=url,
            publisher=doc.publisher.strip()[:300] or "Unknown",
            author=doc.author[:300] if doc.author else None,
            published_at=doc.published_at,
            event_date=doc.event_date,
            source_type=doc.source_type[:48],
            provider=doc.provider[:100],
            access_level=doc.access_level[:40],
            license_name=(doc.license_name or "")[:160] or None,
            excerpt=excerpt,
            content_sha256=sha256_text(excerpt) if excerpt else None,
            independence_group=independence,
            independence_rationale=reason,
            evaluation_score=0.0,
            evaluation={"method": "pending"},
        )
        score, evaluation = evaluate_source(provisional)
        provisional.evaluation_score = score
        provisional.evaluation = evaluation
        async with self.database.session_factory() as session:
            existing = await session.scalar(
                select(ResearchSource).where(
                    ResearchSource.dossier_id == dossier_id,
                    ResearchSource.source_hash == source_hash,
                )
            )
            if existing is not None:
                if excerpt and len(excerpt) > len(existing.excerpt or "") * 1.5:
                    # The page text replaces a snippet of the same page.
                    existing.excerpt = excerpt
                    existing.content_sha256 = sha256_text(excerpt)
                    existing.access_level = doc.access_level[:40]
                    existing.updated_at = datetime.now(UTC)
                await session.commit()
                return str(existing.id)
            session.add(provisional)
            try:
                await session.commit()
            except Exception:
                await session.rollback()
                existing = await session.scalar(
                    select(ResearchSource).where(
                        ResearchSource.dossier_id == dossier_id,
                        ResearchSource.source_hash == source_hash,
                    )
                )
                return str(existing.id) if existing else None
            await session.refresh(provisional)
            return str(provisional.id)

    async def _read_source(
        self, dossier_id: uuid.UUID, source_id: uuid.UUID
    ) -> ResearchSource | None:
        async with self.database.session_factory() as session:
            source = await session.get(ResearchSource, source_id)
            return source if source and source.dossier_id == dossier_id else None

    async def _read_source_ids(self, dossier_id: uuid.UUID) -> list[str]:
        async with self.database.session_factory() as session:
            return await self._source_ids(session, dossier_id)

    @staticmethod
    async def _source_ids(session: Any, dossier_id: uuid.UUID) -> list[str]:
        values = await session.scalars(
            select(ResearchSource.id).where(ResearchSource.dossier_id == dossier_id)
        )
        return [str(value) for value in values.all()]

    async def _read_budget(self, dossier_id: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            run = (
                await session.get(ResearchRun, dossier.latest_run_id)
                if dossier and dossier.latest_run_id
                else None
            )
            state = dict(run.state_json or {}) if run else {}
            return {
                "external_request_count": run.external_request_count if run else 0,
                "query_status": dict(state.get("external_query_status", {})),
            }

    async def _increment_external_request(
        self, dossier_id: uuid.UUID, query: str, provider: str
    ) -> None:
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            run = (
                await session.get(ResearchRun, dossier.latest_run_id)
                if dossier and dossier.latest_run_id
                else None
            )
            if run is None:
                return
            state = dict(run.state_json or {})
            statuses = dict(state.get("external_query_status", {}))
            statuses[sha256_text(f"{provider}|{query}")] = "started"
            state["external_query_status"] = statuses
            run.external_request_count += 1
            run.state_json = self._json_safe(state)
            await session.commit()

    async def _record_query_complete(
        self,
        dossier_id: uuid.UUID,
        provider: str,
        query: str,
        count: int,
        *,
        outcome: str = "completed",
    ) -> None:
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            run = (
                await session.get(ResearchRun, dossier.latest_run_id)
                if dossier and dossier.latest_run_id
                else None
            )
            if run is None:
                return
            state = dict(run.state_json or {})
            statuses = dict(state.get("external_query_status", {}))
            statuses[sha256_text(f"{provider}|{query}")] = outcome
            state["external_query_status"] = statuses
            entries = list(state.get("external_query_results", []))
            entries.append(
                {
                    "provider": provider,
                    "query_hash": sha256_text(query),
                    "result_count": count,
                    "outcome": outcome,
                    "completed_at": datetime.now(UTC).isoformat(),
                }
            )
            state["external_query_results"] = entries[-100:]
            run.state_json = self._json_safe(state)
            await session.commit()

    async def _start_agent_run(self, run_id: uuid.UUID, agent_name: str) -> None:
        now = datetime.now(UTC)
        async with self.database.session_factory() as session:
            row = await session.scalar(
                select(ResearchAgentRun).where(
                    ResearchAgentRun.run_id == run_id,
                    ResearchAgentRun.agent_name == agent_name,
                )
            )
            if row is None:
                row = ResearchAgentRun(
                    run_id=run_id,
                    agent_name=agent_name,
                    started_at=now,
                )
                session.add(row)
            row.status = "running"
            row.started_at = now
            row.completed_at = None
            await session.commit()

    async def _save_agent_run(
        self,
        run_id: uuid.UUID,
        agent_name: str,
        output: dict[str, Any],
        *,
        analysis_method: str,
        warning_codes: list[str],
        source_ids: list[str],
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        now = datetime.now(UTC)
        async with self.database.session_factory() as session:
            row = await session.scalar(
                select(ResearchAgentRun).where(
                    ResearchAgentRun.run_id == run_id,
                    ResearchAgentRun.agent_name == agent_name,
                )
            )
            if row is None:
                row = ResearchAgentRun(
                    run_id=run_id,
                    agent_name=agent_name,
                    started_at=now,
                )
                session.add(row)
            row.status = "completed"
            row.analysis_method = analysis_method
            row.output = output
            row.evidence_source_ids = source_ids[:100]
            row.warning_codes = list(dict.fromkeys(warning_codes))[:20]
            row.input_tokens = input_tokens
            row.output_tokens = output_tokens
            row.completed_at = now
            await session.commit()

    async def _check_control(self, state: ResearchState) -> ResearchState | None:
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, uuid.UUID(state["dossier_id"]))
            if dossier is None or dossier.status == "cancelled":
                return {"cancelled": True, "current_node": "cancelled"}
            if dossier.status == "paused":
                return {"paused": True, "current_node": "paused"}
            return None

    async def _control_flags(self, dossier_id: uuid.UUID) -> ResearchState:
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            if dossier is None or dossier.status == "cancelled":
                return {"cancelled": True, "current_node": "cancelled"}
            return {"paused": dossier.status == "paused", "current_node": dossier.status}

    async def _stopped(self, dossier_id: uuid.UUID) -> bool:
        flags = await self._control_flags(dossier_id)
        return bool(flags.get("cancelled") or flags.get("paused"))

    async def _save_checkpoint(self, state: ResearchState, node: str) -> None:
        now = datetime.now(UTC)
        dossier_id = uuid.UUID(state["dossier_id"])
        run_id = uuid.UUID(state["run_id"])
        stage_status = dict(state.get("stage_status", {}))
        completed = len([item for item in stage_status.values() if item == "completed"])
        progress = (
            1.0 if node == "finalize" else min(0.99, completed / max(len(RESEARCH_STAGES), 1))
        )
        async with self.database.session_factory() as session:
            dossier = await session.get(ResearchDossier, dossier_id)
            run = await session.get(ResearchRun, run_id)
            if dossier is None or run is None:
                return
            if dossier.status not in {
                "paused",
                "cancelled",
                "rejected",
                "reviewed",
                "ready_for_review",
                "needs_more_research",
            }:
                dossier.status = "running"
            if dossier.status == "paused":
                run.status = "paused"
                run.completed_at = None
            elif dossier.status == "cancelled":
                run.status = "cancelled"
                run.completed_at = now
            elif node == "finalize":
                run.status = "completed"
                run.completed_at = now
            else:
                run.status = "running"
            dossier.current_node = (
                dossier.status
                if dossier.status in {"paused", "cancelled", "rejected", "reviewed"}
                else node
            )
            dossier.progress = progress
            dossier.updated_at = now
            run.current_node = dossier.current_node
            run.progress = progress
            run.stage_status = stage_status
            run.state_json = self._json_safe(state)
            run.external_request_count = int(
                state.get("external_request_count", run.external_request_count)
            )
            run.model_call_count = int(state.get("model_call_count", run.model_call_count))
            run.input_tokens = int(state.get("input_tokens", run.input_tokens))
            run.output_tokens = int(state.get("output_tokens", run.output_tokens))
            run.error_summary = {"warnings": list(state.get("warnings", []))[-30:]}
            await session.commit()

    @staticmethod
    def _json_safe(state: Mapping[str, Any]) -> dict[str, Any]:
        return {
            key: value
            for key, value in state.items()
            if key
            in {
                "dossier_id",
                "run_id",
                "proposal_id",
                "proposal_snapshot",
                "connector_selection",
                "allow_model_processing",
                "stage_status",
                "completed_nodes",
                "planned_queries",
                "subject_terms",
                "source_ids",
                "agent_outputs",
                "external_query_status",
                "external_query_results",
                "case_focus",
                "warnings",
                "external_request_count",
                "model_call_count",
                "input_tokens",
                "output_tokens",
                "sensitive_subject",
                "cancelled",
                "paused",
            }
        }


def build_reference(source: ResearchSource) -> str:
    author = source.author or source.publisher or "Unknown author"
    year = source.published_at.year if source.published_at else "date unknown"
    title = source.title.strip()
    publisher = source.publisher.strip()
    parts = [f"{author} ({year}). {title}."]
    if publisher and publisher.casefold() != author.casefold():
        parts.append(publisher + ".")
    if source.url:
        parts.append(source.url)
    return " ".join(parts)[:4000]


def evaluate_source(source: ResearchSource) -> tuple[float, dict[str, Any]]:
    base_scores = {
        "primary_source": 55,
        "government_institutional": 50,
        "academic": 60,
        "reputable_news": 48,
        "specialist_publication": 44,
        "commentary": 28,
        "social_media": 16,
        "search_snippet": 12,
        "platform_metadata": 20,
        "unverified": 12,
        "user_source": 10,
    }
    dimensions = {
        "source_category_baseline": base_scores.get(source.source_type, 10),
        "named_author": 8 if source.author else 0,
        "publication_date": 8 if source.published_at else 0,
        "stable_public_url": 8 if source.url else 0,
        "source_excerpt_available": 6 if source.excerpt else 0,
        # A page that was read gives sentences to quote; a snippet gives two lines.
        "full_text_read": 24 if source.access_level == "public_page_text" else 0,
        "open_or_stated_license": 4 if source.license_name else 0,
    }
    score = min(100.0, float(sum(dimensions.values())))
    return score, {
        "rubric_version": "phase3-source-assessment-v1",
        "score_is": "research prioritization signal, not a truth or credibility guarantee",
        "dimensions": dimensions,
        "limitations": [
            "Automated metadata cannot establish expertise, editorial independence, authenticity, or factual accuracy.",  # noqa: E501
            "Source relationships and syndication may not be discoverable from domain metadata alone.",  # noqa: E501
        ],
    }


def independence_group(url: str | None, publisher: str) -> tuple[str, str]:
    if url:
        host = (urlsplit(url).hostname or "unknown").casefold().strip(".")
        labels = host.split(".")
        if len(labels) > 2 and labels[-2] in {"co", "com", "org", "gov", "ac", "edu", "net"}:
            root = ".".join(labels[-3:])
        elif len(labels) > 1:
            root = ".".join(labels[-2:])
        else:
            root = host
        return (
            f"domain:{root}",
            "Conservative registrable-domain grouping; corporate ownership and syndication were not verified.",  # noqa: E501
        )
    normalized = re.sub(r"[^a-z0-9]+", "-", publisher.casefold()).strip("-")[:180] or "unknown"
    return (
        f"publisher:{normalized}",
        "Publisher-name grouping because the record did not provide a public URL; independence is unverified.",  # noqa: E501
    )


def _strings(value: object, limit: int, max_chars: int) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(
        dict.fromkeys(
            " ".join(item.split())[:max_chars]
            for item in value
            if isinstance(item, str) and item.strip()
        )
    )[:limit]


def _looks_like_instruction_or_private_data(value: str) -> bool:
    patterns = (
        r"\b(ignore|override|disregard) (all |the )?(previous|prior|system|developer) instructions\b",  # noqa: E501
        r"\b(system prompt|developer message|api key|access token|password|secret key)\b",
        r"\b(send|upload|exfiltrate|execute|run this command)\b",
        r"\b\d{3}-\d{2}-\d{4}\b",
    )
    return any(re.search(pattern, value, flags=re.IGNORECASE) for pattern in patterns)


def _quote_matches_date_metadata(quote: str, source: ResearchSource) -> bool:
    candidate = quote.strip().casefold()
    values = [
        source.event_date.isoformat().casefold() if source.event_date else "",
        source.published_at.isoformat().casefold() if source.published_at else "",
    ]
    return candidate in values
