"""Shared niche-to-pipeline context helpers.

The Intelligence Settings niche (target audience + enabled taxonomy) seeds
proposal generation already; these helpers carry the same context into style
bible generation (visual/audio) and the dashboard so a niche switch adapts the
whole system without extra clicks.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import NicheCategory, NicheConfiguration

MAX_CATEGORY_NAMES = 8


async def load_niche_summary(session: AsyncSession) -> dict[str, Any] | None:
    """Return a serializable snapshot of the default niche, or None."""
    niche = await session.get(NicheConfiguration, "default")
    if niche is None:
        return None
    categories = list(
        (
            await session.scalars(
                select(NicheCategory)
                .where(NicheCategory.enabled.is_(True))
                .order_by(NicheCategory.name)
            )
        ).all()
    )
    from app.intelligence.niche_presets import preset_for_active

    preset = preset_for_active(niche.active_niche, niche.niche_label)
    return {
        "active_niche": niche.active_niche,
        "label": niche.niche_label,
        "editing_style": preset.editing_style,
        "target_audience": " ".join((niche.target_audience or "").split()),
        "category_names": [row.name for row in categories if row.name][:MAX_CATEGORY_NAMES],
        "regions": [str(value) for value in (niche.target_regions or [])],
        "updated_at": niche.updated_at,
    }


def niche_context_text(
    summary: dict[str, Any] | None, *, max_len: int = 600, include_editing_style: bool = False
) -> str:
    """Render a niche summary as a compact style/voice context string."""
    if not summary:
        return ""
    parts: list[str] = []
    label = str(summary.get("label") or "").strip()
    if label:
        parts.append(f"niche: {label}")
    style = str(summary.get("editing_style") or "").strip()
    if style and include_editing_style:  # never for audio: narrator voice stays constant
        parts.append(f"editing style: {style}")
    audience = str(summary.get("target_audience") or "").strip()
    if audience:
        parts.append(f"audience: {audience}")
    names = [str(name) for name in summary.get("category_names") or []]
    if names:
        parts.append("focus areas: " + ", ".join(names))
    return "; ".join(parts)[:max_len]
