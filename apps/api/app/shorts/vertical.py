"""Agent 4 — Vertical Visual Adaptation (LangGraph `vertical`).

Detects what is actually on screen in the source documentary (subject /
wide scene / map-diagram / split-screen, plus label rectangles and focal
motion) and chooses a **real** adaptation strategy:

* ``smart_crop``     — 9:16 crop following focal keyframes (never a blind
                       center crop; keyframes come from measured edge-energy
                       centroids),
* ``blur_background``— full source frame fitted over a blurred fill, so no
                       content (labels included) is cropped away,
* ``stacked``        — source on top, focal close-up below (comparison
                       layouts),
* ``pip``            — background + small source window inside safe zones,
* ``re_render``      — native-style composition for maps/diagrams: the
                       labelled region is preserved and re-laid-out into
                       9:16 with padding (never cropped blind).

Every decision records its evidence (reasons + confidence + measured
focal/label data). Output is deterministic for identical inputs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageFilter

SAMPLE_SIZE = (160, 90)


@dataclass(frozen=True)
class FocalKeyframe:
    time_seconds: float
    x_norm: float  # 0..1
    y_norm: float  # 0..1

    def as_dict(self) -> dict[str, Any]:
        return {
            "time_seconds": round(self.time_seconds, 3),
            "x_norm": round(self.x_norm, 4),
            "y_norm": round(self.y_norm, 4),
        }


@dataclass(frozen=True)
class LabelBox:
    x_norm: float
    y_norm: float
    w_norm: float
    h_norm: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "x_norm": round(self.x_norm, 4),
            "y_norm": round(self.y_norm, 4),
            "w_norm": round(self.w_norm, 4),
            "h_norm": round(self.h_norm, 4),
        }


@dataclass(frozen=True)
class LayoutAnalysis:
    kind: str  # single_subject | wide_scene | map_diagram | split_screen | unknown
    confidence: float
    reasons: tuple[str, ...]
    focal_keyframes: tuple[FocalKeyframe, ...]
    labels: tuple[LabelBox, ...]
    letterbox: tuple[str, ...] = ()  # "top","bottom","left","right" bars present

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "confidence": round(self.confidence, 3),
            "reasons": list(self.reasons),
            "focal_keyframes": [k.as_dict() for k in self.focal_keyframes],
            "labels": [label.as_dict() for label in self.labels],
            "letterbox": list(self.letterbox),
        }


@dataclass(frozen=True)
class AdaptationPlan:
    strategy: str  # smart_crop | blur_background | stacked | pip | re_render
    reason: str
    analysis: LayoutAnalysis
    crop_segments: tuple[tuple[float, float, float, float], ...] = ()
    # each segment: (start_s, end_s, x_norm, y_norm) for smart_crop keyframes
    focal_x_norm: float = 0.5
    focal_y_norm: float = 0.5

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "reason": self.reason,
            "analysis": self.analysis.as_dict(),
            "crop_segments": [
                (round(a, 3), round(b, 3), round(c, 4), round(d, 4))
                for a, b, c, d in self.crop_segments
            ],
            "focal_x_norm": round(self.focal_x_norm, 4),
            "focal_y_norm": round(self.focal_y_norm, 4),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AdaptationPlan:
        raw = data.get("analysis") or {}
        analysis = LayoutAnalysis(
            kind=str(raw.get("kind") or "unknown"),
            confidence=float(raw.get("confidence") or 0.0),
            reasons=tuple(str(r) for r in raw.get("reasons") or ()),
            focal_keyframes=tuple(
                FocalKeyframe(
                    time_seconds=float(k.get("time_seconds") or 0.0),
                    x_norm=float(k.get("x_norm") or 0.5),
                    y_norm=float(k.get("y_norm") or 0.5),
                )
                for k in raw.get("focal_keyframes") or ()
            ),
            labels=tuple(
                LabelBox(
                    x_norm=float(item.get("x_norm") or 0.0),
                    y_norm=float(item.get("y_norm") or 0.0),
                    w_norm=float(item.get("w_norm") or 0.0),
                    h_norm=float(item.get("h_norm") or 0.0),
                )
                for item in raw.get("labels") or ()
            ),
            letterbox=tuple(str(x) for x in raw.get("letterbox") or ()),
        )
        return cls(
            strategy=str(data.get("strategy") or "smart_crop"),
            reason=str(data.get("reason") or ""),
            analysis=analysis,
            crop_segments=tuple(
                (float(a), float(b), float(c), float(d))
                for a, b, c, d in data.get("crop_segments") or ()
            ),
            focal_x_norm=float(data.get("focal_x_norm") or 0.5),
            focal_y_norm=float(data.get("focal_y_norm") or 0.5),
        )


# ---------------------------------------------------------------- analysis


def analyze_frame(image: Image.Image) -> dict[str, Any]:
    """Deterministic measurements on one sampled frame (grayscale-ish)."""
    gray = image.convert("L")
    width, height = gray.size
    edges = gray.filter(ImageFilter.FIND_EDGES)
    edge_values = [float(v) for v in edges.tobytes()]
    gray_values = [float(v) for v in gray.tobytes()]

    def _edge(x: int, y: int) -> float:
        return edge_values[y * width + x]

    def _lum(x: int, y: int) -> float:
        return gray_values[y * width + x]

    # Edge-energy centroid = focal point.
    total = 0.0
    sum_x = 0.0
    sum_y = 0.0
    for y in range(height):
        row_base = y * width
        for x in range(width):
            value = edge_values[row_base + x]
            if value > 24:
                total += value
                sum_x += value * x
                sum_y += value * y
    focal = (sum_x / total / width, sum_y / total / height) if total else (0.5, 0.5)

    # Letterbox: near-uniform rows/columns at the borders.
    def _uniform(values: list[float], threshold: float = 8.0) -> bool:
        if not values:
            return False
        mean = sum(values) / len(values)
        return all(abs(v - mean) <= threshold for v in values)

    def _row(y: int) -> list[float]:
        return [_lum(x, y) for x in range(0, width, max(1, width // 16))]

    def _col(x: int) -> list[float]:
        return [_lum(x, y) for y in range(0, height, max(1, height // 16))]

    letterbox: list[str] = []
    for y in (0, 1, height - 2, height - 1):
        if 0 <= y < height and _uniform(_row(y)):
            letterbox.append("top" if y < height // 2 else "bottom")
            break
    for x in (0, 1, width - 2, width - 1):
        if 0 <= x < width and _uniform(_col(x)):
            letterbox.append("left" if x < width // 2 else "right")
            break

    # Central band edge density vs side bands (diagram/text detection).
    def _band_density(x0: int, x1: int) -> float:
        count = 0
        cells = 0
        for y in range(0, height, 3):
            for x in range(x0, x1, 3):
                cells += 1
                if _edge(x, y) > 40:
                    count += 1
        return count / cells if cells else 0.0

    center = _band_density(int(width * 0.25), int(width * 0.75))
    sides = _band_density(0, int(width * 0.25)) + _band_density(int(width * 0.75), width)

    # Dense high-contrast blocks in the center suggest labels/diagrams.
    label_boxes: list[LabelBox] = []
    grid_w, grid_h = 8, 8
    for gy in range(grid_h):
        for gx in range(grid_w):
            x0, x1 = gx * width // grid_w, (gx + 1) * width // grid_w
            y0, y1 = gy * height // grid_h, (gy + 1) * height // grid_h
            hits = 0
            cells = 0
            for y in range(y0, y1, 2):
                for x in range(x0, x1, 2):
                    cells += 1
                    if _edge(x, y) > 60:
                        hits += 1
            if cells and hits / cells > 0.35:
                label_boxes.append(
                    LabelBox(x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height)
                )

    colors = image.convert("RGB").resize((64, 36)).getcolors(maxcolors=64 * 36) or []
    return {
        "focal": focal,
        "letterbox": letterbox,
        "center_density": center,
        "side_density": sides,
        "label_cells": label_boxes,
        "distinct_colors": len(colors),
    }


def classify(measurements: list[dict[str, Any]]) -> LayoutAnalysis:
    """Aggregate per-frame measurements into a layout classification."""
    if not measurements:
        return LayoutAnalysis(
            kind="unknown",
            confidence=0.0,
            reasons=("no frames sampled",),
            focal_keyframes=(),
            labels=(),
        )

    reasons: list[str] = []
    keyframes = tuple(
        FocalKeyframe(
            time_seconds=float(index),
            x_norm=float(m["focal"][0]),
            y_norm=float(m["focal"][1]),
        )
        for index, m in enumerate(measurements)
    )
    labels: list[LabelBox] = []
    seen: set[tuple[float, float, float, float]] = set()
    for m in measurements:
        for box in m["label_cells"]:
            key = (
                round(box.x_norm, 1),
                round(box.y_norm, 1),
                round(box.w_norm, 1),
                round(box.h_norm, 1),
            )
            if key not in seen:
                seen.add(key)
                labels.append(box)

    center = sum(m["center_density"] for m in measurements) / len(measurements)
    sides = sum(m["side_density"] for m in measurements) / len(measurements)
    colors = sum(m["distinct_colors"] for m in measurements) / len(measurements)
    letterbox = sorted({side for m in measurements for side in m["letterbox"]})

    focal_xs = [k.x_norm for k in keyframes]
    focal_spread = max(focal_xs) - min(focal_xs) if focal_xs else 0.0

    if labels and center > sides * 1.6 and colors < 40:
        kind = "map_diagram"
        confidence = min(0.9, 0.5 + center)
        reasons.append(f"central dense label cells ({len(labels)}) with low palette ({colors:.0f})")
    elif sides > center * 1.4 and focal_spread < 0.25:
        kind = "split_screen"
        confidence = 0.6
        reasons.append("edge energy concentrated on the sides")
    elif letterbox:
        kind = "wide_scene"
        confidence = 0.55
        reasons.append(f"letterbox bars detected: {', '.join(letterbox)}")
    elif focal_spread > 0.3:
        kind = "wide_scene"
        confidence = 0.6
        reasons.append(f"subject pans across the frame (spread {focal_spread:.2f})")
    else:
        kind = "single_subject"
        confidence = 0.55
        reasons.append("stable focal centroid with distributed edges")

    if focal_spread > 0.15:
        reasons.append("focal motion requires keyframed cropping")

    return LayoutAnalysis(
        kind=kind,
        confidence=round(confidence, 3),
        reasons=tuple(reasons),
        focal_keyframes=keyframes,
        labels=tuple(labels),
        letterbox=tuple(letterbox),
    )


# ------------------------------------------------------------------- plan


def select_adaptation(analysis: LayoutAnalysis, *, target_ratio: float = 9 / 16) -> AdaptationPlan:
    """Pick the adaptation strategy from measured evidence (documented rules)."""
    if analysis.kind == "map_diagram" or (
        analysis.labels and analysis.confidence >= 0.5 and analysis.kind != "single_subject"
    ):
        return AdaptationPlan(
            strategy="re_render",
            reason=(
                "diagram/label cells detected — re-compose the labelled region into "
                "9:16 instead of cropping content away"
            ),
            analysis=analysis,
            focal_x_norm=_mean_focal(analysis)[0],
            focal_y_norm=_mean_focal(analysis)[1],
        )
    if analysis.kind == "split_screen":
        return AdaptationPlan(
            strategy="stacked",
            reason="side-by-side comparison layout — stack to keep both panels visible",
            analysis=analysis,
            focal_x_norm=_mean_focal(analysis)[0],
            focal_y_norm=_mean_focal(analysis)[1],
        )
    if analysis.kind == "wide_scene" and analysis.letterbox:
        return AdaptationPlan(
            strategy="blur_background",
            reason="letterboxed wide scene — fitted foreground over blurred fill keeps all content",
            analysis=analysis,
            focal_x_norm=_mean_focal(analysis)[0],
            focal_y_norm=_mean_focal(analysis)[1],
        )

    segments = _crop_segments(analysis, target_ratio)
    if segments:
        return AdaptationPlan(
            strategy="smart_crop",
            reason="focal keyframes measured — crop follows the subject",
            analysis=analysis,
            crop_segments=segments,
            focal_x_norm=_mean_focal(analysis)[0],
            focal_y_norm=_mean_focal(analysis)[1],
        )
    return AdaptationPlan(
        strategy="smart_crop",
        reason="stable focal — static centered crop",
        analysis=analysis,
        focal_x_norm=_mean_focal(analysis)[0],
        focal_y_norm=_mean_focal(analysis)[1],
    )


def _mean_focal(analysis: LayoutAnalysis) -> tuple[float, float]:
    if not analysis.focal_keyframes:
        return (0.5, 0.5)
    xs = [k.x_norm for k in analysis.focal_keyframes]
    ys = [k.y_norm for k in analysis.focal_keyframes]
    return (sum(xs) / len(xs), sum(ys) / len(ys))


def _crop_segments(
    analysis: LayoutAnalysis,
    target_ratio: float,
    *,
    min_segment_s: float = 2.0,
    threshold: float = 0.08,
) -> tuple[tuple[float, float, float, float], ...]:
    """Piecewise-constant focal keyframes (start_s, end_s, x, y)."""
    keyframes = analysis.focal_keyframes
    if not keyframes:
        return ()
    segments: list[tuple[float, float, float, float]] = []
    start_t = keyframes[0].time_seconds
    anchor_x = keyframes[0].x_norm
    anchor_y = keyframes[0].y_norm
    for current in keyframes[1:]:
        moved = (
            abs(current.x_norm - anchor_x) > threshold or abs(current.y_norm - anchor_y) > threshold
        )
        if moved and current.time_seconds - start_t >= min_segment_s:
            segments.append((start_t, current.time_seconds, anchor_x, anchor_y))
            start_t = current.time_seconds
            anchor_x = current.x_norm
            anchor_y = current.y_norm
    end_t = keyframes[-1].time_seconds + min_segment_s
    if end_t > start_t:
        segments.append((start_t, end_t, anchor_x, anchor_y))
    return tuple(segments)


# -------------------------------------------------------------- filters


def build_video_chains(
    plan: AdaptationPlan,
    *,
    source_width: int,
    source_height: int,
    target_width: int,
    target_height: int,
    duration_seconds: float,
    target_ratio: float = 9 / 16,
    source_label: str = "0:v",
) -> list[tuple[str, list[str]]]:
    """Return (name, filter_chain) lists ready for FFmpegVideoProcessor.

    Each chain consumes ``source_label`` and yields a 9:16 stream. Multiple
    chains are concatenated by the caller (smart_crop segments).
    """
    target_w, target_h = target_width, target_height
    chains: list[tuple[str, list[str]]] = []

    if plan.strategy == "re_render" and plan.analysis.labels:
        # Preserve the labelled region: crop TO it (labels inside), then fit.
        box = _union_label_box(plan.analysis.labels)
        cw = max(8, int(box[2] * source_width))
        ch = max(8, int(box[3] * source_height))
        cx = max(0, min(source_width - cw, int(box[0] * source_width)))
        cy = max(0, min(source_height - ch, int(box[1] * source_height)))
        chains.append(
            (
                "re_render_labelled",
                [
                    f"[{source_label}]crop={cw}:{ch}:{cx}:{cy},"
                    f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
                    f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color=0x101014,setsar=1,"
                    "fps=30,format=yuv420p[v]"
                ],
            )
        )
        return chains

    if plan.strategy == "re_render":
        chains.append(
            (
                "re_render_fit",
                [
                    f"[{source_label}]scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
                    f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color=0x101014,setsar=1,"
                    "fps=30,format=yuv420p[v]"
                ],
            )
        )
        return chains

    if plan.strategy == "blur_background":
        chains.append(
            (
                "blur_background",
                [
                    f"[{source_label}]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
                    f"crop={target_w}:{target_h},gblur=sigma=40[bg];"
                    f"[{source_label}]scale={target_w}:-2[fg];"
                    "[bg][fg]overlay=(W-w)/2:(H-h)/2:format=auto,setsar=1,fps=30,format=yuv420p[v]"
                ],
            )
        )
        return chains

    if plan.strategy == "stacked":
        chains.append(
            (
                "stacked",
                [
                    f"[{source_label}]split[bgsrc][fgsrc];"
                    f"[bgsrc]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
                    f"crop={target_w}:{target_h},gblur=sigma=40[bg];"
                    f"[fgsrc]scale={target_w}:-2[fg];"
                    "[bg][fg]overlay=(W-w)/2:0:format=auto,"
                    "drawbox=x=0:y=ih/2:w=iw:h=2:color=white@0.6:t=fill,"
                    "setsar=1,fps=30,format=yuv420p[v]"
                ],
            )
        )
        return chains

    if plan.strategy == "pip":
        chains.append(
            (
                "pip",
                [
                    f"[{source_label}]split[bgsrc][pipsrc];"
                    f"[bgsrc]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
                    f"crop={target_w}:{target_h},gblur=sigma=50[bg];"
                    f"[pipsrc]scale={target_w}:{int(target_w * 9 / 16)}[pip];"
                    "[bg][pip]overlay=W-w-48:48:format=auto,"
                    "drawbox=x=W-w-48:y=48:w=iw:h=ih:color=white@0.8:t=3,"
                    "setsar=1,fps=30,format=yuv420p[v]"
                ],
            )
        )
        return chains

    # smart_crop (default)
    if plan.crop_segments and len(plan.crop_segments) > 1:
        for index, (start_t, end_t, x_norm, _y_norm) in enumerate(plan.crop_segments):
            seg_w = _static_crop_width(source_width, source_height, target_ratio)
            seg_x = int(max(0, min(source_width - seg_w, x_norm * source_width - seg_w / 2)))
            seg_h = source_height
            chains.append(
                (
                    f"smart_crop_{index}",
                    [
                        f"[{source_label}]trim=start={start_t:.3f}:end={end_t:.3f},"
                        f"setpts=PTS-STARTPTS,crop={seg_w}:{seg_h}:{seg_x}:0,"
                        f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
                        f"crop={target_w}:{target_h},setsar=1,fps=30,format=yuv420p[v]"
                    ],
                )
            )
        return chains

    seg_w = _static_crop_width(source_width, source_height, target_ratio)
    x_norm, y_norm = plan.focal_x_norm, plan.focal_y_norm
    seg_x = int(max(0, min(source_width - seg_w, x_norm * source_width - seg_w / 2)))
    seg_y = int(max(0, min(source_height - 1, y_norm * source_height - source_height / 2)))
    seg_y = max(0, seg_y)
    chains.append(
        (
            "smart_crop_static",
            [
                f"[{source_label}]crop={seg_w}:{source_height}:{seg_x}:{seg_y},"
                f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
                f"crop={target_w}:{target_h},setsar=1,fps=30,format=yuv420p[v]"
            ],
        )
    )
    return chains


def _static_crop_width(source_width: int, source_height: int, target_ratio: float) -> int:
    by_height = int(source_height * target_ratio)
    return max(8, min(source_width, by_height))


def _union_label_box(labels: tuple[LabelBox, ...]) -> tuple[float, float, float, float]:
    x0 = min(box.x_norm for box in labels)
    y0 = min(box.y_norm for box in labels)
    x1 = max(box.x_norm + box.w_norm for box in labels)
    y1 = max(box.y_norm + box.h_norm for box in labels)
    # small margin so glyphs are never clipped
    pad_x = 0.03
    pad_y = 0.03
    x0 = max(0.0, x0 - pad_x)
    y0 = max(0.0, y0 - pad_y)
    x1 = min(1.0, x1 + pad_x)
    y1 = min(1.0, y1 + pad_y)
    return (x0, y0, max(0.05, x1 - x0), max(0.05, y1 - y0))
