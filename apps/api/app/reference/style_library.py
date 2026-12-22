"""The reference library: written dissections of films we study, and the house style.

``house_style()`` is the guide the creative director reads on every section it
directs. The dissections beside it are the evidence: what was seen and measured in
each reference film. See ``library/README.md``.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

LIBRARY = Path(__file__).with_name("library")


@cache
def house_style() -> str:
    """The house style guide: rules every film follows, and choices each film makes."""
    path = LIBRARY / "house_style.md"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def dissections() -> dict[str, Path]:
    """Every film dissection in the library, by name."""
    return {
        path.stem: path
        for path in sorted(LIBRARY.glob("*.md"))
        if path.stem not in {"README", "house_style"}
    }
