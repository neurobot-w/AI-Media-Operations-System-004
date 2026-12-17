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
import re
import subprocess
from pathlib import Path
from typing import Any

from app.core import youtube_craft as craft
from app.visual.origins import _FIGURE, _FONT_DIRS, _TENSION, _YEAR, _ffmpeg, _sentences
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageStat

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


def draw_thumbnail(
    frame: Image.Image | None,
    headline: dict[str, str],
    *,
    layout: int = 0,
    size: tuple[int, int] = LONG_SIZE,
) -> Image.Image:
    """One thumbnail. ``layout`` 0: words left, subject circled right. 1: words in a
    band along the bottom with the key word boxed. 2: words centred over a dark plate."""
    w, h = size
    tall = h > w
    words = headline["text"].split()
    accent = headline.get("accent") or ""
    image = _backdrop(frame, size, (0.72, 0.5, 0.5)[layout % 3])
    draw = ImageDraw.Draw(image)
    unit = w // 100
    if layout % 3 == 0:
        plate = Image.new("L", (w, h), 0)
        if tall:
            ImageDraw.Draw(plate).rectangle((0, int(h * 0.52), w, h), fill=215)
        else:
            ImageDraw.Draw(plate).rectangle((0, 0, int(w * 0.56), h), fill=215)
        plate = plate.filter(ImageFilter.GaussianBlur(unit * 9))
        image.paste(Image.new("RGB", size, (3, 4, 6)), (0, 0), plate)
        draw = ImageDraw.Draw(image)
        width = int(w * (0.86 if tall else 0.52))
        font, lines, font_size = _fit_lines(draw, words, width, int(w * (0.17 if tall else 0.115)))
        top = int(h * 0.60) if tall else (h - len(lines) * int(font_size * 1.08)) // 2
        _words(draw, lines, font, font_size, unit * 6, top, accent)
        # The red ring says "look here" before a word is read.
        cx, cy, r = (
            (int(w * 0.5), int(h * 0.3), int(w * 0.26))
            if tall
            else (int(w * 0.76), int(h * 0.48), int(h * 0.27))
        )
        for grow in range(unit):
            draw.ellipse((cx - r - grow, cy - r - grow, cx + r + grow, cy + r + grow), outline=RED)
    elif layout % 3 == 1:
        band_top = int(h * (0.62 if tall else 0.56))
        plate = Image.new("L", (w, h), 0)
        ImageDraw.Draw(plate).rectangle((0, band_top - unit * 6, w, h), fill=225)
        plate = plate.filter(ImageFilter.GaussianBlur(unit * 6))
        image.paste(Image.new("RGB", size, (3, 4, 6)), (0, 0), plate)
        draw = ImageDraw.Draw(image)
        font, lines, font_size = _fit_lines(
            draw, words, int(w * 0.9), int(w * (0.16 if tall else 0.12))
        )
        _words(draw, lines, font, font_size, 0, band_top, accent, centre=w // 2, boxed=True)
        draw.rectangle((0, 0, w, unit), fill=RED)
    else:
        image = ImageEnhance.Brightness(image.filter(ImageFilter.GaussianBlur(unit))).enhance(0.55)
        draw = ImageDraw.Draw(image)
        font, lines, font_size = _fit_lines(
            draw, words, int(w * 0.84), int(w * (0.2 if tall else 0.13))
        )
        top = max((h - len(lines) * int(font_size * 1.08)) // 2, unit * 9)
        bottom = _words(draw, lines, font, font_size, 0, top, accent, centre=w // 2)
        draw.rectangle(
            (w // 2 - unit * 12, bottom + unit * 2, w // 2 + unit * 12, bottom + unit * 3), fill=RED
        )
        tag = _font(max(unit * 3, 22))
        draw.text((w // 2, top - unit * 5), "C A S E   F I L E", font=tag, fill=AMBER, anchor="mm")
    return image


def build_kit(
    *,
    video_path: str | Path | None,
    duration: float,
    title: str,
    script: str,
    chapters: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Everything offered after the edit: six thumbnails (as PNG bytes) and the captions."""
    captions = caption_options(title, script, chapters, duration)
    heads = captions["thumbnail_text"]
    frames = candidate_frames(video_path, duration) if video_path else []
    thumbnails: list[dict[str, Any]] = []
    for kind, size in (("long", LONG_SIZE), ("short", SHORT_SIZE)):
        for index in range(3):
            head = heads[index % len(heads)]
            frame = frames[index % len(frames)] if frames else None
            image = draw_thumbnail(frame, head, layout=index, size=size)
            buffer = io.BytesIO()
            image.save(buffer, format="PNG", optimize=True)
            thumbnails.append(
                {
                    "name": f"thumbnail-{kind}-{index + 1}.png",
                    "format": kind,
                    "text": head["text"],
                    "width": size[0],
                    "height": size[1],
                    "data": buffer.getvalue(),
                }
            )
    return {"captions": captions, "thumbnails": thumbnails}
