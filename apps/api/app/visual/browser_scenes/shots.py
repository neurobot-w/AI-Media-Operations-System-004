"""One motion-graphic shot for a sentence, rendered to film.

``make`` decides what to draw (a scene written by the director model when one is
configured and its scene passes its checks, otherwise the house scene for the sentence),
renders it in the browser renderer and returns a record of what was made, or None when
the sentence is better served by a picture.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.services.llm.base import LLMProvider
from app.visual.browser_scenes import author, browser, house

logger = logging.getLogger(__name__)

__all__ = ["available", "make", "wants"]


def available() -> bool:
    return browser.find_browser() is not None


def wants(text: str, *, names: list[str] | None = None, subject: str = "",
          avoid: str = "") -> tuple[str, dict[str, Any]] | None:  # fmt: skip
    return house.plan(text, names=names, subject=subject, avoid=avoid)


async def make(*, text: str, planned: tuple[str, dict[str, Any]] | None, label: str,
               number: int, seconds: float, accent: Any, folder: Path, output: Path,
               fps: int = browser.FPS, provider: LLMProvider | None = None,
               rounds: int = 2, context: str = "") -> dict[str, Any] | None:  # fmt: skip
    scene: dict[str, Any] | None = None
    if provider is not None:
        try:
            scene = await author.write(
                provider, sentence=text, label=label, seconds=seconds, accent=accent,
                folder=folder, context=context, rounds=rounds,
                suggestion=planned[0] if planned else "",
            )  # fmt: skip
        except browser.BrowserUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - the house scene stands
            logger.warning("scene_author_error", extra={"error": type(exc).__name__})
    if scene is None:
        if planned is None:
            return None
        scene = house.build(planned[0], planned[1], label=label, number=number, accent=accent)
    record = await browser.render(scene, seconds=seconds, folder=folder, output=output, fps=fps)
    return record | {
        "kind": scene["kind"],
        "camera": scene.get("camera", ""),
        "written_by": (scene.get("author") or {}).get("model") or "house scene",
        "author": scene.get("author"),
    }
