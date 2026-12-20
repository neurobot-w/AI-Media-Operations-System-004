"""Licensed music for the film's cues, from Openverse (CC0 and CC BY only).

Openverse indexes Jamendo and Freesound recordings with their licences. Only CC0 and
CC BY are asked for, so every track may be used commercially; CC BY tracks are credited
in the film's description. One track is chosen per music mood and kept with the
production, so every section of a film plays the same track for the same mood.
When the library cannot be reached the built-in synthesised bed is used instead, and
the cue sheet says so.
"""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from app.audio import sfx

logger = logging.getLogger(__name__)

API = "https://api.openverse.org/v1/audio/"
LICENCES = "cc0,by"
MIN_SECONDS = 60.0
MAX_BYTES = 30 * 1024 * 1024
# What each mood of the plan asks the library for (documentary underscore, no vocals).
MOOD_QUERIES = {
    "ambient": ["ambient documentary", "ambient cinematic background"],
    "tension": ["suspense documentary", "dark tension cinematic"],
    "pulse": ["dark cinematic pulse", "thriller documentary"],
    "reveal": ["cinematic documentary build up", "epic cinematic"],
    "warm": ["warm piano documentary", "hopeful cinematic"],
    "solemn": ["sad piano cinematic", "melancholic ambient"],
}
# Titles that name a sound effect, a loop kit or a song with a singer, not an underscore.
_NOT_MUSIC = ("hit", "whoosh", "impact", "sfx", "transition", "riser", "swoosh", "boom",
              "vocal", "voice", "song", "rap", "remix", "dance", "loop kit")  # fmt: skip
LICENCE_NAMES = {"cc0": "CC0 1.0", "by": "CC BY 4.0"}


def credit(track: dict[str, Any]) -> str:
    """One credit line: title, creator, licence and where it came from."""
    title = str(track.get("title") or "Untitled").strip()
    creator = str(track.get("creator") or "").strip()
    licence = str(track.get("licence") or "")
    where = str(track.get("source_url") or "")
    by = f" by {creator}" if creator else ""
    return f'Music: "{title}"{by} ({licence}) {where}'.strip()


def choose(results: list[dict[str, Any]], taken: set[str]) -> dict[str, Any] | None:
    """The first result that is a long underscore under an open licence, not used yet."""
    for row in results:
        title = str(row.get("title") or "").lower()
        seconds = float(row.get("duration") or 0) / 1000.0
        if str(row.get("license") or "") not in LICENCE_NAMES or seconds < MIN_SECONDS:
            continue
        if any(word in title for word in _NOT_MUSIC) or not row.get("url"):
            continue
        if str(row.get("id")) in taken:
            continue
        return {
            "id": str(row.get("id")),
            "title": str(row.get("title") or "").strip(),
            "creator": str(row.get("creator") or "").strip(),
            "licence": LICENCE_NAMES[str(row["license"])],
            "licence_url": str(row.get("license_url") or ""),
            "source_url": str(row.get("foreign_landing_url") or row.get("url")),
            "provider": str(row.get("source") or row.get("provider") or "openverse"),
            "file_url": str(row["url"]),
            "seconds": round(seconds, 1),
        }
    return None


def _decode(data: bytes, ffmpeg: str = "ffmpeg") -> np.ndarray:
    done = subprocess.run(  # noqa: S603 - fixed argument list, no shell
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-ac", "1",
         "-ar", str(sfx.RATE), "-f", "f32le", "pipe:1"],
        input=data, capture_output=True, timeout=180, check=True,
    )  # fmt: skip
    return np.frombuffer(done.stdout, dtype=np.float32).copy()


def seamless(samples: np.ndarray, fade_seconds: float = 2.0) -> np.ndarray:
    """A loop of the track whose end runs into its start without a jump: the last
    ``fade_seconds`` are crossfaded over the first ones."""
    fade = int(fade_seconds * sfx.RATE)
    if len(samples) < fade * 4:
        return samples
    head, body, tail = samples[:fade], samples[fade:-fade], samples[-fade:]
    ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
    joined = tail * (1 - ramp) + head * ramp
    return np.concatenate([joined, body]).astype(np.float32)


def level_to_bed(samples: np.ndarray) -> np.ndarray:
    """Scale a track to the loudness of the built-in bed, so the mix keeps its balance."""
    reference = sfx._bed_loop("ambient", 0)
    want = float(np.sqrt(np.mean(reference**2)))
    have = float(np.sqrt(np.mean(samples**2))) or 1.0
    return (samples * (want / have)).astype(np.float32)


def ensure(moods: list[str], folder: Path, *, timeout: float = 20.0) -> dict[str, dict[str, Any]]:
    """A track for each mood, downloaded once per production into ``folder`` (blocking).

    Returns mood -> track metadata with a ``path`` to a mono float32 file at the effects
    rate. Moods with no usable result are left out (the synthesised bed plays).
    """
    folder.mkdir(parents=True, exist_ok=True)
    out: dict[str, dict[str, Any]] = {}
    taken: set[str] = set()
    for mood in dict.fromkeys(m for m in moods if m in MOOD_QUERIES):
        meta_path = folder / f"{mood}.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text())
            if Path(meta.get("path") or "").is_file():
                out[mood] = meta
                taken.add(str(meta.get("id")))
                continue
        try:
            headers = {"User-Agent": "documentary-studio/1.0"}
            with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
                track = None
                for query in MOOD_QUERIES[mood]:
                    response = client.get(API, params={"q": query, "license": LICENCES,
                                                       "page_size": 20})  # fmt: skip
                    response.raise_for_status()
                    track = choose(list(response.json().get("results") or []), taken)
                    if track:
                        break
                if not track:
                    continue
                audio = client.get(track["file_url"])
                audio.raise_for_status()
                if len(audio.content) > MAX_BYTES:
                    continue
            samples = level_to_bed(seamless(_decode(audio.content)))
        except (httpx.HTTPError, subprocess.SubprocessError, ValueError, OSError) as exc:
            logger.warning("music_library_unavailable", extra={"mood": mood, "error": str(exc)})
            continue
        path = folder / f"{mood}.f32"
        path.write_bytes(samples.tobytes())
        track["path"] = str(path)
        meta_path.write_text(json.dumps(track, indent=2))
        out[mood] = track
        taken.add(track["id"])
    return out


def load(track: dict[str, Any]) -> np.ndarray | None:
    try:
        return np.fromfile(str(track["path"]), dtype=np.float32)
    except (OSError, KeyError, ValueError):
        return None


def credits(folder: Path) -> list[str]:
    """Credit lines for every track a production used (from its music folder)."""
    lines = []
    for meta_path in sorted(folder.glob("*.json")):
        try:
            lines.append(credit(json.loads(meta_path.read_text())))
        except (OSError, ValueError):
            continue
    return list(dict.fromkeys(lines))
