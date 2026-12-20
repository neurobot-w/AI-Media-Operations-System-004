"""Edit a long video into a short the way short-form channels cut them.

The short is put together from the script lines the film speaks, not cut as one block:

1. ``plan_parts`` picks the lines. The moment the system chose is the core. A striking line
   from elsewhere in the film about the same subject (a number, a question, a twist) can
   open the short as a cold open, and one more line can close it. Long pauses are cut.
2. Every stretch of the core is cut again every few seconds, alternating a wide and a tight
   framing, so the picture never sits still.
3. ``render_short`` frames each piece for a phone. A face is kept in the middle of the
   frame. A small person in a wide shot gets a split screen: the scene on top, the person
   close up below. A wide picture with no face sits on a blurred copy of itself. Every
   piece pushes in slowly and punches in on the words that matter.
4. Captions are one word at a time, low in the frame, key words in yellow. The first two
   seconds carry a headline. Parts from different places in the film are joined with a
   quick transition; cuts inside one stretch are hard cuts.

Face finding uses OpenCV's bundled Haar cascade: no model download, no network.
"""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

WIDTH, HEIGHT, FPS = 1080, 1920, 30
TRANSITION = 0.22
TRANSITIONS = ("zoomin", "slideup", "smoothleft", "fadewhite")
# A stretch longer than this is cut again. The reference shorts change picture every
# two to three seconds.
PIECE_SECONDS = 3.0
FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’%$.,-]*")
_STOP = set(
    [
        "the",
        "and",
        "that",
        "this",
        "with",
        "from",
        "have",
        "has",
        "had",
        "was",
        "were",
        "are",
        "for",
        "not",
        "but",
        "you",
        "your",
        "they",
        "them",
        "their",
        "there",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "will",
        "would",
        "could",
        "should",
        "into",
        "onto",
        "than",
        "then",
        "been",
        "being",
        "about",
        "after",
        "before",
        "over",
        "under",
        "more",
        "most",
        "some",
        "such",
        "only",
        "also",
        "just",
        "like",
        "very",
        "said",
        "says",
        "its",
        "it's",
        "our",
        "out",
        "off",
        "his",
        "her",
        "hers",
        "him",
        "she",
        "he",
        "we",
        "us",
        "i",
        "a",
        "an",
        "of",
        "to",
        "in",
        "on",
        "at",
        "by",
        "as",
        "is",
        "be",
        "or",
        "if",
        "so",
        "do",
        "does",
        "did",
        "no",
        "yes",
        "all",
        "any",
        "each",
        "one",
        "two",
    ]
)
_POWER = {
    "but",
    "never",
    "nobody",
    "only",
    "secret",
    "most",
    "first",
    "last",
    "biggest",
    "why",
    "how",
    "million",
    "billion",
    "refused",
    "still",
    "even",
    "every",
    "nothing",
    "everyone",
    "truth",
    "real",
    "dead",
    "died",
    "killed",
    "missing",
    "vanished",
    "sold",
}
_NUMBER_WORDS = {
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "hundred",
    "thousand",
    "million",
    "billion",
    "half",
    "double",
}


# --------------------------------------------------------------------------- planning


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float


@dataclass(frozen=True)
class Line:
    """One spoken sentence of the film, in seconds of the source."""

    index: int
    text: str
    start: float
    end: float
    words: tuple[Word, ...] = ()

    @property
    def seconds(self) -> float:
        return self.end - self.start


@dataclass
class Piece:
    """A stretch of the source that becomes one shot of the short."""

    start: float
    end: float
    words: list[Word]
    role: str = "core"  # hook | core | payoff
    span: int = 0  # pieces of one span are contiguous in the source
    framing: str = ""  # filled in by the renderer: fill | tight | split | framed
    focus: tuple[float, float] = (0.5, 0.42)
    face_height: float = 0.0
    punches: list[float] = field(default_factory=list)  # seconds into the piece

    @property
    def seconds(self) -> float:
        return self.end - self.start


def lines_from_transcript(transcript: Any) -> list[Line]:
    """The film's sentences, with word timings, in seconds."""
    fps = transcript.fps_num / max(1, transcript.fps_den)
    lines: list[Line] = []
    for sentence in transcript.sentences:
        start, end = sentence.start_frame / fps, sentence.end_frame / fps
        words = tuple(
            Word(
                str(item.get("word") or "").strip(),
                item["start_frame"] / fps,
                item["end_frame"] / fps,
            )
            for item in sentence.word_timings or ()
            if str(item.get("word") or "").strip()
        )
        if not words:
            words = _even_words(sentence.text, start, end)
        lines.append(Line(sentence.index, sentence.text, start, end, words))
    return lines


def _even_words(text: str, start: float, end: float) -> tuple[Word, ...]:
    tokens = text.split()
    if not tokens:
        return ()
    step = max(0.05, (end - start) / len(tokens))
    return tuple(
        Word(token, start + i * step, start + (i + 1) * step) for i, token in enumerate(tokens)
    )


def _stem(word: str) -> str:
    word = word.lower().strip(".,'’%$-")
    for ending in ("'s", "’s", "ies", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)] + ("y" if ending == "ies" else "")
    return word


def _terms(text: str) -> set[str]:
    return {
        _stem(word) for word in _WORD.findall(text) if len(word) >= 3 and word.lower() not in _STOP
    }


def strength(line: Line) -> float:
    """How hard a line hits on its own: numbers, questions, turns, a short punchy length."""
    words = [word.lower().strip(".,!?'’") for word in line.text.split()]
    score = 0.0
    if any(re.search(r"\d", word) for word in words) or any(w in _NUMBER_WORDS for w in words):
        score += 2.0
    if line.text.rstrip().endswith("?"):
        score += 1.5
    score += min(2.0, sum(1.0 for word in words if word in _POWER))
    if 6 <= len(words) <= 24:
        score += 0.5
    if len(words) > 32 or line.seconds > 11:
        score -= 1.5
    return score


def is_key_word(word: str, *, first: bool) -> bool:
    """Words a short shows in yellow and punches in on."""
    clean = word.strip(".,!?;:\"'’“”()")
    if not clean:
        return False
    if re.search(r"\d", clean) or clean.lower() in _NUMBER_WORDS or clean.lower() in _POWER:
        return True
    return clean[0].isupper() and not first and len(clean) >= 4 and clean.lower() not in _STOP


def plan_parts(
    lines: list[Line],
    window: tuple[float, float],
    *,
    min_seconds: float,
    max_seconds: float,
    compile_parts: bool = True,
) -> list[Piece]:
    """The pieces of the short, in the order they play."""
    core = [line for line in lines if line.start >= window[0] - 0.1 and line.end <= window[1] + 0.1]
    if not core:
        return [Piece(window[0], window[1], [], role="core")]
    chosen: list[tuple[str, Line]] = [("core", line) for line in core]
    if compile_parts:
        core_terms = set().union(*(_terms(line.text) for line in core))
        outside = [
            line
            for line in lines
            if (line.end <= window[0] or line.start >= window[1]) and 1.2 <= line.seconds <= 8.0
        ]

        def related(line: Line) -> int:
            return len(_terms(line.text) & core_terms)

        hooks = sorted(
            (line for line in outside if related(line) >= 2 and strength(line) >= 2.5),
            key=lambda line: strength(line) + 0.4 * related(line),
            reverse=True,
        )
        if hooks and strength(hooks[0]) > strength(core[0]) + 0.5:
            chosen.insert(0, ("hook", hooks[0]))
        used = {line.index for _, line in chosen}
        payoffs = sorted(
            (
                line
                for line in outside
                if line.start >= window[1]
                and line.index not in used
                and related(line) >= 2
                and strength(line) >= 2.0
            ),
            key=lambda line: strength(line) + 0.4 * related(line),
            reverse=True,
        )
        if payoffs:
            chosen.append(("payoff", payoffs[0]))

    def total() -> float:
        return sum(line.seconds for _, line in chosen) + 0.2 * len(chosen)

    while total() > max_seconds and sum(1 for role, _ in chosen if role == "core") > 1:
        # Drop the extra lines first, then shorten the core from its end.
        extra = [i for i, (role, _) in enumerate(chosen) if role == "payoff"]
        if extra:
            chosen.pop(extra[0])
            continue
        last_core = max(i for i, (role, _) in enumerate(chosen) if role == "core")
        chosen.pop(last_core)
    if total() > max_seconds:
        chosen = [item for item in chosen if item[0] == "core"]

    pieces: list[Piece] = []
    span = -1
    previous: Line | None = None
    for role, line in chosen:
        joined = (
            previous is not None
            and pieces
            and pieces[-1].role == role
            and line.index == previous.index + 1
            and line.start - previous.end < 0.6
        )
        if joined:
            pieces[-1].end = line.end
            pieces[-1].words.extend(line.words)
        else:
            span += 1
            pieces.append(Piece(line.start, line.end, list(line.words), role=role, span=span))
        previous = line
    for piece in pieces:
        piece.start = max(0.0, piece.start - 0.06)
        piece.end = piece.end + 0.12
    return _recut(pieces)


def _recut(pieces: list[Piece]) -> list[Piece]:
    """Cut long stretches again at word gaps, so a shot lasts a few seconds."""
    out: list[Piece] = []
    for piece in pieces:
        if piece.seconds <= PIECE_SECONDS * 1.4 or len(piece.words) < 6:
            out.append(piece)
            continue
        count = max(2, round(piece.seconds / PIECE_SECONDS))
        target = piece.seconds / count
        cuts: list[float] = []
        for k in range(1, count):
            ideal = piece.start + k * target
            gaps = [
                (abs((a.end + b.start) / 2 - ideal), (a.end + b.start) / 2)
                for a, b in zip(piece.words, piece.words[1:], strict=False)
                if piece.start + 1.2 < (a.end + b.start) / 2 < piece.end - 1.2
            ]
            if gaps:
                cuts.append(min(gaps)[1])
        bounds = [piece.start, *sorted(set(cuts)), piece.end]
        for a, b in zip(bounds, bounds[1:], strict=False):
            if b - a < 0.8:
                continue
            words = [w for w in piece.words if a <= (w.start + w.end) / 2 < b]
            out.append(Piece(a, b, words, role=piece.role, span=piece.span))
    return out


# --------------------------------------------------------------------------- looking


def _frame(ffmpeg: str, source: Path, at: float) -> Any:
    import cv2
    import numpy as np

    result = subprocess.run(  # noqa: S603 - fixed argument list, no shell
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{at:.3f}",
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-vf",
            "scale=640:-2",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ],
        capture_output=True,
        timeout=60,
        check=False,
    )
    if result.returncode != 0 or not result.stdout:
        return None
    return cv2.imdecode(np.frombuffer(result.stdout, dtype=np.uint8), cv2.IMREAD_COLOR)


_CASCADE: Any = None


def _faces(image: Any) -> list[tuple[float, float, float, float]]:
    """Faces as (centre x, centre y, width, height), all as fractions of the frame."""
    global _CASCADE
    import cv2

    if _CASCADE is None:
        _CASCADE = cv2.CascadeClassifier(
            str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml")
        )
    grey = cv2.equalizeHist(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
    h, w = grey.shape
    found = _CASCADE.detectMultiScale(
        grey, scaleFactor=1.1, minNeighbors=6, minSize=(max(24, h // 14),) * 2
    )
    return [((x + fw / 2) / w, (y + fh / 2) / h, fw / w, fh / h) for x, y, fw, fh in found]


def _detail_centre(image: Any) -> tuple[float, float, float]:
    """Where the picture's detail sits (x, y) and how wide it spreads (0 to 1)."""
    import cv2
    import numpy as np

    grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype("float32")
    energy = np.abs(cv2.Sobel(grey, cv2.CV_32F, 1, 0)) + np.abs(cv2.Sobel(grey, cv2.CV_32F, 0, 1))
    total = float(energy.sum()) or 1.0
    cols, rows = energy.sum(axis=0), energy.sum(axis=1)
    cx = float((cols * np.arange(cols.size)).sum() / total / cols.size)
    cy = float((rows * np.arange(rows.size)).sum() / total / rows.size)
    # Breadth: how much of the width holds 80% of the detail. A face or one object is
    # narrow; a quote card, a chart, or a row of photos is wide.
    share = np.cumsum(cols) / float(cols.sum() or 1.0)
    left = int(np.searchsorted(share, 0.1))
    right = int(np.searchsorted(share, 0.9))
    breadth = float((right - left) / cols.size)
    # Only a drawn layout (a flat background: cards, charts, collages) needs the whole width;
    # a camera shot is cropped to its subject.
    flat = float((energy < 8).mean())
    return cx, cy, breadth if flat > 0.45 else 0.0


def _look(ffmpeg: str, source: Path, piece: Piece, *, source_ratio: float) -> dict[str, Any]:
    """What one piece shows: a close face, a small person, a wide picture, or a plain scene."""
    faces: list[tuple[float, float, float, float]] = []
    details: list[tuple[float, float, float]] = []
    samples = [piece.start + piece.seconds * f for f in (0.25, 0.5, 0.75)]
    for at in samples:
        image = _frame(ffmpeg, source, at)
        if image is None:
            continue
        found = _faces(image)
        if found:
            faces.append(max(found, key=lambda f: f[2] * f[3]))
        details.append(_detail_centre(image))

    def middle(values: list[float]) -> float:
        return sorted(values)[len(values) // 2]

    if len(faces) >= 2:
        height = middle([f[3] for f in faces])
        return {
            "kind": "face" if height >= 0.16 else "split",
            "focus": (middle([f[0] for f in faces]), middle([f[1] for f in faces])),
            "face": height,
        }
    if details:
        breadth = middle([d[2] for d in details])
        # A drawn layout wider than an upright crop of it would be cut, so it is shown whole.
        upright = (WIDTH / HEIGHT) / max(source_ratio, 0.01)
        wide = source_ratio > 1.2 and breadth > upright * 1.1
        return {
            "kind": "framed" if wide else "fill",
            "focus": (middle([d[0] for d in details]), middle([d[1] for d in details])),
            "face": 0.0,
        }
    return {"kind": "fill", "focus": (0.5, 0.42), "face": 0.0}


def frame_pieces(ffmpeg: str, source: Path, pieces: list[Piece], *, source_ratio: float) -> None:
    """Choose how each piece is framed for a phone, keeping faces in the middle.

    Each piece is looked at on its own. Back-to-back pieces with the same look alternate
    between a wider and a tighter framing, so a cut inside one stretch still reads as a cut.
    """
    previous: tuple[int, str, str] | None = None
    for piece in pieces:
        look = _look(ffmpeg, source, piece, source_ratio=source_ratio)
        piece.focus = look["focus"]
        piece.face_height = look["face"]
        first = {"face": "fill", "split": "split", "framed": "framed", "fill": "fill"}[look["kind"]]
        second = {"face": "tight", "split": "tight", "framed": "framed", "fill": "tight"}[
            look["kind"]
        ]
        repeat = previous is not None and previous[0] == piece.span and previous[1] == look["kind"]
        piece.framing = second if repeat and previous[2] == first else first
        previous = (piece.span, look["kind"], piece.framing)
    for piece in pieces:
        first_word = True
        last = -10.0
        for word in piece.words:
            if is_key_word(word.text, first=first_word) and word.start - last >= 2.0:
                piece.punches.append(max(0.0, word.start - piece.start))
                last = word.start
            first_word = word.text.rstrip().endswith((".", "?", "!"))


# --------------------------------------------------------------------------- rendering


def _zoom(piece: Piece, base: float) -> str:
    frames = max(1, round(piece.seconds * FPS))
    terms = [f"{base:.3f}+0.06*on/{frames}"]
    for at in piece.punches[:4]:
        a = round(at * FPS)
        terms.append(f"0.07*between(on,{a},{a + round(0.55 * FPS)})")
    return "+".join(terms)


def _zoompan(z: str, size: str, fx: float = 0.5, fy: float = 0.5) -> str:
    x = f"max(0,min(iw-iw/zoom,iw*{fx:.3f}-iw/zoom/2))"
    y = f"max(0,min(ih-ih/zoom,ih*{fy:.3f}-ih/zoom/2))"
    return f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s={size}:fps={FPS}"


def piece_graph(piece: Piece, source_w: int, source_h: int) -> str:
    """The filter graph that frames one piece as a 1080x1920 shot ([0:v] in, [v] out)."""
    fx, fy = piece.focus
    head = f"[0:v]fps={FPS},setsar=1"
    if piece.framing == "framed":
        # The picture keeps its whole layout, a little larger than the width, on a blurred
        # copy of itself.
        big = _even(WIDTH * 1.12)
        framed_h = _even(big * source_h / source_w)
        crop_x = int(max(0, min(big - WIDTH, fx * big - WIDTH / 2)))
        framed_size = f"{big}x{framed_h}"
        return (
            f"{head},split[a][b];"
            f"[a]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},"
            "boxblur=28:2,eq=brightness=-0.14:saturation=0.85[bg];"
            f"[b]scale={big}:{framed_h},{_zoompan(_zoom(piece, 1.0), framed_size)},"
            f"crop={WIDTH}:{framed_h}:{crop_x}:0[fg];"
            "[bg][fg]overlay=0:(H-h)/2-60,setsar=1,format=yuv420p[v]"
        )
    if piece.framing == "split":
        half = HEIGHT // 2
        face_h = max(0.08, piece.face_height) * source_h
        crop_h = _even(min(source_h, max(face_h * 3.4, source_h * 0.5)))
        crop_w = _even(min(source_w, crop_h * WIDTH / half))
        cx = int(max(0, min(source_w - crop_w, fx * source_w - crop_w / 2)))
        cy = int(max(0, min(source_h - crop_h, fy * source_h - crop_h * 0.45)))
        return (
            f"{head},split[a][b];"
            f"[a]scale={WIDTH}:{half}:force_original_aspect_ratio=increase,crop={WIDTH}:{half},"
            f"{_zoompan(_zoom(piece, 1.0), f'{WIDTH}x{half}')}[top];"
            f"[b]crop={crop_w}:{crop_h}:{cx}:{cy},scale={WIDTH}:{half}[bottom];"
            "[top][bottom]vstack,drawbox=x=0:y=ih/2-4:w=iw:h=8:color=0xFFD400@1:t=fill,"
            "setsar=1,format=yuv420p[v]"
        )
    crop_w = _even(min(source_w, source_h * WIDTH / HEIGHT))
    cx = int(max(0, min(source_w - crop_w, fx * source_w - crop_w / 2)))
    base = 1.18 if piece.framing == "tight" else 1.0
    return (
        f"{head},crop={crop_w}:{source_h}:{cx}:0,scale={WIDTH}:{HEIGHT}:flags=lanczos,"
        f"{_zoompan(_zoom(piece, base), f'{WIDTH}x{HEIGHT}', 0.5, min(0.6, max(0.3, fy)))},"
        "setsar=1,format=yuv420p[v]"
    )


def _even(value: float) -> int:
    return max(2, int(value) // 2 * 2)


def _ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h = int(seconds // 3600)
    m = int(seconds % 3600 // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _ass_text(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")")


CAPTION_LOOKS = {
    # name: (font size, colour of every word, colour of key words, boxed, words per card,
    #        height of the caption above the bottom, as a share of the frame)
    # "story" is the look of the reference shorts: a short phrase of two or three words
    # in the middle of the frame, key words in yellow. It is what "auto" picks.
    "story": (104, "&H00FFFFFF", "&H0000D4FF", False, 3, 0.38),
    "bold_pop": (150, "&H00FFFFFF", "&H0000D4FF", False, 1, 0.25),
    "highlight": (150, "&H0000D4FF", "&H0000D4FF", False, 1, 0.25),
    "boxed": (124, "&H00FFFFFF", "&H0000D4FF", True, 1, 0.25),
    "minimal": (88, "&H00FFFFFF", "&H00FFFFFF", False, 3, 0.25),
}


def opening_question(words: list[Word]) -> str:
    """The first sentence of the short when it is a question; the reference shorts open on one."""
    sentence: list[str] = []
    for word in words:
        sentence.append(word.text)
        if word.text.rstrip("\"'’”)").endswith((".", "!", "?")):
            break
    text = " ".join(sentence).strip()
    if text.endswith("?") and 3 <= len(sentence) <= 12:
        return text
    return ""


def headline(text: str, *, words: int = 6) -> str:
    """A few loud words for the first seconds, wrapped for a phone screen."""
    tokens = [t.strip("\"'“”") for t in text.split() if t.strip("\"'“”")][:words]
    lines: list[str] = []
    for token in tokens:
        if lines and len(lines[-1]) + len(token) < 15:
            lines[-1] = f"{lines[-1]} {token}"
        else:
            lines.append(token)
    return "\\N".join(_ass_text(line) for line in lines).upper()


def write_ass(
    path: Path,
    timed_words: list[tuple[str, float, float]],
    *,
    style: str,
    title: str,
    length: float,
) -> None:
    """Short caption cards timed to the voice; a boxed headline for the first seconds."""
    size, colour, key, boxed, per_card, height = CAPTION_LOOKS.get(style, CAPTION_LOOKS["bold_pop"])
    font = "Anton" if (FONTS_DIR / "Anton-Regular.ttf").is_file() else "DejaVu Sans"
    border = "3" if boxed else "1"
    outline = "16" if boxed else "7"
    back = "&HA0000000" if boxed else "&H64000000"
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {WIDTH}",
        f"PlayResY: {HEIGHT}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Word,{font},{size},{colour},&H000000FF,&H00000000,{back},0,0,0,0,100,100,1,0,"
        f"{border},{outline},3,2,60,60,{int(HEIGHT * height)},1",
        # The headline sits in black boxes, stacked, like the reference shorts' title cards.
        f"Style: Title,{font},128,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,1,0,"
        "3,14,0,8,60,60,330,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if title:
        if "\\N" in title:
            # The last line of the headline in yellow, the punch of the question.
            head, _, tail = title.rpartition("\\N")
            title = f"{head}\\N{{\\c{key}&}}{tail}"
        lines.append(
            f"Dialogue: 1,{_ass_time(0.05)},{_ass_time(min(2.6, length))},Title,,0,0,0,,"
            "{\\fad(120,220)\\fscx85\\fscy85\\t(0,140,\\fscx100\\fscy100)}" + title
        )
    cards: list[tuple[list[str], float, float]] = []
    group: list[tuple[str, float, float]] = []
    for item in timed_words:
        group.append(item)
        # A card never runs across the end of a sentence.
        if len(group) >= per_card or item[0].rstrip("\"'’”)").endswith((".", "!", "?")):
            cards.append(([w for w, _, _ in group], group[0][1], group[-1][2]))
            group = []
    if group:
        cards.append(([w for w, _, _ in group], group[0][1], group[-1][2]))
    first = True
    for k, (group, start, end) in enumerate(cards):
        nxt = cards[k + 1][1] if k + 1 < len(cards) else end + 0.3
        stop = min(max(end, start + 0.18), nxt, start + 1.2)
        if stop <= start:
            continue
        texts = []
        for word in group:
            clean = _ass_text(word.strip()).upper()
            if is_key_word(word, first=first):
                texts.append("{\\c" + key + "&}" + clean)
            else:
                texts.append(clean)
            first = word.rstrip().endswith((".", "?", "!"))
        pop = (
            ""
            if per_card > 1
            else "{\\fscx78\\fscy78\\t(0,90,\\fscx108\\fscy108)\\t(90,170,\\fscx100\\fscy100)}"
        )
        lines.append(
            f"Dialogue: 0,{_ass_time(start)},{_ass_time(stop)},Word,,0,0,0,,{pop}{' '.join(texts)}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _run(command: list[str], timeout: int) -> None:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603
    if result.returncode != 0:
        tail = (result.stderr or "")[-1200:]
        raise RuntimeError(f"ffmpeg failed: {tail}")


def render_short(
    ffmpeg: str,
    source: Path,
    pieces: list[Piece],
    *,
    source_size: tuple[int, int],
    has_audio: bool,
    work_dir: Path,
    caption_style: str = "bold_pop",
    title: str = "",
) -> tuple[Path, float, list[dict[str, Any]]]:
    """Render the pieces into one finished short; return its path, length and edit list."""
    work_dir.mkdir(parents=True, exist_ok=True)
    source_w, source_h = source_size
    files: list[Path] = []
    for k, piece in enumerate(pieces):
        out = work_dir / f"piece-{k:02d}.mp4"
        fade = min(0.04, piece.seconds / 4)
        audio = (
            f"[0:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"afade=t=in:d={fade:.3f},afade=t=out:st={piece.seconds - fade:.3f}:d={fade:.3f}[a]"
            if has_audio
            else f"anullsrc=channel_layout=stereo:sample_rate=48000,atrim=0:{piece.seconds:.3f}[a]"
        )
        _run(
            [
                ffmpeg,
                "-hide_banner",
                "-nostdin",
                "-y",
                "-ss",
                f"{piece.start:.3f}",
                "-t",
                f"{piece.seconds:.3f}",
                "-i",
                str(source),
                "-filter_complex",
                piece_graph(piece, source_w, source_h) + ";" + audio,
                "-map",
                "[v]",
                "-map",
                "[a]",
                "-t",
                f"{piece.seconds:.3f}",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "19",
                "-r",
                str(FPS),
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                str(out),
            ],
            timeout=max(240, int(piece.seconds * 40)),
        )
        files.append(out)

    # Join: a quick transition where the short jumps to another part of the film,
    # a hard cut inside one stretch.
    inputs: list[str] = []
    for path in files:
        inputs += ["-i", str(path)]
    graph: list[str] = []
    for k in range(len(pieces)):
        graph.append(f"[{k}:v]fps={FPS},setsar=1,setpts=PTS-STARTPTS,settb=AVTB[n{k}]")
        graph.append(f"[{k}:a]aresample=48000,asetpts=PTS-STARTPTS[m{k}]")
    current_v, current_a = "[n0]", "[m0]"
    length = pieces[0].seconds
    starts = [0.0]
    transition_index = 0
    for k in range(1, len(pieces)):
        jump = pieces[k].span != pieces[k - 1].span
        out_v, out_a = f"[v{k}]", f"[a{k}]"
        if jump:
            kind = TRANSITIONS[transition_index % len(TRANSITIONS)]
            transition_index += 1
            offset = max(0.0, length - TRANSITION)
            graph.append(
                f"{current_v}[n{k}]xfade=transition={kind}:duration={TRANSITION}:offset={offset:.3f}{out_v}"
            )
            graph.append(f"{current_a}[m{k}]acrossfade=d={TRANSITION}{out_a}")
            starts.append(offset)
            length = offset + pieces[k].seconds
        else:
            graph.append(f"{current_v}{current_a}[n{k}][m{k}]concat=n=2:v=1:a=1[c{k}]{out_a}")
            graph.append(f"[c{k}]settb=AVTB{out_v}")
            starts.append(length)
            length += pieces[k].seconds
        current_v, current_a = out_v, out_a

    timed: list[tuple[str, float, float]] = []
    for piece, start in zip(pieces, starts, strict=True):
        for word in piece.words:
            a = start + max(0.0, word.start - piece.start)
            b = start + min(piece.seconds, word.end - piece.start)
            if b > a and word.text:
                timed.append((word.text, a, b))
    timed.sort(key=lambda item: item[1])
    ass = work_dir / "captions.ass"
    question = opening_question(pieces[0].words) if pieces else ""
    write_ass(
        ass,
        timed,
        style=caption_style,
        title=headline(question, words=8) if question else headline(title),
        length=length,
    )
    escaped = str(ass).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    fonts = str(FONTS_DIR).replace(":", "\\:")
    graph.append(f"{current_v}subtitles='{escaped}':fontsdir='{fonts}',format=yuv420p[vout]")
    graph.append(f"{current_a}loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]")
    final = work_dir / "output.mp4"
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(graph),
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-r",
            str(FPS),
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(final),
        ],
        timeout=max(300, int(length * 30)),
    )
    for path in files:
        path.unlink(missing_ok=True)
    edit = [
        {
            "role": piece.role,
            "source_start": round(piece.start, 3),
            "source_end": round(piece.end, 3),
            "starts_at": round(start, 3),
            "framing": piece.framing,
            "punches": len(piece.punches),
        }
        for piece, start in zip(pieces, starts, strict=True)
    ]
    # Same place as the one-cut renderer, so the caption download finds it either way.
    (work_dir / "captions").mkdir(parents=True, exist_ok=True)
    (work_dir / "captions" / "captions.srt").write_text(_srt(timed), encoding="utf-8")
    return final, length, edit


def _srt(timed: list[tuple[str, float, float]]) -> str:
    def stamp(value: float) -> str:
        ms = int(round(value * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    blocks = []
    for i in range(0, len(timed), 3):
        group = timed[i : i + 3]
        blocks.append(
            f"{len(blocks) + 1}\n{stamp(group[0][1])} --> {stamp(group[-1][2])}\n"
            + " ".join(w for w, _, _ in group)
            + "\n"
        )
    return "\n".join(blocks)
