"""Render a short documentary with an approved style profile, end to end, on this machine.

    cd apps/api && ORIGINS_RENDER_HEIGHT=720 python scripts/render_reference_demo.py

Everything is free and local: narration from the built-in Pocket TTS voice, pictures
from Wikimedia Commons (public domain / CC only, provenance written next to the video),
scenes from the Origins renderer driven by the profile's look, a synthesised sound bed
with effects on the cues the renderer reports, captions chunked and placed by the
profile, a -14 LUFS master, and a style QC report against the profile. Nothing from the
reference video (footage, voice or music) is used.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import re
import subprocess
import sys
import time
import wave
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.audio import sfx  # noqa: E402
from app.audio.providers import PocketTTSProvider  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.reference import captions  # noqa: E402
from app.reference.qc import style_report  # noqa: E402
from app.visual import origins  # noqa: E402
from app.visual.browser_scenes import board as browser_board  # noqa: E402
from app.visual.browser_scenes import film as browser_film  # noqa: E402
from app.visual.browser_scenes import shots as browser_shots  # noqa: E402
from app.visual.connectors import WikimediaCommonsVisualConnector  # noqa: E402
from app.visual.free_sources import FREE_RIGHTS  # noqa: E402
from app.visual.look import Look  # noqa: E402

PROFILE = ROOT / "app" / "reference" / "data" / "originsdocus-reference.yaml"
TITLE = "Krakatoa"
VOICE = "george"
THEME = ""  # set in main from the script

# Original narration. Figures are the commonly cited ones (Royal Society report, 1888;
# Simkin & Fiske, 1983).
CHAPTERS: list[dict[str, Any]] = [
    {
        "title": "The Mountain",
        "query": "Krakatoa 1883 eruption lithograph",
        "text": (
            "In May 1883, a small volcanic island in the Sunda Strait began to stir. "
            "Krakatoa lay between Java and Sumatra, on one of the busiest shipping lanes in Asia. "
            "Passing ships reported columns of ash and the smell of sulphur. "
            "For three months the mountain rumbled, and life on the coast went on."
        ),
    },
    {
        "title": "The Sound",
        "query": "Krakatoa 1883 Royal Society report",
        "text": (
            "On the morning of 27 August 1883, four explosions tore the island apart. "
            "The last was heard on Rodrigues Island, almost 4,800 kilometres away. "
            "Barometers from London to Tokyo recorded the pressure wave as it circled the Earth. "
            "It may be the loudest sound in recorded history."
        ),
    },
    {
        "title": "The Wave",
        "query": "Krakatoa tsunami 1883 Anjer",
        "text": (
            "The collapse sent tsunamis over the coasts of Java and Sumatra. "
            "Waves more than 30 metres high destroyed 165 villages. "
            "More than 36,000 people died, most of them in the water. "
            "In Batavia, now Jakarta, the sky went dark at midday."
        ),
    },
    {
        "title": "The Sky",
        "query": "Anak Krakatau",
        "text": (
            "For months afterwards, sunsets around the world glowed red. "
            "In New York, fire crews were called out to a blaze that was only the sky. "
            "And in 1927, a new island rose from the drowned caldera. "
            "They named it Anak Krakatau, the child of Krakatoa."
        ),
    },
]


def run(*args: str) -> None:
    subprocess.run(args, check=True)  # noqa: S603


def wav_seconds(data: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(data)) as handle:
        rate = handle.getframerate()
        samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16)
    return samples.astype(np.float32) / 32768.0, rate


def write_wav(path: Path, samples: np.ndarray, rate: int) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())


def stamp(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def clean_title(title: str) -> str:
    """'File:Anak Krakatau-2.jpg' -> 'Anak Krakatau'."""
    bare = re.sub(r"^File:|\.\w+$", "", title)
    return re.sub(r"[-_ ]\(?\d{1,2}\)?$", "", bare).strip()


def integrated_lufs(path: Path) -> float | None:
    loud = subprocess.run(  # noqa: S603
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"],  # noqa: S607
        capture_output=True,
        text=True,
    ).stderr
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", loud)
    return float(found[-1]) if found else None


async def pictures(out: Path, query: str, count: int = 3) -> list[dict[str, Any]]:
    """Free pictures for one chapter, downloaded with their provenance."""
    commons = WikimediaCommonsVisualConnector(timeout_seconds=20)
    slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")[:40]
    found: list[dict[str, Any]] = []
    try:
        candidates = await commons.search(query, limit=8)
    except Exception as exc:  # noqa: BLE001 - the film still renders without pictures
        print(f"  commons search failed for {query!r}: {exc}")
        return []
    finally:
        await commons.close()
    async with httpx.AsyncClient(
        timeout=30, follow_redirects=True, headers={"User-Agent": "NeuroDocumentaryAI-demo/1.0"}
    ) as client:
        for item in candidates:
            if item.rights_status not in FREE_RIGHTS or not item.file_url:
                continue
            if "svg" in (item.media_type or "") or "tif" in (item.media_type or ""):
                continue
            try:
                response = await client.get(item.file_url)
                response.raise_for_status()
            except httpx.HTTPError:
                continue
            path = out / f"{slug}-{len(found) + 1}.jpg"
            path.write_bytes(response.content)
            found.append(
                {
                    "path": str(path),
                    "title": clean_title(item.title),
                    "source_url": item.source_url,
                    "license": item.license_name,
                    "rights_status": item.rights_status,
                    "attribution": item.attribution_text,
                }
            )
            if len(found) >= count:
                break
    return found


async def main() -> None:  # noqa: PLR0915
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / ".data" / "demo"))
    parser.add_argument("--no-pictures", action="store_true")
    parser.add_argument("--theme", default="auto", help="navy, paper, noir, auto or none")
    args = parser.parse_args()
    global THEME
    THEME = (
        browser_board.theme_for(" ".join([TITLE, *(c["text"] for c in CHAPTERS)]))
        if args.theme == "auto"
        else "" if args.theme == "none" else args.theme
    )
    out = Path(args.out)
    (out / "pictures").mkdir(parents=True, exist_ok=True)
    (out / "scenes").mkdir(exist_ok=True)
    started = time.time()

    profile = yaml.safe_load(PROFILE.read_text())
    look = Look.from_profile(profile)
    tts = PocketTTSProvider(Settings(environment="development"))
    if not tts.configured:
        raise SystemExit("Pocket TTS is not installed; pip install pocket-tts.")

    narration_parts: list[np.ndarray] = []
    rate = 24000
    cursor = 0.0
    srt: list[str] = []
    events: list[dict[str, Any]] = []
    spans: list[list[float]] = []
    credits: list[dict[str, Any]] = []
    scene_files: list[Path] = []
    plan: list[dict[str, Any]] = []
    graphics = 0
    film_shots = 0

    for number, chapter in enumerate(CHAPTERS, start=1):
        print(f"chapter {number}: {chapter['title']}")
        pics = [] if args.no_pictures else await pictures(out / "pictures", chapter["query"])
        credits.extend(pics)
        lead = 1.6  # the chapter card holds before the narrator speaks
        audio = [np.zeros(int(lead * rate), dtype=np.float32)]
        local = lead
        sentences = [s for s in re.split(r"(?<=[.!?])\s+", chapter["text"]) if s]
        lengths: list[float] = []
        for sentence in sentences:
            spoken = await tts.synthesize(
                text=sentence, voice_id=VOICE, model_id="", language="en", parameters={}
            )
            samples, rate = wav_seconds(spoken.content)
            length = len(samples) / rate
            begin, finish = stamp(cursor + local), stamp(cursor + local + length)
            srt.append(f"{len(srt) + 1}\n{begin} --> {finish}\n{sentence}\n")
            spans.append([cursor + local, cursor + local + length])
            lengths.append(length)
            audio += [samples, np.zeros(int(0.35 * rate), dtype=np.float32)]
            local += length + 0.35
        scene_audio = np.concatenate(audio)
        seconds = len(scene_audio) / rate
        # Sentences a graphic explains (a quote, a sum, a date, a run of years) get a
        # motion-graphic shot from the browser renderer, as they do in a produced film.
        clips: list[dict[str, Any]] = []
        last_kind = ""
        for at, (sentence, length) in enumerate(zip(sentences, lengths, strict=True)):
            # On the story board the drawn beats share one camera, so no separate shots.
            if THEME or not browser_shots.available() or len(clips) >= 3 or length + 0.35 < 3.0:
                continue
            choice = browser_shots.wants(sentence, subject=TITLE, avoid=last_kind)
            if not choice:
                continue
            target = out / "scenes" / f"graphic-{number:02d}-{at:02d}.mp4"
            made = await browser_shots.make(
                text=sentence, planned=choice, label=chapter["title"], number=graphics + 1,
                seconds=min(length + 0.35, 12.0), accent=tuple(look.accent),
                folder=out / "scenes" / f"graphic-{number:02d}-{at:02d}", output=target,
            )  # fmt: skip
            if made:
                graphics += 1
                last_kind = made["kind"]
                clips.append({"sentence": at, "url": str(target), "own_look": True,
                              "label": "", "credit": ""})  # fmt: skip
                print(f"  graphic: {made['kind']} ({made['camera']}) for sentence {at + 1}")
        beats = origins.plan_beats(
            clips=clips,
            narration=chapter["text"],
            title=TITLE,
            chapter_title=chapter["title"],
            chapter_number=number,
            opens_chapter=True,
            images=[p["path"] for p in pics],
            image_labels=[p["title"] for p in pics],
            seconds=seconds,
            look=look,
        )
        for beat in beats:
            if beat.get("kind") == "footage":
                beat["clip"] = beat["url"]  # already a file on this machine
        # Picture follows the voice: with one beat per sentence after the chapter card,
        # each beat lasts exactly as long as its sentence is spoken.
        if len(beats) == len(lengths) + 1:
            beats[0]["seconds"] = round(lead, 3)
            for beat, length in zip(beats[1:], lengths, strict=True):
                beat["seconds"] = round(length + 0.35, 3)
        # The film look, as in a produced film: type, figures, dates and pictures drawn
        # as browser motion graphics, the camera carrying from shot to shot.
        drawn = await browser_film.restyle(
            beats, folder=out / "film", label=chapter["title"], accent=tuple(look.accent),
            start_number=film_shots, theme=THEME or None,
        )
        film_shots += len(beats)
        print(f"  drawn in the browser: {', '.join(drawn['drawn']) or 'none'}")
        spec = {"beats": beats, "tag": f"{TITLE.upper()} · 1883", "look": look.to_dict()}
        scene_path = out / "scenes" / f"scene-{number:02d}.mp4"
        meta = origins.OriginsRenderer().render_mp4(spec, output_path=scene_path)
        # The renderer may round beats; keep the picture and the voice the same length.
        seconds = meta["duration_seconds"]
        scene_audio = np.pad(scene_audio, (0, max(0, int(seconds * rate) - len(scene_audio))))[
            : int(seconds * rate)
        ]
        narration_parts.append(scene_audio)
        events += [{**e, "t": e["t"] + cursor} for e in meta["events"]]
        plan.append(
            {
                "chapter": chapter["title"],
                "start": round(cursor, 3),
                "seconds": seconds,
                "beats": [
                    {k: b.get(k) for k in ("kind", "seconds", "transition", "callout") if b.get(k)}
                    for b in beats
                ],
            }
        )
        scene_files.append(scene_path)
        cursor += seconds

    narration = np.concatenate(narration_parts)
    write_wav(out / "narration.wav", narration, rate)
    stem = sfx.render_stem(
        duration=cursor,
        events=events,
        moods=[{"start": 0.0, "end": cursor, "mood": "tension"}],
        narration=spans,
    )
    sfx.write_wav(stem, out / "sound.wav")

    srt_text = captions.rechunk_srt("\n".join(srt), int(profile["captions"]["max_words"]))
    (out / "captions.srt").write_text(srt_text)
    (out / "scenes.txt").write_text("".join(f"file '{p.resolve()}'\n" for p in scene_files))

    audio_cfg = profile["audio"]
    # Low in the frame, where the films put them; the profile's "center" layout sat the
    # captions on top of the scene's own lettering.
    style = captions.force_style({**profile["captions"], "layout": "bottom"})
    final = out / "krakatoa-demo.mp4"
    subtitle = str((out / "captions.srt").resolve()).replace(":", r"\:")
    run(
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(out / "scenes.txt"),
        "-i", str(out / "narration.wav"), "-i", str(out / "sound.wav"),
        "-filter_complex",
        f"[0:v]subtitles='{subtitle}':force_style='{style}'[v];"
        "[1:a]aresample=48000[n];[2:a]aresample=48000,volume=0.9[s];"
        "[n][s]amix=inputs=2:normalize=0,"
        f"loudnorm=I={audio_cfg['loudness_target_lufs']}:TP={audio_cfg['true_peak_dbtp']}:LRA=11[a]",
        "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-movflags", "+faststart", str(final),
    )  # fmt: skip
    run(
        "ffmpeg", "-y", "-loglevel", "error", "-ss", "8", "-i", str(final), "-frames:v", "1",
        str(out / "poster.jpg"),
    )  # fmt: skip

    # Single-pass loudnorm lands a little low on short programmes; measure and correct once.
    target = float(audio_cfg["loudness_target_lufs"])
    measured = integrated_lufs(final)
    if measured is not None and abs(measured - target) > 0.5:
        fixed = out / "krakatoa-demo.fixed.mp4"
        limit = 10 ** (float(audio_cfg["true_peak_dbtp"]) / 20)
        run(
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(final), "-c:v", "copy",
            "-af", f"volume={target - measured:.2f}dB,alimiter=limit={limit:.3f}:level=false",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(fixed),
        )  # fmt: skip
        fixed.replace(final)

    print("style QC ...")
    qc = style_report(final, profile)
    integrated = [integrated_lufs(final)]
    report = {
        "video": final.name,
        "duration_seconds": round(cursor, 2),
        "profile": f"{profile['name']} v{profile['version']}",
        "integrated_lufs": integrated[-1],
        "render_seconds": round(time.time() - started, 1),
        "style_qc": qc,
        "plan": plan,
        "pictures": credits,
        "voice": f"Pocket TTS built-in voice '{VOICE}' (local, no key)",
        "music_and_sfx": "synthesised on this machine by app/audio/sfx.py",
        "reference_material_used": "none: the reference informed the style profile only",
    }
    (out / "demo_report.json").write_text(json.dumps(report, indent=2))
    summary = ("duration_seconds", "integrated_lufs", "render_seconds")
    print(json.dumps({k: report[k] for k in summary}))
    print("style match", qc.get("overall"))


if __name__ == "__main__":
    asyncio.run(main())
