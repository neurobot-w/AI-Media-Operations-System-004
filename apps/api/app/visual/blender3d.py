"""Procedural 3D shots rendered by Blender in the background.

``render_shot`` writes a job file, runs ``blender -b -P blender_scene.py``, looks at a
low-cost preview (three stills), corrects exposure and framing from what it measured,
then renders the production frames and encodes them. It is called from a worker,
never from an API request. When Blender is not installed it raises
``BlenderUnavailable``; callers record that and never pretend a 3D shot exists.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageStat

from app.visual import textures

SCRIPT = Path(__file__).with_name("blender_scene.py")
TEMPLATES: dict[str, str] = {
    "institution": "A civic building at night: steps, columns, a pediment and one lit "
    "doorway; slow approach from the street.",
    "archive": "A records room: two walls of drawers down a corridor, one drawer lit and "
    "sliding open; walk towards it.",
    "network": "Linked nodes in dark space, the lead node lit in the accent; slow orbit.",
    "globe": "A globe built from the real coastline data, pins on the named places, "
    "camera pushing in from orbit.",
    "terrain": "A displaced landscape with a valley; low flight towards a lit marker.",
    "city": "A procedural city grid at dusk, one tower lit in the accent colour; "
    "descending aerial move.",
    "factory": "Saw-tooth factory halls and chimneys with drifting smoke; rising crane move.",
    "crowd": "Rows of anonymous silhouette figures against a lit wall; slow tracking move.",
    "historical_environment": "A stone colonnade in raking light; slow dolly towards a "
    "lit doorway.",
}


class BlenderUnavailable(RuntimeError):
    """Blender is not installed where this worker runs."""


class BlenderFailed(RuntimeError):
    """Blender ran and did not produce the frames."""


def find_blender() -> str | None:
    configured = os.environ.get("BLENDER_BIN", "").strip()
    if configured and Path(configured).is_file():
        return configured
    return shutil.which("blender")


def version() -> str | None:
    binary = find_blender()
    if not binary:
        return None
    try:
        out = subprocess.run(  # noqa: S603
            [binary, "--version"], capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    line = (out.stdout or "").strip().splitlines()
    return line[0] if line else None


def earth_texture(path: Path, accent: tuple[int, int, int] = (255, 200, 44)) -> Path:
    """An equirectangular map drawn from the atlas's real land polygons."""
    from app.visual.origins import _world

    width, height = 2048, 1024
    image = Image.new("RGB", (width, height), (10, 22, 44))
    pen = ImageDraw.Draw(image)
    for polygon in _world()["land"]:
        points = [((lon + 180) / 360 * width, (90 - lat) / 180 * height) for lon, lat in polygon]
        if len(points) >= 3:
            pen.polygon(points, fill=(86, 96, 82), outline=(150, 160, 140))
    for lon in range(-180, 181, 30):
        x = (lon + 180) / 360 * width
        pen.line([(x, 0), (x, height)], fill=(24, 40, 66), width=1)
    for lat in range(-60, 61, 30):
        y = (90 - lat) / 180 * height
        pen.line([(0, y), (width, y)], fill=(24, 40, 66), width=1)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return path


def _run(job: dict[str, Any], folder: Path, timeout: float) -> None:
    binary = find_blender()
    if not binary:
        raise BlenderUnavailable("Blender is not installed on this worker.")
    job_file = folder / "job.json"
    job_file.write_text(json.dumps(job), encoding="utf-8")
    try:
        done = subprocess.run(  # noqa: S603
            [binary, "-b", "--factory-startup", "-noaudio", "-P", str(SCRIPT), "--", str(job_file)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise BlenderFailed(f"Blender did not finish within {int(timeout)} s.") from exc
    if "NEURO_BLENDER_DONE" not in (done.stdout or ""):
        tail = ((done.stdout or "")[-400:] + (done.stderr or "")[-400:]).strip()
        raise BlenderFailed(f"Blender stopped before the last frame: {tail[-500:]}")


def inspect(frames: list[Path]) -> dict[str, Any]:
    """What the preview stills measure: brightness, contrast and how much is subject."""
    means, spreads, filled = [], [], []
    for frame in frames:
        with Image.open(frame) as source:
            grey = source.convert("L").resize((320, 180))
        stat = ImageStat.Stat(grey)
        means.append(stat.mean[0] / 255)
        spreads.append(stat.stddev[0] / 255)
        histogram = grey.histogram()
        filled.append(sum(histogram[28:]) / (320 * 180))
    count = max(len(frames), 1)
    return {
        "mean_luminance": round(sum(means) / count, 4),
        "contrast": round(sum(spreads) / count, 4),
        "subject_share": round(sum(filled) / count, 4),
        "frames_inspected": len(frames),
    }


def improve(measured: dict[str, Any]) -> tuple[dict[str, float], list[str]]:
    """Corrections for the production render, with the reason for each."""
    tune: dict[str, float] = {}
    notes: list[str] = []
    mean = float(measured["mean_luminance"])
    if mean < 0.16:
        stops = min(2.0, round((0.22 - mean) * 9, 2))
        tune["exposure"] = stops
        notes.append(f"Preview was dark (mean {mean:.2f}); raised exposure by {stops} stops.")
    elif mean > 0.62:
        stops = -min(1.5, round((mean - 0.5) * 5, 2))
        tune["exposure"] = stops
        notes.append(f"Preview was bright (mean {mean:.2f}); lowered exposure by {-stops} stops.")
    if float(measured["subject_share"]) < 0.22:
        tune["camera_distance"] = 0.8
        notes.append(
            f"Subject filled {measured['subject_share']:.0%} of the frame; moved the camera 20% "
            "closer."
        )
    if not notes:
        notes.append("Preview exposure and framing were within range; no correction needed.")
    return tune, notes


def render_shot(
    *,
    template: str,
    output: Path,
    seconds: float,
    width: int,
    height: int,
    fps: int = 30,
    params: dict[str, Any] | None = None,
    accent: tuple[int, int, int] = (255, 200, 44),
    seed: int = 0,
    samples: int = 12,
    scale: float = 0.5,
    step: int = 2,
    transparent: bool = False,
    timeout: float = 1500.0,
) -> dict[str, Any]:
    """Preview, inspect, correct, render and encode one 3D shot. Returns its record.

    ``scale`` renders below the delivery size and ``step`` renders every n-th frame
    (held for n frames), both recorded in the result, so a CPU-only worker finishes
    in minutes. Set ``scale=1`` and ``step=1`` on a machine that can afford it.
    """
    if template not in TEMPLATES:
        raise ValueError(f"Unknown 3D template: {template}")
    if not find_blender():
        raise BlenderUnavailable("Blender is not installed on this worker.")
    started = time.monotonic()
    frames = max(int(round(seconds * fps)), 2)
    folder = output.parent / f"{output.stem}-blender"
    shutil.rmtree(folder, ignore_errors=True)
    (folder / "preview").mkdir(parents=True, exist_ok=True)
    (folder / "frames").mkdir(parents=True, exist_ok=True)
    params = dict(params or {})
    if template == "globe":
        params["texture"] = str(earth_texture(folder / "earth.png", accent))
    if os.environ.get("BLENDER_TEXTURES", "true").lower() not in {"0", "false", "no", "off"}:
        try:
            params["textures"] = textures.for_template(template)
        except Exception:  # noqa: BLE001 - a texture never stops a render
            params["textures"] = {}
    render_w = max(int(width * scale) // 2 * 2, 320)
    render_h = max(int(height * scale) // 2 * 2, 180)
    base = {
        "template": template,
        "frames": frames,
        "fps": fps,
        "seed": seed,
        "accent": list(accent),
        "params": params,
        "transparent": transparent,
    }
    stills = sorted({1, max(frames // 2, 1), frames})
    _run(
        {**base, "width": 480, "height": 270, "samples": 6, "stills": stills,
         "out_dir": str(folder / "preview")},
        folder, timeout=300,
    )  # fmt: skip
    preview_frames = sorted((folder / "preview").glob("frame_*.png"))
    if not preview_frames:
        raise BlenderFailed("Blender produced no preview frames.")
    measured = inspect(preview_frames)
    tune, notes = improve(measured)
    _run(
        {**base, "width": render_w, "height": render_h, "samples": samples, "step": step,
         "tune": tune, "out_dir": str(folder / "frames")},
        folder, timeout=timeout,
    )  # fmt: skip
    rendered = sorted((folder / "frames").glob("frame_*.png"))
    if len(rendered) < max(frames // step, 1):
        raise BlenderFailed(f"Blender rendered {len(rendered)} of {frames // step} frames.")
    final_measured = inspect([rendered[0], rendered[len(rendered) // 2], rendered[-1]])
    # Frames are numbered 1, 1+step, …; rename to a gapless sequence for the encoder.
    for number, frame in enumerate(rendered):
        frame.rename(folder / "frames" / f"seq_{number:05d}.png")
    output.parent.mkdir(parents=True, exist_ok=True)
    codec = (
        ["-c:v", "png"] if transparent
        else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p"]
    )  # fmt: skip
    target = output.with_suffix(".mov") if transparent else output
    encode = subprocess.run(  # noqa: S603
        [
            shutil.which("ffmpeg") or "ffmpeg", "-y", "-loglevel", "error",
            "-framerate", f"{fps}/{step}", "-i", str(folder / "frames" / "seq_%05d.png"),
            "-vf", f"scale={width}:{height}:flags=lanczos,fps={fps}",
            "-frames:v", str(frames), *codec, str(target),
        ],
        capture_output=True, text=True, timeout=600, check=False,
    )  # fmt: skip
    if encode.returncode != 0 or not target.is_file():
        raise BlenderFailed(f"Encoding the 3D frames failed: {encode.stderr[-300:]}")
    keep = folder.parent / f"{output.stem}-preview.png"
    shutil.copyfile(preview_frames[len(preview_frames) // 2], keep)
    shutil.rmtree(folder, ignore_errors=True)
    return {
        "template": template,
        "description": TEMPLATES[template],
        "path": str(target),
        "preview_still": str(keep),
        "blender": version(),
        "engine": "CYCLES (CPU)",
        "frames": frames,
        "rendered_frames": len(rendered),
        "frame_step": step,
        "render_size": [render_w, render_h],
        "delivery_size": [width, height],
        "samples": samples,
        "transparent": transparent,
        "preview_measurements": measured,
        "corrections": tune,
        "correction_notes": notes,
        "production_measurements": final_measured,
        "render_seconds": round(time.monotonic() - started, 1),
        "params": {k: v for k, v in params.items() if k not in {"texture", "textures"}},
        "textures": textures.credits(params.get("textures") or {}),
    }
