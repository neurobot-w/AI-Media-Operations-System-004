from __future__ import annotations

import uuid
from typing import Any, TypedDict, cast

from langgraph.graph import END, START, StateGraph

from app.visual.service import VisualConflict, VisualProductionService


class VisualPlanState(TypedDict, total=False):
    project_id: str
    scene_ids: list[str]
    planned_asset_ids: list[str]
    completed_count: int
    status: str
    blocked_reason: str


class VisualProductionPlanningWorkflow:
    """Idempotent LangGraph plan stage; persisted asset briefs are the node checkpoints."""

    def __init__(self, service: VisualProductionService) -> None:
        self.service = service
        graph = StateGraph(VisualPlanState)
        graph.add_node("load_approved_context", cast(Any, self._load_approved_context))
        graph.add_node("plan_scene_assets", cast(Any, self._plan_scene_assets))
        graph.add_edge(START, "load_approved_context")
        graph.add_conditional_edges(
            "load_approved_context",
            lambda state: "stop" if state.get("status") == "blocked" else "continue",
            {"continue": "plan_scene_assets", "stop": END},
        )
        graph.add_edge("plan_scene_assets", END)
        self.graph = graph.compile()

    async def execute(self, project_id: uuid.UUID) -> VisualPlanState:
        result = await self.graph.ainvoke(
            {"project_id": str(project_id)},
            config={"configurable": {"thread_id": str(project_id)}},
        )
        return cast(VisualPlanState, result)

    async def _load_approved_context(self, state: VisualPlanState) -> VisualPlanState:
        project_id = uuid.UUID(state["project_id"])
        project = await self.service.get_project(project_id)
        styles = await self.service.get_style(project_id)
        versions = styles.get("versions", [])
        approved_current = any(
            str(item.get("id")) == str(project.active_style_version_id)
            and item.get("status") == "approved"
            for item in versions
        )
        if not approved_current:
            return {
                **state,
                "status": "blocked",
                "blocked_reason": "The active style bible must be approved before scene planning.",
                "completed_count": 0,
            }
        scenes = await self.service.get_scenes(project_id)
        if not scenes.items:
            return {
                **state,
                "status": "blocked",
                "blocked_reason": "The approved Phase 4 script contains no scenes to plan.",
                "completed_count": 0,
            }
        return {
            **state,
            "scene_ids": [str(scene.id) for scene in scenes.items],
            "status": "planning",
            "planned_asset_ids": [],
            "completed_count": 0,
        }

    async def _plan_scene_assets(self, state: VisualPlanState) -> VisualPlanState:
        project_id = uuid.UUID(state["project_id"])
        planned: list[str] = []
        try:
            for scene_id in state.get("scene_ids", []):
                asset = await self.service.plan_scene(project_id, uuid.UUID(scene_id))
                planned.append(str(asset.id))
        except VisualConflict as exc:
            return {
                **state,
                "status": "blocked",
                "blocked_reason": str(exc),
                "planned_asset_ids": planned,
                "completed_count": len(planned),
            }
        return {
            **state,
            "status": "planned",
            "planned_asset_ids": planned,
            "completed_count": len(planned),
        }
