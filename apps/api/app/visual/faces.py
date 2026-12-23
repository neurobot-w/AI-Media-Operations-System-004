"""Where to crop a picture so the person in it keeps their head.

A tall portrait cut to a wide frame used to be cropped at a fixed height, which showed a
jumper instead of a face. OpenCV's bundled frontal-face cascade finds the face; a picture
without one keeps the caller's default crop.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

# The face sits a little above the middle of the frame, clear of the captions.
FACE_AT = 0.42


@lru_cache(maxsize=256)
def largest_face(path: str) -> tuple[float, float, int, int] | None:
    """The largest face's centre as fractions of the picture, and the picture's size."""
    import cv2
    import numpy as np
    from PIL import Image, ImageOps

    from app.shorts.pro_edit import _faces

    try:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
    except (OSError, ValueError):
        return None
    width, height = image.size
    image.thumbnail((900, 900))
    found = _faces(cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR))
    if not found:
        return None
    x, y, _, _ = max(found, key=lambda f: f[2] * f[3])
    return float(x), float(y), width, height


def centering(path: str | Path, box: tuple[int, int]) -> tuple[float, float] | None:
    """The crop position (0 to 1 each way) that keeps the face in ``box``, or ``None``.

    The same numbers work for ``ImageOps.fit(centering=...)`` and CSS ``object-position``.
    """
    face = largest_face(str(path))
    if face is None:
        return None
    x, y, width, height = face
    scale = max(box[0] / width, box[1] / height)
    out = []
    for at, size, room, aim in ((x, width, box[0], 0.5), (y, height, box[1], FACE_AT)):
        slack = size * scale - room
        offset = at * size * scale - aim * room
        out.append(0.5 if slack < 1 else min(1.0, max(0.0, offset / slack)))
    return out[0], out[1]


def face_x(path: str | Path, box: tuple[int, int]) -> float | None:
    """How far across ``box`` (0 to 1) the face lands once the picture is cropped to it."""
    face = largest_face(str(path))
    at = centering(path, box)
    if face is None or at is None:
        return None
    x, _, width, height = face
    wide = width * max(box[0] / width, box[1] / height)
    return (x * wide - at[0] * (wide - box[0])) / box[0]


def css_position(path: str | Path, box: tuple[int, int]) -> str:
    """``object-position`` for the picture; faces high in the frame when none is found."""
    x, y = centering(path, box) or (0.5, 0.3)
    return f"{x * 100:.1f}% {y * 100:.1f}%"
