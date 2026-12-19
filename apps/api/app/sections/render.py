"""Picture for one section: render the shots, burn captions, mux the mix."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from app.visual import origins


class RenderFailed(RuntimeError):
    pass


def _ffmpeg() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


def _run(command: list[str], timeout: float = 900) -> None:
    done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603
    if done.returncode != 0:
        raise RenderFailed(f"ffmpeg failed: {done.stderr[-400:]}")


TEXT_ON_SCREEN = {"statement", "name", "quote"}


def caption_chunks(
    shots: list[dict[str, Any]], max_words: int = 3, max_chars: int = 24
) -> list[dict[str, Any]]:
    """Short caption phrases timed from the word alignment.

    No caption runs under a shot whose own text already shows the words (a statement or
    name card): the same sentence twice on screen is clutter.
    """
    words = [
        w
        for shot in shots
        if str(shot.get("kind")) not in TEXT_ON_SCREEN
        for w in shot["word_alignment"]
    ]
    chunks: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []

    def flush() -> None:
        if current:
            chunks.append(
                {
                    "text": " ".join(w["word"] for w in current),
                    "start": current[0]["start"],
                    "end": current[-1]["end"],
                    "words": [
                        {"word": w["word"], "start": w["start"], "end": w["end"]}
                        for w in current
                    ],
                }
            )
            current.clear()

    for word in words:
        text = " ".join(w["word"] for w in current + [word])
        gap = current and word["start"] - current[-1]["end"] > 0.45
        if current and (len(current) >= max_words or len(text) > max_chars or gap):
            flush()
        current.append(word)
        if word["word"].rstrip("\"'”’)")[-1:] in ".!?":
            flush()
    flush()
    for number, chunk in enumerate(chunks):
        following = chunks[number + 1]["start"] if number + 1 < len(chunks) else None
        chunk["end"] = round(
            min(chunk["end"] + 0.12, following) if following else chunk["end"] + 0.12, 3
        )
    return chunks


def _stamp(seconds: float) -> str:
    cs = int(round(max(seconds, 0.0) * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"


def _ass_colour(rgb: Any, alpha: int = 0) -> str:
    r, g, b = (int(c) for c in tuple(rgb)[:3])
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def write_ass(chunks: list[dict[str, Any]], path: Path, style: dict[str, Any] | None) -> Path:
    """Captions in a tall condensed face, a few words at a time, with the word being
    spoken lit in the film's accent colour and lifted slightly (the reference style:
    three words a line, low on the frame)."""
    style = style or {}
    height, width = origins.HEIGHT, origins.WIDTH
    size = int(height * float(style.get("size") or 0.036) * 2.1)
    margin = int(height * (1.0 - float(style.get("position_y") or 0.88)))
    upper = str(style.get("case") or "upper") == "upper"
    accent = _ass_colour(style.get("accent") or (255, 214, 0))
    face = "Anton" if (FONTS_DIR / "Anton-Regular.ttf").is_file() else "DejaVu Sans"
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}",
        "WrapStyle: 2", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV",
        f"Style: Cap,{face},{size},&H00F4F4F4,&H00080808,&H96000000,0,1,3.2,1.4,2,80,80,"
        f"{margin}",
        "", "[Events]", "Format: Layer, Start, End, Style, Text",
    ]  # fmt: skip

    def clean(text: str) -> str:
        text = text.upper() if upper else text
        return text.replace("{", "(").replace("}", ")").replace("\n", " ")

    for chunk in chunks:
        words = chunk.get("words") or []
        if not words:
            text = clean(chunk["text"])
            lines.append(f"Dialogue: 0,{_stamp(chunk['start'])},{_stamp(chunk['end'])},Cap,{text}")
            continue
        for index, word in enumerate(words):
            start = chunk["start"] if index == 0 else word["start"]
            end = words[index + 1]["start"] if index + 1 < len(words) else chunk["end"]
            if end <= start:
                continue
            parts = [
                (f"{{\\c{accent}\\fscx108\\fscy108}}{clean(w['word'])}{{\\r}}" if k == index
                 else clean(w["word"]))
                for k, w in enumerate(words)
            ]  # fmt: skip
            lines.append(f"Dialogue: 0,{_stamp(start)},{_stamp(end)},Cap,{' '.join(parts)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def render_picture(
    *,
    shots: list[dict[str, Any]],
    folder: Path,
    frames: int,
    fps: int,
    tag: str,
    look: dict[str, Any] | None,
    brief: dict[str, Any] | None,
    previous_frame: str | None,
    captions: bool,
    caption_style: dict[str, Any] | None,
    cancel: threading.Event | None = None,
) -> dict[str, Any]:
    """Render the shots to ``picture.mp4`` (exactly ``frames`` frames, no audio)."""
    folder.mkdir(parents=True, exist_ok=True)
    raw = folder / "raw.mp4"
    spec = {
        "beats": [dict(shot["beat"]) for shot in shots],
        "tag": tag,
        "look": look,
        "brief": brief,
        "previous_frame": previous_frame,
    }
    result = origins.OriginsRenderer().render_mp4(spec, output_path=raw, cancel_event=cancel)
    if int(result["frame_count"]) != frames:
        raise RenderFailed(
            f"The renderer produced {result['frame_count']} frames; the section needs {frames}."
        )
    picture = folder / "picture.mp4"
    chunks = caption_chunks(shots) if captions else []
    if chunks:
        ass = write_ass(chunks, folder / "captions.ass", caption_style)
        escaped = str(ass).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        fonts = str(FONTS_DIR).replace(":", "\\:").replace("'", "\\'")
        _run(
            [
                _ffmpeg(), "-y", "-loglevel", "error", "-i", str(raw),
                "-vf", f"subtitles='{escaped}':fontsdir='{fonts}'",
                "-r", str(fps), "-frames:v", str(frames),
                "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-pix_fmt", "yuv420p", "-video_track_timescale", "15360", str(picture),
            ]
        )  # fmt: skip
        raw.unlink(missing_ok=True)
    else:
        raw.replace(picture)
    return {
        "events": result["events"],
        "frame_count": frames,
        "width": result["width"],
        "height": result["height"],
        "captions": chunks,
        "renderer": {
            "engine": "origins",
            "look": result.get("look"),
            "encoder": "libx264 veryfast crf 20/21",
            "fps": fps,
        },
    }


def mux(picture: Path, audio: Path, output: Path) -> Path:
    _run(
        [
            _ffmpeg(), "-y", "-loglevel", "error", "-i", str(picture), "-i", str(audio),
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(output),
        ]
    )  # fmt: skip
    return output


def last_frames(picture: Path, folder: Path, frames: int, count: int = 3) -> list[str]:
    """The final frames of the section as JPEGs, for continuity into the next one."""
    folder.mkdir(parents=True, exist_ok=True)
    pattern = folder / "last-%02d.jpg"
    _run(
        [
            _ffmpeg(), "-y", "-loglevel", "error", "-i", str(picture),
            "-vf", f"select='gte(n\\,{max(frames - count, 0)})'", "-vsync", "0",
            "-q:v", "3", str(pattern),
        ]
    )  # fmt: skip
    return [str(p) for p in sorted(folder.glob("last-*.jpg"))]


def concat(pictures: list[Path], audio: Path, output: Path, folder: Path) -> Path:
    """Join section pictures without re-encoding and lay the finished audio under them."""
    listing = folder / "concat.txt"
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in pictures), encoding="utf-8")
    _run(
        [
            _ffmpeg(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
            "-i", str(listing), "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart", str(output),
        ],
        timeout=3600,
    )  # fmt: skip
    return output


def measure_loudness(path: Path) -> dict[str, float | None]:
    """Integrated loudness (LUFS), true peak (dBTP) and range (LU) of a file."""
    done = subprocess.run(  # noqa: S603
        [_ffmpeg(), "-hide_banner", "-nostats", "-i", str(path),
         "-af", "loudnorm=print_format=json", "-f", "null", "-"],
        capture_output=True, text=True, timeout=1800, check=False,
    )  # fmt: skip
    text = done.stderr
    try:
        data = json.loads(text[text.rindex("{") : text.rindex("}") + 1])
    except ValueError:
        return {"lufs": None, "true_peak": None, "lra": None}

    def number(key: str) -> float | None:
        try:
            value = float(data.get(key))
        except (TypeError, ValueError):
            return None
        return value if math.isfinite(value) else None

    return {"lufs": number("input_i"), "true_peak": number("input_tp"), "lra": number("input_lra")}


def master_audio(source: Path, output: Path, lufs: float, peak: float) -> dict[str, Any]:
    """Bring the whole film to the loudness target, measured, not hoped for.

    One-pass ``loudnorm`` guesses and fell 2 LU short on the review film (-15.9 against
    -14). Here the mix is measured, raised by the exact gain, and its peaks held under the
    ceiling by a limiter; the result is measured again and corrected once if it is still
    more than half a unit off. Dynamics inside the film are kept: one gain for everything.
    """
    before = measure_loudness(source)
    current, gain_total = before, 0.0
    work = source
    for attempt in range(2):
        if current["lufs"] is None:
            break
        gain = lufs - float(current["lufs"])
        if attempt and abs(gain) <= 0.5:
            break
        gain_total += gain
        ceiling = 10 ** ((peak - 0.5) / 20)
        chain = f"volume={gain:.2f}dB"
        if current["true_peak"] is None or float(current["true_peak"]) + gain > peak - 0.5:
            # 4x oversampled limiting approximates a true-peak ceiling.
            chain += (
                ",aresample=192000"
                f",alimiter=limit={ceiling:.4f}:attack=2:release=60:level=false"
                ",aresample=48000"
            )
        target = output if attempt == 0 else output.with_name(output.stem + ".pass2.wav")
        _run(
            [
                _ffmpeg(), "-y", "-loglevel", "error", "-i", str(work), "-af", chain,
                "-ar", "48000", "-c:a", "pcm_s16le", str(target),
            ],
            timeout=1800,
        )  # fmt: skip
        if target != output:
            target.replace(output)
        work = output
        current = measure_loudness(output)
    if before["lufs"] is None:
        shutil.copyfile(source, output)
    return {
        "target_lufs": lufs,
        "target_true_peak_dbtp": peak,
        "method": "measured gain + true-peak limiter (ffmpeg)",
        "measured_before": before,
        "measured_after": current,
        "gain_db": round(gain_total, 2),
    }
