"""Creative direction for one video: what makes it look like itself.

The style profile fixes the grammar every video shares (grade, pacing, captions,
transitions). The brief decides what this video is *made of*: its motif, the accent
colour that survives the monochrome grade, which signature graphics lead (people,
landscapes, 3D figures, globes, documents), how pictures are treated, and the style
of the AI illustrations made for it. It is built from the script itself and from the
briefs of earlier videos, so a new video deliberately avoids repeating the last
one's accent, motif and lead graphic.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any

# Accents chosen to read on black and white: one strong colour, never more.
ACCENTS: dict[str, tuple[int, int, int]] = {
    "red": (226, 52, 46),
    "amber": (255, 196, 40),
    "cyan": (64, 200, 226),
    "acid": (190, 230, 60),
    "orange": (255, 122, 36),
    "magenta": (230, 60, 150),
}

MOTIFS: dict[str, dict[str, Any]] = {
    "human": {
        "words": (
            "people",
            "person",
            "men",
            "women",
            "children",
            "families",
            "workers",
            "crowd",
            "population",
            "citizens",
            "patients",
            "victims",
            "soldiers",
            "prisoners",
            "users",
            "customers",
            "family",
            "community",
            "survivors",
            "residents",
            "voters",
        ),
        "signatures": ("crowd", "document", "blocks"),
        "accents": ("red", "amber", "orange"),
        "ai": "cinematic 3D rendered people, documentary diorama, dramatic rim light",
    },
    "cartographic": {
        "words": (
            "island",
            "ocean",
            "sea",
            "coast",
            "border",
            "empire",
            "country",
            "continent",
            "route",
            "voyage",
            "expedition",
            "city",
            "river",
            "desert",
            "war",
            "invasion",
        ),
        "signatures": ("globe", "terrain", "dateflip"),
        "accents": ("amber", "cyan", "red"),
        "ai": "3D relief model landscape, aerial view, museum diorama, volumetric haze",
    },
    "cosmic": {
        "words": (
            "volcano",
            "eruption",
            "earthquake",
            "asteroid",
            "planet",
            "climate",
            "storm",
            "tsunami",
            "space",
            "star",
            "explosion",
            "ash",
            "sky",
            "glacier",
        ),
        "signatures": ("terrain", "globe", "blocks"),
        "accents": ("orange", "red", "cyan"),
        "ai": "epic 3D environment render, scale shot, cinematic natural disaster, haze",
    },
    "industrial": {
        "words": (
            "company",
            "market",
            "billion",
            "million",
            "price",
            "profit",
            "factory",
            "brand",
            "industry",
            "economy",
            "bank",
            "stock",
            "dollars",
            "sales",
            "trade",
            "oil",
        ),
        "signatures": ("blocks", "document", "crowd"),
        "accents": ("acid", "red", "amber"),
        "ai": "isometric 3D render, glossy materials, studio product lighting, dark set",
    },
    "technical": {
        "words": (
            "skin",
            "cell",
            "brain",
            "body",
            "virus",
            "chemical",
            "molecule",
            "science",
            "research",
            "study",
            "scientists",
            "drug",
            "protein",
            "machine",
            "computer",
            "ai",
        ),
        "signatures": ("blocks", "crowd", "document"),
        "accents": ("cyan", "magenta", "acid"),
        "ai": "3D scientific visualisation, macro render, clean studio light, dark background",
    },
    "archive": {
        "words": (
            "king",
            "queen",
            "president",
            "trial",
            "court",
            "letter",
            "murder",
            "police",
            "mafia",
            "crime",
            "secret",
            "spy",
            "century",
            "history",
            "ancient",
            "records",
        ),
        "signatures": ("document", "dateflip", "crowd"),
        "accents": ("red", "amber", "orange"),
        "ai": "2D editorial illustration, halftone collage, archival poster style",
    },
}

TREATMENTS = ("parallax", "photo", "callout")


@dataclass
class CreativeBrief:
    seed: int = 0
    motif: str = "archive"
    accent_name: str = "amber"
    accent: tuple[int, int, int] = ACCENTS["amber"]
    signatures: list[str] = field(default_factory=lambda: ["document", "dateflip", "crowd"])
    treatments: list[str] = field(default_factory=lambda: list(TREATMENTS))
    ai_style: str = MOTIFS["archive"]["ai"]
    pictures_per_scene: int = 3
    ai_per_scene: int = 1
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["accent"] = list(self.accent)
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> CreativeBrief | None:
        if not data:
            return None
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        if "accent" in known:
            known["accent"] = tuple(int(c) for c in known["accent"])[:3]
        return cls(**known)

    def wants(self, kind: str) -> bool:
        return kind in self.signatures

    def treatment(self, number: int) -> str:
        return self.treatments[number % len(self.treatments)] if self.treatments else "parallax"

    def ai_prompt(self, subject: str) -> str:
        subject = " ".join(subject.split())[:220]
        return (
            f"{subject}. {self.ai_style}, black and white with {self.accent_name} accent, no text"
        )


def _seed(key: str) -> int:
    return int(hashlib.sha256(key.encode()).hexdigest()[:8], 16)


def score_motifs(text: str) -> dict[str, int]:
    words = re.findall(r"[a-z]+", text.lower())
    counts: dict[str, int] = {}
    for word in words:
        counts[word] = counts.get(word, 0) + 1
    return {m: sum(counts.get(w, 0) for w in spec["words"]) for m, spec in MOTIFS.items()}


def build_brief(
    project_id: str, title: str, text: str, previous: list[dict[str, Any]] | None = None
) -> CreativeBrief:
    """Direct one video from its own script, steering away from recent videos."""
    previous = [p for p in previous or [] if isinstance(p, dict)]
    last = previous[-3:]
    seed = _seed(f"{project_id}:{title}")
    scores = score_motifs(f"{title} {title} {text}")
    ranked = sorted(MOTIFS, key=lambda m: (-scores[m], (seed + len(m)) % 7))
    reasons: list[str] = []
    motif = ranked[0]
    if scores[motif] == 0:
        motif = list(MOTIFS)[seed % len(MOTIFS)]
        reasons.append("no strong topic words: motif drawn from the project")
    else:
        reasons.append(f"motif {motif}: {scores[motif]} topic words in the script")
    spec = MOTIFS[motif]
    used_accents = [str(p.get("accent_name")) for p in last]
    accent_name = next(
        (a for a in spec["accents"] if a not in used_accents),
        next((a for a in ACCENTS if a not in used_accents), spec["accents"][0]),
    )
    if accent_name != spec["accents"][0]:
        reasons.append(f"accent {accent_name}: recent videos used {', '.join(used_accents)}")
    signatures = list(spec["signatures"])
    # Lead with a graphic the previous video did not lead with.
    last_lead = str((last[-1].get("signatures") or [""])[0]) if last else ""
    if signatures[0] == last_lead and len(signatures) > 1:
        signatures = signatures[1:] + signatures[:1]
        reasons.append(f"lead graphic {signatures[0]}: the last video led with {last_lead}")
    # Second-strongest topic adds its lead graphic, so mixed scripts get both worlds.
    if len(ranked) > 1 and scores[ranked[1]] > 0:
        extra = MOTIFS[ranked[1]]["signatures"][0]
        if extra not in signatures:
            signatures.append(extra)
    rotate = seed % len(TREATMENTS)
    treatments = list(TREATMENTS[rotate:] + TREATMENTS[:rotate])
    return CreativeBrief(
        seed=seed % 100000,
        motif=motif,
        accent_name=accent_name,
        accent=ACCENTS[accent_name],
        signatures=signatures,
        treatments=treatments,
        ai_style=spec["ai"],
        reasons=reasons,
    )
