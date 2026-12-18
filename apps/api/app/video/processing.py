"""Deterministic FFmpeg rendering engine for Phase 7 documentary assembly.

Compiles a validated :class:`~app.video.timeline.CompiledRenderPlan` into
argument arrays and controlled filter graphs. No shell strings and no
AI-generated command text ever reach the executable.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.reference.captions import PHRASE_CHARS, PHRASE_WORDS, rechunk_srt, sentence_srt
from app.reference.captions import force_style as caption_force_style
from app.video.timeline import (
    ClipSpec,
    CompiledRenderPlan,
    frames_to_seconds,
)

logger = logging.getLogger(__name__)


class VideoProcessingError(RuntimeError):
    pass


class VideoProcessCancelled(VideoProcessingError):
    pass


@dataclass
class RenderProfileSpec:
    """Portable render profile (from VideoRenderProfile or inline config)."""

    key: str = "youtube_1080p"
    name: str = "YouTube 1080p"
    scope: str = "final"
    width: int = 1920
    height: int = 1080
    fps_num: int = 30
    fps_den: int = 1
    video_codec: str = "libx264"
    audio_codec: str = "aac"
    container: str = "mp4"
    pixel_format: str = "yuv420p"
    video_bitrate_kbps: int | None = None
    crf: int | None = 20
    preset: str = "medium"
    burn_subtitles: bool = False
    audio_bitrate_kbps: int = 192
    settings: dict[str, Any] = field(default_factory=dict)

    @property
    def fps(self) -> float:
        return self.fps_num / self.fps_den

    @classmethod
    def from_row(cls, row: Any) -> RenderProfileSpec:
        return cls(
            key=str(row.key),
            name=str(row.name),
            scope=str(row.scope),
            width=int(row.width),
            height=int(row.height),
            fps_num=int(row.fps_num),
            fps_den=int(row.fps_den),
            video_codec=str(row.video_codec),
            audio_codec=str(row.audio_codec),
            container=str(row.container),
            pixel_format=str(row.pixel_format),
            video_bitrate_kbps=row.video_bitrate_kbps,
            crf=row.crf,
            preset=str(row.preset),
            burn_subtitles=bool((row.profile_settings or {}).get("burn_subtitles")),
            audio_bitrate_kbps=int((row.profile_settings or {}).get("audio_bitrate_kbps", 192)),
            settings=dict(row.profile_settings or {}),
        )


# xfade transition mapping (validated against the installed FFmpeg build)
_XFADE_TRANSITIONS = {
    "dissolve": "dissolve",
    "fade_to_black": "fade",
    "fade_from_black": "fade",
    "wipe_left": "wipeleft",
    "wipe_right": "wiperight",
    "wipe_up": "wipeup",
    "wipe_down": "wipedown",
}

_POSITION_EXPRESSIONS = {
    "bottom_center": ("(w-text_w)/2", "h-text_h-60"),
    "bottom_left": ("60", "h-text_h-60"),
    "bottom_right": ("w-text_w-60", "h-text_h-60"),
    "top_center": ("(w-text_w)/2", "50"),
    "top_left": ("60", "50"),
    "top_right": ("w-text_w-60", "50"),
    "center": ("(w-text_w)/2", "(h-text_h)/2"),
}


def _fmt(value: float) -> str:
    """Format seconds for filter arguments with stable precision."""
    return f"{value:.6f}".rstrip("0").rstrip(".") or "0"


class FFmpegVideoProcessor:
    """Bounded FFmpeg/FFprobe wrapper: probe, render, validate, inspect."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.executable = self._resolve_executable(settings.video_ffmpeg_executable)
        self.ffprobe_executable = self._resolve_ffprobe(settings.video_ffprobe_executable)
        self.font_file = self._resolve_font(settings.video_font_file)

    # ------------------------------------------------------------ resolution
    @staticmethod
    def _resolve_executable(configured: str) -> str | None:
        resolved = shutil.which(configured)
        if resolved:
            return resolved
        if configured and Path(configured).is_file():
            return str(Path(configured).resolve())
        try:
            import imageio_ffmpeg

            bundled = imageio_ffmpeg.get_ffmpeg_exe()
            return bundled if Path(bundled).is_file() else None
        except (ImportError, RuntimeError):
            return None

    @staticmethod
    def _resolve_ffprobe(configured: str) -> str | None:
        resolved = shutil.which(configured)
        if resolved:
            return resolved
        if configured and Path(configured).is_file():
            return str(Path(configured).resolve())
        # Workspace-local static ffprobe (scripts/setup-ffprobe.sh) for sandboxes
        # where system packages cannot be installed.
        candidates = [Path.cwd() / ".data" / "bin" / "ffprobe"]
        # processing.py lives at <repo>/apps/api/app/video/ -> repo root is parents[4]
        here = Path(__file__).resolve()
        for ancestor in [here.parents[i] for i in range(3, min(6, len(here.parents)))]:
            candidates.append(ancestor / ".data" / "bin" / "ffprobe")
        for candidate in candidates:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
        return None

    @staticmethod
    def _resolve_font(configured: str) -> str | None:
        if configured and Path(configured).is_file():
            return str(Path(configured).resolve())
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
        for candidate in candidates:
            if Path(candidate).is_file():
                return candidate
        return None

    @property
    def available(self) -> bool:
        return self.executable is not None

    @property
    def probe_available(self) -> bool:
        return self.ffprobe_executable is not None

    def capabilities(self) -> dict[str, Any]:
        return {
            "ffmpeg": bool(self.executable),
            "ffmpeg_binary": Path(self.executable).name if self.executable else None,
            "ffprobe": bool(self.ffprobe_executable),
            "font_file": self.font_file,
            "libx264": self._has_encoder("libx264"),
            "libx265": self._has_encoder("libx265"),
            "aac": self._has_encoder("aac"),
            "mov_text": self._has_encoder("mov_text"),
            "prores_ks": self._has_encoder("prores_ks"),
            "xfade": self._has_filter("xfade"),
            "zoompan": self._has_filter("zoompan"),
            "drawtext": self._has_filter("drawtext"),
            "subtitles": self._has_filter("subtitles"),
            "faststart_supported": True,
        }

    def _require_ffmpeg(self) -> str:
        if not self.executable:
            raise VideoProcessingError(
                "FFmpeg is unavailable. Install FFmpeg or add the imageio-ffmpeg extra."
            )
        return self.executable

    def _require_ffprobe(self) -> str:
        if not self.ffprobe_executable:
            raise VideoProcessingError(
                "FFprobe is unavailable. Install FFmpeg/FFprobe or run scripts/setup-ffprobe.sh."
            )
        return self.ffprobe_executable

    def _has_filter(self, name: str) -> bool:
        if not self.executable:
            return False
        try:
            result = subprocess.run(
                [self.executable, "-hide_banner", "-filters"],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return bool(re.search(rf"\s{re.escape(name)}\s", result.stdout))

    def _has_encoder(self, name: str) -> bool:
        if not self.executable:
            return False
        try:
            result = subprocess.run(
                [self.executable, "-hide_banner", "-encoders"],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return name in result.stdout

    # ----------------------------------------------------------- primitives
    def _stop_process(self, process: subprocess.Popen[Any]) -> None:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass

    def _run(
        self,
        command: list[str],
        *,
        timeout_seconds: float,
        cancellation_event: Any | None = None,
        progress: Callable[[float], None] | None = None,
        expected_duration_seconds: float | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                start_new_session=os.name == "posix",
            )
        except OSError as exc:
            raise VideoProcessingError(f"FFmpeg could not start ({type(exc).__name__}).") from None

        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        stdout_lock = threading.Lock()

        def _drain(stream: Any, chunks: list[bytes]) -> None:
            while True:
                chunk = stream.read(8192)
                if not chunk:
                    break
                if stream is process.stdout:
                    with stdout_lock:
                        chunks.append(chunk)
                else:
                    chunks.append(chunk)

        threads = [
            threading.Thread(target=_drain, args=(process.stdout, stdout_chunks), daemon=True),
            threading.Thread(target=_drain, args=(process.stderr, stderr_chunks), daemon=True),
        ]
        for thread in threads:
            thread.start()

        deadline = time.monotonic() + timeout_seconds
        last_reported = 0.0
        try:
            while process.poll() is None:
                if cancellation_event is not None and cancellation_event.is_set():
                    self._stop_process(process)
                    process.wait()
                    raise VideoProcessCancelled("The render was cancelled by the operator.")
                if time.monotonic() > deadline:
                    self._stop_process(process)
                    process.wait()
                    raise VideoProcessingError("FFmpeg exceeded the configured render timeout.")
                if progress is not None and expected_duration_seconds:
                    with stdout_lock:
                        tail = b"".join(stdout_chunks[-4:])
                    value = self._progress_from_stdout(tail, expected_duration_seconds)
                    if value > last_reported:
                        last_reported = value
                        progress(value)
                time.sleep(0.1)
            for thread in threads:
                thread.join(timeout=5)
        finally:
            if process.poll() is None:
                self._stop_process(process)
                process.wait()

        stdout = b"".join(stdout_chunks)
        stderr = b"".join(stderr_chunks)
        result = subprocess.CompletedProcess(command, process.returncode or 0, stdout, stderr)
        if result.returncode != 0:
            message = stderr.decode("utf-8", "replace")[-1500:]
            raise VideoProcessingError(
                f"FFmpeg exited with code {result.returncode}: {message.strip()}"
            )
        if progress is not None:
            progress(1.0)
        return result

    @staticmethod
    def _progress_from_stdout(buffer: bytes, expected_duration_seconds: float) -> float:
        text = buffer.decode("utf-8", "replace")
        seconds: float | None = None
        match = re.search(r"out_time_us=(\d+)", text)
        if match:
            seconds = int(match.group(1)) / 1_000_000
        if seconds is None:
            match = re.search(r"out_time=(\d+):(\d+):(\d+\.?\d*)", text)
            if match:
                seconds = (
                    int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))
                )
        if seconds is None:
            match = re.search(r"out_time_ms=(\d+)", text)
            if match:
                # FFmpeg historically reports microseconds under out_time_ms.
                seconds = int(match.group(1)) / 1_000_000
        if seconds is None or expected_duration_seconds <= 0:
            return 0.0
        return max(0.0, min(1.0, seconds / expected_duration_seconds))

    # ---------------------------------------------------------------- probe
    def probe(self, path: str | Path, *, timeout_seconds: float = 30) -> dict[str, Any]:
        source = Path(path)
        if not source.is_file() or source.stat().st_size == 0:
            raise VideoProcessingError("The media input is missing or empty.")
        ffprobe = self._require_ffprobe()
        command = [
            ffprobe,
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(source),
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, timeout=timeout_seconds, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise VideoProcessingError(f"FFprobe failed ({type(exc).__name__}).") from None
        if result.returncode != 0:
            message = result.stderr.decode("utf-8", "replace")[-800:]
            raise VideoProcessingError(f"FFprobe could not read the file: {message.strip()}")
        try:
            data = json.loads(result.stdout or b"{}")
        except json.JSONDecodeError:
            raise VideoProcessingError("FFprobe returned invalid JSON.") from None
        streams = data.get("streams") or []
        fmt = data.get("format") or {}
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
        fps: float | None = None
        if video and video.get("avg_frame_rate") not in (None, "0/0"):
            num, _, den = str(video["avg_frame_rate"]).partition("/")
            try:
                fps = float(num) / float(den or 1)
            except (ValueError, ZeroDivisionError):
                fps = None
        duration = fmt.get("duration")
        if duration is None and video:
            duration = video.get("duration")
        if duration is None and audio:
            duration = audio.get("duration")
        return {
            "path": str(source),
            "size_bytes": source.stat().st_size,
            "duration_seconds": float(duration) if duration is not None else None,
            "format_name": fmt.get("format_name"),
            "bit_rate": int(fmt["bit_rate"]) if fmt.get("bit_rate") else None,
            "video": {
                "codec": video.get("codec_name"),
                "width": video.get("width"),
                "height": video.get("height"),
                "fps": fps,
                "pix_fmt": video.get("pix_fmt"),
                "sample_aspect_ratio": video.get("sample_aspect_ratio"),
                "display_aspect_ratio": video.get("display_aspect_ratio"),
                "nb_frames": int(video["nb_frames"]) if video.get("nb_frames") else None,
                "duration_seconds": float(video["duration"])
                if video.get("duration") not in (None, "N/A")
                else None,
            }
            if video
            else None,
            "audio": {
                "codec": audio.get("codec_name"),
                "sample_rate": int(audio["sample_rate"]) if audio.get("sample_rate") else None,
                "channels": audio.get("channels"),
                "channel_layout": audio.get("channel_layout"),
                "duration_seconds": float(audio["duration"])
                if audio.get("duration") not in (None, "N/A")
                else None,
            }
            if audio
            else None,
            "raw": data,
        }

    def decode_check(self, path: str | Path, *, timeout_seconds: float = 600) -> dict[str, Any]:
        """Decode the entire file to null; any decoder error fails validation."""
        executable = self._require_ffmpeg()
        command = [
            executable,
            "-v",
            "error",
            "-xerror",
            "-i",
            str(path),
            "-f",
            "null",
            "-",
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, timeout=timeout_seconds, check=False
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "errors": ["Decode check timed out."]}
        except OSError as exc:
            return {
                "ok": False,
                "errors": [f"Decode check could not start ({type(exc).__name__})."],
            }
        stderr = result.stderr.decode("utf-8", "replace")
        errors = [line for line in stderr.splitlines() if line.strip()][:20]
        return {"ok": result.returncode == 0 and not errors, "errors": errors}

    # ------------------------------------------------------- render pipeline
    def render_plan(
        self,
        plan: CompiledRenderPlan,
        *,
        output_path: Path,
        profile: RenderProfileSpec,
        work_dir: Path,
        title: str = "",
        subtitle_path: Path | None = None,
        progress: Callable[[float], None] | None = None,
        cancellation_event: Any | None = None,
    ) -> dict[str, Any]:
        """Execute a compiled render plan and return a validation report."""
        if not plan.renderable:
            codes = ", ".join(f.code for f in plan.critical_findings)
            raise VideoProcessingError(f"Timeline has critical findings: {codes}")
        executable = self._require_ffmpeg()
        if plan.duration_seconds > self.settings.video_max_render_seconds:
            raise VideoProcessingError(
                f"Timeline duration exceeds the configured limit of "
                f"{self.settings.video_max_render_seconds}s."
            )
        work_dir.mkdir(parents=True, exist_ok=True)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fitted = self._verify_source_durations(plan)

        inputs: list[str] = []
        filter_parts: list[str] = []
        input_index = 0
        video_input_indices: list[int] = []

        # --- main video segments ------------------------------------------
        for clip in plan.video_segments:
            seg_input, seg_chain, next_index = self._segment_source(
                clip, input_index, plan, work_dir
            )
            inputs.extend(seg_input)
            filter_parts.append(seg_chain)
            video_input_indices.append(input_index)
            input_index = next_index

        if not video_input_indices:
            raise VideoProcessingError("Render plan contains no video segments.")

        # first-clip fade from black
        first_clip = plan.video_segments[0]
        chain_label = f"v{video_input_indices[0]}"
        trans_in = first_clip.transition_in or {}
        if (
            str(trans_in.get("kind")) == "fade_from_black"
            and int(trans_in.get("duration_frames") or 0) > 0
        ):
            fade_s = _fmt(
                frames_to_seconds(int(trans_in["duration_frames"]), plan.fps_num, plan.fps_den)
            )
            filter_parts.append(f"[{chain_label}]fade=t=in:st=0:d={fade_s}[vf0]")
            chain_label = "vf0"

        # --- boundaries (concat cuts / xfade dissolves) --------------------
        for boundary_index, boundary in enumerate(plan.video_boundaries):
            next_index_value = video_input_indices[boundary_index + 1]
            kind = str(boundary.get("kind") or "cut")
            duration_frames = int(boundary.get("duration_frames") or 0)
            next_label = f"v{next_index_value}"
            out_label = f"xb{boundary_index}"
            if kind == "cut" or duration_frames <= 0:
                filter_parts.append(f"[{chain_label}][{next_label}]concat=n=2:v=1:a=0[{out_label}]")
            else:
                xfade_kind = _XFADE_TRANSITIONS.get(kind)
                if xfade_kind is None:
                    raise VideoProcessingError(f"Unsupported transition kind '{kind}'.")
                offset_s = _fmt(
                    frames_to_seconds(int(boundary["timeline_frame"]), plan.fps_num, plan.fps_den)
                )
                duration_s = _fmt(frames_to_seconds(duration_frames, plan.fps_num, plan.fps_den))
                filter_parts.append(
                    f"[{chain_label}][{next_label}]xfade=transition={xfade_kind}"
                    f":duration={duration_s}:offset={offset_s}[{out_label}]"
                )
            chain_label = out_label

        # The picture always runs the full programme. If the clips end before the
        # narration, captions or chapters do, the last frame stays up to the end, so a
        # short picture track can never fail the finished render.
        picture_end = max(clip.end_frame for clip in plan.video_segments)
        short_frames = plan.duration_frames - picture_end
        if short_frames > 0:
            filter_parts.append(
                # fps first: a still's zoom leaves timestamps tpad cannot count from.
                f"[{chain_label}]fps={plan.fps_num}/{plan.fps_den},"
                f"tpad=stop_mode=clone:stop_duration="
                f"{_fmt(frames_to_seconds(short_frames, plan.fps_num, plan.fps_den) + 1.0)},"
                f"trim=duration={_fmt(plan.duration_seconds)},setpts=PTS-STARTPTS[vfull]"
            )
            chain_label = "vfull"
            logger.warning(
                "video_picture_extended: last frame held %.2fs to reach the programme end",
                frames_to_seconds(short_frames, plan.fps_num, plan.fps_den),
            )

        # last-clip fade to black
        last_clip = plan.video_segments[-1]
        trans_out = last_clip.transition_out or {}
        if (
            str(trans_out.get("kind")) == "fade_to_black"
            and int(trans_out.get("duration_frames") or 0) > 0
        ):
            fade_frames = int(trans_out["duration_frames"])
            fade_s = _fmt(frames_to_seconds(fade_frames, plan.fps_num, plan.fps_den))
            start_s = _fmt(
                frames_to_seconds(
                    max(0, max(last_clip.end_frame, plan.duration_frames) - fade_frames),
                    plan.fps_num,
                    plan.fps_den,
                )
            )
            filter_parts.append(f"[{chain_label}]fade=t=out:st={start_s}:d={fade_s}[vfend]")
            chain_label = "vfend"

        # --- image overlays -------------------------------------------------
        for clip in plan.image_overlay_clips:
            if not clip.source_uri or not Path(clip.source_uri).is_file():
                continue
            start_s = _fmt(frames_to_seconds(clip.start_frame, plan.fps_num, plan.fps_den))
            end_s = _fmt(frames_to_seconds(clip.end_frame, plan.fps_num, plan.fps_den))
            inputs.extend(["-loop", "1", "-t", end_s, "-i", clip.source_uri])
            image_index = input_index
            input_index += 1
            x_expr, y_expr = self._overlay_position(clip, plan)
            filter_parts.append(
                f"[{chain_label}][{image_index}:v]overlay=x='{x_expr}':y='{y_expr}'"
                f":enable='between(t,{start_s},{end_s})':eof_action=pass[ov{image_index}]"
            )
            chain_label = f"ov{image_index}"

        # --- text graphics (drawtext) --------------------------------------
        text_node_index = 0
        if not self.font_file and plan.overlay_clips:
            raise VideoProcessingError("No font file is available for on-screen text rendering.")
        for clip in plan.overlay_clips:
            if clip.source_kind == "image":
                continue
            text = str(clip.metadata.get("text") or clip.label or "").strip()
            if not text:
                continue
            text_file = work_dir / f"text-{uuid.uuid4().hex}.txt"
            text_file.write_text(text, encoding="utf-8")
            start_s = _fmt(frames_to_seconds(clip.start_frame, plan.fps_num, plan.fps_den))
            end_s = _fmt(frames_to_seconds(clip.end_frame, plan.fps_num, plan.fps_den))
            font_scale = float(clip.metadata.get("font_scale") or 0.05)
            font_size = max(14, int(plan.height * font_scale))
            position = str(clip.metadata.get("position") or "bottom_center")
            x_expr, y_expr = _POSITION_EXPRESSIONS.get(
                position, _POSITION_EXPRESSIONS["bottom_center"]
            )
            text_node_index += 1
            filter_parts.append(
                f"[{chain_label}]drawtext=fontfile={self.font_file}"
                f":textfile={text_file}:fontsize={font_size}"
                f":fontcolor={self._safe_color(str(clip.metadata.get('color') or 'white'))}"
                f":borderw=2:bordercolor=black@0.55"
                f":x='{x_expr}':y='{y_expr}'"
                f":enable='between(t,{start_s},{end_s})'[tx{text_node_index}]"
            )
            chain_label = f"tx{text_node_index}"

        # --- optional burned subtitles -------------------------------------
        burn = bool(profile.burn_subtitles or self.settings.video_burn_subtitles)
        if subtitle_path is not None and burn:
            if not self._has_filter("subtitles"):
                raise VideoProcessingError("FFmpeg subtitles filter is unavailable.")
            # Captions are short phrases low in the frame, a few words at a time. A
            # profile may still ask for whole sentences (``mode: sentence``).
            caption_style = dict(profile.settings.get("caption_style") or {})
            if subtitle_path.is_file():
                source = subtitle_path.read_text(encoding="utf-8")
                if str(caption_style.get("mode") or "phrase") != "sentence":
                    recut = rechunk_srt(
                        source,
                        min(max(int(caption_style.get("max_words") or PHRASE_WORDS), 2), 6),
                        str(caption_style.get("case") or "sentence"),
                        max_chars=PHRASE_CHARS,
                    )
                else:
                    recut = sentence_srt(source, int(caption_style.get("sentence_max_words") or 14))
                chunked = work_dir / "captions-burn.srt"
                chunked.write_text(recut, encoding="utf-8")
                subtitle_path = chunked
            filter_parts.append(
                f"[{chain_label}]subtitles={subtitle_path}:"
                f"force_style='{caption_force_style(caption_style)}'[vsub]"
            )
            chain_label = "vsub"

        # --- final video formatting ----------------------------------------
        filter_parts.append(
            f"[{chain_label}]scale={profile.width}:{profile.height}:"
            f"force_original_aspect_ratio=decrease,"
            f"pad={profile.width}:{profile.height}:(ow-iw)/2:(oh-ih)/2,"
            f"setsar=1,fps={profile.fps_num}/{profile.fps_den},"
            f"format={profile.pixel_format},settb=AVTB[vfinal]"
        )

        # --- audio ------------------------------------------------------------
        audio_labels: list[str] = []
        for clip in plan.audio_clips:
            if not clip.source_uri or not Path(clip.source_uri).is_file():
                continue
            audio_index = input_index
            input_index += 1
            if (clip.metadata or {}).get("loop"):
                inputs.extend(["-stream_loop", "-1", "-i", clip.source_uri])
            else:
                inputs.extend(["-i", clip.source_uri])
            source_in = frames_to_seconds(clip.source_in_frame, plan.fps_num, plan.fps_den)
            source_out = frames_to_seconds(clip.source_out_frame, plan.fps_num, plan.fps_den)
            duration = frames_to_seconds(clip.duration_frames, plan.fps_num, plan.fps_den)
            delay_ms = max(
                0,
                int(round(frames_to_seconds(clip.start_frame, plan.fps_num, plan.fps_den) * 1000)),
            )
            gain = clip.audio_gain_db
            fade_in = max(0, clip.audio_fade_in_ms) / 1000.0
            fade_out = max(0, clip.audio_fade_out_ms) / 1000.0
            chain = (
                f"[{audio_index}:a]atrim=start={_fmt(source_in)}:end={_fmt(source_out)},"
                f"asetpts=PTS-STARTPTS,"
                f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"volume={_fmt(gain)}dB"
            )
            if fade_in > 0:
                chain += f",afade=t=in:st=0:d={_fmt(min(fade_in, duration))}"
            if fade_out > 0 and duration > 0.01:
                chain += (
                    f",afade=t=out:st={_fmt(max(0.0, duration - fade_out))}"
                    f":d={_fmt(min(fade_out, duration))}"
                )
            source_duration = max(0.0, source_out - source_in)
            chain += (
                f",apad=whole_dur={_fmt(source_duration)},adelay={delay_ms}:all=1[a{audio_index}]"
            )
            filter_parts.append(chain)
            audio_labels.append(f"a{audio_index}")

        if audio_labels:
            mix_inputs = "".join(f"[{label}]" for label in audio_labels)
            filter_parts.append(
                f"{mix_inputs}amix=inputs={len(audio_labels)}:normalize=0:duration=longest[aout]"
            )
            filter_parts.append(
                f"[aout]atrim=0:{_fmt(plan.duration_seconds)},"
                f"asetpts=PTS-STARTPTS,"
                # Streaming loudness with a true-peak ceiling, so narration, music and
                # effects leave at one level and nothing clips.
                f"loudnorm=I={_fmt(float(profile.settings.get('loudness_lufs', -14.0)))}"
                f":TP=-1.5:LRA=11,"
                f"aresample=48000,alimiter=limit=0.84:level=disabled,"
                f"apad=whole_dur={_fmt(plan.duration_seconds)}[afinal]"
            )
        else:
            filter_parts.append(
                f"anullsrc=r=48000:cl=stereo,atrim=0:{_fmt(plan.duration_seconds)},"
                f"asetpts=PTS-STARTPTS[afinal]"
            )

        filter_graph = ";".join(filter_parts)

        command = [executable, "-hide_banner", "-nostdin", "-y"]
        command.extend(inputs)
        command.extend(
            [
                "-filter_complex",
                filter_graph,
                "-map",
                "[vfinal]",
                "-map",
                "[afinal]",
            ]
        )
        command.extend(self._video_encode_args(profile, plan))
        if title:
            command.extend(["-metadata", f"title={title}"])
        command.extend(
            [
                "-progress",
                "pipe:1",
                "-nostats",
                "-movflags",
                "+faststart",
                str(output_path),
            ]
        )

        started = time.monotonic()
        self._run(
            command,
            timeout_seconds=self.settings.video_render_timeout_seconds,
            cancellation_event=cancellation_event,
            progress=progress,
            expected_duration_seconds=plan.duration_seconds,
        )
        if not output_path.is_file() or output_path.stat().st_size == 0:
            raise VideoProcessingError("FFmpeg did not produce a video file.")
        loudness = None
        if audio_labels:
            loudness = self._settle_loudness(
                executable, output_path, float(profile.settings.get("loudness_lufs", -14.0))
            )

        report = self.validate_output(
            output_path,
            expect={
                "width": profile.width,
                "height": profile.height,
                "fps": profile.fps,
                "duration_seconds": plan.duration_seconds,
                "duration_tolerance_seconds": 1.0,
            },
        )
        report["render_seconds"] = round(time.monotonic() - started, 3)
        if fitted:
            report["fitted_sources"] = fitted[:20]
        if loudness:
            report["loudness"] = loudness
        report["encoder"] = {
            "video_codec": profile.video_codec,
            "audio_codec": profile.audio_codec,
            "crf": profile.crf,
            "preset": profile.preset,
            "pixel_format": profile.pixel_format,
        }
        if not report["ok"]:
            raise VideoProcessingError(
                "Rendered output failed validation: " + "; ".join(report.get("errors", [])[:5])
            )
        return report

    @staticmethod
    def _measure_loudness(executable: str, path: Path) -> tuple[float, float] | None:
        """Integrated loudness (LUFS) and true peak (dBTP) of a finished file."""
        try:
            done = subprocess.run(  # noqa: S603
                [
                    executable,
                    "-hide_banner",
                    "-nostdin",
                    "-i",
                    str(path),
                    "-vn",
                    "-af",
                    "loudnorm=print_format=json",
                    "-f",
                    "null",
                    "-",
                ],  # fmt: skip
                capture_output=True,
                text=True,
                timeout=900,
                check=False,
            )
            found = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", done.stderr or "")
            if not found:
                return None
            data = json.loads(found.group(0))
            level, peak = float(data["input_i"]), float(data["input_tp"])
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return None
        if level != level or level in (float("inf"), float("-inf")):
            return None
        return level, peak

    def _settle_loudness(
        self, executable: str, output_path: Path, target: float
    ) -> dict[str, Any] | None:
        """Bring the finished master onto its loudness target.

        The streaming normaliser in the render follows the programme as it goes, so a
        film with deliberate silences can leave up to a few LU off target. This measures
        the real file and applies one fixed gain (picture untouched), with a limiter
        holding the peaks when the gain would push them past -1 dBTP.
        """
        measured = self._measure_loudness(executable, output_path)
        if measured is None:
            return None
        level, peak = measured
        gain = max(-12.0, min(target - level, 6.0))
        # Gain past the peak headroom is caught by a limiter rather than given up.
        limiter = ",alimiter=limit=0.89:level=disabled" if gain > -1.0 - peak else ""
        result: dict[str, Any] = {
            "target_lufs": target,
            "measured_lufs": round(level, 2),
            "true_peak_dbtp": round(peak, 2),
            "gain_db": 0.0,
        }
        if abs(target - level) <= 0.4 or abs(gain) < 0.2:
            return result
        fixed = output_path.with_name(f"{output_path.stem}.level{output_path.suffix}")
        try:
            subprocess.run(  # noqa: S603
                [
                    executable,
                    "-hide_banner",
                    "-nostdin",
                    "-y",
                    "-i",
                    str(output_path),
                    "-map",
                    "0",
                    "-c:v",
                    "copy",
                    "-af",
                    f"volume={gain:.2f}dB{limiter}",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-movflags",
                    "+faststart",
                    str(fixed),
                ],  # fmt: skip
                capture_output=True,
                timeout=900,
                check=True,
            )
            after = self._measure_loudness(executable, fixed)
            if after is None or not fixed.is_file() or fixed.stat().st_size == 0:
                raise OSError("level pass produced nothing")
            fixed.replace(output_path)
            result.update(
                {
                    "gain_db": round(gain, 2),
                    "measured_lufs": round(after[0], 2),
                    "true_peak_dbtp": round(after[1], 2),
                }
            )
        except (OSError, subprocess.SubprocessError):
            fixed.unlink(missing_ok=True)
        return result

    def _segment_source(
        self,
        clip: ClipSpec,
        input_index: int,
        plan: CompiledRenderPlan,
        work_dir: Path,
    ) -> tuple[list[str], str, int]:
        """Build input args + preprocessing filter for one main-track clip."""
        width, height = plan.width, plan.height
        fps = f"{plan.fps_num}/{plan.fps_den}"
        duration_s = frames_to_seconds(clip.duration_frames, plan.fps_num, plan.fps_den)
        source_in = frames_to_seconds(clip.source_in_frame, plan.fps_num, plan.fps_den)
        source_out = frames_to_seconds(clip.source_out_frame, plan.fps_num, plan.fps_den)
        label = f"v{input_index}"

        if clip.source_kind in {"image", "still"}:
            motion = str(clip.transform.get("motion") or "static")
            if motion == "static":
                inputs = ["-loop", "1", "-t", _fmt(duration_s), "-i", clip.source_uri]
                chain = (
                    f"[{input_index}:v]scale={width}:{height}:"
                    f"force_original_aspect_ratio=increase,"
                    f"crop={width}:{height},setsar=1,fps={fps},"
                    f"format=yuv420p,settb=AVTB[{label}]"
                )
                return inputs, chain, input_index + 1
            # cinematic movement: zoompan on a single still frame
            upscale_w = width * 2
            upscale_h = height * 2
            total_frames = max(1, clip.duration_frames)
            intensity = float(clip.transform.get("intensity") or 1.0)
            if motion in {"zoom_in", "zoom_out"}:
                step = (0.10 * intensity) / total_frames
                if motion == "zoom_in":
                    z_expr = f"min(1+{step:.8f}*on,1.10)"
                else:
                    z_expr = f"max(1.10-{step:.8f}*on,1.0)"
                x_expr, y_expr = "(iw-iw/zoom)/2", "(ih-ih/zoom)/2"
            elif motion in {"pan_left", "pan_right", "pan_up", "pan_down"}:
                z_expr = f"{1.0 + 0.08 * intensity:.4f}"
                if motion == "pan_left":
                    x_expr = f"(iw-iw/zoom)*(1-on/{total_frames})"
                    y_expr = "(ih-ih/zoom)/2"
                elif motion == "pan_right":
                    x_expr = f"(iw-iw/zoom)*(on/{total_frames})"
                    y_expr = "(ih-ih/zoom)/2"
                elif motion == "pan_up":
                    x_expr = "(iw-iw/zoom)/2"
                    y_expr = f"(ih-ih/zoom)*(1-on/{total_frames})"
                else:
                    x_expr = "(iw-iw/zoom)/2"
                    y_expr = f"(ih-ih/zoom)*(on/{total_frames})"
            else:
                z_expr, x_expr, y_expr = "1", "(iw-iw/zoom)/2", "(ih-ih/zoom)/2"
            inputs = ["-i", clip.source_uri]
            chain = (
                f"[{input_index}:v]scale={upscale_w}:{upscale_h}:"
                f"force_original_aspect_ratio=increase,"
                f"crop={upscale_w}:{upscale_h},"
                f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}'"
                f":d={total_frames}:s={width}x{height}:fps={plan.fps_num}/{plan.fps_den},"
                f"setsar=1,format=yuv420p,settb=AVTB[{label}]"
            )
            return inputs, chain, input_index + 1

        # moving video sources; short animated cards loop to fill their slot
        rate = clip.playback_rate if clip.playback_rate > 0 else 1.0
        inputs = (
            ["-stream_loop", "-1", "-i", clip.source_uri]
            if clip.metadata.get("loop")
            else ["-i", clip.source_uri]
        )
        # a scene film shorter than its slot holds its last frame instead of going black
        hold = "tpad=stop_mode=clone:stop_duration=600," if clip.metadata.get("hold") else ""
        chain = (
            f"[{input_index}:v]trim=start={_fmt(source_in)}:end={_fmt(source_out)},"
            f"setpts=(PTS-STARTPTS)/{rate:.6f},{hold}"
            f"trim=duration={_fmt(duration_s)},setpts=PTS-STARTPTS,"
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
            f"setsar=1,fps={fps},format=yuv420p,settb=AVTB[{label}]"
        )
        return inputs, chain, input_index + 1

    @staticmethod
    def _overlay_position(clip: ClipSpec, plan: CompiledRenderPlan) -> tuple[str, str]:
        position = str(clip.transform.get("position") or "bottom_center")
        margin_x = int(clip.transform.get("margin_x") or 60)
        margin_y = int(clip.transform.get("margin_y") or 60)
        mapping = {
            "top_left": (str(margin_x), str(margin_y)),
            "top_center": ("(w-overlay_w)/2", str(margin_y)),
            "top_right": (f"w-overlay_w-{margin_x}", str(margin_y)),
            "bottom_left": (str(margin_x), f"h-overlay_h-{margin_y}"),
            "bottom_center": ("(w-overlay_w)/2", f"h-overlay_h-{margin_y}"),
            "bottom_right": (f"w-overlay_w-{margin_x}", f"h-overlay_h-{margin_y}"),
            "center": ("(w-overlay_w)/2", "(h-overlay_h)/2"),
        }
        return mapping.get(position, mapping["bottom_center"])

    @staticmethod
    def _safe_color(value: str) -> str:
        if re.fullmatch(r"[A-Za-z0-9]+", value):
            return value
        if re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            return value
        return "white"

    @staticmethod
    def _video_encode_args(profile: RenderProfileSpec, plan: CompiledRenderPlan) -> list[str]:
        args: list[str] = ["-c:v", profile.video_codec]
        if profile.video_codec in {"libx264", "libx265"}:
            args.extend(["-preset", profile.preset or "medium"])
            if profile.video_bitrate_kbps:
                args.extend(
                    [
                        "-b:v",
                        f"{profile.video_bitrate_kbps}k",
                        "-maxrate",
                        f"{int(profile.video_bitrate_kbps * 1.5)}k",
                        "-bufsize",
                        f"{profile.video_bitrate_kbps}k",
                    ]
                )
            else:
                args.extend(["-crf", str(profile.crf if profile.crf is not None else 20)])
            args.extend(["-profile:v", "high"])
        args.extend(["-pix_fmt", profile.pixel_format])
        gop = max(2, int(round(plan.fps)) * 2)
        args.extend(["-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0"])
        args.extend(
            [
                "-c:a",
                profile.audio_codec,
                "-b:a",
                f"{profile.audio_bitrate_kbps}k",
                "-ar",
                "48000",
                "-ac",
                "2",
            ]
        )
        return args

    def _verify_source_durations(self, plan: CompiledRenderPlan) -> list[str]:
        """Fit every clip to the media it actually has, instead of failing the render.

        Durations recorded at import time (provider metadata, VBR estimates, a 2 s guess
        for an unknown effect) can be a little longer than the file. A render used to stop
        with "Source media too short" on the first such clip. Now a moving picture that
        runs out holds its last frame, a music or ambience bed loops, and any other sound
        simply ends early (silence pads the rest). Each fix is reported, not hidden.
        """
        if not self.probe_available:
            return []
        cache: dict[str, dict[str, Any]] = {}
        notes: list[str] = []
        moving = {id(clip) for clip in plan.video_segments}
        for clip in [*plan.video_segments, *plan.audio_clips]:
            if clip.source_kind in {"image", "still"} or not clip.source_uri:
                continue
            meta = getattr(clip, "metadata", None)
            if meta is None:
                meta = {}
                clip.metadata = meta
            if meta.get("loop") or meta.get("hold"):
                continue  # looping cards repeat and scene films hold to fill their slot
            needed = frames_to_seconds(clip.source_out_frame, plan.fps_num, plan.fps_den)
            if needed <= 0:
                continue
            uri = clip.source_uri
            if uri not in cache:
                try:
                    cache[uri] = self.probe(uri)
                except VideoProcessingError:
                    cache[uri] = {}
            info = cache[uri]
            available = info.get("duration_seconds")
            if available is None:
                available = (info.get("video") or {}).get("duration_seconds")
            if available is None:
                available = (info.get("audio") or {}).get("duration_seconds")
            if available is None or available + 0.05 >= needed:
                continue
            name = (
                f"'{clip.label or clip.id}' ({Path(uri).name}, {available:.2f}s of {needed:.2f}s)"
            )
            if id(clip) in moving:
                meta["hold"] = True
                notes.append(f"{name}: holds its last frame")
            elif clip.kind in {"music", "ambience"}:
                meta["loop"] = True
                notes.append(f"{name}: loops")
            else:
                usable = int(available * plan.fps_num / plan.fps_den)
                clip.source_out_frame = max(clip.source_in_frame + 1, usable)
                notes.append(f"{name}: ends early")
        if notes:
            logger.warning("video_sources_fitted: %s", "; ".join(notes[:10]))
        return notes

    # ------------------------------------------------------- post-processing
    def attach_chapters_and_subtitles(
        self,
        video_path: Path,
        *,
        chapters: list[dict[str, Any]],
        subtitle_path: Path | None,
        output_path: Path,
        metadata: dict[str, str] | None = None,
        timeout_seconds: float = 300,
        fps: float = 30.0,
    ) -> Path:
        """Attach chapter markers and soft subtitles in one lossless remux."""
        executable = self._require_ffmpeg()
        work_dir = output_path.parent
        work_dir.mkdir(parents=True, exist_ok=True)
        has_subs = subtitle_path is not None and subtitle_path.is_file()
        ffmeta_path: Path | None = None
        if chapters:
            ffmeta_path = work_dir / "chapters.ffmetadata"
            ffmeta_path.write_text(self._chapters_ffmetadata(chapters, fps=fps), encoding="utf-8")

        command = [executable, "-hide_banner", "-nostdin", "-y", "-i", str(video_path)]
        subtitle_index: int | None = None
        if has_subs:
            subtitle_index = 1
            command.extend(["-i", str(subtitle_path)])
        metadata_index: int | None = None
        if ffmeta_path is not None:
            command.extend(["-i", str(ffmeta_path)])
            metadata_index = subtitle_index + 1 if subtitle_index is not None else 1
        command.extend(["-map", "0:v", "-map", "0:a"])
        if subtitle_index is not None:
            command.extend(["-map", f"{subtitle_index}:0"])
        command.extend(["-c:v", "copy", "-c:a", "copy"])
        if subtitle_index is not None:
            command.extend(["-c:s", "mov_text", "-metadata:s:s:0", "language=eng"])
        if metadata_index is not None:
            command.extend(["-map_metadata", str(metadata_index)])
        for key, value in (metadata or {}).items():
            command.extend(["-metadata", f"{key}={value}"])
        command.extend(["-movflags", "+faststart", str(output_path)])
        self._run(command, timeout_seconds=timeout_seconds)
        if not output_path.is_file() or output_path.stat().st_size == 0:
            raise VideoProcessingError("Chapter/subtitle remux produced no output.")
        return output_path

    @staticmethod
    def _chapters_ffmetadata(chapters: list[dict[str, Any]], *, fps: float = 30.0) -> str:
        """Render ffmetadata chapters from start_seconds or frame-based markers."""
        resolved: list[tuple[int, int, str]] = []
        ordered = sorted(
            chapters,
            key=lambda ch: (
                float(ch.get("start_seconds") or 0)
                if ch.get("start_seconds") is not None
                else int(ch.get("start_frame") or 0)
            ),
        )
        for index, chapter in enumerate(ordered):
            if chapter.get("start_seconds") is not None:
                start = float(chapter["start_seconds"])
            else:
                start = int(chapter.get("start_frame") or 0) / fps
            if chapter.get("end_seconds") is not None:
                end = float(chapter["end_seconds"])
            elif chapter.get("end_frame") is not None:
                end = int(chapter["end_frame"]) / fps
            else:
                end = start + 60.0
            resolved.append((int(round(start * 1000)), int(round(end * 1000)), str(index)))
        lines = [";FFMETADATA1"]
        for index, (start_ms, end_ms, _) in enumerate(resolved):
            title = (
                str(ordered[index].get("title") or f"Chapter {index + 1}")
                .replace("\n", " ")
                .strip()
            )
            lines.append("[CHAPTER]")
            lines.append("TIMEBASE=1/1000")
            lines.append(f"START={start_ms}")
            lines.append(f"END={max(start_ms + 1, end_ms)}")
            lines.append(f"title={title}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def youtube_chapters_text(chapters: list[dict[str, Any]], *, fps: float = 30.0) -> str:
        lines = []
        for chapter in chapters:
            if chapter.get("start_seconds") is not None:
                start = float(chapter["start_seconds"])
            else:
                start = int(chapter.get("start_frame") or 0) / fps
            total = int(round(start))
            hours, remainder = divmod(total, 3600)
            minutes, seconds = divmod(remainder, 60)
            title = str(chapter.get("title") or "Chapter")
            lines.append(f"{hours:02d}:{minutes:02d}:{seconds:02d} {title}")
        return "\n".join(lines) + ("\n" if lines else "")

    # ------------------------------------------------------------- validate
    def validate_output(
        self, path: Path, *, expect: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        expect = expect or {}
        errors: list[str] = []
        info: dict[str, Any] = {}
        try:
            info = self.probe(path)
        except VideoProcessingError as exc:
            return {"ok": False, "errors": [str(exc)], "probe": None}
        video = info.get("video")
        audio = info.get("audio")
        if not video:
            errors.append("No video stream found.")
        if not audio:
            errors.append("No audio stream found.")
        if expect.get("width") and video and video.get("width") != expect["width"]:
            errors.append(f"Width {video.get('width')} does not match expected {expect['width']}.")
        if expect.get("height") and video and video.get("height") != expect["height"]:
            errors.append(
                f"Height {video.get('height')} does not match expected {expect['height']}."
            )
        if (
            expect.get("fps")
            and video
            and video.get("fps")
            and abs(float(video["fps"]) - float(expect["fps"])) > 0.05
        ):
            errors.append(f"Frame rate {video['fps']} does not match expected {expect['fps']}.")
        expected_duration = expect.get("duration_seconds")
        tolerance = float(expect.get("duration_tolerance_seconds") or 1.0)
        # Video stream duration is authoritative: a longer audio bed must never
        # mask a truncated picture (this masked a real bug during development).
        video_duration = (video or {}).get("duration_seconds")
        duration = video_duration if video_duration is not None else info.get("duration_seconds")
        if (
            expected_duration is not None
            and duration is not None
            and abs(duration - float(expected_duration)) > tolerance
        ):
            errors.append(
                f"Video duration {duration:.3f}s differs from expected "
                f"{float(expected_duration):.3f}s by more than {tolerance}s."
            )
        audio_duration = (audio or {}).get("duration_seconds")
        if (
            expected_duration is not None
            and audio_duration is not None
            and audio_duration < float(expected_duration) - tolerance
        ):
            errors.append(
                f"Audio duration {audio_duration:.3f}s is shorter than expected "
                f"{float(expected_duration):.3f}s."
            )
        decode = self.decode_check(path)
        if not decode["ok"]:
            errors.extend(decode.get("errors") or ["Full decode check failed."])
        return {
            "ok": not errors,
            "errors": errors,
            "probe": {k: v for k, v in info.items() if k != "raw"},
            "decode": decode,
        }

    # ------------------------------------------------------------- detectors
    def detect_black_frames(
        self, path: Path, *, min_duration: float = 0.4, threshold: float = 0.10
    ) -> list[dict[str, float]]:
        executable = self._require_ffmpeg()
        command = [
            executable,
            "-hide_banner",
            "-nostdin",
            "-i",
            str(path),
            "-vf",
            f"blackdetect=d={min_duration}:pix_th={threshold}",
            "-an",
            "-f",
            "null",
            "-",
        ]
        try:
            result = subprocess.run(command, capture_output=True, timeout=600, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return []
        stderr = result.stderr.decode("utf-8", "replace")
        segments: list[dict[str, float]] = []
        for match in re.finditer(
            r"black_start:([\d.]+)\s+black_end:([\d.]+)\s+black_duration:([\d.]+)", stderr
        ):
            segments.append(
                {
                    "start_seconds": float(match.group(1)),
                    "end_seconds": float(match.group(2)),
                    "duration_seconds": float(match.group(3)),
                }
            )
        return segments

    def detect_silence(
        self, path: Path, *, min_duration: float = 1.5, noise_db: float = -50.0
    ) -> list[dict[str, float]]:
        executable = self._require_ffmpeg()
        command = [
            executable,
            "-hide_banner",
            "-nostdin",
            "-i",
            str(path),
            "-af",
            f"silencedetect=noise={noise_db}dB:d={min_duration}",
            "-vn",
            "-f",
            "null",
            "-",
        ]
        try:
            result = subprocess.run(command, capture_output=True, timeout=600, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return []
        stderr = result.stderr.decode("utf-8", "replace")
        starts = [float(m) for m in re.findall(r"silence_start: ([\d.-]+)", stderr)]
        ends = [float(m) for m in re.findall(r"silence_end: ([\d.-]+)", stderr)]
        segments: list[dict[str, float]] = []
        for index, start in enumerate(starts):
            end = ends[index] if index < len(ends) else start + min_duration
            segments.append(
                {"start_seconds": start, "end_seconds": end, "duration_seconds": end - start}
            )
        return segments

    def detect_frozen_frames(
        self, path: Path, *, min_duration: float = 3.0
    ) -> list[dict[str, float]]:
        executable = self._require_ffmpeg()
        command = [
            executable,
            "-hide_banner",
            "-nostdin",
            "-i",
            str(path),
            "-vf",
            f"freezedetect=n=0.003:d={min_duration}",
            "-an",
            "-f",
            "null",
            "-",
        ]
        try:
            result = subprocess.run(command, capture_output=True, timeout=600, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return []
        stderr = result.stderr.decode("utf-8", "replace")
        starts = [float(m) for m in re.findall(r"freeze_start: ([\d.]+)", stderr)]
        ends = [float(m) for m in re.findall(r"freeze_end: ([\d.]+)", stderr)]
        segments: list[dict[str, float]] = []
        for index, start in enumerate(starts):
            end = ends[index] if index < len(ends) else None
            segments.append(
                {
                    "start_seconds": start,
                    "end_seconds": end if end is not None else math.nan,
                    "duration_seconds": (end - start) if end is not None else math.nan,
                }
            )
        return segments

    def measure_audio_levels(self, path: Path) -> dict[str, float | None]:
        executable = self._require_ffmpeg()
        command = [
            executable,
            "-hide_banner",
            "-nostdin",
            "-i",
            str(path),
            "-af",
            "volumedetect",
            "-vn",
            "-f",
            "null",
            "-",
        ]
        try:
            result = subprocess.run(command, capture_output=True, timeout=300, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return {"mean_volume_db": None, "max_volume_db": None}
        stderr = result.stderr.decode("utf-8", "replace")
        mean_match = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", stderr)
        max_match = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", stderr)
        return {
            "mean_volume_db": float(mean_match.group(1)) if mean_match else None,
            "max_volume_db": float(max_match.group(1)) if max_match else None,
        }

    def extract_frame(
        self, path: Path, time_seconds: float, output_png: Path, *, timeout: float = 60
    ) -> Path:
        executable = self._require_ffmpeg()
        output_png.parent.mkdir(parents=True, exist_ok=True)
        command = [
            executable,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-ss",
            _fmt(max(0.0, time_seconds)),
            "-i",
            str(path),
            "-frames:v",
            "1",
            str(output_png),
        ]
        self._run(command, timeout_seconds=timeout)
        if not output_png.is_file():
            raise VideoProcessingError("Frame extraction produced no image.")
        return output_png
