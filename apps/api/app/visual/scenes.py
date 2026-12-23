"""Composed picture scenes drawn from the reference films: the evidence board and the
torn-paper collage.

Both are single 2.5D shots built from the film's own sourced pictures. The camera
moves for the whole shot, and the pictures arrive one at a time: prints drop onto the
board and red string runs from pin to pin, or a torn sheet of paper slides over the
back picture and a second picture lands on it. They follow the rules in the cinema
reference: a lit backdrop rather than flat black, one accent colour, every element
revealed in turn, and no shot standing still.
"""

from __future__ import annotations

import random
from functools import lru_cache
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from app.visual import faces
from app.visual import origins as o

PAPER = (236, 232, 222)
# (centre x, centre y, print width) as shares of the board, and the print's tilt.
_LAYOUTS = {
    1: [(0.50, 0.48, 0.40, -3)],
    2: [(0.34, 0.47, 0.31, -4), (0.67, 0.53, 0.27, 5)],
    3: [(0.30, 0.40, 0.27, -5), (0.69, 0.37, 0.24, 4), (0.52, 0.71, 0.24, -2)],
    4: [(0.28, 0.37, 0.25, -5), (0.70, 0.33, 0.22, 4), (0.33, 0.73, 0.21, 3),
        (0.71, 0.71, 0.23, -4)],
}  # fmt: skip
BOARD_OVER = 1.18  # the board is larger than the frame so the camera can travel


def _ease(v: float) -> float:
    v = min(max(v, 0.0), 1.0)
    return 1 - (1 - v) ** 3


def _ease_io(v: float) -> float:
    v = min(max(v, 0.0), 1.0)
    return v * v * (3 - 2 * v)


@lru_cache(maxsize=2)
def _board(width: int, height: int) -> Image.Image:
    """A dark cork board under a pool of light, with fibre texture and a soft vignette."""
    rng = np.random.default_rng(11)
    noise = rng.normal(0.0, 1.0, (height // 4, width // 4)).astype(np.float32)
    fibre = Image.fromarray(((noise * 22) + 128).clip(0, 255).astype(np.uint8), "L")
    fibre = fibre.filter(ImageFilter.GaussianBlur(0.8)).resize((width, height), Image.BILINEAR)
    grain = (np.asarray(fibre, dtype=np.float32) - 128.0) / 128.0
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
    dx, dy = (xs / width - 0.5) / 0.62, (ys / height - 0.42) / 0.55
    light = np.clip(1.0 - (dx * dx + dy * dy), 0.0, 1.0) ** 1.4
    level = 0.32 + 0.68 * light
    base = np.array([58, 44, 33], dtype=np.float32)
    rgb = base[None, None, :] * level[..., None] * (1.0 + 0.16 * grain[..., None])
    return Image.fromarray(rgb.clip(0, 255).astype(np.uint8), "RGB")


def _print(scene: Any, path: str, width: int, tilt: float) -> Image.Image | None:
    """A picture as a bordered print, tilted, with its pin hole at the top (RGBA)."""
    key = ("board_print", path, width, tilt)
    if key in scene.cache:
        return scene.cache[key]
    height = int(width * 0.74)
    picture = o.prepare_photo(path, (width, height), scene.palette)
    if picture is None:
        scene.cache[key] = None
        return None
    border = max(width // 22, 4)
    sheet = Image.new("RGBA", (width + border * 2, height + border * 5), PAPER + (255,))
    sheet.paste(picture, (border, border))
    printed = sheet.rotate(tilt, resample=Image.BICUBIC, expand=True)
    scene.cache[key] = printed
    return printed


def _shadow(image: Image.Image, blur: int) -> Image.Image:
    alpha = image.getchannel("A").filter(ImageFilter.GaussianBlur(max(blur, 1)))
    shade = Image.new("RGBA", image.size, (0, 0, 0, 0))
    shade.putalpha(alpha.point(lambda a: int(a * 0.62)))
    return shade


def _string(draw: ImageDraw.ImageDraw, a: tuple[float, float], b: tuple[float, float],
            share: float, width: int, colour: tuple[int, int, int]) -> None:  # fmt: skip
    """Red string from pin ``a`` towards pin ``b``, sagging a little, drawn to ``share``."""
    if share <= 0:
        return
    sag = 0.05 * float(np.hypot(b[0] - a[0], b[1] - a[1]))
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + sag)
    steps = 24
    points = []
    for i in range(int(steps * share) + 1):
        u = i / steps
        x = (1 - u) ** 2 * a[0] + 2 * (1 - u) * u * mid[0] + u * u * b[0]
        y = (1 - u) ** 2 * a[1] + 2 * (1 - u) * u * mid[1] + u * u * b[1]
        points.append((x, y))
    if len(points) > 1:
        draw.line(points, fill=colour, width=width, joint="curve")


def draw_evidence_board(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    """Two to four of the film's pictures pinned to a board and joined by red string.

    The prints land one after another; each string runs once both of its prints are up;
    the camera pushes in and drifts towards the lead print for the whole shot.
    """
    images = [str(p) for p in beat.get("images") or []][:4]
    if not images:
        return
    seconds = max(float(beat.get("seconds") or 5.0), 1.0)
    bw, bh = int(o.WIDTH * BOARD_OVER), int(o.HEIGHT * BOARD_OVER)
    board = _board(bw, bh).copy()
    layout = _LAYOUTS[len(images)]
    # Prints arrive over the first 55 % of the shot, the lead print first.
    gap = min(0.9, seconds * 0.55 / len(images))
    pins: list[tuple[float, float]] = []
    landed: list[float] = []
    for number, (path, (cx, cy, share, tilt)) in enumerate(zip(images, layout, strict=False)):
        printed = _print(scene, path, int(bw * share), tilt)
        if printed is None:
            continue
        p = _ease((t - 0.15 - number * gap) / 0.45)
        landed.append(p)
        x, y = cx * bw, cy * bh
        pins.append((x, y - printed.height * 0.44))
        if p <= 0:
            continue
        size = 1.0 + 0.22 * (1 - p)  # dropped from above the board
        shown = printed if size == 1.0 else printed.resize(
            (int(printed.width * size), int(printed.height * size)), Image.BILINEAR
        )  # fmt: skip
        if p < 1:
            alpha = shown.getchannel("A").point(lambda a, p=p: int(a * p))
            shown = shown.copy()
            shown.putalpha(alpha)
        lift = int(o._px(4 + 18 * (1 - p)))
        left, top = int(x - shown.width / 2), int(y - shown.height / 2)
        board.paste(_shadow(shown, lift), (left + lift, top + lift), _shadow(shown, lift))
        board.paste(shown, (left, top), shown)
    draw = ImageDraw.Draw(board)
    red = o._ACCENT[0] if o._ACCENT[0] != o.AMBER else o.RED
    for number in range(1, len(pins)):
        both = min(landed[number - 1], landed[number])
        start = 0.15 + number * gap + 0.35
        _string(draw, pins[number - 1], pins[number], _ease((t - start) / 0.5) * (both >= 1),
                max(o._px(2.2), 2), red)  # fmt: skip
    if len(pins) >= 3:
        start = 0.15 + len(pins) * gap + 0.2
        _string(draw, pins[-1], pins[0], _ease((t - start) / 0.6), max(o._px(2.2), 2), red)
    for number, pin in enumerate(pins):
        if landed[number] >= 1:
            r = o._px(7)
            draw.ellipse((pin[0] - r, pin[1] - r, pin[0] + r, pin[1] + r), fill=red)
            draw.ellipse((pin[0] - r * 0.4, pin[1] - r * 0.6, pin[0], pin[1] - r * 0.1),
                         fill=(255, 190, 180))  # fmt: skip
    # Camera: push from the whole board to the frame, drifting towards the lead print.
    p = _ease_io(t / seconds)
    zoom = 1.0 + 0.12 * p
    window = (o.WIDTH * 1.12 / zoom, o.HEIGHT * 1.12 / zoom)
    lead = (layout[0][0] * bw, layout[0][1] * bh)
    cx = bw / 2 + (lead[0] - bw / 2) * 0.22 * p
    cy = bh / 2 + (lead[1] - bh / 2) * 0.22 * p
    left = min(max(cx - window[0] / 2, 0), bw - window[0])
    top = min(max(cy - window[1] / 2, 0), bh - window[1])
    shot = board.resize((o.WIDTH, o.HEIGHT), Image.BILINEAR,
                        box=(left, top, left + window[0], top + window[1]))  # fmt: skip
    appear = _ease(t / 0.35)
    frame.paste(Image.blend(frame, shot, appear) if appear < 1 else shot, (0, 0))
    frame.paste(o._caption_shade(), (0, 0), o._caption_shade_mask())


def _torn_mask(size: tuple[int, int], seed: int, depth: float, edges: str = "lrtb") -> Image.Image:
    """A mask of the given size whose chosen edges are torn (jagged, uneven paper)."""
    w, h = size
    rng = random.Random(seed)
    d = max(depth, 2.0)

    def run(length: int) -> list[float]:
        steps = max(length // max(int(d * 0.9), 3), 8)
        values, level = [], 0.5
        for _ in range(steps + 1):
            level = min(max(level + rng.uniform(-0.45, 0.45), 0.0), 1.0)
            values.append(level * d)
        return values

    points: list[tuple[float, float]] = []
    top = run(w) if "t" in edges else [0.0] * 9
    points += [(w * i / (len(top) - 1), top[i]) for i in range(len(top))]
    right = run(h) if "r" in edges else [0.0] * 9
    points += [(w - 1 - right[i], h * i / (len(right) - 1)) for i in range(len(right))]
    bottom = run(w) if "b" in edges else [0.0] * 9
    points += [(w * (1 - i / (len(bottom) - 1)), h - 1 - bottom[i]) for i in range(len(bottom))]
    left = run(h) if "l" in edges else [0.0] * 9
    points += [(left[i], h * (1 - i / (len(left) - 1))) for i in range(len(left))]
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).polygon(points, fill=255)
    return mask


def _paper(scene: Any, size: tuple[int, int]) -> Image.Image:
    key = ("collage_paper", size)
    if key not in scene.cache:
        rng = np.random.default_rng(5)
        noise = rng.normal(0.0, 1.0, (size[1] // 3, size[0] // 3)).astype(np.float32)
        fibre = Image.fromarray(((noise * 10) + 128).clip(0, 255).astype(np.uint8), "L")
        fibre = fibre.resize(size, Image.BILINEAR)
        tone = (np.asarray(fibre, dtype=np.float32) - 128.0) / 128.0
        rgb = np.array(PAPER, dtype=np.float32)[None, None, :] * (1 + 0.05 * tone[..., None])
        sheet = Image.fromarray(rgb.clip(0, 255).astype(np.uint8), "RGB").convert("RGBA")
        sheet.putalpha(_torn_mask(size, 3, o._px(14), "l"))
        scene.cache[key] = sheet
    return scene.cache[key]


def draw_collage(scene: Any, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    """A torn-paper collage: the camera pushes on one picture, a sheet of torn paper
    slides over its right side, and a second picture with torn edges lands on the paper
    under a strip of red tape."""
    images = [str(p) for p in beat.get("images") or []]
    if not images:
        return
    seconds = max(float(beat.get("seconds") or 5.0), 1.0)
    p = _ease_io(t / seconds)
    over = 1.12
    key = ("collage_back", images[0])
    if key not in scene.cache:
        scene.cache[key] = o.prepare_photo(
            images[0], (int(o.WIDTH * over), int(o.HEIGHT * over)), scene.palette
        )
    back = scene.cache[key]
    if back is None:
        return
    zoom = 1.0 + (over - 1.0) * p
    w, h = back.width / zoom, back.height / zoom
    left, top = (back.width - w) * 0.35, (back.height - h) * 0.45
    shot = back.resize((o.WIDTH, o.HEIGHT), Image.BILINEAR, box=(left, top, left + w, top + h))
    slide = _ease((t - 0.35) / 0.7)
    # The paper covers the right half: the picture moves left so its face stays clear.
    face = faces.face_x(images[0], (o.WIDTH, o.HEIGHT))
    if face is not None and len(images) > 1:
        away = int(o.WIDTH * min(0.45, max(0.0, face - 0.24)) * slide * slide)
        shot.paste(shot.crop((away, 0, o.WIDTH, o.HEIGHT)), (0, 0))
    shot = ImageEnhance.Brightness(shot).enhance(1.0 - 0.3 * slide)
    canvas = shot.convert("RGBA")
    # The paper: a tall sheet torn down its left edge, sliding in from the right.
    paper_size = (int(o.WIDTH * 0.56), int(o.HEIGHT * 1.3))
    sheet = _paper(scene, paper_size).rotate(-4, resample=Image.BICUBIC, expand=True)
    drift = o._px(16) * p  # the paper sits nearer the lens than the back picture
    x = int(o.WIDTH * (1.02 - 0.55 * slide) - drift)
    y = int(-o.HEIGHT * 0.15)
    if slide > 0:
        canvas.alpha_composite(_shadow(sheet, o._px(10)), (x - o._px(8), y + o._px(6)))
        canvas.alpha_composite(sheet, (x, y))
    if len(images) > 1:
        size = (int(o.WIDTH * 0.36), int(o.HEIGHT * 0.44))
        key = ("collage_front", images[1], size)
        if key not in scene.cache:
            picture = o.prepare_photo(images[1], size, scene.palette)
            if picture is not None:
                picture = picture.convert("RGBA")
                picture.putalpha(_torn_mask(size, 9, o._px(9)))
                picture = picture.rotate(3, resample=Image.BICUBIC, expand=True)
            scene.cache[key] = picture
        front = scene.cache[key]
        land = _ease((t - 0.95) / 0.5)
        if front is not None and land > 0:
            scale = 1.0 + 0.12 * (1 - land)
            shown = front.resize((int(front.width * scale), int(front.height * scale)),
                                 Image.BILINEAR)  # fmt: skip
            if land < 1:
                shown.putalpha(shown.getchannel("A").point(lambda a: int(a * land)))
            cx = x + o.WIDTH * 0.30 - o._px(6) * p
            cy = o.HEIGHT * 0.44
            pos = (int(cx - shown.width / 2), int(cy - shown.height / 2))
            canvas.alpha_composite(_shadow(shown, o._px(8)), (pos[0] + o._px(6), pos[1] + o._px(8)))
            canvas.alpha_composite(shown, pos)
            if land >= 1:
                red = o._ACCENT[0] if o._ACCENT[0] != o.AMBER else o.RED
                tape = Image.new("RGBA", (o._px(120), o._px(28)), red + (200,))
                tape = tape.rotate(-28, resample=Image.BICUBIC, expand=True)
                canvas.alpha_composite(tape, (pos[0] - o._px(30), pos[1] - o._px(8)))
    shot = canvas.convert("RGB")
    appear = _ease(t / 0.35)
    frame.paste(Image.blend(frame, shot, appear) if appear < 1 else shot, (0, 0))
    frame.paste(o._caption_shade(), (0, 0), o._caption_shade_mask())


DRAW = {"evidence_board": draw_evidence_board, "collage": draw_collage}
