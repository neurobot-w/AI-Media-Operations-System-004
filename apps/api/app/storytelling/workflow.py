from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, TypedDict, cast

from langgraph.graph import END, START, StateGraph

from app.models import ScriptProject, ScriptRun
from app.services.llm.retry import LLMRouter
from app.storytelling import editorial_engine
from app.storytelling.agents import (
    AudienceRetentionEngineeringAgent,
    ChapterDraft,
    DocumentaryScriptwriterAgent,
    EditorialVoiceQualityAgent,
    NarrativeArchitecture,
    NarrativeArchitectureAgent,
    NarrativeResearchBrief,
    ResearchToNarrativeSynthesisAgent,
    RetentionBlueprint,
    SceneAndSequencePlannerAgent,
    ScriptAgentUnavailable,
    ScriptIntegrityAgent,
    _ask,
    minimum_word_total,
    target_word_total,
)

logger = logging.getLogger(__name__)

SCRIPT_STAGES = (
    "load_context",
    "research_to_narrative",
    "narrative_architecture",
    "audience_retention",
    "story_approval_checkpoint",
    "documentary_scriptwriter",
    "scene_sequence_planner",
    "editorial_voice_quality",
    "script_integrity",
    "editorial_approval",
    "persist_version",
)


class ScriptState(TypedDict, total=False):
    project_id: str
    run_id: str
    proposal_id: str
    dossier_id: str
    context: dict[str, Any]
    readiness: dict[str, Any]
    research_brief: dict[str, Any]
    architecture: dict[str, Any]
    retention_blueprint: dict[str, Any]
    chapters: list[dict[str, Any]]
    scene_plan: dict[str, Any]
    editorial_review: dict[str, Any]
    integrity_report: dict[str, Any]
    version_id: str
    revision_version_id: str
    story_approved: bool
    completed_nodes: list[str]
    stage_status: dict[str, str]
    current_node: str
    progress: float
    model_call_count: int
    input_tokens: int
    output_tokens: int
    reserved_output_tokens: int
    warnings: list[str]
    paused: bool
    cancelled: bool
    integrity_blocked: bool
    project_status: str
    error_summary: dict[str, Any]


Operation = Callable[[ScriptState], Awaitable[ScriptState]]


class ScriptDevelopmentWorkflow:
    """LangGraph flow with database stage checkpoints and explicit human approval interrupts."""

    def __init__(self, service: Any, router: LLMRouter) -> None:
        self.service = service
        self.database = service.database
        self.router = router
        self.research_agent = ResearchToNarrativeSynthesisAgent()
        self.architecture_agent = NarrativeArchitectureAgent()
        self.retention_agent = AudienceRetentionEngineeringAgent()
        self.scriptwriter_agent = DocumentaryScriptwriterAgent()
        self.scene_agent = SceneAndSequencePlannerAgent()
        self.editor_agent = EditorialVoiceQualityAgent()
        self.integrity_agent = ScriptIntegrityAgent()
        operations: dict[str, Operation] = {
            "load_context": self._load_context,
            "research_to_narrative": self._research_to_narrative,
            "narrative_architecture": self._narrative_architecture,
            "audience_retention": self._audience_retention,
            "story_approval_checkpoint": self._story_approval_checkpoint,
            "documentary_scriptwriter": self._documentary_scriptwriter,
            "scene_sequence_planner": self._scene_sequence_planner,
            "editorial_voice_quality": self._editorial_voice_quality,
            "script_integrity": self._script_integrity,
            "editorial_approval": self._editorial_approval,
            "persist_version": self._persist_version,
        }
        graph = StateGraph(ScriptState)
        for name, operation in operations.items():
            graph.add_node(name, cast(Any, self._node(name, operation)))
        graph.add_edge(START, "load_context")
        graph.add_conditional_edges(
            "load_context",
            lambda state: "stop" if state.get("integrity_blocked") else "continue",
            {"continue": "research_to_narrative", "stop": END},
        )
        graph.add_edge("research_to_narrative", "narrative_architecture")
        graph.add_edge("narrative_architecture", "audience_retention")
        graph.add_edge("audience_retention", "story_approval_checkpoint")
        graph.add_conditional_edges(
            "story_approval_checkpoint",
            lambda state: "continue" if state.get("story_approved") else "stop",
            {"continue": "documentary_scriptwriter", "stop": END},
        )
        graph.add_edge("documentary_scriptwriter", "scene_sequence_planner")
        graph.add_edge("scene_sequence_planner", "editorial_voice_quality")
        graph.add_edge("editorial_voice_quality", "script_integrity")
        graph.add_edge("script_integrity", "editorial_approval")
        graph.add_edge("editorial_approval", "persist_version")
        graph.add_edge("persist_version", END)
        self.graph = graph.compile()

    async def execute(self, project_id: uuid.UUID) -> ScriptState:
        readiness = await self.service._validate_project_readiness(project_id)
        if readiness.get("status") != "ready_for_script_development":
            await self.service._mark_project_blocked(project_id, readiness)
            return {"project_id": str(project_id), "integrity_blocked": True}
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, project_id)
            if project is None:
                raise ValueError("The script project was not found.")
            if project.status in {"cancelled", "rejected", "approved", "paused"}:
                return {"project_id": str(project_id), "cancelled": project.status == "cancelled"}
            run = (
                await session.get(ScriptRun, project.active_run_id)
                if project.active_run_id
                else None
            )
            if run is None:
                raise ValueError("The script project has no durable workflow run to resume.")
            state = cast(ScriptState, dict(run.state_json or {}))
            state.update(
                {
                    "project_id": str(project.id),
                    "run_id": str(run.id),
                    "proposal_id": str(project.proposal_id),
                    "dossier_id": str(project.research_dossier_id),
                    "stage_status": dict(run.stage_status or {}),
                    "completed_nodes": [
                        name
                        for name, value in dict(run.stage_status or {}).items()
                        if value == "completed"
                    ],
                    "model_call_count": run.model_call_count,
                    "input_tokens": run.input_tokens,
                    "output_tokens": run.output_tokens,
                    "warnings": list(state.get("warnings", [])),
                }
            )
            run.status = "running"
            run.started_at = run.started_at or datetime.now(UTC)
            project.status = "running"
            project.updated_at = datetime.now(UTC)
            run.state_json = self._json_safe(state)
            await session.commit()
        result = await self.graph.ainvoke(
            state,
            config={"configurable": {"thread_id": str(project_id)}},
        )
        return cast(ScriptState, result)

    def _node(
        self, name: str, operation: Operation
    ) -> Callable[[ScriptState], Awaitable[ScriptState]]:
        async def execute_node(state: ScriptState) -> ScriptState:
            if state.get("cancelled") or state.get("paused"):
                return state
            control = await self._control_state(state)
            if control is not None:
                return {**state, **control}
            status = dict(state.get("stage_status", {}))
            if status.get(name) == "completed":
                return state
            status[name] = "running"
            active: ScriptState = {**state, "stage_status": status, "current_node": name}
            await self._save_checkpoint(active, name, "running")
            try:
                updates = await operation(active)
            except Exception as exc:
                latest = await self._load_latest_state(active)
                preserved: ScriptState = {**active, **latest}
                status = dict(preserved.get("stage_status", {}))
                status[name] = "failed"
                errors = dict(preserved.get("error_summary", {}))
                errors[name] = {
                    "category": "script_agent_unavailable"
                    if isinstance(exc, ScriptAgentUnavailable)
                    else "script_workflow_error",
                    "exception_type": type(exc).__name__,
                    "message": str(exc)[:500],
                }
                failed: ScriptState = {
                    **preserved,
                    "stage_status": status,
                    "error_summary": errors,
                    "current_node": name,
                }
                await self._save_checkpoint(failed, name, "running", project_status="failed")
                logger.error(
                    "script_workflow_stage_failed",
                    extra={
                        "project_id": state.get("project_id"),
                        "node": name,
                        "exception_type": type(exc).__name__,
                    },
                )
                raise
            latest = await self._load_latest_state(active)
            combined: ScriptState = {**active, **latest, **updates}
            status = dict(combined.get("stage_status", {}))
            status[name] = "completed"
            combined["stage_status"] = status
            completed = list(combined.get("completed_nodes", []))
            if name not in completed:
                completed.append(name)
            combined["completed_nodes"] = completed
            await self._save_checkpoint(
                combined,
                name,
                "completed" if name == "persist_version" else "running",
                project_status=combined.get("project_status"),
            )
            return combined

        return execute_node

    async def _control_state(self, state: ScriptState) -> ScriptState | None:
        async with self.database.session_factory() as session:
            project = await session.get(ScriptProject, uuid.UUID(state["project_id"]))
            if project is None or project.status == "cancelled":
                return {"cancelled": True, "current_node": "cancelled"}
            if project.status == "paused":
                return {"paused": True, "current_node": "paused"}
        return None

    async def _load_latest_state(self, state: ScriptState) -> ScriptState:
        async with self.database.session_factory() as session:
            run = await session.get(ScriptRun, uuid.UUID(state["run_id"]))
            return cast(ScriptState, dict(run.state_json or {})) if run is not None else {}

    async def _save_checkpoint(
        self,
        state: ScriptState,
        name: str,
        run_status: str,
        *,
        project_status: str | None = None,
    ) -> None:
        now = datetime.now(UTC)
        progress = min(1.0, len(state.get("completed_nodes", [])) / len(SCRIPT_STAGES))
        async with self.database.session_factory() as session:
            run = await session.get(ScriptRun, uuid.UUID(state["run_id"]))
            project = await session.get(ScriptProject, uuid.UUID(state["project_id"]))
            if run is None or project is None:
                return
            if project_status == "awaiting_story_approval":
                run_status = "awaiting_story_approval"
            elif project_status == "blocked_research":
                run_status = "blocked_research"
            run.status = run_status
            run.current_node = name[:80]
            run.progress = progress
            run.stage_status = dict(state.get("stage_status", {}))
            run.state_json = self._json_safe(state)
            run.model_call_count = int(state.get("model_call_count", run.model_call_count))
            run.input_tokens = int(state.get("input_tokens", run.input_tokens))
            run.output_tokens = int(state.get("output_tokens", run.output_tokens))
            if run_status in {"completed", "blocked_research"}:
                run.completed_at = now
            elif run_status in {"awaiting_story_approval", "running"}:
                run.completed_at = None
            project.current_node = name[:80]
            project.progress = progress
            project.updated_at = now
            if project_status:
                project.status = project_status
            elif run_status == "completed" and name == "persist_version":
                project.status = "awaiting_final_approval"
            await session.commit()

    async def _load_context(self, state: ScriptState) -> ScriptState:
        context, readiness = await self.service._build_project_context(
            uuid.UUID(state["project_id"])
        )
        if readiness.get("status") != "ready_for_script_development":
            await self.service._mark_project_blocked(uuid.UUID(state["project_id"]), readiness)
            return {
                "context": context,
                "readiness": readiness,
                "integrity_blocked": True,
                "project_status": "blocked_research",
            }
        return {
            "context": context,
            "readiness": readiness,
            "proposal_id": str(context["proposal"]["id"]),
            "dossier_id": str(context["dossier"]["id"]),
        }

    async def _research_to_narrative(self, state: ScriptState) -> ScriptState:
        context = state["context"]
        result = await self.research_agent.run(
            context,
            router=self.router if context["config"].get("allow_model_processing", True) else None,
            max_output_tokens=self.service.settings.script_max_output_tokens,
        )
        self._ensure_call_budget(state, result.analysis_method)
        await self._record_agent(state, self.research_agent.name, result)
        return self._result_updates(state, result, "research_brief")

    async def _narrative_architecture(self, state: ScriptState) -> ScriptState:
        context = state["context"]
        result = await self.architecture_agent.run(
            context,
            NarrativeResearchBrief.model_validate(state["research_brief"]),
            router=self.router if context["config"].get("allow_model_processing", True) else None,
            max_output_tokens=self.service.settings.script_max_output_tokens,
        )
        self._ensure_call_budget(state, result.analysis_method)
        await self._record_agent(state, self.architecture_agent.name, result)
        return self._result_updates(state, result, "architecture")

    async def _audience_retention(self, state: ScriptState) -> ScriptState:
        context = state["context"]
        architecture = NarrativeArchitecture.model_validate(state["architecture"])
        brief = NarrativeResearchBrief.model_validate(state["research_brief"])
        result = await self.retention_agent.run(
            context,
            architecture,
            brief,
            router=self.router if context["config"].get("allow_model_processing", True) else None,
            max_output_tokens=self.service.settings.script_max_output_tokens,
        )
        self._ensure_call_budget(state, result.analysis_method)
        await self._record_agent(state, self.retention_agent.name, result)
        version_id = await self.service._save_story_version(
            project_id=uuid.UUID(state["project_id"]),
            existing_version_id=state.get("revision_version_id") or state.get("version_id"),
            brief=brief,
            architecture=architecture,
            retention=result.output,
            config=context["config"],
            research_cutoff_at=context["dossier"]["research_cutoff_at"],
        )
        updates = self._result_updates(state, result, "retention_blueprint")
        updates["version_id"] = str(version_id)
        return updates

    async def _story_approval_checkpoint(self, state: ScriptState) -> ScriptState:
        if state.get("story_approved"):
            return {}
        if not self.service.settings.script_story_approval_required:
            # The structure is the writer's plan, not a second decision for a person:
            # narration follows straight on and the finished script is what gets approved.
            return {"story_approved": True}
        await self.service._set_project_status(
            uuid.UUID(state["project_id"]),
            "awaiting_story_approval",
            current_node="story_approval_checkpoint",
        )
        return {"project_status": "awaiting_story_approval"}

    async def _documentary_scriptwriter(self, state: ScriptState) -> ScriptState:
        context = state["context"]
        if not context["config"].get("allow_model_processing", True):
            raise ScriptAgentUnavailable(
                self.scriptwriter_agent.name,
                (
                    "Complete narration generation requires model processing; "
                    "enable a configured provider before starting."
                ),
            )
        architecture = NarrativeArchitecture.model_validate(state["architecture"])
        brief = NarrativeResearchBrief.model_validate(state["research_brief"])
        retention = RetentionBlueprint.model_validate(state["retention_blueprint"])
        chapters = [ChapterDraft.model_validate(item) for item in state.get("chapters", [])]
        completed = {chapter.chapter_key for chapter in chapters}
        # Findings an earlier chapter narrated, so a rules-written draft never repeats them.
        used_claim_ids: set[str] = {
            str(claim)
            for done in chapters
            for block in done.blocks
            for claim in getattr(block, "claim_ids", None) or []
        }
        for chapter in architecture.chapters:
            if chapter.chapter_key in completed:
                continue
            self._ensure_call_budget(state, "llm")
            max_output = min(
                self.service.settings.script_max_output_tokens,
                max(512, min(6000, int(chapter.word_allocation * 2.1) + 700)),
            )
            opening_hook = next(
                (
                    hook.model_dump(mode="json")
                    for hook in retention.hook_concepts
                    if chapter.chapter_key == architecture.chapters[0].chapter_key
                    and hook.hook_id == retention.selected_hook_id
                ),
                None,
            )
            result = await self.scriptwriter_agent.write_chapter(
                chapter,
                config={**context["config"], "opening_hook": opening_hook},
                brief=brief,
                dossier_claims=list(context.get("claims", [])),
                retention=retention,
                router=self.router,
                max_output_tokens=max_output,
                position=(
                    architecture.chapters.index(chapter),
                    len(architecture.chapters),
                ),
                previous_ending=(
                    " ".join(block.text for block in chapters[-1].blocks[-2:]) if chapters else ""
                ),
                already_said=" ".join(block.text for done in chapters for block in done.blocks),
                used_claim_ids=used_claim_ids,
            )
            normalized_blocks: list[dict[str, Any]] = []
            for index, block in enumerate(result.output.narration):
                item = block.model_dump(mode="json")
                item["block_key"] = f"{chapter.chapter_key}:{block.block_key}"[:100]
                item["paragraph_order"] = index
                normalized_blocks.append(item)
            draft = ChapterDraft(
                chapter_key=chapter.chapter_key,
                opening=result.output.narration[0].text[:1000],
                blocks=normalized_blocks,
                ending=result.output.chapter_ending or chapter.transition_to_next,
            )
            chapter_words = sum(len(block.text.split()) for block in draft.blocks)
            # A chapter that comes back short is extended, up to three times, before it is
            # accepted: otherwise the finished video runs far under the requested time.
            extra_calls = 0
            extra_in = extra_out = extra_reserved = 0
            while (
                result.analysis_method == "llm"
                and chapter_words < int(chapter.word_allocation * 0.97)
                and extra_calls < 3
                and int(state.get("model_call_count", 0)) + 1 + extra_calls
                < self._call_budget(state)
            ):
                needed = chapter.word_allocation - chapter_words
                more_tokens = min(
                    self.service.settings.script_max_output_tokens,
                    max(512, int(needed * 2.1) + 500),
                )
                more = await self.scriptwriter_agent.write_chapter(
                    chapter,
                    config=context["config"],
                    brief=brief,
                    dossier_claims=list(context.get("claims", [])),
                    retention=retention,
                    router=self.router,
                    max_output_tokens=more_tokens,
                    already_written=" ".join(block.text for block in draft.blocks),
                    words_still_needed=needed,
                )
                extra_calls += 1
                extra_in += more.input_tokens
                extra_out += more.output_tokens
                extra_reserved += more_tokens
                added = list(getattr(more.output, "narration", []) or [])
                if more.analysis_method != "llm" or not added:
                    break
                # A model that repeats itself adds nothing: keep only new wording.
                seen = {
                    " ".join(str(b["text"] if isinstance(b, dict) else b.text).split()).lower()
                    for b in normalized_blocks
                }
                added = [b for b in added if " ".join(b.text.split()).lower() not in seen]
                if not added:
                    break
                for block in added:
                    item = block.model_dump(mode="json")
                    order = len(normalized_blocks)
                    item["block_key"] = f"{chapter.chapter_key}:more{extra_calls}-{order}"[:100]
                    item["paragraph_order"] = order
                    normalized_blocks.append(item)
                draft = ChapterDraft(
                    chapter_key=chapter.chapter_key,
                    opening=draft.opening,
                    blocks=normalized_blocks,
                    ending=more.output.chapter_ending or draft.ending,
                )
                gained = sum(len(b.text.split()) for b in draft.blocks) - chapter_words
                chapter_words += gained
                if gained < 30:
                    break
            max_output += extra_reserved
            minimum_words = max(25, int(chapter.word_allocation * 0.8))
            short_warning: tuple[str, ...] = ()
            if chapter_words < minimum_words:
                # Still short after extending: flagged for the reviewer, not a run failure.
                short_warning = (
                    f"chapter_{chapter.chapter_key}_short:{chapter_words}_of_"
                    f"{chapter.word_allocation}_words",
                )
            chapters.append(draft)
            completed.add(chapter.chapter_key)
            state = {
                **state,
                "chapters": [item.model_dump(mode="json") for item in chapters],
                "model_call_count": int(state.get("model_call_count", 0)) + 1 + extra_calls,
                "input_tokens": int(state.get("input_tokens", 0)) + result.input_tokens + extra_in,
                "output_tokens": int(state.get("output_tokens", 0))
                + result.output_tokens
                + extra_out,
                "reserved_output_tokens": int(state.get("reserved_output_tokens", 0)) + max_output,
                "warnings": self._merge_warnings(state, result.warnings + short_warning),
            }
            await self._record_agent(
                state, self.scriptwriter_agent.name, result, subtask=chapter.chapter_key
            )
            stage_status = dict(state.get("stage_status", {}))
            stage_status["documentary_scriptwriter"] = "running"
            state = {
                **state,
                "stage_status": stage_status,
                "current_node": f"scriptwriter:{chapter.chapter_key}",
            }
            await self._save_checkpoint(state, f"scriptwriter:{chapter.chapter_key}", "running")
            if int(state.get("reserved_output_tokens", 0)) >= self._token_budget(state) and len(
                completed
            ) < len(architecture.chapters):
                # Keep what was written and let the reviewer decide.
                state = {
                    **state,
                    "warnings": self._merge_warnings(
                        state, ("output_token_budget_exhausted_before_all_chapters",)
                    ),
                }
                break
        chapters, state = await self._fill_runtime(state, architecture, brief, retention, chapters)
        return {
            "chapters": [item.model_dump(mode="json") for item in chapters],
            "warnings": list(state.get("warnings", [])),
            "model_call_count": int(state.get("model_call_count", 0)),
            "input_tokens": int(state.get("input_tokens", 0)),
            "output_tokens": int(state.get("output_tokens", 0)),
            "reserved_output_tokens": int(state.get("reserved_output_tokens", 0)),
        }

    async def _fill_runtime(
        self,
        state: ScriptState,
        architecture: NarrativeArchitecture,
        brief: NarrativeResearchBrief,
        retention: RetentionBlueprint,
        chapters: list[ChapterDraft],
    ) -> tuple[list[ChapterDraft], ScriptState]:
        """Keep writing until the whole script fills the requested runtime.

        Chapters are extended one at a time, the one furthest under its allocation
        first, with evidence the chapter has not used yet. The film must not come in
        under the length that was asked for.
        """
        context = state["context"]
        config = context["config"]
        target = target_word_total(config)
        by_key = {chapter.chapter_key: chapter for chapter in architecture.chapters}
        if len(chapters) < len(architecture.chapters):
            return chapters, state  # the run stopped early; the reviewer is already warned

        def words(draft: ChapterDraft) -> int:
            return sum(len(block.text.split()) for block in draft.blocks)

        stalled: set[str] = set()
        for round_number in range(1, 9):
            total = sum(words(draft) for draft in chapters)
            if total >= minimum_word_total(config) * 1.02:
                break
            # Leave calls for the scene planner, the editor and the integrity review.
            if int(state.get("model_call_count", 0)) + 6 >= self._call_budget(state):
                break
            open_drafts = [d for d in chapters if d.chapter_key not in stalled]
            if not open_drafts:
                break
            draft = min(
                open_drafts,
                key=lambda d: words(d) / max(by_key[d.chapter_key].word_allocation, 1),
            )
            chapter = by_key[draft.chapter_key]
            needed = max(120, min(target - total, 450))
            more_tokens = min(
                self.service.settings.script_max_output_tokens, int(needed * 2.1) + 500
            )
            more = await self.scriptwriter_agent.write_chapter(
                chapter,
                config=config,
                brief=brief,
                dossier_claims=list(context.get("claims", [])),
                retention=retention,
                router=self.router,
                max_output_tokens=more_tokens,
                already_written=" ".join(block.text for block in draft.blocks),
                words_still_needed=needed,
            )
            state = {
                **state,
                "model_call_count": int(state.get("model_call_count", 0)) + 1,
                "input_tokens": int(state.get("input_tokens", 0)) + more.input_tokens,
                "output_tokens": int(state.get("output_tokens", 0)) + more.output_tokens,
            }
            added = list(getattr(more.output, "narration", []) or [])
            seen = {" ".join(block.text.split()).lower() for block in draft.blocks}
            added = [b for b in added if " ".join(b.text.split()).lower() not in seen]
            if more.analysis_method != "llm" or sum(len(b.text.split()) for b in added) < 30:
                stalled.add(draft.chapter_key)
                continue
            blocks = [block.model_dump(mode="json") for block in draft.blocks]
            for block in added:
                item = block.model_dump(mode="json")
                order = len(blocks)
                item["block_key"] = f"{chapter.chapter_key}:fill{round_number}-{order}"[:100]
                item["paragraph_order"] = order
                blocks.append(item)
            chapters[chapters.index(draft)] = ChapterDraft(
                chapter_key=draft.chapter_key,
                opening=draft.opening,
                blocks=blocks,
                ending=more.output.chapter_ending or draft.ending,
            )
        total = sum(words(draft) for draft in chapters)
        if total < minimum_word_total(config):
            wpm = max(80, int(config.get("words_per_minute", 170)))
            state = {
                **state,
                "warnings": self._merge_warnings(
                    state,
                    (
                        f"script_under_runtime:{total}_of_{minimum_word_total(config)}_words"
                        f"_about_{total / wpm:.1f}_min",
                    ),
                ),
            }
        return chapters, state

    async def _scene_sequence_planner(self, state: ScriptState) -> ScriptState:
        context = state["context"]
        chapters = [ChapterDraft.model_validate(item) for item in state.get("chapters", [])]
        if not chapters:
            raise ScriptAgentUnavailable(
                self.scene_agent.name, "No chapters were written, so there is nothing to plan."
            )
        result = await self.scene_agent.run(
            chapters,
            NarrativeArchitecture.model_validate(state["architecture"]),
            router=self.router if context["config"].get("allow_model_processing", True) else None,
            max_output_tokens=self.service.settings.script_max_output_tokens,
        )
        self._ensure_call_budget(state, result.analysis_method)
        await self._record_agent(state, self.scene_agent.name, result)
        return self._result_updates(state, result, "scene_plan")

    async def _editorial_voice_quality(self, state: ScriptState) -> ScriptState:
        context = state["context"]
        chapters = [ChapterDraft.model_validate(item) for item in state.get("chapters", [])]
        result = await self.editor_agent.run(
            chapters,
            router=self.router if context["config"].get("allow_model_processing", True) else None,
            max_output_tokens=self.service.settings.script_max_output_tokens,
        )
        self._ensure_call_budget(state, result.analysis_method)
        await self._record_agent(state, self.editor_agent.name, result)
        originals = {block.block_key: block for chapter in chapters for block in chapter.blocks}
        # An edit may tighten a paragraph, not cut it: shorter narration is a shorter film.
        edited = {
            item.block_key: item
            for item in result.output.revised_blocks
            if item.block_key in originals
            and len(item.text.split()) >= 0.9 * len(originals[item.block_key].text.split())
        }
        # An uploaded script is its author's: the review reports, it does not rewrite.
        if edited and context["config"].get("script_source") != "upload":
            chapters = [
                chapter.model_copy(
                    update={
                        "blocks": [
                            edited.get(block.block_key, block).model_copy(
                                update={
                                    "claim_ids": block.claim_ids,
                                    "qualifications": block.qualifications,
                                    "paragraph_order": block.paragraph_order,
                                }
                            )
                            for block in chapter.blocks
                        ]
                    }
                )
                for chapter in chapters
            ]
        updates = self._result_updates(state, result, "editorial_review")
        updates["chapters"] = [item.model_dump(mode="json") for item in chapters]
        return updates

    async def _script_integrity(self, state: ScriptState) -> ScriptState:
        context = state["context"]
        chapters = [ChapterDraft.model_validate(item) for item in state.get("chapters", [])]
        result = await self.integrity_agent.run(
            chapters,
            list(context.get("claims", [])),
            router=self.router if context["config"].get("allow_model_processing", True) else None,
            max_output_tokens=self.service.settings.script_max_output_tokens,
            author_supplied=context["config"].get("script_source") == "upload",
        )
        self._ensure_call_budget(state, result.analysis_method)
        await self._record_agent(state, self.integrity_agent.name, result)
        report = result.output.model_dump(mode="json")
        await self.service._persist_integrity_requests(
            project_id=uuid.UUID(state["project_id"]),
            version_id=uuid.UUID(state["version_id"]),
            requests=report.get("open_research_requests", []),
            issues=report.get("issues", []),
        )
        updates = self._result_updates(state, result, "integrity_report")
        updates["integrity_blocked"] = report["status"] in {
            "REQUIRES_CORRECTION",
            "BLOCKED_PENDING_ADDITIONAL_RESEARCH",
        }
        return updates

    async def _editorial_approval(self, state: ScriptState) -> ScriptState:
        """The whole script is scored, corrected and scored again, three times at most.
        What it earns travels with the version; an unapproved script cannot be approved
        for production without a recorded override."""
        context = state["context"]
        config = dict(context["config"])
        config.setdefault("words_per_minute", self.service.settings.script_words_per_minute)
        use_model = bool(config.get("allow_model_processing", True))
        used = {"calls": 0, "input": 0, "output": 0}

        async def ask(schema: Any, purpose: str, instructions: str, payload: dict[str, Any]) -> Any:
            if int(state.get("model_call_count", 0)) + used["calls"] >= self._call_budget(state):
                return None
            output, response, error = await _ask(
                self.router,
                schema=schema,
                purpose=purpose,
                instructions=instructions,
                payload=payload,
                max_output_tokens=self.service.settings.script_max_output_tokens,
            )
            used["calls"] += 1
            if response is not None:
                used["input"] += int(getattr(response, "input_tokens", 0) or 0)
                used["output"] += int(getattr(response, "output_tokens", 0) or 0)
            if error:
                logger.warning(
                    "script_editorial_model_unavailable",
                    extra={"project_id": state.get("project_id"), "purpose": purpose,
                           "category": error},
                )  # fmt: skip
            return output

        result = await editorial_engine.review_and_revise(
            list(state.get("chapters", [])),
            claims=list(context.get("claims", [])),
            architecture=dict(state.get("architecture") or {}),
            config=config,
            integrity_report=dict(state.get("integrity_report") or {}),
            ask=ask if use_model and self.router is not None else None,
        )
        assessment = result["assessment"]
        review = dict(state.get("editorial_review") or {})
        review["quality"] = assessment
        logger.info(
            "script_editorial_assessment",
            extra={
                "project_id": state.get("project_id"),
                "status": assessment["status"],
                "total": assessment["total"],
                "cycles": assessment["revision_cycles"],
            },
        )
        return cast(
            ScriptState,
            {
                "chapters": result["chapters"],
                "editorial_review": review,
                "model_call_count": int(state.get("model_call_count", 0)) + used["calls"],
                "input_tokens": int(state.get("input_tokens", 0)) + used["input"],
                "output_tokens": int(state.get("output_tokens", 0)) + used["output"],
                "warnings": self._merge_warnings(
                    state, () if assessment["approved"] else ("editorial_not_approved",)
                ),
            },
        )

    async def _persist_version(self, state: ScriptState) -> ScriptState:
        await self.service._persist_script_package(
            project_id=uuid.UUID(state["project_id"]),
            version_id=uuid.UUID(state["version_id"]),
            config=state["context"]["config"],
            chapters=[ChapterDraft.model_validate(item) for item in state.get("chapters", [])],
            scene_plan=state.get("scene_plan", {}),
            editorial_review=state.get("editorial_review", {}),
            integrity_report=state.get("integrity_report", {}),
        )
        status = await self.service._current_project_status(uuid.UUID(state["project_id"]))
        return {"project_status": status}

    async def _record_agent(
        self, state: ScriptState, name: str, result: Any, *, subtask: str = ""
    ) -> None:
        await self.service._record_agent_run(
            run_id=uuid.UUID(state["run_id"]),
            agent_name=name,
            subtask=subtask,
            result=result,
        )

    def _call_budget(self, state: ScriptState) -> int:
        """Model calls allowed in this run; longer scripts have more chapters to write."""
        chapters = len((state.get("architecture") or {}).get("chapters") or [])
        return max(self.service.settings.script_max_model_calls, chapters * 5 + 14)

    def _token_budget(self, state: ScriptState) -> int:
        """Output tokens allowed in this run; never less than the runtime needs."""
        words = sum(
            int(chapter.get("word_allocation") or 0)
            for chapter in (state.get("architecture") or {}).get("chapters") or []
        )
        return max(self.service.settings.script_model_output_token_budget, words * 5 + 12000)

    def _ensure_call_budget(self, state: ScriptState, analysis_method: str) -> None:
        if analysis_method == "llm" and int(state.get("model_call_count", 0)) >= self._call_budget(
            state
        ):
            raise ScriptAgentUnavailable(
                "phase4_model_budget", "The per-run model-call budget was exhausted."
            )

    def _result_updates(self, state: ScriptState, result: Any, state_key: str) -> ScriptState:
        llm_call = result.analysis_method == "llm"
        return cast(
            ScriptState,
            {
                state_key: result.output.model_dump(mode="json"),
                "warnings": self._merge_warnings(state, result.warnings),
                "model_call_count": int(state.get("model_call_count", 0)) + int(llm_call),
                "input_tokens": int(state.get("input_tokens", 0)) + result.input_tokens,
                "output_tokens": int(state.get("output_tokens", 0)) + result.output_tokens,
            },
        )

    @staticmethod
    def _merge_warnings(state: ScriptState, warnings: tuple[str, ...]) -> list[str]:
        return list(dict.fromkeys(list(state.get("warnings", [])) + list(warnings)))[-100:]

    @staticmethod
    def _json_safe(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                str(key): ScriptDevelopmentWorkflow._json_safe(item) for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [ScriptDevelopmentWorkflow._json_safe(item) for item in value]
        if isinstance(value, uuid.UUID):
            return str(value)
        if isinstance(value, datetime):
            return (
                value.astimezone(UTC).isoformat()
                if value.tzinfo
                else value.replace(tzinfo=UTC).isoformat()
            )
        return value
