"""Measure a reference documentary frame by frame and sample by sample.

Every native frame in the interval is decoded (streamed from FFmpeg at a small
analysis size, never all held in memory) and measured: brightness, contrast,
saturation, dominant colours, a perceptual hash, global and per-quadrant motion
(phase correlation), edge density, where the subject sits, and whether the
caption band and the corner-label band carry text. Presentation timestamps come
from the container's packets, not from an assumed frame rate.

From those measurements the analyzer finds shots (hard cuts, dissolves, fades,
flashes), camera movement inside each shot, visual-state changes that are not
cuts (an overlay or caption appearing), and caption events. Captions are read
with Tesseract when it is installed. Audio is decoded separately and measured
for loudness, silence, onsets, speech-like and music-like energy; events are
labelled by heuristics and say so.

Nothing here interprets meaning. Semantic description (what a shot shows) is an
optional, separate pass over contact sheets with a multimodal model.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

ANALYSIS_W, ANALYSIS_H = 192, 108
CAPTION_BAND = (0.82, 0.95)  # fraction of frame height
LABEL_BAND = (0.02, 0.14)
AUDIO_RATE = 22050
HOP = 512
WIN = 2048

ProgressFn = Callable[[str, float], None]


class AnalysisCancelled(RuntimeError):
    pass


class AnalysisError(RuntimeError):
    pass


def _bin(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    if name == "ffmpeg":
        try:
            import imageio_ffmpeg

            return str(imageio_ffmpeg.get_ffmpeg_exe())
        except Exception:  # noqa: BLE001
            pass
    raise AnalysisError(f"{name} is not installed.")


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# ------------------------------------------------------------------------ probing


def probe(path: str | Path) -> dict[str, Any]:
    """Container, codec, resolution, frame rate and audio facts from ffprobe."""
    out = subprocess.run(  # noqa: S603
        [_bin("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if out.returncode != 0:
        raise AnalysisError(f"ffprobe could not read the file: {out.stderr[:200]}")
    data = json.loads(out.stdout or "{}")
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if video is None:
        raise AnalysisError("The file has no video stream.")
    num, _, den = str(video.get("avg_frame_rate") or "0/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 0.0
    return {
        "duration_seconds": float(data.get("format", {}).get("duration") or 0),
        "container": data.get("format", {}).get("format_name"),
        "size_bytes": int(data.get("format", {}).get("size") or 0),
        "video": {
            "codec": video.get("codec_name"),
            "width": int(video.get("width") or 0),
            "height": int(video.get("height") or 0),
            "fps": round(fps, 3),
            "frame_rate": video.get("avg_frame_rate"),
            "pix_fmt": video.get("pix_fmt"),
        },
        "audio": None
        if audio is None
        else {
            "codec": audio.get("codec_name"),
            "sample_rate": int(audio.get("sample_rate") or 0),
            "channels": int(audio.get("channels") or 0),
            "channel_layout": audio.get("channel_layout"),
        },
    }


def frame_timestamps(path: str | Path, start: float, end: float) -> list[float]:
    """Presentation timestamps of every video frame in [start, end), from packets."""
    out = subprocess.run(  # noqa: S603
        [
            _bin("ffprobe"),
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "packet=pts_time",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    stamps = sorted(
        float(line.split(",")[0])
        for line in out.stdout.splitlines()
        if line.strip() and line.split(",")[0] not in {"", "N/A"}
    )
    return [t for t in stamps if start - 1e-6 <= t < end - 1e-6]


def iter_frames(
    path: str | Path, start: float, end: float, size: tuple[int, int] = (ANALYSIS_W, ANALYSIS_H)
) -> Iterator[np.ndarray]:
    """Every decoded frame in the interval as a small RGB array, one at a time."""
    w, h = size
    command = [
        _bin("ffmpeg"),
        "-v",
        "error",
        "-ss",
        f"{start:.3f}",
        "-i",
        str(path),
        "-t",
        f"{max(end - start, 0):.3f}",
        "-map",
        "0:v:0",
        "-fps_mode",
        "passthrough",
        "-vf",
        f"scale={w}:{h}:flags=area",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)  # noqa: S603
    frame_bytes = w * h * 3
    try:
        assert process.stdout is not None
        while True:
            chunk = process.stdout.read(frame_bytes)
            if len(chunk) < frame_bytes:
                break
            yield np.frombuffer(chunk, dtype=np.uint8).reshape(h, w, 3)
    finally:
        process.kill()
        process.wait(timeout=10)


def grab_frame(path: str | Path, at: float, width: int = 0) -> bytes:
    """One full-resolution (or scaled) PNG frame at a timestamp, for OCR and sheets."""
    scale = ["-vf", f"scale={width}:-2"] if width else []
    out = subprocess.run(  # noqa: S603
        [
            _bin("ffmpeg"),
            "-v",
            "error",
            "-ss",
            f"{at:.3f}",
            "-i",
            str(path),
            "-frames:v",
            "1",
            *scale,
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
    return out.stdout


# ----------------------------------------------------------------- frame features


def _luma(rgb: np.ndarray) -> np.ndarray:
    f = rgb.astype(np.float32) / 255.0
    return 0.2126 * f[..., 0] + 0.7152 * f[..., 1] + 0.0722 * f[..., 2]


def _dhash(luma: np.ndarray) -> int:
    h, w = luma.shape
    ys = np.linspace(0, h, 9, dtype=int)
    xs = np.linspace(0, w, 10, dtype=int)
    cells = np.array(
        [[luma[ys[i] : ys[i + 1], xs[j] : xs[j + 1]].mean() for j in range(9)] for i in range(8)]
    )
    bits = (cells[:, 1:] > cells[:, :-1]).flatten()
    return int(sum(1 << i for i, bit in enumerate(bits) if bit))


def _hamming(a: int, b: int) -> int:
    return int(bin(a ^ b).count("1"))


def _phase_shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float, float]:
    """Global translation from a to b (pixels at analysis size) and peak strength."""
    window = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1]))
    fa = np.fft.fft2((a - a.mean()) * window)
    fb = np.fft.fft2((b - b.mean()) * window)
    cross = fa * np.conj(fb)
    cross /= np.abs(cross) + 1e-9
    corr = np.abs(np.fft.ifft2(cross))
    peak = np.unravel_index(int(np.argmax(corr)), corr.shape)
    dy, dx = (float(p) for p in peak)
    if dy > a.shape[0] / 2:
        dy -= a.shape[0]
    if dx > a.shape[1] / 2:
        dx -= a.shape[1]
    return -dx, -dy, float(corr.max())


def _sobel(luma: np.ndarray) -> np.ndarray:
    gx = np.zeros_like(luma)
    gy = np.zeros_like(luma)
    gx[:, 1:-1] = luma[:, 2:] - luma[:, :-2]
    gy[1:-1, :] = luma[2:, :] - luma[:-2, :]
    return np.hypot(gx, gy)


def _band_text_score(edges: np.ndarray, band: tuple[float, float]) -> tuple[float, list[float]]:
    """Density of small, strong strokes in a horizontal band, and their bounding box."""
    h, w = edges.shape
    top, bottom = int(band[0] * h), int(band[1] * h)
    region = edges[top:bottom]
    strong = region > 0.25
    density = float(strong.mean())
    if density < 0.004:
        return density, []
    cols = np.where(strong.any(axis=0))[0]
    # Text is a compact run of strokes; picture detail fills the whole band.
    if band == CAPTION_BAND and (cols.max() - cols.min()) / w > 0.75 and density > 0.05:
        return 0.0, []
    rows = np.where(strong.any(axis=1))[0]
    box = [
        round(float(cols.min()) / w, 4),
        round(float(top + rows.min()) / h, 4),
        round(float(cols.max() + 1) / w, 4),
        round(float(top + rows.max() + 1) / h, 4),
    ]
    return density, box


def frame_features(rgb: np.ndarray) -> dict[str, Any]:
    """Measurements of one frame that do not need its neighbours."""
    luma = _luma(rgb)
    f = rgb.astype(np.float32)
    mx, mn = f.max(axis=2), f.min(axis=2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1), 0)
    rg = f[..., 0] - f[..., 1]
    yb = 0.5 * (f[..., 0] + f[..., 1]) - f[..., 2]
    colourfulness = float(
        np.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * np.sqrt(rg.mean() ** 2 + yb.mean() ** 2)
    )
    quant = (rgb[..., 0] >> 6).astype(np.int32) * 16 + (rgb[..., 1] >> 6) * 4 + (rgb[..., 2] >> 6)
    counts = np.bincount(quant.ravel(), minlength=64)
    top = np.argsort(counts)[::-1][:3]
    dominant = [
        {
            "rgb": [int((c // 16) * 85), int(((c // 4) % 4) * 85), int((c % 4) * 85)],
            "share": round(float(counts[c]) / quant.size, 3),
        }
        for c in top
        if counts[c]
    ]
    edges = _sobel(luma)
    weight = edges * (0.25 + luma)
    total = float(weight.sum()) or 1.0
    ys, xs = np.mgrid[0 : luma.shape[0], 0 : luma.shape[1]]
    cx = float((weight * xs).sum() / total) / luma.shape[1]
    cy = float((weight * ys).sum() / total) / luma.shape[0]
    caption_density, caption_box = _band_text_score(edges, CAPTION_BAND)
    label_density, label_box = _band_text_score(edges, LABEL_BAND)
    hist = np.histogram(luma, bins=32, range=(0, 1))[0].astype(np.float32) / luma.size
    return {
        "luma_mean": round(float(luma.mean()), 4),
        "luma_std": round(float(luma.std()), 4),
        "luma_p05": round(float(np.percentile(luma, 5)), 4),
        "luma_p95": round(float(np.percentile(luma, 95)), 4),
        "dark_share": round(float((luma < 0.12).mean()), 4),
        "bright_share": round(float((luma > 0.85).mean()), 4),
        "saturation_mean": round(float(sat.mean()), 4),
        "colourfulness": round(colourfulness, 2),
        "monochrome": colourfulness < 6.0,
        "dominant_colours": dominant,
        "edge_density": round(float((edges > 0.12).mean()), 4),
        "subject_x": round(cx, 3),
        "subject_y": round(cy, 3),
        "caption_score": round(caption_density, 4),
        "caption_box": caption_box,
        "label_score": round(label_density, 4),
        "label_box": label_box,
        "dhash": _dhash(luma),
        "_hist": hist,
        "_luma": luma,
    }


def motion_between(prev: np.ndarray, cur: np.ndarray) -> dict[str, float]:
    """Global shift plus per-quadrant shifts turned into zoom (divergence) and rotation."""
    dx, dy, strength = _phase_shift(prev, cur)
    h, w = cur.shape
    hh, hw = h // 2, w // 2
    quads = []
    for qy, qx, sy, sx in ((0, 0, -1, -1), (0, hw, -1, 1), (hh, 0, 1, -1), (hh, hw, 1, 1)):
        qdx, qdy, _ = _phase_shift(
            prev[qy : qy + hh, qx : qx + hw], cur[qy : qy + hh, qx : qx + hw]
        )
        quads.append((qdx - dx, qdy - dy, sx, sy))
    divergence = float(np.mean([qdx * sx + qdy * sy for qdx, qdy, sx, sy in quads]))
    curl = float(np.mean([qdy * sx - qdx * sy for qdx, qdy, sx, sy in quads]))
    return {
        "dx": round(dx, 3),
        "dy": round(dy, 3),
        "zoom": round(divergence, 3),
        "rotation": round(curl, 3),
        "match": round(strength, 4),
    }


# ----------------------------------------------------------------- frame pipeline


@dataclass
class FrameStream:
    """Results of a full pass over the frames; per-frame records go to a JSONL file."""

    count: int = 0
    timestamps: list[float] = field(default_factory=list)
    diffs: list[float] = field(default_factory=list)
    hist_diffs: list[float] = field(default_factory=list)
    hash_dist: list[int] = field(default_factory=list)
    luma: list[float] = field(default_factory=list)
    caption: list[float] = field(default_factory=list)
    caption_sig: list[int] = field(default_factory=list)
    motion: list[dict[str, float]] = field(default_factory=list)
    summary_rows: list[dict[str, Any]] = field(default_factory=list)


def analyse_frames(
    frames: Iterator[np.ndarray],
    timestamps: list[float],
    out_path: Path,
    *,
    fps: float,
    start: float,
    expected: int,
    progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
) -> FrameStream:
    """Measure every frame, write one JSON line per frame, keep only small series."""
    stream = FrameStream()
    prev_luma: np.ndarray | None = None
    prev_hist: np.ndarray | None = None
    prev_hash = 0
    with out_path.open("w", encoding="utf-8") as handle:
        for index, rgb in enumerate(frames):
            if cancel is not None and cancel.is_set():
                raise AnalysisCancelled("Analysis cancelled.")
            feats = frame_features(rgb)
            luma, hist = feats.pop("_luma"), feats.pop("_hist")
            pts = timestamps[index] if index < len(timestamps) else start + index / (fps or 30)
            if prev_luma is None:
                diff, hdiff, hdist = 0.0, 0.0, 0
                motion = {"dx": 0.0, "dy": 0.0, "zoom": 0.0, "rotation": 0.0, "match": 1.0}
            else:
                diff = float(np.abs(luma - prev_luma).mean())
                hdiff = float(np.abs(hist - prev_hist).sum()) / 2
                hdist = _hamming(feats["dhash"], prev_hash)
                motion = motion_between(prev_luma, luma)
            # A small signature of the caption band, so a caption change is seen even
            # when the rest of the picture holds still.
            band = luma[int(CAPTION_BAND[0] * luma.shape[0]) : int(CAPTION_BAND[1] * luma.shape[0])]
            sig = _dhash(band) if feats["caption_score"] >= 0.004 else 0
            record = {
                "frame": index,
                "t": round(pts, 4),
                "source_t": round(pts, 4),
                **{k: v for k, v in feats.items() if k != "dhash"},
                "phash": f"{feats['dhash']:016x}",
                "diff": round(diff, 4),
                "hist_diff": round(hdiff, 4),
                "hash_dist": hdist,
                "motion": motion,
            }
            handle.write(json.dumps(record, separators=(",", ":")) + "\n")
            stream.count += 1
            stream.timestamps.append(round(pts, 4))
            stream.diffs.append(diff)
            stream.hist_diffs.append(hdiff)
            stream.hash_dist.append(hdist)
            stream.luma.append(feats["luma_mean"])
            stream.caption.append(feats["caption_score"])
            stream.caption_sig.append(sig)
            stream.motion.append(motion)
            stream.summary_rows.append(
                {
                    "sat": feats["saturation_mean"],
                    "colour": feats["colourfulness"],
                    "mono": feats["monochrome"],
                    "std": feats["luma_std"],
                    "p05": feats["luma_p05"],
                    "p95": feats["luma_p95"],
                    "edge": feats["edge_density"],
                    "sx": feats["subject_x"],
                    "sy": feats["subject_y"],
                    "cap_box": feats["caption_box"],
                    "label": feats["label_score"],
                    "dominant": feats["dominant_colours"][:1],
                }
            )
            prev_luma, prev_hist, prev_hash = luma, hist, feats["dhash"]
            if progress and index % 150 == 0:
                progress("frames", min(index / max(expected, 1), 1.0))
    return stream


# ------------------------------------------------------------------ shot detection


def detect_transitions(stream: FrameStream, fps: float) -> list[dict[str, Any]]:
    """Cuts, dissolves, fades and flashes, located on real frame timestamps."""
    n = stream.count
    diffs = np.array(stream.diffs)
    hist = np.array(stream.hist_diffs)
    hashes = np.array(stream.hash_dist)
    luma = np.array(stream.luma)
    events: list[dict[str, Any]] = []
    taken = np.zeros(n, dtype=bool)
    window = max(int(fps // 2), 3)
    sparse = fps <= 2.0  # stills a second apart: every big change is a new shot
    for i in range(1, n):
        local = np.median(diffs[max(1, i - window) : i]) if i > 1 else 0.0
        if sparse:
            hard = (
                (hist[i] > 0.2 and hashes[i] >= 12)
                or (hashes[i] >= 20 and hist[i] > 0.06)
                or hist[i] > 0.5
            )
        else:
            hard = (
                (hist[i] > 0.35 and hashes[i] >= 14)
                or (diffs[i] > max(0.10, 5 * local) and hashes[i] >= 10)
                or (hashes[i] >= 22 and diffs[i] > 0.05)
            )
        if hard and (sparse or not taken[max(0, i - 2) : i].any()):
            flash = not sparse and luma[i] > 0.85 and (i + 3 < n and luma[i + 3] < luma[i] - 0.3)
            events.append(
                {
                    "frame": i,
                    "t": stream.timestamps[i],
                    "type": "flash" if flash else "cut",
                    "duration": 0.0,
                    "strength": round(float(hist[i]), 3),
                }
            )
            taken[i] = True
    # Gradual transitions: a run of frames where every step changes a little and the
    # run as a whole changes a lot, with no hard cut inside.
    i = 1
    while not sparse and i < n - 4:
        if taken[i] or diffs[i] < 0.006:
            i += 1
            continue
        j = i
        while j < n - 1 and not taken[j + 1] and 0.006 <= diffs[j + 1] < 0.08 and j - i < 45:
            j += 1
        length = j - i + 1
        total = float(np.abs(luma[j] - luma[i - 1])) + float(hist[i : j + 1].sum()) / 4
        monotone = np.all(np.diff(luma[i - 1 : j + 1]) <= 0.01) or np.all(
            np.diff(luma[i - 1 : j + 1]) >= -0.01
        )
        steady_motion = np.mean([abs(m["dx"]) + abs(m["dy"]) for m in stream.motion[i : j + 1]])
        if 6 <= length <= 45 and total > 0.25 and monotone and steady_motion < 1.5:
            kind = "dissolve"
            if luma[j] < 0.04:
                kind = "fade_out"
            elif luma[i - 1] < 0.04:
                kind = "fade_in"
            events.append(
                {
                    "frame": i,
                    "t": stream.timestamps[i],
                    "type": kind,
                    "duration": round(length / (fps or 30), 3),
                    "strength": round(total, 3),
                }
            )
            taken[i : j + 1] = True
            i = j + 1
        else:
            i = j + 1
    return sorted(events, key=lambda e: e["frame"])


def _camera_label(motions: list[dict[str, float]], fps: float) -> dict[str, Any]:
    if not motions:
        return {"movement": "static", "pan_px_s": 0.0, "zoom_rate": 0.0}
    dx = float(np.median([m["dx"] for m in motions]))
    dy = float(np.median([m["dy"] for m in motions]))
    zoom = float(np.median([m["zoom"] for m in motions]))
    jitter = float(np.std([m["dx"] for m in motions]) + np.std([m["dy"] for m in motions]))
    pan = math.hypot(dx, dy) * fps
    zoom_rate = zoom * fps
    if abs(zoom_rate) > 0.6 and abs(zoom_rate) > pan * 0.3:
        movement = "push_in" if zoom_rate > 0 else "pull_out"
    elif pan > 1.5:
        if abs(dx) >= abs(dy):
            movement = "pan_right" if dx > 0 else "pan_left"
        else:
            movement = "tilt_down" if dy > 0 else "tilt_up"
    elif jitter > 1.2:
        movement = "handheld"
    else:
        movement = "static"
    return {"movement": movement, "pan_px_s": round(pan, 2), "zoom_rate": round(zoom_rate, 3)}


def build_shots(
    stream: FrameStream, transitions: list[dict[str, Any]], fps: float, frames_path: Path
) -> list[dict[str, Any]]:
    """Shots between transitions, with framing, movement and in-shot state changes."""
    bounds = [0] + [e["frame"] for e in transitions if e["type"] in {"cut", "flash"}]
    for e in transitions:
        if e["type"] not in {"cut", "flash"}:
            bounds.append(e["frame"] + max(int(e["duration"] * fps) // 2, 1))
    bounds = sorted(set(b for b in bounds if 0 <= b < stream.count)) + [stream.count]
    by_frame = {e["frame"]: e for e in transitions}
    rows = stream.summary_rows
    shots: list[dict[str, Any]] = []
    for number, (a, b) in enumerate(zip(bounds[:-1], bounds[1:], strict=False)):
        if b <= a:
            continue
        seg = rows[a:b]
        lumas = stream.luma[a:b]
        motions = stream.motion[a + 1 : b]
        camera = _camera_label(motions, fps)
        incoming = by_frame.get(a) or next(
            (
                e
                for e in transitions
                if e["type"] not in {"cut", "flash"}
                and e["frame"] <= a <= e["frame"] + int(e["duration"] * fps) + 1
            ),
            None,
        )
        # Visual-state changes inside the shot: the hash jumps but not enough to be a cut.
        states = [
            {
                "frame": i,
                "t": stream.timestamps[i],
                "kind": "caption_change"
                if stream.caption_sig[i] != stream.caption_sig[i - 1]
                else "state_change",
            }
            for i in range(a + 1, b)
            if 6 <= stream.hash_dist[i] < 14
            or (
                stream.caption_sig[i] != stream.caption_sig[i - 1]
                and (
                    stream.caption_sig[i] == 0
                    or stream.caption_sig[i - 1] == 0
                    or _hamming(stream.caption_sig[i], stream.caption_sig[i - 1]) > 12
                )
            )
        ]
        mean_luma = float(np.mean(lumas))
        edge = float(np.mean([r["edge"] for r in seg]))
        sx = float(np.mean([r["sx"] for r in seg]))
        sy = float(np.mean([r["sy"] for r in seg]))
        thirds = min(abs(sx - 1 / 3), abs(sx - 2 / 3))
        framing = (
            "centered" if abs(sx - 0.5) < 0.07 else "rule_of_thirds" if thirds < 0.07 else "offset"
        )
        start_t = stream.timestamps[a]
        end_t = stream.timestamps[b] if b < stream.count else stream.timestamps[-1] + 1 / fps
        shots.append(
            {
                "shot_id": f"S{number + 1:04d}",
                "scene_id": "",
                "start_frame": a,
                "end_frame": b - 1,
                "start": round(start_t, 4),
                "end": round(end_t, 4),
                "frames": b - a,
                "duration": round(end_t - start_t, 4),
                "transition_in": (incoming or {"type": "start" if a == 0 else "cut"})["type"],
                "transition_in_duration": (incoming or {}).get("duration", 0.0),
                "luma_mean": round(mean_luma, 4),
                "ground": "light" if mean_luma > 0.55 else "dark" if mean_luma < 0.25 else "mid",
                "contrast": round(float(np.mean([r["std"] for r in seg])), 4),
                "saturation": round(float(np.mean([r["sat"] for r in seg])), 4),
                "monochrome_share": round(float(np.mean([r["mono"] for r in seg])), 3),
                "edge_density": round(edge, 4),
                "detail": "dense" if edge > 0.12 else "sparse" if edge < 0.03 else "moderate",
                "subject_x": round(sx, 3),
                "subject_y": round(sy, 3),
                "framing": framing,
                "camera": camera["movement"],
                "pan_px_s": camera["pan_px_s"],
                "zoom_rate": camera["zoom_rate"],
                "caption_share": round(
                    float(np.mean([c >= 0.004 for c in stream.caption[a:b]])), 3
                ),
                "label_share": round(float(np.mean([r["label"] >= 0.004 for r in seg])), 3),
                "state_changes": states[:40],
                "semantic": {"status": "not_inspected"},
            }
        )
    # Scenes: consecutive shots on the same ground with no fade between them.
    scene = 0
    for index, shot in enumerate(shots):
        if (
            index == 0
            or shot["transition_in"] in {"fade_in", "fade_out"}
            or (shot["ground"] != shots[index - 1]["ground"] and shot["ground"] == "light")
        ):
            scene += 1
        shot["scene_id"] = f"SC{scene:03d}"
    return shots


def annotate_frames(
    frames_path: Path, shots: list[dict[str, Any]], transitions: list[dict[str, Any]]
) -> None:
    """Add shot, scene and transition status to every frame line (streamed rewrite)."""
    marks: dict[int, str] = {e["frame"]: e["type"] for e in transitions}
    spans = [(s["start_frame"], s["end_frame"], s["shot_id"], s["scene_id"]) for s in shots]
    tmp = frames_path.with_suffix(".tmp")
    at = 0
    with frames_path.open(encoding="utf-8") as src, tmp.open("w", encoding="utf-8") as dst:
        for line in src:
            record = json.loads(line)
            frame = int(record["frame"])
            while at < len(spans) - 1 and frame > spans[at][1]:
                at += 1
            shot = spans[at] if spans else (0, 0, "", "")
            record["shot_id"], record["scene_id"] = shot[2], shot[3]
            record["transition"] = marks.get(frame, "none")
            record["confidence"] = 0.9 if record["motion"]["match"] > 0.05 else 0.6
            dst.write(json.dumps(record, separators=(",", ":")) + "\n")
    tmp.replace(frames_path)


# ------------------------------------------------------------------------ captions


def caption_segments(stream: FrameStream, fps: float) -> list[dict[str, Any]]:
    """Spans where the caption band carries the same text, from its band signature."""
    segments: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for i in range(stream.count):
        sig = stream.caption_sig[i]
        present = sig != 0
        same = current is not None and present and _hamming(sig, current["sig"]) <= 12
        if current is not None and not same:
            current["end_frame"] = i - 1
            segments.append(current)
            current = None
        if present and current is None:
            current = {"start_frame": i, "sig": sig}
    if current is not None:
        current["end_frame"] = stream.count - 1
        segments.append(current)
    out = []
    for seg in segments:
        a, b = seg["start_frame"], seg["end_frame"]
        if b - a + 1 < max(int(fps * 0.25), 3):
            continue
        end_t = stream.timestamps[b] + 1 / (fps or 30)
        boxes = [r["cap_box"] for r in stream.summary_rows[a : b + 1] if r["cap_box"]]
        box = (
            [round(float(np.median([bx[k] for bx in boxes])), 4) for k in range(4)] if boxes else []
        )
        out.append(
            {
                "start_frame": a,
                "end_frame": b,
                "start": stream.timestamps[a],
                "end": round(end_t, 4),
                "duration": round(end_t - stream.timestamps[a], 4),
                "bbox": box,
                "mid_t": stream.timestamps[(a + b) // 2],
            }
        )
    return out


def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def ocr_png(
    png: bytes, *, region: tuple[float, float, float, float] | None = None
) -> dict[str, Any]:
    """Words, boxes and confidences from Tesseract (TSV), optionally inside a region."""
    if not tesseract_available() or not png:
        return {"status": "unavailable", "text": "", "words": []}
    from io import BytesIO

    from PIL import Image, ImageOps

    image = Image.open(BytesIO(png)).convert("L")
    w, h = image.size
    offset = (0, 0)
    if region:
        box = (int(region[0] * w), int(region[1] * h), int(region[2] * w), int(region[3] * h))
        image = image.crop(box)
        offset = (box[0], box[1])
    # Light text on dark ground reads better inverted and enlarged.
    if np.asarray(image).mean() < 110:
        image = ImageOps.invert(image)
    scale = 3 if image.size[1] < 200 else 2
    image = image.resize((image.size[0] * scale, image.size[1] * scale))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    out = subprocess.run(  # noqa: S603
        [_bin("tesseract"), "stdin", "stdout", "--psm", "6", "tsv"],
        input=buffer.getvalue(),
        capture_output=True,
        timeout=60,
        check=False,
    )
    words = []
    for line in out.stdout.decode(errors="replace").splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) < 12 or not parts[11].strip():
            continue
        conf = float(parts[10])
        token = parts[11].strip()
        if conf < 55 or sum(ch.isalnum() for ch in token) < max(1, len(token) // 2):
            continue
        x, y, bw, bh = (int(v) / scale for v in parts[6:10])
        words.append(
            {
                "text": parts[11].strip(),
                "conf": round(conf / 100, 2),
                "box": [
                    round((x + offset[0]) / w, 4),
                    round((y + offset[1]) / h, 4),
                    round((x + bw + offset[0]) / w, 4),
                    round((y + bh + offset[1]) / h, 4),
                ],
                "line": int(parts[4]),
                "block": int(parts[2]),
            }
        )
    # Tesseract reads texture as stray one-letter words ("y", "ae"); keep single
    # characters only when they are digits, and call a read with almost nothing left
    # unreadable instead of reporting noise as on-screen text.
    words = [w for w in words if len(w["text"]) > 1 or w["text"].isdigit()]
    text = " ".join(word["text"] for word in words)
    if sum(ch.isalnum() for ch in text) < 3:
        return {"status": "unreadable", "text": "", "words": []}
    return {"status": "ok", "text": text, "words": words}


def classify_text(text: str, box: list[float], height_ratio: float) -> str:
    """Spoken subtitle, title card, statistic, date, quote, label or annotation."""
    stripped = text.strip()
    if re.search(r"[$€£]\s?\d|\d+(\.\d+)?\s?(BN|bn|billion|million|%|¢)", stripped):
        return "statistic"
    if re.fullmatch(r"(\d{1,2}\s+){1,}\d{1,2}", stripped) or re.search(
        r"\b(January|February|March|April|May|June|July|August|September|October|November|"
        r"December)\b.*\d{4}|\b(19|20)\d{2}\b",
        stripped,
    ):
        return "date"
    if stripped.startswith(("\u201c", '"')):
        return "quote"
    if box and box[1] > 0.78 and height_ratio < 0.07:
        return "subtitle"
    if re.fullmatch(r"0?\d\s+[A-Z][A-Z ]+", stripped):
        return "chapter_heading"
    if box and box[1] < 0.15 and height_ratio < 0.04:
        return "corner_label"
    if height_ratio > 0.08:
        return "title_card"
    return "annotation"


# --------------------------------------------------------------------------- audio


def decode_audio(path: str | Path, start: float, end: float) -> np.ndarray:
    """Mono float32 samples at AUDIO_RATE for the interval (5 minutes is ~26 MB)."""
    out = subprocess.run(  # noqa: S603
        [
            _bin("ffmpeg"),
            "-v",
            "error",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(path),
            "-t",
            f"{end - start:.3f}",
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(AUDIO_RATE),
            "-f",
            "f32le",
            "-",
        ],
        capture_output=True,
        timeout=600,
        check=False,
    )
    return np.frombuffer(out.stdout, dtype=np.float32).copy()


def loudness(path: str | Path, start: float, end: float) -> dict[str, Any]:
    """Integrated loudness, range and true peak from FFmpeg's EBU R128 meter."""
    out = subprocess.run(  # noqa: S603
        [
            _bin("ffmpeg"),
            "-hide_banner",
            "-nostats",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(path),
            "-t",
            f"{end - start:.3f}",
            "-vn",
            "-af",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    text = out.stderr[-1500:]

    def grab(pattern: str) -> float | None:
        found = re.findall(pattern, text)
        return float(found[-1]) if found else None

    return {
        "integrated_lufs": grab(r"I:\s+(-?[\d.]+) LUFS"),
        "loudness_range_lu": grab(r"LRA:\s+(-?[\d.]+) LU"),
        "true_peak_dbfs": grab(r"Peak:\s+(-?[\d.]+) dBFS"),
        "method": "ffmpeg ebur128",
    }


def audio_features(samples: np.ndarray, *, offset: float = 0.0) -> dict[str, Any]:
    """Per-hop energy, spectral shape and flux; then events by explainable rules."""
    from scipy.signal import find_peaks, stft

    if samples.size < WIN * 2:
        return {"events": [], "series": {}, "speech_share": 0.0, "music_share": 0.0}
    _, _, spec = stft(samples, fs=AUDIO_RATE, nperseg=WIN, noverlap=WIN - HOP, boundary=None)
    mag = np.abs(spec).astype(np.float32)
    freqs = np.linspace(0, AUDIO_RATE / 2, mag.shape[0])
    power = mag**2
    total = power.sum(axis=0) + 1e-12
    hop_t = HOP / AUDIO_RATE
    times = offset + np.arange(mag.shape[1]) * hop_t
    rms_db = 10 * np.log10(total / mag.shape[0] + 1e-12)
    rms_db = rms_db - rms_db.max()  # relative to the loudest moment
    speech_band = power[(freqs >= 300) & (freqs <= 3400)].sum(axis=0) / total
    low = power[freqs < 150].sum(axis=0) / total
    high = power[freqs > 5000].sum(axis=0) / total
    centroid = (power * freqs[:, None]).sum(axis=0) / total
    flatness = np.exp(np.mean(np.log(mag + 1e-9), axis=0)) / (np.mean(mag, axis=0) + 1e-9)
    flux = np.maximum(np.diff(np.log1p(mag), axis=1), 0).sum(axis=0)
    flux = np.concatenate([[0.0], flux])

    # Speech: the speech-band envelope pulses at syllable rate (3-6 Hz).
    per_second = int(1 / hop_t)
    speech = np.zeros(mag.shape[1], dtype=bool)
    music = np.zeros(mag.shape[1], dtype=bool)
    env = power[(freqs >= 300) & (freqs <= 3400)].sum(axis=0)
    for start in range(0, mag.shape[1] - per_second, per_second // 2):
        seg = env[start : start + per_second]
        if seg.max() <= 0:
            continue
        spectrum = np.abs(np.fft.rfft(seg - seg.mean()))
        mod_f = np.fft.rfftfreq(seg.size, hop_t)
        syll = spectrum[(mod_f >= 3) & (mod_f <= 6)].sum() / (spectrum[1:].sum() + 1e-9)
        loud = rms_db[start : start + per_second].mean() > -38
        if syll > 0.28 and speech_band[start : start + per_second].mean() > 0.45 and loud:
            speech[start : start + per_second] = True
        tonal = flatness[start : start + per_second].mean() < 0.08
        if tonal and rms_db[start : start + per_second].mean() > -45:
            music[start : start + per_second] = True

    events: list[dict[str, Any]] = []

    def spans(mask: np.ndarray, kind: str, min_s: float, **extra: Any) -> None:
        run = None
        for i, on in enumerate(np.append(mask, False)):
            if on and run is None:
                run = i
            elif not on and run is not None:
                if (i - run) * hop_t >= min_s:
                    level = float(rms_db[run:i].mean())
                    events.append(
                        {
                            "type": kind,
                            "start": round(float(times[run]), 3),
                            "end": round(float(times[min(i, len(times) - 1)]), 3),
                            "duration": round((i - run) * hop_t, 3),
                            "relative_level_db": round(level, 1),
                            "centroid_hz": round(float(centroid[run:i].mean()), 0),
                            **extra,
                        }
                    )
                run = None

    spans(rms_db < -45, "silence", 0.25, method="rms<-45 dB rel")
    spans(speech, "narration", 0.8, method="syllable-rate modulation")
    spans(music & ~speech, "music_exposed", 1.0, method="tonal, no speech")
    spans(music & speech, "music_under_narration", 1.0, method="tonal under speech")

    threshold = np.median(flux) + 3 * np.std(flux)
    peaks, _ = find_peaks(flux, height=threshold, distance=int(0.12 / hop_t))
    for p in peaks:
        rise = rms_db[p] - rms_db[max(0, p - 4)]
        after = rms_db[p : p + int(0.25 / hop_t)]
        decay = float(after[0] - after[-1]) if after.size > 1 else 0.0
        if speech[p] and rise < 12:
            continue  # syllable onsets are narration, not effects
        if low[p] > 0.35 and decay > 6:
            kind = "impact"
        elif high[p] > 0.25 and decay > 10:
            kind = "click_or_tick"
        else:
            kind = "onset"
        events.append(
            {
                "type": kind,
                "start": round(float(times[p]), 3),
                "end": round(float(times[p]) + 0.25, 3),
                "duration": 0.25,
                "relative_level_db": round(float(rms_db[p]), 1),
                "centroid_hz": round(float(centroid[p]), 0),
                "method": "spectral-flux onset",
            }
        )
    # Risers: energy and brightness climbing for over half a second, then a peak.
    smooth = np.convolve(rms_db, np.ones(8) / 8, mode="same")
    bright = np.convolve(centroid, np.ones(8) / 8, mode="same")
    i = 0
    span = int(0.6 / hop_t)
    while i < len(smooth) - span:
        if (
            smooth[i + span] - smooth[i] > 9
            and bright[i + span] > bright[i] * 1.3
            and not speech[i]
        ):
            events.append(
                {
                    "type": "riser",
                    "start": round(float(times[i]), 3),
                    "end": round(float(times[i + span]), 3),
                    "duration": round(span * hop_t, 3),
                    "relative_level_db": round(float(smooth[i + span]), 1),
                    "centroid_hz": round(float(bright[i + span]), 0),
                    "method": "rising energy+centroid",
                }
            )
            i += span
        i += 4
    step = max(int(0.5 / hop_t), 1)
    series = {
        "t": [round(float(x), 2) for x in times[::step]],
        "level_db": [round(float(x), 1) for x in rms_db[::step]],
        "speech": [bool(x) for x in speech[::step]],
        "music": [bool(x) for x in music[::step]],
    }
    return {
        "events": sorted(events, key=lambda e: e["start"]),
        "series": series,
        "speech_share": round(float(speech.mean()), 3),
        "music_share": round(float(music.mean()), 3),
        "silence_share": round(float((rms_db < -45).mean()), 3),
        "speech_rate_note": "words per minute needs a transcript",
    }


def transcribe(
    path: str | Path, start: float, end: float, progress: ProgressFn | None = None
) -> dict[str, Any]:
    """Word-level transcript with faster-whisper when installed; otherwise unavailable."""
    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return {"status": "unavailable", "reason": "faster-whisper is not installed", "words": []}
    samples = decode_audio(path, start, end)
    import scipy.signal

    audio16 = scipy.signal.resample_poly(samples, 16000, AUDIO_RATE).astype(np.float32)
    model = WhisperModel(
        "base.en",
        device="cpu",
        compute_type="int8",
        download_root=os.environ.get("WHISPER_MODEL_DIR") or None,
    )
    segments, info = model.transcribe(audio16, word_timestamps=True, vad_filter=True)
    words = []
    sentences = []
    span = max(len(audio16) / 16000.0, 0.001)
    for seg in segments:
        if progress is not None:
            # Real progress: how much of the audio has been transcribed so far.
            progress("transcript", min(float(seg.end) / span, 1.0))
        sentences.append(
            {
                "start": round(start + seg.start, 3),
                "end": round(start + seg.end, 3),
                "text": seg.text.strip(),
                "confidence": round(math.exp(float(seg.avg_logprob)), 3),
            }
        )
        for word in seg.words or []:
            words.append(
                {
                    "word": word.word.strip(),
                    "start": round(start + word.start, 3),
                    "end": round(start + word.end, 3),
                    # Plain Python numbers: the engine returns NumPy scalars, which
                    # the JSON artifacts cannot hold.
                    "confidence": round(float(word.probability), 3),
                    "speaker": "narrator",
                    "review": bool(float(word.probability) < 0.5),
                }
            )
    return {
        "status": "ok",
        "engine": "faster-whisper base.en",
        "language": str(info.language),
        "words": words,
        "sentences": sentences,
        "speaker_note": "single-speaker assumption; no diarization model is installed",
    }


def capabilities() -> dict[str, Any]:
    """Which analysis tools this machine really has. Nothing here is assumed."""
    import importlib.util

    def has(module: str) -> bool:
        return importlib.util.find_spec(module) is not None

    def tool(name: str) -> dict[str, Any]:
        try:
            path = _bin(name)
            out = subprocess.run(  # noqa: S603
                [path, "-version"], capture_output=True, text=True, timeout=10, check=False
            )
            first = (out.stdout or out.stderr).splitlines()[0] if out.returncode == 0 else ""
            return {"available": out.returncode == 0, "version": first[:80]}
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "version": "", "error": type(exc).__name__}

    return {
        "ffmpeg": tool("ffmpeg"),
        "ffprobe": tool("ffprobe"),
        "ocr": {"available": tesseract_available(), "engine": "tesseract"},
        "transcription": {
            "available": has("faster_whisper"),
            "engine": "faster-whisper base.en",
        },
        "numpy": {"available": has("numpy")},
        "scipy": {"available": has("scipy")},
        "blender": {"available": shutil.which("blender") is not None},
    }


# ----------------------------------------------------------------------- outputs


def write_shots_csv(shots: list[dict[str, Any]], path: Path) -> None:
    columns = [
        "shot_id",
        "scene_id",
        "start",
        "end",
        "duration",
        "frames",
        "transition_in",
        "transition_in_duration",
        "ground",
        "luma_mean",
        "contrast",
        "saturation",
        "framing",
        "subject_x",
        "subject_y",
        "camera",
        "pan_px_s",
        "zoom_rate",
        "detail",
        "caption_share",
        "label_share",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for shot in shots:
            writer.writerow(shot)


def write_jsonl(rows: list[dict[str, Any]], path: Path) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, separators=(",", ":")) + "\n")
