"""Keep other people's presenters and channel logos out of borrowed clips.

A web clip is credited to its channel, but the picture must show the story, not the
person who narrated it. Two checks, in order:

1. Before downloading: a video whose channel or title reads as commentary (a creator
   retelling the case, a podcast, a reaction) is skipped, and original material (news
   broadcasters, archives, footage libraries) is tried first.
2. After downloading: six frames are read. A large face that stays in the same place
   through the excerpt is a presenter talking to camera, and the clip is rejected. A
   sharp mark that stays still in a corner while the picture moves is a channel logo;
   the clip is cropped to leave it out, or rejected when the crop would lose too much.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

ORIGINAL = re.compile(
    r"(\bnews\b|archive|archival|pathé|pathe|reuters|associated press|\bap\b|c-span|"
    r"\bnbc\b|\bcbs\b|\babc\b|\bcnn\b|\bbbc\b|\bpbs\b|\bitn\b|footage|national archives|"
    r"wpa film|getty|critical ?past|periscope film|historic films|newsreel|broadcast|"
    r"\braw\b|press conference|news report)",
    re.I,
)
COMMENTARY = re.compile(
    r"(talks?\b|explain\w*|myster\w*|unsolved|what really happened|the truth about|"
    r"theor(y|ies)|\bsolved\b|react\w*|podcast|episode|\bep\.?\s*\d|top \d+|story of|"
    r"true crime|creepy|disturbing|chilling|bizarre|\bcase of\b|storytime|commentary|"
    r"\bvlog|deep dive|rabbit hole|\bdark\b|scary|weird|crimes?\b|uncovered|exposed|"
    r"analysis|analy[sz]es|breaks? down|reveal\w*|expert)",
    re.I,
)


def commentary_reason(*, title: str, channel: str, description: str = "") -> str | None:
    """Why this video is a creator's retelling rather than original material, else None."""
    if ORIGINAL.search(channel or ""):
        return None
    found = COMMENTARY.search(channel or "")
    if found:
        return f"The channel “{channel}” retells stories (“{found.group(0)}”); its clips show the presenter."  # noqa: E501
    found = COMMENTARY.search(title or "")
    if found and not ORIGINAL.search(title or ""):
        return f"“{title[:80]}” is a retelling (“{found.group(0)}”), not original footage."
    return None


def original_rank(*, title: str, channel: str) -> int:
    """0 for original material (broadcasters, archives), 1 for anything else."""
    return 0 if ORIGINAL.search(f"{channel} {title}") else 1


# ----------------------------------------------------------------------- looking


def _frames(path: Path, count: int = 6) -> list[Any]:
    import cv2

    capture = cv2.VideoCapture(str(path))
    total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    frames = []
    for index in range(count):
        if total > 0:
            capture.set(cv2.CAP_PROP_POS_FRAMES, int((index + 0.5) * total / count))
        ok, image = capture.read()
        if ok and image is not None:
            height, width = image.shape[:2]
            scale = 640 / max(width, 1)
            frames.append(cv2.resize(image, (640, max(int(height * scale), 2))))
    capture.release()
    return frames


def presenter(frames: list[Any]) -> bool:
    """A large face in the same place in most frames: someone talking to camera."""
    from app.shorts.pro_edit import _faces

    seen: list[tuple[float, float, float, float]] = []
    for image in frames:
        big = [f for f in _faces(image) if f[3] >= 0.16]
        if big:
            seen.append(max(big, key=lambda f: f[3]))
    if len(frames) < 3 or len(seen) < max(3, int(len(frames) * 0.6 + 0.5)):
        return False
    xs = [f[0] for f in seen]
    return max(xs) - min(xs) < 0.18


def logo_box(frames: list[Any]) -> tuple[float, float, float, float] | None:
    """The corner mark that stays still while the picture moves, as (x0, y0, x1, y1)
    fractions of the frame; None when there is none."""
    import cv2
    import numpy as np

    if len(frames) < 3:
        return None
    grey = np.stack([cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype("float32") for f in frames])
    still = grey.std(axis=0) < 6.0
    edges = np.mean(
        [np.abs(cv2.Laplacian(g, cv2.CV_32F)) for g in grey], axis=0
    ) > 22.0
    height, width = still.shape
    centre = still[height // 4 : 3 * height // 4, width // 4 : 3 * width // 4]
    if centre.mean() > 0.6:
        return None  # the whole picture is still: a photograph or a card, nothing to tell
    if still.mean() > 0.45:
        return None  # a locked-off camera: a still background cannot be told from a logo
    # Join the strokes of a mark into one blob, so stray still pixels do not stretch it.
    mark = cv2.dilate((still & edges).astype("uint8"), np.ones((5, 5), "uint8")) > 0
    corner_h, corner_w = int(height * 0.24), int(width * 0.26)
    corners = {
        (0, 0): mark[:corner_h, :corner_w],
        (1, 0): mark[:corner_h, width - corner_w :],
        (0, 1): mark[height - corner_h :, :corner_w],
        (1, 1): mark[height - corner_h :, width - corner_w :],
    }
    best = None
    for (right, bottom), area in corners.items():
        if area.mean() < 0.012 or area.sum() < 60:
            continue
        count, _, stats, _ = cv2.connectedComponentsWithStats(area.astype("uint8"))
        if count < 2:
            continue
        left, top, box_w, box_h, _ = stats[1 + int(np.argmax(stats[1:, 4]))]
        x0 = (left + (width - corner_w if right else 0)) / width
        x1 = (left + box_w + (width - corner_w if right else 0)) / width
        y0 = (top + (height - corner_h if bottom else 0)) / height
        y1 = (top + box_h + (height - corner_h if bottom else 0)) / height
        if x1 - x0 > 0.22 or y1 - y0 > 0.2:
            continue  # spread over the whole corner: scenery, not a mark
        score = float(area.mean())
        if best is None or score > best[0]:
            best = (score, tuple(round(float(v), 3) for v in (x0, y0, x1, y1)))
    return best[1] if best else None


def crop_without(box: tuple[float, float, float, float]) -> tuple[float, float, float] | None:
    """A same-shape crop (zoom, x, y as fractions) that leaves the corner box out."""
    x0, y0, x1, y1 = box
    # Remove the box either horizontally or vertically, whichever costs less.
    keep_w = 1 - (x1 if x0 < 0.5 else 1 - x0)
    keep_h = 1 - (y1 if y0 < 0.5 else 1 - y0)
    keep = max(keep_w, keep_h) - 0.01
    if keep < 0.7:
        return None
    if keep_w >= keep_h:
        x = x1 + 0.01 if x0 < 0.5 else 0.0
        y = (1 - keep) / 2
    else:
        y = y1 + 0.01 if y0 < 0.5 else 0.0
        x = (1 - keep) / 2
    return tuple(round(float(v), 3) for v in (keep, min(x, 1 - keep), min(y, 1 - keep)))  # type: ignore[return-value]


def _crop(path: Path, zoom: float, x: float, y: float) -> bool:
    import cv2

    capture = cv2.VideoCapture(str(path))
    width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    capture.release()
    if not width or not height:
        return False
    out = path.with_name(f"{path.stem}-clean{path.suffix}")
    vf = (
        f"crop={int(width * zoom) // 2 * 2}:{int(height * zoom) // 2 * 2}:"
        f"{int(width * x)}:{int(height * y)},scale={width}:{height}:flags=lanczos,format=yuv420p"
    )
    done = subprocess.run(  # noqa: S603
        [shutil.which("ffmpeg") or "ffmpeg", "-y", "-loglevel", "error", "-i", str(path),
         "-an", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", str(out)],
        capture_output=True, timeout=180, check=False,
    )  # fmt: skip
    if done.returncode != 0 or not out.is_file():
        return False
    out.replace(path)
    return True


def screen(path: Path) -> dict[str, Any]:
    """Check one downloaded clip; crop a corner logo away. Returns
    ``{"ok": bool, "reason": str, "presenter": bool, "logo": box|None, "cropped": bool}``."""
    try:
        frames = _frames(path)
    except Exception:  # noqa: BLE001 - OpenCV missing or unreadable: nothing to judge
        return {"ok": True, "reason": "", "presenter": False, "logo": None, "cropped": False}
    report: dict[str, Any] = {"ok": True, "reason": "", "presenter": False, "logo": None,
                              "cropped": False}  # fmt: skip
    if presenter(frames):
        report.update(
            ok=False, presenter=True,
            reason="A presenter talks to camera through this clip; our film shows the story, "
            "not the channel's host.",
        )  # fmt: skip
        return report
    box = logo_box(frames)
    if box:
        report["logo"] = list(box)
        crop = crop_without(box)
        if crop is None or not _crop(path, *crop):
            report.update(ok=False, reason="A channel logo sits on the picture and cannot be "
                          "cropped out without losing the shot.")  # fmt: skip
        else:
            report["cropped"] = True
    return report
