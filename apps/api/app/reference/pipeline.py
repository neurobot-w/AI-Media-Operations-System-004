"""Run a reference analysis end to end and write its artifacts to a folder.

Two inputs are supported:

* a video file: every native frame in the interval is measured, plus its audio;
* a set of contact sheets (stills at known timestamps, e.g. one per second):
  the same per-frame measurements run on each still, but motion, transitions
  under one second and audio cannot be observed, and the outputs say so.

Artifacts (names fixed so the profile builder and the studio can find them):
reference_manifest.json, frame_observations.jsonl, shots.csv, shots.json,
transcript_words.json, screen_text.jsonl, audio_events.jsonl,
av_synchronization.json, contact_sheets/*.jpg, timeline.png, then the profile
files written by ``app.reference.profile``.
"""

from __future__ import annotations

import json
import re
import shutil
import threading
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.reference import analyzer as az

ANALYZER_VERSION = "1.0.0"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _font(size: int) -> Any:
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _stamp(seconds: float) -> str:
    minutes, secs = divmod(seconds, 60)
    return f"{int(minutes):02d}:{secs:06.3f}"


# ------------------------------------------------------------------- video input


def analyse_video(
    source: str | Path,
    out_dir: str | Path,
    *,
    start: float = 0.0,
    end: float = 300.0,
    progress: az.ProgressFn | None = None,
    cancel: threading.Event | None = None,
    run_ocr: bool = True,
    run_transcript: bool = True,
    youtube_offset: float | None = None,
) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    say = progress or (lambda stage, value: None)
    say("probe", 0.0)
    info = az.probe(source)
    end = min(end, info["duration_seconds"] or end)
    say("probe", 1.0)
    say("validate", 0.0)
    if not info.get("video"):
        raise ValueError("The reference has no video stream.")
    fps = float(info["video"]["fps"] or 30)
    if end - start <= 0:
        raise ValueError("The interval to analyse is empty.")
    stamps = az.frame_timestamps(source, start, end)
    expected = len(stamps) or int((end - start) * fps)
    say("validate", 1.0)
    manifest: dict[str, Any] = {
        "analyzer_version": ANALYZER_VERSION,
        "input_kind": "video",
        "source": {"file_name": Path(source).name, "sha256": az.sha256_file(source), **info},
        "interval": {"start": start, "end": end, "seconds": round(end - start, 3)},
        "timebase": {
            "kind": "local_file_pts",
            "note": "All times are presentation timestamps of the local file.",
            "youtube_offset_seconds": youtube_offset,
            "youtube_mapping": (
                "youtube_time = local_time"
                if youtube_offset is None
                else f"youtube_time = local_time + {youtube_offset}"
            ),
        },
        "processing": {
            "analysis_size": [az.ANALYSIS_W, az.ANALYSIS_H],
            "caption_band": az.CAPTION_BAND,
            "ocr": "tesseract" if (run_ocr and az.tesseract_available()) else "unavailable",
            "audio_rate": az.AUDIO_RATE,
        },
        "started_at": _now(),
        "status": "running",
    }
    (out / "reference_manifest.json").write_text(json.dumps(manifest, indent=2))

    frames_path = out / "frame_observations.jsonl"
    stream = az.analyse_frames(
        az.iter_frames(source, start, end),
        stamps,
        frames_path,
        fps=fps,
        start=start,
        expected=expected,
        progress=say,
        cancel=cancel,
    )
    say("frames", 1.0)
    say("shots", 0.0)
    transitions = az.detect_transitions(stream, fps)
    shots = az.build_shots(stream, transitions, fps, frames_path)
    az.annotate_frames(frames_path, shots, transitions)
    az.write_shots_csv(shots, out / "shots.csv")
    (out / "shots.json").write_text(json.dumps(shots, indent=1))
    (out / "transitions.json").write_text(json.dumps(transitions, indent=1))
    say("shots", 1.0)

    say("captions", 0.0)
    texts = _screen_text_from_video(source, stream, fps, run_ocr=run_ocr, cancel=cancel)
    az.write_jsonl(texts, out / "screen_text.jsonl")
    say("captions", 1.0)

    say("transcript", 0.0)
    transcript = (
        az.transcribe(source, start, end, progress=say)
        if run_transcript and info.get("audio")
        else {
            "status": "skipped",
            "reason": "no audio stream" if not info.get("audio") else "switched off",
            "words": [],
        }
    )
    if cancel is not None and cancel.is_set():
        raise az.AnalysisCancelled("cancelled")
    if transcript.get("status") != "ok":
        transcript = _subtitle_transcript(texts, transcript)
    (out / "transcript_words.json").write_text(json.dumps(transcript, indent=1))
    say("transcript", 1.0)

    say("audio", 0.0)
    audio: dict[str, Any] = {"events": [], "series": {}}
    meter: dict[str, Any] = {}
    if info.get("audio"):
        samples = az.decode_audio(source, start, end)
        say("audio", 0.3)
        audio = az.audio_features(samples, offset=start)
        del samples
        say("audio", 0.7)
        meter = az.loudness(source, start, end)
    az.write_jsonl(audio["events"], out / "audio_events.jsonl")
    say("audio", 1.0)

    say("sync", 0.0)
    sync = synchronise(shots, transitions, texts, audio, transcript)
    (out / "av_synchronization.json").write_text(json.dumps(sync, indent=1))
    say("sync", 0.5)
    sheets = contact_sheets_from_video(source, shots, out / "contact_sheets")
    # The same records under their documented names.
    for source, alias in (
        ("shots.json", "reference_shots.json"),
        ("transcript_words.json", "reference_transcript.json"),
        ("av_synchronization.json", "reference_av_timeline.json"),
    ):
        if (out / source).is_file():
            shutil.copyfile(out / source, out / alias)
    (out / "reference_audio_events.json").write_text(json.dumps(audio["events"], indent=1))
    timeline_png(shots, texts, audio, out / "timeline.png", start, end)
    say("sync", 1.0)
    # Analyses that could not be performed are recorded, never filled in.
    missing: list[str] = []
    if manifest["processing"]["ocr"] == "unavailable":
        missing.append("On-screen text was not read: no OCR engine was available.")
    if transcript.get("status") != "ok":
        missing.append(
            "Narration was not transcribed by speech recognition "
            f"({transcript.get('reason') or transcript.get('status')})."
        )
    if not info.get("audio"):
        missing.append("The file has no audio stream; music and sound were not analysed.")
    missing.append(
        "Music, voice and effects were not separated into stems: no source-separation "
        "model is installed. Music and effects are detected from the mixed track."
    )
    manifest["missing_analyses"] = missing
    manifest.update(
        {
            "status": "completed",
            "completed_at": _now(),
            "frames_decoded": stream.count,
            "frames_expected": expected,
            "frames_accounted": stream.count == expected,
            "shots": len(shots),
            "transitions": len(transitions),
            "screen_text_events": len(texts),
            "audio_events": len(audio["events"]),
            "loudness": meter,
            "speech_share": audio.get("speech_share"),
            "music_share": audio.get("music_share"),
            "transcript": transcript.get("status"),
            "contact_sheets": sheets,
        }
    )
    (out / "reference_manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest


def _screen_text_from_video(
    source: str | Path,
    stream: az.FrameStream,
    fps: float,
    *,
    run_ocr: bool,
    cancel: threading.Event | None,
) -> list[dict[str, Any]]:
    rows = []
    for number, seg in enumerate(az.caption_segments(stream, fps)):
        if cancel is not None and cancel.is_set():
            raise az.AnalysisCancelled("Analysis cancelled.")
        read: dict[str, Any] = {"status": "skipped", "text": "", "words": []}
        if run_ocr and az.tesseract_available():
            band = (0.0, az.CAPTION_BAND[0] - 0.03, 1.0, min(az.CAPTION_BAND[1] + 0.02, 1.0))
            read = az.ocr_png(az.grab_frame(source, seg["mid_t"]), region=band)
        rows.append(_text_row(number, seg, read))
    return rows


def _text_row(number: int, seg: dict[str, Any], read: dict[str, Any]) -> dict[str, Any]:
    box = seg.get("bbox") or []
    words = read.get("words") or []
    if words:
        box = [
            min(w["box"][0] for w in words),
            min(w["box"][1] for w in words),
            max(w["box"][2] for w in words),
            max(w["box"][3] for w in words),
        ]
    height = (box[3] - box[1]) if box else 0.0
    lines = len({(w["block"], w["line"]) for w in words}) or (1 if box else 0)
    text = read.get("text") or ""
    centre = (box[0] + box[2]) / 2 if box else 0.5
    return {
        "id": f"T{number + 1:04d}",
        "text": text,
        "text_status": read.get("status"),
        "start": seg["start"],
        "end": seg["end"],
        "duration": seg["duration"],
        "bbox": box,
        "horizontal": "center" if abs(centre - 0.5) < 0.08 else "left" if centre < 0.5 else "right",
        "vertical": "bottom"
        if box and box[1] > 0.66
        else "top"
        if box and box[3] < 0.33
        else "middle",
        "lines": lines,
        "line_height_ratio": round(height / max(lines, 1), 4),
        "width_ratio": round((box[2] - box[0]) if box else 0.0, 4),
        "margin_bottom": round(1 - box[3], 4) if box else None,
        "capitalization": ("upper" if text.isupper() else "lower" if text.islower() else "sentence")
        if text
        else "unknown",
        "category": az.classify_text(text, box, height / max(lines, 1)) if box else "unknown",
        "words_per_caption": len(text.split()),
        "entrance": "cut",  # band signature switches within one frame
        "exit": "cut",
        "confidence": round(float(np.mean([w["conf"] for w in words])), 2) if words else 0.0,
    }


def _subtitle_transcript(texts: list[dict[str, Any]], asr: dict[str, Any]) -> dict[str, Any]:
    """When speech recognition is unavailable, the burned-in subtitles stand in, flagged."""
    words = []
    for row in texts:
        if row["category"] != "subtitle" or not row["text"]:
            continue
        tokens = row["text"].split()
        span = row["duration"] / max(len(tokens), 1)
        for i, token in enumerate(tokens):
            words.append(
                {
                    "word": token,
                    "start": round(row["start"] + i * span, 3),
                    "end": round(row["start"] + (i + 1) * span, 3),
                    "confidence": row["confidence"],
                    "speaker": "narrator",
                    "review": True,
                    "timing": "spread over the caption span",
                }
            )
    return {
        "status": "subtitles_only" if words else "unavailable",
        "asr": {k: v for k, v in asr.items() if k != "words"},
        "words": words,
        "note": (
            "Speech recognition did not run; words are read from on-screen subtitles and "
            "their times are spread across each caption, so every word is flagged for review."
        ),
    }


# ----------------------------------------------------------- sync and summaries


def synchronise(
    shots: list[dict[str, Any]],
    transitions: list[dict[str, Any]],
    texts: list[dict[str, Any]],
    audio: dict[str, Any],
    transcript: dict[str, Any],
) -> dict[str, Any]:
    """How picture, captions, narration and sound line up, measured not assumed."""
    events = audio.get("events") or []
    hits = [e for e in events if e["type"] in {"impact", "click_or_tick", "onset", "riser"}]
    cuts = [t for t in transitions if t["type"] in {"cut", "flash"}]
    tol = 0.12

    def nearest(t: float, items: list[dict[str, Any]], key: str = "start") -> float | None:
        if not items:
            return None
        best = min(items, key=lambda e: abs(e[key] - t))
        return round(best[key] - t, 3)

    cut_sfx = []
    for cut in cuts:
        offset = nearest(cut["t"], hits)
        cut_sfx.append(
            {
                "t": cut["t"],
                "sfx_offset": offset,
                "aligned": offset is not None and abs(offset) <= tol,
            }
        )
    words = transcript.get("words") or []
    caption_words = []
    for row in texts:
        inside = [w for w in words if row["start"] - 0.2 <= w["start"] <= row["end"]]
        first = inside[0]["start"] if inside else None
        caption_words.append(
            {
                "text_id": row["id"],
                "start": row["start"],
                "first_word_offset": round(first - row["start"], 3) if first is not None else None,
                "words": [w["word"] for w in inside][:12],
            }
        )
    narration = [e for e in events if e["type"] == "narration"]
    shot_narration = []
    for shot in shots:
        overlap = sum(
            max(0.0, min(shot["end"], e["end"]) - max(shot["start"], e["start"])) for e in narration
        )
        spoken = [w["word"] for w in words if shot["start"] <= w["start"] < shot["end"]]
        shot_narration.append(
            {
                "shot_id": shot["shot_id"],
                "speech_cover": round(overlap / max(shot["duration"], 1e-3), 3),
                "words": " ".join(spoken)[:300],
            }
        )
    music = [e for e in events if e["type"].startswith("music")]
    aligned = [c for c in cut_sfx if c["aligned"]]
    return {
        "tolerance_seconds": tol,
        "cut_to_sfx": cut_sfx,
        "cuts_with_sfx_ratio": round(len(aligned) / len(cuts), 3) if cuts else None,
        "caption_to_words": caption_words,
        "shot_to_narration": shot_narration,
        "music_spans": music,
        "silences_before_cuts": [
            c["t"]
            for c in cuts
            if any(e["type"] == "silence" and abs(e["end"] - c["t"]) < 0.3 for e in events)
        ],
        "observed": bool(events),
    }


def contact_sheets_from_video(
    source: str | Path, shots: list[dict[str, Any]], folder: Path, per_sheet: int = 40
) -> list[str]:
    """One representative frame per shot (its middle), five across, timestamped."""
    folder.mkdir(parents=True, exist_ok=True)
    names = []
    tiles: list[tuple[Image.Image, str]] = []
    for shot in shots:
        mid = (shot["start"] + shot["end"]) / 2
        png = az.grab_frame(source, mid, width=256)
        if not png:
            continue
        tiles.append((Image.open(BytesIO(png)).convert("RGB"), f"{shot['shot_id']} {_stamp(mid)}"))
        if len(tiles) == per_sheet:
            names.append(_sheet(tiles, folder / f"sheet-{len(names) + 1:02d}.jpg"))
            tiles = []
    if tiles:
        names.append(_sheet(tiles, folder / f"sheet-{len(names) + 1:02d}.jpg"))
    return names


def _sheet(tiles: list[tuple[Image.Image, str]], path: Path) -> str:
    cols, tw = 5, 256
    th = int(tw * 9 / 16)
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * (th + 18)), (14, 14, 16))
    draw = ImageDraw.Draw(sheet)
    font = _font(11)
    for i, (tile, label) in enumerate(tiles):
        x, y = (i % cols) * tw, (i // cols) * (th + 18)
        sheet.paste(tile.resize((tw, th)), (x, y))
        draw.text((x + 4, y + th + 3), label, fill=(200, 200, 200), font=font)
    sheet.save(path, quality=82)
    return path.name


def timeline_png(
    shots: list[dict[str, Any]],
    texts: list[dict[str, Any]],
    audio: dict[str, Any],
    path: Path,
    start: float,
    end: float,
) -> None:
    """Shots, captions, speech, music and sound events on one horizontal timeline."""
    width, height = 1600, 300
    img = Image.new("RGB", (width, height), (12, 12, 14))
    draw = ImageDraw.Draw(img)
    font = _font(11)
    span = max(end - start, 1e-3)

    def x(t: float) -> float:
        return 80 + (t - start) / span * (width - 100)

    lanes = ["shots", "captions", "speech", "music", "sfx"]
    for row, name in enumerate(lanes):
        draw.text((8, 30 + row * 50), name, fill=(170, 170, 170), font=font)
    for shot in shots:
        tone = int(40 + 180 * min(shot["luma_mean"] * 1.6, 1))
        draw.rectangle(
            (x(shot["start"]), 25, x(shot["end"]), 55),
            fill=(tone, tone, tone),
            outline=(255, 200, 44) if shot["transition_in"] != "cut" else None,
        )
    for row in texts:
        draw.rectangle((x(row["start"]), 78, x(row["end"]), 100), fill=(120, 160, 200))
    series = audio.get("series") or {}
    for t, s, m in zip(
        series.get("t", []), series.get("speech", []), series.get("music", []), strict=False
    ):
        if s:
            draw.rectangle((x(t), 128, x(t + 0.5), 150), fill=(110, 200, 140))
        if m:
            draw.rectangle((x(t), 178, x(t + 0.5), 200), fill=(200, 150, 220))
    for event in audio.get("events") or []:
        if event["type"] in {"impact", "click_or_tick", "onset", "riser"}:
            draw.line((x(event["start"]), 226, x(event["start"]), 252), fill=(228, 58, 52), width=2)
    for second in range(int(start), int(end) + 1, 30):
        draw.line((x(second), 262, x(second), 270), fill=(150, 150, 150))
        draw.text((x(second) - 14, 274), _stamp(second)[:5], fill=(150, 150, 150), font=font)
    img.save(path)


# --------------------------------------------------------------- contact sheets


_STAMP = re.compile(r"(\d{1,2}):(\d{2})")


def split_contact_sheet(
    path: str | Path, *, cols: int = 5, first_second: int = 0, header: int | None = None
) -> list[tuple[float, Image.Image]]:
    """Cut a 1 fps contact sheet (tiles in rows, a label under each) into stills.

    Rows are found from the sheet itself: a tile row is a run of rows that is not
    near-black across the sheet width. Timestamps run on from ``first_second`` in
    reading order, one second per tile, matching how such sheets are made.
    """
    sheet = Image.open(path).convert("RGB")
    arr = np.asarray(sheet).astype(np.float32).mean(axis=2)
    w, h = sheet.size
    tile_w = w / cols
    tile_h = int(round(tile_w * 9 / 16))
    # Each grid row is a 16:9 tile plus a label strip; estimate the pitch from the
    # sheet height and the header, then snap each row to its brightest window.
    top = header if header is not None else int(h * 0.0165)
    rows_guess = max(1, round((h - top) / (tile_h * 1.22)))
    pitch = (h - top) / rows_guess
    stills = []
    second = first_second
    for r in range(rows_guess):
        y0 = int(top + r * pitch)
        window = arr[y0 : y0 + int(pitch)]
        if window.size == 0:
            continue
        for c in range(cols):
            x0 = int(c * tile_w)
            tile = sheet.crop((x0 + 1, y0, int(x0 + tile_w) - 1, y0 + tile_h))
            stills.append((float(second), tile))
            second += 1
    return stills


def analyse_stills(
    stills: list[tuple[float, Image.Image]],
    out_dir: str | Path,
    *,
    label: str,
    progress: az.ProgressFn | None = None,
    cancel: threading.Event | None = None,
    run_ocr: bool = True,
) -> dict[str, Any]:
    """The per-frame pipeline over still samples (no audio, coarse motion)."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    say = progress or (lambda stage, value: None)
    stills = sorted(stills, key=lambda s: s[0])
    times = [t for t, _ in stills]
    step = float(np.median(np.diff(times))) if len(times) > 1 else 1.0
    fps = 1.0 / step if step else 1.0
    arrays = (
        np.asarray(img.convert("RGB").resize((az.ANALYSIS_W, az.ANALYSIS_H), Image.BOX))
        for _, img in stills
    )
    frames_path = out / "frame_observations.jsonl"
    stream = az.analyse_frames(
        arrays,
        times,
        frames_path,
        fps=fps,
        start=times[0] if times else 0.0,
        expected=len(stills),
        progress=say,
        cancel=cancel,
    )
    transitions = az.detect_transitions(stream, fps)
    shots = az.build_shots(stream, transitions, fps, frames_path)
    for shot in shots:
        shot["camera"] = "not_observable_at_sample_rate"
    az.annotate_frames(frames_path, shots, transitions)
    az.write_shots_csv(shots, out / "shots.csv")
    (out / "shots.json").write_text(json.dumps(shots, indent=1))
    (out / "transitions.json").write_text(json.dumps(transitions, indent=1))
    texts = []
    for number, seg in enumerate(az.caption_segments(stream, fps)):
        read: dict[str, Any] = {"status": "skipped", "text": "", "words": []}
        if run_ocr and az.tesseract_available():
            index = min(range(len(times)), key=lambda i: abs(times[i] - seg["mid_t"]))
            buffer = BytesIO()
            img = stills[index][1]
            img.resize((img.width * 3, img.height * 3), Image.LANCZOS).save(buffer, format="PNG")
            band = (0.0, az.CAPTION_BAND[0] - 0.04, 1.0, min(az.CAPTION_BAND[1] + 0.02, 1.0))
            read = az.ocr_png(buffer.getvalue(), region=band)
        seg = {**seg, "end": round(seg["end"], 3), "duration": round(seg["end"] - seg["start"], 3)}
        texts.append(_text_row(number, seg, read))
    az.write_jsonl(texts, out / "screen_text.jsonl")
    az.write_jsonl([], out / "audio_events.jsonl")
    transcript = _subtitle_transcript(texts, {"status": "no_audio_in_stills"})
    (out / "transcript_words.json").write_text(json.dumps(transcript, indent=1))
    sync = synchronise(shots, transitions, texts, {"events": []}, transcript)
    sync["note"] = "Stills carry no audio, so sound-to-picture timing is not observed."
    (out / "av_synchronization.json").write_text(json.dumps(sync, indent=1))
    sheet_dir = out / "contact_sheets"
    sheet_dir.mkdir(exist_ok=True)
    tiles = [
        (
            stills[
                min(range(len(times)), key=lambda i: abs(times[i] - (s["start"] + s["end"]) / 2))
            ][1],
            f"{s['shot_id']} {_stamp(s['start'])}",
        )
        for s in shots
    ]
    names = [
        _sheet(tiles[i : i + 40], sheet_dir / f"sheet-{i // 40 + 1:02d}.jpg")
        for i in range(0, len(tiles), 40)
    ]
    end = (times[-1] + step) if times else 0.0
    timeline_png(shots, texts, {"events": []}, out / "timeline.png", times[0] if times else 0, end)
    manifest = {
        "analyzer_version": ANALYZER_VERSION,
        "input_kind": "contact_sheets",
        "source": {"label": label, "samples": len(stills), "sample_step_seconds": step},
        "interval": {
            "start": times[0] if times else 0,
            "end": end,
            "seconds": end - (times[0] if times else 0),
        },
        "timebase": {
            "kind": "sheet_labels",
            "note": "One sample per second as labelled on the sheets.",
        },
        "processing": {
            "analysis_size": [az.ANALYSIS_W, az.ANALYSIS_H],
            "ocr": "tesseract" if (run_ocr and az.tesseract_available()) else "unavailable",
        },
        "limitations": [
            "Only one frame per second is available, so native frames, sub-second "
            "transitions and camera motion are not observable.",
            "No audio: narration, music and sound design are not measured.",
            "Shot boundaries are accurate to the one-second sample step.",
        ],
        "status": "completed",
        "completed_at": _now(),
        "frames_decoded": stream.count,
        "frames_expected": len(stills),
        "frames_accounted": stream.count == len(stills),
        "shots": len(shots),
        "transitions": len(transitions),
        "screen_text_events": len(texts),
        "audio_events": 0,
        "contact_sheets": names,
    }
    (out / "reference_manifest.json").write_text(json.dumps(manifest, indent=2))
    say("done", 1.0)
    return manifest


def load_artifacts(folder: str | Path) -> dict[str, Any]:
    """Everything the profile builder needs, without reading the per-frame file."""
    root = Path(folder)

    def read_json(name: str, default: Any) -> Any:
        path = root / name
        return json.loads(path.read_text()) if path.is_file() else default

    def read_jsonl(name: str) -> list[dict[str, Any]]:
        path = root / name
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    return {
        "manifest": read_json("reference_manifest.json", {}),
        "shots": read_json("shots.json", []),
        "transitions": read_json("transitions.json", []),
        "texts": read_jsonl("screen_text.jsonl"),
        "audio_events": read_jsonl("audio_events.jsonl"),
        "transcript": read_json("transcript_words.json", {}),
        "sync": read_json("av_synchronization.json", {}),
        "semantic": read_json("semantic_shots.json", {}),
    }
