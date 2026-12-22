"""One design per film, chosen from its own script.

A film is consistent inside (one world, one accent colour, one ground under every map,
count and card) and different from the film before it. Nothing here is a template that
every film passes through: the world and the accent come from what the script is about,
and when two films are about the same kind of thing the second one is steered away from
what the first one used.

The design is decided once, when the production starts, and stored in its creative
brief, so every section of the film is cut in the same world.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

# The worlds a film can live in (the story board's themes), with the ground the
# frame-drawn shots (maps, globes, counts) sit on so they belong to the same film.
WORLDS: dict[str, dict[str, Any]] = {
    "navy": {
        "ground": (9, 15, 27), "light_plates": False,
        "words": r"company|companies|billion|million|market|bank|trade|government|minister|"
                 r"president|election|tech|ai\b|chip|startup|investor|shares|deal|sanction|"
                 r"economy|geopolit|ceo|tariff|alliance|treaty|union|parliament",
        "accents": ("amber", "red", "cyan", "acid"),
    },
    "noir": {
        "ground": (8, 8, 10), "light_plates": False,
        "words": r"murder|killer|killed|crime|criminal|homicide|serial|kidnap|disappear|"
                 r"missing|detective|police|trial|court|prison|cult|massacre|execution|"
                 r"assassin|mafia|cartel|heist|spy|secret|classified|conspiracy",
        "accents": ("red", "orange", "amber", "magenta"),
    },
    "paper": {
        "ground": (10, 12, 16), "light_plates": True,
        "words": r"music|song|album|band|singer|festival|concert|artist|fashion|food|recipe|"
                 r"football|athlete|sport|celebrity|film|movie|culture|family|wedding|church|"
                 r"school|village|comedy|dance|art\b|tiktok|influencer|fans?\b",
        "accents": ("red", "orange", "magenta", "cyan"),
    },
    "slate": {
        "ground": (10, 17, 18), "light_plates": False,
        "words": r"ocean|sea\b|ship|island|river|climate|ice|arctic|storm|earthquake|"
                 r"species|forest|animal|virus|disease|medicine|hospital|vaccine|science|"
                 r"scientist|space|rocket|satellite|orbit|planet|energy|nuclear|reactor|"
                 r"pipeline|oil|gas\b|mine|mineral|strait|port\b|canal",
        "accents": ("cyan", "acid", "amber", "orange"),
    },
    "ember": {
        "ground": (18, 12, 9), "light_plates": False,
        "words": r"war\b|army|soldier|battle|invasion|empire|emperor|king\b|queen|dynasty|"
                 r"ancient|century|medieval|colony|colonial|revolution|rebel|famine|plague|"
                 r"volcano|eruption|fire\b|desert|temple|pharaoh|crusade|siege|kingdom",
        "accents": ("orange", "amber", "red", "acid"),
    },
}  # fmt: skip

ACCENTS: dict[str, tuple[int, int, int]] = {
    "red": (226, 52, 46),
    "amber": (255, 196, 40),
    "cyan": (64, 200, 226),
    "acid": (190, 230, 60),
    "orange": (255, 122, 36),
    "magenta": (230, 60, 150),
}

# What a colour is about, so the accent means something in this story.
_ACCENT_WORDS = {
    "red": r"killed|dead|death|blood|war\b|attack|crisis|collapse|danger|threat|ban\b|"
           r"sanction|tariff|fraud|scandal|murder",
    "amber": r"gold|money|billion|million|profit|price|oil|fortune|wealth|empire|power",
    "cyan": r"ocean|sea\b|ice|water|tech|data|ai\b|chip|signal|network|satellite|space",
    "acid": r"forest|species|climate|growth|energy|green|nuclear|virus|toxic|chemical",
    "orange": r"fire|volcano|eruption|desert|heat|rocket|launch|explosion|sun\b|rust",
    "magenta": r"music|fashion|celebrity|fans?\b|culture|pop\b|festival|art\b|brand",
}  # fmt: skip


def _seed(key: str) -> int:
    return int(hashlib.sha256(key.encode()).hexdigest()[:8], 16)


def _count(pattern: str, low: str) -> int:
    return len(re.findall(pattern, low))


def design(
    title: str, text: str, previous: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """The film's world and accent, with the reason for each.

    ``previous`` holds the designs of the films made just before this one (newest last).
    A world or accent the last film used is passed over when this script has another
    that fits it nearly as well, so two films in a row do not share a look by default.
    """
    low = f"{title} {title} {text}".lower()
    seed = _seed(title)
    recent = [p for p in (previous or []) if isinstance(p, dict)][-3:]
    last_world = str(recent[-1].get("world") or "") if recent else ""
    used_accents = [str(p.get("accent_name") or "") for p in recent]
    reasons: list[str] = []

    scores = {name: _count(spec["words"], low) for name, spec in WORLDS.items()}
    order = sorted(WORLDS, key=lambda n: (-scores[n], (seed + len(n) * 7) % 11))
    world = order[0]
    if scores[world] == 0:
        world = list(WORLDS)[seed % len(WORLDS)]
        order = [world, *[n for n in WORLDS if n != world]]
        reasons.append(f"world {world}: no strong topic words, drawn from the title")
    else:
        reasons.append(f"world {world}: {scores[world]} of its topic words in the script")
    if world == last_world:
        # Another world that fits at least two thirds as well is taken instead.
        other = next(
            (n for n in order[1:] if scores[n] >= max(1, scores[world] * 2 // 3)),
            None if scores[world] else order[1],
        )
        if other:
            reasons.append(f"world {other} instead of {world}: the last film used {world}")
            world = other

    spec = WORLDS[world]
    meaning = {name: _count(pattern, low) for name, pattern in _ACCENT_WORDS.items()}
    ranked = sorted(
        spec["accents"],
        key=lambda a: (-meaning[a], (seed + spec["accents"].index(a)) % len(spec["accents"])),
    )
    accent = next((a for a in ranked if a not in used_accents), ranked[0])
    why = f"{meaning[accent]} of its words in the script" if meaning[accent] else "from the title"
    if any(used_accents):
        why += f"; recent films used {', '.join(a for a in used_accents if a)}"
    reasons.append(f"accent {accent}: {why}")
    return {
        "world": world,
        "accent_name": accent,
        "accent": list(ACCENTS[accent]),
        "ground": list(spec["ground"]),
        "light_plates": bool(spec["light_plates"]),
        "design_reasons": reasons,
    }
