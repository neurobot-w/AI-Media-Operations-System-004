"""What happens once the film is compiled: the upload package and the hand-off.

The package is offered as soon as the sections are joined: thumbnails drawn from the
film's own pictures, title options, a description with chapter times, and caption
files (SRT and WebVTT) cut from the narration's real timings. Nothing in it is
invented; it is built from the approved script and the finished film.

When a person approves the film it is registered the way the Short-Form and
Publishing studios already expect a finished documentary: a video project with a
completed final render, a validated timeline and real subtitle segments. Those studios
need no special case for a film that was produced section by section.
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.sections import SectionProduction
from app.models.video import (
    VideoApproval,
    VideoProject,
    VideoRenderJob,
    VideoRenderOutput,
    VideoSubtitleSegment,
    VideoSubtitleTrack,
    VideoTimelineVersion,
)

MAX_CUE_WORDS = 7
MAX_CUE_SECONDS = 3.2


def _naive_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def sentences(script: list[dict[str, Any]], timeline: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each spoken sentence with the time it is really said."""
    by_index = {int(row.get("index", n)): row for n, row in enumerate(script)}
    out: list[dict[str, Any]] = []
    for entry in sorted(timeline, key=lambda e: float(e["start"])):
        row = by_index.get(int(entry["index"]), {})
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        out.append(
            {
                "index": int(entry["index"]),
                "text": text,
                "start": float(entry["start"]),
                "end": float(entry["end"]),
                "words": list(entry.get("words") or []),
                "chapter": str(row.get("chapter") or ""),
            }
        )
    return out


def caption_cues(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Short caption cues: a few words each, on the words' own timings."""
    cues: list[dict[str, Any]] = []
    for row in rows:
        words = [w for w in row["words"] if str(w.get("word") or "").strip()]
        if not words:
            cues.append({"start": row["start"], "end": row["end"], "text": row["text"]})
            continue
        chunk: list[dict[str, Any]] = []
        for word in words:
            chunk.append(word)
            long = float(word["end"]) - float(chunk[0]["start"]) >= MAX_CUE_SECONDS
            closes = str(word["word"]).rstrip().endswith((".", ",", ";", ":", "?", "!"))
            if len(chunk) >= MAX_CUE_WORDS or long or (closes and len(chunk) >= 3):
                cues.append(_cue(chunk))
                chunk = []
        if chunk:
            cues.append(_cue(chunk))
    for a, b in zip(cues, cues[1:], strict=False):
        a["end"] = min(a["end"], b["start"]) if a["end"] > b["start"] else a["end"]
    return [c for c in cues if c["end"] > c["start"] and c["text"]]


def _cue(words: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "start": float(words[0]["start"]),
        "end": float(words[-1]["end"]),
        "text": " ".join(str(w["word"]).strip() for w in words),
    }


def _clock(seconds: float, mark: str) -> str:
    ms = int(round(max(seconds, 0.0) * 1000))
    h, rest = divmod(ms, 3_600_000)
    m, rest = divmod(rest, 60_000)
    s, ms = divmod(rest, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{mark}{ms:03d}"


def srt(cues: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"{n}\n{_clock(c['start'], ',')} --> {_clock(c['end'], ',')}\n{c['text']}\n"
        for n, c in enumerate(cues, 1)
    )


def vtt(cues: list[dict[str, Any]]) -> str:
    return "WEBVTT\n\n" + "\n".join(
        f"{_clock(c['start'], '.')} --> {_clock(c['end'], '.')}\n{c['text']}\n" for c in cues
    )


def chapters(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Where each chapter of the script starts in the finished film."""
    out: list[dict[str, Any]] = []
    for row in rows:
        if row["chapter"] and (not out or out[-1]["title"] != row["chapter"]):
            out.append({"title": row["chapter"], "start_seconds": row["start"]})
    return out


def write_package(
    *,
    folder: Path,
    film: Path,
    duration: float,
    title: str,
    script: list[dict[str, Any]],
    timeline: list[dict[str, Any]],
    sources: list[str],
    key: Any,
    researched: bool = True,
    credits: list[str] | None = None,
    source_sites: list[str] | None = None,
    headlines: list[str] | None = None,
) -> dict[str, Any]:
    """Draw the thumbnails and write the wording and caption files (blocking).

    ``source_sites`` are the pages the story was researched from and the pictures were
    taken from; each site is listed once under "Sources" in the description."""
    from app.core.source_sites import source_lines
    from app.video.presentation import build_kit

    rows = sentences(script, timeline)
    marks = chapters(rows)
    kit = build_kit(
        video_path=film,
        duration=duration,
        title=title,
        script=" ".join(r["text"] for r in rows),
        chapters=marks,
        sources=sources,
        headlines=headlines,
    )
    if not researched:
        # A pasted script has no research dossier behind it: do not claim one.
        long = kit["captions"].get("long") or {}
        long["description"] = "\n".join(
            line
            for line in str(long.get("description") or "").split("\n")
            if "research dossier" not in line
        ).replace("\n\n\n", "\n\n")
        long["sourcing_note"] = (
            "This film was made from a pasted script, so the description makes no claim "
            "about its sources."
        )
    site_lines = source_lines(list(source_sites or []))
    if site_lines:
        long = kit["captions"].get("long") or {}
        long["description"] = (
            str(long.get("description") or "").rstrip()
            + "\n\nSources\n"
            + "\n".join(f"- {line}" for line in site_lines)
        )
        long["sources"] = site_lines
    credit_lines = list(dict.fromkeys(c for c in credits or [] if c.strip()))
    if credit_lines:
        # Pictures and clips taken from Pinterest, Google or YouTube are credited by name.
        long = kit["captions"].get("long") or {}
        long["description"] = (
            str(long.get("description") or "").rstrip()
            + "\n\nSources and credits\n"
            + "\n".join(f"- {line}" for line in credit_lines[:60])
        )
        long["credits"] = credit_lines
    folder.mkdir(parents=True, exist_ok=True)
    thumbnails = []
    for item in kit["thumbnails"]:
        path = folder / item["name"]
        path.write_bytes(item["data"])
        thumbnails.append({k: v for k, v in item.items() if k != "data"} | {"key": key(path)})
    cues = caption_cues(rows)
    (folder / "captions.srt").write_text(srt(cues), encoding="utf-8")
    (folder / "captions.vtt").write_text(vtt(cues), encoding="utf-8")
    timed = sum(1 for r in rows if r["words"])
    return {
        "created_at": datetime.now(UTC).isoformat(),
        "film_key": key(film),
        "thumbnails": thumbnails,
        "captions": kit["captions"],
        "chapters": marks,
        "caption_files": {
            "srt": key(folder / "captions.srt"),
            "vtt": key(folder / "captions.vtt"),
            "cues": len(cues),
            "timing": "word" if timed == len(rows) and rows else "sentence",
        },
        "basis": "Built from the approved script and frames of the finished film.",
    }


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _place_if_there(source: Path, target: Path) -> None:
    if source.is_file():
        _place(source, target)


def _measure(path: Path) -> tuple[int, str]:
    return path.stat().st_size, _sha(path)


def _place(source: Path, target: Path) -> None:
    """Put a file in the video store without a second copy when the disk allows."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    try:
        target.hardlink_to(source)
    except OSError:
        shutil.copyfile(source, target)


def presentation(package: dict[str, Any], video_project_id: uuid.UUID, job_id: uuid.UUID) -> dict:
    """The package in the shape the Publishing Studio reads from a video project."""
    return {
        "render_job_id": str(job_id),
        "created_at": package.get("created_at"),
        "thumbnails": [
            {k: v for k, v in t.items() if k != "key"}
            | {"storage_key": f"{video_project_id}/presentation/{t['name']}"}
            for t in package.get("thumbnails") or []
        ],
        "captions": package.get("captions") or {},
        "chosen": dict(package.get("chosen") or {}),
    }


async def register(
    session: AsyncSession,
    *,
    production: SectionProduction,
    film: Path,
    package_folder: Path,
    video_root: Path,
    measurements: dict[str, Any],
    actor: str,
    note: str,
    settings: Any = None,
) -> dict[str, Any]:
    """Make the approved film a finished documentary for the next studios."""
    fps = int(production.fps or 30)
    project = (
        await session.get(VideoProject, production.video_project_id)
        if production.video_project_id
        else None
    )
    now = _naive_now()
    if project is None:
        project = VideoProject(
            id=uuid.uuid4(),
            script_project_id=production.script_project_id,
            script_version_id=production.script_version_id,
            title=production.title,
            status="approved",
        )
        session.add(project)
        await session.flush()
        production.video_project_id = project.id
    project.title, project.status, project.updated_at = production.title, "approved", now

    rows = sentences(production.script or [], production.narration_timeline or [])
    video = dict(measurements.get("video") or {})
    frames = int(video.get("frames") or 0)
    marks = chapters(rows)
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
        fps_num=fps,
        fps_den=1,
        time_base_num=1,
        time_base_den=fps,
        width=int(video.get("width") or production.width),
        height=int(video.get("height") or production.height),
        duration_frames=frames,
        document={
            "origin": "production_studio",
            "production_id": str(production.id),
            "tracks": [],
            "chapters": [
                {
                    "title": m["title"],
                    "order_index": n,
                    "start_frame": int(round(m["start_seconds"] * fps)),
                    "end_frame": (
                        int(round(marks[n + 1]["start_seconds"] * fps))
                        if n + 1 < len(marks)
                        else frames
                    ),
                }
                for n, m in enumerate(marks)
            ],
        },
        created_by=actor,
        note="Compiled in the Production Studio from approved sections.",
        approved_at=now,
    )
    session.add(timeline)
    await session.flush()
    project.active_timeline_version_id = timeline.id
    track = VideoSubtitleTrack(
        id=uuid.uuid4(), timeline_version_id=timeline.id, label="Narration (spoken timings)"
    )
    session.add(track)
    await session.flush()
    for order, row in enumerate(rows):
        session.add(
            VideoSubtitleSegment(
                id=uuid.uuid4(),
                subtitle_track_id=track.id,
                start_frame=int(round(row["start"] * fps)),
                end_frame=max(int(round(row["end"] * fps)), int(round(row["start"] * fps)) + 1),
                text=row["text"],
                source="alignment" if row["words"] else "narration_span",
                order_index=order,
                segment_metadata={
                    "sentence": row["index"],
                    "word_timings": [
                        {
                            "word": str(w["word"]),
                            "start_frame": int(round(float(w["start"]) * fps)),
                            "end_frame": int(round(float(w["end"]) * fps)),
                        }
                        for w in row["words"]
                    ],
                },
            )
        )

    job = VideoRenderJob(
        id=uuid.uuid4(),
        video_project_id=project.id,
        timeline_version_id=timeline.id,
        job_type="final",
        status="completed",
        progress=1.0,
        requested_by=actor,
        config={"origin": "production_studio", "production_id": str(production.id)},
        result={"measurements": measurements},
        started_at=now,
        completed_at=now,
    )
    session.add(job)
    await session.flush()
    storage_key = f"{project.id}/production-studio/{job.id}/documentary.mp4"
    await asyncio.to_thread(_place, film, video_root / storage_key)
    size, checksum = await asyncio.to_thread(_measure, film)
    session.add(
        VideoRenderOutput(
            id=uuid.uuid4(),
            render_job_id=job.id,
            video_project_id=project.id,
            output_kind="master",
            storage_key=storage_key,
            content_type="video/mp4",
            size_bytes=size,
            sha256=checksum,
            duration_seconds=float(measurements.get("seconds") or 0) or None,
            width=video.get("width"),
            height=video.get("height"),
            fps=float(video.get("fps") or fps),
            video_codec=video.get("codec"),
            audio_codec="aac",
            validated=True,
            validation_report={"origin": "production_studio_final_check"},
        )
    )
    session.add(
        VideoApproval(
            id=uuid.uuid4(),
            video_project_id=project.id,
            timeline_version_id=timeline.id,
            render_job_id=job.id,
            action="approve",
            reviewer_id=actor,
            note=note or "Final documentary approved in the Production Studio.",
        )
    )
    package = dict(production.package or {})
    for item in package.get("thumbnails") or []:
        await asyncio.to_thread(
            _place_if_there,
            package_folder / item["name"],
            video_root / f"{project.id}/presentation/{item['name']}",
        )
    project.project_metadata = {
        **dict(project.project_metadata or {}),
        "origin": "production_studio",
        "production_id": str(production.id),
        "presentation": presentation(package, project.id, job.id),
    }
    short_form = await _short_form_project(session, project, settings, actor)
    return {
        "video_project_id": str(project.id),
        "short_form_project_id": str(short_form.id),
        "render_job_id": str(job.id),
        "registered_at": datetime.now(UTC).isoformat(),
        "subtitle_segments": len(rows),
        "short_form": "ready",
        "publishing": "ready",
    }


async def _short_form_project(
    session: AsyncSession, project: VideoProject, settings: Any, actor: str
) -> Any:
    """The film's entry in the Short-Form Studio, opened once and kept."""
    from app.models.shorts import ShortFormProject

    existing = (
        await session.scalars(
            select(ShortFormProject)
            .where(ShortFormProject.video_project_id == project.id)
            .order_by(ShortFormProject.created_at)
            .limit(1)
        )
    ).first()
    if existing is not None:
        return existing
    entry = ShortFormProject(
        id=uuid.uuid4(),
        video_project_id=project.id,
        title=f"Shorts — {project.title}"[:500],
        status="discovering",
        config={
            "target_platforms": ["youtube_shorts"],
            "duration_band_seconds": [15.0, 60.0],
            "scoring_weights": getattr(settings, "shorts_opportunity_weights", None) or {},
            "candidate_count": int(getattr(settings, "shorts_max_candidates", 0) or 8),
            "caption_style": "auto",
        },
        created_by=actor,
    )
    session.add(entry)
    await session.flush()
    return entry


async def withdraw(session: AsyncSession, production: SectionProduction) -> None:
    """A section was reopened: the earlier film is no longer the finished one."""
    if not production.video_project_id:
        return
    project = await session.get(VideoProject, production.video_project_id)
    if project is None:
        return
    jobs = (
        await session.scalars(
            select(VideoRenderJob).where(
                VideoRenderJob.video_project_id == project.id,
                VideoRenderJob.job_type == "final",
                VideoRenderJob.status == "completed",
            )
        )
    ).all()
    for job in jobs:
        job.status = "superseded"
    project.status = "changes_requested"


async def sync_package(
    session: AsyncSession, production: SectionProduction, package_folder: Path, video_root: Path
) -> None:
    """A rebuilt package replaces what the registered film shows downstream."""
    if not production.video_project_id:
        return
    project = await session.get(VideoProject, production.video_project_id)
    if project is None:
        return
    package = dict(production.package or {})
    for item in package.get("thumbnails") or []:
        await asyncio.to_thread(
            _place_if_there,
            package_folder / item["name"],
            video_root / f"{project.id}/presentation/{item['name']}",
        )
    metadata = dict(project.project_metadata or {})
    job_id = (metadata.get("presentation") or {}).get("render_job_id")
    shown = presentation(package, project.id, uuid.UUID(job_id) if job_id else uuid.uuid4())
    if not job_id:
        shown["render_job_id"] = None
    project.project_metadata = {**metadata, "presentation": shown}


async def sync_choice(session: AsyncSession, production: SectionProduction) -> None:
    """Carry a newly picked title or thumbnail to the registered film."""
    if not production.video_project_id:
        return
    project = await session.get(VideoProject, production.video_project_id)
    if project is None:
        return
    metadata = dict(project.project_metadata or {})
    shown = dict(metadata.get("presentation") or {})
    shown["chosen"] = dict((production.package or {}).get("chosen") or {})
    project.project_metadata = {**metadata, "presentation": shown}
