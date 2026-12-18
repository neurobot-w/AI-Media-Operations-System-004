"""Reference intelligence service: uploads, durable analysis jobs, style profiles.

Storage layout under ``reference_storage_root``::

    videos/<video_id>/source.<ext>          the uploaded reference (never served as footage)
    jobs/<job_id>/...                       every artifact the analysis wrote

Profiles are versioned rows. Editing a profile creates a new draft version;
only approved versions drive production. A visual project uses its assigned
profile (with overrides) or else the default approved profile; with neither it
renders in the unchanged house style.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import re
import shutil
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import and_, or_, select, update

from app.core.config import Settings
from app.database.engine import Database
from app.models import (
    ProjectStyleAssignment,
    ReferenceAnalysisJob,
    ReferenceVideo,
    StyleProfile,
    VisualProject,
)
from app.models.reference import WorkerHeartbeat
from app.reference import analyzer as az
from app.reference import pipeline
from app.reference import profile as profiles

BUNDLED = Path(__file__).with_name("data")
ARTIFACT_FILES = {
    "reference_manifest.json",
    "frame_observations.jsonl",
    "shots.csv",
    "shots.json",
    "transitions.json",
    "transcript_words.json",
    "screen_text.jsonl",
    "audio_events.jsonl",
    "av_synchronization.json",
    "reference_style_bible.md",
    "documentary_style_profile.yaml",
    "timeline.png",
    "reference_shots.json",
    "reference_transcript.json",
    "reference_audio_events.json",
    "reference_av_timeline.json",
}
_SAFE = re.compile(r"^[A-Za-z0-9_.-]+$")


logger = logging.getLogger(__name__)


class ReferenceNotFound(LookupError):
    pass


class ReferenceConflict(ValueError):
    pass


def utc_now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _iso(value: datetime | None) -> str | None:
    value = _aware(value)
    return value.isoformat() if value else None


def deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def video_out(video: ReferenceVideo) -> dict[str, Any]:
    return {
        "id": str(video.id),
        "title": video.title,
        "source_url": video.source_url,
        "input_kind": video.input_kind,
        "sha256": video.sha256,
        "size_bytes": video.size_bytes,
        "probe": video.probe,
        "url_offset_seconds": video.url_offset_seconds,
        "usage_note": video.usage_note,
        "created_at": _iso(video.created_at),
    }


# The ten stages a reference passes through, with the share of the work each one is.
# Progress inside a stage comes from real counts (frames decoded, audio seconds
# transcribed); stages whose length cannot be known ahead are weighted.
STAGES: tuple[tuple[str, str, float], ...] = (
    ("probe", "Reading media metadata", 0.02),
    ("validate", "Validating video and audio", 0.03),
    ("frames", "Extracting visual frames", 0.40),
    ("shots", "Detecting shots and scenes", 0.05),
    ("captions", "Analysing visual style", 0.14),
    ("transcript", "Transcribing narration", 0.18),
    ("audio", "Analysing music and sound effects", 0.08),
    ("sync", "Aligning audio and visuals", 0.04),
    ("profile", "Creating the style profile", 0.03),
    ("save", "Saving and validating final analysis artifacts", 0.03),
)


def overall_progress(stage: str, fraction: float) -> tuple[str, float]:
    """Map a stage key and its own 0..1 fraction to (label, overall 0..1)."""
    done = 0.0
    for key, label, weight in STAGES:
        if key == stage:
            return label, round(done + weight * max(0.0, min(fraction, 1.0)), 4)
        done += weight
    return stage, 0.0


def display_state(job: ReferenceAnalysisJob) -> str:
    """The state the dashboard shows; upload states live on the browser side."""
    if job.status == "queued":
        return "retry_pending" if job.attempt_count else "analysis_queued"
    return {
        "running": "analysis_running",
        "succeeded": "completed",
        "failed": "analysis_failed",
        "cancelled": "cancelled",
    }.get(job.status, job.status)


def job_out(job: ReferenceAnalysisJob) -> dict[str, Any]:
    return {
        "id": str(job.id),
        "state": display_state(job),
        "locked_by": job.locked_by,
        "next_attempt_at": _iso(job.available_at) if job.status == "queued" else None,
        "reference_video_id": str(job.reference_video_id),
        "status": job.status,
        "stage": job.stage,
        "progress": round(job.progress, 3),
        "start_seconds": job.start_seconds,
        "end_seconds": job.end_seconds,
        "options": job.options,
        "summary": job.summary,
        "analyzer_version": job.analyzer_version,
        "attempt_count": job.attempt_count,
        "max_attempts": job.max_attempts,
        "cancel_requested": job.cancel_requested,
        "error_category": job.error_category,
        "error_message": job.error_message,
        "created_at": _iso(job.created_at),
        "started_at": _iso(job.started_at),
        "completed_at": _iso(job.completed_at),
    }


def profile_out(row: StyleProfile, *, full: bool = True) -> dict[str, Any]:
    out = {
        "id": str(row.id),
        "name": row.name,
        "version": row.version,
        "status": row.status,
        "is_default": row.is_default,
        "parent_id": str(row.parent_id) if row.parent_id else None,
        "analysis_job_id": str(row.analysis_job_id) if row.analysis_job_id else None,
        "notes": row.notes,
        "approved_at": _iso(row.approved_at),
        "created_at": _iso(row.created_at),
    }
    if full:
        out["profile"] = row.profile
    return out


class ReferenceService:
    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings
        self.root = Path(settings.reference_storage_root)

    # ------------------------------------------------------------------ storage

    def job_dir(self, job_id: uuid.UUID | str) -> Path:
        return self.root / "jobs" / str(job_id)

    async def register_upload(
        self,
        *,
        title: str,
        filename: str,
        chunks: AsyncIterator[bytes],
        source_url: str | None = None,
        url_offset_seconds: float = 0.0,
    ) -> dict[str, Any]:
        """Stream an upload to disk (never whole in memory), hash it and probe it."""
        video_id = uuid.uuid4()
        ext = Path(filename).suffix.lower()
        if ext not in {".mp4", ".mov", ".mkv", ".webm", ".m4v"}:
            raise ValueError("Upload a video file (mp4, mov, mkv, webm or m4v).")
        folder = self.root / "videos" / str(video_id)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"source{ext}"
        digest = hashlib.sha256()
        size = 0
        try:
            with target.open("wb") as handle:
                async for chunk in chunks:
                    size += len(chunk)
                    if size > self.settings.reference_max_upload_bytes:
                        raise ValueError("The reference upload exceeds the size limit.")
                    digest.update(chunk)
                    handle.write(chunk)
            if size == 0:
                raise ValueError("The upload was empty.")
            probe = az.probe(target)
        except (ValueError, RuntimeError, OSError) as exc:
            target.unlink(missing_ok=True)
            raise ValueError(f"The file could not be read as a video: {exc}") from None
        if not probe.get("video"):
            target.unlink(missing_ok=True)
            raise ValueError("The file has no video stream.")
        row = ReferenceVideo(
            id=video_id,
            title=title[:240] or filename[:240],
            source_url=(source_url or None),
            input_kind="video",
            storage_key=str(target.relative_to(self.root)),
            sha256=digest.hexdigest(),
            size_bytes=size,
            probe=probe,
            url_offset_seconds=float(url_offset_seconds or 0.0),
        )
        async with self.database.session_factory() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
        out = video_out(row)
        out["storage"] = await self.mirror_source(row.storage_key, size)
        return out

    async def list_videos(self) -> list[dict[str, Any]]:
        async with self.database.session_factory() as session:
            rows = (
                await session.scalars(
                    select(ReferenceVideo).order_by(ReferenceVideo.created_at.desc()).limit(100)
                )
            ).all()
        return [video_out(r) for r in rows]

    async def _video(self, session: Any, video_id: uuid.UUID) -> ReferenceVideo:
        row = await session.get(ReferenceVideo, video_id)
        if row is None:
            raise ReferenceNotFound("Reference video not found.")
        return row

    # --------------------------------------------------------------------- jobs

    async def enqueue_analysis(
        self,
        video_id: uuid.UUID,
        *,
        start: float = 0.0,
        end: float | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            video = await self._video(session, video_id)
            # One analysis per reference and interval at a time: a double click or a
            # retried request returns the job that is already waiting or running.
            active = (
                await session.scalars(
                    select(ReferenceAnalysisJob).where(
                        ReferenceAnalysisJob.reference_video_id == video_id,
                        ReferenceAnalysisJob.status.in_(("queued", "running")),
                    )
                )
            ).all()
            for existing in active:
                if abs(existing.start_seconds - float(start)) < 0.01 and (
                    existing.end_seconds == (float(end) if end is not None else None)
                ):
                    return job_out(existing)
            if video.input_kind != "video":
                raise ReferenceConflict("Only uploaded videos can be re-analysed.")
            duration = float((video.probe or {}).get("duration_seconds") or 0)
            if start < 0 or (end is not None and end <= start):
                raise ValueError("The interval must have a positive length.")
            if duration and start >= duration:
                raise ValueError("The interval starts after the end of the video.")
            job = ReferenceAnalysisJob(
                reference_video_id=video.id,
                start_seconds=float(start),
                end_seconds=float(end) if end is not None else None,
                options={
                    "ocr": bool((options or {}).get("ocr", True)),
                    "transcript": bool((options or {}).get("transcript", True)),
                    "profile_name": str((options or {}).get("profile_name") or "")[:120],
                    "source_url": video.source_url,
                    "url_offset_seconds": video.url_offset_seconds,
                },
                available_at=utc_now(),
                max_attempts=self.settings.reference_max_attempts,
            )
            session.add(job)
            await session.commit()
            await session.refresh(job)
            return job_out(job)

    async def list_jobs(self, video_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
        async with self.database.session_factory() as session:
            query = select(ReferenceAnalysisJob).order_by(ReferenceAnalysisJob.created_at.desc())
            if video_id:
                query = query.where(ReferenceAnalysisJob.reference_video_id == video_id)
            rows = (await session.scalars(query.limit(100))).all()
        return [job_out(r) for r in rows]

    async def get_job(self, job_id: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            job = await session.get(ReferenceAnalysisJob, job_id)
            if job is None:
                raise ReferenceNotFound("Analysis job not found.")
            return job_out(job)

    async def cancel_job(self, job_id: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            job = await session.get(ReferenceAnalysisJob, job_id)
            if job is None:
                raise ReferenceNotFound("Analysis job not found.")
            if job.status in {"succeeded", "failed", "cancelled"}:
                raise ReferenceConflict(f"The job already {job.status}.")
            job.cancel_requested = True
            if job.status == "queued":
                job.status = "cancelled"
                job.stage = "cancelled"
                job.completed_at = utc_now()
            job.updated_at = utc_now()
            await session.commit()
            return job_out(job)

    async def retry_job(self, job_id: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            job = await session.get(ReferenceAnalysisJob, job_id)
            if job is None:
                raise ReferenceNotFound("Analysis job not found.")
            if job.status not in {"failed", "cancelled"}:
                raise ReferenceConflict("Only failed or cancelled jobs can be retried.")
            job.status, job.stage, job.progress = "queued", "queued", 0.0
            job.cancel_requested = False
            job.attempt_count = 0
            job.error_category = job.error_message = None
            job.available_at = utc_now()
            job.updated_at = utc_now()
            await session.commit()
            return job_out(job)

    async def claim(self, worker_id: str) -> ReferenceAnalysisJob | None:
        """Lease the oldest runnable job; a job whose lease expired is runnable again."""
        now = utc_now()
        async with self.database.session_factory() as session:
            candidates = (
                await session.scalars(
                    select(ReferenceAnalysisJob)
                    .where(
                        or_(
                            and_(
                                ReferenceAnalysisJob.status == "queued",
                                ReferenceAnalysisJob.available_at <= now,
                            ),
                            and_(
                                ReferenceAnalysisJob.status == "running",
                                ReferenceAnalysisJob.lease_until < now,
                            ),
                        )
                    )
                    .order_by(ReferenceAnalysisJob.created_at)
                    .limit(5)
                )
            ).all()
            for job in candidates:
                if job.cancel_requested:
                    job.status, job.stage, job.completed_at = "cancelled", "cancelled", now
                    await session.commit()
                    continue
                if job.attempt_count >= job.max_attempts:
                    job.status, job.stage = "failed", "failed"
                    job.error_category = job.error_category or "lease_expired"
                    job.error_message = job.error_message or "The worker stopped repeatedly."
                    job.completed_at = now
                    await session.commit()
                    continue
                result = await session.execute(
                    update(ReferenceAnalysisJob)
                    .where(
                        ReferenceAnalysisJob.id == job.id,
                        ReferenceAnalysisJob.attempt_count == job.attempt_count,
                    )
                    .values(
                        status="running",
                        stage="starting",
                        locked_by=worker_id,
                        lease_until=now + timedelta(seconds=self.settings.reference_lease_seconds),
                        attempt_count=job.attempt_count + 1,
                        started_at=now,
                        updated_at=now,
                    )
                )
                await session.commit()
                if result.rowcount:  # type: ignore[attr-defined]
                    await session.refresh(job)
                    return job
        return None

    async def heartbeat(self, job_id: uuid.UUID, stage: str, progress: float) -> bool:
        """Extend the lease, record progress; returns True when a cancel was requested."""
        async with self.database.session_factory() as session:
            job = await session.get(ReferenceAnalysisJob, job_id)
            if job is None:
                return True
            job.stage = stage[:80]
            job.progress = max(0.0, min(progress, 1.0))
            job.lease_until = utc_now() + timedelta(seconds=self.settings.reference_lease_seconds)
            job.updated_at = utc_now()
            await session.commit()
            return bool(job.cancel_requested)

    def run_analysis(
        self, job: ReferenceAnalysisJob, source: Path, *, progress: Any, cancel: Any
    ) -> dict[str, Any]:
        """Blocking: runs in a worker thread."""
        out = self.job_dir(job.id)
        out.mkdir(parents=True, exist_ok=True)
        manifest = pipeline.analyse_video(
            source,
            out,
            start=job.start_seconds,
            end=job.end_seconds if job.end_seconds is not None else 1e9,
            youtube_offset=(
                0.0
                if (job.options.get("source_url") and "youtu" in job.options["source_url"])
                else None
            ),
            run_ocr=bool(job.options.get("ocr", True)),
            run_transcript=bool(job.options.get("transcript", True)),
            progress=progress,
            cancel=cancel,
        )
        return manifest

    async def finish(self, job_id: uuid.UUID, manifest: dict[str, Any]) -> dict[str, Any]:
        """Mark the job done and create a draft profile from its artifacts."""
        artifacts = pipeline.load_artifacts(self.job_dir(job_id))
        async with self.database.session_factory() as session:
            job = await session.get(ReferenceAnalysisJob, job_id)
            if job is None:
                raise ReferenceNotFound("Analysis job not found.")
            video = await self._video(session, job.reference_video_id)
            name = job.options.get("profile_name") or _slug(video.title) or "reference"
            version = await self._next_version(session, name)
            built = profiles.build_profile(artifacts, name=name, version=version)
            profiles.write_profile_files(built, self.job_dir(job_id))
            row = StyleProfile(
                id=uuid.uuid4(),
                name=name,
                version=version,
                status="draft",
                analysis_job_id=job.id,
                profile=json.loads(json.dumps(built, default=str)),
                notes=f"Built from analysis {job.id} of {video.title}.",
            )
            session.add(row)
            job.status, job.stage, job.progress = "succeeded", "done", 1.0
            job.analyzer_version = pipeline.ANALYZER_VERSION
            job.artifact_prefix = str(self.job_dir(job_id).relative_to(self.root))
            job.summary = {
                k: manifest.get(k)
                for k in (
                    "frames_decoded",
                    "frames_expected",
                    "frames_accounted",
                    "shots",
                    "transitions",
                    "screen_text_events",
                    "audio_events",
                    "transcript_status",
                    "limitations",
                )
                if k in manifest
            }
            job.summary["profile_id"] = str(row.id)
            job.completed_at = job.updated_at = utc_now()
            job.lease_until = None
            await session.commit()
            return job_out(job)

    async def fail(
        self, job_id: uuid.UUID, *, category: str, message: str, retryable: bool
    ) -> None:
        async with self.database.session_factory() as session:
            job = await session.get(ReferenceAnalysisJob, job_id)
            if job is None:
                return
            job.error_category, job.error_message = category[:80], message[:500]
            job.lease_until = None
            job.updated_at = utc_now()
            if category == "cancelled":
                job.status, job.stage, job.completed_at = "cancelled", "cancelled", utc_now()
            elif retryable and job.attempt_count < job.max_attempts:
                job.status, job.stage = "queued", "retry scheduled"
                # Exponential backoff: 30 s, 60 s, 120 s ... capped at 15 minutes.
                delay = min(30 * 2 ** max(job.attempt_count - 1, 0), 900)
                job.available_at = utc_now() + timedelta(seconds=delay)
            else:
                job.status, job.stage, job.completed_at = "failed", "failed", utc_now()
            await session.commit()

    async def source_path(self, job: ReferenceAnalysisJob) -> Path:
        """The reference file for a job, found by its storage key.

        The key is looked up on this machine first; when the file is not here (a
        worker on another machine) it is fetched from object storage into a cache.
        """
        async with self.database.session_factory() as session:
            video = await self._video(session, job.reference_video_id)
            key = video.storage_key
        local = self.root / key
        if local.is_file():
            return local
        store = self.object_store()
        if store is not None:
            try:
                data = await store.read(f"reference/{key}")
            except Exception:  # noqa: BLE001 - reported as a missing source below
                return local
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(data)
        return local

    def object_store(self) -> Any | None:
        """S3-compatible storage for reference sources, when configured."""
        s = self.settings
        endpoint = s.reference_s3_endpoint_url.strip() or s.visual_s3_endpoint_url.strip()
        bucket = s.reference_s3_bucket.strip() or s.visual_s3_bucket.strip()
        key_id = (
            s.reference_s3_access_key_id.get_secret_value()
            or s.visual_s3_access_key_id.get_secret_value()
        )
        secret = (
            s.reference_s3_secret_access_key.get_secret_value()
            or s.visual_s3_secret_access_key.get_secret_value()
        )
        if not all((endpoint, bucket, key_id, secret)):
            return None
        from app.visual.storage import S3CompatibleAssetStorage

        region = s.reference_s3_region if s.reference_s3_bucket.strip() else s.visual_s3_region
        return S3CompatibleAssetStorage(
            endpoint_url=endpoint,
            bucket=bucket,
            region=region,
            access_key_id=key_id,
            secret_access_key=secret,
            timeout_seconds=300,
        )

    async def mirror_source(self, storage_key: str, size: int) -> str:
        """Copy an uploaded reference to object storage. Returns what happened."""
        store = self.object_store()
        if store is None:
            return "local_only"
        if size > self.settings.reference_s3_mirror_max_bytes:
            return "too_large_for_mirror"
        try:
            data = await asyncio.to_thread((self.root / storage_key).read_bytes)
            await store.put(f"reference/{storage_key}", data, "video/mp4")
        except Exception as exc:  # noqa: BLE001 - the local copy still works
            logger.warning("reference_mirror_failed: %s", type(exc).__name__)
            return "mirror_failed"
        return "mirrored"

    # ------------------------------------------------------------------ workers

    async def worker_beat(
        self, worker_id: str, *, job_id: uuid.UUID | None = None, info: dict[str, Any] | None = None
    ) -> None:
        """Record that a worker is alive (and what it is working on)."""
        now = utc_now()
        async with self.database.session_factory() as session:
            row = await session.get(WorkerHeartbeat, worker_id)
            if row is None:
                row = WorkerHeartbeat(worker_id=worker_id, kind="reference", started_at=now)
                session.add(row)
            row.last_seen_at = now
            row.current_job_id = str(job_id) if job_id else None
            if info is not None:
                row.info = info
            await session.commit()

    async def worker_gone(self, worker_id: str) -> None:
        async with self.database.session_factory() as session:
            row = await session.get(WorkerHeartbeat, worker_id)
            if row is not None:
                await session.delete(row)
                await session.commit()

    async def diagnostics(self) -> dict[str, Any]:
        """What the diagnostic screen shows: worker, queue, storage and tools."""
        now = utc_now()
        stale = timedelta(seconds=self.settings.reference_worker_stale_seconds)
        async with self.database.session_factory() as session:
            beats = (
                await session.scalars(
                    select(WorkerHeartbeat)
                    .where(WorkerHeartbeat.kind == "reference")
                    .order_by(WorkerHeartbeat.last_seen_at.desc())
                )
            ).all()
            jobs = (
                await session.scalars(
                    select(ReferenceAnalysisJob)
                    .order_by(ReferenceAnalysisJob.updated_at.desc())
                    .limit(200)
                )
            ).all()
        workers = [
            {
                "worker_id": b.worker_id,
                "online": (now - (_aware(b.last_seen_at) or now)) <= stale,
                "last_heartbeat": _iso(b.last_seen_at),
                "started_at": _iso(b.started_at),
                "current_job_id": b.current_job_id,
            }
            for b in beats
        ]
        online = [w for w in workers if w["online"]]
        queued = [j for j in jobs if j.status == "queued"]
        running = [j for j in jobs if j.status == "running"]
        done = [j for j in jobs if j.status == "succeeded"]
        failed = [j for j in jobs if j.status == "failed"]
        usage = shutil.disk_usage(self.root if self.root.exists() else Path("."))
        writable = True
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            probe_file = self.root / ".write-check"
            probe_file.write_text("ok")
            probe_file.unlink()
        except OSError:
            writable = False
        store = self.object_store()
        return {
            "worker": {
                "online": bool(online),
                "enabled_in_api": (
                    self.settings.reference_worker_enabled
                    if self.settings.reference_worker_enabled is not None
                    else self.settings.environment != "test"
                ),
                "last_heartbeat": workers[0]["last_heartbeat"] if workers else None,
                "workers": workers[:5],
                "message": (
                    "The analysis worker is running."
                    if online
                    else "No analysis worker is running. Queued references wait until one starts."
                ),
            },
            "queue": {
                "queued": len(queued),
                "running": len(running),
                "failed": len(failed),
                "waiting_for_worker": bool(queued) and not online,
                "current": job_out(running[0]) if running else None,
            },
            "last_success": job_out(done[0]) if done else None,
            "last_failure": job_out(failed[0]) if failed else None,
            "storage": {
                "kind": "s3+local" if store is not None else "local",
                "root": str(self.root),
                "writable": writable,
                "free_bytes": usage.free,
                "total_bytes": usage.total,
                "low_space": usage.free < 1_000_000_000,
            },
            "tools": az.capabilities(),
            "stages": [{"key": k, "label": label, "weight": w} for k, label, w in STAGES],
        }

    # ---------------------------------------------------------------- artifacts

    async def _job_folder(self, job_id: uuid.UUID) -> Path:
        job = await self.get_job(job_id)
        if job["status"] != "succeeded":
            raise ReferenceConflict("The analysis has not finished.")
        return self.job_dir(job_id)

    async def artifact_path(self, job_id: uuid.UUID, name: str) -> Path:
        folder = await self._job_folder(job_id)
        if name.startswith("contact_sheets/"):
            leaf = name.split("/", 1)[1]
            if not _SAFE.match(leaf) or leaf.strip(".") == "":
                raise ReferenceNotFound("Unknown artifact.")
            path = folder / "contact_sheets" / leaf
        elif name in ARTIFACT_FILES:
            path = folder / name
        else:
            raise ReferenceNotFound("Unknown artifact.")
        if not path.is_file():
            raise ReferenceNotFound("That artifact was not produced.")
        return path

    async def artifacts(self, job_id: uuid.UUID) -> dict[str, Any]:
        folder = await self._job_folder(job_id)
        sheets = sorted(p.name for p in (folder / "contact_sheets").glob("*.jpg"))
        return {
            "files": sorted(n for n in ARTIFACT_FILES if (folder / n).is_file()),
            "contact_sheets": [f"contact_sheets/{n}" for n in sheets],
            "manifest": json.loads((folder / "reference_manifest.json").read_text()),
        }

    async def shots(self, job_id: uuid.UUID) -> list[dict[str, Any]]:
        folder = await self._job_folder(job_id)
        return list(json.loads((folder / "shots.json").read_text()))

    async def jsonl(
        self, job_id: uuid.UUID, name: str, *, offset: int = 0, limit: int = 200
    ) -> dict[str, Any]:
        folder = await self._job_folder(job_id)
        rows: list[dict[str, Any]] = []
        total = 0
        with (folder / name).open() as handle:
            for index, line in enumerate(handle):
                total += 1
                if offset <= index < offset + limit and line.strip():
                    rows.append(json.loads(line))
        return {"offset": offset, "limit": limit, "total": total, "items": rows}

    async def json_artifact(self, job_id: uuid.UUID, name: str) -> Any:
        folder = await self._job_folder(job_id)
        return json.loads((folder / name).read_text())

    # ----------------------------------------------------------------- profiles

    async def _next_version(self, session: Any, name: str) -> int:
        rows = (
            await session.scalars(select(StyleProfile.version).where(StyleProfile.name == name))
        ).all()
        return (max(rows) if rows else 0) + 1

    async def _profile(self, session: Any, profile_id: uuid.UUID) -> StyleProfile:
        row = await session.get(StyleProfile, profile_id)
        if row is None:
            raise ReferenceNotFound("Style profile not found.")
        return row

    async def list_profiles(self) -> list[dict[str, Any]]:
        async with self.database.session_factory() as session:
            rows = (
                await session.scalars(
                    select(StyleProfile).order_by(StyleProfile.name, StyleProfile.version.desc())
                )
            ).all()
        return [profile_out(r, full=False) for r in rows]

    async def get_profile(self, profile_id: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            return profile_out(await self._profile(session, profile_id))

    async def import_profile(self, data: dict[str, Any], *, notes: str = "") -> dict[str, Any]:
        if not isinstance(data, dict) or "render" not in data:
            raise ValueError("A style profile needs at least a 'render' section.")
        name = _slug(str(data.get("name") or "imported")) or "imported"
        async with self.database.session_factory() as session:
            version = await self._next_version(session, name)
            body = {**data, "name": name, "version": version}
            row = StyleProfile(
                name=name, version=version, status="draft", profile=body, notes=notes
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return profile_out(row)

    async def seed_bundled(self) -> list[dict[str, Any]]:
        """Import the profiles shipped with the code (e.g. the Originsdocus reference run)."""
        made = []
        async with self.database.session_factory() as session:
            existing = set((await session.scalars(select(StyleProfile.name))).all())
        for path in sorted(BUNDLED.glob("*.yaml")):
            data = yaml.safe_load(path.read_text())
            if _slug(str(data.get("name") or "")) in existing:
                continue
            made.append(await self.import_profile(data, notes=f"Bundled profile {path.name}."))
        return made

    async def build_style_bible(
        self, profile_ids: list[uuid.UUID], *, name: str = "neuro-documentary"
    ) -> dict[str, Any]:
        """Combine analysed references into one two-layer bible (a new draft version)."""
        from app.reference import bible as bibles

        if not profile_ids:
            raise ValueError("Choose at least one analysed reference.")
        name = _slug(name) or "neuro-documentary"
        async with self.database.session_factory() as session:
            references = []
            for profile_id in profile_ids:
                row = await self._profile(session, profile_id)
                if not (row.profile.get("observed") or {}).get("shots"):
                    raise ValueError(f"Profile {row.name} v{row.version} has no measurements.")
                title, missing = f"{row.name} v{row.version}", []
                if row.analysis_job_id:
                    job = await session.get(ReferenceAnalysisJob, row.analysis_job_id)
                    if job is not None:
                        video = await session.get(ReferenceVideo, job.reference_video_id)
                        title = video.title if video else title
                        manifest = pipeline.load_artifacts(self.job_dir(job.id)).get("manifest")
                        missing = list((manifest or {}).get("missing_analyses") or [])
                references.append(
                    {
                        "title": title,
                        "profile": row.profile,
                        "profile_id": str(row.id),
                        "missing_analyses": missing,
                    }
                )
            version = await self._next_version(session, name)
            built = bibles.combine(references, name=name, version=version)
            row = StyleProfile(
                id=uuid.uuid4(),
                name=name,
                version=version,
                status="draft",
                profile=json.loads(json.dumps(built, default=str)),
                notes="Style bible combined from " + ", ".join(r["title"] for r in references),
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            out = profile_out(row)
        folder = self.root / "bibles" / str(row.id)

        def write() -> None:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "reference_style_bible.md").write_text(bibles.markdown(built))
            (folder / "documentary_style_profile.json").write_text(json.dumps(built, indent=2))
            (folder / "documentary_style_profile.yaml").write_text(profiles.to_yaml(built))

        await asyncio.to_thread(write)
        return out

    async def bible_markdown(self, profile_id: uuid.UUID) -> str:
        from app.reference import bible as bibles

        async with self.database.session_factory() as session:
            row = await self._profile(session, profile_id)
            body = row.profile
        if body.get("kind") == "style_bible":
            return bibles.markdown(body)
        if body.get("observed"):
            return profiles.style_bible(body)
        raise ReferenceConflict("This profile has no measurements to describe.")

    async def revise_profile(
        self, profile_id: uuid.UUID, changes: dict[str, Any], *, notes: str = ""
    ) -> dict[str, Any]:
        """A new draft version with ``changes`` merged in; the original stays as it was."""
        blocked = {"observed", "provenance", "source", "schema", "name", "version"}
        if set(changes) & blocked:
            raise ValueError("Measured observations and provenance cannot be edited.")
        async with self.database.session_factory() as session:
            base = await self._profile(session, profile_id)
            version = await self._next_version(session, base.name)
            body = deep_merge(base.profile, changes)
            body["version"] = version
            prov = dict(body.get("provenance") or {})
            for key in _paths(changes):
                prov[key] = "edited"
            body["provenance"] = prov
            row = StyleProfile(
                name=base.name,
                version=version,
                status="draft",
                parent_id=base.id,
                analysis_job_id=base.analysis_job_id,
                profile=body,
                notes=notes or f"Edited from v{base.version}.",
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return profile_out(row)

    async def approve_profile(self, profile_id: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            row = await self._profile(session, profile_id)
            row.status = "approved"
            row.approved_at = row.updated_at = utc_now()
            await session.commit()
            return profile_out(row)

    async def set_default(self, profile_id: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            row = await self._profile(session, profile_id)
            if row.status != "approved":
                raise ReferenceConflict("Approve the profile before making it the default.")
            await session.execute(
                update(StyleProfile)
                .where(StyleProfile.is_default.is_(True))
                .values(is_default=False)
            )
            row.is_default = True
            row.updated_at = utc_now()
            await session.commit()
            return profile_out(row)

    async def clear_default(self) -> None:
        async with self.database.session_factory() as session:
            await session.execute(
                update(StyleProfile)
                .where(StyleProfile.is_default.is_(True))
                .values(is_default=False)
            )
            await session.commit()

    async def compare_profiles(self, a: uuid.UUID, b: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            left = await self._profile(session, a)
            right = await self._profile(session, b)
        changed = []
        for key in sorted(
            set(_paths(left.profile, skip={"observed", "generated_at"}))
            | set(_paths(right.profile, skip={"observed", "generated_at"}))
        ):
            lv, rv = _get(left.profile, key), _get(right.profile, key)
            if lv != rv:
                changed.append({"path": key, "a": lv, "b": rv})
        score = None
        if left.profile.get("observed") and right.profile.get("observed"):
            score = profiles.compare(left.profile, right.profile["observed"])
        return {
            "a": profile_out(left, full=False),
            "b": profile_out(right, full=False),
            "changed": changed[:400],
            "style_distance": score,
        }

    async def assign(
        self, visual_project_id: uuid.UUID, profile_id: uuid.UUID | None, overrides: dict[str, Any]
    ) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            current = await session.get(ProjectStyleAssignment, visual_project_id)
            if (
                profile_id is not None
                and await session.get(VisualProject, visual_project_id) is None
            ):
                raise ReferenceNotFound("Visual project not found.")
            if profile_id is None:
                if current is not None:
                    await session.delete(current)
                    await session.commit()
                return {"visual_project_id": str(visual_project_id), "profile": None}
            row = await self._profile(session, profile_id)
            if row.status != "approved":
                raise ReferenceConflict("Only approved profiles can be assigned to a project.")
            if current is None:
                current = ProjectStyleAssignment(visual_project_id=visual_project_id)
                session.add(current)
            current.style_profile_id = row.id
            current.overrides = overrides or {}
            current.updated_at = utc_now()
            await session.commit()
            return {
                "visual_project_id": str(visual_project_id),
                "profile": profile_out(row, full=False),
                "overrides": current.overrides,
            }

    async def resolve(self, visual_project_id: uuid.UUID | None) -> dict[str, Any] | None:
        """The profile production uses for a project: assignment + overrides, else default."""
        async with self.database.session_factory() as session:
            return await resolve_in_session(session, visual_project_id)

    async def project_assignment(self, visual_project_id: uuid.UUID) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            assigned = await session.get(ProjectStyleAssignment, visual_project_id)
            row = await session.get(StyleProfile, assigned.style_profile_id) if assigned else None
        resolved = await self.resolve(visual_project_id)
        return {
            "visual_project_id": str(visual_project_id),
            "assigned": profile_out(row, full=False) if row else None,
            "overrides": assigned.overrides if assigned else {},
            "effective": (
                f"{resolved.get('name')} v{resolved.get('version')}" if resolved else "house"
            ),
        }


async def resolve_in_session(
    session: Any, visual_project_id: uuid.UUID | None
) -> dict[str, Any] | None:
    """Assigned approved profile with the project's overrides, else the default approved one."""
    if visual_project_id is not None:
        assigned = await session.get(ProjectStyleAssignment, visual_project_id)
        if assigned is not None:
            row = await session.get(StyleProfile, assigned.style_profile_id)
            if row is not None and row.status == "approved":
                return deep_merge(row.profile, assigned.overrides or {})
    row = (
        await session.scalars(
            select(StyleProfile).where(
                StyleProfile.is_default.is_(True), StyleProfile.status == "approved"
            )
        )
    ).first()
    return dict(row.profile) if row else None


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:120]


def _paths(tree: dict[str, Any], prefix: str = "", skip: set[str] | None = None) -> list[str]:
    out = []
    for key, value in tree.items():
        if skip and not prefix and key in skip:
            continue
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict) and value:
            out += _paths(value, path)
        else:
            out.append(path)
    return out


def _get(tree: dict[str, Any], path: str) -> Any:
    node: Any = tree
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node
