# ruff: noqa: E501
"""Beats the reference films use that the renderer did not have, and the camera for them.

Six beat kinds and one layer:

* ``network``    a node-link diagram of the people and bodies a sentence connects
* ``versions``   two accounts of the same thing, side by side
* ``countdown``  a flip clock counting a span of time the narration states
* ``redacted``   a page of struck-out lines with one phrase left readable. It is drawn
                 as an illustration and says so; it never poses as a real document
* ``annotated``  a real picture with leader-line labels taken from its source record
* ``atmosphere`` a drawn, lit place (room, corridor, house, desk, street, archive,
                 field) for a sentence no picture exists for, instead of a text card
* ``particles``  a floating-particle layer any beat can carry (``beat["particles"]``)

plus keyframed camera moves with named easings and the context transitions (push, wipe,
iris, dip to black, dip to white). Everything is drawn; nothing is fetched or generated
by a model, so it costs no key and no GPU.
"""

from __future__ import annotations

import math
import random
import re
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

from app.visual import origins as o

W, H = o.LOGICAL_W, o.LOGICAL_H

# ----------------------------------------------------------------------------- easing

EASINGS = ("linear", "ease_in", "ease_out", "ease_in_out", "expo_out", "back_out", "settle")


def ease(name: str, value: float) -> float:
    v = o._clamp(value)
    if name == "linear":
        return v
    if name == "ease_in":
        return v * v * v
    if name == "ease_out":
        return 1 - (1 - v) ** 3
    if name == "expo_out":
        return 1.0 if v >= 1 else 1 - 2 ** (-10 * v)
    if name == "back_out":
        c = 1.70158
        return 1 + (c + 1) * (v - 1) ** 3 + c * (v - 1) ** 2
    if name == "settle":
        # Arrives early, then drifts: a move that lands and keeps breathing.
        return 1 - (1 - v) ** 5 * (1 - 0.15 * v)
    return v * v * (3 - 2 * v)


# ----------------------------------------------------------------------------- camera

CAMERA_MOVES = (
    "static", "push_in", "pull_out", "pan_left", "pan_right", "tilt_up", "tilt_down",
    "push_to_point", "handheld", "rack",
)  # fmt: skip


def camera_plan(move: str, *, amount: float = 0.08, focus: tuple[float, float] = (0.5, 0.5),
                easing: str = "ease_in_out") -> dict[str, Any]:  # fmt: skip
    """Start and end keyframes (zoom, centre x, centre y) for a named move."""
    amount = max(0.0, min(float(amount), 0.35))
    fx, fy = focus
    still = {"zoom": 1.0 + amount * 0.5, "cx": 0.5, "cy": 0.5}
    plans = {
        "static": ({"zoom": 1.0, "cx": 0.5, "cy": 0.5}, {"zoom": 1.0, "cx": 0.5, "cy": 0.5}),
        "push_in": ({"zoom": 1.0, "cx": 0.5, "cy": 0.5}, {"zoom": 1.0 + amount, "cx": 0.5, "cy": 0.5}),
        "pull_out": ({"zoom": 1.0 + amount, "cx": 0.5, "cy": 0.5}, {"zoom": 1.0, "cx": 0.5, "cy": 0.5}),
        "pan_left": ({**still, "cx": 0.5 + amount * 0.4}, {**still, "cx": 0.5 - amount * 0.4}),
        "pan_right": ({**still, "cx": 0.5 - amount * 0.4}, {**still, "cx": 0.5 + amount * 0.4}),
        "tilt_up": ({**still, "cy": 0.5 + amount * 0.4}, {**still, "cy": 0.5 - amount * 0.4}),
        "tilt_down": ({**still, "cy": 0.5 - amount * 0.4}, {**still, "cy": 0.5 + amount * 0.4}),
        "push_to_point": (
            {"zoom": 1.0, "cx": 0.5, "cy": 0.5},
            {"zoom": 1.0 + amount * 1.6, "cx": fx, "cy": fy},
        ),
        "handheld": (still, still),
        "rack": ({"zoom": 1.0 + amount * 0.4, "cx": 0.5, "cy": 0.5},
                 {"zoom": 1.0 + amount * 0.7, "cx": 0.5, "cy": 0.5}),
    }  # fmt: skip
    start, end = plans.get(move, plans["push_in"])
    return {"move": move if move in plans else "push_in", "start": start, "end": end,
            "easing": easing if easing in EASINGS else "ease_in_out"}  # fmt: skip


def apply_camera(frame: Image.Image, camera: dict[str, Any], progress: float, t: float,
                 seed: int = 0) -> Image.Image:  # fmt: skip
    """The frame as seen through a keyframed camera at ``progress`` (0..1) of the beat."""
    start, end = camera.get("start") or {}, camera.get("end") or {}
    p = ease(str(camera.get("easing") or "ease_in_out"), progress)
    zoom = float(start.get("zoom", 1.0)) + (float(end.get("zoom", 1.0)) - float(start.get("zoom", 1.0))) * p
    cx = float(start.get("cx", 0.5)) + (float(end.get("cx", 0.5)) - float(start.get("cx", 0.5))) * p
    cy = float(start.get("cy", 0.5)) + (float(end.get("cy", 0.5)) - float(start.get("cy", 0.5))) * p
    move = str(camera.get("move") or "")
    if move == "handheld":
        # Two slow sines per axis: a held camera breathes, it does not shake.
        a = seed * 0.37
        cx += 0.004 * math.sin(t * 1.7 + a) + 0.002 * math.sin(t * 3.1 + a * 2)
        cy += 0.004 * math.sin(t * 1.3 + a + 1.0) + 0.002 * math.sin(t * 2.7 + a)
        zoom = max(zoom, 1.03)
    if zoom <= 1.0005 and abs(cx - 0.5) < 1e-4 and abs(cy - 0.5) < 1e-4:
        return frame
    out = o._camera(frame, max(zoom, 1.0), cx, cy)
    if move == "rack" and progress < 0.35:
        radius = int((1 - progress / 0.35) * o._px(7))
        if radius > 1:
            out = out.filter(ImageFilter.GaussianBlur(radius))
    return out


# ------------------------------------------------------------------------ transitions

TRANSITIONS = ("push_up", "push_down", "wipe", "iris", "dip_black", "dip_white")


def transition(frame: Image.Image, previous: Image.Image, kind: str, progress: float) -> Image.Image:
    p = o._ease_io(progress)
    width, height = frame.size
    if kind in {"push_up", "push_down"}:
        direction = -1 if kind == "push_up" else 1
        canvas = Image.new("RGB", frame.size, o.BG)
        canvas.paste(previous, (0, int(direction * p * height)))
        canvas.paste(frame, (0, int(direction * (p - 1) * height)))
        return canvas
    if kind == "wipe":
        # A soft-edged vertical bar crossing left to right.
        mask = Image.new("L", (width // 8, 1), 0)
        edge = int(p * (width // 8 + 12)) - 6
        px = mask.load()
        for x in range(width // 8):
            px[x, 0] = int(255 * o._clamp((edge - x) / 6 + 0.5))
        return Image.composite(frame, previous, mask.resize(frame.size, Image.BILINEAR))
    if kind == "iris":
        small = (width // 8, height // 8)
        mask = Image.new("L", small, 0)
        reach = p * math.hypot(small[0], small[1]) * 0.56
        cx, cy = small[0] / 2, small[1] / 2
        ImageDraw.Draw(mask).ellipse((cx - reach, cy - reach, cx + reach, cy + reach), fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(3)).resize(frame.size, Image.BILINEAR)
        return Image.composite(frame, previous, mask)
    if kind in {"dip_black", "dip_white"}:
        ground = Image.new("RGB", frame.size, (0, 0, 0) if kind == "dip_black" else (236, 234, 226))
        if progress < 0.5:
            return Image.blend(previous, ground, o._clamp(progress * 2))
        return Image.blend(ground, frame, o._clamp(progress * 2 - 1))
    return frame


# -------------------------------------------------------------------------- particles


def particles(frame: Image.Image, seed: int, t: float, *, count: int = 70,
              colour: tuple[int, int, int] = (236, 236, 230), depth: float = 1.0) -> None:  # fmt: skip
    """Floating motes at three depths, drifting up and across; far ones small and dim."""
    rng = random.Random(seed * 7919 + 11)
    layer = Image.new("RGB", frame.size, (0, 0, 0))
    draw = ImageDraw.Draw(layer)
    s = o.SCALE
    for _ in range(count):
        z = rng.choice((0.35, 0.6, 1.0))
        x0, y0 = rng.uniform(0, W), rng.uniform(0, H)
        vx, vy = rng.uniform(-6, 10) * z, rng.uniform(-14, -4) * z
        phase = rng.uniform(0, 6.3)
        size = rng.uniform(1.0, 2.6) * z * depth
        x = (x0 + vx * t + math.sin(t * 0.6 + phase) * 9 * z) % W
        y = (y0 + vy * t) % H
        glow = (0.25 + 0.35 * (0.5 + 0.5 * math.sin(t * 1.1 + phase))) * (0.4 + 0.6 * z)
        fill = tuple(int(c * glow) for c in colour)
        draw.ellipse(((x - size) * s, (y - size) * s, (x + size) * s, (y + size) * s), fill=fill)
    frame.paste(ImageChops.add(frame, layer.filter(ImageFilter.GaussianBlur(max(1, o._px(0.8))))))


# ---------------------------------------------------------------------------- network

_REL = re.compile(
    r"\b(paid|hired|told|called|met|married|adopted|reported|sued|charged|funded|owned|ran|"
    r"led|joined|left|warned|blamed|accused|supplied|sold|bought|controlled|approved|signed|"
    r"employed|investigated|arrested|replaced|backed|financed|knew|contacted|visited)\b",
    re.I,
)


_PLACE_NAME = re.compile(
    r"\b(Dam|Canyon|Bridge|River|Valley|Mine|Prison|Tunnel|Reservoir|Harbor|Harbour|Canal|"
    r"Ocean|Sea|Lake|Creek|Street|Avenue|Road|County|City|Island|Mountain)$"
)


def is_place_name(name: str) -> bool:
    return bool(_PLACE_NAME.search(name or ""))


def linked_names(sentence: str, names: list[str]) -> list[str]:
    """The names a diagram may connect: people and bodies the sentence ties with a verb.

    A dam and the canyon it stands in are not a relationship; two boxes joined by a line
    would say nothing the sentence did not.
    """
    if not _REL.search(sentence):
        return []
    return [n for n in names if not _PLACE_NAME.search(n)]


def network_from(sentence: str, names: list[str], known: list[str]) -> dict[str, Any] | None:
    """Nodes and links for a sentence that connects two or more named people or bodies.

    Only names the sentence says (``names``) or the film is about (``known``, when the
    sentence uses the surname) become nodes; a link label is the sentence's own verb.
    """
    low = sentence.casefold()
    nodes: list[str] = []
    for name in names:
        if name not in nodes:
            nodes.append(name)
    for name in known:
        parts = name.split()
        if name not in nodes and len(parts) >= 2 and name.casefold() in low:
            nodes.append(name)
    if len(nodes) < 2:
        return None
    nodes = nodes[:5]
    verb = _REL.search(sentence)
    links = [
        {"a": 0, "b": i, "label": (verb.group(1).lower() if verb and i == 1 else "")}
        for i in range(1, len(nodes))
    ]
    return {"kind": "network", "nodes": [{"name": n} for n in nodes], "links": links}


def _node_positions(count: int) -> list[tuple[float, float]]:
    if count == 2:
        return [(W * 0.3, H * 0.5), (W * 0.7, H * 0.5)]
    if count == 3:
        return [(W * 0.5, H * 0.3), (W * 0.27, H * 0.66), (W * 0.73, H * 0.66)]
    centre = (W * 0.5, H * 0.48)
    out = [centre]
    for i in range(count - 1):
        angle = -math.pi / 2 + (i + 0.5) * 2 * math.pi / (count - 1) + 0.35
        out.append((centre[0] + math.cos(angle) * W * 0.3, centre[1] + math.sin(angle) * H * 0.3))
    return out


def draw_network(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    pen = o._Pen(frame)
    nodes = list(beat.get("nodes") or [])[:5]
    links = list(beat.get("links") or [])
    spots = _node_positions(len(nodes))
    # A faint dotted field gives the diagram a surface to sit on.
    for gx in range(0, W, 40):
        for gy in range(0, H, 40):
            pen.rectangle((gx, gy, gx + 1.4, gy + 1.4), fill=(30, 34, 42))
    font = o._font(o._MONO_BOLD, 30)
    small = o._font(o._MONO, 18)
    for number, link in enumerate(links):
        a, b = int(link.get("a", 0)), int(link.get("b", 0))
        if a >= len(spots) or b >= len(spots):
            continue
        grow = o._ease_io((t - 0.5 - number * 0.35) / 0.6)
        if grow <= 0:
            continue
        (ax, ay), (bx, by) = spots[a], spots[b]
        ex, ey = ax + (bx - ax) * grow, ay + (by - ay) * grow
        # Dashed line, travelling pulse.
        length = math.hypot(ex - ax, ey - ay)
        steps = max(int(length / 14), 1)
        for k in range(steps):
            if k % 2 == 0:
                u0, u1 = k / steps, min((k + 1) / steps, 1)
                pen.line(
                    [(ax + (ex - ax) * u0, ay + (ey - ay) * u0),
                     (ax + (ex - ax) * u1, ay + (ey - ay) * u1)],
                    fill=o.DIM, width=1.6,
                )  # fmt: skip
        if grow >= 1:
            u = (t * 0.45 + number * 0.3) % 1
            px, py = ax + (bx - ax) * u, ay + (by - ay) * u
            pen.ellipse((px - 4, py - 4, px + 4, py + 4), fill=o.accent())
            label = str(link.get("label") or "").upper()[:14]
            if label:
                mx, my = (ax + bx) / 2, (ay + by) / 2
                width = pen.textlength(label, small) + 14
                pen.rectangle((mx - width / 2, my - 11, mx + width / 2, my + 11), fill=o.BG,
                              outline=o.DIM)  # fmt: skip
                pen.text((mx, my), label, font=small, fill=o.WHITE, anchor="mm")
    for number, node in enumerate(nodes):
        appear = o._ease((t - 0.15 - number * 0.3) / 0.45)
        if appear <= 0:
            continue
        x, y = spots[number]
        name = str(node.get("name") or "").upper()[:26]
        width = max(pen.textlength(name, font) + 64, 220)
        height = 62
        lead = number == 0
        y += (1 - appear) * 16
        box = (x - width / 2, y - height / 2, x + width / 2, y + height / 2)
        pen.rectangle(box, fill=o._mix((26, 30, 38), appear), outline=o._mix(
            o.accent() if lead else o.WHITE, appear), width=2 if lead else 1.4)
        pen.text((x, y), name, font=font, fill=o._mix(o.WHITE, appear), anchor="mm")
        # Corner ticks, like a marked target.
        for cx, cy, dx, dy in (
            (box[0], box[1], 1, 1), (box[2], box[1], -1, 1),
            (box[0], box[3], 1, -1), (box[2], box[3], -1, -1),
        ):  # fmt: skip
            pen.line([(cx - dx * 6, cy - dy * 6), (cx + dx * 6, cy - dy * 6)],
                     fill=o._mix(o.accent(), appear * 0.9), width=1.6)  # fmt: skip
            pen.line([(cx - dx * 6, cy - dy * 6), (cx - dx * 6, cy + dy * 6)],
                     fill=o._mix(o.accent(), appear * 0.9), width=1.6)  # fmt: skip
        role = str(node.get("role") or "").upper()[:30]
        if role:
            pen.text((x, y + height / 2 + 14), o._spaced(role), font=small,
                     fill=o._mix(o.DIM, appear), anchor="mm")  # fmt: skip


# --------------------------------------------------------------------------- versions

_SPLIT = re.compile(
    r"[,;]?\s+\b(but|while|whereas|yet|however|in fact|in reality|instead)\b[,]?\s+", re.I
)
_SAYS = re.compile(
    r"\b(said|says|claimed|claims|told|insisted|stated|reported|maintained|testified|"
    r"according to|official(?:ly)?|on paper|the story was|was supposed to)\b",
    re.I,
)


def versions_from(sentence: str) -> dict[str, Any] | None:
    """Two accounts in one sentence: what was said, and what the sentence sets against it."""
    if not _SAYS.search(sentence):
        return None
    found = _SPLIT.search(sentence)
    if not found:
        return None
    left = sentence[: found.start()].strip(" ,;.")
    right = sentence[found.end() :].strip(" ,;.")
    if not (3 <= len(left.split()) <= 22 and 3 <= len(right.split()) <= 22):
        return None
    if not _SAYS.search(left):
        return None
    return {
        "kind": "versions",
        "left": {"title": "The account", "text": left},
        "right": {"title": "Against it", "text": right[:1].upper() + right[1:]},
    }


def draw_versions(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    pen = o._Pen(frame)
    sides = (beat.get("left") or {}, beat.get("right") or {})
    font = o._font(o._SANS_BOLD, 30)
    kicker = o._font(o._MONO_BOLD, 14)
    top, bottom = 150, H - 150
    for number, side in enumerate(sides):
        appear = o._ease((t - 0.15 - number * 0.9) / 0.5)
        if appear <= 0:
            continue
        x0 = 90 + number * (W / 2 - 40) + (1 - appear) * (-30 if number == 0 else 30)
        x1 = x0 + W / 2 - 140
        tint = o.DIM if number == 0 else o.accent()
        pen.rectangle((x0, top, x1, bottom), fill=o._mix((22, 26, 33), appear),
                      outline=o._mix(tint, appear * 0.8), width=1.4)  # fmt: skip
        pen.rectangle((x0, top, x1, top + 5), fill=o._mix(tint, appear))
        pen.text((x0 + 26, top + 30), o._spaced(str(side.get("title") or ""))[:40],
                 font=kicker, fill=o._mix(tint, appear))  # fmt: skip
        lines = o._wrap(pen, str(side.get("text") or ""), font, x1 - x0 - 52)[:6]
        shown = 0
        y = top + 78
        for line in lines:
            x = x0 + 26
            for word in line.split(" "):
                up = o._ease((t - 0.45 - number * 0.9 - shown * 0.05) / 0.3)
                shown += 1
                if up > 0:
                    pen.text((x, y + (1 - up) * 10), word, font=font,
                             fill=o._mix(o.WHITE if number else (190, 192, 190), up, (22, 26, 33)))  # fmt: skip
                x += pen.textlength(word + " ", font)
            y += 42
        if number == 0 and t > 1.5:
            # The first account is struck through once the second has arrived.
            strike = o._ease_io((t - 1.5) / 0.5)
            pen.line([(x0 + 20, top + 20), (x0 + 20 + (x1 - x0 - 40) * strike,
                      top + 20 + (bottom - top - 40) * strike)], fill=o._mix(o.RED, 0.75), width=2)  # fmt: skip
    mid = o._ease((t - 0.8) / 0.4)
    if mid > 0:
        pen.ellipse((W / 2 - 26, H / 2 - 26, W / 2 + 26, H / 2 + 26), fill=o.BG,
                    outline=o._mix(o.WHITE, mid), width=1.6)  # fmt: skip
        pen.text((W / 2, H / 2), "VS", font=o._font(o._MONO_BOLD, 16),
                 fill=o._mix(o.WHITE, mid), anchor="mm")  # fmt: skip


# -------------------------------------------------------------------------- countdown

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90,
}  # fmt: skip
_SPAN = re.compile(
    r"\b(\d{1,4}|" + "|".join(_NUMBER_WORDS) + r")\s+(seconds?|minutes?|hours?|days?|weeks?|"
    r"months?|years?|decades?)\b",
    re.I,
)
_DOWN = re.compile(r"\b(left|remain(?:ed|ing|s)?|until|before|deadline|to go|ran out)\b", re.I)


def countdown_from(sentence: str) -> dict[str, Any] | None:
    """A span of time the sentence states ("nearly eight years"), as a flip clock."""
    found = _SPAN.search(sentence)
    if not found:
        return None
    raw = found.group(1).lower()
    value = int(raw) if raw.isdigit() else _NUMBER_WORDS[raw]
    if value <= 0 or value > 9999:
        return None
    unit = found.group(2).lower().rstrip("s")
    tail = sentence[found.end() :].strip(" ,.;")
    label = " ".join(tail.split()[:7]) or " ".join(sentence[: found.start()].split()[-6:])
    return {
        "kind": "countdown",
        "value": value,
        "unit": unit + ("s" if value != 1 else ""),
        "direction": "down" if _DOWN.search(sentence) else "up",
        "label": label.strip(" ,.;"),
    }


def _flap(char: str, size: tuple[int, int], fold: float) -> Image.Image:
    """One split-flap tile; ``fold`` 0..1 is how far the top leaf has fallen."""
    w, h = size
    tile = Image.new("RGB", size, (24, 26, 32))
    draw = ImageDraw.Draw(tile)
    draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=max(w // 9, 2), fill=(30, 33, 40),
                           outline=(58, 62, 72))  # fmt: skip
    draw.text((w / 2, h / 2), char, font=o._font(o._SANS_BOLD, h * 0.68 / o.SCALE),
              fill=o.WHITE, anchor="mm")  # fmt: skip
    draw.line((0, h // 2, w, h // 2), fill=(10, 11, 14), width=max(h // 60, 2))
    if 0 < fold < 1:
        shade = int(120 * math.sin(math.pi * fold))
        band = Image.new("RGB", (w, max(int(h / 2 * abs(1 - 2 * fold)), 1)), (shade // 3,) * 3)
        y = h // 2 - band.size[1] if fold < 0.5 else h // 2
        tile.paste(ImageChops.add(tile.crop((0, y, w, y + band.size[1])), band), (0, y))
    return tile


def draw_countdown(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    pen = o._Pen(frame)
    target = int(beat.get("value") or 0)
    down = str(beat.get("direction")) == "down"
    run = min(1.6, 0.5 + 0.12 * min(target, 12))
    u = o._ease_io((t - 0.25) / run)
    steps = min(target, 24)
    step = min(int(u * steps), steps)
    reached = round(target * step / steps) if steps else target
    now = target - reached if down else reached
    fold = (u * steps) % 1 if step < steps else 1.0
    digits = str(target)
    text = str(now).rjust(len(digits), "0")
    tile_w, tile_h, gap = 150, 210, 18
    total = len(text) * tile_w + (len(text) - 1) * gap
    x0, y0 = (W - total) / 2, H / 2 - tile_h / 2 - 30
    for i, char in enumerate(text):
        moving = fold if (step < steps and i == len(text) - 1) else 1.0
        tile = _flap(char, (o._px(tile_w), o._px(tile_h)), moving)
        frame.paste(tile, (o._px(x0 + i * (tile_w + gap)), o._px(y0)))
    appear = o._ease((t - 0.2) / 0.4)
    pen.text((W / 2, y0 + tile_h + 44), o._spaced(str(beat.get("unit") or "").upper()),
             font=o._font(o._MONO_BOLD, 22), fill=o._mix(o.accent(), appear), anchor="mm")  # fmt: skip
    label = str(beat.get("label") or "")
    if label and t > 0.25 + run:
        up = o._ease((t - 0.25 - run) / 0.4)
        pen.text((W / 2, y0 + tile_h + 88), label[:70], font=o._font(o._SANS, 22),
                 fill=o._mix(o.WHITE, up), anchor="mm")  # fmt: skip
    # Sweep hand under the tiles: the passage of the span itself.
    reach = (W * 0.5) * u
    pen.line([(W / 2 - reach / 2, y0 - 30), (W / 2 + reach / 2, y0 - 30)], fill=o.DIM, width=1.4)


def countdown_ticks(beat: dict[str, Any]) -> list[float]:
    target = int(beat.get("value") or 0)
    run = min(1.6, 0.5 + 0.12 * min(target, 12))
    steps = min(target, 8)
    return [round(0.25 + run * (i + 1) / max(steps, 1), 2) for i in range(steps)]


# --------------------------------------------------------------------------- redacted

RECORD_WORDS = re.compile(
    r"\b(files?|records?|reports?|paperwork|documents?|forms?|ledgers?|memos?|letters?|"
    r"sealed|withheld|classified|redacted|unreported|never (?:filed|reported|recorded)|"
    r"no (?:report|record|file)s?|case file|audit|subsid(?:y|ies)|payments?|cheques?|checks?)\b",
    re.I,
)


def redacted_from(sentence: str, keyword: str = "") -> dict[str, Any] | None:
    found = RECORD_WORDS.search(sentence)
    if not found:
        return None
    words = sentence.strip(" .").split()
    at = next((i for i, w in enumerate(words) if found.group(0).split()[0].lower() in w.lower()), 0)
    lo = max(0, at - 3)
    phrase = " ".join(words[lo : lo + 7]).strip(" ,;:")
    return {"kind": "redacted", "phrase": phrase, "highlight": keyword or found.group(0)}


def draw_redacted(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    """A page of struck-out lines with one phrase left readable.

    The page is an illustration of "a record", not a copy of any document, and the
    stamp in its corner says so.
    """
    key = ("redacted", str(beat.get("phrase")), int(beat.get("seed") or 0))
    if key not in scene.cache:
        rng = random.Random(hash(key) & 0xFFFF)
        pw, ph = o._px(620), o._px(800)
        page = Image.new("RGB", (pw, ph), o.PAPER)
        draw = ImageDraw.Draw(page)
        s = o.SCALE
        draw.rectangle((0, 0, pw, int(54 * s)), fill=(222, 217, 203))
        draw.text((int(40 * s), int(18 * s)), o._spaced("Illustration \u00b7 not a real document"),
                  font=o._font(o._MONO, 11), fill=(120, 112, 98))  # fmt: skip
        bars: list[tuple[int, int, int, int]] = []
        y = int(96 * s)
        row = 0
        open_row = 7
        while y < ph - int(90 * s):
            x = int(44 * s)
            if row == open_row:
                bars.append((-1, y, 0, 0))
                y += int(64 * s)
                row += 1
                continue
            while x < pw - int(60 * s):
                length = int(rng.uniform(46, 190) * s)
                length = min(length, pw - int(44 * s) - x)
                if length < int(20 * s):
                    break
                bars.append((x, y, x + length, y + int(17 * s)))
                x += length + int(rng.uniform(8, 16) * s)
            y += int(31 * s)
            row += 1
        scene.cache[key] = (page, bars)
    page, bars = scene.cache[key]
    page = page.copy()
    draw = ImageDraw.Draw(page)
    s = o.SCALE
    placed = [b for b in bars if b[0] >= 0]
    count = int(len(placed) * o._ease_io((t - 0.2) / 1.3))
    for x0, y0, x1, y1 in placed:
        draw.rectangle((x0, y0, x1, y1), fill=(206, 200, 186))
    for x0, y0, x1, y1 in placed[:count]:
        draw.rectangle((x0, y0, x1, y1), fill=o.INK)
    open_y = next((b[1] for b in bars if b[0] < 0), int(300 * s))
    phrase, cut = o._typed(str(beat.get("phrase") or ""), t - 1.2, cps=26)
    font = o._font(o._SERIF_BOLD, 25)
    if phrase:
        draw.text((int(44 * s), open_y + int(10 * s)), phrase, font=font, fill=o.INK)
        if not cut:
            width = draw.textlength(phrase, font=font)
            sweep = o._ease_io((t - 1.2 - len(str(beat.get("phrase") or "")) / 26) / 0.5)
            draw.line((int(44 * s), open_y + int(48 * s), int(44 * s) + width * sweep,
                       open_y + int(48 * s)), fill=o.RED, width=max(int(3 * s), 2))  # fmt: skip
    # The page lies on the desk at a slight angle and the camera drifts down it.
    angle = -3.5 + 1.2 * o._ease_io(t / 6)
    shadow = Image.new("RGB", (page.size[0] + o._px(60), page.size[1] + o._px(60)), o.BG)
    turned = page.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=o.BG)
    mask = Image.new("L", page.size, 255).rotate(angle, resample=Image.BICUBIC, expand=True)
    drift = int(o._px(70) * o._ease_io(t / 7))
    x = (frame.size[0] - turned.size[0]) // 2
    y = o._px(40) - drift
    dark = Image.new("RGB", turned.size, (4, 5, 7))
    frame.paste(dark, (x + o._px(14), y + o._px(18)), mask.filter(ImageFilter.GaussianBlur(o._px(10))))
    frame.paste(turned, (x, y), mask)
    del shadow


# -------------------------------------------------------------------------- annotated


def _salient(scene: Any, path: str) -> list[tuple[float, float]]:
    """The two busiest regions of a picture (edge energy), as logical frame points."""
    key = ("salient", path)
    if key not in scene.cache:
        points = [(W * 0.42, H * 0.42), (W * 0.66, H * 0.56)]
        photo = scene.photo(path, (W, H))
        if photo is not None:
            small = photo.convert("L").resize((16, 9)).filter(ImageFilter.FIND_EDGES)
            cells = sorted(
                (
                    (small.getpixel((x, y)), x, y)
                    for x in range(2, 14)
                    for y in range(1, 7)
                ),
                reverse=True,
            )
            picked: list[tuple[int, int]] = []
            for _, x, y in cells:
                if all(abs(x - px) + abs(y - py) >= 5 for px, py in picked):
                    picked.append((x, y))
                if len(picked) == 2:
                    break
            if picked:
                points = [((x + 0.5) / 16 * W, (y + 0.5) / 9 * H) for x, y in picked]
        scene.cache[key] = points
    return scene.cache[key]


def draw_annotated(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    """A real picture, full frame, with leader-line labels from its own source record."""
    from app.visual import motion

    o._draw_still(scene, frame, {**beat, "labels": [""]}, t)
    path = str((beat.get("images") or [""])[0])
    notes = [str(n) for n in beat.get("notes") or [] if str(n).strip()][:2]
    points = _salient(scene, path)
    for number, note in enumerate(notes):
        at = tuple(beat["points"][number]) if len(beat.get("points") or []) > number else points[
            min(number, len(points) - 1)]  # fmt: skip
        pen = o._Pen(frame)
        ring = o._ease((t - 0.7 - number * 0.9) / 0.4)
        if ring > 0:
            r = 26 - 8 * ring
            pen.ellipse((at[0] - r, at[1] - r, at[0] + r, at[1] + r), outline=o.WHITE, width=1.6)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                pen.line([(at[0] + dx * (r + 3), at[1] + dy * (r + 3)),
                          (at[0] + dx * (r + 11), at[1] + dy * (r + 11))], fill=o.WHITE, width=1.6)  # fmt: skip
        motion.callout(frame, (float(at[0]), float(at[1])), note.upper()[:32],
                       t - 0.9 - number * 0.9)  # fmt: skip


def notes_from_label(label: str) -> list[str]:
    """Up to two short labels from an asset's own record: its title, then place or year."""
    label = " ".join(str(label or "").split())
    if not label:
        return []
    parts = [p.strip() for p in re.split(r"\s[\u00b7|\u2014-]\s|[,;(]", label) if p.strip(" )")]
    head = " ".join(parts[0].split()[:4])
    notes = [head] if head else []
    year = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", label)
    for part in parts[1:]:
        short = " ".join(part.strip(" )").split()[:3])
        if short and short.casefold() != head.casefold():
            notes.append(short)
            break
    else:
        if year and year.group(1) not in head:
            notes.append(year.group(1))
    return notes[:2]


# ------------------------------------------------------------------------- atmosphere

PLACES = ("room", "corridor", "house", "desk", "street", "archive", "field", "courtroom")
_PLACE_WORDS = {
    "house": r"\b(home|house|household|famil(?:y|ies)|lived|neighbou?rs?|trailer|yard|kitchen|"
    r"bedroom|basement|door)\b",
    "corridor": r"\b(office|agency|department|hospital|school|prison|jail|clinic|institution|"
    r"services|bureau|headquarters|ward|station)\b",
    "desk": r"\b(files?|reports?|records?|paperwork|payments?|cheques?|checks?|money|dollars|"
    r"subsid\w+|forms?|signed|ledger|audit|letter|phone|call(?:ed|s)?)\b",
    "street": r"\b(street|road|town|city|drove|car|truck|highway|block|neighbou?rhood|corner|"
    r"walked|bus)\b",
    "archive": r"\b(archive|evidence|case|investigat\w+|detectives?|police|sheriff|years later|"
    r"cold case|boxes|shelves)\b",
    "field": r"\b(search(?:ed|es|ing)?|missing|vanish\w*|disappear\w*|river|woods|field|farm|"
    r"lake|forest|buried|remains|creek|land)\b",
    "courtroom": r"\b(court|judge|jury|trial|charged?|charges|guilty|plea(?:ded)?|sentenc\w+|"
    r"prosecut\w+|verdict|lawyer|attorney)\b",
}
_PLACE_RE = {k: re.compile(v, re.I) for k, v in _PLACE_WORDS.items()}


def place_for(sentence: str, avoid: str = "") -> str:
    """The drawn place that fits a sentence; never the one just used."""
    scores = {name: len(rx.findall(sentence)) for name, rx in _PLACE_RE.items()}
    ranked = sorted(scores, key=lambda n: (-scores[n], PLACES.index(n)))
    best = [n for n in ranked if scores[n] > 0 and n != avoid]
    if best:
        return best[0]
    rest = [p for p in PLACES if p != avoid]
    return rest[sum(ord(c) for c in sentence) % len(rest)]


def _glow(size: tuple[int, int], box: tuple[float, float, float, float], strength: float,
          blur: float) -> Image.Image:  # fmt: skip
    small = (size[0] // 8, size[1] // 8)
    layer = Image.new("L", small, 0)
    ImageDraw.Draw(layer).ellipse(
        tuple(v * o.SCALE / 8 for v in box), fill=int(255 * o._clamp(strength))
    )
    return layer.filter(ImageFilter.GaussianBlur(blur * o.SCALE / 8)).resize(size, Image.BILINEAR)


def _poly(draw: ImageDraw.ImageDraw, points: list[tuple[float, float]], fill: Any) -> None:
    draw.polygon([(x * o.SCALE, y * o.SCALE) for x, y in points], fill=fill)


def _plate(place: str, seed: int, tint: tuple[int, int, int]) -> tuple[Image.Image, Image.Image, Image.Image]:
    """Three layers of a drawn place: far (lit air), mid (the place), near (foreground)."""
    size = (o.WIDTH, o.HEIGHT)
    rng = random.Random(seed * 131 + PLACES.index(place))
    cool = tuple(int(14 + c * 0.06) for c in tint)
    far = Image.new("RGB", size, cool)
    mid = Image.new("RGBA", size, (0, 0, 0, 0))
    near = Image.new("RGBA", size, (0, 0, 0, 0))
    fd, md, nd = ImageDraw.Draw(far), ImageDraw.Draw(mid), ImageDraw.Draw(near)
    s = o.SCALE
    warm = (232, 214, 170)
    dark, darker = (9, 10, 13, 255), (4, 5, 7, 255)

    def light(box: tuple[float, float, float, float], strength: float, blur: float,
              colour: tuple[int, int, int] = warm) -> None:  # fmt: skip
        far.paste(Image.new("RGB", size, colour), (0, 0), _glow(size, box, strength, blur))

    if place == "corridor":
        vx, vy = W * 0.5, H * 0.46
        light((vx - 150, vy - 190, vx + 150, vy + 190), 0.75, 90)
        for depth in range(7):
            u = depth / 7
            half_w, half_h = 60 + (W * 0.62) * u**1.6, 80 + (H * 0.62) * u**1.6
            shade = int(20 + 26 * (1 - u))
            md.rectangle(((vx - half_w) * s, (vy - half_h) * s, (vx + half_w) * s,
                          (vy + half_h) * s), outline=(shade, shade, shade + 4, 255),
                         width=max(int(2 * s), 1))  # fmt: skip
        for side in (-1, 1):
            _poly(md, [(vx + side * 60, vy - 80), (vx + side * W * 0.7, -80),
                       (vx + side * W * 0.7, H + 80), (vx + side * 60, vy + 80)], (12, 14, 18, 235))  # fmt: skip
            for door in range(3):
                u = 0.25 + door * 0.24
                x = vx + side * (60 + (W * 0.6) * u**1.5)
                top, bot = vy - (80 + H * 0.5 * u**1.5) * 0.62, vy + (80 + H * 0.6 * u**1.5)
                wdt = 26 + 60 * u
                _poly(md, [(x, top), (x + side * wdt, top - 14 * u), (x + side * wdt, bot + 30 * u),
                           (x, bot)], (6, 7, 9, 255))  # fmt: skip
        _poly(md, [(vx - 60, vy + 80), (vx + 60, vy + 80), (W * 0.9, H + 10), (W * 0.1, H + 10)],
              (26, 27, 30, 180))  # fmt: skip
        for k in range(5):
            u = (k + 1) / 6
            y = vy - 80 - (H * 0.42) * u**1.6
            fd.rectangle(((vx - 26 - 70 * u) * s, y * s, (vx + 26 + 70 * u) * s, (y + 5 + 8 * u) * s),
                         fill=tuple(int(c * (0.9 - 0.5 * u)) for c in warm))  # fmt: skip
    elif place == "house":
        horizon = H * 0.66
        light((W * 0.1, H * 0.3, W * 0.9, H * 0.9), 0.35, 120, (120, 132, 150))
        _poly(md, [(0, horizon), (W, horizon - 10), (W, H), (0, H)], (8, 9, 12, 255))
        hx = W * (0.5 + rng.uniform(-0.08, 0.08))
        _poly(md, [(hx - 170, horizon), (hx - 170, horizon - 150), (hx - 20, horizon - 240),
                   (hx + 130, horizon - 150), (hx + 130, horizon)], darker)  # fmt: skip
        _poly(md, [(hx + 130, horizon), (hx + 130, horizon - 110), (hx + 250, horizon - 110),
                   (hx + 250, horizon)], darker)  # fmt: skip
        md.rectangle(((hx + 60) * s, (horizon - 268) * s, (hx + 84) * s, (horizon - 180) * s), fill=darker)
        lit = (hx - 110, horizon - 120, hx - 60, horizon - 62)
        md.rectangle(tuple(v * s for v in lit), fill=(238, 206, 132, 255))
        md.line(((hx - 85) * s, lit[1] * s, (hx - 85) * s, lit[3] * s), fill=darker, width=max(int(3 * s), 1))
        md.line((lit[0] * s, (horizon - 91) * s, lit[2] * s, (horizon - 91) * s), fill=darker,
                width=max(int(3 * s), 1))  # fmt: skip
        light((hx - 190, horizon - 200, hx + 20, horizon + 10), 0.5, 60, (238, 206, 132))
        for k in range(9):
            x = k * W / 8 + rng.uniform(-30, 30)
            nd.rectangle(((x - 3) * s, (horizon + 8) * s, (x + 3) * s, (horizon + 96) * s), fill=darker)
        nd.line((0, (horizon + 34) * s, W * s, (horizon + 30) * s), fill=darker, width=max(int(4 * s), 1))
        nd.line((0, (horizon + 66) * s, W * s, (horizon + 62) * s), fill=darker, width=max(int(4 * s), 1))
        tx = W * 0.12
        nd.rectangle(((tx - 7) * s, (horizon - 260) * s, (tx + 7) * s, (horizon + 20) * s), fill=darker)
        for _ in range(14):
            a = rng.uniform(-2.6, -0.5)
            ln = rng.uniform(70, 170)
            y0 = horizon - rng.uniform(120, 250)
            nd.line((tx * s, y0 * s, (tx + math.cos(a) * ln) * s, (y0 + math.sin(a) * ln) * s),
                    fill=darker, width=max(int(2.5 * s), 1))  # fmt: skip
    elif place == "desk":
        light((W * 0.28, H * 0.2, W * 0.86, H * 1.05), 0.8, 110)
        _poly(md, [(0, H * 0.62), (W, H * 0.56), (W, H), (0, H)], (22, 19, 16, 255))
        lx = W * 0.3
        md.line((lx * s, H * 0.6 * s, (lx + 40) * s, H * 0.3 * s), fill=darker, width=max(int(7 * s), 2))
        md.line(((lx + 40) * s, H * 0.3 * s, (lx + 150) * s, H * 0.22 * s), fill=darker,
                width=max(int(7 * s), 2))  # fmt: skip
        _poly(md, [(lx + 130, H * 0.2), (lx + 210, H * 0.2), (lx + 240, H * 0.3), (lx + 100, H * 0.3)], darker)
        _poly(md, [(lx + 108, H * 0.3), (lx + 232, H * 0.3), (lx + 420, H * 0.78), (lx - 40, H * 0.78)],
              (238, 216, 160, 26))  # fmt: skip
        for k in range(3):
            px, py = W * 0.5 + k * 34, H * 0.66 + k * 9
            _poly(md, [(px, py), (px + 190, py - 12), (px + 215, py + 70), (px + 20, py + 86)],
                  (214 - k * 22, 208 - k * 22, 190 - k * 22, 255))  # fmt: skip
        for row in range(5):
            y = H * 0.685 + row * 12
            md.line(((W * 0.5 + 26) * s, y * s, (W * 0.5 + 170) * s, (y - 9) * s),
                    fill=(60, 58, 52, 255), width=max(int(2 * s), 1))  # fmt: skip
        nd.ellipse(((W * 0.78) * s, (H * 0.6) * s, (W * 0.86) * s, (H * 0.7) * s), fill=darker)
    elif place == "street":
        horizon = H * 0.58
        light((W * 0.25, H * 0.2, W * 0.75, H * 0.8), 0.4, 120, (128, 138, 160))
        x = -40.0
        while x < W + 40:
            wdt, hgt = rng.uniform(70, 150), rng.uniform(110, 300)
            md.rectangle((x * s, (horizon - hgt) * s, (x + wdt) * s, (horizon + 4) * s), fill=dark)
            for wy in range(int(horizon - hgt + 18), int(horizon - 20), 30):
                for wx in range(int(x + 12), int(x + wdt - 14), 24):
                    if rng.random() < 0.16:
                        md.rectangle((wx * s, wy * s, (wx + 9) * s, (wy + 13) * s),
                                     fill=(226, 196, 128, 255))  # fmt: skip
            x += wdt + rng.uniform(2, 14)
        _poly(md, [(0, horizon), (W, horizon), (W, H), (0, H)], (11, 12, 15, 255))
        _poly(md, [(W * 0.46, horizon), (W * 0.54, horizon), (W * 0.95, H), (W * 0.05, H)],
              (19, 20, 24, 255))  # fmt: skip
        for k in range(5):
            u = (k + 0.5) / 5
            y = horizon + (H - horizon) * u**1.5
            md.rectangle(((W * 0.5 - 2 - 5 * u) * s, y * s, (W * 0.5 + 2 + 5 * u) * s,
                          (y + 10 + 26 * u) * s), fill=(120, 118, 104, 255))  # fmt: skip
        for side, px in ((-1, W * 0.2), (1, W * 0.82)):
            nd.rectangle(((px - 4) * s, (horizon - 190) * s, (px + 4) * s, H * s), fill=darker)
            nd.line((px * s, (horizon - 190) * s, (px - side * 46) * s, (horizon - 200) * s),
                    fill=darker, width=max(int(5 * s), 1))  # fmt: skip
            light((px - side * 46 - 80, horizon - 230, px - side * 46 + 80, horizon + 120), 0.55, 50)
    elif place == "archive":
        light((W * 0.36, -60, W * 0.64, H * 0.9), 0.6, 100)
        for side in (-1, 1):
            for depth in range(4):
                u = depth / 4
                x_in = W * 0.5 + side * (70 + 120 * depth)
                x_out = x_in + side * 100
                top = H * 0.16 - 40 * u
                _poly(md, [(x_in, top + 30), (x_out, top), (x_out, H), (x_in, H * 0.94)],
                      (10 + depth * 3, 11 + depth * 3, 14 + depth * 3, 255))  # fmt: skip
                for shelf in range(6):
                    y = top + 60 + shelf * 86
                    md.line((x_in * s, (y + 24) * s, x_out * s, y * s), fill=(34, 34, 38, 255),
                            width=max(int(3 * s), 1))  # fmt: skip
                    bx = min(x_in, x_out) + 8
                    while bx < max(x_in, x_out) - 26:
                        bw = rng.uniform(16, 30)
                        tone = rng.choice((54, 70, 88, 104))
                        md.rectangle((bx * s, (y - 44) * s, (bx + bw) * s, (y + 4) * s),
                                     fill=(tone, tone - 4, tone - 14, 255))  # fmt: skip
                        bx += bw + 3
        _poly(md, [(W * 0.44, H * 0.94), (W * 0.56, H * 0.94), (W * 0.74, H), (W * 0.26, H)],
              (24, 24, 27, 255))  # fmt: skip
        fd.rectangle(((W * 0.5 - 40) * s, 0, (W * 0.5 + 40) * s, 10 * s), fill=warm)
    elif place == "field":
        horizon = H * 0.6
        light((-W * 0.1, H * 0.3, W * 1.1, H * 0.86), 0.5, 100, (146, 150, 158))
        points = [(0.0, horizon)]
        x = 0.0
        while x < W:
            x += rng.uniform(30, 90)
            points.append((x, horizon - rng.uniform(0, 46)))
        _poly(md, [*points, (W, H), (0, H)], (10, 12, 14, 255))
        for _ in range(22):
            tx = rng.uniform(0, W)
            hgt = rng.uniform(40, 130)
            base = horizon - rng.uniform(0, 20)
            _poly(md, [(tx - hgt * 0.22, base), (tx, base - hgt), (tx + hgt * 0.22, base)], darker)
        for _ in range(70):
            gx = rng.uniform(0, W)
            gh = rng.uniform(30, 90)
            lean = rng.uniform(-14, 14)
            nd.line((gx * s, H * s, (gx + lean) * s, (H - gh) * s), fill=darker, width=max(int(2 * s), 1))
        for k in range(3):
            y = horizon + 30 + k * 28
            fd.rectangle((0, y * s, W * s, (y + 2) * s), fill=(60, 64, 70))
    elif place == "courtroom":
        light((W * 0.3, -40, W * 0.7, H * 0.8), 0.6, 110)
        for k in range(5):
            x = W * (0.14 + k * 0.18)
            md.rectangle(((x - 22) * s, H * 0.08 * s, (x + 22) * s, H * 0.6 * s), fill=(20, 21, 25, 255))
            md.rectangle(((x - 30) * s, H * 0.06 * s, (x + 30) * s, H * 0.1 * s), fill=(26, 27, 31, 255))
        _poly(md, [(W * 0.3, H * 0.6), (W * 0.7, H * 0.6), (W * 0.74, H * 0.74), (W * 0.26, H * 0.74)],
              (16, 14, 13, 255))  # fmt: skip
        md.rectangle((W * 0.26 * s, H * 0.74 * s, W * 0.74 * s, H * 0.8 * s), fill=darker)
        md.rectangle(((W * 0.5 - 34) * s, (H * 0.38) * s, (W * 0.5 + 34) * s, (H * 0.6) * s), fill=darker)
        _poly(md, [(0, H * 0.8), (W, H * 0.8), (W, H), (0, H)], (12, 12, 14, 255))
        for k in range(2):
            y = H * (0.86 + k * 0.09)
            nd.rectangle((W * 0.06 * s, y * s, W * 0.94 * s, (y + 30) * s), fill=darker)
    else:  # room
        wx0, wy0, wx1, wy1 = W * 0.58, H * 0.14, W * 0.82, H * 0.56
        light((wx0 - 80, wy0 - 80, wx1 + 80, wy1 + 80), 0.8, 70, (190, 200, 214))
        fd.rectangle((wx0 * s, wy0 * s, wx1 * s, wy1 * s), fill=(176, 186, 200))
        md.rectangle((0, 0, W * s, H * s), fill=(12, 13, 17, 255))
        md.rectangle((wx0 * s, wy0 * s, wx1 * s, wy1 * s), fill=(0, 0, 0, 0))
        md.line((((wx0 + wx1) / 2) * s, wy0 * s, ((wx0 + wx1) / 2) * s, wy1 * s), fill=dark,
                width=max(int(6 * s), 2))  # fmt: skip
        md.line((wx0 * s, ((wy0 + wy1) / 2) * s, wx1 * s, ((wy0 + wy1) / 2) * s), fill=dark,
                width=max(int(6 * s), 2))  # fmt: skip
        _poly(md, [(0, H * 0.72), (W, H * 0.72), (W, H), (0, H)], (17, 17, 20, 255))
        _poly(md, [(wx0, H * 0.72), (wx1, H * 0.72), (wx1 - 250, H), (wx0 - 380, H)],
              (176, 186, 200, 34))  # fmt: skip
        cx = W * 0.3
        nd.rectangle(((cx - 46) * s, H * 0.5 * s, (cx + 46) * s, H * 0.72 * s), fill=darker)
        nd.rectangle(((cx - 54) * s, H * 0.36 * s, (cx - 44) * s, H * 0.8 * s), fill=darker)
        nd.rectangle(((cx + 44) * s, H * 0.6 * s, (cx + 54) * s, H * 0.8 * s), fill=darker)
        nd.rectangle(((cx - 54) * s, H * 0.6 * s, (cx + 54) * s, H * 0.63 * s), fill=darker)
    return far, mid, near


def draw_atmosphere(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    """A drawn place in three sliding layers, with light and floating dust."""
    place = str(beat.get("place") or "room")
    if place not in PLACES:
        place = "room"
    seed = int(beat.get("seed") or 0)
    key = ("plate", place, seed, o.accent())
    if key not in scene.cache:
        scene.cache[key] = _plate(place, seed, o.accent())
    far, mid, near = scene.cache[key]
    seconds = max(float(beat.get("seconds") or 5.0), 1.0)
    p = o._ease_io(t / seconds)
    direction = -1 if seed % 2 else 1

    def slid(layer: Image.Image, zoom: float, shift: float) -> Image.Image:
        return o._camera(layer, zoom, 0.5 + direction * shift * (p - 0.5), 0.5)

    canvas = slid(far, 1.04 + 0.02 * p, 0.01)
    moved = slid(mid, 1.06 + 0.05 * p, 0.03)
    canvas.paste(moved, (0, 0), moved)
    flicker = 1.0 + 0.03 * math.sin(t * 2.3 + seed)
    canvas = ImageEnhance.Brightness(canvas).enhance(flicker)
    particles(canvas, seed + 5, t, count=60, colour=(240, 226, 196), depth=1.1)
    front = slid(near, 1.1 + 0.1 * p, 0.07)
    canvas.paste(front, (0, 0), front)
    frame.paste(canvas)
    label = str(beat.get("label") or "")
    if label:
        pen = o._Pen(frame)
        shown, _ = o._typed(o._spaced(label)[:48], t - 0.6, cps=30)
        pen.rectangle((64, H - 132, 67, H - 112), fill=o.accent())
        pen.text((78, H - 131), shown, font=o._font(o._MONO_BOLD, 15), fill=o.WHITE)


DRAW = {
    "network": draw_network,
    "versions": draw_versions,
    "countdown": draw_countdown,
    "redacted": draw_redacted,
    "annotated": draw_annotated,
    "atmosphere": draw_atmosphere,
}
# Kinds that are words on a ground (they count toward the share of text on screen).
KINDS = tuple(DRAW)
