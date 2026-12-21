"""The long videos the Short-Form Studio can clip: finished films and uploaded videos.

A film finished in the Production Studio is already a clip source (its handoff registers
the final file, the timeline and the spoken subtitles). An uploaded video has none of
that, so it is given the same shape here: the file is stored as the video's final output,
and its speech is transcribed in the background into subtitle segments. From then on the
clipping pipeline treats both kinds identically.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import subprocess
import tempfile
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.models.shorts import ShortFormProject
from app.models.video import (
    VideoProject,
    VideoRenderJob,
    VideoRenderOutput,
    VideoSubtitleSegment,
    VideoSubtitleTrack,
    VideoTimelineVersion,
)
from app.shorts.errors import ShortsWorkflowError
from app.video.processing import FFmpegVideoProcessor, VideoProcessingError
from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = logging.getLogger(__name__)

EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
FPS = 30
# An uploaded video has no chapters of its own; equal parts keep clips spread across it.
PART_SECONDS = 90.0
MIN_SPOKEN_SENTENCES = 3

# Transcriptions running in this process, by video (strong references keep them alive).
_PREPARING: dict[uuid.UUID, asyncio.Task[None]] = {}
_WHISPER: dict[str, Any] = {"model": None}


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _invalid(message: str) -> ShortsWorkflowError:
    return ShortsWorkflowError(message, status_code=400, code="invalid_upload")


def transcribe(path: Path, ffmpeg: str) -> list[dict[str, Any]]:
    """The spoken sentences of a video with their times (speech recognition, English)."""
    import numpy as np
    from faster_whisper import WhisperModel  # type: ignore[import-not-found]

    with tempfile.TemporaryDirectory() as folder:
        raw = Path(folder) / "speech.raw"
        done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            [ffmpeg, "-v", "error", "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000",
             "-f", "f32le", str(raw)],
            capture_output=True,
            timeout=1800,
            check=False,
        )
        if done.returncode != 0 or not raw.is_file() or raw.stat().st_size == 0:
            raise RuntimeError("The video has no sound that could be read.")
        audio = np.fromfile(raw, dtype=np.float32)
    if _WHISPER["model"] is None:
        _WHISPER["model"] = WhisperModel(
            "base.en",
            device="cpu",
            compute_type="int8",
            download_root=os.environ.get("WHISPER_MODEL_DIR") or None,
        )
    segments, _ = _WHISPER["model"].transcribe(audio, word_timestamps=True, vad_filter=True)
    words = [
        {"word": w.word.strip(), "start": float(w.start), "end": float(w.end)}
        for segment in segments
        for w in (segment.words or [])
        if w.word.strip()
    ]
    return sentences_from_words(words)


def sentences_from_words(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group timed words into sentences (closing punctuation, a long pause, or 32 words)."""
    rows: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []

    def close() -> None:
        if current:
            rows.append(
                {
                    "text": " ".join(w["word"] for w in current),
                    "start": current[0]["start"],
                    "end": max(current[-1]["end"], current[0]["start"] + 0.05),
                    "words": list(current),
                }
            )
            current.clear()

    for word in words:
        if current and float(word["start"]) - float(current[-1]["end"]) > 1.2:
            close()
        current.append(word)
        if re.search(r"[.!?][\"')\]]*$", str(word["word"])) or len(current) >= 32:
            close()
    close()
    return rows


class ClipSources:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        processor: FFmpegVideoProcessor,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.processor = processor
        self.root = Path(settings.video_storage_root)

    # ------------------------------------------------------------------ list

    async def list(self) -> list[dict[str, Any]]:
        """Every long video that has a finished file, newest first."""
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    select(VideoProject, VideoRenderOutput)
                    .join(VideoRenderJob, VideoRenderJob.video_project_id == VideoProject.id)
                    .join(VideoRenderOutput, VideoRenderOutput.render_job_id == VideoRenderJob.id)
                    .where(VideoRenderJob.job_type == "final", VideoRenderJob.status == "completed")
                    .order_by(VideoProject.created_at.desc(), VideoRenderOutput.created_at.desc())
                )
            ).all()
            shorts = {
                row.video_project_id: row
                for row in (
                    await session.scalars(
                        select(ShortFormProject).order_by(ShortFormProject.created_at.desc())
                    )
                ).all()
            }
            ready = set(
                (
                    await session.scalars(
                        select(VideoTimelineVersion.video_project_id)
                        .join(
                            VideoSubtitleTrack,
                            VideoSubtitleTrack.timeline_version_id == VideoTimelineVersion.id,
                        )
                        .where(VideoTimelineVersion.status.in_(["approved", "validated"]))
                    )
                ).all()
            )
        out: list[dict[str, Any]] = []
        seen: set[uuid.UUID] = set()
        for project, output in rows:
            if project.id in seen:
                continue
            seen.add(project.id)
            out.append(self._out(project, output, project.id in ready, shorts.get(project.id)))
        return out

    def _out(
        self,
        project: VideoProject,
        output: VideoRenderOutput | None,
        has_speech: bool,
        short_form: ShortFormProject | None,
    ) -> dict[str, Any]:
        meta = dict(project.project_metadata or {})
        intake = dict(meta.get("intake") or {})
        uploaded = meta.get("origin") == "upload"
        if has_speech:
            status, detail = "ready", ""
        elif uploaded and intake.get("status") == "failed":
            status, detail = "failed", str(intake.get("message") or "The speech could not be read.")
        elif uploaded and project.id in _PREPARING and not _PREPARING[project.id].done():
            status, detail = "preparing", "Listening to the video to find its best moments."
        elif uploaded:
            status, detail = "interrupted", "Getting this video ready was interrupted."
        else:
            status, detail = "failed", "This film has no spoken subtitles to cut from."
        return {
            "video_project_id": project.id,
            "title": project.title,
            "origin": "upload" if uploaded else "studio",
            "status": status,
            "detail": detail,
            "duration_seconds": output.duration_seconds if output else None,
            "width": output.width if output else None,
            "height": output.height if output else None,
            "short_project_id": short_form.id if short_form else None,
            "created_at": project.created_at,
        }

    # ---------------------------------------------------------------- upload

    async def register_upload(
        self, *, title: str, filename: str, chunks: AsyncIterator[bytes]
    ) -> dict[str, Any]:
        """Stream an uploaded long video to storage and start reading its speech."""
        ext = Path(filename).suffix.lower()
        if ext not in EXTENSIONS:
            raise _invalid("Upload a video file (mp4, mov, mkv, webm or m4v).")
        project_id, job_id = uuid.uuid4(), uuid.uuid4()
        storage_key = f"{project_id}/upload/{job_id}/source{ext}"
        target = self.root / storage_key
        target.parent.mkdir(parents=True, exist_ok=True)
        digest, size = hashlib.sha256(), 0
        try:
            with target.open("wb") as handle:
                async for chunk in chunks:
                    size += len(chunk)
                    if size > self.settings.shorts_max_upload_bytes:
                        raise _invalid("The video is larger than the upload limit.")
                    digest.update(chunk)
                    handle.write(chunk)
            if size == 0:
                raise _invalid("The upload was empty.")
            probe = await asyncio.to_thread(self.processor.probe, target)
            video, audio = probe.get("video"), probe.get("audio")
            if not video:
                raise _invalid("The file has no picture: upload a video.")
            if not audio:
                raise _invalid("The video has no sound, so there is no speech to cut clips from.")
        except VideoProcessingError as exc:
            target.unlink(missing_ok=True)
            raise _invalid(f"The file could not be read as a video: {exc}") from None
        except ShortsWorkflowError:
            target.unlink(missing_ok=True)
            raise
        now = _now()
        name = (title or Path(filename).stem).strip()[:500] or "Uploaded video"
        project = VideoProject(
            id=project_id,
            title=name,
            status="approved",
            project_metadata={
                "origin": "upload",
                "filename": filename[:255],
                "intake": {"status": "preparing"},
            },
        )
        job = VideoRenderJob(
            id=job_id,
            video_project_id=project_id,
            job_type="final",
            status="completed",
            progress=1.0,
            requested_by="upload",
            config={"origin": "upload"},
            result={},
            started_at=now,
            completed_at=now,
        )
        output = VideoRenderOutput(
            id=uuid.uuid4(),
            render_job_id=job_id,
            video_project_id=project_id,
            output_kind="master",
            storage_key=storage_key,
            content_type="video/mp4" if ext in {".mp4", ".m4v"} else "application/octet-stream",
            size_bytes=size,
            sha256=digest.hexdigest(),
            duration_seconds=probe.get("duration_seconds"),
            width=video.get("width"),
            height=video.get("height"),
            fps=video.get("fps"),
            video_codec=video.get("codec"),
            audio_codec=audio.get("codec"),
            validated=True,
            validation_report={"origin": "upload_probe"},
        )
        async with self.session_factory() as session:
            session.add(project)
            await session.flush()
            session.add(job)
            await session.flush()
            session.add(output)
            await session.commit()
            await session.refresh(project)
            await session.refresh(output)
            out = self._out(project, output, False, None)
        self.start_preparing(project_id)
        out["status"] = "preparing"
        out["detail"] = "Listening to the video to find its best moments."
        return out

    def start_preparing(self, video_project_id: uuid.UUID) -> None:
        """Read the video's speech in the background (minutes for a long video)."""
        running = _PREPARING.get(video_project_id)
        if running is not None and not running.done():
            return

        async def work() -> None:
            try:
                await self.prepare(video_project_id)
            except Exception:  # noqa: BLE001 - recorded on the video by prepare
                logger.exception("shorts_source_prepare_failed")
            finally:
                _PREPARING.pop(video_project_id, None)

        _PREPARING[video_project_id] = asyncio.create_task(work())

    async def retry(self, video_project_id: uuid.UUID) -> dict[str, Any]:
        async with self.session_factory() as session:
            project = await session.get(VideoProject, video_project_id)
            if project is None or (project.project_metadata or {}).get("origin") != "upload":
                raise ShortsWorkflowError(
                    "Uploaded video not found.", status_code=404, code="not_found"
                )
            project.project_metadata = {
                **dict(project.project_metadata or {}),
                "intake": {"status": "preparing"},
            }
            await session.commit()
        self.start_preparing(video_project_id)
        return {"video_project_id": video_project_id, "status": "preparing"}

    async def delete_upload(self, video_project_id: uuid.UUID) -> dict[str, Any]:
        """Delete an uploaded long video: its file, its transcript and every short-form
        project, candidate and clip cut from it. Films made in the Production Studio are
        not deleted here."""
        from app.models.shorts import ShortDiscoveryRun, ShortRenderJob

        busy = {"queued", "running"}
        async with self.session_factory() as session:
            project = await session.get(VideoProject, video_project_id)
            if project is None or (project.project_metadata or {}).get("origin") != "upload":
                raise ShortsWorkflowError(
                    "Uploaded video not found.", status_code=404, code="not_found"
                )
            short_ids = list(
                (
                    await session.scalars(
                        select(ShortFormProject.id).where(
                            ShortFormProject.video_project_id == video_project_id
                        )
                    )
                ).all()
            )
            if short_ids:
                working = await session.scalar(
                    select(ShortDiscoveryRun.id)
                    .where(
                        ShortDiscoveryRun.short_project_id.in_(short_ids),
                        ShortDiscoveryRun.status.in_(busy),
                    )
                    .limit(1)
                ) or await session.scalar(
                    select(ShortRenderJob.id)
                    .where(
                        ShortRenderJob.short_project_id.in_(short_ids),
                        ShortRenderJob.status.in_(busy),
                    )
                    .limit(1)
                )
                if working is not None:
                    raise ShortsWorkflowError(
                        "Clips are still being made from this video. Delete it when they finish.",
                        status_code=409,
                        code="source_busy",
                    )
            title = project.title
            # Every table that hangs off a video or a short-form project cascades in the
            # database, so one delete removes the transcript, timelines, outputs and clips.
            for short_id in short_ids:
                await session.execute(
                    sa_delete(ShortFormProject).where(ShortFormProject.id == short_id)
                )
            await session.execute(
                sa_delete(VideoProject).where(VideoProject.id == video_project_id)
            )
            await session.commit()
        running = _PREPARING.pop(video_project_id, None)
        if running is not None and not running.done():
            running.cancel()
        await asyncio.to_thread(
            self._remove_files, video_project_id, [str(i) for i in short_ids]
        )
        return {"deleted": str(video_project_id), "title": title, "short_projects": len(short_ids)}

    def _remove_files(self, video_project_id: uuid.UUID, short_ids: list[str]) -> None:
        import shutil

        roots = [
            (self.root.resolve(), [str(video_project_id)]),
            (Path(self.settings.shorts_storage_root).resolve(), short_ids),
        ]
        for root, names in roots:
            for name in names:
                folder = (root / name).resolve()
                if name and folder.is_relative_to(root) and folder != root:
                    shutil.rmtree(folder, ignore_errors=True)

    async def prepare(self, video_project_id: uuid.UUID) -> None:
        """Transcribe an uploaded video and give it the timeline the clipper reads."""
        async with self.session_factory() as session:
            output = await session.scalar(
                select(VideoRenderOutput)
                .where(VideoRenderOutput.video_project_id == video_project_id)
                .order_by(VideoRenderOutput.created_at.desc())
                .limit(1)
            )
            if output is None:
                return
            path = self.root / output.storage_key
            seconds = float(output.duration_seconds or 0)
            width, height = int(output.width or 1920), int(output.height or 1080)
        try:
            ffmpeg = self.processor._require_ffmpeg()  # noqa: SLF001 - shared FFmpeg foundation
            rows = await asyncio.to_thread(transcribe, path, ffmpeg)
            if len(rows) < MIN_SPOKEN_SENTENCES:
                raise RuntimeError(
                    "Too little clear English speech was heard in this video to cut clips from."
                )
        except Exception as exc:  # noqa: BLE001 - shown to the user on the video
            message = str(exc) if isinstance(exc, RuntimeError) else (
                "The speech in this video could not be read."
            )
            logger.warning("shorts_source_transcription_failed: %s", type(exc).__name__)
            await self._mark(video_project_id, {"status": "failed", "message": message[:400]})
            return
        async with self.session_factory() as session:
            project = await session.get(VideoProject, video_project_id)
            if project is None:
                return
            await write_timeline(
                session, project, rows, seconds=seconds, width=width, height=height
            )
            project.project_metadata = {
                **dict(project.project_metadata or {}),
                "intake": {"status": "ready", "sentences": len(rows)},
            }
            await session.commit()

    async def _mark(self, video_project_id: uuid.UUID, intake: dict[str, Any]) -> None:
        async with self.session_factory() as session:
            project = await session.get(VideoProject, video_project_id)
            if project is None:
                return
            project.project_metadata = {**dict(project.project_metadata or {}), "intake": intake}
            await session.commit()


async def write_timeline(
    session: AsyncSession,
    project: VideoProject,
    rows: list[dict[str, Any]],
    *,
    seconds: float,
    width: int,
    height: int,
) -> VideoTimelineVersion:
    """The validated timeline and spoken subtitle track of an uploaded video."""
    seconds = max(seconds, max((float(r["end"]) for r in rows), default=0.0))
    frames = int(round(seconds * FPS))
    parts = max(1, int(seconds // PART_SECONDS) + (1 if seconds % PART_SECONDS > 20 else 0))
    span = frames / parts if parts else frames
    previous = await session.scalar(
        select(VideoTimelineVersion.version_number)
        .where(VideoTimelineVersion.video_project_id == project.id)
        .order_by(VideoTimelineVersion.version_number.desc())
        .limit(1)
    )
    timeline = VideoTimelineVersion(
        id=uuid.uuid4(),
        video_project_id=project.id,
        version_number=int(previous or 0) + 1,
        status="validated",
        fps_num=FPS,
        fps_den=1,
        time_base_num=1,
        time_base_den=FPS,
        width=width,
        height=height,
        duration_frames=frames,
        document={
            "origin": "upload",
            "tracks": [],
            "chapters": [
                {
                    "title": f"Part {n + 1}",
                    "order_index": n,
                    "start_frame": int(round(n * span)),
                    "end_frame": frames if n + 1 == parts else int(round((n + 1) * span)),
                }
                for n in range(parts)
            ],
        },
        created_by="upload",
        note="Transcribed from an uploaded video.",
        approved_at=_now(),
    )
    session.add(timeline)
    await session.flush()
    project.active_timeline_version_id = timeline.id
    track = VideoSubtitleTrack(
        id=uuid.uuid4(), timeline_version_id=timeline.id, label="Speech (recognised)"
    )
    session.add(track)
    await session.flush()
    for order, row in enumerate(rows):
        start = int(round(float(row["start"]) * FPS))
        session.add(
            VideoSubtitleSegment(
                id=uuid.uuid4(),
                subtitle_track_id=track.id,
                start_frame=start,
                end_frame=max(int(round(float(row["end"]) * FPS)), start + 1),
                text=str(row["text"]),
                source="alignment",
                order_index=order,
                segment_metadata={
                    "sentence": order,
                    "word_timings": [
                        {
                            "word": str(w["word"]),
                            "start_frame": int(round(float(w["start"]) * FPS)),
                            "end_frame": int(round(float(w["end"]) * FPS)),
                        }
                        for w in row.get("words") or []
                    ],
                },
            )
        )
    return timeline
