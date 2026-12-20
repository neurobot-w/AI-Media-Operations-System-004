import shutil
import subprocess
from pathlib import Path

import pytest
from app.sections import quality

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required")


def _clip(path: Path, moving: bool) -> Path:
    overlay = "x='t*180':y=150" if moving else "x=300:y=150"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=640x360:r=30:d=3",
         "-f", "lavfi", "-i", "color=white:s=30x30:r=30:d=3",
         "-filter_complex", f"[0][1]overlay={overlay}", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )  # fmt: skip
    return path


def test_black_with_moving_graphics_is_not_black(tmp_path):
    seen = quality.detect(_clip(tmp_path / "moving.mp4", True))
    assert seen["black_seconds"] == 0
    assert seen["dark_with_motion_seconds"] > 2.5


def test_black_with_a_still_mark_is_black(tmp_path):
    seen = quality.detect(_clip(tmp_path / "still.mp4", False))
    assert seen["black_seconds"] > 2.5


def test_film_text_limit_is_ten_percent_of_time():
    fine = [{"kind": "still", "frames": 920}, {"kind": "statement", "frames": 80}]
    wordy = [{"kind": "still", "frames": 800}, {"kind": "statement", "frames": 200}]
    ok = quality.composition_findings([{"section": 1, "shots": fine}])
    assert not [f for f in ok if f["code"] == "text_dominates_film"]
    bad = quality.composition_findings([{"section": 1, "shots": wordy}])
    assert [f["code"] for f in bad] == ["text_dominates_film"]


def test_text_in_every_section_and_too_few_pictures():
    shots = [{"kind": "atmosphere", "frames": 900}, {"kind": "statement", "frames": 60}]
    codes = {
        f["code"]
        for f in quality.composition_findings(
            [{"section": i + 1, "shots": shots} for i in range(4)]
        )
    }
    assert {"text_in_every_section", "too_few_pictures"} <= codes
