from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

PillowFont = ImageFont.FreeTypeFont | ImageFont.ImageFont


class RendererUnavailable(RuntimeError):
    """Raised when a required native renderer is not installed/configured."""


class RenderFailed(RuntimeError):
    """Raised when an external renderer exits unsuccessfully or times out."""


class RenderCancelled(RenderFailed):
    """Raised when a persisted cancellation request stops active render work."""


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass
        process.wait()


def _run_cancellable_process(
    command: list[str],
    *,
    cwd: str,
    env: dict[str, str],
    timeout_seconds: int,
    cancel_event: threading.Event | None = None,
) -> int:
    try:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name == "posix",
        )
    except OSError as exc:
        raise RenderFailed(f"The renderer could not be started ({type(exc).__name__}).") from None
    deadline = time.monotonic() + timeout_seconds
    while process.poll() is None:
        if cancel_event is not None and cancel_event.is_set():
            _stop_process(process)
            raise RenderCancelled("The render was stopped after a cancellation request.")
        if time.monotonic() >= deadline:
            _stop_process(process)
            raise RenderFailed("The renderer exceeded the configured render timeout.")
        time.sleep(0.2)
    return process.returncode or 0


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
            if bold
            else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
        ),
        (
            "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"
            if bold
            else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"
        ),
    )
    for candidate in candidates:
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size=size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def _rgb(value: Any, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    if not isinstance(value, str) or len(value) != 7 or not value.startswith("#"):
        return fallback
    try:
        return tuple(int(value[index : index + 2], 16) for index in (1, 3, 5))  # type: ignore[return-value]
    except ValueError:
        return fallback


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: PillowFont) -> int:
    return int(draw.textbbox((0, 0), text, font=font)[2])


def _wrapped_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: PillowFont,
    max_width: int,
    *,
    max_lines: int = 2,
) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if current and _text_width(draw, candidate, font) > max_width:
            lines.append(current)
            current = word
            if len(lines) >= max_lines:
                break
        else:
            current = candidate
    if current and len(lines) < max_lines:
        lines.append(current)
    if words and len(lines) == max_lines and " ".join(lines) != " ".join(words):
        last = lines[-1]
        while last and _text_width(draw, f"{last}…", font) > max_width:
            last = last[:-1]
        lines[-1] = f"{last.rstrip()}…"
    return lines


class PillowMotionGraphicsRenderer:
    """Renders real, silent scene-level GIF previews from validated typed data."""

    def render_gif(
        self,
        spec: dict[str, Any],
        *,
        style_bible: dict[str, Any] | None = None,
        output_path: str | Path,
        max_frame_count: int = 1800,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        width, height = int(spec["width"]), int(spec["height"])
        frame_rate = int(spec["frame_rate"])
        duration_seconds = int(spec["duration_seconds"])
        frame_count = min(frame_rate * duration_seconds, max_frame_count)
        if frame_count < 2:
            frame_count = 2
        if width * height * frame_count > 85_000_000:
            raise ValueError("This GIF preview exceeds the configured pixel-memory budget.")
        if frame_count > 600:
            raise ValueError("This GIF preview exceeds the safe 600-frame renderer limit.")

        style_bible = style_bible or {}
        palette = style_bible.get("palette", {})
        background = (
            _rgb(palette.get("ink"), (16, 26, 34)) if isinstance(palette, dict) else (16, 26, 34)
        )
        paper = (
            _rgb(palette.get("paper"), (241, 233, 216))
            if isinstance(palette, dict)
            else (241, 233, 216)
        )
        copper = (
            _rgb(palette.get("copper"), (199, 132, 82))
            if isinstance(palette, dict)
            else (199, 132, 82)
        )
        sea = (
            _rgb(palette.get("sea"), (92, 132, 144))
            if isinstance(palette, dict)
            else (92, 132, 144)
        )
        accent = (
            _rgb(palette.get("accent"), (216, 179, 95))
            if isinstance(palette, dict)
            else (216, 179, 95)
        )
        title_font = _font(max(20, height // 18), bold=True)
        body_font = _font(max(12, height // 36))
        small_font = _font(max(10, height // 54))
        frames: list[Image.Image] = []
        for frame_index in range(frame_count):
            if cancel_event is not None and cancel_event.is_set():
                for frame in frames:
                    frame.close()
                raise RenderCancelled("The GIF preview was stopped after a cancellation request.")
            progress = frame_index / max(frame_count - 1, 1)
            canvas = Image.new("RGB", (width, height), background)
            draw = ImageDraw.Draw(canvas)
            # A title card carries its own headline; the page header shows only a
            # small chapter label so the same words never appear twice on screen.
            kicker = str(spec.get("kicker") or "").strip()
            if kicker.casefold() == str(spec.get("title") or "").strip().casefold():
                kicker = ""
            header_spec = (
                {**spec, "title": kicker or " ", "subtitle": ""}
                if spec["template"] == "title_card"
                else spec
            )
            self._draw_header(
                draw,
                header_spec,
                width=width,
                height=height,
                progress=progress,
                title_font=title_font,
                body_font=body_font,
                paper=paper,
                accent=accent,
            )
            template = spec["template"]
            if template == "timeline":
                self._draw_timeline(
                    draw,
                    spec,
                    width,
                    height,
                    progress,
                    paper,
                    copper,
                    accent,
                    body_font,
                    small_font,
                )
            elif template == "chart":
                self._draw_chart(
                    draw, spec, width, height, progress, paper, sea, copper, body_font, small_font
                )
            elif template == "route_map":
                self._draw_route_map(
                    draw,
                    spec,
                    width,
                    height,
                    progress,
                    paper,
                    sea,
                    copper,
                    accent,
                    body_font,
                    small_font,
                )
            elif template == "diagram":
                self._draw_diagram(
                    draw, spec, width, height, progress, paper, sea, copper, accent, body_font
                )
            elif template == "title_card":
                self._draw_title_card(
                    draw, spec, width, height, progress, paper, copper, title_font, body_font
                )
            else:
                raise ValueError("Renderer received an unsupported template.")
            self._draw_footer(draw, spec, width, height, small_font, paper)
            frames.append(canvas)

        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        frame_duration_ms = max(20, round(1000 / frame_rate))
        if cancel_event is not None and cancel_event.is_set():
            for frame in frames:
                frame.close()
            raise RenderCancelled("The GIF preview was stopped before encoding.")
        try:
            frames[0].save(
                target,
                format="GIF",
                save_all=True,
                append_images=frames[1:],
                duration=frame_duration_ms,
                loop=0,
                disposal=2,
                optimize=True,
            )
        finally:
            for frame in frames:
                frame.close()
        return {
            "format": "GIF",
            "width": width,
            "height": height,
            "frame_rate": frame_rate,
            "frame_count": frame_count,
            "duration_seconds": round(frame_count / frame_rate, 3),
            "template": spec["template"],
            "silent": True,
        }

    @staticmethod
    def _draw_header(
        draw: ImageDraw.ImageDraw,
        spec: dict[str, Any],
        *,
        width: int,
        height: int,
        progress: float,
        title_font: PillowFont,
        body_font: PillowFont,
        paper: tuple[int, int, int],
        accent: tuple[int, int, int],
    ) -> None:
        margin = int(width * 0.075)
        bar_y = int(height * 0.09)
        draw.rectangle((margin, bar_y, margin + int(width * 0.055), bar_y + 4), fill=accent)
        title = str(spec.get("title", "Visual study")) or "Visual study"
        for line_index, line in enumerate(
            _wrapped_lines(draw, title, title_font, width - 2 * margin, max_lines=2)
        ):
            draw.text(
                (margin, bar_y + 16 + line_index * int(height * 0.052)),
                line,
                font=title_font,
                fill=paper,
            )
        subtitle = str(spec.get("subtitle", ""))
        if subtitle:
            subtitle_y = bar_y + int(height * 0.13)
            draw.text((margin, subtitle_y), subtitle[:120], font=body_font, fill=(190, 194, 190))
        progress_width = int((width - 2 * margin) * max(0.0, min(progress, 1.0)))
        draw.rectangle(
            (
                margin,
                height - int(height * 0.055),
                margin + progress_width,
                height - int(height * 0.055) + 3,
            ),
            fill=accent,
        )

    @staticmethod
    def _draw_timeline(
        draw: ImageDraw.ImageDraw,
        spec: dict[str, Any],
        width: int,
        height: int,
        progress: float,
        paper: tuple[int, int, int],
        copper: tuple[int, int, int],
        accent: tuple[int, int, int],
        body_font: PillowFont,
        small_font: PillowFont,
    ) -> None:
        events = spec.get("events", [])
        if len(events) < 2:
            raise ValueError("Timeline renders require at least two cited events.")
        margin = int(width * 0.12)
        y = int(height * 0.62)
        x1, x2 = margin, width - margin
        draw.line((x1, y, x2, y), fill=copper, width=max(2, width // 500))
        visible = max(1, min(len(events), round(progress * (len(events) - 1)) + 1))
        for index, event in enumerate(events):
            position = x1 + (x2 - x1) * index / max(len(events) - 1, 1)
            x = int(position)
            is_visible = index < visible
            color = accent if is_visible else (86, 96, 98)
            radius = max(5, width // 150)
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color)
            if is_visible:
                label = str(event.get("label", ""))[:80]
                date = str(event.get("date", ""))[:32]
                direction = -1 if index % 2 == 0 else 1
                stem = 54 * direction
                draw.line((x, y, x, y + stem), fill=copper, width=2)
                label_lines = _wrapped_lines(draw, label, body_font, int(width * 0.22), max_lines=2)
                text_y = y + stem + (8 if direction > 0 else -len(label_lines) * 22 - 8)
                for line_index, line in enumerate(label_lines):
                    draw.text(
                        (max(margin // 2, x - 60), text_y + line_index * 22),
                        line,
                        font=body_font,
                        fill=paper,
                    )
                draw.text(
                    (max(margin // 2, x - 60), text_y + len(label_lines) * 22),
                    date,
                    font=small_font,
                    fill=accent,
                )

    @staticmethod
    def _draw_chart(
        draw: ImageDraw.ImageDraw,
        spec: dict[str, Any],
        width: int,
        height: int,
        progress: float,
        paper: tuple[int, int, int],
        sea: tuple[int, int, int],
        copper: tuple[int, int, int],
        body_font: PillowFont,
        small_font: PillowFont,
    ) -> None:
        values = spec.get("values", [])
        if len(values) < 2:
            raise ValueError("Chart renders require at least two sourced data points.")
        margin_x, top, bottom = int(width * 0.12), int(height * 0.39), int(height * 0.78)
        max_value = max(abs(float(item["value"])) for item in values) or 1.0
        chart_height = bottom - top
        slots = len(values)
        slot_width = (width - 2 * margin_x) / slots
        visible = max(1, min(slots, round(progress * (slots - 1)) + 1))
        draw.line((margin_x, bottom, width - margin_x, bottom), fill=(130, 143, 142), width=2)
        for index, item in enumerate(values):
            value = float(item["value"])
            bar_height = max(
                2,
                int(chart_height * abs(value) / max_value * min(1.0, progress * slots - index + 1)),
            )
            x0 = int(margin_x + index * slot_width + slot_width * 0.2)
            x1 = int(margin_x + (index + 1) * slot_width - slot_width * 0.2)
            y0 = bottom - bar_height
            if index < visible:
                draw.rounded_rectangle(
                    (x0, y0, x1, bottom),
                    radius=max(2, width // 500),
                    fill=sea if index % 2 == 0 else copper,
                )
                label = str(item["label"])[:24]
                draw.text((x0, bottom + 10), label, font=small_font, fill=paper)
                draw.text((x0, max(top, y0 - 25)), f"{value:g}", font=small_font, fill=paper)

    @staticmethod
    def _draw_route_map(
        draw: ImageDraw.ImageDraw,
        spec: dict[str, Any],
        width: int,
        height: int,
        progress: float,
        paper: tuple[int, int, int],
        sea: tuple[int, int, int],
        copper: tuple[int, int, int],
        accent: tuple[int, int, int],
        body_font: PillowFont,
        small_font: PillowFont,
    ) -> None:
        points = spec.get("points", [])
        if len(points) < 2:
            raise ValueError("Route-map renders require sourced coordinate points.")
        margin = int(width * 0.14)
        top, bottom = int(height * 0.40), int(height * 0.78)
        draw.rounded_rectangle(
            (margin, top, width - margin, bottom), radius=16, outline=(65, 84, 88), width=2
        )
        for grid_index in range(1, 5):
            y = top + (bottom - top) * grid_index / 5
            x = margin + (width - 2 * margin) * grid_index / 5
            draw.line((margin, int(y), width - margin, int(y)), fill=(40, 57, 64), width=1)
            draw.line((int(x), top, int(x), bottom), fill=(40, 57, 64), width=1)
        longitudes = [float(point["longitude"]) for point in points]
        latitudes = [float(point["latitude"]) for point in points]
        lon_span = max(max(longitudes) - min(longitudes), 1.0)
        lat_span = max(max(latitudes) - min(latitudes), 1.0)
        xy = [
            (
                int(margin + 18 + (lon - min(longitudes)) / lon_span * (width - 2 * margin - 36)),
                int(bottom - 18 - (lat - min(latitudes)) / lat_span * (bottom - top - 36)),
            )
            for lon, lat in zip(longitudes, latitudes, strict=True)
        ]
        segment_count = max(1, min(len(xy) - 1, round(progress * (len(xy) - 1))))
        draw.line(xy[: segment_count + 1], fill=accent, width=max(3, width // 320), joint="curve")
        for index, (x, y) in enumerate(xy):
            if index <= segment_count:
                radius = max(4, width // 200)
                draw.ellipse(
                    (x - radius, y - radius, x + radius, y + radius),
                    fill=copper if index == 0 else accent,
                )
        labels = spec.get("boundary_status", "")[:120]
        date_context = spec.get("date_context", "")[:80]
        draw.text(
            (margin, top - 36), f"{date_context} · {labels}"[:180], font=small_font, fill=paper
        )
        draw.text(
            (margin, bottom + 14),
            "Route / coordinates supplied by cited data",
            font=body_font,
            fill=sea,
        )

    @staticmethod
    def _draw_diagram(
        draw: ImageDraw.ImageDraw,
        spec: dict[str, Any],
        width: int,
        height: int,
        progress: float,
        paper: tuple[int, int, int],
        sea: tuple[int, int, int],
        copper: tuple[int, int, int],
        accent: tuple[int, int, int],
        body_font: PillowFont,
    ) -> None:
        nodes = spec.get("events", [])
        if len(nodes) < 2:
            raise ValueError("Diagram renders require at least two reviewed nodes.")
        top, bottom = int(height * 0.47), int(height * 0.70)
        margin = int(width * 0.10)
        slot = (width - 2 * margin) / len(nodes)
        visible = max(1, min(len(nodes), round(progress * (len(nodes) - 1)) + 1))
        for index, node in enumerate(nodes):
            cx = int(margin + slot * (index + 0.5))
            if index < len(nodes) - 1:
                end_x = int(margin + slot * (index + 1.5))
                draw.line(
                    (cx + 22, (top + bottom) // 2, end_x - 22, (top + bottom) // 2),
                    fill=copper,
                    width=3,
                )
            color = sea if index < visible else (64, 75, 78)
            draw.rounded_rectangle(
                (cx - int(slot * 0.38), top, cx + int(slot * 0.38), bottom), radius=12, fill=color
            )
            label = str(node.get("label", ""))[:80]
            lines = _wrapped_lines(draw, label, body_font, int(slot * 0.7), max_lines=3)
            for line_index, line in enumerate(lines):
                bbox = draw.textbbox((0, 0), line, font=body_font)
                text_width = bbox[2] - bbox[0]
                draw.text(
                    (cx - text_width // 2, top + 18 + line_index * 22),
                    line,
                    font=body_font,
                    fill=paper,
                )

    @staticmethod
    def _draw_title_card(
        draw: ImageDraw.ImageDraw,
        spec: dict[str, Any],
        width: int,
        height: int,
        progress: float,
        paper: tuple[int, int, int],
        copper: tuple[int, int, int],
        title_font: PillowFont,
        body_font: PillowFont,
    ) -> None:
        title = str(spec.get("title", ""))[:160]
        subtitle = str(spec.get("subtitle", ""))[:240]
        margin = int(width * 0.12)
        y = int(height * (0.52 - 0.06 * min(progress, 1.0)))
        lines = _wrapped_lines(draw, title, title_font, width - 2 * margin, max_lines=3)
        for index, line in enumerate(lines):
            draw.text((margin, y + index * int(height * 0.06)), line, font=title_font, fill=paper)
        draw.rectangle((margin, y - 20, margin + int(width * 0.08 * progress), y - 15), fill=copper)
        if subtitle:
            draw.text(
                (margin, y + len(lines) * int(height * 0.06) + 12),
                subtitle,
                font=body_font,
                fill=(188, 192, 188),
            )

    @staticmethod
    def _draw_footer(
        draw: ImageDraw.ImageDraw,
        spec: dict[str, Any],
        width: int,
        height: int,
        small_font: PillowFont,
        paper: tuple[int, int, int],
    ) -> None:
        source = str(spec.get("source_reference", ""))[:170]
        if source:
            draw.text(
                (int(width * 0.075), int(height * 0.91)),
                f"Source: {source}",
                font=small_font,
                fill=(172, 180, 177),
            )
        draw.text(
            (width - int(width * 0.16), int(height * 0.91)),
            "ILLUSTRATIVE",
            font=small_font,
            fill=paper,
        )


class BlenderCliRenderer:
    """Runs only project-owned generated scene scripts, never user-supplied Python."""

    def __init__(self, executable: str = "blender") -> None:
        self.executable = executable

    def available(self) -> bool:
        return shutil.which(self.executable) is not None

    @staticmethod
    def build_scene_script(spec: dict[str, Any], output_path: str | Path) -> str:
        payload = json.dumps({"spec": spec, "output_path": str(Path(output_path).resolve())})
        encoded_payload = repr(payload)
        return f"""import bpy, json, math
DATA = json.loads({encoded_payload})
SPEC = DATA["spec"]
OUTPUT = DATA["output_path"]
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
scene = bpy.context.scene
scene.render.resolution_x = SPEC["width"]
scene.render.resolution_y = SPEC["height"]
scene.render.resolution_percentage = 100
scene.render.fps = SPEC["frame_rate"]
scene.frame_end = SPEC["duration_seconds"] * SPEC["frame_rate"]
scene.render.image_settings.file_format = "FFMPEG"
scene.render.ffmpeg.format = "MPEG4"
scene.render.ffmpeg.codec = "H264"
scene.render.filepath = OUTPUT
scene.render.engine = "BLENDER_EEVEE_NEXT"
scene.world.color = (0.025, 0.035, 0.045)
for item in SPEC["objects"]:
    kind = item["kind"]
    if kind == "cube":
        bpy.ops.mesh.primitive_cube_add(size=1, location=item["position"])
    elif kind == "sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(
            segments=24, ring_count=12, radius=0.5, location=item["position"]
        )
    elif kind == "cylinder":
        bpy.ops.mesh.primitive_cylinder_add(
            vertices=24, radius=0.5, depth=1, location=item["position"]
        )
    elif kind == "plane":
        bpy.ops.mesh.primitive_plane_add(size=1, location=item["position"])
    obj = bpy.context.object
    obj.scale = item["scale"]
    material = bpy.data.materials.new(name="VisualProductionMaterial")
    material.diffuse_color = item["color"]
    obj.data.materials.append(material)
    obj.keyframe_insert(data_path="location", frame=1)
    obj.location.z += 0.08
    obj.keyframe_insert(data_path="location", frame=max(2, scene.frame_end // 2))
    obj.location.z -= 0.08
    obj.keyframe_insert(data_path="location", frame=scene.frame_end)
bpy.ops.object.light_add(type="AREA", location=(4, -4, 7))
light = bpy.context.object
light.data.energy = 900
light.data.shape = "DISK"
light.data.size = 6
bpy.ops.object.camera_add(location=(7, -9, 6))
camera = bpy.context.object
camera.rotation_euler = (math.radians(62), 0, math.radians(38))
scene.camera = camera
camera.keyframe_insert(data_path="location", frame=1)
camera.location.x -= 1.2
camera.keyframe_insert(data_path="location", frame=scene.frame_end)
scene.render.image_settings.color_mode = "RGB"
scene.render.filepath = OUTPUT
bpy.ops.render.render(animation=True)
"""

    def render(
        self,
        spec: dict[str, Any],
        *,
        output_path: str | Path,
        timeout_seconds: int = 900,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        executable = shutil.which(self.executable)
        if executable is None:
            raise RendererUnavailable(f"Blender executable '{self.executable}' is not installed.")
        target = Path(output_path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="visual-blender-") as temp_dir:
            script_path = Path(temp_dir) / "safe_scene.py"
            script_path.write_text(self.build_scene_script(spec, target), encoding="utf-8")
            env = os.environ.copy()
            env["BLENDER_USER_CONFIG"] = str(Path(temp_dir) / "config")
            return_code = _run_cancellable_process(
                [
                    executable,
                    "--background",
                    "--factory-startup",
                    "--python",
                    str(script_path),
                ],
                cwd=temp_dir,
                env=env,
                timeout_seconds=timeout_seconds,
                cancel_event=cancel_event,
            )
            if return_code != 0 or not target.is_file():
                raise RenderFailed(f"Blender failed with exit code {return_code}.")
        return {
            "format": target.suffix.lstrip("."),
            "output_path": str(target),
            "renderer": "blender-cli",
            "resolution": [spec["width"], spec["height"]],
            "frame_rate": spec["frame_rate"],
            "duration_seconds": spec["duration_seconds"],
        }


class ManimCliRenderer:
    """Constrained Manim Community adapter for sourced timelines and chart callouts."""

    def __init__(self, executable: str = "manim") -> None:
        self.executable = executable

    def available(self) -> bool:
        return shutil.which(self.executable) is not None

    @staticmethod
    def build_scene_script(spec: dict[str, Any]) -> str:
        payload = repr(json.dumps(spec))
        return f"""import json
from manim import *
SPEC = json.loads({payload})
class SafeVisualScene(Scene):
    def construct(self):
        title = Text(SPEC.get("title", "Visual study"), font_size=34, color=WHITE)
        title.to_edge(UP)
        self.play(FadeIn(title), run_time=0.5)
        values = SPEC.get("values", [])
        if values:
            chart = BarChart(
                values=[float(item["value"]) for item in values],
                bar_names=[str(item["label"])[:18] for item in values],
                y_range=[0, max(1, max(abs(float(item["value"])) for item in values)), 1],
                bar_colors=[TEAL, GOLD],
                x_length=9,
                y_length=4,
            )
            self.play(Create(chart), run_time=1.5)
            self.wait(0.4)
        else:
            events = SPEC.get("events", [])[:8]
            labels = [Text(str(item.get("label", ""))[:32], font_size=18) for item in events]
            if labels:
                group = VGroup(*labels).arrange(RIGHT, buff=0.45).scale_to_fit_width(11)
                self.play(LaggedStart(*[FadeIn(item) for item in group], lag_ratio=0.15))
            self.wait(0.4)
"""

    def render(
        self,
        spec: dict[str, Any],
        *,
        output_path: str | Path,
        timeout_seconds: int = 900,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        executable = shutil.which(self.executable)
        if executable is None:
            raise RendererUnavailable(f"Manim executable '{self.executable}' is not installed.")
        target = Path(output_path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="visual-manim-") as temp_dir:
            scene_path = Path(temp_dir) / "safe_visual_scene.py"
            scene_path.write_text(self.build_scene_script(spec), encoding="utf-8")
            return_code = _run_cancellable_process(
                [
                    executable,
                    "-ql",
                    "--format=mp4",
                    "--fps",
                    str(spec.get("frame_rate", 12)),
                    "-o",
                    target.name,
                    str(scene_path),
                    "SafeVisualScene",
                ],
                cwd=temp_dir,
                env=os.environ.copy(),
                timeout_seconds=timeout_seconds,
                cancel_event=cancel_event,
            )
            outputs = list(Path(temp_dir).rglob(target.name))
            if return_code != 0 or not outputs:
                raise RenderFailed(f"Manim failed with exit code {return_code}.")
            shutil.copyfile(outputs[-1], target)
        return {
            "format": target.suffix.lstrip("."),
            "output_path": str(target),
            "renderer": "manim-cli",
            "resolution": [spec.get("width"), spec.get("height")],
            "frame_rate": spec.get("frame_rate"),
        }
