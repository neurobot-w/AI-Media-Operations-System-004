"""Narration for a production: the approved sentences, spoken and laid end to end.

Sentences are synthesised whole (never cut mid-sentence by a section boundary) and
placed on one continuous timeline. A section is a window on that timeline, so a
sentence that crosses a boundary simply continues: the samples on both sides of the
cut come from the same take and join exactly.
"""

from __future__ import annotations

import io
import logging
import math
import os
import re
import threading
import wave
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

RATE = 48000
SENTENCE_GAP = 0.32
CHAPTER_GAP = 0.85
LEAD_IN = 0.4
# Around a clip heard with its own sound: the narrator stops, a beat of air, the clip.
BITE_GAP = 0.45
BITE_FADE = 0.12

Synth = Callable[[str, dict[str, Any]], Awaitable[bytes]]
_WHISPER: dict[str, Any] = {"model": None, "lock": threading.Lock(), "failed": False}


def read_wav(data: bytes | Path) -> tuple[np.ndarray, int]:
    """Mono float32 samples and the sample rate of a PCM WAV."""
    source = io.BytesIO(data) if isinstance(data, bytes) else str(data)
    with wave.open(source, "rb") as handle:
        rate, channels = handle.getframerate(), handle.getnchannels()
        width = handle.getsampwidth()
        raw = handle.readframes(handle.getnframes())
    if width != 2:
        raise ValueError("Narration audio must be 16-bit PCM.")
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return samples, rate


def write_wav(samples: np.ndarray, path: Path, rate: int = RATE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = samples
    channels = 1 if data.ndim == 1 else data.shape[1]
    pcm = (np.clip(data, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())
    return path


def resample(samples: np.ndarray, rate: int, target: int = RATE) -> np.ndarray:
    if rate == target or not len(samples):
        return samples.astype(np.float32)
    import scipy.signal

    g = math.gcd(rate, target)
    return scipy.signal.resample_poly(samples, target // g, rate // g).astype(np.float32)


def trim_silence(samples: np.ndarray, rate: int = RATE) -> np.ndarray:
    """Drop dead air at both ends of a take, keeping a short natural tail."""
    if not len(samples):
        return samples
    loud = np.flatnonzero(np.abs(samples) > 0.004)
    if not len(loud):
        return samples[: int(rate * 0.2)]
    a = max(int(loud[0]) - int(rate * 0.02), 0)
    b = min(int(loud[-1]) + int(rate * 0.12), len(samples))
    out = samples[a:b].copy()
    fade = min(int(rate * 0.008), len(out) // 2)
    if fade:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        out[:fade] *= ramp
        out[-fade:] *= ramp[::-1]
    return out


def compress(
    samples: np.ndarray, rate: int = RATE, threshold_db: float = -22.0, ratio: float = 3.0
) -> np.ndarray:
    """Even out a spoken take: loud syllables come down, quiet ones stay.

    The review film's narration had a 20 dB gap between its average and its peaks, so
    the final limiter could not lift the film to the loudness target without crushing
    it. A 3:1 compressor on the voice alone (10 ms look-ahead, 80 ms release) narrows
    that gap before the mix; music and effects are untouched.
    """
    if len(samples) < rate // 10:
        return samples
    level_now = np.abs(samples).astype(np.float32)
    window = max(rate // 100, 1)
    pad = (-len(level_now)) % window
    blocks = np.pad(level_now, (0, pad)).reshape(-1, window).max(axis=1)
    release = np.exp(-window / (0.08 * rate))
    envelope = np.empty_like(blocks)
    held = 0.0
    for i, value in enumerate(blocks):
        held = value if value > held else held * release + value * (1 - release)
        envelope[i] = held
    # Look one window ahead so the gain is already down when a loud syllable starts.
    envelope = np.maximum(envelope, np.append(envelope[1:], envelope[-1]))
    envelope = np.maximum(envelope, np.insert(envelope[:-1], 0, envelope[0]))
    threshold = 10 ** (threshold_db / 20)
    over = np.maximum(envelope / threshold, 1.0)
    gain = over ** (1.0 / ratio - 1.0)
    smooth = np.interp(
        np.arange(len(samples)), np.arange(len(gain)) * window + window / 2, gain
    ).astype(np.float32)
    return (samples * smooth).astype(np.float32)


def crest_db(samples: np.ndarray) -> float | None:
    """Peak over average level of the voiced parts, in dB."""
    voiced = samples[np.abs(samples) > 0.01]
    if len(voiced) < 100:
        return None
    rms = float(np.sqrt(np.mean(voiced**2)))
    return round(20 * float(np.log10(max(float(np.abs(samples).max()), 1e-6) / max(rms, 1e-6))), 1)


def level(samples: np.ndarray, target_db: float = -19.0) -> np.ndarray:
    """Bring a take to the same speaking level as every other take (RMS of voiced parts).

    The take is compressed first, so the target level is reached without its peaks
    hitting the ceiling.
    """
    samples = compress(samples)
    voiced = samples[np.abs(samples) > 0.01]
    if len(voiced) < 100:
        return samples
    rms = float(np.sqrt(np.mean(voiced**2)))
    gain = min(
        10 ** (target_db / 20) / max(rms, 1e-6), 0.85 / max(float(np.abs(samples).max()), 1e-6)
    )
    return (samples * gain).astype(np.float32)


def _script_words(text: str) -> list[str]:
    return re.findall(r"[^\s]+", text)


def proportional_words(text: str, start: float, end: float) -> list[dict[str, Any]]:
    """Word times shared out by length. Marked ``estimated``; not a measurement."""
    words = _script_words(text)
    weights = [len(re.sub(r"\W", "", w)) + 1.5 for w in words]
    total = sum(weights) or 1.0
    out, at = [], start
    for word, weight in zip(words, weights, strict=True):
        span = (end - start) * weight / total
        out.append({"word": word, "start": round(at, 3), "end": round(at + span, 3)})
        at += span
    return out


def aligned_words(text: str, samples: np.ndarray, start: float) -> tuple[list[dict[str, Any]], str]:
    """Word times from speech recognition of the take, mapped onto the script's words.

    The script stays the text of record: recognition only supplies the timing.
    Returns the words and how they were timed (``speech_recognition`` or ``estimated``).
    """
    end = start + len(samples) / RATE
    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return proportional_words(text, start, end), "estimated"
    if _WHISPER["failed"]:
        return proportional_words(text, start, end), "estimated"
    try:
        with _WHISPER["lock"]:
            if _WHISPER["model"] is None:
                _WHISPER["model"] = WhisperModel(
                    "base.en",
                    device="cpu",
                    compute_type="int8",
                    download_root=os.environ.get("WHISPER_MODEL_DIR") or None,
                )
            audio16 = resample(samples, RATE, 16000)
            segments, _ = _WHISPER["model"].transcribe(audio16, word_timestamps=True)
            heard = [w for seg in segments for w in (seg.words or [])]
    except Exception as exc:  # noqa: BLE001 - timing falls back, narration is unaffected
        _WHISPER["failed"] = True
        logger.warning("section_word_alignment_unavailable: %s", type(exc).__name__)
        return proportional_words(text, start, end), "estimated"
    words = _script_words(text)
    if not heard or not words:
        return proportional_words(text, start, end), "estimated"
    if len(heard) == len(words):
        return (
            [
                {"word": w, "start": round(start + h.start, 3), "end": round(start + h.end, 3)}
                for w, h in zip(words, heard, strict=True)
            ],
            "speech_recognition",
        )
    # Different word counts (numbers, names): place script words along the heard timeline.
    times = [(h.start, h.end) for h in heard]
    last = len(times) - 1
    out = []
    for i, word in enumerate(words):
        a = times[min(int(i * len(times) / len(words)), last)][0]
        nxt = min(int((i + 1) * len(times) / len(words)), last)
        b = times[nxt][1] if i + 1 >= len(words) else times[nxt][0]
        out.append(
            {"word": word, "start": round(start + a, 3), "end": round(start + max(b, a + 0.05), 3)}
        )
    return out, "speech_recognition_interpolated"


class NarrationTrack:
    """The production's spoken timeline on disk: one WAV per sentence plus its times."""

    def __init__(self, folder: Path, synth: Synth, *, align: bool = True) -> None:
        self.folder = folder
        self.synth = synth
        self.align = align

    def path(self, index: int) -> Path:
        return self.folder / f"sentence-{index:04d}.wav"

    async def extend(
        self,
        script: list[dict[str, Any]],
        timeline: list[dict[str, Any]],
        voice: dict[str, Any],
        *,
        until: float,
        progress: Callable[[float], None] | None = None,
        bites: dict[int, dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Speak sentences in order until the timeline reaches ``until`` seconds.

        ``bites`` maps a sentence to a real clip that is heard with its own sound right
        after it (``{"material", "seconds", "audio", "video", ...}``). The narration
        waits for the clip: the next sentence starts once it has finished."""
        import asyncio

        bites = bites or {}

        def after(entry: dict[str, Any]) -> float:
            """Where the timeline stands once this sentence, and its clip, are over."""
            bite = bites.get(int(entry["index"]))
            if bite and not entry.get("bite"):
                begin = round(float(entry["end"]) + BITE_GAP, 3)
                entry["bite"] = {
                    **bite, "start": begin, "end": round(begin + float(bite["seconds"]), 3)
                }
            if entry.get("bite"):
                return float(entry["bite"]["end"]) + BITE_GAP - SENTENCE_GAP
            return float(entry["end"])

        timeline = [dict(entry) for entry in timeline]
        cursor = after(timeline[-1]) if timeline else 0.0
        first = len(timeline)
        while len(timeline) < len(script) and cursor < until + 0.01:
            sentence = script[len(timeline)]
            previous = script[len(timeline) - 1] if timeline else None
            gap = (
                LEAD_IN
                if previous is None
                else CHAPTER_GAP
                if previous.get("chapter_index") != sentence.get("chapter_index")
                else SENTENCE_GAP
            )
            target = self.path(sentence["index"])
            if target.is_file():
                samples, rate = read_wav(target)
            else:
                data = await self.synth(sentence["text"], voice)
                samples, rate = read_wav(data)
                samples = level(trim_silence(resample(samples, rate)))
                rate = RATE
                write_wav(samples, target)
            start = round(cursor + gap, 3)
            end = round(start + len(samples) / RATE, 3)
            if self.align:
                words, timing = await asyncio.to_thread(
                    aligned_words, sentence["text"], samples, start
                )
            else:
                words, timing = proportional_words(sentence["text"], start, end), "estimated"
            timeline.append(
                {
                    "index": sentence["index"],
                    "text": sentence["text"],
                    "start": start,
                    "end": end,
                    "key": target.name,
                    "words": words,
                    "word_timing": timing,
                }
            )
            cursor = after(timeline[-1])
            if progress is not None:
                done = len(timeline) - first
                progress(min(cursor / max(until, 0.001), 1.0) if done else 0.0)
        return timeline

    def stem(self, timeline: list[dict[str, Any]], start: float, end: float) -> np.ndarray:
        """The narration between ``start`` and ``end`` seconds, sample exact."""
        length = int(round((end - start) * RATE))
        out = np.zeros(length, dtype=np.float32)
        for entry in timeline:
            if entry["end"] <= start or entry["start"] >= end:
                continue
            samples, _ = read_wav(self.path(entry["index"]))
            offset = int(round((entry["start"] - start) * RATE))
            a, b = max(offset, 0), min(offset + len(samples), length)
            if b > a:
                out[a:b] += samples[a - offset : b - offset]
        return out


    def bite_stem(self, timeline: list[dict[str, Any]], start: float, end: float) -> np.ndarray:
        """The real clips' own sound between ``start`` and ``end``, at the narrator's
        level and faded at both ends so it arrives and leaves without a click."""
        length = int(round((end - start) * RATE))
        out = np.zeros(length, dtype=np.float32)
        for entry in timeline:
            bite = entry.get("bite")
            if not bite or bite["end"] <= start or bite["start"] >= end:
                continue
            path = Path(str(bite.get("audio") or ""))
            if not path.is_file():
                continue
            samples, rate = read_wav(path)
            samples = level(resample(samples, rate))
            samples = samples[: int(round((bite["end"] - bite["start"]) * RATE))].copy()
            fade = min(int(BITE_FADE * RATE), len(samples) // 2)
            if fade:
                ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
                samples[:fade] *= ramp
                samples[-fade:] *= ramp[::-1]
            offset = int(round((bite["start"] - start) * RATE))
            a, b = max(offset, 0), min(offset + len(samples), length)
            if b > a:
                out[a:b] += samples[a - offset : b - offset]
        return out


def spans(timeline: list[dict[str, Any]]) -> list[tuple[float, float]]:
    """Every stretch in which someone is heard: the narrator, or a clip's own sound."""
    out: list[tuple[float, float]] = []
    for entry in timeline:
        out.append((float(entry["start"]), float(entry["end"])))
        if entry.get("bite"):
            out.append((float(entry["bite"]["start"]), float(entry["bite"]["end"])))
    return out


def retime_for_bites(
    timeline: list[dict[str, Any]],
    bites: dict[int, dict[str, Any]],
    *,
    movable_from: float | None,
) -> list[dict[str, Any]]:
    """Forget the timings that a newly added (or withdrawn) clip has to move.

    A clip heard with its own sound pushes every later sentence back. That is only
    allowed where nothing is approved yet: for sentences ending at or after
    ``movable_from`` seconds (the start of the section being made, when no later section
    exists). ``None`` means nothing may move, and the timeline is returned as it is; the
    clip is then shown as a silent picture under its sentence, as before."""
    if movable_from is None:
        return timeline
    for number, entry in enumerate(timeline):
        want, have = bites.get(int(entry["index"])), entry.get("bite")
        if want is None and have is None:
            continue
        same = bool(
            want and have and have.get("material") == want.get("material")
            and abs((have["end"] - have["start"]) - float(want["seconds"])) < 0.02
        )  # fmt: skip
        if same or float(entry["end"]) < movable_from:
            continue
        kept = [dict(e) for e in timeline[: number + 1]]
        kept[-1].pop("bite", None)
        return kept
    return timeline


def total_seconds(timeline: list[dict[str, Any]], script: list[dict[str, Any]]) -> float | None:
    """The documentary's length once every sentence has been spoken, else ``None``."""
    if timeline and len(timeline) >= len(script):
        last = timeline[-1]
        ends = float((last.get("bite") or {}).get("end") or last["end"])
        return round(max(ends, float(last["end"])) + 1.2, 3)
    return None
