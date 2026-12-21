"""Sound for one section: music, effects, ambience and the mix, as separate stems.

Music is planned once for the whole documentary (cues with a purpose, including
stretches of deliberate silence) and rendered on the documentary's own clock, so a
cue that runs across a section boundary is the same waveform on both sides of it.
Effects are placed on visual events and their tails carry into the next section.

The music here is the application's built-in synthesised bed. It is not composed
score; a licensed music library can replace ``bed`` without changing the plan.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from app.audio import sfx
from app.sections.narration import RATE, resample
from app.visual import origins

CROSSFADE = 2.4
PAD = 0.6
PURPOSE = {
    "none": "Silence under the voice: the line carries itself",
    "solemn": "Weight and restraint for loss",
    "tension": "Unease under a turn in the story",
    "pulse": "Momentum under facts and process",
    "reveal": "Lift for a discovery or consequence",
    "warm": "Relief or human warmth",
    "ambient": "Neutral air that keeps the film moving",
}
AMBIENCE = {
    "footage": ("room", 120.0, 900.0, 0.010),
    "still": ("room", 120.0, 900.0, 0.008),
    "photo": ("room", 120.0, 900.0, 0.008),
    "parallax": ("room", 120.0, 900.0, 0.008),
    "map": ("air", 300.0, 3000.0, 0.006),
    "globe": ("air", 300.0, 3000.0, 0.007),
    "terrain": ("air", 300.0, 3000.0, 0.007),
}


MUSIC_STATES = ("opening", "build", "tension", "turn", "release", "close", "silence")


def music_state(mood: str, first: int, last: int, total: int) -> str:
    """Where a cue sits in the film's arc: what the music is doing, not just its colour."""
    if mood == "none":
        return "silence"
    if first == 0:
        return "opening"
    if total and last >= total - 1:
        return "close"
    return {"tension": "tension", "pulse": "build", "reveal": "turn", "solemn": "release",
            "warm": "release"}.get(mood, "build")  # fmt: skip


def plan_music(
    script: list[dict[str, Any]], *, palette: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """Music cues for the whole script, by sentence, before any audio exists.

    ``palette`` is the genre's music (``hook``, ``body``, ``turn``, ``close`` moods):
    sentences with no strong mood of their own take the genre's bed instead of the
    same neutral air, the hook is never silent, and silence is kept for at most about a
    quarter of the film so it stays a choice rather than the default.
    """
    palette = {k: v for k, v in (palette or {}).items() if v in sfx.MOODS}
    moods: list[str] = []
    last_chapter = script[-1].get("chapter_index") if script else None
    multi_chapter = bool(script) and script[0].get("chapter_index") != last_chapter
    for number, sentence in enumerate(script):
        opens = number == 0 or script[number - 1].get("chapter_index") != sentence.get(
            "chapter_index"
        )
        mood = origins.music_mood(sentence["text"], opens_chapter=opens)
        if palette:
            closing = number >= len(script) * 0.85 or (
                multi_chapter and sentence.get("chapter_index") == last_chapter
            )
            if number < 3 and mood in {"ambient", "reveal", "none"}:
                mood = palette.get("hook", mood)
            elif closing and mood in {"ambient", "reveal"}:
                mood = palette.get("close", mood)
            elif mood == "ambient":
                mood = palette.get("body", mood)
            elif mood == "reveal":
                mood = palette.get("turn", mood)
        moods.append(mood)
    if palette:
        allowed = max(1, len(moods) // 4)
        for number, mood in enumerate(moods):
            if mood == "none":
                if allowed > 0:
                    allowed -= 1
                else:
                    moods[number] = palette.get("body", "ambient")
    runs: list[list[Any]] = []
    for number, mood in enumerate(moods):
        chapter = script[number].get("chapter_index")
        if runs and runs[-1][0] == mood and runs[-1][3] == chapter:
            runs[-1][2] = number
        else:
            runs.append([mood, number, number, chapter])
    # A one- or two-sentence change of mood is noise; fold it into the cue before it.
    merged: list[list[Any]] = []
    for run in runs:
        short = run[2] - run[1] + 1 < 3
        if merged and short and run[0] != "none" or merged and merged[-1][0] == run[0]:
            merged[-1][2] = run[2]
        else:
            merged.append(run)
    cues = []
    for number, (mood, first, last, _chapter) in enumerate(merged):
        cues.append(
            {
                "cue_id": f"M{number + 1:02d}",
                "mood": mood,
                "state": music_state(mood, first, last, len(script)),
                "purpose": PURPOSE.get(mood, PURPOSE["ambient"]),
                "first_sentence": first,
                "last_sentence": last,
                "variant": number,
                "source": "built-in synthesised bed" if mood != "none" else "silence",
            }
        )
    return cues


def cue_spans(plan: list[dict[str, Any]], timeline: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cues on the documentary clock, for as far as the narration has been timed."""
    starts = {entry["index"]: entry["start"] for entry in timeline}
    spans: list[dict[str, Any]] = []
    for cue in plan:
        if cue["first_sentence"] not in starts:
            break
        start = 0.0 if not spans else max(starts[cue["first_sentence"]] - 0.5, 0.0)
        if spans:
            spans[-1]["end"] = start
        spans.append({**cue, "start": round(start, 3), "end": float("inf")})
    return spans


def _bed(
    mood: str,
    variant: int,
    first_sample: int,
    count: int,
    library: dict[str, np.ndarray] | None = None,
) -> np.ndarray:
    track = (library or {}).get(mood)
    if track is not None and len(track) > sfx.RATE * 10:
        # A licensed track for this mood: the same one wherever the mood returns.
        index = (first_sample + np.arange(count)) % len(track)
        return track[index]
    loop = sfx._bed_loop(mood if mood in sfx.MOODS else "ambient", variant % len(sfx._ROOTS))
    index = (first_sample + np.arange(count)) % len(loop)
    return loop[index]


# Half-width, in seconds, of the near-silence the music takes before a new cue.
BREATH = 0.7


def music_stem(
    spans: list[dict[str, Any]],
    speech: list[tuple[float, float]],
    start: float,
    end: float,
    *,
    directives: dict[str, Any] | None = None,
    film_end: float | None = None,
    library: dict[str, np.ndarray] | None = None,
    sources: dict[str, str] | None = None,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """The music between ``start`` and ``end`` on the documentary clock, and its cue sheet.

    ``library`` holds a licensed track per mood (``app.audio.music_library``) and
    ``sources`` its credit; a mood without one plays the built-in bed.
    """
    directives = directives or {}
    library, sources = library or {}, sources or {}
    rate = sfx.RATE
    a = max(start - PAD, 0.0)
    first = int(round(a * rate))
    count = int(round((end + PAD) * rate)) - first
    t = (first + np.arange(count)) / rate
    out = np.zeros(count, dtype=np.float32)
    sheet: list[dict[str, Any]] = []
    override = directives.get("music")
    for span in spans:
        if span["end"] <= a - CROSSFADE or span["start"] >= end + PAD + CROSSFADE:
            continue
        mood = span["mood"]
        if span["start"] < end and span["end"] > start:
            sheet.append(
                {
                    "cue_id": span["cue_id"],
                    "mood": mood,
                    "purpose": span["purpose"],
                    "enters_at": round(max(span["start"] - start, 0.0), 3),
                    "leaves_at": round(min(span["end"], end) - start, 3),
                    "continues_from_previous_section": span["start"] < start,
                    "continues_into_next_section": span["end"] > end,
                    "position_in_cue_at_section_end": round(end - span["start"], 3),
                    "crossfade_seconds": CROSSFADE,
                    "source": sources.get(mood) or span["source"],
                }
            )
        if mood == "none":
            continue
        fade_in = np.clip((t - (span["start"] - CROSSFADE / 2)) / CROSSFADE, 0.0, 1.0)
        if span["start"] <= 0.0:
            fade_in = np.clip(t / 1.5, 0.0, 1.0)
        fade_out = (
            np.ones(count)
            if span["end"] == float("inf")
            else np.clip((span["end"] + CROSSFADE / 2 - t) / CROSSFADE, 0.0, 1.0)
        )
        gain = np.sqrt(fade_in * fade_out).astype(np.float32)
        if gain.max() > 0:
            out += _bed(mood, int(span["variant"]), first, count, library) * gain
    # Duck under the voice, breathe in the pauses.
    duck = np.ones(count, dtype=np.float32)
    for s, e in speech:
        i, j = int((s - 0.05 - a) * rate), int((e + 0.25 - a) * rate)
        duck[max(i, 0) : max(min(j, count), 0)] = sfx.BED_DUCKED
    size = int(0.35 * rate)
    duck = np.convolve(duck, np.ones(size, dtype=np.float32) / size, mode="same")
    # A breath before each turn: the music falls almost silent for a moment before the
    # next cue enters, so the change lands as a decision rather than a crossfade.
    for span in spans[1:]:
        turn = float(span["start"])
        if a - 2.0 < turn < end + PAD + 2.0:
            depth = np.clip(1.0 - np.abs(t - (turn - 0.25)) / BREATH, 0.0, 1.0)
            duck *= (1.0 - 0.88 * np.sqrt(depth)).astype(np.float32)
    out *= duck * sfx.BED_GAIN * 10 ** (float(directives.get("music_gain_db", 0.0)) / 20)
    if film_end is not None:
        out *= np.clip((film_end - t) / 2.5, 0.0, 1.0).astype(np.float32)
    if override is not None:
        # A reviewer's choice for this section only: fade the planned music out at the
        # section's edges and, for a mood, bring that bed in between them.
        inside = np.clip((t - start) / 1.2, 0.0, 1.0) * np.clip((end - t) / 1.2, 0.0, 1.0)
        out *= (1.0 - inside).astype(np.float32)
        if override != "none":
            bed = _bed(str(override), 7, first, count, library) * inside.astype(np.float32)
            out += bed * duck * sfx.BED_GAIN
        sheet = [
            {
                "cue_id": "REV",
                "mood": override,
                "purpose": "Chosen by the reviewer for this section",
                "enters_at": 0.0,
                "leaves_at": round(end - start, 3),
                "continues_from_previous_section": False,
                "continues_into_next_section": False,
                "crossfade_seconds": 1.2,
                "source": "silence" if override == "none"
                else sources.get(str(override)) or "built-in synthesised bed",
            }
        ]
    high = resample(out, rate, RATE)
    skip = int(round((start - a) * RATE))
    length = int(round((end - start) * RATE))
    return high[skip : skip + length].astype(np.float32), sheet


def select_events(
    events: list[dict[str, Any]], shots: list[dict[str, Any]], directives: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The effects that earn their place, and the ones left out with the reason."""
    mode = directives.get("sfx")
    placed: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    starts = [s["start_seconds"] for s in shots]

    def shot_of(t: float) -> int:
        return max((i for i, s in enumerate(starts) if s <= t + 0.01), default=0)

    last_sweep_shot, last_sweep_at = -5, -99.0
    sweeps = 0
    # A travelling camera earns a sweep on most of its flights; cuts between unrelated
    # shots still get two at most.
    flights = sum(1 for e in events if e.get("flight"))
    limit = max(2, min(flights, len(shots) // 2 + 1))
    for event in sorted(events, key=lambda e: float(e["t"])):
        name, t = str(event["sfx"]), float(event["t"])
        shot = shot_of(t)
        row = {
            "t": round(t, 3),
            "sfx": name,
            "shot_id": shots[shot]["shot_id"] if shots else "",
            "visual_event": f"{shots[shot]['kind']} · {shots[shot]['transition_in']}"
            if shots
            else "",
        }
        reason = ""
        if mode == "none":
            reason = "Sound effects removed for this section by the reviewer."
        elif name in {"whoosh", "swell"}:
            if mode == "fewer":
                reason = "Reviewer asked for fewer effects: transition sweeps removed."
            elif shot - last_sweep_shot < 2 and not (
                event.get("flight") and t - last_sweep_at >= 3.5
            ):
                reason = "A sweep on consecutive cuts reads as a habit, not a choice."
            elif sweeps >= limit:
                reason = f"{limit} transition sweeps per section is the limit."
            else:
                last_sweep_shot, last_sweep_at, sweeps = shot, t, sweeps + 1
        if reason:
            dropped.append({**row, "reason": reason})
        else:
            placed.append(row)
    return placed, dropped


def sfx_stem(
    placed: list[dict[str, Any]], duration: float, seed: int, tail_in: np.ndarray | None
) -> tuple[np.ndarray, np.ndarray]:
    """The effects stem for the section and the tail that rings into the next one."""
    full = sfx.render_stem(
        duration=duration + 2.0,
        events=[{"t": e["t"], "sfx": e["sfx"]} for e in placed],
        with_bed=False,
        seed=seed,
    )
    high = resample(full, sfx.RATE, RATE)
    length = int(round(duration * RATE))
    stem = np.zeros(length, dtype=np.float32)
    stem[: min(length, len(high))] = high[:length]
    tail = high[length : length + 2 * RATE].astype(np.float32)
    if tail_in is not None and len(tail_in):
        size = min(len(tail_in), length)
        stem[:size] += tail_in[:size]
    return stem, tail


def ambience_stem(
    shots: list[dict[str, Any]], duration: float, seed: int
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Very low room tone or air under pictures and maps; nothing under typography."""
    rate = sfx.RATE
    count = int(round(duration * rate))
    out = np.zeros(count, dtype=np.float32)
    sheet: list[dict[str, Any]] = []
    for shot in shots:
        choice = AMBIENCE.get(shot["kind"])
        if choice is None:
            continue
        name, low, high, gain = choice
        a, b = int(shot["start_seconds"] * rate), min(int(shot["end_seconds"] * rate), count)
        if b - a < rate // 2:
            continue
        seconds = (b - a) / rate
        tone = sfx._band(sfx._noise(seconds, seed + shot["number"]), low, high)[: b - a]
        ramp = min(int(0.4 * rate), (b - a) // 2)
        envelope = np.ones(len(tone), dtype=np.float32)
        envelope[:ramp] = np.linspace(0, 1, ramp)
        envelope[-ramp:] = np.linspace(1, 0, ramp)
        peak = float(np.abs(tone).max()) or 1.0
        out[a : a + len(tone)] += tone / peak * gain * envelope
        sheet.append(
            {
                "shot_id": shot["shot_id"],
                "ambience": name,
                "from": shot["start_seconds"],
                "to": shot["end_seconds"],
                "level": gain,
            }
        )
    high_rate = resample(out, rate, RATE)
    length = int(round(duration * RATE))
    stem = np.zeros(length, dtype=np.float32)
    stem[: min(length, len(high_rate))] = high_rate[:length]
    return stem, sheet


def soft_limit(samples: np.ndarray, knee: float = 0.7, ceiling: float = 0.89) -> np.ndarray:
    """Sample-wise limiter: the same input always gives the same output, so two
    sections limited separately still join without a level step."""
    magnitude = np.abs(samples)
    over = magnitude > knee
    out = samples.copy()
    room = ceiling - knee
    out[over] = np.sign(samples[over]) * (knee + room * np.tanh((magnitude[over] - knee) / room))
    return out.astype(np.float32)


def mix(stems: dict[str, np.ndarray]) -> np.ndarray:
    length = max(len(s) for s in stems.values())
    total = np.zeros(length, dtype=np.float32)
    for stem in stems.values():
        total[: len(stem)] += stem
    return soft_limit(total)


def levels(stems: dict[str, np.ndarray], speech: list[tuple[float, float]]) -> dict[str, Any]:
    """Measured levels of each stem (dBFS) and the music level under the voice."""

    def db(x: np.ndarray) -> float | None:
        if not len(x) or not float(np.abs(x).max()):
            return None
        return round(20 * float(np.log10(max(float(np.sqrt(np.mean(x**2))), 1e-7))), 1)

    def peak(x: np.ndarray) -> float | None:
        if not len(x) or not float(np.abs(x).max()):
            return None
        return round(20 * float(np.log10(float(np.abs(x).max()))), 1)

    mask = np.zeros(len(stems["narration"]), dtype=bool)
    for s, e in speech:
        mask[max(int(s * RATE), 0) : max(int(e * RATE), 0)] = True
    out: dict[str, Any] = {
        name: {"rms_dbfs": db(stem), "peak_dbfs": peak(stem)} for name, stem in stems.items()
    }
    voice = db(stems["narration"][mask]) if mask.any() else None
    under = db(stems["music"][mask[: len(stems["music"])]]) if mask.any() else None
    out["voice_rms_dbfs_while_speaking"] = voice
    out["music_rms_dbfs_under_voice"] = under
    out["voice_over_music_db"] = (
        round(voice - under, 1) if voice is not None and under is not None else None
    )
    out["speech_share"] = round(float(mask.mean()), 3) if len(mask) else 0.0
    return out


def write_stems(folder: Path, stems: dict[str, np.ndarray], mixed: np.ndarray) -> dict[str, str]:
    from app.sections.narration import write_wav

    out = {}
    for name, stem in {**stems, "mix": mixed}.items():
        out[name] = write_wav(stem, folder / f"{name}.wav").name
    return out
