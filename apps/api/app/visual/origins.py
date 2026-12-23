"""The house look: a dark "case file" documentary built from sources and motion graphics.

Every scene is a short film of three-to-five second beats on a charcoal frame with a
yellow highlighter and a red accent: documents with a highlighter sweep and the rest of
the page blurred, source headline cards, maps with glowing routes, layered photographs
that drift in depth, typed quotes, counters, timelines and chapter cards. The camera
never stops: every beat has an eased push, pull or drift, film grain and a vignette,
and beats join with whip-pans, zoom-throughs, light leaks or hard cuts.

The renderer also reports *when* each visual action happens (a page landing, a marker
stroke, a whip-pan) so the edit can fire a sound effect on exactly that frame.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import shutil
import subprocess
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from app.visual.look import Look

LOGICAL_W, LOGICAL_H = 1280, 720
HEIGHT = 720 if os.environ.get("ORIGINS_RENDER_HEIGHT", "1080").strip() == "720" else 1080
WIDTH = HEIGHT * 16 // 9
SCALE = HEIGHT / LOGICAL_H
FPS = 30
BG = (10, 12, 16)
PANEL = (21, 25, 32)
AMBER = (255, 200, 44)
RED = (228, 58, 52)
BLUE = (104, 140, 178)
WHITE = (236, 236, 230)
DIM = (128, 134, 142)
FAINT = (30, 34, 42)
PAPER = (233, 229, 217)
INK = (26, 26, 30)
MIN_BEAT_SECONDS = 2.5
# The video's accent colour: set once per render from its creative brief.
_ACCENT: list[tuple[int, int, int]] = [AMBER]


def accent() -> tuple[int, int, int]:
    return _ACCENT[0]


def set_accent(colour: Any = None) -> None:
    _ACCENT[0] = tuple(int(c) for c in colour)[:3] if colour else AMBER  # type: ignore[assignment]


# The film's ground: every drawn frame sits on it, so a film's maps, counts and cards
# share one world instead of each renderer bringing its own. Set once per render from
# the film's design; ``light`` says whether a light plate (white globe) fits that world.
_GROUND: list[Any] = [BG, True]


def ground() -> tuple[int, int, int]:
    return _GROUND[0]


def set_ground(colour: Any = None, *, light: bool = True) -> None:
    try:
        chosen = tuple(max(0, min(int(c), 60)) for c in colour)[:3] if colour else BG
    except (TypeError, ValueError):
        chosen = BG
    _GROUND[0], _GROUND[1] = (chosen if len(chosen) == 3 else BG), bool(light)


TARGET_BEAT_SECONDS = 4.0
MAX_BEAT_SECONDS = 5.5
# The longest one picture, clip or moving graphic stays up under continuing narration.
MAX_HOLD_SECONDS = 9.0
MAX_SCENE_SECONDS = 90.0
TRANSITION_SECONDS = 0.3
DISSOLVE_SECONDS = 0.6

_FONT_DIRS = (
    "/usr/share/fonts/truetype/dejavu/",
    "/usr/share/fonts/truetype/liberation/",
    "/usr/share/fonts/truetype/liberation2/",
)
_SANS = ("DejaVuSans.ttf", "LiberationSans-Regular.ttf")
_SANS_BOLD = ("DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf")
_MONO = ("DejaVuSansMono.ttf", "LiberationMono-Regular.ttf")
_MONO_BOLD = ("DejaVuSansMono-Bold.ttf", "LiberationMono-Bold.ttf")
_SERIF = ("DejaVuSerif.ttf", "LiberationSerif-Regular.ttf", "DejaVuSans.ttf")
_SERIF_BOLD = ("DejaVuSerif-Bold.ttf", "LiberationSerif-Bold.ttf", "DejaVuSans-Bold.ttf")
_FONT_CACHE: dict[tuple[tuple[str, ...], int], Any] = {}


def _font(names: tuple[str, ...], size: float) -> Any:
    """A font at a *logical* size; it is loaded at the physical render scale."""
    pixels = max(int(round(size * SCALE)), 6)
    key = (names, pixels)
    if key not in _FONT_CACHE:
        font: Any = None
        for name in names:
            for folder in _FONT_DIRS:
                if Path(folder + name).is_file():
                    try:
                        font = ImageFont.truetype(folder + name, size=pixels)
                        break
                    except OSError:
                        continue
            if font is not None:
                break
        _FONT_CACHE[key] = font or ImageFont.load_default(size=pixels)
    return _FONT_CACHE[key]


def _px(value: float) -> int:
    return int(round(value * SCALE))


class _Pen:
    """Draws in 1280x720 logical units onto a frame of any render size."""

    def __init__(self, image: Image.Image) -> None:
        self.image = image
        self.draw = ImageDraw.Draw(image)

    @staticmethod
    def _xy(values: Any) -> Any:
        if values and isinstance(values[0], (tuple, list)):
            return [(p[0] * SCALE, p[1] * SCALE) for p in values]
        return tuple(v * SCALE for v in values)

    def text(self, xy: Any, text: str, *, font: Any, fill: Any, anchor: str | None = None) -> None:
        self.draw.text(self._xy(xy), text, font=font, fill=fill, anchor=anchor)

    def textlength(self, text: str, font: Any) -> float:
        return float(self.draw.textlength(text, font=font)) / SCALE

    def line(self, xy: Any, *, fill: Any, width: float = 1) -> None:
        self.draw.line(self._xy(xy), fill=fill, width=max(_px(width), 1))

    def rectangle(
        self, xy: Any, *, fill: Any = None, outline: Any = None, width: float = 1
    ) -> None:
        self.draw.rectangle(self._xy(xy), fill=fill, outline=outline, width=max(_px(width), 1))

    def rounded(self, xy: Any, radius: float, *, fill: Any = None, outline: Any = None) -> None:
        self.draw.rounded_rectangle(self._xy(xy), radius=_px(radius), fill=fill, outline=outline)

    def ellipse(self, xy: Any, *, fill: Any = None, outline: Any = None, width: float = 1) -> None:
        self.draw.ellipse(self._xy(xy), fill=fill, outline=outline, width=max(_px(width), 1))


# ----------------------------------------------------------------------------- easing


def _clamp(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def _ease(value: float) -> float:
    """Ease-out cubic: fast arrival, soft landing."""
    return 1 - (1 - _clamp(value)) ** 3


def _ease_io(value: float) -> float:
    """Ease-in-out: the camera never starts or stops abruptly."""
    value = _clamp(value)
    return value * value * (3 - 2 * value)


def _mix(
    colour: tuple[int, int, int], alpha: float, base: tuple[int, int, int] | None = None
) -> Any:
    alpha = _clamp(alpha)
    base = base or ground()
    return tuple(int(base[i] + (colour[i] - base[i]) * alpha) for i in range(3))


def _wrap(pen: _Pen, text: str, font: Any, width: float) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if pen.textlength(trial, font) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _spaced(text: str) -> str:
    return " ".join(text.upper())


# ------------------------------------------------------------------- frame finishing


def _base_frame() -> Image.Image:
    return _base_frame_on(ground())


@lru_cache(maxsize=4)
def _base_frame_on(base: tuple[int, int, int]) -> Image.Image:
    """The film's ground with a soft glow off-centre, so no area is ever flat."""
    small = (WIDTH // 8, HEIGHT // 8)
    glow = Image.new("L", small, 0)
    ImageDraw.Draw(glow).ellipse(
        (small[0] * 0.18, small[1] * 0.05, small[0] * 0.92, small[1] * 0.95), fill=30
    )
    glow = glow.filter(ImageFilter.GaussianBlur(small[1] // 5)).resize((WIDTH, HEIGHT))
    frame = Image.new("RGB", (WIDTH, HEIGHT), base)
    lifted = (34, 42, 56) if base == BG else tuple(min(int(c * 2.6) + 10, 90) for c in base)
    frame.paste(Image.new("RGB", (WIDTH, HEIGHT), lifted), (0, 0), glow)
    # A faint drafting grid gives the camera something to move against.
    draw = ImageDraw.Draw(frame)
    line = (17, 20, 27) if base == BG else tuple(c + 7 + (c // 3) for c in base)
    for x in range(0, WIDTH, _px(80)):
        draw.line((x, 0, x, HEIGHT), fill=line, width=1)
    for y in range(0, HEIGHT, _px(80)):
        draw.line((0, y, WIDTH, y), fill=line, width=1)
    frame = Image.composite(
        Image.new("RGB", (WIDTH, HEIGHT), base), frame, glow.point(lambda v: 255 - min(v * 8, 255))
    )
    return frame


@lru_cache(maxsize=1)
def _vignette() -> Image.Image:
    small = (WIDTH // 8, HEIGHT // 8)
    mask = Image.new("L", small, 150)
    ImageDraw.Draw(mask).ellipse(
        (-small[0] * 0.12, -small[1] * 0.2, small[0] * 1.12, small[1] * 1.2), fill=255
    )
    mask = mask.filter(ImageFilter.GaussianBlur(small[1] // 4)).resize((WIDTH, HEIGHT))
    return Image.merge("RGB", (mask, mask, mask))


@lru_cache(maxsize=1)
def _grain_tiles() -> tuple[Image.Image, ...]:
    """A few frames of film grain, cycled so the grain shimmers like real stock."""
    tiles = []
    rng = random.Random(7)
    for _ in range(6):
        noise = Image.frombytes(
            "L", (WIDTH // 2, HEIGHT // 2), rng.randbytes((WIDTH // 2) * (HEIGHT // 2))
        )
        noise = noise.point(lambda v: 11 + v * 5 // 255).resize((WIDTH, HEIGHT), Image.BILINEAR)
        tiles.append(Image.merge("RGB", (noise, noise, noise)))
    return tuple(tiles)


@lru_cache(maxsize=1)
def _grade_lut() -> list[int]:
    """Dark-mode grade: lifted cool shadows, gently rolled highlights."""
    red = [int(255 * ((v / 255) ** 1.06) * 0.97) for v in range(256)]
    green = [int(255 * ((v / 255) ** 1.03) * 0.985) for v in range(256)]
    blue = [min(255, int(255 * ((v / 255) ** 0.97)) + 3) for v in range(256)]
    return red + green + blue


@lru_cache(maxsize=1)
def _light_leak() -> Image.Image:
    small = (WIDTH // 8, HEIGHT // 8)
    leak = Image.new("RGB", small, (0, 0, 0))
    draw = ImageDraw.Draw(leak)
    draw.ellipse(
        (-small[0] * 0.2, -small[1] * 0.4, small[0] * 0.5, small[1] * 1.4), fill=(255, 120, 40)
    )
    draw.ellipse(
        (small[0] * 0.05, small[1] * 0.1, small[0] * 0.3, small[1] * 0.9), fill=(255, 210, 150)
    )
    return leak.filter(ImageFilter.GaussianBlur(small[1] // 3)).resize((WIDTH, HEIGHT))


def _finish(frame: Image.Image, index: int, look: Look | None = None) -> Image.Image:
    frame = frame.point(_grade_lut())
    if look is not None and not look.is_house:
        # The profile's grade: saturation (0 = black and white) and contrast.
        if look.saturation < 0.99 and look.palette != "colour":
            frame = _desaturate_keep_accent(frame, max(look.saturation, 0.0))
        if abs(look.contrast - 1.0) > 0.01:
            frame = ImageEnhance.Contrast(frame).enhance(look.contrast)
        if look.vignette > 0.05:
            frame = ImageChops.multiply(frame, _vignette())
        return (
            ImageChops.add(frame, _grain_tiles()[index % 6], 1, -13) if look.grain > 0.05 else frame
        )
    frame = ImageChops.multiply(frame, _vignette())
    return ImageChops.add(frame, _grain_tiles()[index % 6], 1, -13)


def _desaturate_keep_accent(frame: Image.Image, saturation: float) -> Image.Image:
    """The profile's black and white, except the video's accent colour, which stays."""
    grey = ImageEnhance.Color(frame).enhance(saturation)
    rgb = np.asarray(frame, dtype=np.int16)
    target = np.array(accent(), dtype=np.int16)
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    near = np.abs(rgb - target).sum(axis=2)
    mask = (chroma > 70) & (near < 150)
    if not mask.any():
        return grey
    keep = Image.fromarray((mask * 255).astype(np.uint8), "L")
    return Image.composite(frame, grey, keep)


def _camera(frame: Image.Image, zoom: float, cx: float = 0.5, cy: float = 0.5) -> Image.Image:
    if zoom <= 1.0005:
        return frame
    w, h = WIDTH / zoom, HEIGHT / zoom
    left = min(max(cx * WIDTH - w / 2, 0), WIDTH - w)
    top = min(max(cy * HEIGHT - h / 2, 0), HEIGHT - h)
    return frame.resize(
        (WIDTH, HEIGHT), Image.BILINEAR, box=(left, top, left + w, top + h), reducing_gap=None
    )


_MOVES = ("push", "drift_right", "pull", "drift_left")
_HOUSE = Look()


def _camera_move(
    frame: Image.Image, move: str, progress: float, amount: float = 0.07
) -> Image.Image:
    p = _ease_io(progress)
    if move == "pull":
        return _camera(frame, 1.0 + amount - amount * p)
    if move == "drift_right":
        return _camera(frame, 1.0 + amount * 0.7, 0.5 + (p - 0.5) * 0.05, 0.5)
    if move == "drift_left":
        return _camera(frame, 1.0 + amount * 0.7, 0.5 - (p - 0.5) * 0.05, 0.5)
    if move == "none":
        return frame
    return _camera(frame, 1.0 + amount * p)


def _dust(pen: _Pen, seed: int, t: float) -> None:
    """Slow drifting motes: a near-invisible layer that keeps empty space alive."""
    rng = random.Random(seed)
    for _ in range(26):
        x0, y0 = rng.uniform(0, LOGICAL_W), rng.uniform(0, LOGICAL_H)
        speed, size, phase = rng.uniform(4, 16), rng.uniform(0.8, 2.2), rng.uniform(0, 6.3)
        x = (x0 + t * speed) % LOGICAL_W
        y = (y0 - t * speed * 0.35 + math.sin(t * 0.7 + phase) * 6) % LOGICAL_H
        glow = 0.10 + 0.08 * math.sin(t * 1.3 + phase)
        pen.ellipse((x, y, x + size, y + size), fill=_mix(BLUE, glow, (16, 19, 25)))


# ------------------------------------------------------------------------- pictures


def prepare_photo(
    path: str | Path, box: tuple[int, int], palette: str = "auto"
) -> Image.Image | None:
    """A picture graded and cropped to the box (physical pixels).

    A colour picture keeps its colour (one colour grade) unless the film is graded
    black and white (``palette="mono"``); a black and white or tinted picture becomes
    the graded duotone print.
    """
    from app.visual import faces, footage

    try:
        with Image.open(path) as source:
            original = ImageOps.exif_transpose(source).convert("RGB")
    except (OSError, ValueError):
        return None
    tall = original.height > original.width * 1.15
    # A standing portrait cropped to a wide frame keeps the head, not the waistcoat.
    at = faces.centering(path, box) or (0.5, 0.14 if tall else 0.35)
    if palette != "mono" and footage.is_colour(original):
        fitted = ImageOps.fit(original, box, Image.LANCZOS, centering=at)
        return footage.colour_grade(fitted)
    image = ImageOps.autocontrast(original.convert("L"), cutoff=1)
    image = ImageEnhance.Contrast(image).enhance(1.2)
    image = ImageOps.fit(image, box, Image.LANCZOS, centering=at)
    return ImageOps.colorize(image, black=(9, 12, 20), white=(240, 236, 224), mid=(112, 122, 136))


class _Scene:
    def __init__(self, tag: str, palette: str = "auto") -> None:
        self.tag = tag
        self.palette = palette
        self.base = _base_frame()
        self.cache: dict[Any, Any] = {}

    def photo(self, path: str, box: tuple[int, int]) -> Image.Image | None:
        """``box`` is in logical units."""
        key = ("photo", path, box)
        if key not in self.cache:
            self.cache[key] = prepare_photo(path, (_px(box[0]), _px(box[1])), self.palette)
        return self.cache[key]


def _typed(text: str, seconds: float, *, cps: float = 22.0) -> tuple[str, bool]:
    shown = int(max(seconds, 0) * cps)
    return text[:shown], shown < len(text)


def _cursor(pen: _Pen, x: float, y: float, size: float, seconds: float) -> None:
    if int(seconds * 2.4) % 2 == 0:
        pen.rectangle((x + 4, y + 2, x + 4 + size * 0.55, y + size * 1.05), fill=accent())


def _highlight_span(line: str, highlight: str) -> tuple[int, int] | None:
    """Where the key phrase sits on this line, including when the phrase wraps."""
    low, key = line.lower(), highlight.lower().strip()
    if not key:
        return None
    if key in low:
        return low.index(key), low.index(key) + len(key)
    words = key.split()
    for cut in range(len(words) - 1, 0, -1):
        head, tail = " ".join(words[:cut]), " ".join(words[cut:])
        if low.rstrip().endswith(head):
            return len(low.rstrip()) - len(head), len(low.rstrip())
        if low.startswith(tail):
            return 0, len(tail)
    return None


# ------------------------------------------------------------------------ beat kinds


def _draw_quote(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    pen = _Pen(frame)
    font = _font(_SERIF, 42)
    text = f"\u201c{str(beat.get('text') or '').strip()}\u201d"
    lines = _wrap(pen, text, font, LOGICAL_W - 340)[:6]
    top = LOGICAL_H / 2 - (len(lines) * 60 + 110) / 2
    label = str(beat.get("label") or "ON THE RECORD")
    pen.rectangle((160, top + 2, 164, top + 16), fill=_mix(RED, t / 0.4))
    pen.text((174, top), _spaced(label)[:80], font=_font(_MONO, 14), fill=_mix(accent(), t / 0.5))
    budget = int(max(t - 0.3, 0) * 30)
    highlight = str(beat.get("highlight") or "")
    y = top + 44
    cursor_at = (160.0, y)
    typing = budget < len(text)
    for line in lines:
        if budget <= 0:
            break
        visible = line[:budget]
        budget -= len(line) + 1
        span = _highlight_span(line, highlight)
        if span and span[0] < len(visible):
            part = visible[span[0] : span[1]]
            x0 = 160 + pen.textlength(line[: span[0]], font)
            pen.rectangle(
                (x0 - 4, y + 4, x0 + pen.textlength(part, font) + 4, y + 54),
                fill=_mix(accent(), 0.9),
            )
            pen.text((160, y), visible, font=font, fill=WHITE)
            pen.text((x0, y), part, font=font, fill=INK)
        else:
            pen.text((160, y), visible, font=font, fill=WHITE)
        cursor_at = (160 + pen.textlength(visible, font), y)
        y += 60
    if typing:
        _cursor(pen, cursor_at[0], cursor_at[1], 42, t)
    # A waveform strip under the quote, like a recording being played back.
    base_y = top + 44 + len(lines) * 60 + 44
    for i in range(110):
        level = abs(math.sin(i * 0.55 + t * 3.1) * math.sin(i * 0.17 + 1.3)) * 22 + 2
        pen.line(
            (160 + i * 7, base_y - level, 160 + i * 7, base_y + level), fill=_mix(accent(), 0.5)
        )


def _draw_photo(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    """Two or three framed prints dealt onto the table one after another."""
    pen = _Pen(frame)
    images = [str(item) for item in beat.get("images") or []][:3]
    labels = [str(item) for item in beat.get("labels") or []]
    count = max(len(images), 1)
    box = {1: (620, 400), 2: (430, 380), 3: (320, 360)}[count]
    gap = 34
    total = count * box[0] + (count - 1) * gap
    x = (LOGICAL_W - total) // 2
    y = (LOGICAL_H - box[1]) // 2 - 30
    for index in range(count):
        appear = _ease((t - 0.15 - index * 0.9) / 0.6)
        if appear <= 0:
            x += box[0] + gap
            continue
        offset = (1 - appear) * 60
        photo = scene.photo(images[index], box) if index < len(images) else None
        left, top = x + offset, y + (1 - appear) * 14
        pen.rectangle(
            (left - 5, top - 5, left + box[0] + 5, top + box[1] + 5), fill=_mix(WHITE, appear)
        )
        if photo is not None:
            shown = (
                photo
                if appear >= 1
                else Image.blend(Image.new("RGB", photo.size, ground()), photo, appear)
            )
            frame.paste(shown, (_px(left), _px(top)))
        else:
            pen.rectangle((left, top, left + box[0], top + box[1]), fill=(18, 20, 24))
            pen.text(
                (left + box[0] / 2, top + box[1] / 2),
                "?",
                font=_font(_MONO_BOLD, 120),
                fill=_mix(accent(), appear),
                anchor="mm",
            )
        if index < len(labels) and labels[index]:
            pen.text(
                (left, top + box[1] + 18),
                _spaced(labels[index])[:60],
                font=_font(_MONO, 14),
                fill=_mix(DIM, appear),
            )
        x += box[0] + gap


def _draw_parallax(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    """One photograph in depth: a blurred back plate, dust, then the print, each moving
    at its own speed so the flat picture reads as a space the camera travels through."""
    images = [str(item) for item in beat.get("images") or []]
    seconds = float(beat.get("seconds") or 4.0)
    p = _ease_io(t / max(seconds, 0.1))
    direction = -1 if int(beat.get("_index") or 0) % 2 else 1
    box = (800, 480)
    key = ("plate", images[0] if images else "", direction)
    if key not in scene.cache:
        plate = None
        if images:
            plate = prepare_photo(
                images[0], (int(WIDTH * 1.16), int(HEIGHT * 1.16)), scene.palette
            )
        if plate is not None:
            plate = plate.filter(ImageFilter.GaussianBlur(_px(14)))
            plate = ImageEnhance.Brightness(plate).enhance(0.36)
        scene.cache[key] = plate
    plate = scene.cache[key]
    if plate is not None:
        slack_x, slack_y = plate.width - WIDTH, plate.height - HEIGHT
        ox = int(slack_x * (0.5 + direction * (p - 0.5) * 0.9))
        frame.paste(plate.crop((ox, slack_y // 2, ox + WIDTH, slack_y // 2 + HEIGHT)), (0, 0))
    pen = _Pen(frame)
    _dust(pen, 11, t * 2.2)
    photo = scene.photo(images[0], box) if images else None
    appear = _ease(t / 0.55)
    grow = 1.0 + 0.06 * p
    w, h = box[0] * grow, box[1] * grow
    left = (LOGICAL_W - w) / 2 - direction * (p - 0.5) * 46
    top = (LOGICAL_H - h) / 2 - 26 + (1 - appear) * 26
    pen.rectangle((left + 14, top + 18, left + w + 14, top + h + 18), fill=(4, 5, 7))
    pen.rectangle((left - 5, top - 5, left + w + 5, top + h + 5), fill=_mix(WHITE, appear))
    if photo is not None:
        shown = photo.resize((_px(w), _px(h)), Image.BILINEAR)
        if appear < 1:
            shown = Image.blend(Image.new("RGB", shown.size, ground()), shown, appear)
        frame.paste(shown, (_px(left), _px(top)))
    else:
        pen.rectangle((left, top, left + w, top + h), fill=(18, 20, 24))
    label = str((beat.get("labels") or [""])[0] or "")
    if label:
        text, _ = _typed(_spaced(label)[:60], t - 0.5, cps=40)
        pen.rectangle((left - 5, top + h + 16, left - 1, top + h + 32), fill=RED)
        pen.text((left + 8, top + h + 16), text, font=_font(_MONO, 14), fill=WHITE)


def _draw_still(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    """One picture filling the frame while the camera travels across it.

    No print border, no label: the picture is the shot. The move (push, pull or a slow
    pan) alternates from one still to the next so consecutive pictures never move alike.
    """
    images = [str(item) for item in beat.get("images") or []]
    seconds = float(beat.get("seconds") or 4.0)
    p = _ease_io(t / max(seconds, 0.1))
    number = int(beat.get("_index") or 0)
    over = 1.14
    key = ("still", images[0] if images else "")
    if key not in scene.cache:
        scene.cache[key] = (
            prepare_photo(images[0], (int(WIDTH * over), int(HEIGHT * over)), scene.palette)
            if images
            else None
        )
    plate = scene.cache[key]
    if plate is None:
        return
    move = ("push", "pan_right", "pull", "pan_left")[number % 4]
    zoom = {"push": 1.0 + (over - 1.0) * p, "pull": over - (over - 1.0) * p}.get(move, 1.06)
    # The window on the plate: the whole plate before a push, smaller as the camera closes.
    scale = 1 / zoom
    w, h = plate.width * scale, plate.height * scale
    slack_x, slack_y = plate.width - w, plate.height - h
    fx = {"pan_right": 0.15 + 0.7 * p, "pan_left": 0.85 - 0.7 * p}.get(move, 0.5)
    left, top = slack_x * fx, slack_y * 0.45
    shot = plate.resize(
        (WIDTH, HEIGHT), Image.BILINEAR, box=(left, top, left + w, top + h), reducing_gap=None
    )
    appear = _ease(t / 0.4)
    if appear < 1:
        shot = Image.blend(frame, shot, appear)
    frame.paste(shot, (0, 0))
    # A soft shade low in the frame, so captions stay readable over any picture.
    frame.paste(_caption_shade(), (0, 0), _caption_shade_mask())


@lru_cache(maxsize=1)
def _caption_shade() -> Image.Image:
    return Image.new("RGB", (WIDTH, HEIGHT), (6, 8, 11))


@lru_cache(maxsize=1)
def _caption_shade_mask() -> Image.Image:
    ramp = np.zeros((HEIGHT, 1), dtype=np.float32)
    start = int(HEIGHT * 0.72)
    ramp[start:, 0] = np.linspace(0.0, 0.62, HEIGHT - start) ** 1.3
    return Image.fromarray((np.repeat(ramp, WIDTH, axis=1) * 255).astype(np.uint8), "L")


def _draw_footage(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    """Real archive film, full frame, graded like the stills, with its credit pinned."""
    from app.visual import footage

    path = str(beat.get("clip") or "")
    key = ("clip", path)
    if key not in scene.cache:
        scene.cache[key] = footage.ClipReader(path, WIDTH, HEIGHT) if path else None
    reader = scene.cache[key]
    shot = (
        reader.frame(int((t + float(beat.get("clip_offset") or 0.0)) * FPS))
        if reader is not None
        else None
    )
    if shot is not None:
        colour_key = ("clip_colour", path)
        if colour_key not in scene.cache:
            # Decided once per clip from its first frame, so the grade never flickers.
            scene.cache[colour_key] = scene.palette != "mono" and footage.is_colour(shot)
        if beat.get("own_look"):
            frame.paste(shot.convert(frame.mode), (0, 0))
        else:
            frame.paste(footage.grade(shot, colour=scene.cache[colour_key]), (0, 0))
    pen = _Pen(frame)
    # Only the credit a licence asks for, small and out of the caption's way. The
    # archive's own title is a catalogue entry, not something to read on screen.
    credit = str(beat.get("credit") or "").strip()
    if credit and t < 3.0:
        pen.text(
            (LOGICAL_W - 40, 30),
            credit[:70],
            font=_font(_MONO, 11),
            fill=_mix(DIM, _ease(t / 0.4)),
            anchor="ra",
        )


def _draw_number(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    pen = _Pen(frame)
    value = str(beat.get("value") or "")
    match = re.search(r"\d[\d,]*(?:\.\d+)?", value)
    shown = value
    landed = t >= 1.4
    if match:
        raw = match.group(0)
        target = float(raw.replace(",", ""))
        current = target * _ease(t / 1.4)
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        text = (
            f"{current:,.{decimals}f}"
            if "," in raw or target >= 1000
            else f"{current:.{decimals}f}"
        )
        shown = value[: match.start()] + text + value[match.end() :]
    font = _font(_SANS_BOLD, 132 if len(shown) <= 12 else 96)
    # The figure punches slightly past full size as it lands, then settles.
    punch = 1.0 + 0.05 * math.exp(-max(t - 1.4, 0) * 7) if landed else 1.0
    cy = LOGICAL_H / 2 - 40
    pen.text((LOGICAL_W / 2, cy), shown, font=font, fill=accent() if landed else WHITE, anchor="mm")
    width = pen.textlength(shown, font) * punch
    reach = _ease((t - 1.4) / 0.5)
    if reach > 0:
        pen.line(
            (
                LOGICAL_W / 2 - width / 2,
                cy + 82,
                LOGICAL_W / 2 - width / 2 + width * reach,
                cy + 82,
            ),
            fill=RED,
            width=4,
        )
    label = str(beat.get("label") or "")
    if label:
        pen.text(
            (LOGICAL_W / 2, cy + 116),
            _spaced(label)[:70],
            font=_font(_MONO, 15),
            fill=_mix(WHITE, (t - 0.8) / 0.6),
            anchor="mm",
        )


def _draw_year(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    pen = _Pen(frame)
    year = str(beat.get("value") or "")[:4]
    start = str(beat.get("from") or "")[:4]
    if not start.isdigit() and year.isdigit():
        start = str(int(year) - 12)
    if start.isdigit() and year.isdigit():
        year = str(int(int(start) + (int(year) - int(start)) * _ease(t / 1.2)))
    tile_w, tile_h, gap = 150, 200, 16
    x = (LOGICAL_W - (len(year) * tile_w + (len(year) - 1) * gap)) // 2
    y = LOGICAL_H // 2 - tile_h // 2 - 30
    for digit in year:
        pen.rounded((x, y, x + tile_w, y + tile_h), 6, fill=PANEL)
        pen.text(
            (x + tile_w / 2, y + tile_h / 2),
            digit,
            font=_font(_MONO_BOLD, 160),
            fill=accent(),
            anchor="mm",
        )
        pen.line((x, y + tile_h // 2, x + tile_w, y + tile_h // 2), fill=ground(), width=2)
        x += tile_w + gap
    label = str(beat.get("label") or "")
    if label:
        font = _font(_SANS, 34)
        lines = _wrap(pen, label, font, 900)[:2]
        for row, line in enumerate(lines):
            pen.text(
                (LOGICAL_W / 2, y + tile_h + 48 + row * 44),
                line,
                font=font,
                fill=_mix(WHITE, (t - 0.7 - row * 0.2) / 0.5),
                anchor="mm",
            )


def _draw_timeline(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    pen = _Pen(frame)
    events = [e for e in beat.get("events") or [] if isinstance(e, dict)][:5]
    y = LOGICAL_H // 2
    step = _timeline_step(beat)
    reach = _ease_io(t / max(len(events) * step, 1.2))
    pen.line((140, y, 140 + (LOGICAL_W - 280) * reach, y), fill=_mix(DIM, 0.7), width=2)
    for index, event in enumerate(events):
        x = 140 + (LOGICAL_W - 280) * (index + 0.5) / max(len(events), 1)
        appear = _ease((t - 0.25 - index * step) / 0.5)
        if appear <= 0:
            continue
        ring = 6 + 14 * (1 - appear)
        pen.ellipse(
            (x - ring, y - ring, x + ring, y + ring), outline=_mix(accent(), appear), width=2
        )
        pen.ellipse((x - 6, y - 6, x + 6, y + 6), fill=_mix(accent(), appear))
        up = index % 2 == 0
        date_y = y - 108 if up else y + 28
        pen.text(
            (x, date_y),
            _spaced(str(event.get("date") or ""))[:30],
            font=_font(_MONO_BOLD, 15),
            fill=_mix(accent(), appear),
            anchor="ma",
        )
        lines = _wrap(pen, str(event.get("label") or ""), _font(_SANS, 22), 240)[:2]
        for offset, line in enumerate(lines):
            pen.text(
                (x, date_y + 28 + offset * 27 + (1 - appear) * 8),
                line,
                font=_font(_SANS, 22),
                fill=_mix(WHITE, appear),
                anchor="ma",
            )


def _timeline_step(beat: dict[str, Any]) -> float:
    count = max(len(beat.get("events") or []), 1)
    return min(0.9, max(float(beat.get("seconds") or 4.0) - 1.2, 1.0) / count)


def _draw_name(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    pen = _Pen(frame)
    font = _font(_MONO_BOLD, 58)
    full = str(beat.get("text") or "").upper()[:30]
    text, typing = _typed(full, t - 0.2, cps=18)
    x, y = (LOGICAL_W - pen.textlength(full, font)) / 2, LOGICAL_H // 2 - 60
    for i in range(46):
        if (i * 37) % 11 < 3:
            dx, dy = x + i * 14, y - 60 + ((i * 53) % 34)
            pen.rectangle(
                (dx, dy, dx + 3, dy + 3), fill=_mix(accent(), 0.5 + 0.5 * math.sin(t * 2 + i))
            )
    pen.text((x, y), text, font=font, fill=accent())
    _cursor(pen, x + pen.textlength(text, font), y, 58, t if not typing else 0)
    label = str(beat.get("label") or "")
    if label and not typing:
        pen.text((x, y + 86), _spaced(label)[:70], font=_font(_MONO, 13), fill=DIM)


def _draw_chapter(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    pen = _Pen(frame)
    number = f"{int(beat.get('number') or 1):02d}"
    slam = _ease(t / 0.35)
    size = 300 + (1 - slam) * 160
    pen.text(
        (LOGICAL_W / 2, LOGICAL_H / 2 - 20),
        number,
        font=_font(_SANS_BOLD, size),
        fill=_mix((44, 50, 62), slam),
        anchor="mm",
    )
    pen.text(
        (LOGICAL_W / 2, LOGICAL_H / 2 - 206),
        _spaced("Chapter " + number),
        font=_font(_MONO, 14),
        fill=_mix(RED, (t - 0.2) / 0.4),
        anchor="mm",
    )
    font = _font(_SANS_BOLD, 54)
    full = str(beat.get("text") or "").upper()[:34]
    lines = _wrap(pen, full, font, LOGICAL_W - 240)[:2]
    y = LOGICAL_H / 2 + 74
    for row, line in enumerate(lines):
        appear = _ease((t - 0.35 - row * 0.15) / 0.45)
        pen.text(
            (LOGICAL_W / 2, y + row * 66 + (1 - appear) * 24),
            line,
            font=font,
            fill=_mix(WHITE, appear),
            anchor="ma",
        )
    reach = 150 * _ease((t - 0.5) / 0.7)
    base = y + len(lines) * 66 + 18
    pen.line((LOGICAL_W / 2 - reach, base, LOGICAL_W / 2 + reach, base), fill=accent(), width=3)


def _draw_statement(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    pen = _Pen(frame)
    text = str(beat.get("text") or "")
    font = _font(_SANS_BOLD, 50 if len(text) < 70 else 40)
    pitch = 68 if len(text) < 70 else 56
    lines = _wrap(pen, text, font, LOGICAL_W - 360)[:4]
    highlight = str(beat.get("highlight") or "").lower()
    y = LOGICAL_H / 2 - len(lines) * pitch / 2 - 10
    shown = 0
    for line in lines:
        x = (LOGICAL_W - pen.textlength(line, font)) / 2
        for word in line.split(" "):
            appear = _ease((t - 0.1 - shown * 0.07) / 0.3)
            shown += 1
            key = word.strip(".,;:!?\u201c\u201d\"'").lower()
            marked = bool(highlight) and key == highlight
            if appear > 0:
                pen.text(
                    (x, y + (1 - appear) * 14),
                    word,
                    font=font,
                    fill=_mix(accent() if marked else WHITE, appear),
                )
            x += pen.textlength(word + " ", font)
        y += pitch


# -- documents ----------------------------------------------------------------------


def _build_page(scene: _Scene, beat: dict[str, Any]) -> dict[str, Any]:
    """Typeset the page once: the sharp page, a blurred copy and where the key lines sit."""
    page_w, page_h = 780, 620
    page = Image.new("RGB", (_px(page_w), _px(page_h)), PAPER)
    # Local scale trick: draw on the page with the same logical pen.
    pen = _Pen(page)
    source = str(beat.get("source") or "On the record").strip()
    date = str(beat.get("date") or "").strip()
    pen.rectangle((0, 0, page_w, 8), fill=INK)
    pen.text((48, 34), _spaced(source)[:54], font=_font(_MONO_BOLD, 13), fill=(120, 30, 26))
    if date:
        width = pen.textlength(date.upper(), _font(_MONO, 13))
        pen.text((page_w - 48 - width, 34), date.upper(), font=_font(_MONO, 13), fill=(90, 90, 94))
    y = 66.0
    title = str(beat.get("title") or "").strip()
    if title:
        for line in _wrap(pen, title, _font(_SERIF_BOLD, 28), page_w - 96)[:3]:
            pen.text((48, y), line, font=_font(_SERIF_BOLD, 28), fill=INK)
            y += 38
        y += 6
    pen.line((48, y, page_w - 48, y), fill=(150, 146, 136), width=1)
    y += 22
    body = _font(_SERIF, 23)
    key_text = str(beat.get("text") or "").strip()
    paragraphs = [
        (str(beat.get("before") or "").strip(), False),
        (key_text, True),
        (str(beat.get("after") or "").strip(), False),
    ]
    boxes: list[tuple[float, float, float, float]] = []
    for text, is_key in paragraphs:
        if not text:
            continue
        for line in _wrap(pen, text, body, page_w - 96):
            if y > page_h - 46:
                break
            pen.text((48, y), line, font=body, fill=INK if is_key else (96, 94, 90))
            if is_key:
                boxes.append((44, y + 2, 48 + pen.textlength(line, body) + 4, y + 31))
            y += 34
        y += 16
    # Faded filler rules hint that the page continues without inventing any wording.
    while y < page_h - 30:
        pen.rectangle((48, y + 8, page_w - 48 - (int(y) * 37) % 180, y + 12), fill=(206, 202, 190))
        y += 34
    if not boxes:
        boxes = [(44, 120, page_w - 44, 150)]
    blurred = page.filter(ImageFilter.GaussianBlur(_px(3.2)))
    blurred = ImageEnhance.Brightness(blurred).enhance(0.82)
    top, bottom = boxes[0][1], boxes[-1][3]
    mask = Image.new("L", page.size, 255)
    ImageDraw.Draw(mask).rectangle((0, _px(top - 12), page.width, _px(bottom + 12)), fill=0)
    mask = mask.filter(ImageFilter.GaussianBlur(_px(10)))
    focused = Image.composite(blurred, page, mask)
    return {
        "page": page,
        "focused": focused,
        "boxes": boxes,
        "size": (page_w, page_h),
        "focus_y": (top + bottom) / 2,
    }


def _draw_document(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    key = ("page", id(beat))
    if key not in scene.cache:
        scene.cache[key] = _build_page(scene, beat)
    built = scene.cache[key]
    page_w, page_h = built["size"]
    seconds = float(beat.get("seconds") or 4.0)
    focus = _ease_io((t - 0.5) / 0.9)
    page = built["page"] if focus <= 0 else Image.blend(built["page"], built["focused"], focus)
    if focus <= 0:
        page = page.copy()
    # The highlighter sweeps line by line; the red box variant draws round the passage.
    boxes = built["boxes"]
    sweep = (t - 1.1) / max(min(0.45 * len(boxes), 1.4), 0.3)
    style = str(beat.get("mark") or "sweep")
    if sweep > 0 and style == "sweep":
        per_line = 1 / len(boxes)
        for row, (x0, y0, x1, y1) in enumerate(boxes):
            part = _clamp((sweep - row * per_line) / per_line)
            if part <= 0:
                break
            region = (_px(x0), _px(y0), _px(x0 + (x1 - x0) * _ease_io(part)), _px(y1))
            if region[2] > region[0]:
                crop = page.crop(region)
                page.paste(
                    ImageChops.multiply(crop, Image.new("RGB", crop.size, (255, 222, 60))), region
                )
    elif sweep > 0:
        x0 = min(b[0] for b in boxes) - 8
        x1 = max(b[2] for b in boxes) + 8
        y0, y1 = boxes[0][1] - 8, boxes[-1][3] + 8
        reach = _ease_io(sweep)
        draw = ImageDraw.Draw(page)
        perimeter = 2 * ((x1 - x0) + (y1 - y0))
        remaining = perimeter * reach
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        for a, b in zip(corners, corners[1:], strict=False):
            length = abs(b[0] - a[0]) + abs(b[1] - a[1])
            part = _clamp(remaining / length)
            if part <= 0:
                break
            end = (a[0] + (b[0] - a[0]) * part, a[1] + (b[1] - a[1]) * part)
            draw.line((_px(a[0]), _px(a[1]), _px(end[0]), _px(end[1])), fill=RED, width=_px(4))
            remaining -= length
    # The page rises into frame, then the camera pushes in on the marked passage.
    rise = _ease(t / 0.5)
    push = _ease_io((t - 0.4) / max(seconds - 0.8, 1.0))
    zoom = 1.0 + 0.32 * push
    w, h = page_w * zoom, page_h * zoom
    focus_y = built["focus_y"] * zoom
    centred_top = (LOGICAL_H - h) / 2
    follow_top = LOGICAL_H / 2 - focus_y
    top = centred_top + (follow_top - centred_top) * push + (1 - rise) * LOGICAL_H * 0.7
    left = (LOGICAL_W - w) / 2
    pen = _Pen(frame)
    pen.rectangle((left + 16, top + 20, left + w + 16, top + h + 20), fill=(3, 4, 6))
    shown = page.resize((_px(w), _px(h)), Image.BILINEAR)
    frame.paste(shown, (_px(left), _px(top)))


def _draw_evidence(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    """A source card: who published it, when, and the headline, with a red underline."""
    pen = _Pen(frame)
    card_w, card_h = 900, 380
    arrive = _ease(t / 0.45)
    left = (LOGICAL_W - card_w) / 2 + (1 - arrive) * 220
    top = (LOGICAL_H - card_h) / 2 - 10
    pen.rounded((left + 26, top + 26, left + card_w + 26, top + card_h + 26), 4, fill=(15, 18, 23))
    pen.rounded((left + 12, top + 12, left + card_w + 12, top + card_h + 12), 4, fill=(18, 21, 27))
    pen.rounded((left, top, left + card_w, top + card_h), 4, fill=_mix(PANEL, arrive))
    pen.rectangle((left, top, left + 8, top + card_h), fill=_mix(RED, arrive))
    kicker = _spaced(str(beat.get("kicker") or "On the record"))[:56]
    pen.text((left + 44, top + 36), kicker, font=_font(_MONO_BOLD, 14), fill=_mix(RED, arrive))
    date = str(beat.get("date") or "").upper()
    if date:
        width = pen.textlength(date, _font(_MONO, 14))
        pen.text(
            (left + card_w - 44 - width, top + 36),
            date,
            font=_font(_MONO, 14),
            fill=_mix(DIM, arrive),
        )
    headline = str(beat.get("headline") or beat.get("text") or "")
    font = _font(_SERIF_BOLD, 44 if len(headline) < 80 else 34)
    pitch = 58 if len(headline) < 80 else 46
    lines = _wrap(pen, headline, font, card_w - 88)[:5]
    y = top + 84
    highlight = str(beat.get("highlight") or "")
    for row, line in enumerate(lines):
        appear = _ease((t - 0.3 - row * 0.14) / 0.4)
        if appear > 0:
            pen.text(
                (left + 44, y + (1 - appear) * 12),
                line,
                font=font,
                fill=_mix(WHITE, appear, PANEL),
            )
            span = _highlight_span(line, highlight)
            reach = _ease_io((t - 1.2) / 0.5)
            if span and reach > 0:
                x0 = left + 44 + pen.textlength(line[: span[0]], font)
                x1 = x0 + pen.textlength(line[span[0] : span[1]], font) * reach
                pen.line((x0, y + pitch - 8, x1, y + pitch - 8), fill=accent(), width=5)
        y += pitch
    footer = str(beat.get("footer") or "")
    if footer:
        pen.text(
            (left + 44, top + card_h - 44),
            _spaced(footer)[:70],
            font=_font(_MONO, 13),
            fill=_mix(DIM, (t - 0.9) / 0.5, PANEL),
        )


# -- maps -----------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _world() -> dict[str, Any]:
    path = Path(__file__).with_name("data") / "world.json"
    try:
        return dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {"land": [], "places": {}}


def find_places(text: str, limit: int = 4) -> list[dict[str, Any]]:
    """Places named in the text that the built-in atlas can put on a map, in order."""
    atlas = _world()["places"]
    found: list[tuple[int, str]] = []
    taken: list[tuple[int, int]] = []
    for match in re.finditer(r"\b[A-Z][\w.'-]*(?:\s+(?:of\s+)?[A-Z][\w.'-]*){0,2}", text):
        words = match.group(0).split()
        for size in range(len(words), 0, -1):
            name = " ".join(words[:size]).strip(".,'")
            if name.lower() in atlas and len(name) > 3:
                start = match.start()
                if not any(a <= start < b for a, b in taken):
                    taken.append((start, start + len(name)))
                    found.append((start, name))
                break
    places: list[dict[str, Any]] = []
    for _, name in sorted(found):
        lon, lat = atlas[name.lower()]
        if all(abs(p["lon"] - lon) + abs(p["lat"] - lat) > 1.5 for p in places):
            places.append({"name": name, "lon": lon, "lat": lat})
    return places[:limit]


def _build_map(beat: dict[str, Any]) -> dict[str, Any]:
    places = [p for p in beat.get("places") or [] if isinstance(p, dict)]
    lons = [float(p["lon"]) for p in places] or [0.0]
    lats = [float(p["lat"]) for p in places] or [20.0]
    span_lon = max(max(lons) - min(lons), 0.0) * 1.7 + 30
    span_lat = max(max(lats) - min(lats), 0.0) * 1.9 + 18
    span_lon = min(max(span_lon, span_lat * 16 / 9, 70.0), 360.0)
    span_lat = span_lon * 9 / 16
    centre_lon = (max(lons) + min(lons)) / 2
    centre_lat = min(max((max(lats) + min(lats)) / 2, -90 + span_lat / 2), 90 - span_lat / 2)
    left, top = centre_lon - span_lon / 2, centre_lat + span_lat / 2

    def project(lon: float, lat: float) -> tuple[float, float]:
        return ((lon - left) / span_lon * WIDTH, (top - lat) / span_lat * HEIGHT)

    image = Image.new("RGB", (WIDTH, HEIGHT), (9, 12, 17))
    draw = ImageDraw.Draw(image)
    step = 10 if span_lon < 140 else 20
    for lon in range(-180, 181, step):
        x = project(lon, 0)[0]
        draw.line((x, 0, x, HEIGHT), fill=(16, 21, 29), width=1)
    for lat in range(-80, 81, step):
        y = project(0, lat)[1]
        draw.line((0, y, WIDTH, y), fill=(16, 21, 29), width=1)
    for shift in (-360, 0, 360):
        for polygon in _world()["land"]:
            points = [project(x + shift, y) for x, y in polygon]
            if max(p[0] for p in points) < 0 or min(p[0] for p in points) > WIDTH:
                continue
            draw.polygon(points, fill=(24, 32, 44), outline=(58, 78, 104))
    return {
        "image": image,
        "points": [project(float(p["lon"]), float(p["lat"])) for p in places],
        "names": [str(p.get("name") or "") for p in places],
    }


def _arc(
    a: tuple[float, float], b: tuple[float, float], steps: int = 48
) -> list[tuple[float, float]]:
    dist = math.hypot(b[0] - a[0], b[1] - a[1])
    lift = min(dist * 0.22, HEIGHT * 0.22)
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 - lift)
    points = []
    for i in range(steps + 1):
        u = i / steps
        points.append(
            (
                (1 - u) ** 2 * a[0] + 2 * (1 - u) * u * mid[0] + u * u * b[0],
                (1 - u) ** 2 * a[1] + 2 * (1 - u) * u * mid[1] + u * u * b[1],
            )
        )
    return points


def _map_leg_seconds(beat: dict[str, Any]) -> float:
    legs = max(len(beat.get("places") or []) - 1, 1)
    return min(1.3, max(float(beat.get("seconds") or 4.0) - 1.4, 1.0) / legs)


def _draw_map(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    key = ("map", id(beat))
    if key not in scene.cache:
        scene.cache[key] = _build_map(beat)
    built = scene.cache[key]
    frame.paste(built["image"], (0, 0))
    draw = ImageDraw.Draw(frame)
    points: list[tuple[float, float]] = built["points"]
    leg = _map_leg_seconds(beat)
    # Routes draw themselves leg by leg, each a glowing line with a bright head.
    for index in range(len(points) - 1):
        progress = _ease_io((t - 0.5 - index * leg) / leg)
        if progress <= 0:
            break
        path = _arc(points[index], points[index + 1])
        shown = path[: max(int(len(path) * progress), 2)]
        for width, colour in ((14, (70, 46, 12)), (7, (160, 110, 20)), (3, accent())):
            draw.line(shown, fill=colour, width=_px(width), joint="curve")
        hx, hy = shown[-1]
        if progress < 1:
            radius = _px(7)
            draw.ellipse((hx - radius, hy - radius, hx + radius, hy + radius), fill=(255, 244, 200))
    label_font = _font(_MONO_BOLD, 15)
    for index, (x, y) in enumerate(points):
        at = 0.3 + (index - 1) * leg + leg if index else 0.25
        appear = _ease((t - at) / 0.4)
        if appear <= 0:
            continue
        pulse = (t - at) % 1.6 / 1.6
        ring = _px(8 + 30 * pulse)
        draw.ellipse(
            (x - ring, y - ring, x + ring, y + ring),
            outline=_mix(RED, (1 - pulse) * appear, (24, 32, 44)),
            width=_px(2),
        )
        dot = _px(6)
        draw.ellipse((x - dot, y - dot, x + dot, y + dot), fill=_mix(RED, appear, (24, 32, 44)))
        name, _ = _typed(built["names"][index].upper()[:28], t - at, cps=26)
        if name:
            width = draw.textlength(name, font=label_font)
            tx = x + _px(14) if x + _px(30) + width < WIDTH else x - _px(14) - width - _px(16)
            ty = y - _px(30)
            draw.rectangle((tx, ty, tx + width + _px(16), ty + _px(26)), fill=(8, 10, 14))
            draw.text((tx + _px(8), ty + _px(4)), name, font=label_font, fill=WHITE)
    label = str(beat.get("label") or "")
    if label:
        pen = _Pen(frame)
        pen.rectangle((60, LOGICAL_H - 92, 64, LOGICAL_H - 74), fill=RED)
        pen.text((74, LOGICAL_H - 92), _spaced(label)[:70], font=_font(_MONO, 14), fill=WHITE)


_DRAW = {
    "quote": _draw_quote,
    "photo": _draw_photo,
    "parallax": _draw_parallax,
    "still": _draw_still,
    "number": _draw_number,
    "year": _draw_year,
    "timeline": _draw_timeline,
    "name": _draw_name,
    "chapter": _draw_chapter,
    "statement": _draw_statement,
    "document": _draw_document,
    "evidence": _draw_evidence,
    "map": _draw_map,
}
# Beats that move their own camera; the generic push would fight them.
# The globe turns itself and the date card is type: a camera move on top only pushes
# their edge labels off the frame.
_OWN_CAMERA = {
    "footage": "none",
    "evidence_board": "none",
    "collage": "none",
    "document": "none",
    "parallax": "none",
    "still": "none",
    "map": "push",
    "chapter": "pull",
    "globe": "none",
    "dateflip": "none",
    "terrain": "none",
    "crowd": "push",
    "blocks": "pull",
    "network": "none",
    "versions": "none",
    "countdown": "none",
    "redacted": "none",
    "annotated": "none",
    "atmosphere": "none",
}


def beat_events(beat: dict[str, Any]) -> list[dict[str, Any]]:
    """Sound cues for one beat, in seconds from the start of the beat.

    Each visual action names the effect that belongs to it, so picture and sound are
    planned together instead of effects being scattered over the mix afterwards.
    """
    kind = str(beat.get("kind") or "statement")
    seconds = float(beat.get("seconds") or TARGET_BEAT_SECONDS)
    events: list[dict[str, Any]] = []
    transition = str(beat.get("transition") or "cut")
    if transition.startswith(("whip", "push")) or transition in {"zoom", "wipe"}:
        events.append({"t": 0.0, "sfx": "whoosh"})
    elif transition in {"dip_black", "iris"}:
        events.append({"t": 0.0, "sfx": "sub_drop"})
    elif transition == "leak":
        events.append({"t": 0.0, "sfx": "swell"})
    own = beat.get("sfx_events")
    if isinstance(own, list) and own:
        from app.audio import sfx

        # A drawn passage names its own cues: a sweep for each flight of the camera,
        # paper when a card lands, a ticker under a count, a stamp on a record.
        events += [
            {
                "t": round(float(e["t"]), 3),
                "sfx": str(e["sfx"]),
                **({"flight": True} if e.get("flight") else {}),
            }
            for e in own
            if isinstance(e, dict) and str(e.get("sfx") or "") in sfx.SFX_NAMES
        ]
    elif kind == "chapter":
        events.append({"t": 0.0, "sfx": "sub_drop"})
    elif kind == "document":
        events += [{"t": 0.05, "sfx": "paper"}, {"t": 1.1, "sfx": "marker"}]
    elif kind == "evidence":
        events += [{"t": 0.05, "sfx": "paper"}, {"t": 1.2, "sfx": "marker"}]
    elif kind in {"quote", "name"}:
        events.append({"t": 0.3, "sfx": "keys"})
    elif kind in {"number", "year"}:
        events += [
            {"t": 0.0, "sfx": "ticker"},
            {"t": 1.4 if kind == "number" else 1.2, "sfx": "hit"},
        ]
    elif kind == "timeline":
        step = _timeline_step(beat)
        count = len(beat.get("events") or [])
        events += [{"t": round(0.25 + i * step, 2), "sfx": "tick"} for i in range(min(count, 5))]
    elif kind == "map":
        leg = _map_leg_seconds(beat)
        count = len(beat.get("places") or [])
        events.append({"t": 0.25, "sfx": "ping"})
        events += [{"t": round(0.5 + i * leg, 2), "sfx": "ping"} for i in range(1, min(count, 4))]
    elif kind in {"photo", "parallax"}:
        events.append({"t": 0.15, "sfx": "shutter"})
    elif kind == "globe":
        count = len(beat.get("places") or [])
        events.append({"t": 0.0, "sfx": "swell"})
        events += [{"t": round(1.8 + i * 0.9, 2), "sfx": "ping"} for i in range(min(count, 4))]
    elif kind == "dateflip":
        count = len(str(beat.get("value") or ""))
        events += [{"t": round(0.25 + i * 0.08, 2), "sfx": "flip"} for i in range(min(count, 8))]
        events.append({"t": round(0.7 + count * 0.08, 2), "sfx": "hit"})
    elif kind == "crowd":
        events += [{"t": round(0.15 + i * 0.28, 2), "sfx": "tick"} for i in range(4)]
        events.append({"t": 1.4, "sfx": "hit"})
    elif kind == "terrain":
        events += [{"t": 0.0, "sfx": "swell"}, {"t": 1.0, "sfx": "ping"}]
    elif kind == "blocks":
        events += [{"t": 0.2, "sfx": "ticker"}, {"t": 1.2, "sfx": "hit"}]
    elif kind == "network":
        count = len(beat.get("nodes") or [])
        events += [{"t": round(0.15 + i * 0.3, 2), "sfx": "ping"} for i in range(min(count, 5))]
        events.append({"t": round(0.5 + 0.35 * max(count - 1, 1) + 0.6, 2), "sfx": "hit"})
    elif kind == "versions":
        events += [{"t": 0.15, "sfx": "paper"}, {"t": 1.05, "sfx": "paper"},
                   {"t": 1.5, "sfx": "pen"}]  # fmt: skip
    elif kind == "countdown":
        from app.visual import cinema

        ticks = cinema.countdown_ticks(beat)
        events += [{"t": at, "sfx": "flip"} for at in ticks]
        events.append({"t": round((ticks[-1] if ticks else 1.0) + 0.1, 2), "sfx": "thud"})
    elif kind == "redacted":
        events += [{"t": 0.05, "sfx": "paper"}, {"t": 0.3, "sfx": "pen"},
                   {"t": 0.62, "sfx": "pen"}, {"t": 1.2, "sfx": "keys"}]  # fmt: skip
    elif kind == "annotated":
        events.append({"t": 0.15, "sfx": "shutter"})
        events += [{"t": round(0.9 + i * 0.9, 2), "sfx": "ping"}
                   for i in range(len(beat.get("notes") or []))]  # fmt: skip
    elif kind == "atmosphere":
        events.append({"t": 0.0, "sfx": "drone"})
    elif kind == "statement":
        events.append({"t": 0.2, "sfx": "thud"})
    if beat.get("riser") and seconds > 2.2:
        # The breath before a chapter turn: ends exactly on the cut out of this beat.
        events.append({"t": round(seconds - 2.0, 2), "sfx": "riser"})
    return [e for e in events if e["t"] < seconds]


# Text cards sit on a lit ground: the softened picture from the same passage when there is
# one, else a lifted grey. On the charcoal base they read as black frames (the review
# film measured 18 s of "black" that was text cards and their empty lead-in).
_CARD_KINDS = {"statement", "name"}
_CARD_FLOOR = (36, 38, 45)


def _card_ground(scene: _Scene, beat: dict[str, Any]) -> Image.Image:
    path = str(beat.get("backdrop") or "")
    key = ("card", path)
    if key not in scene.cache:
        ground = None
        if path:
            photo = scene.photo(path, (LOGICAL_W, LOGICAL_H))
            if photo is not None:
                ground = photo.convert("RGB").resize((WIDTH, HEIGHT))
                ground = ground.filter(ImageFilter.GaussianBlur(_px(22)))
                ground = ImageEnhance.Brightness(ground).enhance(0.42)
        if ground is None:
            small = (WIDTH // 8, HEIGHT // 8)
            glow = Image.new("L", small, 0)
            ImageDraw.Draw(glow).ellipse(
                (small[0] * 0.12, small[1] * 0.08, small[0] * 0.88, small[1] * 0.92), fill=255
            )
            glow = glow.filter(ImageFilter.GaussianBlur(small[1] // 4)).resize((WIDTH, HEIGHT))
            tint = accent()
            lit = tuple(int(46 + c * 0.08) for c in tint)
            ground = Image.new("RGB", (WIDTH, HEIGHT), _CARD_FLOOR)
            ground.paste(Image.new("RGB", (WIDTH, HEIGHT), lit), (0, 0), glow)
        scene.cache[key] = ImageChops.lighter(ground, Image.new("RGB", ground.size, _CARD_FLOOR))
    return scene.cache[key].copy()


def render_frame(
    scene: _Scene,
    beat: dict[str, Any],
    t: float,
    seconds: float,
    *,
    previous: Image.Image | None = None,
    index: int = 0,
    look: Look | None = None,
) -> Image.Image:
    """One finished frame: content, camera move, transition from the last beat, grade.

    ``look`` is the production profile's slice for the renderer; without one the
    frame is the house look, unchanged.
    """
    look = look or _HOUSE
    kind = str(beat.get("kind"))
    number = int(beat.get("_index") or 0)
    frame = _card_ground(scene, beat) if kind in _CARD_KINDS else scene.base.copy()
    if kind not in {
        "map", "parallax", "still", "globe", "terrain", "footage", "annotated", "atmosphere",
        "redacted", "evidence_board", "collage",
    }:  # fmt: skip
        _dust(_Pen(frame), 3, t + index * 0.01)
    if kind == "footage":
        _draw_footage(scene, frame, beat, t)
    elif kind in {"globe", "dateflip"}:
        from app.visual import motion

        (motion.draw_globe if kind == "globe" else motion.draw_dateflip)(scene, frame, beat, t)
    elif kind in {"crowd", "terrain", "blocks"}:
        from app.visual import scenery

        scenery.DRAW[kind](scene, frame, beat, t)
    elif kind in {"network", "versions", "countdown", "redacted", "annotated", "atmosphere"}:
        from app.visual import cinema

        cinema.DRAW[kind](scene, frame, {**beat, "seconds": seconds}, t)
    elif kind in {"evidence_board", "collage"}:
        from app.visual import scenes

        scenes.DRAW[kind](scene, frame, {**beat, "seconds": seconds}, t)
    else:
        _DRAW.get(kind, _draw_statement)(scene, frame, beat, t)
    web_credit = str(beat.get("web_credit") or "")
    if web_credit:
        # Pictures and clips from the open web carry their credit while on screen.
        _Pen(frame).text(
            (LOGICAL_W - 40, 30), web_credit[:70], font=_font(_MONO, 12),
            fill=_mix(DIM, _ease(min(1.0, t / 0.4))), anchor="ra",
        )  # fmt: skip
    if beat.get("particles"):
        from app.visual import cinema

        cinema.particles(frame, number + 1, t)
    if look.callouts and kind in {"photo", "parallax"} and beat.get("callout"):
        from app.visual import motion

        anchor = tuple(beat.get("callout_at") or (LOGICAL_W * 0.46, LOGICAL_H * 0.42))
        motion.callout(
            frame, (float(anchor[0]), float(anchor[1])), str(beat["callout"]).upper(), t - 0.9
        )
    # A shot we rendered ourselves (the browser's motion graphics) is shown as made:
    # no light ground, corner tag or grade on top of its own look.
    own = kind == "footage" and bool(beat.get("own_look"))
    if look.wants_light(number, kind) and not own and _GROUND[1]:
        from app.visual import motion

        frame = motion.to_light_ground(frame)
    move = _OWN_CAMERA.get(kind) or _MOVES[number % len(_MOVES)]
    if look.camera_still(number) and kind not in _OWN_CAMERA:
        move = "none"
    camera = beat.get("camera")
    if isinstance(camera, dict) and camera.get("start") and camera.get("end"):
        # A keyframed move from the scene plan replaces the generic one.
        from app.visual import cinema

        frame = cinema.apply_camera(frame, camera, t / max(seconds, 0.1), t, number)
    else:
        frame = _camera_move(
            frame, move, t / max(seconds, 0.1), max(look.max_zoom - 1.0, 0.0)
        )
    # Pinned to the screen, not the picture, so camera moves never crop it.
    if scene.tag and look.corner_tag and not own:
        pen = _Pen(frame)
        pen.rectangle((40, 32, 43, 44), fill=RED)
        pen.text((50, 30), _spaced(scene.tag)[:60], font=_font(_MONO, 13), fill=DIM)
    transition = str(beat.get("transition") or "cut")
    span = float(beat.get("transition_seconds") or 0) or (
        DISSOLVE_SECONDS
        if transition in {"dissolve", "dip_black", "dip_white", "iris"}
        else TRANSITION_SECONDS
    )
    if t < span and transition != "cut":
        frame = _transition(frame, previous or scene.base, transition, t / span)
    return frame if own else _finish(frame, index, look)


def _transition(
    frame: Image.Image, previous: Image.Image, kind: str, progress: float
) -> Image.Image:
    p = _ease_io(progress)
    energy = math.sin(math.pi * _clamp(progress))
    if kind in {"whip_left", "whip_right"}:
        direction = -1 if kind == "whip_left" else 1
        canvas = Image.new("RGB", (WIDTH, HEIGHT), ground())
        canvas.paste(previous, (int(direction * p * WIDTH), 0))
        canvas.paste(frame, (int(direction * (p - 1) * WIDTH), 0))
        radius = int(energy * WIDTH * 0.06)
        return canvas.filter(ImageFilter.BoxBlur((radius, 0))) if radius > 1 else canvas
    if kind == "zoom":
        out = _camera(previous, 1.0 + 1.4 * p)
        into = _camera(frame, 1.0 + 0.5 * (1 - p))
        mixed = Image.blend(out, into, p)
        radius = int(energy * _px(9))
        return mixed.filter(ImageFilter.BoxBlur(radius)) if radius > 1 else mixed
    if kind == "dissolve":
        return Image.blend(previous, frame, _clamp(progress))
    if kind == "leak":
        leak = _light_leak()
        shift = int((p - 0.5) * WIDTH * 0.8)
        moved = ImageChops.offset(leak, shift, 0)
        return ImageChops.add(frame, ImageEnhance.Brightness(moved).enhance(energy * 0.9))
    from app.visual import cinema

    if kind in cinema.TRANSITIONS:
        return cinema.transition(frame, previous, kind, progress)
    return frame


def _ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return str(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:  # noqa: BLE001 - any import/lookup problem is the same missing binary
        raise RuntimeError("ffmpeg is not installed, so scenes cannot be rendered.") from None


class OriginsRenderer:
    """Renders one scene (a list of beats) to an H.264 MP4."""

    def render_mp4(
        self,
        spec: dict[str, Any],
        *,
        output_path: str | Path,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        beats = [dict(b) for b in spec.get("beats") or [] if isinstance(b, dict)]
        if not beats:
            raise ValueError("An Origins scene needs at least one beat.")
        total = sum(max(float(b.get("seconds") or MIN_BEAT_SECONDS), 1.0) for b in beats)
        if total > MAX_SCENE_SECONDS + 0.5:
            raise ValueError("An Origins scene is limited to 90 seconds.")
        look = Look.from_dict(spec.get("look")) if spec.get("look") else None
        scene = _Scene(str(spec.get("tag") or ""), look.palette if look else "auto")
        brief = dict(spec.get("brief") or {})
        set_accent(brief.get("accent") or (look.accent if look and not look.is_house else None))
        set_ground(brief.get("ground"), light=bool(brief.get("light_plates", True)))
        command = [
            _ffmpeg(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{WIDTH}x{HEIGHT}", "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(output_path),
        ]  # fmt: skip
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)  # noqa: S603
        frames = 0
        events: list[dict[str, Any]] = []
        previous: Image.Image | None = None
        if spec.get("previous_frame"):
            # The last frame of the section before this one, so the first transition
            # is cut from the real outgoing picture.
            try:
                with Image.open(str(spec["previous_frame"])) as outgoing:
                    previous = outgoing.convert("RGB").resize((WIDTH, HEIGHT))
            except (OSError, ValueError):
                previous = None
        try:
            assert process.stdin is not None
            for number, beat in enumerate(beats):
                beat.setdefault("_index", number)
                seconds = max(float(beat.get("seconds") or MIN_BEAT_SECONDS), 1.0)
                beat["seconds"] = seconds
                start = frames / FPS
                events += [
                    {"t": round(start + e["t"], 3), "sfx": e["sfx"], "beat": str(beat.get("kind")),
                     **({"flight": True} if e.get("flight") else {})}
                    for e in beat_events(beat)
                ]
                frame: Image.Image | None = None
                for index in range(int(round(seconds * FPS))):
                    if cancel_event is not None and cancel_event.is_set():
                        raise RuntimeError("Render cancelled.")
                    frame = render_frame(
                        scene, beat, index / FPS, seconds, previous=previous, index=frames,
                        look=look,
                    )  # fmt: skip
                    process.stdin.write(frame.tobytes())
                    frames += 1
                previous = frame
                for key, value in scene.cache.items():
                    if key[0] == "clip" and value is not None:
                        value.close()
                scene.cache = {k: v for k, v in scene.cache.items() if k[0] == "photo"}
            process.stdin.close()
            stderr = process.stderr.read() if process.stderr else b""
            if process.wait(timeout=300) != 0:
                raise RuntimeError(f"ffmpeg failed: {stderr.decode(errors='replace')[:300]}")
        finally:
            if process.poll() is None:
                process.kill()
        return {
            "format": "mp4",
            "style": "origins",
            "width": WIDTH,
            "height": HEIGHT,
            "frame_rate": FPS,
            "frame_count": frames,
            "duration_seconds": round(frames / FPS, 3),
            "beats": [str(b.get("kind")) for b in beats],
            "events": events,
            "music_mood": str(spec.get("music_mood") or ""),
            "look": look.profile if look else "house",
        }


# --------------------------------------------------------------------------- planning


def _apply_look(beat: dict[str, Any], number: int, look: Look) -> None:
    """Re-express one planned beat in the profile's vocabulary.

    Distant places become a turning 3D globe, years a split-flap date card, a
    labelled picture gets a callout, and the transition follows the profile's mix.
    """
    kind = beat["kind"]
    if kind == "map":
        places = beat.get("places") or []
        lons = [float(p["lon"]) for p in places]
        if len(places) >= 2 and max(lons) - min(lons) > 25:
            beat["kind"] = "globe"
    elif kind == "year" and str(beat.get("value") or "").isdigit():
        value = str(beat["value"])
        beat["kind"] = "dateflip"
        beat.setdefault("from", str(int(value) - 1) if len(value) == 4 else "")
    elif kind in {"photo", "parallax"} and look.callouts:
        label = next((str(x) for x in beat.get("labels") or [] if x), "")
        if label:
            beat["callout"] = " ".join(label.split()[:4])
    if beat["kind"] == "chapter":
        beat["transition"] = "cut" if look.transitions.get("zoom", 0) < 0.15 else "zoom"
    else:
        beat["transition"] = look.pick_transition(number, beat["transition"])


_QUOTE = re.compile(r"[\u201c\"]([^\u201d\"]{24,260})[\u201d\"]")
_YEAR = re.compile(r"\b(1[5-9]\d{2}|20\d{2})\b")
_DATE = re.compile(
    r"\b(?:(?:\d{1,2}(?:st|nd|rd|th)?\s+)?(?:January|February|March|April|May|June|July|August|September|October|November|"
    r"December)\s+(?:\d{1,2}(?:st|nd|rd|th)?,?\s+)?)?(1[5-9]\d{2}|20\d{2})\b"
)
_FIGURE = re.compile(
    r"(?:[$\u00a3\u20ac]\s?\d[\d,.]*(?:\s?(?:million|billion|trillion))?"
    r"|\b\d[\d,.]*\s?(?:million|billion|trillion|percent|%))",
    re.IGNORECASE,
)
_NAME = re.compile(r"\b([A-Z][a-z]+(?:\s[A-Z][a-z]+){1,2})\b")
_STOP_NAMES = {
    "The", "In", "On", "At", "But", "And", "It", "He", "She", "They", "This", "That", "By",
    "January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December", "Then", "When", "After", "Before", "So", "Yet",
}  # fmt: skip
_TENSION = re.compile(
    r"\b(but|until|except|vanish\w*|disappear\w*|collapse\w*|fraud|missing|dead|died|arrest\w*|"
    r"secret\w*|never|nobody|no one|gone|lost|stolen|crash\w*|bankrupt\w*)\b",
    re.IGNORECASE,
)


_PEOPLE = re.compile(
    r"\b(people|persons?|men|women|children|families|workers|crowds?|population|citizens|"
    r"patients|victims|soldiers|prisoners|users|customers|residents|survivors|voters|"
    r"villagers|inhabitants|employees|adults|teenagers|Americans|Britons|everyone)\b",
    re.IGNORECASE,
)
# Drawn land and drawn crowds only where the sentence is set there: "on the island",
# "across the desert". "A mountain of debt" and "thrilled fans" are neither.
_LAND = re.compile(
    r"\b(?:in|into|on|onto|at|across|through|over|above|beneath|under|along|around|near|"
    r"beyond|between|down|up|off|towards?)\s+(?:[\w'\u2019-]+\s+){0,2}?"
    r"(?:islands?|volcano|crater|mountains?|valley|coast(?:line)?|ocean|sea|desert|jungle|"
    r"forest|glacier|ridge|caldera|plains|cliffs?|shore)\b(?!\s+of\s+(?-i:[a-z]))",
    re.IGNORECASE,
)
_CROWD = re.compile(
    r"\b(?:crowds?|protest(?:er)?s|thousands of (?:people|workers|men|women|soldiers|fans))\s+"
    r"(?:\w+\s+)?(?:gather|fill|pour|march|pack|lined|lining|storm|surround|flood)\w*",
    re.IGNORECASE,
)


def _scenery() -> Any:
    from app.visual import scenery

    return scenery


_STOPWORDS = {
    "the",
    "a",
    "an",
    "for",
    "of",
    "to",
    "at",
    "by",
    "in",
    "on",
    "and",
    "while",
    "than",
    "was",
    "were",
    "is",
    "are",
    "just",
    "only",
    "about",
    "around",
    "over",
    "under",
    "nearly",
}


def _figure_label(sentence: str, figure: str) -> str:
    """The two words that say what a figure is: 'cream sells' $420, 'formula costs' $12."""
    before = sentence.split(figure, 1)[0]
    words = [w for w in re.findall(r"[A-Za-z]+", before) if w.lower() not in _STOPWORDS]
    return " ".join(words[-2:]) or "total"


_ABBREVIATION = re.compile(r"\b(Mr|Mrs|Ms|Dr|St|Gen|Col|Lt|Sgt|Prof|Jr|Sr|vs|No|Mt|Ft)\.$")


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for piece in re.split(r"(?<=[.!?][\"\u201d])\s+|(?<=[.!?])\s+", text.strip()):
        piece = piece.strip()
        if not piece:
            continue
        # "the St." is not the end of a sentence; "Francis Dam stood…" is not a new one.
        if out and _ABBREVIATION.search(out[-1]):
            out[-1] = f"{out[-1]} {piece}"
        else:
            out.append(piece)
    return out


_GRIEF = re.compile(
    r"\b(died|dies|death|dead|funeral|grief|griev\w*|mourn\w*|buried|burial|killed|"
    r"massacre\w*|executed|tragedy|coffin|grave)\b",
    re.IGNORECASE,
)
_TRIUMPH = re.compile(
    r"\b(victory|independen\w*|freedom|free|celebrat\w*|triumph\w*|summit|won|"
    r"champion\w*|cheer\w*|proud\w*|hero\w*|liberat\w*|hoist\w*|raised)\b",
    re.IGNORECASE,
)
_LONG_QUOTE = re.compile(r"[\u201c\"]([^\u201d\"]{70,})[\u201d\"]")


def music_mood(narration: str, *, opens_chapter: bool = False) -> str:
    """What a scene asks of the music, including nothing at all.

    A scene about loss, or one that hands the floor to a long quotation, plays with no
    bed (``"none"``): silence under the voice is a choice, not a gap. Otherwise tension
    under a turn, warmth under a win, a pulse under facts, and air for the rest.
    """
    grief = len(_GRIEF.findall(narration))
    if grief >= 2 or _LONG_QUOTE.search(narration):
        return "none"
    if grief:
        return "solemn"
    hits = len(_TENSION.findall(narration))
    if hits >= 2:
        return "tension"
    if len(_TRIUMPH.findall(narration)) >= 2:
        return "warm"
    if _FIGURE.search(narration) or len(_DATE.findall(narration)) >= 2:
        return "pulse"
    return "reveal" if opens_chapter else "ambient"


def _keyword(sentence: str) -> str:
    figure = _FIGURE.search(sentence)
    if figure:
        return figure.group(0).split()[0].strip(".,")
    words = [w.strip(".,;:!?\u201c\u201d\"'") for w in sentence.split()]
    tense = next((w for w in words if _TENSION.fullmatch(w)), "")
    return tense or (max(words, key=len) if words else "")


def _date_label(sentence: str, match: re.Match[str]) -> str:
    """What happened on the date, as a whole phrase: "Four explosions tore the island apart".

    A date inside an opening clause ("On the morning of 27 August 1883, ...") takes the
    clause with it, and a long remainder is shortened with an ellipsis, never cut mid-phrase.
    """
    head, tail = sentence[: match.start()], sentence[match.end() :]
    if "," not in head and "," in tail[:40]:
        rest = tail.split(",", 1)[1]
    else:
        head = re.sub(r"\s+(?:in|on|by|of|since|during|from|until)\s*$", "", head, flags=re.I)
        rest = f"{head} {tail}"
    rest = re.sub(r"^(?:On|In|By|During|Since)\s+", "", rest.strip(" ,.")).strip(" ,.")
    rest = re.sub(r"\s+,", ",", rest)
    rest = rest[:1].upper() + rest[1:]
    words = rest.split()
    return " ".join(words) if len(words) <= 12 else " ".join(words[:9]).rstrip(",;") + "\u2026"


def plan_beats(
    *,
    narration: str,
    title: str,
    chapter_title: str = "",
    chapter_number: int | None = None,
    opens_chapter: bool = False,
    images: list[str] | None = None,
    image_labels: list[str] | None = None,
    seconds: float = 12.0,
    sources: list[dict[str, Any]] | None = None,
    look: Look | None = None,
    brief: Any = None,
    clips: list[dict[str, Any]] | None = None,
    chapter_cards: bool = False,
    shown: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Cut a scene into three-to-five second beats that follow the narration in order.

    The film is pictures first. A picture or clip is shown once and fills the frame; a
    sentence with nothing of its own to show stays on the picture before it instead of
    being typed onto a black screen. ``shown`` is the video's memory across scenes
    (dates, names and graphics already used), so the same card never comes round again.
    Chapter titles organise the script and are not shown unless ``chapter_cards`` is set.

    Each sentence gets the visual that proves it: a quote becomes a marked document, a
    dated fact a source card, a sum of money a counter, named places a map with a route,
    and a picture is used wherever one exists. ``sources`` are the real records behind
    the scene (title, publisher, date, verified quote) and are shown as they are; no
    headline or wording is ever invented for the screen.
    """
    look = look or _HOUSE
    if isinstance(brief, dict):
        from app.visual.direction import CreativeBrief

        brief = CreativeBrief.from_dict(brief)
    signature_count: dict[str, int] = {}
    shown = shown if shown is not None else {}

    def wants(kind: str) -> bool:
        # A signature graphic at most once a scene and three times a video.
        return bool(
            brief
            and brief.wants(kind)
            and signature_count.get(kind, 0) < 1
            and shown.get(f"kind:{kind}", 0) < 3
        )

    def first_time(key: str) -> bool:
        if shown.get(key):
            return False
        shown[key] = 1
        return True

    min_beat, max_beat = (
        (MIN_BEAT_SECONDS, MAX_BEAT_SECONDS) if look.is_house else (look.min_beat, look.max_beat)
    )
    images = list(images or [])
    labels = list(image_labels or [])
    records = [s for s in (sources or []) if isinstance(s, dict) and s.get("title")]
    sentences = _sentences(narration)
    # Archive film goes on the sentence it was matched to (``sentence`` index).
    film: dict[int, dict[str, Any]] = {}
    for clip in clips or []:
        if not isinstance(clip, dict) or not clip.get("url"):
            continue
        at = int(clip.get("sentence") or 0)
        at = min(max(at, 0), max(len(sentences) - 1, 0))
        while at in film and at + 1 < len(sentences):
            at += 1
        film.setdefault(at, clip)
    budget = min(max(float(seconds), min_beat), MAX_SCENE_SECONDS)
    beats: list[dict[str, Any]] = []
    if chapter_cards and opens_chapter and chapter_title:
        beats.append(
            {"kind": "chapter", "number": chapter_number or 1, "text": chapter_title, "_w": 9}
        )
    dated: list[dict[str, str]] = []
    names_seen: list[str] = []
    total_words = max(sum(len(x.split()) for x in sentences), 1)
    hold_words = total_words * MAX_HOLD_SECONDS / budget
    held = {
        "still", "parallax", "photo", "footage", "map", "terrain", "crowd", "annotated",
        "atmosphere", "redacted", "network",
    }  # fmt: skip
    from app.sections.subject import clean_names
    from app.visual import cinema

    def often(kind: str, scene_limit: int = 1, film_limit: int = 4) -> bool:
        return (
            signature_count.get(kind, 0) < scene_limit
            and shown.get(f"kind:{kind}", 0) < film_limit
        )

    def count(kind: str) -> None:
        signature_count[kind] = signature_count.get(kind, 0) + 1
        shown[f"kind:{kind}"] = shown.get(f"kind:{kind}", 0) + 1

    def no_picture(sentence: str, names: list[str]) -> dict[str, Any] | None:
        """What to show when nothing real exists: a struck-out page for a sentence about
        a record, else the line itself, once a scene. ``None`` keeps the shot before it on
        screen. Never a drawn room or corridor: the story did not mention one."""
        recent = [b["kind"] for b in beats[-3:]]
        record = cinema.redacted_from(sentence, _keyword(sentence))
        if record and "redacted" not in recent and often("redacted", 1, 6):
            count("redacted")
            record["seed"] = shown.get("kind:redacted", 0)
            return record
        if not beats or (
            not {"statement", "name"} & set(recent) and signature_count.get("text", 0) < 1
        ):
            signature_count["text"] = signature_count.get("text", 0) + 1
            if names and first_time(f"name:{names[0]}"):
                return {"kind": "name", "text": names[0], "label": title[:60]}
            return {"kind": "statement", "text": sentence, "highlight": _keyword(sentence)}
        return None

    used_images = 0
    mapped: set[str] = set()
    documents = 0
    for position, sentence in enumerate(sentences):
        words = max(len(sentence.split()), 1)
        quote = _QUOTE.search(sentence)
        date = _DATE.search(sentence)
        figure = _FIGURE.search(sentence)
        places = [p for p in find_places(sentence) if p["name"] not in mapped]
        names = [n for n in _NAME.findall(sentence) if n.split()[0] not in _STOP_NAMES]
        names_seen += [n for n in names if n not in names_seen]
        if date:
            dated.append({"date": date.group(0), "label": _date_label(sentence, date)})
        beat: dict[str, Any]
        if position in film and (not quote or film[position].get("own_look")):
            clip = film[position]
            beat = {
                "kind": "footage",
                # A graphic we rendered ourselves is shown as made, never regraded.
                "own_look": bool(clip.get("own_look")),
                "url": str(clip["url"]),
                "start": float(clip.get("start") or 0),
                "label": str(clip.get("label") or "")[:64],
                "credit": str(clip.get("credit") or "")[:90],
                "source": {
                    k: clip.get(k)
                    for k in ("provider", "external_id", "source_url", "license_name",
                              "rights_status", "title", "reason")
                },
            }  # fmt: skip
        elif quote:
            text = quote.group(1)
            tail = " ".join(text.split()[-3:]).rstrip(".,!?")
            record = next(
                (r for r in records if text[:40].lower() in str(r.get("quote") or "").lower()),
                None,
            )
            if documents % 2 == 0:
                beat = {
                    "kind": "document",
                    "text": text,
                    "before": sentences[position - 1] if position else "",
                    "after": sentences[position + 1] if position + 1 < len(sentences) else "",
                    "source": (record or {}).get("publisher") or "On the record",
                    "title": (record or {}).get("title") or "",
                    "date": (record or {}).get("date") or (date.group(0) if date else ""),
                    "mark": "sweep" if documents % 4 == 0 else "box",
                    "highlight": tail,
                }
            else:
                beat = {"kind": "quote", "text": text, "highlight": tail, "label": "On the record"}
            documents += 1
        elif (found_versions := cinema.versions_from(sentence)) and often("versions", 1, 4):
            beat = found_versions
            count("versions")
        elif (
            len(linked := cinema.linked_names(sentence, clean_names(sentence))) >= 2
            and not images  # pictures of the people beat boxes with their names in
            and often("network", 1, 4)
            and first_time("network:" + "|".join(sorted(linked)))
        ):
            beat = cinema.network_from(sentence, linked, []) or {}
            beat["particles"] = True
            count("network")
        elif (
            (span := cinema.countdown_from(sentence))
            and not date
            and often("countdown", 1, 4)
            and first_time(f"span:{span['value']}{span['unit']}")
        ):
            beat = span
            beat["particles"] = True
            count("countdown")
        elif len(places) >= 2 or (places and len(mapped) >= 1 and not figure):
            route = places[:4]
            mapped.update(p["name"] for p in route)
            beat = {
                "kind": "map",
                "places": route,
                "label": " \u2192 ".join(p["name"] for p in route),
            }
        elif (
            wants("crowd")
            and _PEOPLE.search(sentence)
            and (_scenery().crowd_ratio(sentence) or (not figure and _CROWD.search(sentence)))
        ):
            ratio = _scenery().crowd_ratio(sentence)
            beat = {
                "kind": "crowd",
                "ratio": list(ratio) if ratio else None,
                "value": figure.group(0).strip() if figure else "",
                "label": " ".join(sentence.split()[:7]).strip(" ,."),
            }
            signature_count["crowd"] = signature_count.get("crowd", 0) + 1
            shown["kind:crowd"] = shown.get("kind:crowd", 0) + 1
        elif wants("terrain") and _LAND.search(sentence) and not figure:
            beat = {
                "kind": "terrain",
                "shape": _scenery().terrain_shape(sentence),
                "seed": (brief.seed if brief else 0) + position,
                "label": (places[0]["name"] if places else (names or [title])[0]).upper()[:40],
            }
            if places:
                mapped.update(p["name"] for p in places[:1])
            signature_count["terrain"] = signature_count.get("terrain", 0) + 1
            shown["kind:terrain"] = shown.get("kind:terrain", 0) + 1
        elif wants("blocks") and len(_FIGURE.findall(sentence)) >= 2 and not date:
            # Columns compare amounts; a single figure is shown as the figure.
            found = [m.group(0).strip() for m in _FIGURE.finditer(sentence)][:4]
            after = sentence.split(figure.group(0), 1)[-1].strip(" ,.")
            items = [{"value": f, "label": _figure_label(sentence, f)} for f in found]
            beat = {
                "kind": "blocks",
                "items": items,
                "caption": " ".join(after.split()[:8]) if len(found) == 1 else "",
            }
            signature_count["blocks"] = signature_count.get("blocks", 0) + 1
            shown["kind:blocks"] = shown.get("kind:blocks", 0) + 1
        elif figure and date and len(sentence) <= 130:
            beat = {
                "kind": "evidence",
                "kicker": "Dated record",
                "date": date.group(0),
                "headline": sentence,
                "highlight": figure.group(0).strip(),
            }
        elif figure:
            after = sentence.split(figure.group(0), 1)[-1].strip(" ,.")
            label = after if len(after.split()) >= 2 else sentence.replace(figure.group(0), "")
            beat = {
                "kind": "number",
                "value": figure.group(0).strip(),
                "label": " ".join(label.strip(" ,.").split()[:8]),
            }
        elif places and not (images and used_images == 0):
            # A real picture chosen for this sentence is shown before any map of it.
            mapped.update(p["name"] for p in places[:1])
            beat = {"kind": "map", "places": places[:1], "label": places[0]["name"]}
        elif (
            date
            and len(dated) >= 3
            and not any(b["kind"] == "timeline" for b in beats)
            and first_time("timeline:" + "|".join(d["date"] for d in dated[-5:]))
        ):
            beat = {"kind": "timeline", "events": dated[-5:]}
        elif (
            date
            and not (images and used_images == 0)
            and first_time(f"year:{date.group(0)[-4:]}")
        ):
            year = _YEAR.search(date.group(0))
            beat = {
                "kind": "year",
                "value": year.group(1) if year else date.group(0)[-4:],
                "label": dated[-1]["label"],
            }
        elif used_images < len(images):
            # Every picture is shown once, full frame. Every third one is a framed
            # print in the video's own treatment, so the pictures do not all sit alike.
            at = used_images
            label = labels[at] if at < len(labels) else ""
            treatment = brief.treatment(used_images) if brief else "parallax"
            if at % 3 == 2 and treatment == "photo" and len(images) - at >= 2:
                picked = images[at : at + 2]
                beat = {
                    "kind": "photo",
                    "images": picked,
                    "labels": [labels[at + k] if at + k < len(labels) else "" for k in range(2)],
                }
                used_images += 1
            elif at % 3 == 1 and cinema.notes_from_label(label) and often("annotated", 1, 8):
                # A real picture with labels read from its own record, on leader lines.
                beat = {
                    "kind": "annotated",
                    "images": [images[at]],
                    "labels": [label],
                    "notes": cinema.notes_from_label(label),
                }
                count("annotated")
            elif at % 3 == 2:
                beat = {"kind": "parallax", "images": [images[at]], "labels": [label]}
                if treatment == "callout" and label:
                    beat["callout"] = " ".join(label.split()[:4])
            else:
                beat = {"kind": "still", "images": [images[at]], "labels": [label]}
            used_images += 1
        elif beats and beats[-1]["kind"] in held and beats[-1]["_w"] + words <= hold_words:
            # Nothing new to show: the narration carries on over the picture already up.
            beats[-1]["_w"] += words
            beats[-1]["_s"] = f"{beats[-1].get('_s', '')} {sentence}".strip()
            continue
        else:
            drawn = no_picture(sentence, names)
            if drawn is None:
                beats[-1]["_w"] += words
                beats[-1]["_s"] = f"{beats[-1].get('_s', '')} {sentence}".strip()
                continue
            beat = drawn
        beat["_w"] = words
        beat["_s"] = sentence
        beats.append(beat)
    # A real source headline behind the scene is shown once, as its own card.
    if records and not any(b["kind"] == "evidence" for b in beats):
        record = records[0]
        beats.insert(
            min(len(beats), 2),
            {
                "kind": "evidence",
                "kicker": str(record.get("publisher") or "Source"),
                "date": str(record.get("date") or ""),
                "headline": str(record["title"])[:180],
                "footer": "Source on file",
                "_w": 10,
            },
        )
    # Pictures that no sentence claimed still get shown: two or three as dealt prints.
    # Pictures no sentence claimed take the place of text-only beats, in order.
    for index, beat in enumerate(beats):
        if used_images >= len(images):
            break
        if beat["kind"] in {"statement", "name", "atmosphere"}:
            beats[index] = {
                "kind": "still",
                "images": [images[used_images]],
                "labels": [labels[used_images] if used_images < len(labels) else ""],
                "_w": beat["_w"],
                "_s": beat.get("_s", ""),
            }
            used_images += 1
    if not beats:
        beats.append({"kind": "statement", "text": title or chapter_title or "\u2026", "_w": 10})
    # Too many beats for the time: fold the lightest ones into their neighbours.
    limit = max(1, int(budget // min_beat))
    while len(beats) > limit:
        candidates = [i for i, b in enumerate(beats) if b["kind"] in {"statement", "name", "year"}]
        drop = min(candidates or range(1, len(beats)), key=lambda i: beats[i]["_w"])
        weight = beats.pop(drop)["_w"]
        beats[min(drop, len(beats) - 1)]["_w"] += weight
    # Too few for the time: a beat that would sit for longer than five seconds is split,
    # so something new arrives on screen every three to five seconds.
    total_weight = sum(b["_w"] for b in beats)
    used_names = {str(b.get("text")) for b in beats if b["kind"] == "name"}
    index = 0
    while index < len(beats) and len(beats) < 40:
        beat = beats[index]
        share = budget * beat["_w"] / total_weight
        if share > max_beat and beat["kind"] not in {"chapter"}:
            half = beat["_w"] / 2
            beat["_w"] = half
            if used_images < len(images):
                at = used_images
                used_images += 1
                extra: dict[str, Any] = {
                    "kind": "still",
                    "images": [images[at]],
                    "labels": [labels[at] if at < len(labels) else ""],
                }
            elif beat["kind"] in held or share <= MAX_HOLD_SECONDS:
                # A picture, clip or moving graphic holds under the narration; it is
                # never broken up by the same sentence typed onto a black screen.
                beat["_w"] = half * 2
                index += 1
                continue
            else:
                # No picture to cut to: say the next thing a new way. A document is
                # followed by its quote typed out, a figure or date by the sentence it
                # came from, and a plain line by the person it is about.
                spoken = str(beat.get("_s") or "")
                person = next((n for n in names_seen if n not in used_names), "")
                if beat["kind"] == "document":
                    extra = {
                        "kind": "quote",
                        "text": beat["text"],
                        "highlight": beat.get("highlight") or "",
                        "label": beat.get("source") or "On the record",
                    }
                elif (
                    beat["kind"] not in {"statement", "name", "quote"}
                    and spoken
                    and signature_count.get("text", 0) < 1
                ):
                    signature_count["text"] = signature_count.get("text", 0) + 1
                    extra = {
                        "kind": "statement", "text": spoken, "highlight": _keyword(spoken),
                    }  # fmt: skip
                elif person and signature_count.get("text", 0) < 1:
                    used_names.add(person)
                    signature_count["text"] = signature_count.get("text", 0) + 1
                    extra = {"kind": "name", "text": person, "label": title[:60]}
                else:
                    beat["_w"] = half * 2
                    index += 1
                    continue
            extra["_w"] = half
            beats.insert(index + 1, extra)
            continue
        index += 1
    total_weight = sum(b["_w"] for b in beats)
    floor = min(min_beat, budget / len(beats))
    spare = budget - floor * len(beats)
    cycle = ("whip_left", "cut", "zoom", "cut", "whip_right", "leak")
    for number, beat in enumerate(beats):
        beat["seconds"] = round(floor + spare * beat.pop("_w") / total_weight, 2)
        beat.pop("_s", None)
        kind = beat["kind"]
        if kind == "chapter":
            beat["transition"] = "zoom"
        elif kind in {"document", "evidence"}:
            beat["transition"] = "whip_left" if number % 2 else "whip_right"
        elif kind == "map":
            beat["transition"] = "zoom"
        elif kind == "still":
            # Picture to picture is a dissolve or a straight cut, the way an editor
            # joins stills; whips are kept for a change of subject.
            beat["transition"] = "dissolve" if number % 3 else "cut"
        elif kind in {"photo", "parallax"}:
            beat["transition"] = "leak" if number % 2 else "whip_left"
        elif kind == "number":
            beat["transition"] = "cut"
        elif kind in {"atmosphere", "annotated"}:
            beat["transition"] = "dissolve"
        elif kind == "redacted":
            beat["transition"] = "push_up"
        elif kind in {"network", "versions"}:
            beat["transition"] = "wipe"
        elif kind == "countdown":
            beat["transition"] = "cut"
        else:
            beat["transition"] = cycle[number % len(cycle)]
        if not look.is_house:
            _apply_look(beat, number, look)
    beats[-1]["seconds"] = round(budget - sum(b["seconds"] for b in beats[:-1]), 2)
    return beats
