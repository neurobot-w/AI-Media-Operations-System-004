"""Video autopilot: assemble the first cut from the approved script, visuals and audio.

Every scene gets its visual for as long as its narration runs. A scene with both an
animated card and a licensed still opens on the card, then moves to the still with a
slow push-in. When the audio department has a programme master (narration, music and
effects mixed), it is laid under the whole cut; otherwise the approved narration takes
and cues are placed exactly where the audio timeline put them.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import TYPE_CHECKING, Any

from app.audio.sfx import stem_key
from app.models import (
    AudioAsset,
    AudioNarration,
    AudioProject,
    AudioTimelineEntry,
    ScriptChapter,
    ScriptScene,
    VisualAsset,
    VisualProject,
)
from app.video.timeline import ClipSpec, TimelineDocument, TrackSpec, seconds_to_frames
from sqlalchemy import select

if TYPE_CHECKING:
    from app.video.workflow import VideoEditingService

CARD_SECONDS = 4.0
SHOT_SECONDS = 6.0
MIN_SCENE_SECONDS = 3.0
MOTIONS = ("zoom_in", "pan_right", "zoom_out", "pan_left")
_USABLE = {"approved", "draft", "ready"}


def _rank(asset: VisualAsset) -> tuple[int, str]:
    return (0 if asset.approval_status == "approved" else 1, str(asset.created_at or ""))


async def _resolve_links(service: VideoEditingService, project: Any) -> None:
    if project.visual_project_id and project.audio_project_id:
        return
    if project.script_version_id is None:
        return
    if project.visual_project_id is None:
        visual = await service.db.scalar(
            select(VisualProject).where(
                VisualProject.script_version_id == project.script_version_id
            )
        )
        if visual is not None:
            project.visual_project_id = visual.id
    if project.audio_project_id is None:
        audio = await service.db.scalar(
            select(AudioProject).where(AudioProject.script_version_id == project.script_version_id)
        )
        if audio is not None:
            project.audio_project_id = audio.id


async def auto_assemble(service: VideoEditingService, project_id: uuid.UUID) -> dict[str, Any]:
    project = await service.get_project(project_id, for_update=True)
    await _resolve_links(service, project)
    profile = dict(project.output_profile or {})
    fps_num = int(profile.get("fps_num") or service.settings.video_default_fps_num)
    fps_den = int(profile.get("fps_den") or service.settings.video_default_fps_den)

    def frames(seconds: float) -> int:
        return seconds_to_frames(max(seconds, 0.0), fps_num, fps_den)

    # Scene order_index restarts in every chapter, so order by chapter first.
    scenes = list(
        await service.db.scalars(
            select(ScriptScene)
            .join(ScriptChapter, ScriptChapter.id == ScriptScene.chapter_id)
            .where(ScriptScene.version_id == project.script_version_id)
            .order_by(ScriptChapter.order_index, ScriptScene.order_index)
        )
    )
    if not scenes:
        raise ValueError("The approved script has no scenes to assemble.")

    # ---- audio: where each scene's narration sits in time
    narration_windows: dict[str, list[float]] = {}
    spoken_end = 0.0  # when the last narration ends, whichever scene it belongs to
    audio_clips: list[tuple[str, ClipSpec]] = []
    master: AudioAsset | None = None
    audio_project = (
        await service.db.get(AudioProject, project.audio_project_id)
        if project.audio_project_id
        else None
    )
    if audio_project is not None:
        entries = list(
            await service.db.scalars(
                select(AudioTimelineEntry).where(
                    AudioTimelineEntry.audio_project_id == audio_project.id,
                    AudioTimelineEntry.status == "active",
                )
            )
        )
        asset_ids = [e.audio_asset_id for e in entries]
        if audio_project.master_asset_id:
            asset_ids.append(audio_project.master_asset_id)
        assets = {
            a.id: a
            for a in await service.db.scalars(
                select(AudioAsset).where(AudioAsset.id.in_(asset_ids or [uuid.uuid4()]))
            )
        }
        narrations = {
            n.id: n
            for n in await service.db.scalars(
                select(AudioNarration).where(AudioNarration.audio_project_id == audio_project.id)
            )
        }
        for entry in entries:
            asset = assets.get(entry.audio_asset_id)
            if asset is None:
                continue
            length = float(asset.duration_seconds or 0)
            start = float(entry.start_seconds or 0)
            end = float(entry.end_seconds) if entry.end_seconds is not None else start + length
            if entry.track_type == "narration":
                spoken_end = max(spoken_end, end)
            if entry.track_type == "narration" and entry.narration_id in narrations:
                narration = narrations[entry.narration_id]  # type: ignore[index]
                meta = dict(narration.generation_metadata or {})
                spans = meta.get("spans") if meta.get("full_take") else None
                if spans:
                    # One continuous take: share its length across scenes by word count.
                    total_words = sum(max(int(span.get("words") or 0), 1) for span in spans)
                    offset = start
                    for span in spans:
                        share = (end - start) * max(int(span.get("words") or 0), 1) / total_words
                        if span.get("scene_id"):
                            window = narration_windows.setdefault(
                                str(span["scene_id"]), [offset, offset + share]
                            )
                            window[0] = min(window[0], offset)
                            window[1] = max(window[1], offset + share)
                        offset += share
                elif narration.scene_id:
                    scene_key = str(narration.scene_id)
                    window = narration_windows.setdefault(scene_key, [start, end])
                    window[0], window[1] = min(window[0], start), max(window[1], end)
            if end <= start:
                continue
            kind = {"sound_effects": "sfx"}.get(entry.track_type, entry.track_type)
            audio_clips.append(
                (
                    kind,
                    ClipSpec(
                        id=f"audio-{entry.id}",
                        track_key=f"a-{kind}",
                        kind=kind,
                        source_kind="audio_asset",
                        source_uri=f"asset://{asset.id}",
                        source_asset_id=str(asset.id),
                        label=f"{entry.track_type} {entry.position}",
                        start_frame=frames(start),
                        end_frame=frames(end),
                        source_in_frame=0,
                        source_out_frame=max(frames(end - start), 1),
                        audio_gain_db=float(entry.gain_db or 0),
                        audio_fade_in_ms=int(float(entry.fade_in_seconds or 0) * 1000),
                        audio_fade_out_ms=int(float(entry.fade_out_seconds or 0) * 1000),
                        narration_id=str(entry.narration_id) if entry.narration_id else None,
                        cue_id=str(entry.cue_id) if entry.cue_id else None,
                    ),
                )
            )
        if audio_project.master_asset_id:
            master = assets.get(audio_project.master_asset_id)

    # ---- visuals per scene
    visuals: dict[str, list[VisualAsset]] = {}
    if project.visual_project_id:
        for asset in await service.db.scalars(
            select(VisualAsset).where(
                VisualAsset.visual_project_id == project.visual_project_id,
                VisualAsset.storage_key.is_not(None),
                VisualAsset.status.in_(list(_USABLE)),
            )
        ):
            if asset.script_scene_id:
                visuals.setdefault(str(asset.script_scene_id), []).append(asset)

    video_clips: list[ClipSpec] = []
    sound_events: list[dict[str, Any]] = []
    sound_moods: list[dict[str, Any]] = []
    chapter_drops: list[float] = []
    last_chapter: Any = None
    cursor = 0.0
    missing: list[str] = []
    for index, scene in enumerate(scenes):
        window = narration_windows.get(str(scene.id))
        if window:
            # The picture starts on frame one and each scene picks up where the last
            # ended, so a scene with nothing to show is covered by the one after it.
            start = cursor
            end = max(window[1], start + MIN_SCENE_SECONDS)
        else:
            start = cursor
            end = start + max(float(scene.estimated_duration_seconds or 0), MIN_SCENE_SECONDS)
        if index + 1 < len(scenes):
            nxt = narration_windows.get(str(scenes[index + 1].id))
            if nxt and nxt[0] > start + MIN_SCENE_SECONDS:
                end = nxt[0]
        options = sorted(visuals.get(str(scene.id), []), key=_rank)
        cards = [a for a in options if (a.content_type or "").startswith("image/gif")]
        stills = [
            a for a in options if (a.content_type or "").startswith("image/") and a not in cards
        ]
        moving = [a for a in options if (a.content_type or "").startswith("video/")]
        films = [
            a
            for a in moving
            if ((a.asset_metadata or {}).get("render_spec") or {}).get("template") == "origins"
        ]
        segments: list[tuple[VisualAsset, float, float]] = []
        span = end - start
        primary = stills[0] if stills else (moving[0] if moving else None)
        card = cards[0] if cards else None
        if films:
            # The scene film already carries the pictures, numbers and quotes for the whole
            # scene, so it plays alone, paced to the narration.
            segments = [(films[0], start, end)]
        elif card and primary and span > CARD_SECONDS + 2:
            segments = [(card, start, start + CARD_SECONDS), (primary, start + CARD_SECONDS, end)]
        elif primary or card:
            segments = [(primary or card, start, end)]  # type: ignore[list-item]
        else:
            missing.append(scene.title)
        # A still held for a long stretch reads as a slideshow. Cut it into shots of
        # about SHOT_SECONDS, rotating through the scene's stills and camera moves.
        shots: list[tuple[VisualAsset, float, float]] = []
        for asset, seg_start, seg_end in segments:
            length_s = seg_end - seg_start
            if asset in stills and length_s > SHOT_SECONDS * 1.6:
                count = max(2, round(length_s / SHOT_SECONDS))
                step = length_s / count
                at = stills.index(asset)
                for n in range(count):
                    shots.append(
                        (
                            stills[(at + n) % len(stills)],
                            seg_start + n * step,
                            seg_end if n == count - 1 else seg_start + (n + 1) * step,
                        )
                    )
            else:
                shots.append((asset, seg_start, seg_end))
        segments = shots
        for asset, seg_start, seg_end in segments:
            is_still = (asset.content_type or "").startswith("image/") and asset not in cards
            length = frames(seg_end - seg_start)
            is_film = asset in films
            film_frames = frames(float(asset.duration_seconds or 0)) if is_film else 0
            rate = min(max(film_frames / length, 0.6), 1.5) if film_frames and length else 1.0
            if is_film:
                # Every visual action in the film names its sound; place each on the
                # programme clock so the effect lands on the frame it belongs to.
                meta = dict(asset.asset_metadata or {})
                result = dict(meta.get("render_result") or {})
                for event in result.get("events") or []:
                    at = seg_start + float(event.get("t") or 0) / rate
                    if at < seg_end - 0.05:
                        sound_events.append({"t": round(at, 3), "sfx": str(event.get("sfx"))})
                mood = str((meta.get("render_spec") or {}).get("music_mood") or "ambient")
                # Three scenes running on the same bed is wallpaper: the third rests.
                if len(sound_moods) >= 2 and all(m["mood"] == mood for m in sound_moods[-2:]):
                    mood = "none"
                sound_moods.append(
                    {"start": round(seg_start, 3), "end": round(seg_end, 3), "mood": mood}
                )
            if last_chapter is not None and scene.chapter_id != last_chapter:
                chapter_drops.append(round(seg_start, 3))
            last_chapter = scene.chapter_id
            video_clips.append(
                ClipSpec(
                    id=f"scene-{scene.id}-{asset.id}-{len(video_clips)}",
                    track_key="v-main",
                    kind="video",
                    source_kind="image" if is_still else "visual_asset",
                    source_uri=f"asset://{asset.id}",
                    source_asset_id=str(asset.id),
                    label=scene.title[:120],
                    start_frame=frames(seg_start),
                    end_frame=frames(seg_start) + length,
                    source_in_frame=0,
                    source_out_frame=min(int(length * rate), film_frames) if is_film else length,
                    playback_rate=rate,
                    transform={"motion": MOTIONS[len(video_clips) % len(MOTIONS)]}
                    if is_still
                    else {},
                    scene_id=str(scene.id),
                    chapter_id=str(scene.chapter_id),
                    metadata={
                        "loop": asset in cards,
                        "hold": is_film,
                        "style": "origins" if is_film else None,
                        "autopilot": True,
                    },
                )
            )
        cursor = end if segments else cursor
    if not video_clips:
        raise ValueError(
            "No rendered visuals yet. Run the visual autopilot and wait for the scenes to render."
        )
    # Close tiny gaps so the cut is continuous.
    for previous, current in zip(video_clips, video_clips[1:], strict=False):
        if current.start_frame != previous.end_frame:
            previous.end_frame = current.start_frame
            previous.source_out_frame = previous.end_frame - previous.start_frame
    # The picture runs until the narrator has finished. When the last scene has no
    # visuals, or narration carries on past it, the last shot stays up to the end
    # instead of the picture stopping short of the voice (which fails the render).
    last = video_clips[-1]
    programme_end = frames(spoken_end)
    if programme_end > last.end_frame:
        held = round((programme_end - last.end_frame) * fps_den / fps_num, 2)
        last.end_frame = programme_end
        if last.source_kind == "image" or last.metadata.get("loop"):
            last.source_out_frame = last.end_frame - last.start_frame
        else:
            last.metadata["hold"] = True
        missing.append(f"(last shot held {held}s to the end of the narration)")

    # Editorial transitions: open from black, dissolve between chapters, close to black.
    # Scene changes inside a chapter stay as straight cuts so the pace holds.
    fade = max(frames(0.5), 1)
    video_clips[0].transition_in = {"kind": "fade_from_black", "duration_frames": fade}
    video_clips[-1].transition_out = {"kind": "fade_to_black", "duration_frames": fade}
    dissolves = 0
    for previous, current in zip(video_clips, video_clips[1:], strict=False):
        holds = previous.source_kind == "image" or bool(previous.metadata.get("loop"))
        long_enough = (
            min(previous.end_frame - previous.start_frame, current.end_frame - current.start_frame)
            > fade * 4
        )
        if previous.chapter_id != current.chapter_id and holds and long_enough:
            previous.end_frame += fade
            previous.source_out_frame += fade
            previous.transition_out = {"kind": "dissolve", "duration_frames": fade}
            dissolves += 1

    tracks = [TrackSpec(track_key="v-main", kind="video", label="Scenes", order_index=0)]
    tracks[0].clips = video_clips
    total_frames = video_clips[-1].end_frame
    if master is not None and master.duration_seconds:
        master_frames = min(frames(float(master.duration_seconds)), max(total_frames, 1))
        mix_track = TrackSpec(
            track_key="a-master", kind="narration", label="Programme mix", order_index=1
        )
        mix_track.clips = [
            ClipSpec(
                id=f"master-{master.id}",
                track_key="a-master",
                kind="narration",
                source_kind="audio_asset",
                source_uri=f"asset://{master.id}",
                source_asset_id=str(master.id),
                label="Programme mix (narration, music, effects)",
                start_frame=0,
                end_frame=master_frames,
                source_in_frame=0,
                source_out_frame=master_frames,
            )
        ]
        tracks.append(mix_track)
        audio_source = "programme_mix"
    else:
        by_kind: dict[str, TrackSpec] = {}
        for kind, clip in audio_clips:
            if clip.start_frame >= total_frames:
                continue
            clip.end_frame = min(clip.end_frame, total_frames)
            clip.source_out_frame = clip.end_frame - clip.start_frame
            if clip.end_frame <= clip.start_frame:
                continue
            track = by_kind.setdefault(
                kind,
                TrackSpec(
                    track_key=f"a-{kind}",
                    kind=kind,
                    label=kind.replace("_", " ").title(),
                    order_index=len(by_kind) + 1,
                ),
            )
            track.clips.append(clip)
        tracks.extend(by_kind.values())
        audio_source = "approved_takes" if by_kind else "none"

    # Sound design: one stem with every effect on its frame. When the audio stage has no
    # music of its own, the stem also carries the built-in bed, ducked under the narrator.
    has_music = any(kind == "music" for kind, _ in audio_clips)
    if sound_events or (sound_moods and not has_music):
        recipe = {
            "duration": round(total_frames * fps_den / fps_num, 3),
            "events": sound_events,
            "moods": sound_moods,
            "narration": [[round(w[0], 3), round(w[1], 3)] for w in narration_windows.values()],
            "drops": chapter_drops,
            "with_bed": not has_music,
            # The video's own number: its keys and effect takes differ from other videos'.
            "seed": int(hashlib.sha256(str(project.id).encode()).hexdigest()[:6], 16) % 997,
        }
        design = TrackSpec(
            track_key="a-design", kind="sfx", label="Sound design", order_index=len(tracks) + 1
        )
        design.clips = [
            ClipSpec(
                id="sound-design",
                track_key="a-design",
                kind="sfx",
                source_kind="generated_audio",
                source_uri=f"builtin://sound-design/{stem_key(recipe)}",
                source_asset_id=None,
                label="Sound design (effects on picture, music bed)",
                start_frame=0,
                end_frame=total_frames,
                source_in_frame=0,
                source_out_frame=total_frames,
                metadata={"recipe": recipe, "autopilot": True},
            )
        ]
        tracks.append(design)

    document = TimelineDocument(
        fps_num=fps_num,
        fps_den=fps_den,
        width=int(profile.get("width") or service.settings.video_default_width),
        height=int(profile.get("height") or service.settings.video_default_height),
        tracks=tracks,
        metadata={"assembled_by": "video_autopilot"},
    )
    version = await service._persist_document(
        project,
        document,
        note="First cut assembled by the video autopilot from approved inputs.",
        actor="autopilot",
        status="validated",
    )
    project.active_timeline_version_id = version.id
    await service.db.commit()
    return {
        "chapter_dissolves": dissolves,
        "sound_effects": len(sound_events),
        "built_in_music_bed": bool(sound_moods) and not has_music,
        "project_id": str(project.id),
        "version_id": str(version.id),
        "scene_clips": len(video_clips),
        "duration_seconds": round(total_frames * fps_den / fps_num, 2),
        "audio_source": audio_source,
        "scenes_without_visuals": missing[:20],
        "renderable": bool((version.compile_report or {}).get("renderable")),
    }


async def auto_produce(service: VideoEditingService, project_id: uuid.UUID) -> dict[str, Any]:
    """Assemble the cut, caption it from the narration, and start the final render."""
    result = await auto_assemble(service, project_id)
    notes: list[str] = []
    try:
        subtitles = await service.generate_subtitles(project_id, actor="autopilot")
        result["subtitle_segments"] = len(subtitles.get("segments") or [])
    except Exception as exc:
        result["subtitle_segments"] = 0
        notes.append(f"Subtitles were skipped: {exc}")
    render_scope = None
    for scope in ("final", "preview"):
        try:
            queued = await service.enqueue_render(project_id, {"scope": scope}, actor="autopilot")
            render_scope = scope
            result["render_job_id"] = str((queued.get("job") or {}).get("id") or "")
            break
        except Exception as exc:
            notes.append(f"The {scope} render could not start: {exc}")
    result["render_scope"] = render_scope
    result["notes"] = notes[:8]
    return result
