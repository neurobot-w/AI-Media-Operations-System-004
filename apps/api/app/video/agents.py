"""The eight LangGraph-orchestrated documentary editing agents (Phase 7).

Each agent performs deterministic, data-driven analysis over approved Phase 4/5/6
records and the current timeline. Agents never approve anything and never
invent on-screen facts: findings cite the record they came from. Any LLM-assisted
enhancement must consume the structured evidence these agents produce.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings
from app.video.processing import FFmpegVideoProcessor, VideoProcessingError
from app.video.subtitles import validate_segments
from app.video.timeline import (
    ClipSpec,
    CompiledRenderPlan,
    Finding,
    TimelineDocument,
    compile_timeline,
    frames_to_seconds,
)

AGENT_IDS = [
    "editorial_assembly_director",
    "timeline_synchronisation",
    "scene_editing",
    "graphics_captions",
    "audio_visual_integration",
    "pacing_continuity",
    "rendering_delivery",
    "final_video_qa",
]


@dataclass
class AgentContext:
    """Everything the agents may read (already loaded by the service)."""

    project: Any
    settings: Settings
    processor: FFmpegVideoProcessor
    script_version: Any | None = None
    scenes: list[Any] = field(default_factory=list)  # Phase 4 ScriptScene rows
    scene_images: dict[str, Any] = field(default_factory=dict)  # scene_id -> asset row
    visual_project: Any | None = None
    audio_project: Any | None = None
    narrations: list[Any] = field(default_factory=list)
    audio_timeline: list[Any] = field(default_factory=list)
    audio_assets: dict[str, Any] = field(default_factory=dict)  # asset_id -> AudioAsset
    audio_cues: list[Any] = field(default_factory=list)
    timeline: TimelineDocument | None = None
    plan: CompiledRenderPlan | None = None
    latest_render: Any | None = None
    latest_output: Any | None = None
    latest_qa: Any | None = None
    target_duration_seconds: float | None = None


@dataclass
class AgentResult:
    findings: list[Finding] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    blocked: bool = False
    block_reason: str = ""


def _finding(severity: str, category: str, code: str, message: str, **evidence: Any) -> Finding:
    return Finding(
        severity=severity,
        category=category,
        code=code,
        message=message,
        evidence=evidence,
    )


class BaseAgent:
    agent_id: str = "base"
    label: str = "Agent"

    def run(self, ctx: AgentContext) -> AgentResult:  # pragma: no cover - interface
        raise NotImplementedError


class EditorialAssemblyDirectorAgent(BaseAgent):
    """Decides the documentary structure from approved records only."""

    agent_id = "editorial_assembly_director"
    label = "Editorial Assembly Director"

    def run(self, ctx: AgentContext) -> AgentResult:
        result = AgentResult()
        if ctx.script_version is None:
            result.blocked = True
            result.block_reason = "No approved Phase 4 script version is linked."
            result.findings.append(
                _finding(
                    "critical",
                    "narrative",
                    "missing_script",
                    "Assembly requires an approved script version.",
                )
            )
            return result

        ordered_scenes = sorted(ctx.scenes, key=lambda s: (s.order_index or 0, str(s.id)))
        if not ordered_scenes:
            result.blocked = True
            result.block_reason = "The approved script contains no scenes to assemble."
            result.findings.append(
                _finding(
                    "critical",
                    "narrative",
                    "no_scenes",
                    "The approved script has no scenes.",
                )
            )
            return result

        missing_images = [str(s.id) for s in ordered_scenes if str(s.id) not in ctx.scene_images]
        if missing_images and not ctx.timeline:
            result.findings.append(
                _finding(
                    "warning",
                    "visual",
                    "scenes_without_images",
                    f"{len(missing_images)} scene(s) have no Phase 5 still image; "
                    "assembly will use placeholders only if other media covers them.",
                    scene_ids=missing_images[:10],
                )
            )
        if ctx.visual_project is None:
            result.findings.append(
                _finding(
                    "warning",
                    "visual",
                    "no_visual_project",
                    "No Phase 5 visual project is linked.",
                )
            )
        elif str(ctx.visual_project.status) != "approved":
            # Advisory: the editor decides whether to cut with unapproved material.
            result.findings.append(
                _finding(
                    "warning",
                    "visual",
                    "visual_not_approved",
                    "The linked visual project is not approved yet "
                    f"(status '{ctx.visual_project.status}'). You can still assemble and render.",
                    status=str(ctx.visual_project.status),
                )
            )
        if ctx.audio_project is None:
            result.findings.append(
                _finding(
                    "critical",
                    "audio",
                    "no_audio_project",
                    "No Phase 6 audio production project is linked for narration/music.",
                )
            )
        elif str(ctx.audio_project.status) != "approved":
            # Advisory: the editor decides whether to cut with unapproved material.
            result.findings.append(
                _finding(
                    "warning",
                    "audio",
                    "audio_not_approved",
                    "The linked audio project is not approved yet "
                    f"(status '{ctx.audio_project.status}'). You can still assemble and render.",
                    status=str(ctx.audio_project.status),
                )
            )

        chapters = [
            {
                "scene_id": str(scene.id),
                "title": str(scene.title or f"Scene {scene.order_index}"),
                "order_index": int(scene.order_index or 0),
            }
            for scene in ordered_scenes
        ]
        result.data = {
            "scene_order": [str(s.id) for s in ordered_scenes],
            "chapters": chapters,
            "scene_count": len(ordered_scenes),
            "script_version_id": str(ctx.script_version.id),
        }
        if not result.blocked:
            result.findings.append(
                _finding(
                    "info",
                    "narrative",
                    "assembly_ready",
                    f"Assembly structure derived from {len(ordered_scenes)} approved scene(s).",
                )
            )
        return result


class TimelineSynchronisationAgent(BaseAgent):
    """Builds/validates frame-exact sync between picture, narration and music."""

    agent_id = "timeline_synchronisation"
    label = "Timeline & Synchronisation"

    def run(self, ctx: AgentContext) -> AgentResult:
        result = AgentResult()
        if ctx.timeline is None:
            result.findings.append(
                _finding(
                    "info",
                    "technical",
                    "no_timeline",
                    "No timeline exists yet; synchronisation will run after assembly.",
                )
            )
            return result

        plan = ctx.plan or compile_timeline(ctx.timeline)
        result.data = {
            "duration_frames": plan.duration_frames,
            "duration_seconds": round(plan.duration_seconds, 3),
            "fps_num": plan.fps_num,
            "fps_den": plan.fps_den,
        }
        for finding in plan.findings:
            if finding.category in {"technical", "audio"}:
                result.findings.append(finding)

        # narration presence and placement
        narration_clips = [
            clip
            for track in ctx.timeline.tracks
            if track.kind == "narration" and not track.muted
            for clip in track.clips
        ]
        if not narration_clips:
            result.findings.append(
                _finding(
                    "critical",
                    "audio",
                    "missing_narration_track",
                    "Timeline has no narration track; documentary voice-over is missing.",
                )
            )
        else:
            # verify each narration clip still points at readable media
            unreadable: list[str] = []
            for clip in narration_clips:
                if not clip.source_uri:
                    unreadable.append(clip.id)
                    continue
                if not ctx.processor.available:
                    continue
                try:
                    ctx.processor.probe(clip.source_uri, timeout_seconds=15)
                except VideoProcessingError:
                    unreadable.append(clip.id)
            if unreadable:
                result.findings.append(
                    _finding(
                        "critical",
                        "audio",
                        "narration_media_unreadable",
                        f"{len(unreadable)} narration clip(s) reference unreadable media.",
                        clip_ids=unreadable[:10],
                    )
                )

        # sync drift check: narration clip end should not exceed its source
        for clip in narration_clips:
            if clip.source_out_frame <= clip.source_in_frame:
                result.findings.append(
                    _finding(
                        "critical",
                        "audio",
                        "narration_empty_range",
                        f"Narration clip '{clip.label or clip.id}' has an empty source range.",
                        start_frame=clip.start_frame,
                        end_frame=clip.end_frame,
                    )
                )

        # music must not drown narration: check overlapping music gain
        music_clips = [
            clip
            for track in ctx.timeline.tracks
            if track.kind == "music" and not track.muted
            for clip in track.clips
        ]
        for music_clip in music_clips:
            if music_clip.audio_gain_db > -3.0:
                result.findings.append(
                    _finding(
                        "warning",
                        "audio",
                        "music_bed_too_loud",
                        f"Music clip '{music_clip.label or music_clip.id}' gain "
                        f"{music_clip.audio_gain_db} dB may mask narration.",
                        start_frame=music_clip.start_frame,
                    )
                )
        if not music_clips:
            result.findings.append(
                _finding("warning", "audio", "no_music_track", "Timeline has no music bed.")
            )

        # subtitle sync against narration span
        if ctx.timeline.subtitles and narration_clips:
            narration_end = max(c.end_frame for c in narration_clips)
            subtitle_end = max((s.end_frame for s in ctx.timeline.subtitles), default=0)
            if subtitle_end > narration_end + plan.fps_num * 3:
                result.findings.append(
                    _finding(
                        "warning",
                        "subtitle",
                        "subtitles_outlast_narration",
                        "Subtitles extend more than 3s past the last narration clip.",
                        narration_end_frame=narration_end,
                        subtitle_end_frame=subtitle_end,
                    )
                )
        return result


class SceneEditingAgent(BaseAgent):
    """Sequences scenes: cuts, transitions, still motion, chapter anchors."""

    agent_id = "scene_editing"
    label = "Scene Editing & Visual Sequencing"

    def run(self, ctx: AgentContext) -> AgentResult:
        result = AgentResult()
        if ctx.timeline is None:
            return result
        plan = ctx.plan or compile_timeline(ctx.timeline)
        segments = plan.video_segments
        if not segments:
            result.findings.append(
                _finding(
                    "critical",
                    "visual",
                    "no_video_segments",
                    "Main video track has no clips to sequence.",
                )
            )
            return result

        # every main clip should anchor to a scene or chapter for traceability
        unanchored = [clip.id for clip in segments if not clip.chapter_id and not clip.scene_id]
        if unanchored and len(unanchored) == len(segments):
            result.findings.append(
                _finding(
                    "warning",
                    "narrative",
                    "clips_not_scene_anchored",
                    "No main-track clip is anchored to a scene/chapter.",
                )
            )

        # motion diversity: warn if every clip is static
        motions = [
            str(clip.transform.get("motion") or "static")
            for clip in segments
            if clip.source_kind in {"image", "still"}
        ]
        if motions and all(m == "static" for m in motions):
            result.findings.append(
                _finding(
                    "warning",
                    "visual",
                    "all_stills_static",
                    "All still-image clips are static; consider motion for pacing.",
                )
            )

        # transition continuity: avoid three identical transitions in a row
        kinds = [str(b.get("kind") or "cut") for b in plan.video_boundaries]
        run = 1
        for index in range(1, len(kinds)):
            if kinds[index] == kinds[index - 1] and kinds[index] != "cut":
                run += 1
                if run >= 3:
                    result.findings.append(
                        _finding(
                            "warning",
                            "visual",
                            "repetitive_transitions",
                            "Three or more identical transitions in sequence.",
                            kind=kinds[index],
                        )
                    )
                    break
            else:
                run = 1

        # scene coverage vs approved script scenes
        if ctx.scenes:
            covered = {clip.scene_id for clip in segments if clip.scene_id}
            scene_ids = {str(s.id) for s in ctx.scenes}
            missing = scene_ids - covered
            if missing and not covered:
                result.findings.append(
                    _finding(
                        "warning",
                        "narrative",
                        "scenes_missing_from_timeline",
                        f"{len(missing)} approved scene(s) are not represented on the "
                        "main video track.",
                        scene_ids=sorted(missing)[:10],
                    )
                )

        # structural findings from the compiler
        for finding in plan.findings:
            if finding.category in {"visual", "narrative"}:
                result.findings.append(finding)

        result.data = {
            "clip_count": len(segments),
            "boundary_count": len(plan.video_boundaries),
            "transition_kinds": kinds,
        }
        return result


class GraphicsCaptionAgent(BaseAgent):
    """On-screen text, lower thirds, captions — all traced to approved records."""

    agent_id = "graphics_captions"
    label = "Graphics, Captions & On-Screen Text"

    def run(self, ctx: AgentContext) -> AgentResult:
        result = AgentResult()
        if ctx.timeline is None:
            return result
        plan = ctx.plan or compile_timeline(ctx.timeline)

        graphics = plan.overlay_clips
        result.data = {"graphic_clip_count": len(graphics)}

        # traceability: text graphics must carry provenance metadata
        for clip in graphics:
            if clip.source_kind == "image":
                continue
            text = str(clip.metadata.get("text") or clip.label or "")
            source = clip.metadata.get("source") or clip.metadata.get("script_version_id")
            if text and not source:
                result.findings.append(
                    _finding(
                        "warning",
                        "narrative",
                        "graphic_without_provenance",
                        f"On-screen text '{text[:40]}' has no recorded source record.",
                        clip_id=clip.id,
                        start_frame=clip.start_frame,
                    )
                )
            # reject obviously non-factual placeholder text
            if text.strip().upper() in {"TODO", "TBD", "LOREM IPSUM"}:
                result.findings.append(
                    _finding(
                        "critical",
                        "narrative",
                        "placeholder_text",
                        f"Placeholder text '{text}' is still on the timeline.",
                        clip_id=clip.id,
                        start_frame=clip.start_frame,
                    )
                )

        # subtitle QC against configured limits
        if ctx.timeline.subtitles:
            validation = validate_segments(
                ctx.timeline.subtitles,
                fps_num=ctx.timeline.fps_num,
                fps_den=ctx.timeline.fps_den,
                settings=ctx.settings,
            )
            result.data["subtitle_validation"] = validation.to_dict()
            for issue in validation.issues:
                result.findings.append(
                    Finding(
                        severity=issue.severity,
                        category="subtitle",
                        code=issue.code,
                        message=issue.message,
                        evidence={"segment_id": issue.segment_id},
                    )
                )
        else:
            result.findings.append(
                _finding(
                    "warning",
                    "subtitle",
                    "no_subtitles",
                    "No subtitle segments exist; export will contain empty SRT/VTT.",
                )
            )

        # font availability for burn-in/drawtext
        if graphics and not ctx.processor.font_file:
            result.findings.append(
                _finding(
                    "critical",
                    "technical",
                    "no_font_available",
                    "On-screen text is present but no font file is available to render it.",
                )
            )
        return result


class AudioVisualIntegrationAgent(BaseAgent):
    """Levels, fades, music bed plan, and audio asset readability."""

    agent_id = "audio_visual_integration"
    label = "Audio-Visual Integration"

    def run(self, ctx: AgentContext) -> AgentResult:
        result = AgentResult()
        if ctx.timeline is None:
            return result
        plan = ctx.plan or compile_timeline(ctx.timeline)

        audio_clips = plan.audio_clips
        result.data = {"audio_clip_count": len(audio_clips)}

        if not audio_clips:
            result.findings.append(
                _finding(
                    "critical",
                    "audio",
                    "no_audio_clips",
                    "No audio clips at all: the film would render silent.",
                )
            )
            return result

        unreadable: list[str] = []
        for clip in audio_clips:
            if not clip.source_uri:
                unreadable.append(clip.id)
                continue
            try:
                info = ctx.processor.probe(clip.source_uri, timeout_seconds=15)
            except VideoProcessingError:
                unreadable.append(clip.id)
                continue
            audio_info = info.get("audio")
            if not audio_info:
                unreadable.append(clip.id)
                continue
            # sample-rate plan: flag exotic rates that will be resampled
            rate = int(audio_info.get("sample_rate") or 48000)
            if rate not in {44100, 48000}:
                result.findings.append(
                    _finding(
                        "warning",
                        "audio",
                        "unusual_sample_rate",
                        f"'{clip.label or clip.id}' is {rate} Hz and will be resampled to 48 kHz.",
                        clip_id=clip.id,
                    )
                )
        if unreadable:
            result.findings.append(
                _finding(
                    "critical",
                    "audio",
                    "audio_media_unreadable",
                    f"{len(unreadable)} audio clip(s) reference missing or unreadable media.",
                    clip_ids=unreadable[:10],
                )
            )

        # narration clips should have fades at edges to avoid clicks
        for clip in audio_clips:
            if clip.kind == "narration" and clip.audio_fade_in_ms == 0:
                result.findings.append(
                    _finding(
                        "info",
                        "audio",
                        "narration_no_fade_in",
                        f"Narration clip '{clip.label or clip.id}' has no fade-in "
                        "(possible click at start).",
                        clip_id=clip.id,
                    )
                )
                break  # one notice is enough

        # silence inside narration placement vs music coverage
        if plan.duration_seconds > 0:
            music_spans = [
                (c.start_frame, c.end_frame) for c in audio_clips if c.kind in {"music", "ambience"}
            ]
            narration_spans = [
                (c.start_frame, c.end_frame) for c in audio_clips if c.kind == "narration"
            ]
            uncovered = 0
            for start, end in narration_spans:
                covered = any(s <= start and e >= end for s, e in music_spans)
                if not covered:
                    uncovered += 1
            if music_spans and uncovered:
                result.findings.append(
                    _finding(
                        "warning",
                        "audio",
                        "narration_without_bed",
                        f"{uncovered} narration span(s) have no continuous music/ambience bed.",
                    )
                )
        return result


class PacingContinuityAgent(BaseAgent):
    """Duration budget, reading speed, gap analysis, continuity warnings."""

    agent_id = "pacing_continuity"
    label = "Pacing & Continuity"

    def run(self, ctx: AgentContext) -> AgentResult:
        result = AgentResult()
        if ctx.timeline is None:
            return result
        plan = ctx.plan or compile_timeline(ctx.timeline)
        duration = plan.duration_seconds
        result.data = {
            "duration_seconds": round(duration, 3),
            "target_duration_seconds": ctx.target_duration_seconds,
        }

        if ctx.target_duration_seconds:
            # The film may run up to three minutes over the length asked for and must
            # not come in under it; a few seconds either way is the same length.
            target = ctx.target_duration_seconds
            drift = abs(duration - target)
            short_by = min(15.0, target * 0.05)
            long_by = min(180.0, max(30.0, target * 0.25))
            if duration < target - short_by or duration > target + long_by:
                direction = "longer" if duration > target else "shorter"
                result.findings.append(
                    _finding(
                        "warning",
                        "narrative",
                        "duration_off_target",
                        f"Cut is {drift:.0f}s {direction} than the "
                        f"{ctx.target_duration_seconds:.0f}s target.",
                        duration_seconds=round(duration, 3),
                    )
                )

        # clip length stats: flag extremely short main clips
        segment_lengths = [c.duration_frames for c in plan.video_segments]
        if segment_lengths:
            min_frames = min(segment_lengths)
            fps = plan.fps
            if min_frames < max(6, fps * 0.5):
                result.findings.append(
                    _finding(
                        "warning",
                        "visual",
                        "clip_too_short",
                        f"Shortest main clip is {min_frames} frames ({min_frames / fps:.2f}s).",
                        frames=min_frames,
                    )
                )
            avg_frames = sum(segment_lengths) / len(segment_lengths)
            result.data["avg_clip_seconds"] = round(avg_frames / plan.fps, 3)

        # reading pace from subtitle segments
        if plan.subtitles:
            total_chars = sum(len(s.text.strip()) for s in plan.subtitles)
            speech_span = 0.0
            for segment in plan.subtitles:
                speech_span += frames_to_seconds(
                    max(0, segment.end_frame - segment.start_frame),
                    plan.fps_num,
                    plan.fps_den,
                )
            if speech_span > 0:
                cps = total_chars / speech_span
                result.data["subtitle_chars_per_second"] = round(cps, 2)
                if cps > ctx.settings.video_subtitle_max_cps + 4:
                    result.findings.append(
                        _finding(
                            "warning",
                            "subtitle",
                            "pacing_too_fast",
                            f"Subtitles average {cps:.1f} chars/s — too fast to read.",
                            cps=round(cps, 2),
                        )
                    )

        result.findings.extend(_edit_craft_findings(ctx.timeline, plan.fps, result.data))

        # carry technical continuity findings (gaps/overlaps)
        for finding in plan.findings:
            if finding.code in {
                "video_track_gap",
                "video_track_overlap",
                "transition_overlap_mismatch",
                "narration_overlap",
            }:
                result.findings.append(finding)

        # ending: film should end with a fade or clean cut, not mid-transition
        if plan.video_boundaries:
            last_boundary = plan.video_boundaries[-1]
            if last_boundary.get("kind") not in {"cut", "dissolve"}:
                pass  # endings with fades are fine
        return result


# Editing craft from the rough-cut, storyboard and ytb-edit-kit references:
# a fresh visual every few seconds, the payoff on screen by ~0:15, no dead air
# in the narration. These are advisory notes for the editor, never blockers.
HELD_SHOT_SECONDS = 8.0
OPENING_SHOT_SECONDS = 15.0
DEAD_AIR_SECONDS = 1.2


def _edit_craft_findings(
    timeline: TimelineDocument, fps: float, data: dict[str, Any]
) -> list[Finding]:
    findings: list[Finding] = []
    if fps <= 0:
        return findings
    main = sorted(timeline.main_video_clips(), key=lambda clip: clip.start_frame)
    cutaways = timeline.clips_of_kinds(["b_roll", "graphics", "overlay"])

    def covered(clip: ClipSpec) -> bool:
        return any(
            other.start_frame < clip.end_frame and other.end_frame > clip.start_frame
            for other in cutaways
        )

    held = [
        clip
        for clip in main
        if clip.duration_frames / fps > HELD_SHOT_SECONDS
        and not clip.transform.get("motion")
        and not covered(clip)
    ]
    data["held_shots"] = len(held)
    if held:
        findings.append(
            _finding(
                "info",
                "visual",
                "long_held_shots",
                f"{len(held)} shot(s) hold over {HELD_SHOT_SECONDS:.0f}s with no motion, "
                "b-roll or graphic; add a cutaway or a slow push so something new "
                "appears every few seconds.",
                clips=[clip.label or clip.id for clip in held[:10]],
            )
        )
    if main and main[0].duration_frames / fps > OPENING_SHOT_SECONDS and not covered(main[0]):
        findings.append(
            _finding(
                "info",
                "narrative",
                "slow_open",
                "The opening shot runs past 15s; show the hook's promise on screen before 0:15.",
            )
        )
    narration = sorted(timeline.clips_of_kinds(["narration"]), key=lambda clip: clip.start_frame)
    gaps = [
        (current.start_frame - previous.end_frame) / fps
        for previous, current in zip(narration, narration[1:], strict=False)
        if (current.start_frame - previous.end_frame) / fps > DEAD_AIR_SECONDS
    ]
    data["narration_dead_air_gaps"] = len(gaps)
    if gaps:
        findings.append(
            _finding(
                "info",
                "audio",
                "narration_dead_air",
                f"{len(gaps)} pause(s) in the narration longer than "
                f"{DEAD_AIR_SECONDS}s (longest {max(gaps):.1f}s); tighten them or "
                "cover them with music or ambience.",
            )
        )
    return findings


class RenderingDeliveryAgent(BaseAgent):
    """Validates render capabilities, profiles and queue readiness."""

    agent_id = "rendering_delivery"
    label = "Rendering, Encoding & Delivery"

    def run(self, ctx: AgentContext) -> AgentResult:
        result = AgentResult()
        caps = ctx.processor.capabilities()
        result.data["capabilities"] = caps

        if not caps.get("ffmpeg"):
            result.blocked = True
            result.block_reason = "FFmpeg is unavailable on this deployment."
            result.findings.append(
                _finding("critical", "technical", "no_ffmpeg", "FFmpeg is not installed.")
            )
            return result
        if not caps.get("ffprobe"):
            result.findings.append(
                _finding(
                    "critical",
                    "technical",
                    "no_ffprobe",
                    "FFprobe is unavailable; rendered outputs cannot be validated.",
                )
            )
        for encoder, code in (
            ("libx264", "no_libx264"),
            ("aac", "no_aac"),
            ("mov_text", "no_mov_text"),
        ):
            if not caps.get(encoder):
                result.findings.append(
                    _finding(
                        "warning",
                        "technical",
                        code,
                        f"Encoder '{encoder}' is unavailable; delivery may be limited.",
                    )
                )
        for flt, code in (("xfade", "no_xfade"), ("drawtext", "no_drawtext")):
            if not caps.get(flt):
                severity = "critical" if flt == "xfade" else "warning"
                result.findings.append(
                    _finding(
                        severity,
                        "technical",
                        code,
                        f"FFmpeg filter '{flt}' is unavailable.",
                    )
                )

        if ctx.timeline is None:
            result.findings.append(
                _finding(
                    "warning",
                    "technical",
                    "no_timeline_to_render",
                    "There is no timeline to render yet.",
                )
            )
            return result
        plan = ctx.plan or compile_timeline(ctx.timeline)
        if not plan.renderable:
            codes = ", ".join(f.code for f in plan.critical_findings)
            result.blocked = True
            result.block_reason = f"Timeline has critical findings: {codes}"
            result.findings.extend(plan.critical_findings)
            return result

        if plan.duration_seconds > ctx.settings.video_max_render_seconds:
            result.blocked = True
            result.block_reason = (
                f"Timeline is {plan.duration_seconds:.0f}s, over the "
                f"{ctx.settings.video_max_render_seconds}s render limit."
            )
            result.findings.append(
                _finding(
                    "critical",
                    "technical",
                    "render_too_long",
                    "Timeline exceeds the configured maximum render duration.",
                )
            )
        if ctx.latest_render is not None:
            result.data["latest_render"] = {
                "id": str(ctx.latest_render.id),
                "status": str(ctx.latest_render.status),
                "progress": float(ctx.latest_render.progress or 0),
                "scope": str(
                    getattr(ctx.latest_render, "scope", None) or ctx.latest_render.job_type
                ),
            }
        return result


class FinalVideoQAAgent(BaseAgent):
    """Final QA gate — can REJECT. Never approves: approval stays human."""

    agent_id = "final_video_qa"
    label = "Final Video QA"

    def run(self, ctx: AgentContext) -> AgentResult:
        result = AgentResult()

        if ctx.latest_qa is not None:
            status = str(ctx.latest_qa.status)
            result.data["qa_report_id"] = str(ctx.latest_qa.id)
            result.data["qa_status"] = status
            report = ctx.latest_qa.report or {}
            finding_count = report.get("finding_counts") or {}
            result.data["finding_counts"] = finding_count
            if status == "failed":
                result.blocked = True
                result.block_reason = "The latest QA report failed automated checks."
                result.findings.append(
                    _finding(
                        "critical",
                        "technical",
                        "qa_failed",
                        "Latest automated QA report failed; fix issues or re-render.",
                        qa_report_id=str(ctx.latest_qa.id),
                    )
                )
            elif status == "needs_attention":
                result.findings.append(
                    _finding(
                        "warning",
                        "technical",
                        "qa_needs_attention",
                        "Latest QA report needs attention before final approval.",
                        qa_report_id=str(ctx.latest_qa.id),
                    )
                )
            else:
                result.findings.append(
                    _finding(
                        "info",
                        "technical",
                        "qa_passed",
                        "Latest automated QA report passed. Human approval is still "
                        "required before delivery.",
                        qa_report_id=str(ctx.latest_qa.id),
                    )
                )
            return result

        if ctx.latest_render is None or str(ctx.latest_render.status) != "completed":
            result.data["qa_status"] = "pending_render"
            result.findings.append(
                _finding(
                    "info",
                    "technical",
                    "awaiting_render",
                    "No completed render exists yet; final QA will run after rendering.",
                )
            )
            return result

        # a completed render exists but no QA report: flag it so the service
        # generates one before review.
        result.data["qa_status"] = "report_missing"
        result.findings.append(
            _finding(
                "warning",
                "technical",
                "qa_report_missing",
                "A completed render exists without a QA report.",
                render_job_id=str(ctx.latest_render.id),
            )
        )
        return result


ALL_AGENTS: list[type[BaseAgent]] = [
    EditorialAssemblyDirectorAgent,
    TimelineSynchronisationAgent,
    SceneEditingAgent,
    GraphicsCaptionAgent,
    AudioVisualIntegrationAgent,
    PacingContinuityAgent,
    RenderingDeliveryAgent,
    FinalVideoQAAgent,
]


def run_all_agents(ctx: AgentContext) -> dict[str, AgentResult]:
    """Run the eight agents in canonical order (used by the LangGraph nodes)."""
    results: dict[str, AgentResult] = {}
    for agent_class in ALL_AGENTS:
        agent = agent_class()
        results[agent.agent_id] = agent.run(ctx)
    return results


def aggregate_findings(results: dict[str, AgentResult]) -> list[Finding]:
    severity_order = {"critical": 0, "warning": 1, "info": 2}
    merged: list[Finding] = []
    seen: set[tuple[str, str, str]] = set()
    for agent_id in AGENT_IDS:
        result = results.get(agent_id)
        if not result:
            continue
        for finding in result.findings:
            key = (finding.severity, finding.code, finding.message)
            if key in seen:
                continue
            seen.add(key)
            merged.append(finding)
    merged.sort(key=lambda f: (severity_order.get(f.severity, 3), f.code))
    return merged


def new_revision_id() -> str:
    return str(uuid.uuid4())
