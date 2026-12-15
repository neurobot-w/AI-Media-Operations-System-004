from __future__ import annotations

from typing import cast

from fastapi import APIRouter, Request, Response
from fastapi import status as http_status

from app.api.idempotency import claim_operation
from app.orchestration.foundation import FoundationWorkflow
from app.schemas.workflows import FoundationWorkflowRequest, FoundationWorkflowResponse

router = APIRouter(prefix="/orchestration", tags=["orchestration"])


@router.post("/test", response_model=FoundationWorkflowResponse)
async def test_foundation_workflow(
    payload: FoundationWorkflowRequest,
    request: Request,
    response: Response,
) -> FoundationWorkflowResponse:
    claim_operation(request, "foundation_workflow")
    workflow = cast(FoundationWorkflow, request.app.state.foundation_workflow)
    result = await workflow.run(payload.task)
    if result.status == "failed":
        response.status_code = http_status.HTTP_503_SERVICE_UNAVAILABLE
    return result
