"""Give storage back after programme mixes that failed or were replaced.

A mix writes a master and one stem per track as uncompressed PCM (about 17 MB a minute
each at 48 kHz, 24-bit stereo), and every file is saved as soon as it is ready. A mix
that failed part-way used to leave those files behind, and a few failures filled the
volume so that no later mix could be saved.

Nothing a person can still use is removed: only the outputs of failed mix sessions, and
the stems of sessions that a newer finished mix has replaced. A file that is any
project's current master is never touched.
"""

from __future__ import annotations

import logging
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select

from app.models.audio import AudioAsset, AudioJob, AudioMixSession, AudioProject, AudioStem

logger = logging.getLogger(__name__)

# Space kept free beyond what a mix is expected to write.
HEADROOM_BYTES = 150_000_000
_ACTIVE = {"queued", "processing"}


def free_bytes(root: str | Path) -> int | None:
    """Free space under the storage root, or None when it cannot be measured."""
    try:
        path = Path(root).expanduser()
        while not path.exists() and path != path.parent:
            path = path.parent
        return int(shutil.disk_usage(path).free)
    except OSError:
        return None


def mix_bytes_needed(seconds: float, *, sample_rate: int, bit_depth: int, tracks: int) -> int:
    """What one mix writes: a stereo master, a stem per track, and a small preview."""
    pcm = float(seconds) * sample_rate * (bit_depth / 8) * 2
    return int(pcm * (1 + max(tracks, 0)) + seconds * 40_000) + HEADROOM_BYTES


async def session_assets(db: Any, session_id: uuid.UUID) -> list[AudioAsset]:
    """Every file one mix session saved (its key carries the session id)."""
    rows = await db.scalars(
        select(AudioAsset).where(AudioAsset.storage_key.like(f"%/mix-{session_id}-%"))
    )
    return list(rows.all())


async def discard_assets(db: Any, storage: Any, assets: list[AudioAsset]) -> int:
    """Delete these mix outputs, files and rows; returns the bytes given back."""
    freed = 0
    for asset in assets:
        key, size, asset_id = asset.storage_key, int(asset.size_bytes or 0), asset.id
        try:
            async with db.begin_nested():
                await db.execute(delete(AudioStem).where(AudioStem.audio_asset_id == asset_id))
                await db.execute(delete(AudioAsset).where(AudioAsset.id == asset_id))
        except Exception as exc:  # noqa: BLE001 - still referenced somewhere: keep it
            logger.warning("audio_reclaim_kept asset=%s: %s", asset_id, str(exc)[:200])
            continue
        try:
            await storage.delete(key)
        except Exception as exc:  # noqa: BLE001 - the row is gone; the file is an orphan
            logger.warning("audio_reclaim_file_left key=%s: %s", key, str(exc)[:200])
            continue
        freed += size
    await db.commit()
    return freed


async def discard_session(db: Any, storage: Any, session_id: uuid.UUID) -> int:
    """Remove what a failed mix session saved before it failed."""
    masters = set((await db.scalars(select(AudioProject.master_asset_id))).all())
    assets = [a for a in await session_assets(db, session_id) if a.id not in masters]
    return await discard_assets(db, storage, assets)


async def reclaim_mix_storage(db: Any, storage: Any) -> dict[str, int]:
    """Sweep every project: failed sessions lose their outputs, replaced ones their stems."""
    masters = {
        m for m in (await db.scalars(select(AudioProject.master_asset_id))).all() if m is not None
    }
    sessions = list(
        (
            await db.scalars(
                select(AudioMixSession).order_by(
                    AudioMixSession.audio_project_id, AudioMixSession.created_at.desc()
                )
            )
        ).all()
    )
    doomed: list[AudioAsset] = []
    finished_seen: set[uuid.UUID] = set()
    touched = 0
    for mix in sessions:
        newest_finished = (
            mix.status not in {"failed", "cancelled", *_ACTIVE}
            and mix.audio_project_id not in finished_seen
        )
        if newest_finished:
            finished_seen.add(mix.audio_project_id)
            continue
        unfinished = mix.status in _ACTIVE
        if unfinished:
            # Still at work, unless a restart cut its job off and nothing will finish it.
            job = await db.get(AudioJob, mix.job_id) if mix.job_id else None
            if job is not None and job.status in _ACTIVE:
                continue
        assets = await session_assets(db, mix.id)
        if not unfinished and mix.status not in {"failed", "cancelled"}:
            # An older finished mix: its master may still be in a video, its stems are not.
            assets = [a for a in assets if a.asset_type == "stem"]
        assets = [a for a in assets if a.id not in masters]
        if assets:
            touched += 1
            doomed.extend(assets)
    freed = await discard_assets(db, storage, doomed) if doomed else 0
    orphans = await _discard_orphan_files(db, storage)
    return {
        "sessions": touched,
        "files": len(doomed) + orphans[0],
        "freed_bytes": freed + orphans[1],
    }


async def _discard_orphan_files(db: Any, storage: Any) -> tuple[int, int]:
    """Mix files on disk with no record at all: a write the disk cut short."""
    root = getattr(storage, "root", None)
    if root is None:
        return 0, 0
    base = Path(root) / "audio"
    if not base.is_dir():
        return 0, 0
    files = [p for p in base.glob("*/*/mix-*") if p.is_file()]
    if not files:
        return 0, 0
    known = set(
        (
            await db.scalars(
                select(AudioAsset.storage_key).where(AudioAsset.storage_key.like("%/mix-%"))
            )
        ).all()
    )
    count = size = 0
    cutoff = time.time() - 900
    for path in files:
        key = path.relative_to(root).as_posix()
        try:
            stat = path.stat()
            if key in known or stat.st_mtime > cutoff:
                continue
            path.unlink()
        except OSError:
            continue
        count += 1
        size += stat.st_size
    return count, size
