"""The parameters a production profile hands to the scene renderer.

``Look`` is the narrow, typed slice of a documentary style profile that the
Origins renderer reads at render time: grade, palette, pacing, transition mix,
camera restraint, callouts, light-ground share and captions. A spec without a
look renders exactly as before (the house defaults), so existing projects are
unchanged.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

TRANSITIONS = ("cut", "dissolve", "zoom", "whip", "leak")


@dataclass(frozen=True)
class Look:
    profile: str = "house"
    saturation: float = 1.0
    contrast: float = 1.0
    grain: float = 1.0
    vignette: float = 1.0
    accent: tuple[int, int, int] = (255, 200, 44)
    highlight: str = "marker"
    light_share: float = 0.0
    min_beat: float = 2.5
    target_beat: float = 4.0
    max_beat: float = 5.5
    transitions: dict[str, float] = field(
        default_factory=lambda: {"cut": 0.4, "dissolve": 0.0, "zoom": 0.2, "whip": 0.3, "leak": 0.1}
    )
    static_share: float = 0.0
    max_zoom: float = 1.07
    callouts: bool = False
    corner_tag: bool = True
    captions: dict[str, Any] = field(default_factory=dict)
    # "colour" when the film's own pictures are colour (keep colour, ignore the profile's
    # black and white), "mono" when they are mostly black and white, "auto" per picture.
    palette: str = "auto"

    @property
    def is_house(self) -> bool:
        return self.profile == "house"

    @classmethod
    def from_profile(cls, profile: dict[str, Any] | None) -> Look:
        """Build from a full style profile (``documentary_style_profile.yaml``)."""
        if not profile:
            return cls()
        render = dict(profile.get("render") or {})
        grade = dict(render.get("grade") or {})
        palette = dict(render.get("palette") or {})
        pacing = dict(render.get("pacing") or {})
        camera = dict(render.get("camera") or {})
        mix = {
            k: float(v)
            for k, v in dict(render.get("transitions") or {}).items()
            if k in TRANSITIONS
        }
        lo = float(pacing.get("min_beat") or 2.5)
        mid = max(float(pacing.get("target_beat") or 4.0), lo)
        hi = max(float(pacing.get("max_beat") or 5.5), mid + 0.3)
        return cls(
            profile=f"{profile.get('name') or 'profile'} v{profile.get('version') or 1}",
            saturation=float(grade.get("saturation", 1.0)),
            contrast=float(grade.get("contrast", 1.0)),
            grain=float(grade.get("grain", 1.0)),
            vignette=float(grade.get("vignette", 1.0)),
            accent=tuple(int(c) for c in (palette.get("accent") or (255, 200, 44)))[:3],  # type: ignore[arg-type]
            highlight=str(palette.get("highlight") or "marker"),
            light_share=float(render.get("light_ground_share") or 0.0),
            min_beat=lo,
            target_beat=mid,
            max_beat=hi,
            transitions=mix or cls().transitions,
            static_share=float(camera.get("static_share") or 0.0),
            max_zoom=float(camera.get("max_zoom") or 1.07),
            callouts=bool(render.get("callouts")),
            corner_tag=bool(render.get("corner_tag", True)),
            captions=dict(profile.get("captions") or {}),
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Look:
        """Rebuild from ``to_dict`` output carried inside a render spec."""
        if not data:
            return cls()
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        if "accent" in known:
            known["accent"] = tuple(known["accent"])[:3]
        return cls(**known)

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["accent"] = list(self.accent)
        return out

    def pick_transition(self, number: int, preferred: str) -> str:
        """A transition for beat ``number``: the beat's own preference if the profile uses
        that family, else a deterministic draw from the profile's mix (no randomness, so a
        re-render is identical)."""
        family = "whip" if preferred.startswith("whip") else preferred
        weights = self.transitions
        if self.is_house:
            return preferred
        if weights.get(family, 0) >= 0.15:
            return preferred
        total = sum(weights.values()) or 1.0
        # Low-discrepancy walk over the cumulative mix: shares come out right over a scene.
        point = (number * 0.6180339887) % 1.0
        acc = 0.0
        for name in TRANSITIONS:
            acc += weights.get(name, 0) / total
            if point < acc:
                if name == "whip":
                    return "whip_left" if number % 2 else "whip_right"
                return name
        return "cut"

    def wants_light(self, number: int, kind: str) -> bool:
        """Light-ground beats (maps, globes, documents) in the profile's share of time."""
        return self.light_share >= 0.05 and kind in {"map", "globe"}

    def camera_still(self, number: int) -> bool:
        if self.static_share <= 0:
            return False
        return (number * 0.754877666) % 1.0 < self.static_share
