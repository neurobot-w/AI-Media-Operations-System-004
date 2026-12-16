"""Helpers that scope lists and runs to the active niche."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.intelligence.niche_presets import DEFAULT_PRESET_SLUG
from app.models import DiscoveryRun, NicheConfiguration


async def active_niche_slug(session: Any) -> str:
    """The niche every list and discovery run is scoped to."""
    config = await session.get(NicheConfiguration, "default")
    return str(config.active_niche) if config and config.active_niche else DEFAULT_PRESET_SLUG


def _niche_run_ids(niche_slug: str) -> Any:
    return select(DiscoveryRun.id).where(DiscoveryRun.niche_slug == niche_slug)
