"""The validated plan of one shot: what is on screen, how the camera moves, what sounds.

Every shot of a section is checked against this schema before a frame is drawn. All
times are whole frames of the section, so picture, captions and sound cues land on the
same frame in the render and in the final assembly.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.audio.sfx import SFX_NAMES
from app.visual import cinema

KINDS = (
    "footage", "still", "photo", "parallax", "annotated", "quote", "document", "evidence",
    "redacted", "map", "globe", "number", "year", "dateflip", "countdown", "timeline", "name",
    "chapter", "statement", "crowd", "terrain", "blocks", "network", "versions", "atmosphere",
    "evidence_board", "collage",
)  # fmt: skip
TRANSITIONS = (
    "cut", "dissolve", "zoom", "whip_left", "whip_right", "leak", *cinema.TRANSITIONS,
)  # fmt: skip
# How each kind is made: flat graphics, layered planes, or a rendered 3D scene.
RENDERER = {
    "parallax": "2.5d", "atmosphere": "2.5d", "globe": "2.5d", "terrain": "2.5d",
    "crowd": "2.5d", "blocks": "2.5d", "redacted": "2.5d", "evidence_board": "2.5d",
    "collage": "2.5d",
}  # fmt: skip
TEXT_KINDS = ("statement", "name", "quote", "chapter")


class CameraKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    zoom: float = Field(default=1.0, ge=1.0, le=1.6)
    cx: float = Field(default=0.5, ge=0.0, le=1.0)
    cy: float = Field(default=0.5, ge=0.0, le=1.0)


class CameraSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    move: Literal[cinema.CAMERA_MOVES] = "static"  # type: ignore[valid-type]
    start: CameraKey = Field(default_factory=CameraKey)
    end: CameraKey = Field(default_factory=CameraKey)
    easing: Literal[cinema.EASINGS] = "ease_in_out"  # type: ignore[valid-type]
    own: bool = False  # the beat animates its own camera (a clip, a Ken Burns still)


class TransitionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal[TRANSITIONS] = "cut"  # type: ignore[valid-type]
    frames: int = Field(default=0, ge=0, le=60)
    reason: str = Field(default="", max_length=200)


class AudioCue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    frame: int = Field(ge=0)
    sfx: Literal[SFX_NAMES]  # type: ignore[valid-type]
    event: str = Field(default="", max_length=80)


class SceneSpec(BaseModel):
    """One shot, frame-accurate."""

    model_config = ConfigDict(extra="forbid")

    shot_id: str = Field(min_length=1, max_length=40)
    kind: Literal[KINDS]  # type: ignore[valid-type]
    renderer: Literal["2d", "2.5d", "3d", "footage"] = "2d"
    start_frame: int = Field(ge=0)
    end_frame: int = Field(gt=0)
    frames: int = Field(gt=0)
    fps: int = Field(ge=12, le=60)
    intent: str = Field(default="", max_length=40)
    emphasis: float = Field(default=0.0, ge=0.0, le=1.0)
    reason: str = Field(default="", max_length=300)
    camera: CameraSpec = Field(default_factory=CameraSpec)
    transition_in: TransitionSpec = Field(default_factory=TransitionSpec)
    audio_cues: list[AudioCue] = Field(default_factory=list, max_length=40)
    layers: list[str] = Field(default_factory=list, max_length=8)
    asset_ids: list[str] = Field(default_factory=list, max_length=8)
    text_on_screen: bool = False
    words_on_screen: int = Field(default=0, ge=0, le=80)

    @model_validator(mode="after")
    def _consistent(self) -> SceneSpec:
        if self.end_frame - self.start_frame != self.frames:
            raise ValueError("frames must equal end_frame - start_frame")
        if self.transition_in.frames >= self.frames:
            raise ValueError("the transition is longer than the shot")
        late = [c for c in self.audio_cues if c.frame >= self.frames]
        if late:
            raise ValueError(f"{len(late)} sound cue(s) fall after the end of the shot")
        pictures = {"still", "photo", "parallax", "annotated", "footage", "evidence_board",
                    "collage"}  # fmt: skip
        if self.kind in pictures and not self.asset_ids and self.renderer != "3d":
            raise ValueError(f"a {self.kind} shot needs an asset")
        return self


def from_shot(shot: dict[str, Any], fps: int) -> SceneSpec:
    """The spec of a storyboard shot (raises ``pydantic.ValidationError`` when wrong)."""
    beat = shot.get("beat") or {}
    direction = shot.get("direction") or {}
    kind = str(shot.get("kind"))
    is_3d = any(a.get("asset_type") == "3d_generated" for a in shot.get("assets") or [])
    camera = beat.get("camera")
    transition = str(beat.get("transition") or "cut")
    seconds = float(beat.get("transition_seconds") or 0) or (
        0.0 if transition == "cut" else 0.6 if transition in {"dissolve", "iris", "dip_black",
                                                               "dip_white"} else 0.3
    )  # fmt: skip
    frames = int(shot["frames"])
    layers = ["picture" if kind in {"still", "photo", "parallax", "annotated", "footage",
                                    "evidence_board", "collage"}
              else "graphic"]  # fmt: skip
    if beat.get("particles") or kind == "atmosphere":
        layers.append("particles")
    if beat.get("callout") or kind == "annotated":
        layers.append("callouts")
    if beat.get("backdrop"):
        layers.append("backdrop")
    layers.append("grade")
    words = len(str(beat.get("text") or beat.get("phrase") or "").split())
    if kind == "versions":
        words = sum(
            len(str((beat.get(side) or {}).get("text") or "").split())
            for side in ("left", "right")
        )
    return SceneSpec(
        shot_id=str(shot["shot_id"]),
        kind=kind,
        renderer="3d" if is_3d else "footage" if kind == "footage" else RENDERER.get(kind, "2d"),
        start_frame=int(shot["start_frame"]),
        end_frame=int(shot["end_frame"]),
        frames=frames,
        fps=fps,
        intent=str(direction.get("intent") or ""),
        emphasis=float(direction.get("emphasis") or 0.0),
        reason=str(direction.get("reason") or "")[:300],
        camera=(
            CameraSpec(**{k: camera[k] for k in ("move", "start", "end", "easing") if k in camera})
            if isinstance(camera, dict) and camera.get("start")
            else CameraSpec(own=True)
        ),
        transition_in=TransitionSpec(
            kind=transition,
            frames=min(round(seconds * fps), max(frames - 1, 0)),
            reason=str(direction.get("transition_reason") or "")[:200],
        ),
        audio_cues=[
            AudioCue(frame=min(round(float(e["t"]) * fps), frames - 1), sfx=e["sfx"],
                     event=str(e.get("event") or kind))
            for e in shot.get("sound_effects") or []
            if float(e["t"]) * fps < frames
        ],  # fmt: skip
        layers=layers,
        asset_ids=[str(a.get("asset_id")) for a in shot.get("assets") or [] if a.get("asset_id")],
        text_on_screen=kind in TEXT_KINDS or kind == "versions",
        words_on_screen=min(words, 80),
    )


def validate_board(shots: list[dict[str, Any]], frames: int, fps: int) -> dict[str, Any]:
    """Attach a validated spec to every shot; report what does not hold.

    Checks each shot against the schema and the section as a whole: shots tile the
    section with no gap or overlap and end exactly on its last frame.
    """
    from pydantic import ValidationError

    problems: list[str] = []
    cursor = 0
    for shot in shots:
        try:
            shot["scene_spec"] = from_shot(shot, fps).model_dump(mode="json")
        except ValidationError as error:
            shot["scene_spec"] = None
            for issue in error.errors()[:3]:
                where = ".".join(str(p) for p in issue["loc"])
                problems.append(f"{shot.get('shot_id')}: {where}: {issue['msg']}")
        if int(shot["start_frame"]) != cursor:
            problems.append(
                f"{shot.get('shot_id')} starts on frame {shot['start_frame']}, expected {cursor}"
            )
        cursor = int(shot["end_frame"])
    if cursor != frames:
        problems.append(f"shots end on frame {cursor}, the section has {frames}")
    return {
        "valid": not problems,
        "problems": problems,
        "shots": len(shots),
        "frames": frames,
        "fps": fps,
        "schema": "SceneSpec v1",
    }
