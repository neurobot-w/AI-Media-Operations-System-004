"""People, places and objects drawn in 2D and 3D for the Origins renderer.

* ``crowd``: 2D people as silhouettes in perspective rows. They arrive row by row,
  and one of them is picked out in the video's accent colour, with an optional
  count ("1 in 4") or label beside them.
* ``terrain``: a 3D wireframe landscape the camera flies over: an island, a
  ridge, a crater or open plain, with a pin dropped on the place being described.
* ``blocks``: 3D isometric bars that grow out of a floor to compare figures, or
  one tower for a single figure.

Each is drawn with numpy and Pillow from the beat's own words and numbers, so every
video gets its own picture without footage or artwork from any reference.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from app.visual import origins as o

# ------------------------------------------------------------------------- crowd


def _person(
    draw: ImageDraw.ImageDraw, x: float, foot: float, h: float, fill: Any, pose: int
) -> None:
    """A standing figure, ``h`` pixels tall, feet at (x, foot)."""
    head = h * 0.13
    body_w = h * 0.24
    shoulder = foot - h * 0.80
    hip = foot - h * 0.42
    draw.ellipse(
        (x - head / 2, shoulder - head * 1.1, x + head / 2, shoulder - head * 0.1), fill=fill
    )
    draw.rounded_rectangle(
        (x - body_w / 2, shoulder, x + body_w / 2, hip + h * 0.04), radius=body_w * 0.3, fill=fill
    )
    leg = body_w * 0.4
    spread = h * (0.02 + 0.03 * (pose % 3))
    draw.polygon(
        [
            (x - body_w / 2, hip),
            (x - 1, hip),
            (x - leg + spread * 0.2, foot),
            (x - body_w / 2 - spread, foot),
        ],
        fill=fill,
    )
    draw.polygon(
        [
            (x + 1, hip),
            (x + body_w / 2, hip),
            (x + body_w / 2 + spread, foot),
            (x + leg - spread * 0.2, foot),
        ],
        fill=fill,
    )
    arm = body_w * 0.22
    swing = h * 0.04 * ((pose % 2) * 2 - 1)
    for side in (-1, 1):
        sx = x + side * (body_w / 2 + arm * 0.5)
        draw.line((sx, shoulder + arm, sx + side * swing, hip), fill=fill, width=max(int(arm), 1))


def crowd_ratio(text: str) -> tuple[int, int] | None:
    """ "1 in 4", "one in ten", "25%" -> (picked, of)."""
    words = {
        "one": 1,
        "two": 2,
        "three": 3,
        "four": 4,
        "five": 5,
        "six": 6,
        "ten": 10,
        "twenty": 20,
    }
    m = re.search(
        r"\b(\d+|one|two|three|four|five|six)\s+(?:in|out of)\s+(\d+|four|five|six|ten|twenty)\b",
        text,
        re.I,
    )
    if m:
        a = words.get(m.group(1).lower()) or int(m.group(1))
        b = words.get(m.group(2).lower()) or int(m.group(2))
        if 0 < a < b <= 40:
            return a, b
    m = re.search(r"\b(\d{1,2})\s?(?:%|per ?cent)", text, re.I)
    if m and 0 < int(m.group(1)) < 100:
        share = int(m.group(1))
        return max(round(share / 5), 1), 20
    return None


def draw_crowd(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    accent = o.accent()
    draw = ImageDraw.Draw(frame)
    w, h = frame.size
    picked, of = beat.get("ratio") or (1, 0)
    rows = 4
    per_row = 9
    total = rows * per_row
    marked: set[int] = set()
    if of:
        # The marked share, spread over the crowd so it reads as a proportion.
        want = max(1, round(total * picked / of))
        step = total / want
        marked = {int(i * step + step / 2) % total for i in range(want)}
    else:
        marked = {total - per_row // 2 - 1}
    horizon = h * 0.30
    floor = h * 0.94
    pen = o._Pen(frame)
    for gy in range(14):
        y = horizon + (floor - horizon) * (gy / 13) ** 1.8
        draw.line((0, y, w, y), fill=o._mix(o.FAINT, 0.6), width=1)
    figure = 0
    for row in range(rows):  # back row first
        depth = row / (rows - 1)
        foot = horizon + (floor - horizon) * (0.28 + 0.72 * depth) ** 1.3
        size = h * (0.16 + 0.30 * depth)
        spread = w * (0.55 + 0.45 * depth)
        shade = 0.35 + 0.55 * depth
        appear = o._ease(o._clamp((t - 0.15 - row * 0.28) / 0.45))
        for col in range(per_row):
            x = (
                w / 2
                + (col - (per_row - 1) / 2) * spread / per_row
                + (row % 2) * spread / per_row / 2
            )
            lift = (1 - appear) * size * 0.25
            is_marked = figure in marked
            on = is_marked and t > 1.4
            colour = accent if on else tuple(int(c * shade * appear) for c in (196, 198, 202))
            if appear > 0.02:
                _person(draw, x, foot + lift, size, colour, col + row)
            figure += 1
    label = str(beat.get("label") or "")
    value = str(beat.get("value") or "")
    top = 64
    if value:
        pen.text(
            (90, top),
            value,
            font=o._font(o._SANS_BOLD, 64),
            fill=o._mix(accent, (t - 1.2) / 0.4),
            anchor="la",
        )
        top += 80
    if label:
        font = o._font(o._MONO_BOLD, 18)
        shown, _ = o._typed(o._spaced(label)[:56], t - 1.0, cps=30)
        pen.text((92, top), shown, font=font, fill=o.WHITE)


# ----------------------------------------------------------------------- terrain


@lru_cache(maxsize=8)
def _heightfield(shape: str, seed: int, size: int = 64) -> np.ndarray:
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:size, 0:size] / (size - 1) * 2 - 1
    field = np.zeros((size, size))
    for octave in range(5):
        freq = 1.5 * 2**octave
        phase = rng.uniform(0, 6.28, 4)
        field += (
            np.sin(x * freq + phase[0]) * np.cos(y * freq * 1.3 + phase[1])
            + np.sin((x + y) * freq * 0.7 + phase[2])
        ) / (2**octave * 2)
    r = np.hypot(x, y)
    if shape == "island":
        field = field * 0.25 + np.clip(1 - r * 1.4, 0, 1) ** 1.5 * 1.2
    elif shape == "crater":
        field = field * 0.2 + np.exp(-((r - 0.45) ** 2) / 0.02) * 1.3 - np.exp(-(r**2) / 0.03) * 0.4
    elif shape == "ridge":
        field = field * 0.35 + np.exp(-(x**2) / 0.08) * 1.1
    else:
        field = field * 0.3
    return field


def terrain_shape(text: str) -> str:
    lowered = text.lower()
    if any(k in lowered for k in ("volcano", "crater", "erupt", "caldera")):
        return "crater"
    if any(k in lowered for k in ("island", "atoll", "coast", "sea", "ocean")):
        return "island"
    if any(k in lowered for k in ("mountain", "ridge", "valley", "range", "peak", "cliff")):
        return "ridge"
    return "plain"


def draw_terrain(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    accent = o.accent()
    shape = str(beat.get("shape") or "plain")
    seed = int(beat.get("seed") or 7)
    field = _heightfield(shape, seed)
    n = field.shape[0]
    w, h = frame.size
    draw = ImageDraw.Draw(frame)
    seconds = max(float(beat.get("seconds") or 4.0), 1.0)
    travel = 0.25 * t / seconds  # the camera flies slowly forward
    cam_h, horizon = 1.5, h * 0.42
    focal = w * 0.62
    # horizon glow
    for i in range(30):
        draw.line((0, horizon - i, w, horizon - i), fill=o._mix(o.WHITE, 0.05 * (1 - i / 30)))
    rows: list[list[tuple[float, float]]] = []
    for gz in range(n - 1, -1, -1):  # far to near
        z = 0.6 + (gz / (n - 1)) * 3.2 - travel
        if z <= 0.35:
            continue
        line = []
        for gx in range(n):
            xw = (gx / (n - 1) * 2 - 1) * 2.4
            yw = field[gz, gx] * 0.55
            if shape == "island" and yw < 0.02:
                yw = 0.0
            sx = w / 2 + focal * xw / z
            sy = horizon + focal * (cam_h - yw) / z * 0.55
            line.append((sx, sy))
        rows.append(line)
    count = len(rows)
    reveal = o._clamp(t / 0.9)
    for index, line in enumerate(rows):
        near = index / max(count - 1, 1)
        if near > reveal + 0.05:
            break
        colour = o._mix(o.WHITE, 0.10 + 0.55 * near)
        draw.line(line, fill=colour, width=1 if near < 0.6 else max(o._px(1.4), 1))
    for gx in range(0, n, 4):
        column = [rows[i][gx] for i in range(int(count * reveal))]
        if len(column) > 1:
            draw.line(column, fill=o._mix(o.WHITE, 0.12), width=1)
    label = str(beat.get("label") or "")
    if rows and t > 1.0:
        peak = np.unravel_index(int(np.argmax(field)), field.shape)
        idx = min(max(count - 1 - int(peak[0]), 0), count - 1)
        px, py = rows[idx][int(peak[1])] if idx < count else (w / 2, h / 2)
        drop = o._ease(o._clamp((t - 1.0) / 0.5))
        top = py - o._px(110) * drop
        draw.line((px, py, px, top), fill=accent, width=max(o._px(2), 1))
        r = o._px(7)
        draw.ellipse((px - r, top - r, px + r, top + r), fill=accent)
        if label and drop > 0.9:
            pen = o._Pen(frame)
            font = o._font(o._MONO_BOLD, 16)
            shown, _ = o._typed(o._spaced(label)[:40], t - 1.5, cps=28)
            lx, ly = px / o.SCALE + 16, top / o.SCALE - 12
            if lx + pen.textlength(shown, font) > o.LOGICAL_W - 40:
                lx = px / o.SCALE - 16 - pen.textlength(shown, font)
            pen.text((lx, ly), shown, font=font, fill=o.WHITE)


# ------------------------------------------------------------------------ blocks


def _number(text: str) -> float:
    m = re.search(r"\d[\d,]*(?:\.\d+)?", text)
    if not m:
        return 0.0
    value = float(m.group(0).replace(",", ""))
    lowered = text.lower()
    for word, mult in (("trillion", 1e12), ("billion", 1e9), ("million", 1e6), ("thousand", 1e3)):
        if word in lowered:
            value *= mult
    return value


def _box(
    draw: ImageDraw.ImageDraw, x: float, y: float, size: float, height: float, colour: Any
) -> None:
    """An isometric box standing on (x, y), ``size`` wide and ``height`` tall, in pixels."""
    dx, dy = size * 0.5, size * 0.28
    base = [(x, y), (x + dx, y - dy), (x, y - 2 * dy), (x - dx, y - dy)]
    top = [(px, py - height) for px, py in base]
    r, g, b = colour
    draw.polygon(
        [base[3], base[0], top[0], top[3]], fill=(int(r * 0.55), int(g * 0.55), int(b * 0.55))
    )
    draw.polygon(
        [base[0], base[1], top[1], top[0]], fill=(int(r * 0.78), int(g * 0.78), int(b * 0.78))
    )
    draw.polygon(top, fill=colour)


def draw_blocks(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    accent = o.accent()
    draw = ImageDraw.Draw(frame)
    w, h = frame.size
    items = list(beat.get("items") or [])[:5]
    if not items:
        items = [{"label": str(beat.get("label") or ""), "value": str(beat.get("value") or "")}]
    values = [max(_number(str(i.get("value") or "")), 0.0) for i in items]
    top = max(values) or 1.0
    size = o._px(150 if len(items) == 1 else 120)
    gap = size * 2.0
    start = w / 2 - gap * (len(items) - 1) / 2
    floor = h * 0.80
    # floor grid in isometric
    for k in range(-8, 9):
        ox = w / 2 + k * size * 0.5
        draw.line(
            (ox - size * 4, floor + size * 1.1 + k * 0, ox + size * 4, floor - size * 1.1),
            fill=o._mix(o.FAINT, 0.7),
        )
    pen = o._Pen(frame)
    for index, (item, value) in enumerate(zip(items, values, strict=False)):
        grow = o._ease(o._clamp((t - 0.2 - index * 0.25) / 0.9))
        height = h * 0.48 * (value / top if top else 1) * grow + o._px(4)
        x = start + index * gap
        colour = accent if index == int(np.argmax(values)) else (176, 180, 186)
        _box(draw, x, floor, size, height, colour)
        tx, ty = x / o.SCALE, (floor - height - size * 0.62) / o.SCALE
        if grow > 0.6:
            pen.text(
                (tx, ty),
                str(item.get("value") or ""),
                font=o._font(o._SANS_BOLD, 30 if len(items) > 1 else 44),
                fill=o.WHITE,
                anchor="mb",
            )
        pen.text(
            (tx, floor / o.SCALE + 36),
            o._spaced(str(item.get("label") or ""))[:20],
            font=o._font(o._MONO, 13),
            fill=o._mix(o.DIM, grow),
            anchor="mt",
        )
    caption = str(beat.get("caption") or "")
    if caption and len(items) == 1:
        # Beside the single tower, never over its figure.
        font = o._font(o._SANS, 28)
        for row, line in enumerate(o._wrap(pen, caption, font, 330)[:3]):
            pen.text(
                (o.LOGICAL_W * 0.66, o.LOGICAL_H * 0.42 + row * 38),
                line,
                font=font,
                fill=o._mix(o.WHITE, (t - 0.5 - row * 0.15) / 0.5),
            )


DRAW = {"crowd": draw_crowd, "terrain": draw_terrain, "blocks": draw_blocks}
