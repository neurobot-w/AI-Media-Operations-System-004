"""Audience & retention intelligence (Phase 10).

Maps structurally-intact platform retention points onto Phase 7 script
scenes (``ScriptScene`` cumulative ``estimated_duration_seconds``) and Phase 4
narration blocks (``NarrationBlock`` via ``narration_block_ids``). The mapping
is deterministic time arithmetic — no AI involved. Instagram/TikTok have no
retention curve, so this only runs for platforms that supply one (YouTube).
"""

from __future__ import annotations

from typing import Any

from app.models.analytics import AnalyticsRetentionPoint
from app.models.storytelling import NarrationBlock, ScriptScene, ScriptVersion
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def _latest_version_id(session: AsyncSession) -> Any | None:
    version = (
        (
            await session.execute(
                select(ScriptVersion).order_by(ScriptVersion.created_at.desc()).limit(1)
            )
        )
        .scalars()
        .first()
    )
    return version.id if version else None


async def scene_timeline(
    session: AsyncSession, *, version_id: Any | None = None
) -> list[dict[str, Any]]:
    """Ordered scenes with cumulative start/end ratios (0..1)."""
    vid = version_id or await _latest_version_id(session)
    if vid is None:
        return []
    scenes = (
        (
            await session.execute(
                select(ScriptScene)
                .where(ScriptScene.version_id == vid)
                .order_by(ScriptScene.order_index)
            )
        )
        .scalars()
        .all()
    )
    total = sum(max(s.estimated_duration_seconds, 0) for s in scenes)
    if total <= 0:
        return []
    out: list[dict[str, Any]] = []
    cumulative = 0
    for scene in scenes:
        duration = max(scene.estimated_duration_seconds, 0)
        start = cumulative / total
        cumulative += duration
        end = cumulative / total
        out.append(
            {
                "scene_id": str(scene.id),
                "scene_key": scene.scene_key,
                "order_index": scene.order_index,
                "title": scene.title,
                "visual_category": scene.visual_category,
                "duration_seconds": duration,
                "ratio_start": round(start, 4),
                "ratio_end": round(end, 4),
                "narration_block_ids": list(scene.narration_block_ids or []),
            }
        )
    return out


async def map_retention_to_scenes(
    session: AsyncSession,
    *,
    platform: str,
    content_ref: str,
    version_id: Any | None = None,
    min_points: int = 3,
) -> dict[str, Any]:
    """Join the newest retention curve for ``content_ref`` with scene ranges.

    Returns per-scene retention aggregates + the biggest drop scene, or an
    honest ``status`` explaining why mapping is unavailable (no curve, no
    script version, too few points).
    """
    points = (
        (
            await session.execute(
                select(AnalyticsRetentionPoint)
                .where(
                    AnalyticsRetentionPoint.platform == platform,
                    AnalyticsRetentionPoint.content_ref == content_ref,
                )
                .order_by(AnalyticsRetentionPoint.collected_at.desc())
            )
        )
        .scalars()
        .all()
    )
    # Keep only the newest capture (one curve).
    if not points:
        return {
            "status": "unavailable",
            "reason": "no_retention_curve_for_content",
            "platform": platform,
            "content_ref": content_ref,
            "scenes": [],
        }
    newest = points[0].collected_at
    curve = sorted(
        [p for p in points if p.collected_at == newest],
        key=lambda p: p.ratio,
    )
    if len(curve) < min_points:
        return {
            "status": "insufficient_data",
            "reason": f"only_{len(curve)}_points",
            "platform": platform,
            "content_ref": content_ref,
            "scenes": [],
        }

    timeline = await scene_timeline(session, version_id=version_id)
    if not timeline:
        return {
            "status": "unavailable",
            "reason": "no_script_scene_timeline",
            "platform": platform,
            "content_ref": content_ref,
            "curve_points": len(curve),
            "scenes": [],
        }

    scene_rows: list[dict[str, Any]] = []
    for scene in timeline:
        lo, hi = scene["ratio_start"], scene["ratio_end"]
        inside = [p for p in curve if lo <= p.ratio <= hi and p.audience_watch_ratio is not None]
        if not inside:
            # Nearest point for edge scenes.
            inside = (
                [
                    min(
                        curve,
                        key=lambda p: abs(p.ratio - min(max((lo + hi) / 2, 0.0), 1.0)),
                    )
                ]
                if any(p.audience_watch_ratio is not None for p in curve)
                else []
            )
        ratios = [p.audience_watch_ratio for p in inside if p.audience_watch_ratio is not None]
        rel = [
            p.relative_retention_performance
            for p in inside
            if p.relative_retention_performance is not None
        ]
        avg_ratio = sum(ratios) / len(ratios) if ratios else None
        avg_rel = sum(rel) / len(rel) if rel else None
        first = ratios[0] if ratios else None
        last = ratios[-1] if ratios else None
        drop = round((first - last) * 100.0, 2) if first is not None and last is not None else None
        # Narration detail for the scene.
        narration: list[dict[str, Any]] = []
        if scene["narration_block_ids"]:
            blocks = (
                (
                    await session.execute(
                        select(NarrationBlock).where(
                            NarrationBlock.id.in_([b for b in scene["narration_block_ids"]])
                        )
                    )
                )
                .scalars()
                .all()
            )
            narration = [
                {
                    "block_id": str(b.id),
                    "block_key": b.block_key,
                    "excerpt": (b.text or "")[:180],
                }
                for b in sorted(blocks, key=lambda b: b.order_index)
            ]
        scene_rows.append(
            {
                **scene,
                "point_count": len(ratios),
                "avg_watch_ratio": (round(avg_ratio, 4) if avg_ratio is not None else None),
                "avg_relative_performance": (round(avg_rel, 4) if avg_rel is not None else None),
                "drop_within_scene_pct": drop,
                "narration": narration,
            }
        )

    with_drop = [s for s in scene_rows if s["drop_within_scene_pct"] is not None]
    biggest_drop = max(with_drop, key=lambda s: s["drop_within_scene_pct"]) if with_drop else None
    return {
        "status": "ok",
        "platform": platform,
        "content_ref": content_ref,
        "curve_points": len(curve),
        "scenes": scene_rows,
        "biggest_drop_scene_id": (biggest_drop["scene_id"] if biggest_drop else None),
        "biggest_drop_pct": (biggest_drop["drop_within_scene_pct"] if biggest_drop else None),
        "note": (
            "Retention-to-scene mapping is arithmetic over scene durations; "
            "drop attribution is correlational, not causal."
        ),
    }
