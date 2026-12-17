"""Motion-graphics kinds added for profile-driven productions.

* ``globe``: an orthographic 3D globe built from the bundled land polygons. It
  turns to the place being talked about, drops a pin and draws great-circle
  routes between places.
* ``dateflip``: a split-flap date card that flips from the previous date to the
  new one, character by character.
* callouts: a leader line from a point in the picture to a typed label.

Everything is drawn with numpy and Pillow from data in the repository, so no
footage or artwork from any reference is used.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from app.visual import origins as o

# ------------------------------------------------------------------------- globe


@lru_cache(maxsize=1)
def _land() -> list[np.ndarray]:
    polys = []
    for polygon in o._world()["land"]:
        arr = np.radians(np.asarray(polygon, dtype=np.float64))
        if len(arr) >= 3:
            polys.append(arr)
    return polys


@lru_cache(maxsize=4)
def _shade(radius: int) -> Image.Image:
    """Limb darkening and a soft key light from the upper left: the 3D read."""
    size = radius * 2
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    nx, ny = (xx - radius) / radius, (yy - radius) / radius
    rr = nx * nx + ny * ny
    nz = np.sqrt(np.clip(1 - rr, 0, 1))
    light = np.clip(-0.45 * nx - 0.55 * ny + 0.7 * nz, 0, 1)
    value = (0.25 + 0.75 * light) * 255
    value[rr > 1] = 0
    return Image.fromarray(value.astype(np.uint8), "L")


def _project(
    lon: np.ndarray, lat: np.ndarray, lon0: float, lat0: float, radius: float, cx: float, cy: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    dl = lon - lon0
    cos_lat = np.cos(lat)
    x = cos_lat * np.sin(dl)
    y = math.cos(lat0) * np.sin(lat) - math.sin(lat0) * cos_lat * np.cos(dl)
    c = math.sin(lat0) * np.sin(lat) + math.cos(lat0) * cos_lat * np.cos(dl)
    hidden = c < 0
    norm = np.hypot(x, y)
    scale = np.where(hidden & (norm > 1e-9), 1.0 / np.maximum(norm, 1e-9), 1.0)
    return cx + x * scale * radius, cy - y * scale * radius, c


def _great_circle(a: dict[str, Any], b: dict[str, Any], steps: int = 64) -> np.ndarray:
    p1 = np.radians([float(a["lon"]), float(a["lat"])])
    p2 = np.radians([float(b["lon"]), float(b["lat"])])

    def vec(p: np.ndarray) -> np.ndarray:
        return np.array(
            [math.cos(p[1]) * math.cos(p[0]), math.cos(p[1]) * math.sin(p[0]), math.sin(p[1])]
        )

    v1, v2 = vec(p1), vec(p2)
    omega = math.acos(float(np.clip(np.dot(v1, v2), -1, 1)))
    if omega < 1e-6:
        return np.array([p1])
    out = []
    for u in np.linspace(0, 1, steps):
        v = (math.sin((1 - u) * omega) * v1 + math.sin(u * omega) * v2) / math.sin(omega)
        out.append([math.atan2(v[1], v[0]), math.asin(float(np.clip(v[2], -1, 1)))])
    return np.array(out)


def globe_view(beat: dict[str, Any], t: float) -> tuple[float, float, float]:
    """Camera on the globe at time ``t``: centre lon, lat (radians) and radius scale."""
    places = [p for p in beat.get("places") or [] if isinstance(p, dict)] or [
        {"lon": 0.0, "lat": 20.0}
    ]
    lons = [float(p["lon"]) for p in places]
    lats = [float(p["lat"]) for p in places]
    target_lon = math.radians(sum(lons) / len(lons))
    target_lat = math.radians(max(min(sum(lats) / len(lats), 55.0), -55.0))
    turn = o._ease_io(t / 2.4)
    lon0 = target_lon + math.radians(80.0) * (1 - turn)
    lat0 = math.radians(12.0) * (1 - turn) + target_lat * turn
    return lon0, lat0, 0.86 + 0.14 * o._ease_io(t / 3.0)


def draw_globe(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    width, height = frame.size
    radius = int(height * 0.40 * globe_view(beat, t)[2])
    lon0, lat0, _ = globe_view(beat, t)
    cx, cy = width * 0.5, height * 0.52
    # Ocean, land and graticule on a layer, then lit as a sphere.
    layer = Image.new("RGB", frame.size, (0, 0, 0))
    draw = ImageDraw.Draw(layer)
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=(46, 54, 66))
    for step_lon in range(-180, 180, 20):
        lat = np.radians(np.linspace(-80, 80, 40))
        xs, ys, c = _project(
            np.full_like(lat, math.radians(step_lon)), lat, lon0, lat0, radius, cx, cy
        )
        pts = [(float(x), float(y)) for x, y, v in zip(xs, ys, c, strict=False) if v > 0]
        if len(pts) > 1:
            draw.line(pts, fill=(64, 74, 88), width=1)
    for step_lat in range(-60, 61, 20):
        lon = np.radians(np.linspace(-180, 180, 90))
        xs, ys, c = _project(
            lon, np.full_like(lon, math.radians(step_lat)), lon0, lat0, radius, cx, cy
        )
        pts = [(float(x), float(y)) for x, y, v in zip(xs, ys, c, strict=False) if v > 0]
        if len(pts) > 1:
            draw.line(pts, fill=(64, 74, 88), width=1)
    for poly in _land():
        xs, ys, c = _project(poly[:, 0], poly[:, 1], lon0, lat0, radius, cx, cy)
        if not (c > 0).any():
            continue
        draw.polygon(
            list(zip(xs.tolist(), ys.tolist(), strict=False)),
            fill=(196, 200, 204),
            outline=(232, 234, 236),
        )
    shade = _shade(radius)
    lit = Image.new("RGB", frame.size, (0, 0, 0))
    mask = Image.new("L", frame.size, 0)
    mask.paste(shade, (int(cx - radius), int(cy - radius)))
    lit = Image.composite(layer, lit, mask)
    disk = Image.new("L", frame.size, 0)
    ImageDraw.Draw(disk).ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=255)
    halo = disk.filter(ImageFilter.GaussianBlur(radius * 0.06))
    frame.paste(Image.new("RGB", frame.size, (70, 82, 98)), (0, 0), halo.point(lambda v: v // 3))
    frame.paste(lit, (0, 0), disk)
    # Routes and pins once the globe has arrived.
    places = [p for p in beat.get("places") or [] if isinstance(p, dict)]
    draw = ImageDraw.Draw(frame)
    arrive = 2.2
    for index in range(len(places) - 1):
        progress = o._ease_io((t - arrive - index * 0.9) / 0.9)
        if progress <= 0:
            break
        path = _great_circle(places[index], places[index + 1])
        shown = path[: max(int(len(path) * progress), 2)]
        xs, ys, c = _project(shown[:, 0], shown[:, 1], lon0, lat0, radius, cx, cy)
        pts = [(float(x), float(y)) for x, y, v in zip(xs, ys, c, strict=False) if v > 0]
        if len(pts) > 1:
            draw.line(pts, fill=(250, 250, 246), width=max(o._px(3), 2), joint="curve")
    font = o._font(o._MONO_BOLD, o._px(15) / o.SCALE)
    for index, place in enumerate(places[:4]):
        at = arrive - 0.4 + index * 0.9
        appear = o._ease((t - at) / 0.4)
        if appear <= 0:
            continue
        xs, ys, c = _project(
            np.array([math.radians(float(place["lon"]))]),
            np.array([math.radians(float(place["lat"]))]),
            lon0,
            lat0,
            radius,
            cx,
            cy,
        )
        if c[0] <= 0:
            continue
        x, y = float(xs[0]), float(ys[0])
        pulse = (t - at) % 1.6 / 1.6
        ring = o._px(6 + 26 * pulse)
        draw.ellipse(
            (x - ring, y - ring, x + ring, y + ring),
            outline=(255, 255, 255),
            width=max(o._px(2), 1),
        )
        dot = o._px(6)
        draw.ellipse((x - dot, y - dot, x + dot, y + dot), fill=(255, 255, 255))
        callout(
            frame,
            (x / o.SCALE, y / o.SCALE),
            str(place.get("name") or "").upper(),
            t - at,
            font=font,
        )
    label = str(beat.get("label") or "")
    if label:
        pen = o._Pen(frame)
        pen.text(
            (60, o.LOGICAL_H - 92), o._spaced(label)[:70], font=o._font(o._MONO, 14), fill=o.WHITE
        )


# ---------------------------------------------------------------------- date flip


def _tile(char: str, size: tuple[int, int]) -> Image.Image:
    tile = Image.new("RGB", size, (24, 26, 30))
    draw = ImageDraw.Draw(tile)
    draw.rounded_rectangle(
        (0, 0, size[0] - 1, size[1] - 1), radius=max(size[0] // 14, 2), fill=(30, 33, 38)
    )
    font = o._font(o._SANS_BOLD, size[1] * 0.62 / o.SCALE)
    draw.text((size[0] / 2, size[1] / 2), char, font=font, fill=(240, 240, 236), anchor="mm")
    return tile


def draw_dateflip(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    new = str(beat.get("value") or "").upper()[:10]
    old = str(beat.get("from") or "").upper()[:10].rjust(len(new))[: len(new)]
    if not new:
        return
    tile_w = o._px(min(120, 1000 / max(len(new), 1)))
    tile_h = int(tile_w * 1.4)
    gap = o._px(10)
    total = len(new) * tile_w + (len(new) - 1) * gap
    x = (frame.width - total) // 2
    y = frame.height // 2 - tile_h // 2 - o._px(30)
    cache = scene.cache.setdefault(("flip", tile_w), {})

    def tile(ch: str) -> Image.Image:
        if ch not in cache:
            cache[ch] = _tile(ch, (tile_w, tile_h))
        return cache[ch]

    half = tile_h // 2
    for index, (before, after) in enumerate(zip(old, new, strict=False)):
        p = 1.0 if before == after else o._clamp((t - 0.25 - index * 0.08) / 0.36)
        a, b = tile(before), tile(after)
        top_static = b.crop((0, 0, tile_w, half))
        bottom_static = (
            a.crop((0, half, tile_w, tile_h)) if p < 1 else b.crop((0, half, tile_w, tile_h))
        )
        frame.paste(top_static if p > 0 else a.crop((0, 0, tile_w, half)), (x, y))
        frame.paste(bottom_static, (x, y + half))
        if 0 < p < 1:
            if p < 0.5:
                flap = a.crop((0, 0, tile_w, half))
                h = max(int(half * math.cos(math.pi * p)), 1)
                flap = flap.resize((tile_w, h)).point(lambda v, k=p: int(v * (1 - k * 0.8)))
                frame.paste(flap, (x, y + half - h))
            else:
                flap = b.crop((0, half, tile_w, tile_h))
                h = max(int(half * -math.cos(math.pi * p)), 1)
                flap = flap.resize((tile_w, h)).point(lambda v, k=p: int(v * (0.4 + 0.6 * k)))
                frame.paste(flap, (x, y + half))
        ImageDraw.Draw(frame).line(
            (x, y + half, x + tile_w, y + half), fill=(8, 9, 11), width=max(o._px(2), 1)
        )
        x += tile_w + gap
    label = str(beat.get("label") or "")
    if label:
        pen = o._Pen(frame)
        font = o._font(o._SANS, 30)
        lines = o._wrap(pen, label, font, 900)[:2]
        top = (y + tile_h) / o.SCALE + 46
        for row, line in enumerate(lines):
            pen.text(
                (o.LOGICAL_W / 2, top + row * 40),
                line,
                font=font,
                fill=o._mix(o.WHITE, (t - 0.9 - row * 0.2) / 0.5),
                anchor="mm",
            )


# ------------------------------------------------------------------------ callouts


def callout(
    frame: Image.Image,
    anchor: tuple[float, float],
    text: str,
    seconds: float,
    *,
    font: Any = None,
) -> None:
    """A leader line drawn out from ``anchor`` (logical units) to a typed mono label."""
    if seconds <= 0 or not text:
        return
    pen = o._Pen(frame)
    font = font or o._font(o._MONO_BOLD, 15)
    ax, ay = anchor
    right = ax < o.LOGICAL_W * 0.62
    elbow = (ax + (70 if right else -70), ay - 60)
    end = (elbow[0] + (90 if right else -90), elbow[1])
    grow = o._ease_io(seconds / 0.45)
    pen.ellipse((ax - 4, ay - 4, ax + 4, ay + 4), fill=o.WHITE)
    if grow < 0.5:
        u = grow / 0.5
        pen.line(
            [(ax, ay), (ax + (elbow[0] - ax) * u, ay + (elbow[1] - ay) * u)], fill=o.WHITE, width=2
        )
        return
    u = (grow - 0.5) / 0.5
    pen.line([(ax, ay), elbow, (elbow[0] + (end[0] - elbow[0]) * u, end[1])], fill=o.WHITE, width=2)
    shown, _ = o._typed(text[:32], seconds - 0.45, cps=28)
    if not shown:
        return
    width = pen.textlength(shown, font)
    left = end[0] + 8 if right else end[0] - 8 - width - 16
    pen.rectangle((left, end[1] - 14, left + width + 16, end[1] + 14), fill=(8, 9, 11))
    pen.text((left + 8, end[1] - 10), shown, font=font, fill=o.WHITE)


def to_light_ground(frame: Image.Image) -> Image.Image:
    """Paper-white version of a dark graphic: luminance inverted, hue kept."""
    y, cb, cr = frame.convert("YCbCr").split()
    y = y.point(lambda v: 255 - int(v * 0.92))
    return Image.merge("YCbCr", (y, cb, cr)).convert("RGB")
