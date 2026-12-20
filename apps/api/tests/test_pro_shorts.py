"""The short-form editor: picking lines, cutting them, framing them, and captioning them."""

from __future__ import annotations

import subprocess
from pathlib import Path

from app.core.config import get_settings
from app.shorts import pro_edit
from app.shorts.pro_edit import Line, Piece, Word


def _line(index: int, text: str, start: float) -> Line:
    tokens = text.split()
    step = 0.32
    words = tuple(
        Word(token, start + i * step, start + i * step + 0.28) for i, token in enumerate(tokens)
    )
    return Line(index, text, start, start + len(tokens) * step, words)


def _film() -> list[Line]:
    texts = [
        "The canal opened to ships in the autumn of that year.",
        "Engineers moved earth across the desert for a decade.",
        "Workers dug the canal through sand and heat by hand.",
        "The canal cut the voyage from London to Bombay by weeks.",
        "Ships paid tolls that made the canal company rich.",
        "Then one ship blocked the canal for six days in 2021.",
        "Nobody expected a single ship to stop 400 vessels.",
        "Why did the canal matter so much to the world?",
        "The weather in the region is usually hot and dry.",
    ]
    lines = []
    clock = 0.5
    for index, text in enumerate(texts):
        line = _line(index, text, clock)
        lines.append(line)
        clock = line.end + 0.4
    return lines


def test_the_short_opens_on_a_striking_line_and_keeps_the_moment() -> None:
    lines = _film()
    window = (lines[2].start, lines[4].end)
    pieces = pro_edit.plan_parts(lines, window, min_seconds=5, max_seconds=40)
    roles = [piece.role for piece in pieces]
    assert roles[0] == "hook"
    assert "core" in roles
    hook = pieces[0]
    # The cold open comes from elsewhere in the film and is about the same thing.
    assert hook.start >= lines[5].start - 0.1
    assert any("canal" in word.text.lower() or "ship" in word.text.lower() for word in hook.words)
    # The core is played in the film's order, joined into one stretch.
    core = [piece for piece in pieces if piece.role == "core"]
    assert core[0].start <= window[0]
    assert len({piece.span for piece in core}) == 1


def test_the_short_stays_inside_its_length_and_long_stretches_are_cut_again() -> None:
    lines = _film()
    window = (lines[0].start, lines[6].end)
    pieces = pro_edit.plan_parts(lines, window, min_seconds=5, max_seconds=12)
    assert sum(piece.seconds for piece in pieces) <= 12 + 1.0
    long_piece = Piece(0.0, 14.0, [Word(f"w{i}", i * 0.5, i * 0.5 + 0.4) for i in range(28)])
    cut = pro_edit._recut([long_piece])  # noqa: SLF001
    assert len(cut) >= 3
    assert all(piece.seconds <= pro_edit.PIECE_SECONDS * 1.6 for piece in cut)
    assert cut[0].start == 0.0 and abs(cut[-1].end - 14.0) < 1e-6


def test_one_continuous_moment_is_kept_when_compiling_is_off() -> None:
    lines = _film()
    window = (lines[2].start, lines[4].end)
    pieces = pro_edit.plan_parts(lines, window, min_seconds=5, max_seconds=40, compile_parts=False)
    assert {piece.role for piece in pieces} == {"core"}


def test_captions_are_one_word_at_a_time_low_in_the_frame(tmp_path: Path) -> None:
    path = tmp_path / "c.ass"
    timed = [("The", 0.1, 0.3), ("ship", 0.3, 0.6), ("blocked", 0.6, 1.0), ("400", 1.0, 1.4)]
    pro_edit.write_ass(path, timed, style="bold_pop", title="THE SHIP", length=5.0)
    text = path.read_text()
    events = [row for row in text.splitlines() if row.startswith("Dialogue: 0,")]
    assert len(events) == 4
    assert all(len(row.split(",,")[-1].split("}")[-1].split()) == 1 for row in events)
    # Numbers stand out in the key colour.
    assert "\\c&H0000D4FF&}400" in events[-1]
    style = next(row for row in text.splitlines() if row.startswith("Style: Word"))
    assert style.split(",")[-5] == "2"  # bottom-centred
    assert int(style.split(",")[-2]) >= 400  # lifted into the lower part, above the UI
    assert pro_edit.headline("The ship that stopped the world trade") == (
        "THE SHIP THAT\\NSTOPPED THE\\NWORLD"
    )


def test_a_short_is_rendered_upright_from_parts_of_a_wide_film(tmp_path: Path) -> None:
    settings = get_settings()
    film = tmp_path / "wide.mp4"
    made = subprocess.run(  # noqa: S603 - fixed arguments
        [
            settings.video_ffmpeg_executable,
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=30:duration=12",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=330:duration=12",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(film),
        ],
        capture_output=True,
        check=False,
    )
    assert made.returncode == 0, made.stderr.decode()[-300:]
    words = [Word(f"word{i}", 0.2 + i * 0.4, 0.5 + i * 0.4) for i in range(25)]
    pieces = [
        Piece(8.0, 10.0, [w for w in words if 8.0 <= w.start < 10.0], role="hook", span=0),
        Piece(1.0, 3.0, [w for w in words if 1.0 <= w.start < 3.0], role="core", span=1),
        Piece(3.0, 5.0, [w for w in words if 3.0 <= w.start < 5.0], role="core", span=1),
    ]
    ffmpeg = settings.video_ffmpeg_executable
    pro_edit.frame_pieces(ffmpeg, film, pieces, source_ratio=16 / 9)
    assert all(piece.framing for piece in pieces)
    pieces[2].framing = "split"
    pieces[2].face_height = 0.2
    output, length, edit = pro_edit.render_short(
        ffmpeg,
        film,
        pieces,
        source_size=(640, 360),
        has_audio=True,
        work_dir=tmp_path / "out",
        title="Six days that stopped the world",
    )
    assert output.is_file()
    assert 5.0 <= length <= 6.5
    assert [piece["role"] for piece in edit] == ["hook", "core", "core"]
    probe = subprocess.run(  # noqa: S603 - fixed arguments
        [
            settings.video_ffprobe_executable,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height:format=duration",
            "-of",
            "json",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert '"width": 1080' in probe.stdout and '"height": 1920' in probe.stdout
    assert '"codec_type": "audio"' in probe.stdout
    assert (tmp_path / "out" / "captions" / "captions.srt").read_text().strip()


def test_story_captions_show_short_phrases_mid_frame_like_the_references(tmp_path: Path) -> None:
    path = tmp_path / "s.ass"
    words = [
        "Why",
        "does",
        "nobody",
        "smile",
        "in",
        "old",
        "photos?",
        "The",
        "first",
        "cameras",
        "were",
        "slow.",
    ]
    timed = [(word, i * 0.3, i * 0.3 + 0.28) for i, word in enumerate(words)]
    title = pro_edit.headline("Why does nobody smile in old photos?", words=8)
    pro_edit.write_ass(path, timed, style="story", title=title, length=6.0)
    text = path.read_text()
    events = [row for row in text.splitlines() if row.startswith("Dialogue: 0,")]
    assert all(1 <= len(row.split(",,")[-1].split()) <= 3 for row in events)
    style = next(row for row in text.splitlines() if row.startswith("Style: Word"))
    assert int(style.split(",")[-2]) >= int(pro_edit.HEIGHT * 0.35)  # middle of the frame
    title_style = next(row for row in text.splitlines() if row.startswith("Style: Title"))
    assert title_style.split(",")[15] == "3"  # boxed headline
    title_event = next(row for row in text.splitlines() if row.startswith("Dialogue: 1,"))
    assert "\\c&H0000D4FF&}" in title_event  # last headline line in yellow


def test_a_short_that_opens_on_a_question_uses_it_as_the_headline() -> None:
    words = [
        Word(w, i * 0.3, i * 0.3 + 0.25)
        for i, w in enumerate(
            ["So", "where", "does", "that", "money", "come", "from?", "Tickets", "first."]
        )
    ]
    assert pro_edit.opening_question(words) == "So where does that money come from?"
    plain = [Word(w, i * 0.3, i * 0.3 + 0.25) for i, w in enumerate(["Tickets", "first.", "Then?"])]
    assert pro_edit.opening_question(plain) == ""
