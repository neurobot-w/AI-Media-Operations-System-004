"""Style QC: measure a finished render the way a reference is measured and compare.

The render is analysed with the same analyzer as the reference (picture only,
no OCR or transcript, first ``limit`` seconds), reduced to observations, and
scored per dimension against the production profile. It reports adherence to
general style characteristics, never frame or shot-sequence similarity.
"""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path
from typing import Any

from app.reference import pipeline
from app.reference import profile as profiles


def style_report(
    render: str | Path,
    style_profile: dict[str, Any],
    *,
    limit: float = 300.0,
    cancel: threading.Event | None = None,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="style-qc-") as tmp:
        pipeline.analyse_video(
            render, tmp, start=0.0, end=limit, run_ocr=False, run_transcript=False, cancel=cancel
        )
        observed = profiles.observe(pipeline.load_artifacts(tmp))
    report = profiles.compare(style_profile, observed)
    report["measured"] = {
        "shots_per_minute": observed["shots"]["per_minute"],
        "median_shot_seconds": observed["shots"]["duration_median"],
        "monochrome_share": observed["grade"]["monochrome_shot_share"],
        "light_ground_share": observed["grade"]["ground_time_share"].get("light", 0.0),
        "transitions": observed["transitions"]["counts"],
        "seconds_analysed": observed["interval_seconds"],
    }
    return report
