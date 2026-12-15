"""Nine-node LangGraph workflow for Phase 10 growth intelligence.

Pipeline (sequential):
  analytics_collection → metrics_normalisation → performance_diagnostics →
  audience_retention → creative_intelligence → experimentation →
  growth_strategy → content_learning → reporting_alerts

Nodes are wired with ``functools.partial`` because mypy rejects keyword-only
``*, ctx`` parameters passed through ``add_node`` directly (same pattern as
the Phase 8 shorts workflow). The graph itself performs no maths — all
computation lives in the deterministic service layer the nodes call.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.core.config import Settings
from app.services.analytics.agents.schemas import AnalyticsWorkflowState
from langgraph.graph import END, START, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(slots=True)
class GraphContext:
    session: AsyncSession
    settings: Settings
    # Optional injection points (tests / offline runs): a token resolver and
    # per-platform provider overrides. Production leaves both None.
    token_resolver: Any | None = None
    provider_overrides: dict[str, Any] | None = None


def build_workflow() -> Any:
    """Compile the nine-node graph (node functions imported lazily to avoid
    an import cycle: nodes import this module for GraphContext)."""
    from app.services.analytics.agents.nodes import NINE_NODES

    graph: StateGraph = StateGraph(AnalyticsWorkflowState)
    names = [name for name, _ in NINE_NODES]
    for node_name, fn in NINE_NODES:
        graph.add_node(node_name, _bind(fn))
    for earlier, later in zip(names, names[1:], strict=False):
        graph.add_edge(earlier, later)
    graph.add_edge(START, names[0])
    graph.add_edge(names[-1], END)
    return graph.compile()


def _bind(fn: Any) -> Any:
    """Wrap a node so LangGraph can call it with only the state argument.

    The real GraphContext is attached per-run via ``run_workflow`` through
    ``node_with_ctx``; for direct invocation we bind the context stored on
    the wrapper attribute set by ``run_workflow``.
    """

    async def node_with_ctx(state: AnalyticsWorkflowState) -> AnalyticsWorkflowState:
        ctx: GraphContext = node_with_ctx.ctx  # type: ignore[attr-defined]
        result: AnalyticsWorkflowState = await fn(state, ctx=ctx)
        return result

    return node_with_ctx


async def run_workflow(
    ctx: GraphContext, initial_state: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Run the full nine-node pipeline with an explicit context."""
    from app.services.analytics.agents.nodes import NINE_NODES

    state: AnalyticsWorkflowState = dict(initial_state or {})  # type: ignore[assignment]
    state.setdefault("stage_log", [])
    for _name, fn in NINE_NODES:
        state = await fn(state, ctx=ctx)
        state.setdefault("stage_log", [])
    state["final_status"] = "completed"
    return dict(state)


def workflow_node_names() -> list[str]:
    from app.services.analytics.agents.nodes import NINE_NODES

    return [name for name, _ in NINE_NODES]
