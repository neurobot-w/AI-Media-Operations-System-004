"""Storage manager: show what fills the asset disk and let the user delete it.

A production is one script and everything made from it: visuals, audio, final
videos (with their shorts) and, upstream, the research dossier. Each of those
can be deleted on its own; deleting a script or a dossier also deletes what was
made from it, because those rows cannot exist without it.

Nothing is deleted while it is still being produced or is scheduled to publish.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audio import reclaim
from app.core.config import Settings
from app.database.engine import Database
from app.models.audio import AudioAsset, AudioJob, AudioProject
from app.models.intelligence import DocumentaryProposal
from app.models.publishing import Publication, PublishingPackage, PublishQueueItem
from app.models.research import ResearchDossier
from app.models.sections import ProductionSection, SectionProduction
from app.models.shorts import ShortFormProject, ShortRenderJob
from app.models.storytelling import ScriptProject
from app.models.video import VideoProject, VideoRenderJob, VideoRenderOutput
from app.models.visual import VisualAsset, VisualProject, VisualRenderJob

logger = logging.getLogger(__name__)

KINDS = ("video", "audio", "visual", "script", "dossier", "production")
_BUSY = ("queued", "retrying", "running", "rendering", "processing", "claimed", "cancel_requested")
_PUBLISHED = ("PUBLISHED", "published")
_ORPHAN_MIN_AGE_SECONDS = 900


class StorageNotFound(LookupError):
    pass


class StorageBusy(RuntimeError):
    pass


def _root(value: str) -> Path:
    return Path(value).expanduser().resolve()


def _dir_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for item in path.rglob("*"):
        with contextlib.suppress(OSError):
            if item.is_file() and not item.is_symlink():
                total += item.stat().st_size
    return total


def _remove_dir(path: Path) -> int:
    size = _dir_bytes(path)
    shutil.rmtree(path, ignore_errors=True)
    return size


def _visual_dir(settings: Settings, project_id: uuid.UUID) -> Path:
    return _root(settings.visual_storage_root) / "visual" / str(project_id)


def _audio_dir(settings: Settings, project_id: uuid.UUID) -> Path:
    return _root(settings.audio_storage_root) / "audio" / str(project_id)


def _video_dir(settings: Settings, project_id: uuid.UUID) -> Path:
    return _root(settings.video_storage_root) / "video" / str(project_id)


def _production_dir(settings: Settings, production_id: uuid.UUID) -> Path:
    return _root(settings.sections_storage_root) / str(production_id)


def _shorts_dir(settings: Settings, short_project_id: uuid.UUID) -> Path:
    return _root(settings.shorts_storage_root) / str(short_project_id)


def disk(settings: Settings) -> dict[str, int]:
    root = _root(settings.audio_storage_root)
    probe = root if root.exists() else root.parent
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    usage = shutil.disk_usage(probe)
    return {"total_bytes": usage.total, "used_bytes": usage.used, "free_bytes": usage.free}


async def _sums(session: AsyncSession, column: Any, group: Any) -> dict[Any, int]:
    rows = await session.execute(select(group, func.coalesce(func.sum(column), 0)).group_by(group))
    return {key: int(value or 0) for key, value in rows.all()}


async def _busy_ids(session: AsyncSession, column: Any, status: Any) -> set[Any]:
    rows = await session.execute(select(column).where(status.in_(_BUSY)).distinct())
    return {row[0] for row in rows.all()}


def _item(
    kind: str,
    row: Any,
    label: str,
    size: int,
    *,
    busy: bool = False,
    scheduled: bool = False,
    note: str = "",
) -> dict[str, Any]:
    return {
        "kind": kind,
        "id": str(row.id),
        "label": label,
        "title": row.title,
        "status": row.status,
        "bytes": int(size),
        "busy": busy,
        "scheduled": scheduled,
        "note": note,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def _scheduled_sources(session: AsyncSession) -> set[str]:
    rows = await session.execute(
        select(PublishQueueItem.source_project_id).where(PublishQueueItem.status == "scheduled")
    )
    return {str(row[0]) for row in rows.all()}


async def overview(database: Database, settings: Settings) -> dict[str, Any]:
    """Everything on the disk, grouped by production, largest first."""

    async with database.session_factory() as session:
        dossiers = list((await session.scalars(select(ResearchDossier))).all())
        scripts = list((await session.scalars(select(ScriptProject))).all())
        visuals = list((await session.scalars(select(VisualProject))).all())
        audios = list((await session.scalars(select(AudioProject))).all())
        videos = list((await session.scalars(select(VideoProject))).all())
        shorts = list((await session.scalars(select(ShortFormProject))).all())
        films = list((await session.scalars(select(SectionProduction))).all())
        busy_films = set(
            (
                await session.scalars(
                    select(ProductionSection.production_id).where(
                        ProductionSection.status.in_(_section_working())
                    )
                )
            ).all()
        )
        visual_rows = await _sums(
            session, VisualAsset.file_size_bytes, VisualAsset.visual_project_id
        )
        audio_rows = await _sums(session, AudioAsset.size_bytes, AudioAsset.audio_project_id)
        video_rows = await _sums(
            session, VideoRenderOutput.size_bytes, VideoRenderOutput.video_project_id
        )
        busy_visual = await _busy_ids(
            session, VisualRenderJob.visual_project_id, VisualRenderJob.status
        )
        busy_audio = await _busy_ids(session, AudioJob.audio_project_id, AudioJob.status)
        busy_video = await _busy_ids(
            session, VideoRenderJob.video_project_id, VideoRenderJob.status
        )
        busy_shorts = await _busy_ids(
            session, ShortRenderJob.short_project_id, ShortRenderJob.status
        )
        scheduled = await _scheduled_sources(session)

    def measure() -> dict[str, dict[uuid.UUID, int]]:
        return {
            "visual": {p.id: _dir_bytes(_visual_dir(settings, p.id)) for p in visuals},
            "audio": {p.id: _dir_bytes(_audio_dir(settings, p.id)) for p in audios},
            "video": {p.id: _dir_bytes(_video_dir(settings, p.id)) for p in videos},
            "shorts": {p.id: _dir_bytes(_shorts_dir(settings, p.id)) for p in shorts},
            "production": {p.id: _dir_bytes(_production_dir(settings, p.id)) for p in films},
        }

    on_disk = await asyncio.to_thread(measure)
    shorts_by_video: dict[uuid.UUID, list[ShortFormProject]] = {}
    for short in shorts:
        shorts_by_video.setdefault(short.video_project_id, []).append(short)

    def by_script(rows: list[Any]) -> dict[uuid.UUID, list[Any]]:
        grouped: dict[uuid.UUID, list[Any]] = {}
        for row in rows:
            grouped.setdefault(row.script_project_id, []).append(row)
        return grouped

    visual_by, audio_by, video_by = by_script(visuals), by_script(audios), by_script(videos)
    films_by = by_script(films)

    def film_item(film: SectionProduction) -> dict[str, Any]:
        return _item(
            "production",
            film,
            "Production Studio film",
            on_disk["production"].get(film.id, 0),
            busy=film.id in busy_films,
            note="Also removes it from the Production Studio.",
        )

    dossier_by_id = {d.id: d for d in dossiers}
    scripts_per_dossier: dict[uuid.UUID, int] = {}
    for script in scripts:
        scripts_per_dossier[script.research_dossier_id] = (
            scripts_per_dossier.get(script.research_dossier_id, 0) + 1
        )

    productions: list[dict[str, Any]] = []
    for script in scripts:
        items: list[dict[str, Any]] = [film_item(film) for film in films_by.get(script.id, [])]
        for video in video_by.get(script.id, []):
            linked = shorts_by_video.get(video.id, [])
            size = max(on_disk["video"].get(video.id, 0), video_rows.get(video.id, 0))
            size += sum(on_disk["shorts"].get(s.id, 0) for s in linked)
            items.append(
                _item(
                    "video",
                    video,
                    "Final video and shorts",
                    size,
                    busy=video.id in busy_video or any(s.id in busy_shorts for s in linked),
                    scheduled=str(video.id) in scheduled
                    or any(str(s.id) in scheduled for s in linked),
                )
            )
        for audio in audio_by.get(script.id, []):
            size = max(on_disk["audio"].get(audio.id, 0), audio_rows.get(audio.id, 0))
            items.append(_item("audio", audio, "Audio", size, busy=audio.id in busy_audio))
        for visual in visual_by.get(script.id, []):
            size = max(on_disk["visual"].get(visual.id, 0), visual_rows.get(visual.id, 0))
            items.append(_item("visual", visual, "Visuals", size, busy=visual.id in busy_visual))
        made_busy = any(i["busy"] for i in items)
        made_scheduled = any(i["scheduled"] for i in items)
        made_bytes = sum(i["bytes"] for i in items)
        items.append(
            _item(
                "script",
                script,
                "Script",
                0,
                busy=made_busy or script.status in ("queued", "running"),
                scheduled=made_scheduled,
                note="Also deletes its visuals, audio and videos." if made_bytes or items else "",
            )
        )
        dossier = dossier_by_id.get(script.research_dossier_id)
        if dossier is not None:
            shared = scripts_per_dossier.get(dossier.id, 0)
            items.append(
                _item(
                    "dossier",
                    dossier,
                    "Research dossier",
                    0,
                    busy=made_busy,
                    scheduled=made_scheduled,
                    note=(
                        f"Also deletes all {shared} scripts written from it and what they made."
                        if shared > 1
                        else "Also deletes this script and everything made from it."
                    ),
                )
            )
        productions.append(
            {
                "id": str(script.id),
                "title": script.title,
                "updated_at": max(
                    (i["updated_at"] for i in items if i["updated_at"]), default=None
                ),
                "bytes": made_bytes,
                "items": items,
            }
        )
    with_scripts = {s.research_dossier_id for s in scripts}
    for dossier in dossiers:
        if dossier.id in with_scripts:
            continue
        item = _item(
            "dossier",
            dossier,
            "Research dossier",
            0,
            busy=dossier.status in ("queued", "running"),
        )
        productions.append(
            {
                "id": str(dossier.id),
                "title": dossier.title,
                "updated_at": item["updated_at"],
                "bytes": 0,
                "items": [item],
            }
        )
    script_ids = {script.id for script in scripts}
    for film in films:
        if film.script_project_id in script_ids:
            continue
        # Films made from a pasted script have no script project of their own.
        item = film_item(film)
        productions.append(
            {
                "id": str(film.id),
                "title": film.title,
                "updated_at": item["updated_at"],
                "bytes": item["bytes"],
                "items": [item],
            }
        )
    productions.sort(key=lambda p: (-p["bytes"], p["title"].lower()))
    leftovers = await asyncio.to_thread(
        _leftover_dirs, settings, _known(visuals, audios, videos, shorts)
    )
    return {
        "disk": disk(settings),
        "productions": productions,
        "productions_bytes": sum(p["bytes"] for p in productions),
        "leftover_bytes": sum(size for _, size in leftovers),
    }


def _known(
    visuals: list[Any], audios: list[Any], videos: list[Any], shorts: list[Any]
) -> dict[str, set[str]]:
    return {
        "visual": {str(p.id) for p in visuals},
        "audio": {str(p.id) for p in audios},
        "video": {str(p.id) for p in videos},
        "shorts": {str(p.id) for p in shorts},
    }


def _is_uuid(name: str) -> bool:
    try:
        uuid.UUID(name)
    except ValueError:
        return False
    return True


def _leftover_dirs(settings: Settings, known: dict[str, set[str]]) -> list[tuple[Path, int]]:
    """Project folders whose project no longer exists, and stale render scratch."""

    now = time.time()
    found: list[tuple[Path, int]] = []
    parents = {
        "visual": _root(settings.visual_storage_root) / "visual",
        "audio": _root(settings.audio_storage_root) / "audio",
        "video": _root(settings.video_storage_root) / "video",
        "shorts": _root(settings.shorts_storage_root),
    }
    for kind, parent in parents.items():
        if not parent.is_dir():
            continue
        for child in parent.iterdir():
            if not child.is_dir() or not _is_uuid(child.name) or child.name in known[kind]:
                continue
            with contextlib.suppress(OSError):
                if now - child.stat().st_mtime >= _ORPHAN_MIN_AGE_SECONDS:
                    found.append((child, _dir_bytes(child)))
    work = _root(settings.video_storage_root) / "work"
    if work.is_dir():
        for child in work.iterdir():
            with contextlib.suppress(OSError):
                # A render touches its scratch folder constantly; a day-old one is abandoned.
                if child.is_dir() and now - child.stat().st_mtime >= 86_400:
                    found.append((child, _dir_bytes(child)))
    return found


async def cleanup(database: Database, settings: Settings) -> dict[str, int]:
    """Delete files nothing refers to any more. Never touches a live project."""

    from app.audio.storage import build_audio_asset_storage

    storage = build_audio_asset_storage(settings)
    async with database.session_factory() as session:
        try:
            reclaimed = await reclaim.reclaim_mix_storage(session, storage)
            await session.commit()
        finally:
            await storage.close()
        known = {
            "visual": {str(i) for i in (await session.scalars(select(VisualProject.id))).all()},
            "audio": {str(i) for i in (await session.scalars(select(AudioProject.id))).all()},
            "video": {str(i) for i in (await session.scalars(select(VideoProject.id))).all()},
            "shorts": {str(i) for i in (await session.scalars(select(ShortFormProject.id))).all()},
        }

    def run() -> tuple[int, int]:
        files = freed = 0
        for path, size in _leftover_dirs(settings, known):
            shutil.rmtree(path, ignore_errors=True)
            files += 1
            freed += size
        return files, freed

    folders, freed = await asyncio.to_thread(run)
    mix_freed = int(reclaimed.get("freed_bytes", 0))
    total = freed + mix_freed
    logger.info("storage_cleanup folders=%s freed_mb=%.1f", folders, total / 1e6)
    return {"freed_bytes": total, **disk(settings)}


async def _require_idle(session: AsyncSession, column: Any, status: Any, value: Any) -> None:
    active = await session.scalar(
        select(func.count()).select_from(column.class_).where(column == value, status.in_(_BUSY))
    )
    if active:
        raise StorageBusy(
            "This is still being produced. Wait for it to finish or cancel it, then delete."
        )


async def _delete_video(
    session: AsyncSession, settings: Settings, video: VideoProject
) -> list[Path]:
    await _require_idle(session, VideoRenderJob.video_project_id, VideoRenderJob.status, video.id)
    shorts = list(
        (
            await session.scalars(
                select(ShortFormProject).where(ShortFormProject.video_project_id == video.id)
            )
        ).all()
    )
    sources = [str(video.id)]
    paths = [_video_dir(settings, video.id)]
    for short in shorts:
        await _require_idle(
            session, ShortRenderJob.short_project_id, ShortRenderJob.status, short.id
        )
        sources.append(str(short.id))
        paths.append(_shorts_dir(settings, short.id))
    scheduled = await session.scalar(
        select(func.count())
        .select_from(PublishQueueItem)
        .where(
            PublishQueueItem.source_project_id.in_(sources),
            PublishQueueItem.status == "scheduled",
        )
    )
    if scheduled:
        raise StorageBusy(
            "This video is scheduled to publish. Remove it from the publishing plan first."
        )
    # Unpublished packages point at files that are about to go; published ones stay as history.
    source_ids = [uuid.UUID(value) for value in sources]
    published = select(Publication.package_id).where(Publication.state.in_(_PUBLISHED))
    await session.execute(
        delete(PublishingPackage).where(
            PublishingPackage.source_project_id.in_(source_ids),
            PublishingPackage.id.not_in(published),
        )
    )
    # The Production Studio film this video was handed off from shows the same film; it
    # would otherwise stay listed there after the user deleted the video.
    paths += await _delete_films(
        session, settings, await _films(session, SectionProduction.video_project_id, video.id)
    )
    await session.delete(video)
    return paths


def _section_working() -> set[str]:
    from app.sections.service import WORKING

    return set(WORKING)


async def _delete_films(
    session: AsyncSession, settings: Settings, films: list[SectionProduction]
) -> list[Path]:
    """Production Studio films go with what they were made from or handed off as."""
    paths: list[Path] = []
    for film in films:
        busy = await session.scalar(
            select(func.count())
            .select_from(ProductionSection)
            .where(
                ProductionSection.production_id == film.id,
                ProductionSection.status.in_(_section_working()),
            )
        )
        if busy:
            raise StorageBusy(
                f"“{film.title}” is being produced right now. Cancel its section in the "
                "Production Studio, then delete."
            )
        paths.append(_production_dir(settings, film.id))
        await session.delete(film)
    return paths


async def _films(session: AsyncSession, column: Any, value: Any) -> list[SectionProduction]:
    return list((await session.scalars(select(SectionProduction).where(column == value))).all())


async def _delete_audio(
    session: AsyncSession, settings: Settings, audio: AudioProject
) -> list[Path]:
    await _require_idle(session, AudioJob.audio_project_id, AudioJob.status, audio.id)
    await session.delete(audio)
    return [_audio_dir(settings, audio.id)]


async def _delete_visual(
    session: AsyncSession, settings: Settings, visual: VisualProject
) -> list[Path]:
    await _require_idle(
        session, VisualRenderJob.visual_project_id, VisualRenderJob.status, visual.id
    )
    await session.delete(visual)
    return [_visual_dir(settings, visual.id)]


async def _delete_script(
    session: AsyncSession, settings: Settings, script: ScriptProject
) -> list[Path]:
    if script.status in ("queued", "running"):
        raise StorageBusy("This script is still being written. Wait for it to finish, then delete.")
    paths: list[Path] = []
    for video in (
        await session.scalars(
            select(VideoProject).where(VideoProject.script_project_id == script.id)
        )
    ).all():
        paths += await _delete_video(session, settings, video)
    for audio in (
        await session.scalars(
            select(AudioProject).where(AudioProject.script_project_id == script.id)
        )
    ).all():
        paths += await _delete_audio(session, settings, audio)
    for visual in (
        await session.scalars(
            select(VisualProject).where(VisualProject.script_project_id == script.id)
        )
    ).all():
        paths += await _delete_visual(session, settings, visual)
    paths += await _delete_films(
        session, settings, await _films(session, SectionProduction.script_project_id, script.id)
    )
    await session.flush()
    await session.delete(script)
    return paths


async def delete_item(
    database: Database, settings: Settings, kind: str, item_id: uuid.UUID
) -> dict[str, Any]:
    """Delete one item with its files. Raises before anything is removed if it is in use."""

    if kind not in KINDS:
        raise StorageNotFound("Unknown item type.")
    models: dict[str, Any] = {
        "video": VideoProject,
        "audio": AudioProject,
        "visual": VisualProject,
        "script": ScriptProject,
        "dossier": ResearchDossier,
        "production": SectionProduction,
    }
    async with database.session_factory() as session:
        row = await session.get(models[kind], item_id)
        if row is None:
            raise StorageNotFound("That item no longer exists.")
        title = row.title
        if kind == "video":
            paths = await _delete_video(session, settings, row)
        elif kind == "audio":
            paths = await _delete_audio(session, settings, row)
        elif kind == "visual":
            paths = await _delete_visual(session, settings, row)
        elif kind == "script":
            paths = await _delete_script(session, settings, row)
        elif kind == "production":
            paths = await _delete_films(session, settings, [row])
        else:
            if row.status in ("queued", "running"):
                raise StorageBusy(
                    "This research is still running. Pause or finish it, then delete."
                )
            paths = []
            for script in (
                await session.scalars(
                    select(ScriptProject).where(ScriptProject.research_dossier_id == row.id)
                )
            ).all():
                paths += await _delete_script(session, settings, script)
            await session.flush()
            # The approved proposal it came from would otherwise reappear in the Research
            # Studio as if the dossier still existed; archive it (it stays in Proposal Review).
            proposal = await session.get(DocumentaryProposal, row.proposal_id)
            if proposal is not None and proposal.status == "approved":
                proposal.status = "archived"
            await session.delete(row)
        # Records first: if the database refuses, no file has been touched.
        await session.commit()

    def remove() -> int:
        freed = 0
        for path in paths:
            if path.is_dir():
                freed += _remove_dir(path)
            elif path.is_file():
                with contextlib.suppress(OSError):
                    freed += path.stat().st_size
                    path.unlink()
        return freed

    freed = await asyncio.to_thread(remove)
    logger.info("storage_deleted kind=%s id=%s freed_mb=%.1f", kind, item_id, freed / 1e6)
    return {
        "kind": kind,
        "id": str(item_id),
        "title": title,
        "freed_bytes": freed,
        **disk(settings),
    }
