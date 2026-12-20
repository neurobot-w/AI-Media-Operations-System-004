from __future__ import annotations

import uuid
from typing import Literal, cast

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi import status as http_status

from app.api.idempotency import claim_operation
from app.connectors.base import ConnectorError
from app.intelligence.competitors import CompetitorService
from app.intelligence.service import IntelligenceService
from app.schemas.intelligence import (
    CompetitorCreate,
    CompetitorList,
    CompetitorOut,
    CompetitorSuggestionList,
    CompetitorUpdate,
    CompetitorVideosPage,
    ConnectorStatusResponse,
    DiscoveryRunDetail,
    DiscoveryRunList,
    DiscoveryRunOut,
    DiscoveryRunRequest,
    ManualLeadCreate,
    ManualLeadOut,
    NicheConfigurationOut,
    NicheConfigurationUpdate,
    NichePresetList,
    NicheSwitchRequest,
    OpportunityDecision,
    OpportunityDetail,
    OpportunityList,
    ProposalGenerateRequest,
    ProposalList,
    ProposalOut,
    ProposalUpdate,
    ScheduleOut,
    ScheduleUpdate,
    ScoringConfigurationOut,
    ScoringConfigurationUpdate,
    SocialTrendList,
    SourceList,
    SourceOut,
    TaxonomyCategoryIn,
    TaxonomyCategoryList,
    TaxonomyCategoryOut,
    TrendList,
)

router = APIRouter(prefix="/intelligence", tags=["intelligence"])


def _service(request: Request) -> IntelligenceService:
    return cast(IntelligenceService, request.app.state.intelligence_service)


def _not_found(resource: str) -> HTTPException:
    return HTTPException(
        status_code=http_status.HTTP_404_NOT_FOUND,
        detail={"code": "not_found", "message": f"The requested {resource} was not found."},
    )


def _bad_request(message: str, *, code: str = "invalid_request") -> HTTPException:
    return HTTPException(
        status_code=http_status.HTTP_400_BAD_REQUEST,
        detail={"code": code, "message": message},
    )


def _competitors(service: IntelligenceService) -> CompetitorService:
    return service.competitors


@router.get("/status", response_model=ConnectorStatusResponse)
async def connector_status(request: Request) -> ConnectorStatusResponse:
    return await _service(request).connector_status()


@router.get("/usage")
async def usage_summary(
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
) -> dict[str, object]:
    return await _service(request).get_usage_summary(days=days)


@router.get("/taxonomy", response_model=TaxonomyCategoryList)
async def list_taxonomy(request: Request) -> TaxonomyCategoryList:
    return await _service(request).get_categories()


@router.post(
    "/taxonomy", response_model=TaxonomyCategoryOut, status_code=http_status.HTTP_201_CREATED
)
async def create_taxonomy_category(
    payload: TaxonomyCategoryIn,
    request: Request,
) -> TaxonomyCategoryOut:
    claim_operation(request, "intelligence_taxonomy_create")
    try:
        return await _service(request).create_category(payload)
    except ValueError as exc:
        raise _bad_request(str(exc)) from None


@router.put("/taxonomy/{slug}", response_model=TaxonomyCategoryOut)
async def update_taxonomy_category(
    slug: str,
    payload: TaxonomyCategoryIn,
    request: Request,
) -> TaxonomyCategoryOut:
    claim_operation(request, "intelligence_taxonomy_update")
    try:
        result = await _service(request).update_category(slug, payload)
    except ValueError as exc:
        raise _bad_request(str(exc)) from None
    if result is None:
        raise _not_found("taxonomy category")
    return result


@router.delete("/taxonomy/{slug}", status_code=http_status.HTTP_204_NO_CONTENT)
async def delete_taxonomy_category(slug: str, request: Request) -> Response:
    claim_operation(request, "intelligence_taxonomy_delete")
    if not await _service(request).delete_category(slug):
        raise _not_found("taxonomy category")
    return Response(status_code=http_status.HTTP_204_NO_CONTENT)


@router.get("/niche", response_model=NicheConfigurationOut)
async def get_niche_configuration(request: Request) -> NicheConfigurationOut:
    return await _service(request).get_niche_configuration()


@router.get("/niche/presets", response_model=NichePresetList)
async def list_niche_presets(request: Request) -> NichePresetList:
    return await _service(request).list_niche_presets()


@router.post("/niche/switch", response_model=NicheConfigurationOut)
async def switch_niche(payload: NicheSwitchRequest, request: Request) -> NicheConfigurationOut:
    claim_operation(request, "intelligence_niche_switch")
    return await _service(request).switch_niche(payload)


@router.put("/niche", response_model=NicheConfigurationOut)
async def update_niche_configuration(
    payload: NicheConfigurationUpdate,
    request: Request,
) -> NicheConfigurationOut:
    claim_operation(request, "intelligence_niche_update")
    return await _service(request).update_niche_configuration(payload)


@router.get("/scoring", response_model=ScoringConfigurationOut)
async def get_scoring_configuration(request: Request) -> ScoringConfigurationOut:
    return await _service(request).get_scoring_configuration()


@router.put("/scoring", response_model=ScoringConfigurationOut)
async def update_scoring_configuration(
    payload: ScoringConfigurationUpdate,
    request: Request,
) -> ScoringConfigurationOut:
    claim_operation(request, "intelligence_scoring_update")
    return await _service(request).update_scoring_configuration(payload)


@router.get("/sources", response_model=SourceList)
async def list_sources(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    manual_only: bool = False,
    candidate_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
) -> SourceList:
    return await _service(request).list_sources(
        limit=limit,
        offset=offset,
        manual_only=manual_only,
        candidate_id=candidate_id,
        run_id=run_id,
    )


@router.post(
    "/sources/leads", response_model=ManualLeadOut, status_code=http_status.HTTP_201_CREATED
)
async def create_manual_lead(payload: ManualLeadCreate, request: Request) -> ManualLeadOut:
    claim_operation(request, "intelligence_manual_lead")
    try:
        return await _service(request).create_manual_lead(payload)
    except ValueError as exc:
        raise _bad_request(str(exc), code="invalid_source_url") from None


@router.get("/sources/{source_id}", response_model=SourceOut)
async def get_source(source_id: uuid.UUID, request: Request) -> SourceOut:
    source = await _service(request).get_source(source_id)
    if source is None:
        raise _not_found("source")
    return source


@router.get("/competitors", response_model=CompetitorList)
async def list_competitors(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> CompetitorList:
    return await _competitors(_service(request)).list(limit=limit, offset=offset)


@router.get("/competitors/suggestions", response_model=CompetitorSuggestionList)
async def suggest_competitors(request: Request) -> CompetitorSuggestionList:
    return await _competitors(_service(request)).suggest()


@router.post("/competitors", response_model=CompetitorOut, status_code=http_status.HTTP_201_CREATED)
async def create_competitor(payload: CompetitorCreate, request: Request) -> CompetitorOut:
    claim_operation(request, "intelligence_competitor_create")
    try:
        return await _competitors(_service(request)).create(payload)
    except ValueError as exc:
        raise _bad_request(str(exc), code="invalid_competitor") from None
    except ConnectorError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.category, "message": exc.safe_message},
        ) from None


@router.get("/competitors/{competitor_id}", response_model=CompetitorOut)
async def get_competitor(competitor_id: uuid.UUID, request: Request) -> CompetitorOut:
    competitor = await _competitors(_service(request)).get(competitor_id)
    if competitor is None:
        raise _not_found("competitor")
    return competitor


@router.patch("/competitors/{competitor_id}", response_model=CompetitorOut)
async def update_competitor(
    competitor_id: uuid.UUID,
    payload: CompetitorUpdate,
    request: Request,
) -> CompetitorOut:
    claim_operation(request, "intelligence_competitor_update")
    competitor = await _competitors(_service(request)).update(competitor_id, payload)
    if competitor is None:
        raise _not_found("competitor")
    return competitor


@router.delete("/competitors/{competitor_id}", status_code=http_status.HTTP_204_NO_CONTENT)
async def delete_competitor(competitor_id: uuid.UUID, request: Request) -> Response:
    claim_operation(request, "intelligence_competitor_delete")
    if not await _competitors(_service(request)).delete(competitor_id):
        raise _not_found("competitor")
    return Response(status_code=http_status.HTTP_204_NO_CONTENT)


@router.post("/competitors/{competitor_id}/refresh", response_model=CompetitorOut)
async def refresh_competitor(
    competitor_id: uuid.UUID,
    request: Request,
) -> CompetitorOut:
    claim_operation(request, "intelligence_competitor_refresh")
    try:
        competitor = await _competitors(_service(request)).refresh(competitor_id)
    except ConnectorError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": exc.category, "message": exc.safe_message},
        ) from None
    if competitor is None:
        raise _not_found("competitor")
    return competitor


@router.get("/competitors/{competitor_id}/videos", response_model=CompetitorVideosPage)
async def list_competitor_videos(
    competitor_id: uuid.UUID,
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> CompetitorVideosPage:
    result = await _competitors(_service(request)).videos(competitor_id, limit=limit, offset=offset)
    if result is None:
        raise _not_found("competitor")
    return result


@router.get("/competitors/{competitor_id}/analysis")
async def analyze_competitor(competitor_id: uuid.UUID, request: Request) -> dict[str, object]:
    result = await _competitors(_service(request)).analysis(competitor_id)
    if result is None:
        raise _not_found("competitor")
    return result.model_dump(mode="json")


@router.post(
    "/discovery/runs", response_model=DiscoveryRunOut, status_code=http_status.HTTP_202_ACCEPTED
)
async def enqueue_discovery(
    payload: DiscoveryRunRequest,
    request: Request,
    response: Response,
) -> DiscoveryRunOut:
    key = request.headers.get("Idempotency-Key")
    run = await _service(request).enqueue_discovery(
        payload.model_dump(mode="json"),
        idempotency_key=key,
    )
    if run.status != "queued":
        response.status_code = http_status.HTTP_200_OK
    return run


@router.post(
    "/discovery/refresh", response_model=DiscoveryRunOut, status_code=http_status.HTTP_202_ACCEPTED
)
async def refresh_discovery(
    request: Request,
    force: bool = Query(default=True),
) -> DiscoveryRunOut:
    """Search for fresh opportunities in the active niche (reuses an active run)."""
    return await _service(request).refresh_discovery(force=force)


@router.get("/discovery/runs", response_model=DiscoveryRunList)
async def list_discovery_runs(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> DiscoveryRunList:
    return await _service(request).list_runs(limit=limit, offset=offset)


@router.get("/discovery/runs/{run_id}", response_model=DiscoveryRunDetail)
async def get_discovery_run(run_id: uuid.UUID, request: Request) -> DiscoveryRunDetail:
    run, state = await _service(request).get_run(run_id)
    if run is None:
        raise _not_found("discovery run")
    return DiscoveryRunDetail(run=run, state=state or {})


@router.post("/discovery/runs/{run_id}/cancel", response_model=DiscoveryRunOut)
async def cancel_discovery_run(run_id: uuid.UUID, request: Request) -> DiscoveryRunOut:
    claim_operation(request, "intelligence_discovery_cancel")
    service = _service(request)
    if not await service.cancel_run(run_id):
        run, _ = await service.get_run(run_id)
        if run is None:
            raise _not_found("discovery run")
        raise _bad_request(
            "Only queued, retrying, or running discovery runs can be cancelled.",
            code="run_not_cancellable",
        )
    run, _ = await service.get_run(run_id)
    if run is None:
        raise _not_found("discovery run")
    return run


@router.get("/opportunities", response_model=OpportunityList)
async def list_opportunities(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    run_id: uuid.UUID | None = None,
    category_slug: str | None = Query(default=None, max_length=100),
    ranking_eligible_only: bool = False,
    origin: Literal["queued", "discovered"] | None = None,
) -> OpportunityList:
    return await _service(request).list_opportunities(
        limit=limit,
        offset=offset,
        run_id=run_id,
        category_slug=category_slug,
        ranking_eligible_only=ranking_eligible_only,
        origin=origin,
    )


@router.post("/opportunities/{candidate_id}/decision", response_model=ProposalOut)
async def decide_opportunity(
    candidate_id: uuid.UUID, payload: OpportunityDecision, request: Request
) -> ProposalOut:
    """Approve or reject an opportunity from the radar; approval makes it researchable."""
    claim_operation(request, "intelligence_opportunity_decision")
    proposal = await _service(request).decide_opportunity(candidate_id, payload.decision)
    if proposal is None:
        raise _not_found("opportunity")
    return proposal


@router.get("/opportunities/{candidate_id}", response_model=OpportunityDetail)
async def get_opportunity(candidate_id: uuid.UUID, request: Request) -> OpportunityDetail:
    result = await _service(request).get_opportunity(candidate_id)
    if result is None:
        raise _not_found("opportunity")
    return result


@router.get("/opportunities/{candidate_id}/sources", response_model=SourceList)
async def list_opportunity_sources(candidate_id: uuid.UUID, request: Request) -> SourceList:
    result = await _service(request).get_opportunity(candidate_id)
    if result is None:
        raise _not_found("opportunity")
    return SourceList(items=result.sources, count=len(result.sources))


@router.get("/trends/social", response_model=SocialTrendList)
async def social_trends(
    request: Request,
    query: str | None = Query(default=None, max_length=120),
) -> SocialTrendList:
    return await _service(request).social_trending(query=query)


@router.get("/trends", response_model=TrendList)
async def list_trends(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    category_slug: str | None = Query(default=None, max_length=100),
) -> TrendList:
    return await _service(request).list_trends(
        limit=limit,
        offset=offset,
        category_slug=category_slug,
    )


@router.get("/proposals", response_model=ProposalList)
async def list_proposals(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status: str | None = Query(default=None, pattern="^(draft|saved|approved|rejected)$"),
    candidate_id: uuid.UUID | None = None,
) -> ProposalList:
    return await _service(request).list_proposals(
        limit=limit,
        offset=offset,
        status=status,
        candidate_id=candidate_id,
    )


@router.post("/proposals/generate", response_model=ProposalList)
async def generate_proposals(
    payload: ProposalGenerateRequest,
    request: Request,
) -> ProposalList:
    claim_operation(request, "intelligence_proposal_generate")
    return await _service(request).generate_proposals(
        candidate_id=payload.candidate_id,
        limit=payload.limit,
    )


@router.get("/proposals/{proposal_id}", response_model=ProposalOut)
async def get_proposal(proposal_id: uuid.UUID, request: Request) -> ProposalOut:
    proposal = await _service(request).get_proposal(proposal_id)
    if proposal is None:
        raise _not_found("proposal")
    return proposal


@router.patch("/proposals/{proposal_id}", response_model=ProposalOut)
async def update_proposal(
    proposal_id: uuid.UUID,
    payload: ProposalUpdate,
    request: Request,
) -> ProposalOut:
    claim_operation(request, "intelligence_proposal_update")
    proposal = await _service(request).update_proposal(proposal_id, payload)
    if proposal is None:
        raise _not_found("proposal")
    return proposal


@router.get("/schedules", response_model=list[ScheduleOut])
async def list_schedules(request: Request) -> list[ScheduleOut]:
    return await _service(request).get_schedules()


@router.put("/schedules/{schedule_type}", response_model=ScheduleOut)
async def update_schedule(
    schedule_type: str,
    payload: ScheduleUpdate,
    request: Request,
) -> ScheduleOut:
    claim_operation(request, "intelligence_schedule_update")
    try:
        return await _service(request).update_schedule(schedule_type, payload)
    except ValueError as exc:
        raise _bad_request(str(exc), code="invalid_schedule") from None
