"""Thumbnails and captions offered once a film is finished.

Thumbnails follow the house look: a dark graded frame from the film itself, two to four
huge words with one of them in highlighter yellow, and a single red mark that points at
the thing to look at. Three layouts are drawn for the long video (16:9) and three for
Shorts (9:16) so there is a real choice to make.

Captions are the words that go with an upload: title options, a description with
chapter timestamps, and short hook captions with hashtags for Shorts. They are built
only from the script that was approved; nothing is invented.
"""

from __future__ import annotations

import io
import math
import random
import re
import subprocess
from pathlib import Path
from typing import Any

from app.core import youtube_craft as craft
from app.visual.origins import _FIGURE, _FONT_DIRS, _TENSION, _YEAR, _ffmpeg, _sentences
from PIL import (
    Image,
    ImageChops,
    ImageDraw,
    ImageEnhance,
    ImageFilter,
    ImageFont,
    ImageOps,
    ImageStat,
)

AMBER = (255, 200, 44)
RED = (228, 58, 52)
WHITE = (244, 244, 238)
LONG_SIZE = (1280, 720)
SHORT_SIZE = (1080, 1920)
_SMALL = {
    "a", "an", "the", "of", "and", "or", "to", "in", "on", "at", "for", "by", "with", "from",
    "is", "was", "were", "be", "that", "this", "it", "its", "his", "her", "their", "how",
    "why", "what", "who", "when", "as", "into",
}  # fmt: skip


_MONTHS = {
    "January", "February", "March", "April", "June", "July", "August", "September",
    "October", "November", "December", "Roughly", "Then", "When", "After", "Before",
}  # fmt: skip


def _font(size: int) -> Any:
    for folder in _FONT_DIRS:
        for name in ("DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"):
            if Path(folder + name).is_file():
                return ImageFont.truetype(folder + name, size=size)
    return ImageFont.load_default(size=size)


# ------------------------------------------------------------------------- wording


def _strong_words(text: str, limit: int) -> list[str]:
    words = [w.strip(".,;:!?\u201c\u201d\"'()") for w in text.split()]
    strong = [w for w in words if w and w.lower() not in _SMALL]
    return strong[:limit]


def headline_options(title: str, script: str) -> list[dict[str, str]]:
    """Up to three thumbnail wordings, each two to four words with one word to mark."""
    options: list[dict[str, str]] = []

    def add(text: str, accent: str) -> None:
        text = " ".join(text.upper().split())
        if text and all(text != item["text"] for item in options):
            options.append({"text": text, "accent": accent.upper()})

    sentences = _sentences(script)
    figure = next((m.group(0).strip() for s in sentences if (m := _FIGURE.search(s))), "")
    if figure:
        sentence = next(s for s in sentences if figure in s)
        tail = _strong_words(sentence.split(figure, 1)[-1], 2)
        add(" ".join([figure, *tail]), figure.split()[0])
    turn = next((s for s in sentences if _TENSION.search(s) and len(s.split()) >= 4), "")
    if turn:
        connectors = {"but", "until", "except", "never"}
        words = [w for w in _strong_words(turn, 6) if w.lower() not in connectors][:3]
        marked = next((w for w in words if _TENSION.fullmatch(w)), words[0] if words else "")
        add(" ".join(words), marked)
    strong = _strong_words(title, 4)
    if strong:
        add(" ".join(strong), max(strong, key=len))
    year = _YEAR.search(script)
    if year and len(options) < 3:
        add(f"{year.group(1)} {' '.join(_strong_words(title, 2))}", year.group(1))
    if len(options) < 3 and strong:
        add(" ".join(strong[:2]) + "?", strong[0])
    if not options:
        add(title or "The file", "")
    return options[:3]


def _stamp(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _names(title: str, script: str, limit: int = 8) -> list[str]:
    """Proper names and multi-word names, most mentioned first (people, places, bodies)."""
    counts: dict[str, int] = {}
    pattern = r"\b[A-Z][a-zA-Z]{2,}(?:\s+[A-Z][a-zA-Z]{2,}){0,2}\b"
    for sentence in _sentences(script or title):
        for match in re.finditer(pattern, sentence):
            name = match.group(0)
            if match.start() == 0 and " " not in name:
                continue  # a capital at sentence start is not a name by itself
            parts = [w for w in name.split() if w not in _MONTHS and w.lower() not in _SMALL]
            if parts:
                name = " ".join(parts)
                counts[name] = counts.get(name, 0) + 1
    ranked = sorted(counts, key=lambda w: (-counts[w], -len(w), w))
    return ranked[:limit]


def _hashtags(title: str, script: str, limit: int = 5) -> list[str]:
    tags = ["#documentary"]
    for name in _names(title, script):
        tag = "#" + re.sub(r"[^a-z0-9]", "", name.lower())
        if len(tag) > 3:
            tags.append(tag)
    return list(dict.fromkeys(tags))[:limit]


def _standalone(sentence: str, who: str) -> str:
    """Make a script line survive without the long video (yt-shorts' first-line rule).

    A leading connective is dropped and a leading pronoun becomes the main name, so
    "But he never returns." reads "Satoshi Nakamoto never returns."
    """
    text = sentence.strip()
    head, _, rest = text.partition(" ")
    if head.lower() in {"but", "and", "so", "then"} and rest:
        text = rest[:1].upper() + rest[1:]
        head, _, rest = text.partition(" ")
    if head.lower() in {"he", "she", "they"} and rest:
        text = f"{who} {rest}"
    elif craft._DANGLING_START.match(text):
        text = f"{who}: {text[:1].lower()}{text[1:]}"
    return text


def caption_options(
    title: str, script: str, chapters: list[dict[str, Any]] | None = None, duration: float = 0
) -> dict[str, Any]:
    """Upload wording for the long video and for Shorts, from the approved script only.

    Follows the description, chapter and Shorts rules in ``app.core.youtube_craft``
    (taken from the same skill repositories the title rules come from).
    """
    sentences = _sentences(script)
    heads = headline_options(title, script)
    clean = title.strip().rstrip(".")
    subject = craft.clean_subject(clean)
    names = _names(title, script)
    queries = craft.search_queries(clean, names[:2])

    titles = [clean]
    figure = _FIGURE.search(script)
    if figure:
        titles.append(f"{subject}: The {figure.group(0).strip()} Question")
    turn = next((s for s in sentences if _TENSION.search(s) and 30 < len(s) < 90), "")
    if turn:
        titles.append(turn.rstrip("."))
    titles += [f"The Untold Story of {subject}", f"What Really Happened: {subject}"]
    ranked = craft.rank_titles([craft.fit_title(t, craft.HARD_LIMIT) for t in titles])
    titles = list(dict.fromkeys(c.title for c in ranked))[:3]

    # Lines one and two: what the viewer gets, in the words they would search for.
    fact = next((s for s in sentences if _FIGURE.search(s) or _YEAR.search(s)), "")
    opener = sentences[0] if sentences else clean
    line_one = opener if subject.lower() in opener.lower() else f"{subject}: {opener}"
    line_two = fact if fact and fact != opener else (sentences[1] if len(sentences) > 1 else "")
    line_two = _standalone(line_two, names[0] if names else subject) if line_two else ""
    missing = [w for w in craft.query_words(queries) if w not in f"{line_one} {line_two}".lower()]
    if missing:
        line_two = f"{line_two} The full story of {subject}, explained from the record.".strip()
    lines = [line_one[:300], line_two[:300], ""]

    marks = [
        (float(c.get("start_seconds") or 0), str(c["title"]))
        for c in chapters or []
        if c.get("title")
    ]
    valid = craft.valid_chapters(marks, duration)
    if valid:
        lines.append("Chapters")
        lines += [f"{_stamp(start)} {name}" for start, name in valid]
        lines.append("")
    covered = ", ".join(name for _, name in valid) if valid else ""
    about = f"In this documentary: {covered}." if covered else ""
    people = ", ".join(names[:5])
    if people:
        about = f"{about} Featuring {people}.".strip()
    if about:
        lines += [about, ""]
    lines.append(
        "Every date, figure and quote comes from the sources in the research dossier; "
        "where the record is uncertain, the film says so."
    )
    lines.append("")
    tags = _hashtags(title, script)
    lines.append(" ".join(tags))
    description = "\n".join(lines).strip()
    keyword_tags = list(dict.fromkeys([subject.lower(), *(n.lower() for n in names if len(n) > 3)]))
    keyword_tags = keyword_tags[: craft.MAX_TAGS]

    # Shorts: a standalone first line with a turn, different words on screen, a loop back.
    punchy = [s for s in sentences if 5 <= len(s.split()) <= 18]
    picks = (punchy[:1] + [s for s in punchy if _TENSION.search(s)][:1] + punchy[1:3])[:3]
    items: list[dict[str, Any]] = []
    who = names[0] if names else subject
    for index, line in enumerate(dict.fromkeys(picks)):
        spoken = _standalone(line, who)
        if not any(n.lower() in spoken.lower() for n in [subject, *names[:3]]):
            spoken = f"{who}: {spoken[:1].lower()}{spoken[1:]}"
        # On-screen words must differ from the spoken line; take the first wording that does.
        options = [h["text"] for h in heads[index:] + heads[:index]] or [subject.upper()]
        on_screen = next(
            (o for o in options if not craft.lint_short_caption(spoken, o)), options[0]
        )
        # The loop: a question from the script that the first line answers, if one exists.
        loop = next((q for q in sentences if q.endswith("?") and q != line), "")
        tag_text = " ".join(["#shorts", *tags[:3]])
        while len(f"{spoken} {tag_text}") > 150 and tag_text.count("#") > 1:
            tag_text = tag_text.rsplit(" ", 1)[0]
        body = (
            spoken
            if len(f"{spoken} {tag_text}") <= 150
            else craft.fit_title(spoken, 149 - len(tag_text))
        )
        items.append(
            {
                "caption": f"{body} {tag_text}",
                "first_line": spoken,
                "on_screen_text": on_screen,
                "loop_line": loop,
                "issues": craft.lint_short_caption(spoken, on_screen),
            }
        )
    if not items:
        items.append(
            {
                "caption": f"{subject} #shorts {' '.join(tags[:3])}"[:150],
                "first_line": subject,
                "on_screen_text": subject.upper(),
                "loop_line": "",
                "issues": [],
            }
        )
    return {
        "long": {
            "titles": titles,
            "description": description,
            "hashtags": tags,
            "tags": keyword_tags,
            "search_queries": queries,
            "description_issues": craft.lint_description(description, queries),
            "rules": [craft.DESCRIPTION_RULES, craft.CHAPTER_RULES],
        },
        "shorts": {
            "captions": [item["caption"] for item in items][:3],
            "items": items[:3],
            "rules": craft.SHORTS_CAPTION_RULES,
        },
        "thumbnail_text": heads,
    }


# ------------------------------------------------------------------------ pictures


def candidate_frames(video_path: str | Path, duration: float, count: int = 3) -> list[Image.Image]:
    """Frames from the film worth building on: the ones with the most going on."""
    scored: list[tuple[float, int, Image.Image]] = []
    samples = 12
    for index in range(samples):
        at = max(duration, 1.0) * (index + 0.5) / samples
        result = subprocess.run(  # noqa: S603
            [_ffmpeg(), "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(video_path),
             "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
            capture_output=True, check=False, timeout=60,
        )  # fmt: skip
        if result.returncode != 0 or not result.stdout:
            continue
        try:
            frame = Image.open(io.BytesIO(result.stdout)).convert("RGB")
        except OSError:
            continue
        stat = ImageStat.Stat(frame.convert("L").resize((160, 90)))
        scored.append((stat.stddev[0] + stat.mean[0] * 0.3, index, frame))
    scored.sort(key=lambda item: -item[0])
    # Keep the picks apart in time so the three options do not look the same.
    picked: list[tuple[float, int, Image.Image]] = []
    for item in scored:
        if all(abs(item[1] - other[1]) >= 2 for other in picked):
            picked.append(item)
        if len(picked) == count:
            break
    picked = picked or scored[:count]
    return [item[2] for item in picked]


def _interest(frame: Image.Image) -> float:
    """Contrast first; pale pages (documents, maps on paper) rank below dark scenes,
    since a thumbnail's words need a dark picture to sit on."""
    stat = ImageStat.Stat(frame.convert("L").resize((160, 90)))
    return stat.stddev[0] - max(stat.mean[0] - 110, 0) * 0.9


def source_frames(paths: list[str], count: int = 3) -> list[Image.Image]:
    """The most striking frames among the scene films and pictures, one per source."""
    scored: list[tuple[float, Image.Image]] = []
    for path in paths[:24]:
        frame: Image.Image | None = None
        if path.lower().endswith((".mp4", ".mov", ".webm", ".mkv")):
            result = subprocess.run(  # noqa: S603
                [_ffmpeg(), "-loglevel", "error", "-ss", "2.5", "-i", path, "-frames:v", "1",
                 "-f", "image2pipe", "-vcodec", "png", "-"],
                capture_output=True, check=False, timeout=60,
            )  # fmt: skip
            if result.returncode == 0 and result.stdout:
                try:
                    frame = Image.open(io.BytesIO(result.stdout)).convert("RGB")
                except OSError:
                    frame = None
        else:
            try:
                with Image.open(path) as opened:
                    frame = opened.convert("RGB")
            except OSError:
                frame = None
        if frame is not None and min(frame.size) >= 240:
            scored.append((_interest(frame), frame))
    scored.sort(key=lambda item: -item[0])
    return [frame for _, frame in scored[:count]]


def _backdrop(frame: Image.Image | None, size: tuple[int, int], focus: float) -> Image.Image:
    if frame is None:
        base = Image.new("RGB", size, (12, 14, 19))
    else:
        base = ImageOps.fit(frame, size, Image.LANCZOS, centering=(focus, 0.5))
        # Soften the film's own lettering so it never competes with the headline.
        base = base.filter(ImageFilter.GaussianBlur(max(size[0] // 400, 2)))
        base = ImageEnhance.Contrast(base).enhance(1.25)
        base = ImageEnhance.Color(base).enhance(0.75)
        base = ImageEnhance.Brightness(base).enhance(0.8)
    shade = Image.new("L", (size[0] // 8, size[1] // 8), 120)
    ImageDraw.Draw(shade).ellipse(
        (-size[0] // 40, -size[1] // 40, size[0] // 7, size[1] // 7), fill=255
    )
    shade = shade.filter(ImageFilter.GaussianBlur(size[1] // 60)).resize(size)
    return Image.composite(base, Image.new("RGB", size, (4, 5, 8)), shade)


def _fit_lines(draw: ImageDraw.ImageDraw, words: list[str], width: int, start: int) -> Any:
    size = start
    while size > 40:
        font = _font(size)
        lines: list[str] = []
        line = ""
        for word in words:
            trial = f"{line} {word}".strip()
            if draw.textlength(trial, font=font) <= width or not line:
                line = trial
            else:
                lines.append(line)
                line = word
        lines.append(line)
        if len(lines) <= 4 and all(draw.textlength(item, font=font) <= width for item in lines):
            return font, lines, size
        size -= 8
    return _font(40), [" ".join(words)], 40


def _words(draw: ImageDraw.ImageDraw, lines: list[str], font: Any, size: int, x: int, y: int,
           accent: str, *, centre: int | None = None, boxed: bool = False) -> int:  # fmt: skip
    pitch = int(size * 1.08)
    for line in lines:
        left = x if centre is None else centre - int(draw.textlength(line, font=font)) // 2
        for word in line.split(" "):
            marked = bool(accent) and word.strip(".,?!") == accent.strip(".,?!")
            width = int(draw.textlength(word, font=font))
            if marked and boxed:
                draw.rectangle(
                    (left - 10, y + size * 0.1, left + width + 10, y + size * 1.12), fill=AMBER
                )
                draw.text((left, y), word, font=font, fill=(14, 14, 16))
            else:
                draw.text(
                    (left, y), word, font=font, fill=AMBER if marked else WHITE,
                    stroke_width=max(size // 14, 3), stroke_fill=(0, 0, 0),
                )  # fmt: skip
            left += width + int(draw.textlength(" ", font=font))
        y += pitch
    return y


def punch_words(headline: dict[str, str], limit: int = 2) -> list[str]:
    """One or two words for the thumbnail: the marked word and the strongest one beside it."""
    words = [w for w in headline["text"].split() if w.strip(".,!?")]
    if len(words) <= limit:
        return words
    accent = (headline.get("accent") or "").strip(".,!?")
    at = next((i for i, w in enumerate(words) if w.strip(".,!?") == accent), None)
    if at is None:
        at = max(range(len(words)), key=lambda i: len(words[i]))
    other = [i for i in range(len(words)) if i != at and words[i].lower() not in _SMALL]
    if not other or limit == 1:
        return [words[at]]
    near = min(other, key=lambda i: (abs(i - at), -len(words[i])))
    return [words[k] for k in sorted((at, near))]


def _word_layer(word: str, height: int, colour: tuple[int, int, int], *, squeeze: float = 0.74,
                extrude: int = 0, stroke: int = 0) -> Image.Image:  # fmt: skip
    """A word set tall and condensed (a bold sans squeezed sideways), optionally with a
    3D extrusion and a black outline, on a transparent layer exactly ``height`` tall."""
    font = _font(int(height * 1.32))
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    box = probe.textbbox((0, 0), word, font=font, stroke_width=stroke)
    w, h = box[2] - box[0] + extrude + 4, box[3] - box[1] + extrude + 4
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    origin = (-box[0] + 2, -box[1] + 2)
    for step in range(extrude, 0, -1):
        shade = int(40 + 70 * (1 - step / max(extrude, 1)))
        draw.text((origin[0] + step, origin[1] + step), word, font=font,
                  fill=(shade, shade, shade + 6, 255), stroke_width=stroke)  # fmt: skip
    draw.text(origin, word, font=font, fill=(*colour, 255),
              stroke_width=stroke, stroke_fill=(0, 0, 0, 255))  # fmt: skip
    layer = layer.resize((max(int(w * squeeze), 1), h), Image.LANCZOS)
    return layer.resize((max(int(layer.width * height / h), 1), height), Image.LANCZOS)


def _fit_word(word: str, max_w: int, max_h: int, colour: tuple[int, int, int],
              **kwargs: Any) -> Image.Image:  # fmt: skip
    layer = _word_layer(word, max_h, colour, **kwargs)
    if layer.width > max_w:
        layer = layer.resize(
            (max_w, max(int(layer.height * max_w / layer.width), 1)), Image.LANCZOS
        )
    return layer


def _distress(layer: Image.Image, seed: int) -> Image.Image:
    """Worn print: specks knocked out of the letters."""
    rng = random.Random(seed)
    alpha = layer.getchannel("A")
    holes = Image.new("L", layer.size, 255)
    draw = ImageDraw.Draw(holes)
    for _ in range(layer.width * layer.height // 900):
        x, y = rng.randrange(layer.width), rng.randrange(layer.height)
        r = rng.choice((1, 1, 2, 2, 3, 5))
        draw.ellipse((x - r, y - r, x + r, y + r), fill=0)
    layer.putalpha(ImageChops.multiply(alpha, holes.filter(ImageFilter.GaussianBlur(0.6))))
    return layer


def _grain(image: Image.Image, amount: int, seed: int) -> Image.Image:
    """Film grain that darkens as much as it lightens, so the picture keeps its level."""
    random.seed(seed)
    noise = Image.effect_noise((image.width // 2, image.height // 2), amount).resize(image.size)
    strength = 0.35
    up = noise.point(lambda v: int(max(v - 128, 0) * strength))
    down = noise.point(lambda v: int(max(128 - v, 0) * strength))
    image = ImageChops.add(image, Image.merge("RGB", (up,) * 3))
    return ImageChops.subtract(image, Image.merge("RGB", (down,) * 3))


def _hand_circle(draw: ImageDraw.ImageDraw, cx: int, cy: int, rx: int, ry: int, width: int,
                 seed: int) -> None:  # fmt: skip
    """A marker circle drawn by hand: two wobbly loops that overshoot where they meet."""
    rng = random.Random(seed)
    for loop in range(2):
        start = rng.uniform(-0.6, 0.2)
        span = 2 * math.pi + rng.uniform(0.25, 0.6)
        wob = [rng.uniform(-0.05, 0.05) for _ in range(4)]
        points = []
        for k in range(120):
            a = start + span * k / 119
            r = 1 + wob[0] * math.sin(a * 2 + wob[1] * 20) + wob[2] * math.cos(a * 3) + loop * 0.03
            points.append((cx + rx * r * math.cos(a), cy + ry * r * math.sin(a) * (1 + wob[3])))
        draw.line(points, fill=RED, width=width - loop * width // 3, joint="curve")


def _busiest(image: Image.Image, tall: bool) -> tuple[float, float]:
    """Centre of the most detailed part of the picture, kept clear of the words."""
    grey = image.convert("L").resize((48, 48))
    best, at = -1.0, (0.68, 0.42) if not tall else (0.5, 0.36)
    xs = range(18, 40, 2) if not tall else range(14, 34, 2)
    ys = range(12, 22, 2) if not tall else range(10, 24, 2)
    for x in xs:
        for y in ys:
            score = ImageStat.Stat(grey.crop((x - 6, y - 6, x + 6, y + 6))).stddev[0]
            if score > best:
                best, at = score, (x / 48, y / 48)
    return at


def _cutout(frame: Image.Image | None, box: tuple[int, int]) -> Image.Image | None:
    """The bright subject of a dark frame, keyed out with a white sticker edge."""
    if frame is None:
        return None
    crop = ImageOps.fit(frame, box, Image.LANCZOS, centering=(0.5, 0.45))
    lum = crop.convert("L").filter(ImageFilter.GaussianBlur(2))
    if ImageStat.Stat(lum).mean[0] > 95:  # a pale picture has no subject to key out
        return None
    mask = lum.point(lambda v: 255 if v > 70 else 0).filter(ImageFilter.MaxFilter(5))
    mask = mask.filter(ImageFilter.MinFilter(9)).filter(ImageFilter.GaussianBlur(1.5))
    if ImageStat.Stat(mask).mean[0] < 12:  # nothing to cut out
        return None
    edge = mask.filter(ImageFilter.MaxFilter(13))
    sticker = Image.new("RGBA", box, (0, 0, 0, 0))
    sticker.paste(Image.new("RGBA", box, (250, 250, 246, 255)), (0, 0), edge)
    sticker.paste(crop.convert("RGBA"), (0, 0), mask)
    return sticker


def _scene(frame: Image.Image | None, size: tuple[int, int], focus: float, *,
           mono: bool = False, dark: float = 0.62) -> Image.Image:  # fmt: skip
    if frame is None:
        base = Image.new("RGB", size, (12, 13, 16))
    else:
        base = ImageOps.fit(frame, size, Image.LANCZOS, centering=(focus, 0.5))
        base = ImageEnhance.Contrast(base).enhance(1.35)
        if mono:
            base = ImageOps.grayscale(base).convert("RGB")
            base = ImageEnhance.Contrast(base).enhance(1.25)
        base = ImageEnhance.Brightness(base).enhance(dark)
    vignette = Image.new("L", (size[0] // 8, size[1] // 8), 0)
    ImageDraw.Draw(vignette).ellipse(
        (
            -size[0] // 30,
            -size[1] // 30,
            size[0] // 8 + size[0] // 30,
            size[1] // 8 + size[1] // 30,
        ),
        fill=255,
    )
    vignette = vignette.filter(ImageFilter.GaussianBlur(size[1] // 50)).resize(size)
    return Image.composite(base, Image.new("RGB", size, (0, 0, 0)), vignette)


def draw_thumbnail(
    frame: Image.Image | None,
    headline: dict[str, str],
    *,
    layout: int = 0,
    size: tuple[int, int] = LONG_SIZE,
) -> Image.Image:
    """One thumbnail with one or two huge words, in one of three looks.

    0 ``split``: two words either side of the subject, white then red, over a dark scene.
    1 ``marked``: grainy black-and-white photo, the subject ringed by a red hand-drawn
      circle, one worn red word.
    2 ``headline``: one enormous white 3D word across the top, the subject cut out as a
      sticker, a red line falling across the frame.
    """
    w, h = size
    tall = h > w
    words = [x.upper() for x in punch_words(headline)]
    seed = sum(map(ord, headline["text"])) + layout
    kind = layout % 3
    if kind == 0:
        image = _scene(frame, size, 0.5, dark=0.55)
        # Shade where the words sit so they read on any picture.
        ramp = [int(210 * abs(k - 7.5) / 7.5) for k in range(16)]
        shade = Image.new("L", (1, 16) if tall else (16, 1))
        shade.putdata(ramp)
        shade = shade.resize(size, Image.BILINEAR)
        image = Image.composite(Image.new("RGB", size, (0, 0, 0)), image, shade)
        if len(words) == 1:
            words = [words[0], ""]
        left, right = words[0], words[1]
        if tall:
            top_w = _fit_word(left, int(w * 0.9), int(h * 0.13), WHITE, stroke=3)
            image.paste(top_w, ((w - top_w.width) // 2, int(h * 0.08)), top_w)
            if right:
                low = _fit_word(right, int(w * 0.9), int(h * 0.13), RED, stroke=3)
                image.paste(low, ((w - low.width) // 2, int(h * 0.78)), low)
        else:
            col = int(w * 0.3)
            a = _fit_word(left, col, int(h * 0.34), WHITE, stroke=4)
            image.paste(a, (int(w * 0.04), (h - a.height) // 2 - int(h * 0.04)), a)
            if right:
                b = _fit_word(right, col, int(h * 0.34), RED, stroke=4)
                image.paste(
                    b, (w - b.width - int(w * 0.04), (h - b.height) // 2 + int(h * 0.04)), b
                )
        return _grain(image, 28, seed)
    if kind == 1:
        image = _scene(frame, size, 0.62, mono=True, dark=0.78)
        fx, fy = _busiest(image, tall)  # before the grain, which would hide the detail
        image = _grain(image, 60, seed)
        draw = ImageDraw.Draw(image)
        if tall:
            cx, cy, rx, ry = int(w * fx), int(h * fy), int(w * 0.3), int(h * 0.13)
        else:
            cx, cy, rx, ry = int(w * fx), int(h * fy), int(w * 0.16), int(h * 0.28)
        _hand_circle(draw, cx, cy, rx, ry, max(w // 110, 8), seed)
        text = " ".join(words)
        layer = _distress(
            _fit_word(
                text,
                int(w * (0.9 if tall else 0.6)),
                int(h * (0.12 if tall else 0.26)),
                RED,
                squeeze=0.66,
                stroke=2,
            ),  # fmt: skip
            seed,
        )
        at = (
            ((w - layer.width) // 2, int(h * 0.7))
            if tall
            else (int(w * 0.04), h - layer.height - int(h * 0.07))
        )
        image.paste(layer, at, layer)
        return image
    image = _scene(frame, size, 0.3, dark=0.42)
    image = image.filter(ImageFilter.GaussianBlur(max(w // 500, 2)))
    draw = ImageDraw.Draw(image)
    # A red line that falls: the story turning for the worse.
    rng = random.Random(seed)
    points = []
    steps = 9
    for k in range(steps + 1):
        x = int(w * (0.04 + 0.92 * k / steps))
        y = int(h * (0.5 + 0.38 * (k / steps) ** 1.6 + rng.uniform(-0.05, 0.05)))
        points.append((x, y))
    for width, colour in ((w // 60, (90, 14, 12)), (w // 140, RED)):
        draw.line(points, fill=colour, width=width, joint="curve")
    tip = points[-1]
    draw.polygon([(tip[0] + w // 60, tip[1] + w // 90), (tip[0] - w // 70, tip[1] + w // 50),
                  (tip[0] - w // 110, tip[1] - w // 90)], fill=RED)  # fmt: skip
    sticker = _cutout(frame, (int(w * (0.8 if tall else 0.42)), int(h * (0.5 if tall else 0.72))))
    if sticker is not None:
        image.paste(sticker, (w - sticker.width - int(w * 0.03), h - sticker.height), sticker)
    word = words[0] if len(" ".join(words)) > 12 else " ".join(words)
    big = _fit_word(word, int(w * 0.92), int(h * (0.16 if tall else 0.3)), WHITE,
                    squeeze=0.8, extrude=max(w // 110, 6))  # fmt: skip
    image.paste(big, ((w - big.width) // 2, int(h * 0.04)), big)
    return _grain(image, 22, seed)


def _thumbnail_word(word: str, title: str) -> str:
    """The heavy word on a thumbnail: never a filler word of the title.

    "WORLD'S" (from "World's 100 Greatest Heists") says nothing about the film; the
    title's own subject word ("HEISTS") does. A possessive loses its 's.
    """
    from app.core import subject_terms as st

    clean = re.sub(r"['’]S$", "", word.strip(".,!?:;\"'").upper())
    generic = clean.lower() in st.GENERIC or st._singular(clean.lower()) in st.GENERIC
    if clean and not clean.isdigit() and not generic and len(clean) >= 3:
        return clean
    terms = st.subject_terms(title)
    for raw in re.findall(r"[A-Za-z][A-Za-z'’-]+", title):
        bare = re.sub(r"['’]s$", "", raw)
        if terms and st._singular(bare.lower()) == terms[0]:
            return bare.upper()
    return terms[0].upper() if terms else clean


_QUOTED = re.compile(r"[“\"]([^”\"]{4,34})[”\"]")
_COUNTED = re.compile(
    r"\b(years?|months?|days?|hours?|people|victims|cars|banks|prisons?|escapes?|"
    r"robberies|heists|miles|tons|times)\b", re.I,
)  # fmt: skip


_LABEL_SKIP = {"over", "more", "than", "just", "about", "each", "every", "per", "behind"}
_TITLE_COUNT = re.compile(r"\b(\d[\d,.]*)\s+(" + _COUNTED.pattern[3:-3] + r")\b", re.I)


def _story_figure(title: str, script: str) -> tuple[str, str]:
    """The number the story turns on and what it counts: ("$40 MILLION", "CAR THEFT").

    The title's own number wins ("Escaped 18 Times", "the $40 Million Mastermind");
    otherwise the first sum of money in the script. A bare year is a date, not a figure.
    """
    counted = _TITLE_COUNT.search(title)
    if counted and not _FIGURE.search(title):
        before = _strong_words(title[: counted.start()], 12)[-1:]
        return f"{counted.group(1)} {counted.group(2)}".upper(), " ".join(before).upper()
    for text in (title, *_sentences(script)[:40]):
        found = _FIGURE.search(text)
        if not found:
            continue
        number = " ".join(found.group(0).upper().split())
        if _YEAR.fullmatch(number) or not re.search(r"\d", number):
            continue
        after = [w for w in _strong_words(text[found.end() :], 4)
                 if w.lower() not in _LABEL_SKIP][:2]  # fmt: skip
        label = " ".join(after) if after else " ".join(_strong_words(title, 2))
        return number, label.upper()
    return "", ""


def _spoken_line(script: str) -> str:
    """A short line somebody says in the film, if the script quotes one."""
    for found in _QUOTED.finditer(script):
        line = found.group(1).strip(" .,")
        if 2 <= len(line.split()) <= 5:
            return line.upper()
    return ""


def _title_phrase(title: str) -> list[str]:
    """The title's two-word hook: its last two words that carry meaning.

    "The Hotel Guest Who Wouldn't Leave" gives WOULDN'T / LEAVE; "The Old Man and the
    Gun" gives MAN / GUN. A title with one strong word gives that word alone.
    """
    from app.core import subject_terms as st

    def strong(text: str) -> list[str]:
        words = [w.upper() for w in _strong_words(text, 12)]
        return [w for w in words if len(w) >= 3 and not re.search(r"\d", w)
                and not _COUNTED.fullmatch(w)]  # fmt: skip

    # After a colon comes the hook ("...: The Bank Robber Who Escaped 18 Times").
    tail = strong(title.split(":", 1)[1]) if ":" in title else []
    words = tail if len(tail) >= 2 else strong(craft.clean_subject(title))
    specific = [w for w in words if w.lower() not in st.GENERIC] or words
    return (specific if len(specific) >= 2 else words)[-2:]


def build_kit(
    *,
    video_path: str | Path | None,
    duration: float,
    title: str,
    script: str,
    chapters: list[dict[str, Any]] | None = None,
    sources: list[str] | None = None,
    genre: str | None = None,
    headlines: list[str] | None = None,
) -> dict[str, Any]:
    """Everything offered after the edit: six thumbnails (as PNG bytes) and the captions.

    ``sources`` are the scene films and pictures, which carry no burned captions; the
    strongest frames among them are used first, the finished film only to fill in.
    Each thumbnail is a designed composition (``app.video.thumbnail_design``): a cut-out
    subject in a spotlight, an evidence board, the story's number, a spoken line, a ringed
    photograph. Which ones, in which order and colours, is decided by the story and title.
    """
    from app.storytelling.story_shape import detect_genre
    from app.video import thumbnail_design as design

    captions = caption_options(title, script, chapters, duration)
    heads = captions["thumbnail_text"]
    if headlines:
        # Lines written by the director model (Claude or a paid Gemini) lead.
        theirs = [
            {"text": line, "accent": max(line.split(), key=len).strip(".,!?").upper()}
            for line in headlines
            if line.strip()
        ]
        known = {h["text"] for h in theirs}
        heads = [*theirs, *(h for h in heads if h["text"] not in known)]
        captions["thumbnail_text"] = heads
    frames = source_frames(sources or [], count=6)
    if len(frames) < 3 and video_path:
        frames += candidate_frames(video_path, duration, 3 - len(frames))
    genre = genre or detect_genre(title, script)
    pictures = design.order_pictures(frames) if frames else []
    surnames = list(dict.fromkeys(n.split()[-1].upper() for n in _names(title, script)))
    # A comparison only when the title sets one up ("New York vs Madrid"), so a label never
    # names a picture of someone or somewhere else.
    sides = re.split(r"\s+(?:vs\.?|v\.|versus)\s+", craft.clean_subject(title), flags=re.I)
    labels = None
    if len(sides) == 2 and all(1 <= len(s.split()) <= 3 for s in sides):
        labels = (sides[0].strip().upper(), sides[1].strip().upper())
    # The title's own last word after a colon is usually its hook ("...: Who Vanished").
    tail = title.split(":", 1)[1].split() if ":" in title else []
    hook = tail[-1].strip(".,!?").upper() if tail and len(tail[-1]) >= 4 else ""
    # What this story holds decides the designs: its number, a line somebody says, the
    # person it is about, and the title's own two-word hook.
    number, counted = _story_figure(title, script)
    spoken = _spoken_line(script)
    phrase = _title_phrase(title)
    person = next((n for n in surnames if n.lower() in title.lower()), "")
    kinds = design.plan(
        has_pair=labels is not None and len(pictures) >= 2, picture_count=len(pictures),
        title=title, number=bool(number), person=bool(person), spoken=bool(spoken),
        phrase=len(phrase) == 2,
    )  # fmt: skip
    film = design.film_seed(title)
    thumbnails: list[dict[str, Any]] = []
    for kind, size in (("long", LONG_SIZE), ("short", SHORT_SIZE)):
        for index in range(3):
            head = heads[index % len(heads)]
            chosen = kinds[index % len(kinds)]
            word = (punch_words(head, limit=1) or [""])[0].strip(".,!?:;").upper()
            if chosen == "spotlight" and hook:
                word = hook
            if chosen == "monument":
                word = person or word
            if chosen == "torn" and phrase:
                word = phrase[-1]
            word = _thumbnail_word(word, title)
            # Each design shows a different picture first, so the three are three ideas.
            turned = pictures[index % len(pictures) :] + pictures[: index % len(pictures)] \
                if pictures and chosen in {"circled", "split", "torn"} else pictures  # fmt: skip
            try:
                image = design.design(
                    chosen, pictures=turned, word=word, title=title, labels=labels,
                    size=size, genre=genre, seed=film + index, phrase=phrase,
                    number=number, label=counted, spoken=spoken, variant=film,
                ).convert("RGB")  # fmt: skip
                text = {
                    "versus": " vs ".join(labels or ()),
                    "figure": f"{number} {counted}".strip(),
                    "quote": spoken,
                    "circled": " ".join(phrase),
                    "split": " ".join(phrase),
                }.get(chosen) or word
            except Exception:  # noqa: BLE001 - a plain layout is better than none
                frame = frames[index % len(frames)] if frames else None
                image = draw_thumbnail(frame, head, layout=index, size=size)
                chosen, text = "plain", head["text"]
            buffer = io.BytesIO()
            image.save(buffer, format="PNG", optimize=True)
            thumbnails.append(
                {
                    "name": f"thumbnail-{kind}-{index + 1}.png",
                    "format": kind,
                    "design": chosen,
                    "text": text,
                    "width": size[0],
                    "height": size[1],
                    "data": buffer.getvalue(),
                }
            )
    return {"captions": captions, "thumbnails": thumbnails}
