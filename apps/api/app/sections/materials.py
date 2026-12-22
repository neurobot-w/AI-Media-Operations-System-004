"""Material a person adds, and where in the film it belongs.

A person may add their own pictures or clips while reviewing a section. They do not
say where it goes: the system looks at the material, works out what it shows, and
places it only against narration it matches. Material that matches nothing in the
script is kept and reported as not used, with the reason, rather than being dropped
into the wrong part of the film.

How a file is understood (each step is recorded, and a step that could not run is
listed under ``missing`` instead of being guessed):

* the picture itself, compared with every sentence of the script by an image-text
  model (CLIP), and with a few plain descriptions to tell a photograph from a map,
  a document, a portrait or a chart;
* words visible in it (OCR);
* for a clip: three frames across its length, and what is said in it (speech
  recognition);
* what the person wrote about it, and its file name.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.visual import relevance

IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
VIDEO_TYPES = {"video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm"}
MAX_BYTES = 300 * 1024 * 1024

KINDS = {
    "photograph": "a photograph of a real scene",
    "portrait": "a portrait photograph of a person",
    "map": "a map",
    "document": "a scanned document, letter or newspaper page",
    "chart": "a chart, graph or diagram",
    "artwork": "a painting, drawing or engraving",
    "screenshot": "a screenshot of a website or an app",
}

# A picture fits a sentence when it looks like it (CLIP margin) or its own words say so.
LOOKS_LIKE = relevance.MATCH_MARGIN
LOOKS_CLEARLY = 0.06
SAYS_SO = 0.34
CONTRADICTS = -0.02


def kind_of(content_type: str, filename: str) -> tuple[str, str] | None:
    """(media kind, extension) for a file we can use, else None."""
    content_type = (content_type or "").split(";")[0].strip().lower()
    if content_type in IMAGE_TYPES:
        return "image", IMAGE_TYPES[content_type]
    if content_type in VIDEO_TYPES:
        return "video", VIDEO_TYPES[content_type]
    suffix = Path(filename or "").suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".webp"}:
        return "image", ".jpg" if suffix == ".jpeg" else suffix
    if suffix in {".mp4", ".mov", ".webm"}:
        return "video", suffix
    return None


def _name_words(filename: str) -> str:
    stem = Path(filename or "").stem
    words = [w for w in re.split(r"[^A-Za-z0-9]+", stem) if len(w) > 2 and not w.isdigit()]
    generic = {"img", "image", "photo", "picture", "video", "clip", "screenshot", "scan", "dsc"}
    return " ".join(w for w in words if w.casefold() not in generic)


def understand(path: Path, media_kind: str, *, note: str, filename: str, folder: Path) -> dict:
    """Look at the file itself. Blocking: run it in a thread."""
    from app.reference import analyzer

    methods: list[str] = []
    missing: list[str] = []
    info: dict[str, Any] = {"width": None, "height": None, "duration_seconds": None}
    frames: list[Path] = []
    speech = ""
    speech_words: list[dict[str, Any]] = []
    has_audio = False
    folder.mkdir(parents=True, exist_ok=True)
    if media_kind == "image":
        from PIL import Image

        with Image.open(path) as image:
            info["width"], info["height"] = image.size
        frames = [path]
    else:
        probe = analyzer.probe(path)
        video = probe.get("video") or {}
        duration = float(probe.get("duration_seconds") or 0.0)
        info.update(width=video.get("width"), height=video.get("height"), duration_seconds=duration)
        methods.append("ffprobe")
        for n, share in enumerate((0.15, 0.5, 0.85)):
            try:
                png = analyzer.grab_frame(path, max(duration * share, 0.0), 960)
            except Exception:  # noqa: BLE001
                png = b""
            if png:
                frame = folder / f"{path.stem}-frame{n}.png"
                frame.write_bytes(png)
                frames.append(frame)
        if not frames:
            missing.append("No frame of the clip could be decoded.")
        has_audio = bool(probe.get("audio"))
        if probe.get("audio") and 0 < duration <= 900:
            try:
                heard = analyzer.transcribe(path, 0.0, duration)
            except Exception as exc:  # noqa: BLE001
                heard = {"status": "failed", "reason": type(exc).__name__}
            if heard.get("status") == "ok":
                speech = " ".join(str(w.get("word", "")).strip() for w in heard.get("words", []))
                speech_words = [
                    {"word": str(w.get("word", "")).strip(), "start": float(w.get("start") or 0.0),
                     "end": float(w.get("end") or 0.0)}
                    for w in heard.get("words", [])[:600]
                    if str(w.get("word", "")).strip()
                ]  # fmt: skip
                methods.append("speech recognition")
            else:
                missing.append(
                    "What is said in the clip was not transcribed "
                    f"({heard.get('reason') or heard.get('status')})."
                )

    seen: list[str] = []
    ocr_ran = False
    for frame in frames:
        data = frame.read_bytes()
        if frame.suffix.lower() != ".png":
            from io import BytesIO

            from PIL import Image

            buffer = BytesIO()
            with Image.open(frame) as image:
                image.convert("RGB").save(buffer, "PNG")
            data = buffer.getvalue()
        read = analyzer.ocr_png(data)
        if read.get("status") == "unavailable":
            break
        ocr_ran = True
        words = [
            str(w.get("text", ""))
            for w in read.get("words", [])
            if float(w.get("conf") or 0) >= 0.6 and len(str(w.get("text", ""))) > 2
        ]
        if words:
            seen.append(" ".join(words))
    if ocr_ran:
        methods.append("OCR")
    elif frames:
        missing.append("Words in the picture were not read: no OCR engine is installed.")

    kind, kind_scores = "", {}
    scores = (
        relevance.clip_scores([str(f) for f in frames], list(KINDS.values())) if frames else None
    )
    if scores is None:
        missing.append(
            "The picture was not looked at by an image model (none is installed on this "
            "worker), so it is placed by its description and readable words only."
        )
    else:
        methods.append("image-text model (CLIP)")
        best = [max(row[i] for row in scores) for i in range(len(KINDS))]
        kind_scores = {name: round(best[i], 4) for i, name in enumerate(KINDS)}
        kind = max(kind_scores, key=lambda k: kind_scores[k])
    text_on_screen = " ".join(dict.fromkeys(" ".join(seen).split()))[:600]
    record = " ".join(x for x in (note, _name_words(filename), text_on_screen, speech[:1500]) if x)
    return {
        **info,
        "kind": kind or ("clip" if media_kind == "video" else "not classified"),
        "kind_scores": kind_scores,
        "text_on_screen": text_on_screen,
        "speech": speech[:1500],
        "speech_words": speech_words,
        "has_audio": has_audio,
        "described_as": note.strip(),
        "record": record,
        "frames": [str(f) for f in frames],
        "methods": methods,
        "missing": missing,
        "analysed_at": datetime.now(UTC).isoformat(),
    }


def match(understanding: dict[str, Any], sentences: list[dict[str, Any]]) -> dict[str, Any]:
    """Which sentence, if any, this material belongs with. Blocking."""
    texts = [str(s.get("text") or "") for s in sentences]
    if not texts:
        return {"decision": "not_placed", "reason": "The script has no narration.", "ranked": []}
    record = str(understanding.get("record") or "")
    frames = [f for f in understanding.get("frames") or [] if Path(f).is_file()]
    looks = relevance.clip_scores(frames, texts) if frames else None
    rows: list[dict[str, Any]] = []
    for n, sentence in enumerate(sentences):
        says = relevance.text_score(texts[n], record) if record else 0.0
        look = max(row[n] for row in looks) if looks else None
        if look is None:
            fits = says >= SAYS_SO
            why = (
                f"its description shares {says:.0%} of this sentence's subject words"
                if fits
                else "its description does not name what this sentence is about"
            )
        elif look >= LOOKS_CLEARLY or (look >= LOOKS_LIKE and says > 0):
            fits = True
            why = f"the picture looks like what is said (margin {look:+.3f})" + (
                f" and its words match ({says:.0%})" if says > 0 else ""
            )
        elif says >= SAYS_SO and look > CONTRADICTS:
            fits = True
            why = f"its words match the sentence ({says:.0%}); the picture does not contradict it"
        else:
            fits = False
            why = (
                f"the picture does not look like this sentence (margin {look:+.3f}, "
                f"needs {LOOKS_LIKE:+.2f})"
                + (f" although some words match ({says:.0%})" if says > 0 else "")
            )
        rows.append(
            {
                "sentence": int(sentence.get("index", n)),
                "text": texts[n][:200],
                "fits": fits,
                "looks_like": None if look is None else round(float(look), 4),
                "says_so": round(float(says), 3),
                "score": round(float(says) + 5 * max(float(look or 0.0), 0.0), 4),
                "why": why,
            }
        )
    ranked = sorted(rows, key=lambda r: (r["fits"], r["score"]), reverse=True)
    best = ranked[0]
    method = "picture and words" if looks else "words only (no image model on this worker)"
    if not best["fits"]:
        return {
            "decision": "not_placed",
            "sentence": None,
            "reason": (
                "Nothing in the script matches what this shows, so it is not used. "
                f"The closest sentence was “{best['text']}”: {best['why']}. "
                "Describe what it shows if the description is missing or too short."
            ),
            "method": method,
            "ranked": ranked[:5],
        }
    return {
        "decision": "placed",
        "sentence": best["sentence"],
        "sentence_text": best["text"],
        "score": best["score"],
        "reason": f"Placed with “{best['text']}”: {best['why']}.",
        "method": method,
        "ranked": ranked[:5],
    }


# A clip heard with its own sound ("sound bite"): the narrator stops, the clip speaks,
# the narrator picks up again. Long enough to finish a thought, short enough to stay a
# quotation inside our film rather than someone else's film inside ours.
BITE_MOST = 14.0
BITE_LEAST = 1.5
BITE_PAUSE = 1.1  # a gap between words longer than this ends the passage
_SOUND_ON = re.compile(
    r"\b(with (its|the|own|original|real) (own )?(sound|audio)|(play|use|keep|hear)\b[^.]{0,30}"
    r"\b(sound|audio|voice)|real audio|original audio|sound ?bite|let (him|her|them|it) speak)\b",
    re.I,
)
_SOUND_OFF = re.compile(
    r"\b(mute|muted|silent|no (sound|audio)|without (its |the )?(sound|audio)|b-?roll only)\b", re.I
)


def sound_wish(note: str) -> str:
    """What the person asked for in their description: ``play``, ``mute`` or ``auto``."""
    if _SOUND_OFF.search(note or ""):
        return "mute"
    if _SOUND_ON.search(note or ""):
        return "play"
    return "auto"


def bite_span(understanding: dict[str, Any], note: str = "") -> tuple[float, float] | None:
    """The part of a person's clip to play with its own sound, in seconds of the clip.

    A clip in which someone speaks is heard, unless the person asked for it muted: the
    passage starts just before a spoken word and ends at the end of a sentence or at a
    pause. A clip with sound but no speech (a launch, a crowd) is heard only when the
    person asks for its sound. Returns ``None`` when the clip stays a silent picture.
    """
    wish = sound_wish(note or str(understanding.get("described_as") or ""))
    duration = float(understanding.get("duration_seconds") or 0.0)
    if wish == "mute" or not understanding.get("has_audio") or duration < BITE_LEAST:
        return None
    words = [
        w for w in understanding.get("speech_words") or [] if w.get("end", 0) > w.get("start", 0)
    ]
    if wish == "play":
        # The person chose this passage and asked to hear it: the clip as it was cut, up
        # to the longest a clip may hold the screen (from its middle when longer).
        take = min(duration, BITE_MOST)
        start = max((duration - take) / 2, 0.0)
        return round(start, 3), round(start + take, 3)
    if len(words) < 4:
        return None
    # The longest unbroken passage of speech is the one worth hearing.
    runs: list[list[dict[str, Any]]] = [[words[0]]]
    for word in words[1:]:
        if word["start"] - runs[-1][-1]["end"] > BITE_PAUSE:
            runs.append([])
        runs[-1].append(word)
    run = max(runs, key=lambda r: (len(r) >= 4, r[-1]["end"] - r[0]["start"]))
    start = max(run[0]["start"] - 0.25, 0.0)
    kept = [w for w in run if w["end"] - start <= BITE_MOST] or run[:1]
    # End on a finished sentence when one closes in the last part of what fits.
    stops = [n for n, w in enumerate(kept) if w["word"].rstrip('"”’\')')[-1:] in ".?!"]
    if len(kept) < len(run) and stops and kept[stops[-1]]["end"] - start >= BITE_MOST * 0.4:
        kept = kept[: stops[-1] + 1]
    end = min(kept[-1]["end"] + 0.35, duration)
    if end - start < BITE_LEAST:
        return None
    return round(start, 3), round(end, 3)


def cut_bite(
    source: Path, video: Path, audio: Path, start: float, seconds: float,
    width: int, height: int, fps: int,
) -> None:  # fmt: skip
    """The passage as a picture fitted to the frame, and its sound as mono 48 kHz PCM."""
    from app.reference import analyzer

    video.parent.mkdir(parents=True, exist_ok=True)
    # A blurred copy fills the frame behind an upright or 4:3 clip instead of black bars.
    fit = (
        f"split[a][b];[a]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},boxblur=24:2,eq=brightness=-0.18[bg];"
        f"[b]scale={width}:{height}:force_original_aspect_ratio=decrease[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,fps={fps},format=yuv420p"
    )
    common = [
        analyzer._bin("ffmpeg"), "-v", "error", "-y",
        "-ss", f"{start:.3f}", "-i", str(source), "-t", f"{seconds:.3f}",
    ]  # fmt: skip
    subprocess.run(  # noqa: S603
        [*common, "-an", "-vf", fit, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
         str(video)],
        check=True, timeout=300,
    )  # fmt: skip
    subprocess.run(  # noqa: S603
        [*common, "-vn", "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(audio)],
        check=True, timeout=300,
    )  # fmt: skip


def cut_clip(source: Path, target: Path, seconds: float, width: int, height: int, fps: int) -> None:
    """A silent excerpt from the middle of the person's clip, fitted to the frame."""
    from app.reference import analyzer

    length = float(analyzer.probe(source).get("duration_seconds") or 0.0)
    take = min(max(seconds + 0.5, 1.0), 20.0)
    start = max((length - take) / 2, 0.0)
    target.parent.mkdir(parents=True, exist_ok=True)
    fit = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps},format=yuv420p"
    )
    subprocess.run(  # noqa: S603
        [
            analyzer._bin("ffmpeg"), "-v", "error", "-y", "-ss", f"{start:.3f}", "-i", str(source),
            "-t", f"{take:.3f}", "-an", "-vf", fit, "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "18", str(target),
        ],
        check=True,
        timeout=300,
    )  # fmt: skip


def as_asset(
    material: Any, path: Path, *, need: dict[str, Any], folder: Path, fps: int,
    bite: dict[str, Any] | None = None,
) -> dict:  # fmt: skip
    """The material as a selected asset for the storyboard, with its rights record."""
    from app.visual import origins

    placement = dict(material.placement or {})
    understanding = dict(material.understanding or {})
    title = (material.note or "").strip()[:120] or material.filename
    asset: dict[str, Any] = {
        "media_kind": material.media_kind,
        "provider": "your_material",
        "external_id": str(material.id),
        "asset_id": f"your_material:{material.id}",
        "title": title,
        "creator": material.credit or "",
        "source_url": f"uploaded:{material.id}/{material.filename}",
        "file_url": "",
        "licence_name": "Supplied by the producer",
        "licence_url": "",
        "attribution": material.credit or "",
        "rights_status": "user_supplied",
        "commercial_use": "declared_by_uploader",
        "verification_status": "user_supplied",
        "verification_notes": (
            "Added by a person. Rights statement: "
            f"{(material.rights_statement or '').strip() or 'none given'}. "
            "The system did not verify who or what it shows beyond matching it to the narration."
        ),
        "asset_type": "user_supplied_footage"
        if material.media_kind == "video"
        else "user_supplied_image",
        "text_relevance": float((placement.get("ranked") or [{}])[0].get("says_so") or 0.0),
        "subject_relevance": 0.0,
        "relevance": {
            "method": placement.get("method"),
            "visual_inspection": placement.get("reason"),
            "understood_as": understanding.get("kind"),
        },
        "rejected_reason": None,
        "selected": True,
        "width": material.width,
        "height": material.height,
        "duration_seconds": material.duration_seconds,
        "content_type": material.content_type,
        "sha256": material.sha256,
        "downloaded_at": datetime.now(UTC).isoformat(),
        "query": "",
        "label": "",
        "credit": material.credit or "",
        "metadata": {"material_id": str(material.id)},
        "record": understanding.get("record") or "",
        "path": str(path),
    }
    if material.media_kind == "video" and bite:
        # Heard with its own sound: the passage was already cut (picture and sound).
        clip = Path(str(bite["video"]))
        asset.update(
            path=str(clip),
            content_type="video/mp4",
            sha256=hashlib.sha256(clip.read_bytes()).hexdigest(),
            width=origins.WIDTH,
            height=origins.HEIGHT,
            metadata={"material_id": str(material.id), "sound": "own",
                      "clip_from": bite.get("clip_from"), "seconds": bite.get("seconds")},
        )  # fmt: skip
    elif material.media_kind == "video":
        seconds = float(need.get("seconds") or 5.0)
        clip = folder / f"material-{material.id}-{int(seconds * 10)}.mp4"
        if not clip.is_file():
            cut_clip(path, clip, seconds, origins.WIDTH, origins.HEIGHT, fps)
        asset.update(
            path=str(clip),
            content_type="video/mp4",
            sha256=hashlib.sha256(clip.read_bytes()).hexdigest(),
            width=origins.WIDTH,
            height=origins.HEIGHT,
        )
    return asset
