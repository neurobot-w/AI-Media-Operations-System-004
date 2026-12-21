from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from app.models import WorkflowRun
from app.schemas.workflows import FoundationWorkflowResponse
from app.services.activity import ActivityService
from app.services.llm.base import LLMMessage, LLMRequest
from app.services.llm.errors import LLMRouterError
from app.services.llm.retry import LLMRouter

logger = logging.getLogger(__name__)


class FoundationState(TypedDict, total=False):
    task: str
    request_id: str
    status: str
    response: str
    provider: str
    model: str
    fallback_used: bool
    error_category: str
    error_message: str


class FoundationWorkflow:
    """A small executable LangGraph proving task -> router -> structured result flow."""

    name = "foundation_test"

    def __init__(self, router: LLMRouter, activity: ActivityService) -> None:
        self.router = router
        self.activity = activity
        graph = StateGraph(FoundationState)
        graph.add_node("invoke_configured_router", self._invoke_router)
        graph.add_edge(START, "invoke_configured_router")
        graph.add_edge("invoke_configured_router", END)
        self._compiled_graph = graph.compile()

    async def _invoke_router(self, state: FoundationState) -> FoundationState:
        request_id = uuid.UUID(state["request_id"])
        request = LLMRequest(
            messages=(LLMMessage(role="user", content=state["task"]),),
            purpose=self.name,
            max_output_tokens=512,
            request_id=request_id,
        )
        try:
            response = await self.router.generate(request)
            return {
                "status": "success",
                "response": response.content,
                "provider": response.provider,
                "model": response.model,
                "fallback_used": response.fallback_used,
            }
        except LLMRouterError as error:
            failed_provider = (
                error.fallback_error.provider
                if error.fallback_error
                else error.primary_error.provider
            )
            provider = self.router.registry.get(failed_provider)
            return {
                "status": "failed",
                "provider": failed_provider,
                "model": provider.model_name if provider else "",
                "fallback_used": error.fallback_attempted,
                "error_category": error.category.value,
                "error_message": error.safe_message,
            }

    async def run(self, task: str) -> FoundationWorkflowResponse:
        workflow_id = uuid.uuid4()
        created_at = datetime.now(UTC)
        started = time.perf_counter()
        try:
            state = await self._compiled_graph.ainvoke(
                {"task": task, "request_id": str(workflow_id)}
            )
        except Exception as exc:
            logger.error(
                "foundation_workflow_execution_failed",
                extra={"component": "langgraph", "exception_type": type(exc).__name__},
            )
            state = {
                "status": "failed",
                "error_category": "workflow_error",
                "error_message": "The workflow could not return a provider response.",
                "fallback_used": False,
            }

        completed_at = datetime.now(UTC)
        duration_ms = (time.perf_counter() - started) * 1000
        status = "success" if state.get("status") == "success" else "failed"
        provider_value = state.get("provider")
        known = {"openai", "ollama", "gemini", "anthropic"}
        provider_name = provider_value if provider_value in known else None
        model_name = state.get("model") or None
        error_category = state.get("error_category")
        run = WorkflowRun(
            id=workflow_id,
            workflow_name=self.name,
            status=status,
            provider_name=provider_name,
            model_name=model_name,
            fallback_used=bool(state.get("fallback_used", False)),
            duration_ms=duration_ms,
            error_category=error_category,
            created_at=created_at,
            completed_at=completed_at,
        )
        persisted = await self.activity.record_workflow(run)
        await self.activity.record_audit_event(
            event_type="workflow.foundation_test",
            outcome=status,
            details={
                "workflow_id": str(workflow_id),
                "provider": provider_name,
                "model": model_name,
                "fallback_used": bool(state.get("fallback_used", False)),
                "error_category": error_category,
            },
        )
        return FoundationWorkflowResponse(
            workflow_id=str(workflow_id),
            workflow_name=self.name,
            status=status,
            provider=provider_name,
            model=model_name,
            fallback_used=bool(state.get("fallback_used", False)),
            duration_ms=duration_ms,
            error_category=error_category,
            error_message=state.get("error_message"),
            response=state.get("response"),
            persistence_status="persisted" if persisted else "unavailable",
            created_at=created_at,
            completed_at=completed_at,
        )
