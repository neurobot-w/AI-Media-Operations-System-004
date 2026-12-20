"""Designed thumbnails: a composed picture with one idea, not a frame with words on it.

Nine designs, each built from the film's own pictures and words:

``spotlight``  The subject cut out large on one side, lit against a second picture that
               glows in the film's accent colour, under a dark sky. One short word.
``board``      An evidence board: pinned prints of the film's pictures on cork, red
               string between the pins, a newspaper clipping with the title and one word
               on a torn strip of red tape.
``monument``   One enormous white word above the subject, who stands in a pool of the
               accent colour on a dark ground.
``versus``     Two pictures set as tilted, glossy tiles, each with a coloured speech tag
               naming it: for films that compare two people, places or versions.
``torn``       A paper poster ripped open across the subject's eyes.
``figure``     The story's own number ("$40 MILLION", "5 YEARS") set enormous beside the
               subject, with what it counts underneath: for films about money or scale.
``circled``    A black-and-white evidence photograph with a hand-drawn ring round the
               subject and two stacked words beside it.
``split``      Two words that pull against each other, one white and one in the accent,
               either side of a cone of light falling on the picture.
``quote``      A line somebody says in the film, in quotation marks, over the speaker.

Which three a film is offered is decided by the film (``plan``): a number in the story
brings ``figure``, a named person ``monument``, a comparison ``versus``, a spoken line
``quote``; the rest rotate by title, so two films in a row do not look alike.

Each is drawn at 1280x720 for the long video and 1080x1920 for Shorts. Pictures are
cut out with a background estimate taken from the picture's edges (no model download);
when that fails the subject keeps its frame and gets a soft glow edge instead.
"""

from __future__ import annotations

import math
import random
import zlib
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

_FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
_SYSTEM = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)

# Accent colours by genre: one strong colour, one supporting.
PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "true_crime": {"accent": (226, 30, 38), "second": (255, 176, 32), "sky": (8, 10, 18)},
    "history": {"accent": (232, 124, 28), "second": (226, 30, 38), "sky": (14, 10, 8)},
    "science": {"accent": (28, 196, 255), "second": (255, 60, 150), "sky": (4, 10, 22)},
    "technology": {"accent": (40, 220, 160), "second": (255, 60, 90), "sky": (4, 12, 14)},
    "business": {"accent": (255, 196, 0), "second": (226, 30, 38), "sky": (10, 10, 12)},
    "disaster": {"accent": (255, 106, 0), "second": (226, 30, 38), "sky": (12, 8, 6)},
    "mystery": {"accent": (226, 30, 38), "second": (120, 90, 255), "sky": (6, 8, 16)},
    "war": {"accent": (214, 40, 32), "second": (232, 170, 40), "sky": (10, 10, 8)},
    "biography": {"accent": (255, 150, 40), "second": (40, 170, 255), "sky": (12, 10, 10)},
    "nature": {"accent": (90, 210, 90), "second": (255, 196, 0), "sky": (6, 14, 10)},
}
DEFAULT_PALETTE = PALETTES["true_crime"]
DESIGNS = (
    "spotlight", "board", "monument", "versus", "torn", "figure", "circled", "split", "quote",
)  # fmt: skip
WHITE = (250, 248, 242)


def palette_for(genre: str | None, variant: int = 0) -> dict[str, tuple[int, int, int]]:
    """The genre's colours. Every third film leads with the supporting colour instead, so
    a run of films in one genre is not a run of identical red thumbnails."""
    colours = PALETTES.get(str(genre or ""), DEFAULT_PALETTE)
    if variant % 3 == 2:
        return {**colours, "accent": colours["second"], "second": colours["accent"]}
    return colours


def film_seed(title: str) -> int:
    """A number that belongs to this film: the same title always draws the same way."""
    return zlib.crc32(" ".join(title.lower().split()).encode()) % 9973


def font(size: int, face: str = "Anton-Regular.ttf") -> Any:
    for candidate in (str(_FONTS / face), *_SYSTEM):
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size=max(size, 8))
    return ImageFont.load_default(size=max(size, 8))


# ---------------------------------------------------------------- picture handling


def cutout(picture: Image.Image) -> tuple[Image.Image, bool]:
    """The picture with its background made transparent, and whether that worked.

    The background colour is the median of the picture's border; pixels far from it, in
    the region joined to the centre, are the subject. Portraits on plain studio or sky
    grounds separate well; busy scenes do not, and keep a soft oval instead.
    """
    rgb = picture.convert("RGB")
    small = rgb.copy()
    small.thumbnail((320, 320))
    a = np.asarray(small).astype(np.float32)
    h, w, _ = a.shape
    border = np.concatenate([a[:4].reshape(-1, 3), a[-4:].reshape(-1, 3),
                             a[:, :4].reshape(-1, 3), a[:, -4:].reshape(-1, 3)])  # fmt: skip
    ground = np.median(border, axis=0)
    spread = float(np.median(np.abs(border - ground).sum(axis=1)))
    distance = np.abs(a - ground).sum(axis=2)
    threshold = max(60.0, spread * 3.0)
    # Background is only what is close to the ground colour AND joined to the border, so
    # skin or clothing that happens to match the ground inside the subject stays solid.
    ground_like = Image.fromarray(((distance <= threshold) * 255).astype(np.uint8), "L")
    ground_like = ground_like.filter(ImageFilter.MedianFilter(5))
    padded = ImageOps.expand(ground_like, border=1, fill=255)
    ImageDraw.floodfill(padded, (0, 0), 128)
    outside = np.asarray(padded)[1:-1, 1:-1] == 128
    image = Image.fromarray(((~outside) * 255).astype(np.uint8), "L")
    image = image.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
    # Close the channels the ground cut into the subject (a dark suit on a dark wall), so
    # the glow behind it does not show through the figure.
    image = image.filter(ImageFilter.MaxFilter(15)).filter(ImageFilter.MinFilter(15))
    coverage = np.asarray(image).mean() / 255
    edge_noise = spread > 70  # a busy border means no plain ground to key out
    ok = 0.12 < coverage < 0.82 and not edge_noise
    if not ok:
        image = Image.new("L", (w, h), 0)
        ImageDraw.Draw(image).ellipse((w * 0.08, h * 0.04, w * 0.92, h * 1.25), fill=255)
        image = image.filter(ImageFilter.GaussianBlur(min(w, h) // 14))
    else:
        image = image.filter(ImageFilter.GaussianBlur(1.2))
    alpha = image.resize(rgb.size, Image.LANCZOS)
    out = rgb.convert("RGBA")
    out.putalpha(alpha)
    return out, ok


def _grade(picture: Image.Image, *, contrast: float = 1.25, colour: float = 1.15) -> Image.Image:
    picture = ImageEnhance.Contrast(picture).enhance(contrast)
    return ImageEnhance.Color(picture).enhance(colour)


def _tint(picture: Image.Image, colour: tuple[int, int, int], dark: float = 0.0) -> Image.Image:
    """Duotone: shadows near black, highlights in ``colour``."""
    grey = ImageOps.autocontrast(picture.convert("L"), cutoff=2)
    lift = tuple(int(c * (1 - dark)) for c in colour)
    return ImageOps.colorize(grey, black=(4, 4, 8), white=lift, mid=tuple(c // 2 for c in lift))


def _glow(layer: Image.Image, colour: tuple[int, int, int], radius: int) -> Image.Image:
    alpha = layer.getchannel("A").filter(ImageFilter.MaxFilter(3))
    halo = Image.new("RGBA", layer.size, (*colour, 0))
    halo.putalpha(alpha.filter(ImageFilter.GaussianBlur(radius)))
    return halo


def _shadow(layer: Image.Image, radius: int, strength: int = 200) -> Image.Image:
    alpha = layer.getchannel("A").point(lambda v: v * strength // 255)
    shade = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    shade.putalpha(alpha.filter(ImageFilter.GaussianBlur(radius)))
    return shade


def _sky(size: tuple[int, int], colour: tuple[int, int, int],
         glow: tuple[int, int, int], at: tuple[float, float]) -> Image.Image:  # fmt: skip
    """A dark ground with one soft pool of coloured light."""
    w, h = size
    base = Image.new("RGB", size, colour)
    pool = Image.new("L", (w // 4, h // 4), 0)
    cx, cy = at[0] * w / 4, at[1] * h / 4
    r = max(w, h) / 4 * 0.42
    ImageDraw.Draw(pool).ellipse((cx - r, cy - r * 0.8, cx + r, cy + r * 0.8), fill=170)
    pool = pool.filter(ImageFilter.GaussianBlur(max(w, h) / 4 * 0.12)).resize(size)
    return Image.composite(Image.new("RGB", size, glow), base, pool)


def _grain(image: Image.Image, amount: int, seed: int) -> Image.Image:
    rng = np.random.default_rng(seed)
    a = np.asarray(image).astype(np.int16)
    noise = rng.normal(0, amount, a.shape[:2])[..., None]
    return Image.fromarray(np.clip(a + noise, 0, 255).astype(np.uint8))


def _fit(fnt_size: int, text: str, max_w: int, face: str = "Anton-Regular.ttf") -> Any:
    size = fnt_size
    while size > 12:
        f = font(size, face)
        box = f.getbbox(text)
        if box[2] - box[0] <= max_w:
            return f
        size = int(size * 0.92)
    return font(size, face)


def _text_layer(
    text: str, fnt: Any, fill: tuple[int, int, int], *,
    stroke: int = 0, stroke_fill: tuple[int, int, int] = (0, 0, 0),
) -> Image.Image:  # fmt: skip
    box = fnt.getbbox(text, stroke_width=stroke)
    layer = Image.new("RGBA", (box[2] - box[0] + 4, box[3] - box[1] + 4), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((-box[0] + 2, -box[1] + 2), text, font=fnt, fill=(*fill, 255),
                               stroke_width=stroke, stroke_fill=(*stroke_fill, 255))  # fmt: skip
    return layer


def _paste(base: Image.Image, layer: Image.Image, at: tuple[int, int]) -> None:
    base.paste(layer, (int(at[0]), int(at[1])), layer)


def _fit_picture(
    picture: Image.Image, box: tuple[int, int], focus: tuple[float, float] = (0.5, 0.4)
) -> Image.Image:  # noqa: E501
    return ImageOps.fit(picture.convert("RGB"), box, Image.LANCZOS, centering=focus)


# ---------------------------------------------------------------- the designs


def spotlight(  # noqa: PLR0913
    subject: Image.Image, backdrop: Image.Image | None, word: str,
    size: tuple[int, int], colours: dict[str, Any], seed: int,
) -> Image.Image:  # fmt: skip
    w, h = size
    tall = h > w
    accent = colours["accent"]
    image = _sky(size, colours["sky"], tuple(c // 3 for c in accent),
                 (0.7, 0.45) if not tall else (0.5, 0.3))  # fmt: skip
    if backdrop is not None:
        box = (int(w * 0.62), int(h * 0.78)) if not tall else (w, int(h * 0.48))
        soft = _fit_picture(backdrop, box, (0.5, 0.5)).filter(
            ImageFilter.GaussianBlur(w // 400 + 1)
        )
        lit = _tint(soft, accent, 0.15)
        fade = Image.new("L", (box[0] // 4, box[1] // 4), 0)
        ImageDraw.Draw(fade).ellipse((box[0] * 0.06, box[1] * 0.02, box[0] * 0.24, box[1] * 0.24),
                                     fill=235)  # fmt: skip
        fade = fade.filter(ImageFilter.GaussianBlur(min(box) / 4 * 0.12)).resize(box)
        at = (w - box[0], int(h * 0.04)) if not tall else (0, int(h * 0.04))
        image.paste(lit, at, fade)
    cut, _ = cutout(_grade(subject))
    target_h = int(h * (0.96 if not tall else 0.62))
    cut = cut.resize((max(int(cut.width * target_h / cut.height), 1), target_h), Image.LANCZOS)
    if cut.width > w * (0.55 if not tall else 0.95):
        scale = w * (0.55 if not tall else 0.95) / cut.width
        cut = cut.resize((int(cut.width * scale), int(cut.height * scale)), Image.LANCZOS)
    at = (int(-w * 0.01), h - cut.height) if not tall else ((w - cut.width) // 2, h - cut.height)
    rim = _glow(cut, accent, max(w // 70, 8))
    _paste(image, _shadow(cut, w // 60), (at[0] + w // 80, at[1]))
    _paste(image, rim, at)
    _paste(image, cut, at)
    if word:
        fnt = _fit(int(h * (0.26 if not tall else 0.12)), word,
                   int(w * (0.44 if not tall else 0.9)))  # fmt: skip
        layer = _text_layer(word, fnt, WHITE)
        glow = _glow(layer, accent, max(w // 90, 6))
        pos = ((w - layer.width - int(w * 0.04), h - layer.height - int(h * 0.08)) if not tall
               else ((w - layer.width) // 2, int(h * 0.06)))  # fmt: skip
        _paste(image, _shadow(layer, w // 120), (pos[0] + 6, pos[1] + 8))
        _paste(image, glow, pos)
        _paste(image, layer, pos)
    return _grain(image, 7, seed)


def _cork(size: tuple[int, int], seed: int) -> Image.Image:
    rng = np.random.default_rng(seed)
    w, h = size
    base = np.zeros((h, w, 3), np.float32)
    base[...] = (150, 104, 62)
    speck = rng.normal(0, 1, (h // 3 + 1, w // 3 + 1))
    speck = np.kron(speck, np.ones((3, 3)))[:h, :w]
    fine = rng.normal(0, 1, (h, w))
    tone = speck * 16 + fine * 9
    base += tone[..., None] * np.array([1.0, 0.8, 0.6])
    dark = rng.random((h, w)) > 0.985
    base[dark] *= 0.55
    image = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))
    vignette = Image.new("L", size, 0)
    ImageDraw.Draw(vignette).ellipse((-w * 0.2, -h * 0.25, w * 1.2, h * 1.25), fill=255)
    vignette = vignette.filter(ImageFilter.GaussianBlur(max(w, h) // 8))
    return Image.composite(image, Image.new("RGB", size, (30, 18, 10)), vignette)


def _print(picture: Image.Image, box: tuple[int, int], angle: float,
           *, mono: bool = True) -> Image.Image:  # fmt: skip
    """A photo print with a white border, slightly rotated, with its shadow."""
    inner = _fit_picture(picture, (box[0] - box[0] // 10, box[1] - box[0] // 7), (0.5, 0.35))
    if mono:
        inner = ImageOps.grayscale(inner).convert("RGB")
        inner = ImageEnhance.Contrast(inner).enhance(1.3)
    card = Image.new("RGBA", box, (244, 240, 230, 255))
    card.paste(inner, (box[0] // 20, box[0] // 20))
    card = card.rotate(angle, resample=Image.BICUBIC, expand=True)
    return card


def _pin(
    draw: ImageDraw.ImageDraw, x: float, y: float, r: int, colour: tuple[int, int, int]
) -> None:  # noqa: E501
    draw.ellipse((x - r + 3, y - r + 5, x + r + 3, y + r + 5), fill=(20, 12, 8))
    draw.ellipse((x - r, y - r, x + r, y + r), fill=colour)
    draw.ellipse((x - r * 0.45, y - r * 0.6, x - r * 0.05, y - r * 0.2), fill=(255, 220, 220))


def _string(draw: ImageDraw.ImageDraw, a: tuple[float, float], b: tuple[float, float],
            width: int, colour: tuple[int, int, int]) -> None:  # fmt: skip
    sag = math.dist(a, b) * 0.06
    points = []
    for k in range(25):
        t = k / 24
        points.append(
            (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t + sag * math.sin(math.pi * t))
        )  # noqa: E501
    draw.line([(x + 2, y + 4) for x, y in points], fill=(30, 10, 6), width=width)
    draw.line(points, fill=colour, width=width, joint="curve")


def _clipping(text: str, box: tuple[int, int], angle: float, seed: int) -> Image.Image:
    rng = random.Random(seed)
    paper = Image.new("RGBA", box, (232, 226, 206, 255))
    draw = ImageDraw.Draw(paper)
    head = _fit(int(box[1] * 0.2), text.upper()[:28], int(box[0] * 0.9), "SpecialElite-Regular.ttf")
    draw.text((box[0] * 0.05, box[1] * 0.06), text.upper()[:28], font=head, fill=(24, 22, 20))
    y = box[1] * 0.38
    while y < box[1] * 0.92:
        length = box[0] * rng.uniform(0.55, 0.9)
        draw.line([(box[0] * 0.05, y), (box[0] * 0.05 + length, y)], fill=(120, 116, 104),
                  width=max(box[1] // 40, 2))  # fmt: skip
        y += box[1] * 0.09
    # Torn bottom edge.
    edge = [(0, box[1])]
    for k in range(0, box[0] + 10, 10):
        edge.append((k, box[1] - rng.uniform(0, box[1] * 0.06)))
    edge.append((box[0], box[1]))
    draw.polygon(edge, fill=(0, 0, 0, 0))
    return paper.rotate(angle, resample=Image.BICUBIC, expand=True)


def _tape(
    word: str, height: int, colour: tuple[int, int, int], angle: float, seed: int
) -> Image.Image:  # noqa: E501
    """A torn strip of coloured tape with a word printed on it."""
    fnt = font(int(height * 0.78))
    tb = fnt.getbbox(word)
    w = tb[2] - tb[0] + height
    strip = Image.new("RGBA", (w, height), (*colour, 255))
    draw = ImageDraw.Draw(strip)
    rng = random.Random(seed)
    for side in (0, w):
        pts = [(side, 0)]
        for y in range(0, height + 6, 6):
            pts.append((side + (rng.uniform(0, height * 0.12) * (1 if side == 0 else -1)), y))
        pts.append((side, height))
        draw.polygon(pts, fill=(0, 0, 0, 0))
    draw.text(((w - (tb[2] - tb[0])) / 2 - tb[0], (height - (tb[3] - tb[1])) / 2 - tb[1]), word,
              font=fnt, fill=(*WHITE, 255))  # fmt: skip
    return strip.rotate(angle, resample=Image.BICUBIC, expand=True)


def board(pictures: list[Image.Image], word: str, title: str, size: tuple[int, int],
          colours: dict[str, Any], seed: int) -> Image.Image:  # fmt: skip
    w, h = size
    tall = h > w
    rng = random.Random(seed)
    image = _cork(size, seed)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    unit = min(w, h)
    centre = (w * 0.5, h * (0.42 if not tall else 0.4))
    main_box = (int(unit * 0.5), int(unit * 0.6))
    spots = ([(0.15, 0.27), (0.84, 0.25), (0.14, 0.76), (0.86, 0.72)] if not tall
             else [(0.22, 0.13), (0.78, 0.15), (0.2, 0.68), (0.8, 0.66)])  # fmt: skip
    pins: list[tuple[float, float]] = []
    others = pictures[1:5] or pictures[:1]
    for index, (fx, fy) in enumerate(spots):
        if index < len(others):
            card = _print(others[index], (int(unit * 0.3), int(unit * 0.36)), rng.uniform(-9, 9))
        else:
            card = _clipping(
                title, (int(unit * 0.38), int(unit * 0.24)), rng.uniform(-7, 7), seed + index
            )  # noqa: E501
        x, y = w * fx - card.width / 2, h * fy - card.height / 2
        _paste(layer, _shadow(card, unit // 60, 170), (x + unit // 70, y + unit // 50))
        _paste(layer, card, (x, y))
        pins.append((w * fx, y + unit * 0.03))
    main = _print(pictures[0], main_box, rng.uniform(-3, 3), mono=False)
    mx, my = centre[0] - main.width / 2, centre[1] - main.height / 2
    _paste(layer, _shadow(main, unit // 40, 200), (mx + unit // 50, my + unit // 35))
    _paste(layer, main, (mx, my))
    centre_pin = (centre[0], my + unit * 0.035)
    image.paste(layer, (0, 0), layer)
    draw = ImageDraw.Draw(image)
    for pin in pins:
        _string(draw, centre_pin, pin, max(unit // 220, 3), (200, 16, 24))
    for pin in [*pins, centre_pin]:
        _pin(draw, pin[0], pin[1], max(unit // 60, 7), (210, 20, 28))
    if word:
        tape = _tape(
            word,
            int(unit * (0.2 if not tall else 0.13)),
            colours["accent"],
            rng.uniform(-6, -2),
            seed,
        )  # noqa: E501
        tx = (w - tape.width) / 2
        ty = h * (0.74 if not tall else 0.8) - tape.height / 2
        _paste(image, _shadow(tape, unit // 80, 180), (tx + 6, ty + 10))
        _paste(image, tape, (tx, ty))
    return _grain(image, 6, seed)


def monument(subject: Image.Image, word: str, size: tuple[int, int],
             colours: dict[str, Any], seed: int, mark: str = "") -> Image.Image:  # fmt: skip
    w, h = size
    tall = h > w
    accent = colours["accent"]
    image = _sky(size, colours["sky"], tuple(int(c * 0.55) for c in accent), (0.5, 0.78))
    word = word or "WHY"
    fnt = _fit(int(h * (0.42 if not tall else 0.2)), word, int(w * 0.94))
    text = _text_layer(word, fnt, WHITE)
    tx, ty = (w - text.width) // 2, int(h * (0.05 if not tall else 0.08))
    _paste(image, _shadow(text, w // 100, 160), (tx + 8, ty + 10))
    _paste(image, text, (tx, ty))
    cut, keyed = cutout(_grade(subject, contrast=1.35))
    target_h = int(h * (0.72 if not tall else 0.58))
    cut = cut.resize((max(int(cut.width * target_h / cut.height), 1), target_h), Image.LANCZOS)
    if cut.width > w * 0.7:
        scale = w * 0.7 / cut.width
        cut = cut.resize((int(cut.width * scale), int(cut.height * scale)), Image.LANCZOS)
    cx = (w - cut.width) // 2
    cy = h - cut.height
    # The accent pool the subject stands in: a glossy ellipse with a highlight.
    pool = Image.new("RGBA", size, (0, 0, 0, 0))
    pd = ImageDraw.Draw(pool)
    pr = (w * 0.36, h * (0.1 if not tall else 0.05))
    py = h - pr[1] * 0.7
    pd.ellipse((w / 2 - pr[0], py - pr[1], w / 2 + pr[0], py + pr[1]), fill=(*accent, 230))
    pd.ellipse((w / 2 - pr[0] * 0.6, py - pr[1] * 0.7, w / 2 - pr[0] * 0.1, py - pr[1] * 0.35),
               fill=(255, 255, 255, 70))  # fmt: skip
    image.paste(
        pool.filter(ImageFilter.GaussianBlur(3)), (0, 0), pool.filter(ImageFilter.GaussianBlur(3))
    )  # noqa: E501
    if not keyed:
        cut = _rounded(cut, w // 60)
    _paste(image, _glow(cut, accent, w // 50), (cx, cy))
    _paste(image, cut, (cx, cy))
    if mark:
        mf = font(int(h * 0.06))
        badge = _text_layer(mark[:1].upper(), mf, WHITE)
        _paste(image, badge, (w - badge.width - int(w * 0.03), h - badge.height - int(h * 0.04)))
    return _grain(image, 6, seed)


def _rounded(layer: Image.Image, radius: int) -> Image.Image:
    mask = Image.new("L", layer.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *layer.size), radius=radius, fill=255)
    layer = layer.copy()
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), mask))
    return layer


def _perspective(layer: Image.Image, skew: float) -> Image.Image:
    """Tilt a tile back into the page, like a model on a table."""
    w, h = layer.size
    src = [(0, 0), (w, 0), (w, h), (0, h)]
    dst = [(w * skew, h * skew * 0.6), (w * (1 - skew * 0.3), 0), (w, h), (0, h * (1 - skew * 0.2))]
    matrix = []
    for (x, y), (u, v) in zip(dst, src, strict=True):
        matrix.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        matrix.append([0, 0, 0, x, y, 1, -v * x, -v * y])
    a = np.array(matrix, dtype=np.float64)
    b = np.array(src, dtype=np.float64).reshape(8)
    coeffs = np.linalg.solve(a, b)
    return layer.transform(layer.size, Image.PERSPECTIVE, tuple(coeffs), Image.BICUBIC)


def _tag(text: str, height: int, colour: tuple[int, int, int]) -> Image.Image:
    """A speech-bubble label with a pointer underneath."""
    fnt = font(int(height * 0.62))
    tb = fnt.getbbox(text)
    w = tb[2] - tb[0] + height
    bubble = Image.new("RGBA", (w, int(height * 1.4)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(bubble)
    draw.rounded_rectangle((0, 0, w, height), radius=height // 5, fill=(*colour, 255))
    draw.polygon([(w * 0.42, height - 1), (w * 0.58, height - 1), (w * 0.5, height * 1.38)],
                 fill=(*colour, 255))  # fmt: skip
    draw.text(((w - (tb[2] - tb[0])) / 2 - tb[0], (height - (tb[3] - tb[1])) / 2 - tb[1]), text,
              font=fnt, fill=(*WHITE, 255))  # fmt: skip
    return bubble


def versus(left: Image.Image, right: Image.Image, labels: tuple[str, str],
           size: tuple[int, int], colours: dict[str, Any], seed: int) -> Image.Image:  # fmt: skip
    w, h = size
    tall = h > w
    image = _sky(size, (10, 10, 12), (34, 20, 22), (0.5, 0.6))
    floor = Image.linear_gradient("L").resize(size).point(lambda v: int(v * 0.5))
    image = Image.composite(Image.new("RGB", size, (26, 24, 26)), image, floor)
    slots = (
        [
            ((0.05, 0.2), (0.52, 0.7), colours["accent"]),
            ((0.6, 0.38), (0.34, 0.5), colours["second"]),
        ]  # noqa: E501
        if not tall
        else [
            ((0.08, 0.14), (0.84, 0.36), colours["accent"]),
            ((0.18, 0.58), (0.64, 0.28), colours["second"]),
        ]
    )  # noqa: E501,E128
    for (pos, scale, colour), picture, label in zip(slots, (left, right), labels, strict=True):
        box = (int(w * scale[0]), int(h * scale[1]))
        tile = _tint(_fit_picture(picture, box, (0.5, 0.45)), colour).convert("RGBA")
        gloss = Image.linear_gradient("L").resize(box).point(lambda v: int(max(0, 90 - v * 0.6)))
        tile = Image.composite(Image.new("RGBA", box, (255, 255, 255, 255)), tile, gloss)
        tile = _rounded(tile, unit_radius := max(box[0] // 30, 6))
        tile = _perspective(tile, 0.12)
        x, y = int(w * pos[0]), int(h * pos[1])
        _paste(image, _glow(tile, colour, unit_radius * 3), (x, y))
        _paste(image, _shadow(tile, w // 60), (x + 10, y + 24))
        _paste(image, tile, (x, y))
        if label:
            tag = _tag(label.upper()[:18], int(h * (0.085 if not tall else 0.045)), colour)
            _paste(image, tag, (x + box[0] // 2 - tag.width // 2, y - tag.height * 0.9))
    return _grain(image, 6, seed)


# ---------------------------------------------------------------- choosing a design


def _torn_edge(width: int, depth: int, rng: random.Random) -> list[float]:
    """Offsets along one torn edge of paper: small fibres on a slow wander."""
    out, level = [], 0.5
    for _ in range(width // 6 + 2):
        level = min(max(level + rng.uniform(-0.3, 0.3), 0.0), 1.0)
        out.append(level * depth + rng.uniform(-depth * 0.12, depth * 0.12))
    return out


def torn(subject: Image.Image, word: str, size: tuple[int, int],
         colours: dict[str, Any], seed: int) -> Image.Image:  # fmt: skip
    """A paper poster ripped open across the middle to show the subject's eyes, the
    heavy word on the paper above: the torn-paper reveal of the reference thumbnails."""
    w, h = size
    rng = random.Random(seed)
    accent = colours["accent"]
    # The subject, full frame and graded hard, behind everything.
    top_y, bottom_y = int(h * 0.36), int(h * 0.80)
    band = bottom_y - top_y
    # The subject fills the rip: its upper third (where a face is) sits in the band.
    picture = Image.new("RGB", size, colours["sky"])
    fitted = _fit_picture(_grade(subject, contrast=1.3, colour=1.1), (w, int(band * 1.5)),
                          (0.5, 0.3))  # fmt: skip
    picture.paste(fitted, (0, top_y - int(band * 0.2)))
    # The poster paper: warm off-white with a crumple of light and dark.
    noise = np.random.default_rng(seed).normal(0, 1, (h // 8, w // 8)).astype(np.float32)
    crumple = Image.fromarray(((noise * 40) + 128).clip(0, 255).astype(np.uint8), "L")
    crumple = crumple.filter(ImageFilter.GaussianBlur(1.2)).resize(size, Image.BICUBIC)
    shade = (np.asarray(crumple, dtype=np.float32) - 128) / 128
    base = np.array([232, 228, 218], dtype=np.float32)[None, None, :]
    paper = base * (1 + 0.07 * shade[..., None])
    paper_image = Image.fromarray(paper.clip(0, 255).astype(np.uint8), "RGB")
    # The rip: a band across the frame, its edges torn, a curled white fibre along each.
    depth = max(h // 14, 8)
    top = _torn_edge(w, depth, rng)
    bottom = _torn_edge(w, depth, rng)
    xs = [i * w / (len(top) - 1) for i in range(len(top))]
    hole = Image.new("L", size, 0)
    polygon = [(x, top_y + top[i]) for i, x in enumerate(xs)]
    polygon += [(x, bottom_y - bottom[i]) for i, x in reversed(list(enumerate(xs)))]
    ImageDraw.Draw(hole).polygon(polygon, fill=255)
    rim = hole.filter(ImageFilter.MaxFilter(max(w // 160, 3) | 1))
    paper_mask = ImageOps.invert(hole)
    # Inside the rip, the paper casts a shadow onto the picture near its edges.
    cast = ImageChops.multiply(paper_mask.filter(ImageFilter.GaussianBlur(w // 70)), hole)
    dark = ImageChops.multiply(picture, Image.new("RGB", size, (70, 70, 76)))
    image = Image.composite(dark, picture, cast.point(lambda v: min(255, v * 2)))
    # The paper over everything else, and the white fibre where it tore.
    image = Image.composite(paper_image, image, paper_mask)
    image.paste((250, 249, 244), (0, 0), ImageChops.subtract(rim, hole))
    # The word on the paper: heavy black type with the last letters in the accent.
    word = (word or "WHY").upper()
    fnt = _fit(int(h * 0.27), word, int(w * 0.9))
    text = _text_layer(word, fnt, (18, 18, 20))
    tx, ty = (w - text.width) // 2, max(int(top_y * 0.5 - text.height / 2), int(h * 0.03))
    _paste(image, text, (tx, ty))
    bar = Image.new("RGBA", (int(w * 0.18), max(h // 60, 4)), (*accent, 255))
    _paste(image, bar, ((w - bar.width) // 2, ty + text.height + h // 50))
    # A strip of red tape across one corner of the rip.
    tape = Image.new("RGBA", (int(w * 0.16), int(h * 0.06)), (*accent, 215)).rotate(
        -18, resample=Image.BICUBIC, expand=True
    )
    _paste(image, tape, (int(w * 0.80), int(bottom_y - tape.height * 0.6)))
    return _grain(image, 7, seed)


def _backdrop(picture: Image.Image, size: tuple[int, int], colours: dict[str, Any], *,
              dark: float = 0.45, mono: bool = False,
              focus: tuple[float, float] = (0.5, 0.4)) -> Image.Image:  # fmt: skip
    """The picture filling the frame, graded and darkened so type reads on top of it."""
    fitted = _fit_picture(_grade(picture, contrast=1.3), size, focus)
    if mono:
        fitted = ImageOps.autocontrast(fitted.convert("L"), cutoff=1).convert("RGB")
    return Image.blend(fitted, Image.new("RGB", size, colours["sky"]), dark)


def _fade(
    size: tuple[int, int], box: tuple[float, float, float, float], blur: float
) -> Image.Image:
    """A soft-edged mask: white inside ``box`` (fractions of the frame), black outside."""
    w, h = size
    mask = Image.new("L", (w // 4, h // 4), 0)
    ImageDraw.Draw(mask).rectangle(
        (box[0] * w / 4, box[1] * h / 4, box[2] * w / 4, box[3] * h / 4), fill=255
    )
    return mask.filter(ImageFilter.GaussianBlur(max(w, h) / 4 * blur)).resize(size)


def _stack(lines: list[str], max_w: int, max_h: int, fill: tuple[int, int, int], *,
           second: tuple[int, int, int] | None = None, stroke: int = 0) -> Image.Image:  # fmt: skip
    """Lines of heavy type set flush left, each fitted to the same width."""
    lines = [line for line in lines if line] or ["WHY"]
    each = max_h // len(lines)
    layers = []
    for number, line in enumerate(lines):
        colour = second if second and number == len(lines) - 1 and len(lines) > 1 else fill
        layers.append(_text_layer(line, _fit(int(each * 0.92), line, max_w), colour, stroke=stroke))
    gap = max(each // 12, 4)
    out = Image.new(
        "RGBA",
        (
            max(layer.width for layer in layers),
            sum(layer.height for layer in layers) + gap * (len(layers) - 1),
        ),
        (0, 0, 0, 0),
    )
    y = 0
    for layer in layers:
        out.alpha_composite(layer, (0, y))
        y += layer.height + gap
    return out


def _lettered(image: Image.Image, layer: Image.Image, at: tuple[int, int], depth: int) -> None:
    _paste(image, _shadow(layer, depth), (at[0] + depth // 2, at[1] + depth // 2))
    _paste(image, layer, at)


def figure(subject: Image.Image, number: str, label: str, size: tuple[int, int],
           colours: dict[str, Any], seed: int) -> Image.Image:  # fmt: skip
    """The story's number, enormous, with what it counts under it and the subject beside it."""
    w, h = size
    tall = h > w
    accent, second = colours["accent"], colours["second"]
    image = _sky(size, colours["sky"], tuple(c // 3 for c in accent), (0.72, 0.5))
    # The picture, lit in the accent, fills the side away from the number.
    box = (0.38, 0.0, 1.0, 1.0) if not tall else (0.0, 0.4, 1.0, 1.0)
    lit = _backdrop(subject, size, colours, dark=0.25,
                    focus=(0.5, 0.35))  # fmt: skip
    image.paste(lit, (0, 0), _fade(size, (box[0] + 0.12, box[1] + 0.12, 1.2, 1.2), 0.07))
    number = (number or "?").upper()
    parts = number.split(None, 1)
    lines = parts if len(parts) == 2 and len(number) > 7 else [number]
    room = (int(w * 0.56), int(h * 0.58)) if not tall else (int(w * 0.9), int(h * 0.26))
    big = _stack(lines, room[0], room[1], second, stroke=max(w // 320, 2))
    x, y = int(w * 0.05), int(h * (0.1 if not tall else 0.07))
    _lettered(image, big, (x, y), max(w // 90, 8))
    y += big.height + int(h * 0.03)
    bar = Image.new("RGBA", (int(big.width * 0.5), max(h // 70, 5)), (*accent, 255))
    _paste(image, bar, (x, y))
    if label:
        fnt = _fit(int(h * (0.1 if not tall else 0.05)), label.upper(),
                   int(w * (0.5 if not tall else 0.9)))  # fmt: skip
        tag = _text_layer(label.upper(), fnt, WHITE)
        _lettered(image, tag, (x, y + bar.height + int(h * 0.03)), max(w // 160, 4))
    return _grain(image, 7, seed)


def _ring(size: tuple[int, int], box: tuple[float, float, float, float], width: int,
          colour: tuple[int, int, int], seed: int) -> Image.Image:  # fmt: skip
    """A ring drawn by hand with a marker: not quite closed, not quite round."""
    rng = random.Random(seed)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    rx, ry = (box[2] - box[0]) / 2, (box[3] - box[1]) / 2
    start = rng.uniform(-0.6, 0.2)
    points = []
    for k in range(76):
        t = start + (2 * math.pi + 0.5) * k / 75
        wob = 1 + 0.035 * math.sin(3 * t + seed) + 0.05 * k / 75
        points.append((cx + rx * wob * math.cos(t), cy + ry * wob * math.sin(t)))
    draw.line(points, fill=(*colour, 255), width=width, joint="curve")
    for x, y in points[::3]:
        draw.ellipse(
            (x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=(*colour, 255)
        )
    return layer


def circled(subject: Image.Image, lines: list[str], size: tuple[int, int],
            colours: dict[str, Any], seed: int) -> Image.Image:  # fmt: skip
    """An evidence photograph in black and white, the subject ringed, the words beside it."""
    w, h = size
    tall = h > w
    accent = colours["accent"]
    side = seed % 2 == 0  # which side the photograph sits on changes from film to film
    image = Image.new("RGB", size, colours["sky"])
    if tall:
        box, where = (w, int(h * 0.64)), (0, 0)
    else:
        box, where = (int(w * 0.62), h), (0 if side else w - int(w * 0.62), 0)
    photo = _backdrop(subject, box, colours, dark=0.18, mono=True, focus=(0.5, 0.35))
    mask = Image.new("L", size, 0)
    mask.paste(255, (*where, where[0] + box[0], where[1] + box[1]))
    mask = mask.filter(ImageFilter.GaussianBlur(w // 28))
    canvas = Image.new("RGB", size, colours["sky"])
    canvas.paste(photo, where)
    image = Image.composite(canvas, image, mask)
    image = _grain(image, 14, seed)
    cx, cy = where[0] + box[0] * 0.5, where[1] + box[1] * 0.47
    rx, ry = box[0] * (0.3 if not tall else 0.34), box[1] * 0.35
    ring = _ring(size, (cx - rx, cy - ry, cx + rx, cy + ry), max(w // 110, 7), accent, seed)
    _paste(image, _shadow(ring, w // 200, 150), (3, 4))
    _paste(image, ring, (0, 0))
    if tall:
        text = _stack(lines, int(w * 0.9), int(h * 0.26), accent, second=WHITE)
        at = ((w - text.width) // 2, int(h * 0.68))
    else:
        text = _stack(lines, int(w * 0.34), int(h * 0.56), accent, second=WHITE)
        x = w - text.width - int(w * 0.03) if side else int(w * 0.03)
        at = (x, (h - text.height) // 2)
    _lettered(image, text, at, max(w // 110, 6))
    return image


def split(subject: Image.Image, left: str, right: str, size: tuple[int, int],
          colours: dict[str, Any], seed: int) -> Image.Image:  # fmt: skip
    """Two words that pull against each other, either side of a cone of light."""
    w, h = size
    tall = h > w
    accent = colours["accent"]
    image = _backdrop(subject, size, colours, dark=0.5, focus=(0.5, 0.2))
    # Darkness at the top for the words, a cone of light down the middle onto the picture.
    top = _fade(size, (-0.2, -0.3, 1.2, 0.12), 0.1)
    image = Image.composite(Image.new("RGB", size, colours["sky"]), image, top)
    cone = Image.new("L", size, 0)
    ImageDraw.Draw(cone).polygon(
        [(w * 0.42, h * 0.02), (w * 0.58, h * 0.02), (w * 0.86, h), (w * 0.14, h)], fill=120
    )
    cone = cone.filter(ImageFilter.GaussianBlur(w // 22))
    bright = ImageEnhance.Brightness(
        _fit_picture(_grade(subject, contrast=1.3), size, (0.5, 0.2))
    ).enhance(1.15)
    image = Image.composite(bright, image, cone)
    lamp = Image.new("RGBA", (int(w * 0.2), max(h // 50, 8)), (235, 240, 245, 255))
    _paste(image, _glow(lamp, (235, 240, 245), w // 40), ((w - lamp.width) // 2, int(h * 0.015)))
    _paste(image, lamp, ((w - lamp.width) // 2, int(h * 0.015)))
    left, right = (left or "WHAT").upper(), (right or "HAPPENED").upper()
    if tall:
        text = _stack([left, right], int(w * 0.86), int(h * 0.2), WHITE, second=accent)
        _lettered(image, text, ((w - text.width) // 2, int(h * 0.06)), max(w // 110, 6))
    else:
        height = int(h * 0.2)
        a = _text_layer(left, _fit(height, left, int(w * 0.36)), WHITE)
        b = _text_layer(right, _fit(height, right, int(w * 0.36)), accent)
        y = int(h * 0.07)
        _lettered(image, a, (int(w * 0.04), y), max(w // 110, 6))
        _lettered(image, b, (w - b.width - int(w * 0.04), y), max(w // 110, 6))
    return _grain(image, 8, seed)


def quote(subject: Image.Image, phrase: str, size: tuple[int, int],
          colours: dict[str, Any], seed: int) -> Image.Image:  # fmt: skip
    """A line somebody says in the film, in quotation marks, over the person saying it."""
    w, h = size
    tall = h > w
    accent = colours["accent"]
    image = _sky(size, colours["sky"], tuple(int(c * 0.5) for c in accent), (0.4, 0.7))
    lit = _backdrop(subject, size, colours, dark=0.2, focus=(0.5, 0.25))
    image.paste(lit, (0, 0), _fade(size, (0.06, 0.5, 0.94, 1.3), 0.09))
    wash = Image.new("RGB", size, accent)
    image = Image.composite(wash, image, _fade(size, (-0.2, 0.9, 1.2, 1.3), 0.08).point(
        lambda v: v // 3))  # fmt: skip
    words = phrase.upper().strip("“”\"'").split()
    half = (len(words) + 1) // 2 if (len(words) > 3 or tall) and len(words) > 1 else len(words)
    lines = [" ".join(words[:half]), " ".join(words[half:])]
    lines = [line for line in lines if line]
    lines[0] = "“" + lines[0]
    lines[-1] = lines[-1] + "”"
    text = _stack(lines, int(w * 0.92), int(h * (0.36 if not tall else 0.26)), WHITE)
    _lettered(image, text, ((w - text.width) // 2, int(h * 0.04)), max(w // 100, 7))
    return _grain(image, 7, seed)


def design(kind: str, *, pictures: list[Image.Image], word: str, title: str,
           labels: tuple[str, str] | None, size: tuple[int, int], genre: str | None,
           seed: int, phrase: list[str] | None = None, number: str = "",
           label: str = "", spoken: str = "", variant: int = 0) -> Image.Image:  # fmt: skip
    """Draw one design. ``pictures`` are best first: the subject, then context.

    ``phrase`` is the title's two-word hook, ``number`` and ``label`` the story's figure
    and what it counts, ``spoken`` a line somebody says. ``variant`` belongs to the film.
    """
    colours = palette_for(genre, variant)
    blank = Image.new("RGB", (800, 1000), (40, 40, 44))
    subject = pictures[0] if pictures else blank
    pair = [p for p in (phrase or []) if p][:2] or [word]
    if kind == "board":
        return board(pictures or [blank], word, title, size, colours, seed)
    if kind == "monument":
        return monument(subject, word, size, colours, seed)
    if kind == "torn":
        return torn(subject, word, size, colours, seed)
    if kind == "versus" and labels and len(pictures) >= 2:
        return versus(pictures[0], pictures[1], labels, size, colours, seed)
    if kind == "figure" and number:
        return figure(subject, number, label, size, colours, seed)
    if kind == "circled":
        return circled(subject, pair, size, colours, seed)
    if kind == "split" and len(pair) == 2:
        return split(subject, pair[0], pair[1], size, colours, seed)
    if kind == "quote" and spoken:
        return quote(subject, spoken, size, colours, seed)
    return spotlight(subject, pictures[1] if len(pictures) > 1 else None, word, size, colours, seed)


def plan(*, has_pair: bool, picture_count: int, title: str = "", number: bool = False,
         person: bool = False, spoken: bool = False,
         phrase: bool = False) -> list[str]:  # fmt: skip
    """Which three designs this film is offered, strongest first.

    What the story holds comes first: a comparison, a number, a named person, a spoken
    line. The remaining places go to the general designs in an order that belongs to the
    title, so two films in a row are not laid out the same way.
    """
    told = [
        kind
        for kind, has in (
            ("versus", has_pair),
            ("figure", number),
            ("quote", spoken),
            ("monument", person),
        )  # fmt: skip
        if has
    ]
    general = ["spotlight", "circled", "torn"]
    if phrase:
        general.append("split")
    if picture_count >= 2:
        general.append("board")
    turn = film_seed(title) % len(general)
    general = general[turn:] + general[:turn]
    # At most two story designs, so one place always shows the film a different way.
    chosen = told[:2] + general
    return list(dict.fromkeys(chosen))[:3]


def order_pictures(pictures: list[Image.Image]) -> list[Image.Image]:
    """Subject first: a picture that cuts out cleanly (a portrait on a plain ground) and
    stands upright; then the rest, most contrast first."""

    def score(picture: Image.Image) -> float:
        _, keyed = cutout(picture)
        upright = picture.height >= picture.width * 0.9
        grey = np.asarray(picture.convert("L").resize((96, 96))).astype(np.float32)
        return (2.0 if keyed else 0.0) + (1.0 if upright else 0.0) + float(grey.std()) / 64

    return sorted(pictures, key=score, reverse=True)
