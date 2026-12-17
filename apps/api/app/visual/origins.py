"""The house look: a dark "case file" documentary built from simple images and motion graphics.

Every scene is a short film of beats on a near-black frame with one amber accent:
typed quotes, black-and-white framed photos with small labels, big number counters,
split-flap years, timelines, typed names and chapter cards. Elements arrive one at a
time while the camera pushes in slowly. Nothing here needs stock footage.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

WIDTH, HEIGHT, FPS = 1280, 720, 24
BG = (9, 9, 10)
AMBER = (245, 166, 35)
WHITE = (236, 236, 230)
DIM = (128, 128, 124)
FAINT = (34, 34, 36)
MIN_BEAT_SECONDS = 3.0
MAX_SCENE_SECONDS = 90.0

_SANS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
)
_SANS_BOLD = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
)
_MONO = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf",
)
_MONO_BOLD = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationMono-Bold.ttf",
)
_FONT_CACHE: dict[tuple[tuple[str, ...], int], Any] = {}


def _font(paths: tuple[str, ...], size: int) -> Any:
    key = (paths, size)
    if key not in _FONT_CACHE:
        font: Any = None
        for candidate in paths:
            if Path(candidate).is_file():
                try:
                    font = ImageFont.truetype(candidate, size=size)
                    break
                except OSError:
                    continue
        _FONT_CACHE[key] = font or ImageFont.load_default(size=size)
    return _FONT_CACHE[key]


def _ease(value: float) -> float:
    value = min(max(value, 0.0), 1.0)
    return 1 - (1 - value) ** 3


def _mix(colour: tuple[int, int, int], alpha: float) -> tuple[int, int, int]:
    alpha = min(max(alpha, 0.0), 1.0)
    return tuple(int(BG[i] + (colour[i] - BG[i]) * alpha) for i in range(3))  # type: ignore[return-value]


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: Any, width: int) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _spaced(text: str) -> str:
    return " ".join(text.upper())


def _base_frame() -> Image.Image:
    """Near-black frame with a soft centre glow, so the edges fall off like a vignette."""
    glow = Image.new("L", (WIDTH // 8, HEIGHT // 8), 0)
    ImageDraw.Draw(glow).ellipse(
        (WIDTH // 32, HEIGHT // 40, WIDTH // 8 - WIDTH // 32, HEIGHT // 8 - HEIGHT // 40), fill=26
    )
    glow = glow.filter(ImageFilter.GaussianBlur(14)).resize((WIDTH, HEIGHT), Image.BILINEAR)
    frame = Image.new("RGB", (WIDTH, HEIGHT), BG)
    frame.paste(Image.new("RGB", (WIDTH, HEIGHT), (30, 30, 32)), (0, 0), glow)
    return frame


def prepare_photo(path: str | Path, box: tuple[int, int]) -> Image.Image | None:
    """Any picture becomes a high-contrast black-and-white print cropped to the box."""
    try:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert("L")
    except (OSError, ValueError):
        return None
    image = ImageOps.autocontrast(image, cutoff=1)
    image = ImageEnhance.Contrast(image).enhance(1.25)
    return ImageOps.fit(image, box, Image.LANCZOS, centering=(0.5, 0.35)).convert("RGB")


class _Scene:
    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.base = _base_frame()
        self.photos: dict[tuple[str, int, int], Image.Image | None] = {}

    def photo(self, path: str, box: tuple[int, int]) -> Image.Image | None:
        key = (path, box[0], box[1])
        if key not in self.photos:
            self.photos[key] = prepare_photo(path, box)
        return self.photos[key]


def _typed(text: str, seconds: float, *, cps: float = 22.0) -> tuple[str, bool]:
    shown = int(max(seconds, 0) * cps)
    return text[:shown], shown < len(text)


def _cursor(draw: ImageDraw.ImageDraw, x: float, y: float, size: int, seconds: float) -> None:
    if int(seconds * 2.4) % 2 == 0:
        draw.rectangle((x + 4, y + 2, x + 4 + size * 0.55, y + size * 1.05), fill=AMBER)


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


def _draw_quote(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    draw = ImageDraw.Draw(frame)
    font = _font(_SANS, 44)
    text = f"\u201c{str(beat.get('text') or '').strip()}\u201d"
    lines = _wrap(draw, text, font, WIDTH - 320)[:6]
    top = HEIGHT / 2 - (len(lines) * 62 + 110) / 2
    label = str(beat.get("label") or "ON THE RECORD")
    draw.text((160, top), _spaced(label)[:80], font=_font(_MONO, 14), fill=_mix(AMBER, t / 0.5))
    budget = int(max(t - 0.3, 0) * 28)
    highlight = str(beat.get("highlight") or "")
    y = top + 44
    cursor_at = (160.0, y)
    typing = budget < len(text)
    for line in lines:
        if budget <= 0:
            break
        visible = line[:budget]
        budget -= len(line) + 1
        draw.text((160, y), visible, font=font, fill=WHITE)
        span = _highlight_span(line, highlight)
        if span and span[0] < len(visible):
            part = visible[span[0] : span[1]]
            x0 = 160 + draw.textlength(line[: span[0]], font=font)
            draw.text((x0, y), part, font=font, fill=AMBER)
            draw.line(
                (x0, y + 56, x0 + draw.textlength(part, font=font), y + 56), fill=AMBER, width=3
            )
        cursor_at = (160 + draw.textlength(visible, font=font), y)
        y += 62
    if typing:
        _cursor(draw, cursor_at[0], cursor_at[1], 44, t)
    # A quiet waveform strip under the quote, like a recording being played back.
    base_y = top + 44 + len(lines) * 62 + 44
    for i in range(110):
        level = abs(math.sin(i * 0.55 + t * 3.1) * math.sin(i * 0.17 + 1.3)) * 22 + 2
        draw.line(
            (160 + i * 7, base_y - level, 160 + i * 7, base_y + level), fill=_mix(AMBER, 0.55)
        )


def _draw_photo(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    draw = ImageDraw.Draw(frame)
    images = [str(item) for item in beat.get("images") or []][:3]
    labels = [str(item) for item in beat.get("labels") or []]
    count = max(len(images), 1)
    box = {1: (620, 400), 2: (430, 380), 3: (320, 360)}[count]
    gap = 34
    total = count * box[0] + (count - 1) * gap
    x = (WIDTH - total) // 2
    y = (HEIGHT - box[1]) // 2 - 30
    for index in range(count):
        appear = _ease((t - 0.2 - index * 1.4) / 0.7)
        if appear <= 0:
            x += box[0] + gap
            continue
        offset = int((1 - appear) * 40)
        photo = scene.photo(images[index], box) if index < len(images) else None
        left, top = x + offset, y
        draw.rectangle(
            (left - 5, top - 5, left + box[0] + 5, top + box[1] + 5), fill=_mix(WHITE, appear)
        )
        if photo is not None:
            frame.paste(Image.blend(Image.new("RGB", box, BG), photo, appear), (left, top))
        else:
            draw.rectangle((left, top, left + box[0], top + box[1]), fill=(16, 16, 17))
            mark = _font(_MONO_BOLD, 120)
            draw.text(
                (left + box[0] / 2, top + box[1] / 2),
                "?",
                font=mark,
                fill=_mix(AMBER, appear),
                anchor="mm",
            )
        if index < len(labels) and labels[index]:
            draw.text(
                (left, top + box[1] + 18),
                _spaced(labels[index])[:60],
                font=_font(_MONO, 14),
                fill=_mix(DIM, appear),
            )
        x += box[0] + gap


def _draw_number(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    draw = ImageDraw.Draw(frame)
    value = str(beat.get("value") or "")
    match = re.search(r"\d[\d,]*(?:\.\d+)?", value)
    shown = value
    if match:
        raw = match.group(0)
        target = float(raw.replace(",", ""))
        current = target * _ease(t / 1.6)
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        text = (
            f"{current:,.{decimals}f}"
            if "," in raw or target >= 1000
            else f"{current:.{decimals}f}"
        )
        shown = value[: match.start()] + text + value[match.end() :]
    draw.text(
        (WIDTH / 2, HEIGHT / 2 - 40), shown, font=_font(_SANS_BOLD, 120), fill=WHITE, anchor="mm"
    )
    label = str(beat.get("label") or "")
    if label:
        draw.text(
            (WIDTH / 2, HEIGHT / 2 + 60),
            _spaced(label)[:70],
            font=_font(_MONO, 15),
            fill=_mix(AMBER, (t - 0.8) / 0.6),
            anchor="mm",
        )


def _draw_year(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    draw = ImageDraw.Draw(frame)
    year = str(beat.get("value") or "")[:4]
    start = str(beat.get("from") or "")[:4]
    if start.isdigit() and year.isdigit():
        year = str(int(int(start) + (int(year) - int(start)) * _ease(t / 1.8)))
    tile_w, tile_h, gap = 110, 150, 12
    x = (WIDTH - (len(year) * tile_w + (len(year) - 1) * gap)) // 2
    y = HEIGHT // 2 - tile_h // 2 - 30
    for digit in year:
        draw.rounded_rectangle((x, y, x + tile_w, y + tile_h), radius=6, fill=(22, 22, 24))
        draw.line((x, y + tile_h // 2, x + tile_w, y + tile_h // 2), fill=BG, width=2)
        draw.text(
            (x + tile_w / 2, y + tile_h / 2),
            digit,
            font=_font(_MONO_BOLD, 118),
            fill=AMBER,
            anchor="mm",
        )
        x += tile_w + gap
    label = str(beat.get("label") or "")
    if label:
        draw.text(
            (WIDTH / 2, y + tile_h + 34),
            _spaced(label)[:70],
            font=_font(_MONO, 13),
            fill=_mix(DIM, (t - 0.6) / 0.6),
            anchor="mm",
        )


def _draw_timeline(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    draw = ImageDraw.Draw(frame)
    events = [e for e in beat.get("events") or [] if isinstance(e, dict)][:5]
    y = HEIGHT // 2
    reach = _ease(t / max(len(events) * 1.1, 1.5))
    draw.line((140, y, 140 + (WIDTH - 280) * reach, y), fill=_mix(DIM, 0.6), width=2)
    for index, event in enumerate(events):
        x = 140 + (WIDTH - 280) * (index + 0.5) / max(len(events), 1)
        appear = _ease((t - 0.3 - index * 1.1) / 0.6)
        if appear <= 0:
            continue
        draw.ellipse((x - 6, y - 6, x + 6, y + 6), fill=_mix(AMBER, appear))
        up = index % 2 == 0
        date_y = y - 104 if up else y + 26
        draw.text(
            (x, date_y),
            _spaced(str(event.get("date") or ""))[:30],
            font=_font(_MONO_BOLD, 15),
            fill=_mix(AMBER, appear),
            anchor="ma",
        )
        lines = _wrap(draw, str(event.get("label") or ""), _font(_SANS, 22), 250)[:2]
        for offset, line in enumerate(lines):
            draw.text(
                (x, date_y + 26 + offset * 27),
                line,
                font=_font(_SANS, 22),
                fill=_mix(WHITE, appear),
                anchor="ma",
            )


def _draw_name(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    draw = ImageDraw.Draw(frame)
    font = _font(_MONO_BOLD, 58)
    full = str(beat.get("text") or "").upper()[:30]
    text, typing = _typed(full, t - 0.2, cps=14)
    x, y = int((WIDTH - draw.textlength(full, font=font)) / 2), HEIGHT // 2 - 60
    for i in range(46):
        if (i * 37) % 11 < 3:
            dx, dy = x + i * 14, y - 60 + ((i * 53) % 34)
            draw.rectangle(
                (dx, dy, dx + 3, dy + 3), fill=_mix(AMBER, 0.5 + 0.5 * math.sin(t * 2 + i))
            )
    draw.text((x, y), text, font=font, fill=AMBER)
    _cursor(draw, x + draw.textlength(text, font=font), y, 58, t if not typing else 0)
    label = str(beat.get("label") or "")
    if label and not typing:
        draw.text((x, y + 86), _spaced(label)[:70], font=_font(_MONO, 13), fill=DIM)


def _draw_chapter(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    draw = ImageDraw.Draw(frame)
    number = f"{int(beat.get('number') or 1):02d}"
    draw.text(
        (WIDTH / 2, HEIGHT / 2 - 50), number, font=_font(_SANS_BOLD, 300), fill=FAINT, anchor="mm"
    )
    font = _font(_MONO_BOLD, 50)
    full = str(beat.get("text") or "").upper()[:34]
    text, typing = _typed(full, t - 0.4, cps=12)
    x = (WIDTH - draw.textlength(full, font=font)) / 2
    y = HEIGHT / 2 + 70
    draw.text((x, y), text, font=font, fill=WHITE)
    _cursor(draw, x + draw.textlength(text, font=font), y, 50, t if not typing else 0)
    reach = 110 * _ease(t / 1.2)
    draw.line((WIDTH / 2 - reach, y + 84, WIDTH / 2 + reach, y + 84), fill=AMBER, width=2)


def _draw_statement(scene: _Scene, frame: Image.Image, beat: dict[str, Any], t: float) -> None:
    draw = ImageDraw.Draw(frame)
    font = _font(_SANS, 44)
    lines = _wrap(draw, str(beat.get("text") or ""), font, WIDTH - 360)[:4]
    highlight = str(beat.get("highlight") or "").lower()
    y = HEIGHT / 2 - len(lines) * 30 - 20
    for index, line in enumerate(lines):
        appear = _ease((t - 0.2 - index * 0.45) / 0.6)
        x = (WIDTH - draw.textlength(line, font=font)) / 2
        draw.text((x, y + (1 - appear) * 12), line, font=font, fill=_mix(WHITE, appear))
        if highlight and highlight in line.lower():
            start = line.lower().index(highlight)
            x0 = x + draw.textlength(line[:start], font=font)
            part = line[start : start + len(highlight)]
            draw.text((x0, y + (1 - appear) * 12), part, font=font, fill=_mix(AMBER, appear))
        y += 60


_DRAW = {
    "quote": _draw_quote,
    "photo": _draw_photo,
    "number": _draw_number,
    "year": _draw_year,
    "timeline": _draw_timeline,
    "name": _draw_name,
    "chapter": _draw_chapter,
    "statement": _draw_statement,
}


def render_frame(scene: _Scene, beat: dict[str, Any], t: float, seconds: float) -> Image.Image:
    frame = scene.base.copy()
    _DRAW.get(str(beat.get("kind")), _draw_statement)(scene, frame, beat, t)
    draw = ImageDraw.Draw(frame)
    if scene.tag:
        draw.text((40, 30), _spaced(scene.tag)[:60], font=_font(_MONO, 13), fill=DIM)
    # Slow push-in across the beat, then a short fade at each end.
    zoom = 1 + 0.035 * (t / max(seconds, 0.1))
    if zoom > 1.001:
        w, h = int(WIDTH / zoom), int(HEIGHT / zoom)
        left, top = (WIDTH - w) // 2, (HEIGHT - h) // 2
        frame = frame.crop((left, top, left + w, top + h)).resize((WIDTH, HEIGHT), Image.BILINEAR)
    fade = min(t / 0.35, (seconds - t) / 0.35, 1.0)
    if fade < 1:
        frame = Image.blend(Image.new("RGB", (WIDTH, HEIGHT), BG), frame, max(fade, 0.0))
    return frame


def _ffmpeg() -> str:
    try:
        import imageio_ffmpeg

        return str(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:  # noqa: BLE001 - any import/lookup problem falls back to PATH
        found = shutil.which("ffmpeg")
        if not found:
            raise RuntimeError("ffmpeg is not installed, so scenes cannot be rendered.") from None
        return found


class OriginsRenderer:
    """Renders one scene (a list of beats) to an H.264 MP4."""

    def render_mp4(
        self,
        spec: dict[str, Any],
        *,
        output_path: str | Path,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        beats = [b for b in spec.get("beats") or [] if isinstance(b, dict)]
        if not beats:
            raise ValueError("An Origins scene needs at least one beat.")
        total = sum(max(float(b.get("seconds") or MIN_BEAT_SECONDS), 1.0) for b in beats)
        if total > MAX_SCENE_SECONDS:
            raise ValueError("An Origins scene is limited to 90 seconds.")
        scene = _Scene(str(spec.get("tag") or ""))
        command = [
            _ffmpeg(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{WIDTH}x{HEIGHT}", "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(output_path),
        ]  # fmt: skip
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)  # noqa: S603
        frames = 0
        try:
            assert process.stdin is not None
            for beat in beats:
                seconds = max(float(beat.get("seconds") or MIN_BEAT_SECONDS), 1.0)
                for index in range(int(round(seconds * FPS))):
                    if cancel_event is not None and cancel_event.is_set():
                        raise RuntimeError("Render cancelled.")
                    process.stdin.write(render_frame(scene, beat, index / FPS, seconds).tobytes())
                    frames += 1
            process.stdin.close()
            stderr = process.stderr.read() if process.stderr else b""
            if process.wait(timeout=120) != 0:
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
        }


# --------------------------------------------------------------------------- planning

_QUOTE = re.compile(r"[\u201c\"]([^\u201d\"]{24,220})[\u201d\"]")
_YEAR = re.compile(r"\b(1[5-9]\d{2}|20\d{2})\b")
_DATE = re.compile(
    r"\b(?:(?:January|February|March|April|May|June|July|August|September|October|November|"
    r"December)\s+(?:\d{1,2}(?:st|nd|rd|th)?,?\s+)?)?(1[5-9]\d{2}|20\d{2})\b"
)
_FIGURE = re.compile(
    r"(?:[$\u00a3\u20ac]\s?\d[\d,.]*(?:\s?(?:million|billion|trillion))?"
    r"|\b\d[\d,.]*\s?(?:million|billion|trillion|percent|%))",
    re.IGNORECASE,
)
_NAME = re.compile(r"\b([A-Z][a-z]+(?:\s[A-Z][a-z]+){1,2})\b")
_STOP_NAMES = {"The", "In", "On", "At", "But", "And", "It", "He", "She", "They", "This", "That"}


def _sentences(text: str) -> list[str]:
    return [
        s.strip()
        for s in re.split(r"(?<=[.!?][\"\u201d])\s+|(?<=[.!?])\s+", text.strip())
        if s.strip()
    ]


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
) -> list[dict[str, Any]]:
    """Choose the beats a scene needs from what its narration actually says."""
    images = list(images or [])
    labels = list(image_labels or [])
    sentences = _sentences(narration)
    beats: list[dict[str, Any]] = []
    if opens_chapter and chapter_title:
        beats.append({"kind": "chapter", "number": chapter_number or 1, "text": chapter_title})
    quote = _QUOTE.search(narration)
    if quote:
        words = quote.group(1).split()
        beats.append(
            {
                "kind": "quote",
                "text": quote.group(1),
                "highlight": " ".join(words[-3:]).rstrip(".,!?"),
                "label": "On the record",
            }
        )
    dated = []
    for sentence in sentences:
        match = _DATE.search(sentence)
        if match:
            rest = sentence.replace(match.group(0), "").strip(" ,.")
            rest = re.sub(r"^(?:On|In|By|During|Since)\s+", "", rest).strip(" ,")
            rest = rest[:1].upper() + rest[1:]
            dated.append({"date": match.group(0), "label": " ".join(rest.split()[:9])})
    if len(dated) >= 2:
        beats.append({"kind": "timeline", "events": dated[:5]})
    elif dated:
        year = _YEAR.search(dated[0]["date"])
        if year:
            beats.append({"kind": "year", "value": year.group(1), "label": dated[0]["label"]})
    figure = _FIGURE.search(narration)
    if figure:
        sentence = next((s for s in sentences if figure.group(0) in s), "")
        after = sentence.split(figure.group(0), 1)[-1].strip(" ,.")
        label = after if len(after.split()) >= 2 else sentence.replace(figure.group(0), "")
        label = label.strip(" ,.")
        beats.append(
            {
                "kind": "number",
                "value": figure.group(0).strip(),
                "label": " ".join(label.split()[:8]),
            }
        )
    names = [n for n in _NAME.findall(narration) if n.split()[0] not in _STOP_NAMES]
    if images:
        beats.append(
            {
                "kind": "photo",
                "images": images[:3],
                "labels": (labels + names + [title])[: len(images[:3])],
            }
        )
    elif names and not quote:
        beats.append({"kind": "name", "text": names[0], "label": title[:60]})
    used = " ".join(str(b.get("text") or b.get("value") or "") for b in beats)
    for sentence in sentences:
        if len(beats) >= max(2, int(seconds // 5)):
            break
        if 20 <= len(sentence) <= 150 and sentence[:30] not in used:
            words = [w.strip(".,;:!?") for w in sentence.split()]
            keyword = max(words, key=len) if words else ""
            beats.append({"kind": "statement", "text": sentence, "highlight": keyword})
    if not beats:
        beats.append({"kind": "statement", "text": title or chapter_title or "…"})
    budget = min(max(seconds, MIN_BEAT_SECONDS * len(beats)), MAX_SCENE_SECONDS)
    weights = [1.6 if b["kind"] in {"quote", "timeline", "photo"} else 1.0 for b in beats]
    scale = budget / sum(weights)
    for beat, weight in zip(beats, weights, strict=True):
        beat["seconds"] = round(max(weight * scale, 1.0), 2)
    return beats
