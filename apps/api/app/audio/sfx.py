"""Built-in sound design: effects and a dark music bed made in code, with no keys.

The scene films report when each visual action happens (a page landing, a marker
stroke, a whip-pan). This module turns that list into one "sound design" stem for the
whole programme: the right effect on the right frame, over an optional ambient bed that
ducks under the narrator, swells into each chapter and drops to silence just before the
chapter card hits.

Everything is synthesised with numpy, so it costs nothing and needs no licence.
"""

from __future__ import annotations

import hashlib
import json
import wave
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

RATE = 32000
SFX_NAMES = (
    "whoosh", "swell", "sub_drop", "paper", "marker", "keys", "ticker", "hit", "tick",
    "ping", "shutter", "flip", "pen", "thud", "riser", "drone", "stamp",
)  # fmt: skip
# How loud each effect sits against a narrator mastered to about -14 LUFS.
SFX_GAIN = {
    "whoosh": 0.16, "swell": 0.20, "sub_drop": 0.42, "paper": 0.13, "marker": 0.07,
    "keys": 0.09, "ticker": 0.07, "hit": 0.34, "tick": 0.10, "ping": 0.10, "shutter": 0.12,
    "flip": 0.12, "pen": 0.09, "thud": 0.26, "riser": 0.17, "drone": 0.15, "stamp": 0.24,
}  # fmt: skip
# Effects that are meant to come in quick runs (counters, typing, map points).
_RAPID = {"tick", "ping", "keys", "ticker", "marker", "flip", "pen"}
BED_GAIN = 0.11
BED_DUCKED = 0.32  # share of the bed left under the narrator (deeper duck, wider range)
MOODS = ("ambient", "tension", "pulse", "reveal", "warm", "solemn")
# A scene may ask for no bed at all: the narrator alone, or the film's own silence.
NO_BED = "none"
# Root notes a bed can sit on (A, C, D, F, G, low to high), so beds differ in key.
_ROOTS = (55.0, 65.41, 73.42, 43.65, 49.0)


def _noise(seconds: float, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).standard_normal(int(seconds * RATE)).astype(np.float32)


def _band(signal: np.ndarray, low: float, high: float) -> np.ndarray:
    spectrum = np.fft.rfft(signal)
    freqs = np.fft.rfftfreq(len(signal), 1 / RATE)
    centre, width = (low + high) / 2, max((high - low) / 2, 1.0)
    spectrum *= np.exp(-(((freqs - centre) / width) ** 4))
    return np.fft.irfft(spectrum, len(signal)).astype(np.float32)


def _t(seconds: float) -> np.ndarray:
    return np.arange(int(seconds * RATE), dtype=np.float32) / RATE


def _norm(signal: np.ndarray) -> np.ndarray:
    peak = float(np.max(np.abs(signal))) or 1.0
    return (signal / peak).astype(np.float32)


def _sweep(seconds: float, start: float, end: float) -> np.ndarray:
    t = _t(seconds)
    freq = start * (end / start) ** (t / seconds)
    return np.sin(2 * np.pi * np.cumsum(freq) / RATE).astype(np.float32)


def _click(seed: int, seconds: float = 0.03, tone: float = 2200.0) -> np.ndarray:
    t = _t(seconds)
    body = _band(_noise(seconds, seed), 1500, 7000) * 0.7 + np.sin(2 * np.pi * tone * t) * 0.5
    return (body * np.exp(-t * 160)).astype(np.float32)


def _place(target: np.ndarray, sound: np.ndarray, at: float, gain: float = 1.0) -> None:
    start = int(at * RATE)
    if start >= len(target) or start < 0:
        return
    end = min(start + len(sound), len(target))
    target[start:end] += sound[: end - start] * gain


@lru_cache(maxsize=64)
def effect_variant(name: str, variant: int) -> np.ndarray:
    """The same effect at a slightly different pitch and length.

    Hearing one identical whoosh or click on every cut is what makes sound design
    feel pasted on; five takes of each, chosen per event, read as played by hand.
    """
    base = effect(name)
    factor = (1.0, 0.92, 1.08, 0.86, 1.15)[variant % 5]
    if factor == 1.0:
        return base
    length = max(int(len(base) / factor), 8)
    at = np.linspace(0, len(base) - 1, length, dtype=np.float32)
    return np.interp(at, np.arange(len(base), dtype=np.float32), base).astype(np.float32)


@lru_cache(maxsize=32)
def effect(name: str) -> np.ndarray:
    """One effect as mono float samples, peak-normalised."""
    if name == "whoosh":
        seconds = 0.5
        t = _t(seconds)
        low = _band(_noise(seconds, 1), 200, 1200) * np.exp(-(((t - 0.18) / 0.10) ** 2))
        high = _band(_noise(seconds, 2), 1200, 6000) * np.exp(-(((t - 0.27) / 0.09) ** 2))
        return _norm(low + high * 0.8)
    if name == "swell":
        seconds = 1.3
        t = _t(seconds)
        rise = (t / seconds) ** 3
        air = _band(_noise(seconds, 3), 300, 3500) * rise
        tone = _sweep(seconds, 70, 150) * rise * 0.8
        out = (air + tone) * np.minimum((seconds - t) / 0.06, 1.0)
        return _norm(out)
    if name == "sub_drop":
        seconds = 1.5
        t = _t(seconds)
        out = _sweep(seconds, 82, 34) * np.exp(-t * 2.6)
        out[: len(_click(4))] += _click(4, tone=900) * 0.35
        return _norm(out)
    if name == "paper":
        seconds = 0.36
        t = _t(seconds)
        flutter = 0.55 + 0.45 * np.abs(np.sin(2 * np.pi * 21 * t + 0.6))
        out = _band(_noise(seconds, 5), 2200, 9000) * flutter * np.exp(-(((t - 0.12) / 0.11) ** 2))
        return _norm(out)
    if name == "marker":
        seconds = 0.55
        t = _t(seconds)
        envelope = np.minimum(t / 0.05, 1.0) * np.minimum((seconds - t) / 0.12, 1.0)
        grit = 0.7 + 0.3 * np.sin(2 * np.pi * 38 * t)
        return _norm(_band(_noise(seconds, 6), 1800, 5200) * envelope * grit)
    if name == "keys":
        out = np.zeros(int(1.0 * RATE), dtype=np.float32)
        rng = np.random.default_rng(7)
        at = 0.0
        for index in range(9):
            _place(
                out, _click(20 + index, tone=1700 + 90 * (index % 4)), at, 0.6 + rng.random() * 0.4
            )
            at += 0.07 + float(rng.random()) * 0.07
        return _norm(out)
    if name == "ticker":
        out = np.zeros(int(1.25 * RATE), dtype=np.float32)
        for index in range(16):
            # Ticks crowd together as the counter lands.
            at = 1.15 * (1 - (1 - index / 16) ** 1.6)
            _place(out, _click(40 + index, 0.02, 1500 + index * 45), at, 0.5 + index / 32)
        return _norm(out)
    if name == "hit":
        seconds = 0.7
        t = _t(seconds)
        out = _sweep(seconds, 110, 42) * np.exp(-t * 7)
        out += _band(_noise(seconds, 8), 300, 2500) * np.exp(-t * 40) * 0.5
        return _norm(out)
    if name == "tick":
        return _norm(_click(9, 0.06, 1250))
    if name == "ping":
        seconds = 0.7
        t = _t(seconds)
        out = np.sin(2 * np.pi * 1320 * t) + 0.4 * np.sin(2 * np.pi * 1980 * t)
        return _norm(out * np.exp(-t * 7) * np.minimum(t / 0.004, 1.0))
    if name == "shutter":
        out = np.zeros(int(0.2 * RATE), dtype=np.float32)
        _place(out, _click(10, 0.035, 900), 0.0)
        _place(out, _click(11, 0.045, 700), 0.075, 0.8)
        return _norm(out)
    if name == "flip":
        # A split-flap tile: a soft clack, then the tile settling.
        out = np.zeros(int(0.16 * RATE), dtype=np.float32)
        _place(out, _click(12, 0.03, 520), 0.0)
        _place(out, _click(13, 0.02, 2600), 0.012, 0.35)
        _place(out, _click(14, 0.03, 380), 0.07, 0.4)
        return _norm(out)
    if name == "pen":
        # One firm stroke of a felt pen across paper.
        seconds = 0.42
        t = _t(seconds)
        envelope = np.minimum(t / 0.03, 1.0) * np.minimum((seconds - t) / 0.05, 1.0)
        grit = 0.75 + 0.25 * np.sin(2 * np.pi * 55 * t)
        return _norm(_band(_noise(seconds, 15), 900, 4200) * envelope * grit)
    if name == "thud":
        # A low, dry impact: weight under a line without the click of a "hit".
        seconds = 0.9
        t = _t(seconds)
        out = _sweep(seconds, 68, 36) * np.exp(-t * 5.5) * np.minimum(t / 0.006, 1.0)
        out += _band(_noise(seconds, 16), 80, 400) * np.exp(-t * 18) * 0.35
        return _norm(out)
    if name == "riser":
        # Two seconds of rising air and tone that stops dead: the breath before a turn.
        seconds = 2.0
        t = _t(seconds)
        rise = (t / seconds) ** 2.4
        air = _band(_noise(seconds, 17), 500, 7000) * rise
        tone = _sweep(seconds, 180, 620) * rise * 0.5
        return _norm((air + tone) * np.minimum((seconds - t) / 0.015, 1.0))
    if name == "drone":
        # Room tone that swells and settles under a drawn place.
        seconds = 3.2
        t = _t(seconds)
        envelope = np.sin(np.pi * t / seconds) ** 1.5
        tone = np.sin(2 * np.pi * 55 * t) + 0.5 * np.sin(2 * np.pi * 82.5 * t + 0.4)
        air = _band(_noise(seconds, 18), 120, 900) * 0.6
        return _norm((tone * (0.8 + 0.2 * np.sin(2 * np.pi * 0.7 * t)) + air) * envelope)
    if name == "stamp":
        seconds = 0.5
        t = _t(seconds)
        out = _sweep(seconds, 140, 60) * np.exp(-t * 16)
        out += _band(_noise(seconds, 19), 600, 5000) * np.exp(-t * 55) * 0.8
        return _norm(out)
    raise KeyError(name)


@lru_cache(maxsize=12)
def _bed_loop(mood: str, variant: int = 0) -> np.ndarray:
    """Sixteen seconds of seamless ambience for one mood, in the variant's key."""
    seconds = 16.0
    t = _t(seconds)
    root = _ROOTS[variant % len(_ROOTS)]
    k = root / 55.0

    # Every partial completes whole cycles in the loop, so it repeats without a click.
    def tone(freq: float, level: float, wobble: float = 0.0) -> np.ndarray:
        exact = round(freq * seconds) / seconds
        lfo = 1.0 + wobble * np.sin(2 * np.pi * t / seconds * 2 + freq)
        return (np.sin(2 * np.pi * exact * t) * level * lfo).astype(np.float32)

    if mood == "warm":
        # A major chord with a slow rise and fall: hopeful, for arrivals and wins.
        out = tone(55.0 * k * 2, 0.8, 0.2) + tone(69.3 * k * 2, 0.45, 0.35)
        out += tone(82.4 * k * 2, 0.4, 0.3) + tone(110.0 * k * 2, 0.2, 0.45)
        out += tone(138.6 * k * 2, 0.1, 0.5)
    elif mood == "solemn":
        # One low note and its octave, almost still: room for a heavy line.
        out = tone(55.0 * k, 0.9, 0.12) + tone(110.0 * k, 0.22, 0.2) + tone(65.4 * k, 0.3, 0.3)
    else:
        out = tone(55.0 * k, 1.0, 0.25) + tone(55.4 * k, 0.6)
        out += tone(110.0 * k, 0.35, 0.3) + tone(164.8 * k, 0.16, 0.4)
        if mood == "tension":
            out += tone(58.27 * k, 0.5, 0.3) + tone(116.5 * k, 0.2, 0.5)
            out += tone(233.1 * k, 0.06, 0.6)
        elif mood == "pulse":
            rate = (2.0, 1.5, 2.5)[variant % 3]
            beat = 0.5 + 0.5 * np.sin(2 * np.pi * rate * t - np.pi / 2)
            out += tone(82.4 * k, 0.5) * beat**3 + tone(220.0 * k, 0.08, 0.5)
        elif mood == "reveal":
            out += tone(130.8 * k, 0.3, 0.4) + tone(196.0 * k, 0.16, 0.5)
            out += tone(261.6 * k, 0.07, 0.6)
        else:
            out += tone(82.4 * k, 0.3, 0.4)
    air = _band(_noise(seconds, 12 + variant), 400, 2600)
    edge = np.minimum(t / 1.0, 1.0) * np.minimum((seconds - t) / 1.0, 1.0)
    out += air * 0.05 * (0.6 + 0.4 * np.sin(2 * np.pi * t / seconds)) * edge
    return _norm(out)


def _envelope(length: int, windows: list[tuple[float, float]], inside: float, outside: float,
              ramp: float) -> np.ndarray:  # fmt: skip
    """A gain curve that sits at ``inside`` during the windows and ``outside`` elsewhere."""
    gain = np.full(length, outside, dtype=np.float32)
    for start, end in windows:
        a, b = max(int(start * RATE), 0), min(int(end * RATE), length)
        if b > a:
            gain[a:b] = inside
    size = max(int(ramp * RATE), 1)
    kernel = np.ones(size, dtype=np.float32) / size
    return np.convolve(gain, kernel, mode="same").astype(np.float32)


def render_stem(
    *,
    duration: float,
    events: list[dict[str, Any]],
    moods: list[dict[str, Any]] | None = None,
    narration: list[list[float]] | None = None,
    drops: list[float] | None = None,
    with_bed: bool = True,
    seed: int = 0,
) -> np.ndarray:
    """The whole sound-design stem as mono samples.

    ``events`` are ``{"t", "sfx"}`` in programme seconds; ``moods`` are
    ``{"start", "end", "mood"}`` spans for the bed; ``narration`` are the spans where the
    narrator speaks (the bed ducks there and breathes in the pauses); ``drops`` are the
    moments the bed cuts to silence, each led by a swell. A span whose mood is
    ``"none"`` has no bed: that stretch plays on the narrator and the effects alone.
    ``seed`` is the video's own number, so two videos do not share keys or takes.
    """
    length = max(int(duration * RATE), RATE)
    out = np.zeros(length, dtype=np.float32)
    if with_bed:
        bed = np.zeros(length, dtype=np.float32)
        spans = moods or [{"start": 0.0, "end": duration, "mood": "ambient"}]
        for number, span in enumerate(spans):
            mood = str(span.get("mood") or "ambient")
            if mood == NO_BED:
                continue
            variant = int(span.get("variant", seed + number // 2))
            loop = _bed_loop(mood if mood in MOODS else "ambient", variant % len(_ROOTS))
            a = max(int(float(span["start"]) * RATE), 0)
            b = min(int(float(span["end"]) * RATE), length)
            if b <= a:
                continue
            piece = np.resize(np.roll(loop, -(a % len(loop))), b - a).copy()
            fade = min(int(1.4 * RATE), (b - a) // 2)
            if fade > 1:
                ramp = np.linspace(0, 1, fade, dtype=np.float32)
                piece[:fade] *= ramp
                piece[-fade:] *= ramp[::-1]
            bed[a:b] += piece
        windows = [(float(s) - 0.05, float(e) + 0.25) for s, e in narration or []]
        bed *= _envelope(length, windows, BED_DUCKED, 1.0, 0.35)
        for moment in drops or []:
            # Swell for a second and a half, then nothing for a beat: the silence is
            # what makes the chapter card land.
            a = max(int((moment - 1.5) * RATE), 0)
            b = min(int(moment * RATE), length)
            if b > a:
                bed[a:b] *= np.linspace(1.0, 2.1, b - a, dtype=np.float32)
            c = min(int((moment + 0.45) * RATE), length)
            bed[b:c] = 0.0
            d = min(c + int(1.2 * RATE), length)
            if d > c:
                bed[c:d] *= np.linspace(0.0, 1.0, d - c, dtype=np.float32)
        edge = min(int(1.5 * RATE), length // 2)
        bed[:edge] *= np.linspace(0, 1, edge, dtype=np.float32)
        bed[-edge:] *= np.linspace(1, 0, edge, dtype=np.float32)
        out += bed * BED_GAIN
    last: dict[str, float] = {}
    count: dict[str, int] = {}
    rng = np.random.default_rng(seed)
    for event in sorted(events, key=lambda e: float(e.get("t") or 0.0)):
        name = str(event.get("sfx") or "")
        if name not in SFX_GAIN:
            continue
        at = float(event.get("t") or 0.0)
        # The same loud effect twice within a breath is noise, not design.
        if name not in _RAPID and at - last.get(name, -99.0) < 1.5:
            continue
        last[name] = at
        count[name] = count.get(name, 0) + 1
        take = (seed + count[name]) % 5
        level = SFX_GAIN[name] * float(0.8 + 0.4 * rng.random())
        _place(out, effect_variant(name, take), at, level)
    return np.clip(out, -0.98, 0.98)


def write_wav(samples: np.ndarray, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(pcm.tobytes())
    return path


def stem_key(recipe: dict[str, Any]) -> str:
    packed = json.dumps(recipe, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(packed.encode()).hexdigest()[:24]


def ensure_stem(recipe: dict[str, Any], root: str | Path) -> Path:
    """Render the stem for a recipe once and reuse the file afterwards."""
    path = Path(root) / "builtin" / f"sound-design-{stem_key(recipe)}.wav"
    if not path.is_file():
        write_wav(render_stem(**recipe), path)
    return path
