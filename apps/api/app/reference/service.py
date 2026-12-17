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

import copy
import hashlib
import json
import re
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
}
_SAFE = re.compile(r"^[A-Za-z0-9_.-]+$")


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


def job_out(job: ReferenceAnalysisJob) -> dict[str, Any]:
    return {
        "id": str(job.id),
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
        return video_out(row)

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
        end: float | None = 300.0,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with self.database.session_factory() as session:
            video = await self._video(session, video_id)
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
                job.available_at = utc_now() + timedelta(seconds=30 * job.attempt_count)
            else:
                job.status, job.stage, job.completed_at = "failed", "failed", utc_now()
            await session.commit()

    async def source_path(self, job: ReferenceAnalysisJob) -> Path:
        async with self.database.session_factory() as session:
            video = await self._video(session, job.reference_video_id)
            return self.root / video.storage_key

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
