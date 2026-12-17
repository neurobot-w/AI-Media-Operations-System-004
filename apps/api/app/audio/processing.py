from __future__ import annotations

import json
import math
import os
import re
import shutil
import signal
import struct
import subprocess
import threading
import time
import wave
from pathlib import Path
from typing import Any

from app.core.config import Settings


class AudioProcessingError(RuntimeError):
    pass


class AudioProcessCancelled(AudioProcessingError):
    pass


class FFmpegAudioProcessor:
    """Bounded FFmpeg audio conversion, stem mixing, loudness measurement and mastering."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.executable = self._resolve_executable(settings.audio_ffmpeg_executable)
        self.ffprobe_executable = shutil.which(settings.audio_ffprobe_executable)

    @staticmethod
    def _resolve_executable(configured: str) -> str | None:
        resolved = shutil.which(configured)
        if resolved:
            return resolved
        if configured and Path(configured).is_file():
            return str(Path(configured).resolve())
        # The optional dev extra supplies a test/development FFmpeg; production can use
        # a separately installed system FFmpeg without distributing a bundled GPL binary.
        try:
            import imageio_ffmpeg

            bundled = imageio_ffmpeg.get_ffmpeg_exe()
            return bundled if Path(bundled).is_file() else None
        except (ImportError, RuntimeError):
            return None

    @property
    def available(self) -> bool:
        return self.executable is not None

    def capabilities(self) -> dict[str, bool | str]:
        return {
            "configured": self.available,
            "binary": Path(self.executable).name if self.executable else "unavailable",
            "ffprobe": bool(self.ffprobe_executable),
            "loudnorm_filter": self._has_filter("loudnorm"),
            "mp3_encoder": self._has_encoder("libmp3lame"),
            "pcm_24_bit": self._has_encoder("pcm_s24le"),
        }

    def _has_filter(self, name: str) -> bool:
        if not self.executable:
            return False
        try:
            result = subprocess.run(
                [self.executable, "-hide_banner", "-filters"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return (
            result.returncode == 0
            and re.search(rf"\b{re.escape(name)}\b", result.stdout) is not None
        )

    def _has_encoder(self, name: str) -> bool:
        if not self.executable:
            return False
        try:
            result = subprocess.run(
                [self.executable, "-hide_banner", "-encoders"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return (
            result.returncode == 0
            and re.search(rf"\b{re.escape(name)}\b", result.stdout) is not None
        )

    def _require_ffmpeg(self) -> str:
        if not self.executable:
            raise AudioProcessingError(
                "FFmpeg is unavailable. Install a supported binary and set AUDIO_FFMPEG_EXECUTABLE."
            )
        return self.executable

    @staticmethod
    def _stop_process(process: subprocess.Popen[bytes]) -> None:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGTERM)
            else:
                process.terminate()
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            except ProcessLookupError:
                pass
            process.wait()

    def _run(
        self,
        command: list[str],
        *,
        timeout_seconds: float,
        cancellation_event: threading.Event | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=os.name == "posix",
            )
        except OSError as exc:
            raise AudioProcessingError(f"FFmpeg could not start ({type(exc).__name__}).") from None
        deadline = time.monotonic() + timeout_seconds
        while True:
            if cancellation_event is not None and cancellation_event.is_set():
                self._stop_process(process)
                process.communicate()
                raise AudioProcessCancelled("The audio process was cancelled by the operator.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._stop_process(process)
                process.communicate()
                raise AudioProcessingError("FFmpeg exceeded the configured audio-process timeout.")
            try:
                stdout, stderr = process.communicate(timeout=min(0.2, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
        result = subprocess.CompletedProcess(command, process.returncode or 0, stdout, stderr)
        if result.returncode != 0:
            message = stderr.decode("utf-8", "replace")[-1200:]
            raise AudioProcessingError(
                f"FFmpeg exited with code {result.returncode}: {message.strip()}"
            )
        return result

    def _measure_decoded_seconds(self, source: Path, timeout_seconds: float) -> float | None:
        """Length by decoding: browser recordings (webm) carry no duration in the header."""
        executable = self.executable
        if not executable:
            return None
        try:
            result = subprocess.run(
                [
                    executable,
                    "-hide_banner",
                    "-nostats",
                    "-i",
                    str(source),
                    "-vn",
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                timeout=max(timeout_seconds, 60),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        stamps = re.findall(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr or "")
        if not stamps:
            return None
        hours, minutes, seconds = stamps[-1]
        return round(int(hours) * 3600 + int(minutes) * 60 + float(seconds), 3)

    def probe(self, path: str | Path, *, timeout_seconds: float = 20) -> dict[str, Any]:
        source = Path(path)
        if not source.is_file() or source.stat().st_size == 0:
            raise AudioProcessingError("The audio input is missing or empty.")
        if self.ffprobe_executable:
            command = [
                self.ffprobe_executable,
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=codec_name,sample_rate,channels,bits_per_sample,bits_per_raw_sample,duration:format=duration",
                "-of",
                "json",
                str(source),
            ]
            try:
                result = subprocess.run(
                    command, capture_output=True, timeout=timeout_seconds, check=False
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise AudioProcessingError(f"FFprobe failed ({type(exc).__name__}).") from None
            if result.returncode == 0:
                try:
                    data = json.loads(result.stdout)
                    stream = (data.get("streams") or [])[0]
                    duration = stream.get("duration") or data.get("format", {}).get("duration")
                    try:
                        seconds = float(duration) if duration is not None else None
                    except (TypeError, ValueError):
                        seconds = None  # e.g. "N/A" from a browser recording
                    if seconds is None or seconds <= 0:
                        seconds = self._measure_decoded_seconds(source, timeout_seconds)
                    return {
                        "codec": stream.get("codec_name"),
                        "duration_seconds": seconds,
                        "sample_rate": int(stream["sample_rate"])
                        if stream.get("sample_rate")
                        else None,
                        "channel_count": int(stream["channels"])
                        if stream.get("channels")
                        else None,
                        "bit_depth": self._bit_depth(stream),
                    }
                except (IndexError, KeyError, TypeError, ValueError, json.JSONDecodeError):
                    pass
        try:
            with wave.open(str(source), "rb") as audio:
                frames = audio.getnframes()
                rate = audio.getframerate()
                return {
                    "codec": "pcm_wav",
                    "duration_seconds": frames / rate if rate else 0.0,
                    "sample_rate": rate,
                    "channel_count": audio.getnchannels(),
                    "bit_depth": audio.getsampwidth() * 8,
                }
        except (wave.Error, EOFError, OSError):
            pass
        executable = self._require_ffmpeg()
        try:
            ffmpeg_result = subprocess.run(
                [executable, "-hide_banner", "-i", str(source), "-f", "null", "-"],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AudioProcessingError(
                f"FFmpeg media probe failed ({type(exc).__name__})."
            ) from None
        transcript = ffmpeg_result.stderr
        duration_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", transcript)
        audio_match = re.search(r"Audio:\s*([^,]+),\s*(\d+)\s*Hz,\s*([^,\n]+)", transcript)
        if not duration_match or not audio_match:
            raise AudioProcessingError("FFmpeg could not identify an audio stream in this file.")
        hours, minutes, seconds = duration_match.groups()
        layout = audio_match.group(3).strip().casefold()
        channels = 1 if "mono" in layout else (2 if "stereo" in layout else None)
        return {
            "codec": audio_match.group(1).strip(),
            "duration_seconds": int(hours) * 3600 + int(minutes) * 60 + float(seconds),
            "sample_rate": int(audio_match.group(2)),
            "channel_count": channels,
            "bit_depth": None,
        }

    @staticmethod
    def _bit_depth(stream: dict[str, Any]) -> int | None:
        value = stream.get("bits_per_raw_sample") or stream.get("bits_per_sample")
        try:
            return int(value) if value else None
        except (TypeError, ValueError):
            return None

    def concatenate_audio(
        self,
        source_paths: list[str | Path],
        output_path: str | Path,
        *,
        sample_rate: int = 48000,
        timeout_seconds: int = 300,
        cancellation_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        if not source_paths:
            raise AudioProcessingError(
                "At least one narration chunk is required for concatenation."
            )
        executable = self._require_ffmpeg()
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        filters = []
        labels = []
        for index in range(len(source_paths)):
            label = f"chunk{index}"
            filters.append(
                f"[{index}:a:0]aformat=sample_rates={sample_rate}:channel_layouts=stereo,"
                f"asetpts=PTS-STARTPTS[{label}]"
            )
            labels.append(f"[{label}]")
        filters.append(f"{''.join(labels)}concat=n={len(source_paths)}:v=0:a=1[out]")
        command = [executable, "-hide_banner", "-nostdin", "-y"]
        for source in source_paths:
            command.extend(["-i", str(source)])
        command.extend(
            [
                "-filter_complex",
                ";".join(filters),
                "-map",
                "[out]",
                "-ar",
                str(sample_rate),
                "-ac",
                "2",
                "-c:a",
                "pcm_s24le",
                str(target),
            ]
        )
        self._run(command, timeout_seconds=timeout_seconds, cancellation_event=cancellation_event)
        info = self.probe(target)
        return {
            "path": str(target),
            "source_chunk_count": len(source_paths),
            "duration_seconds": info.get("duration_seconds"),
            "sample_rate": info.get("sample_rate"),
            "channel_count": info.get("channel_count"),
            "bit_depth": info.get("bit_depth"),
        }

    def process_narration(
        self,
        source_path: str | Path,
        output_path: str | Path,
        *,
        sample_rate: int = 48000,
        timeout_seconds: int = 300,
        cancellation_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        executable = self._require_ffmpeg()
        source, target = Path(source_path), Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        filters = (
            # Documentary voice: clear the rumble, add chest warmth and a touch of
            # presence, soften the harsh top that makes synthetic voices sound robotic,
            # then even out the level so quiet words are not lost under music.
            "highpass=f=70,equalizer=f=150:t=q:w=0.9:g=2.5,"
            "equalizer=f=3200:t=q:w=1.2:g=1.5,equalizer=f=7800:t=q:w=2:g=-2.5,"
            "acompressor=threshold=0.14:ratio=2.5:attack=15:release=220:makeup=1.3,"
            "alimiter=limit=0.90"
        )
        self._run(
            [
                executable,
                "-hide_banner",
                "-nostdin",
                "-y",
                "-i",
                str(source),
                "-map",
                "0:a:0",
                "-vn",
                "-af",
                filters,
                "-ar",
                str(sample_rate),
                "-ac",
                "2",
                "-c:a",
                "pcm_s24le",
                str(target),
            ],
            timeout_seconds=timeout_seconds,
            cancellation_event=cancellation_event,
        )
        info = self.probe(target)
        return {
            "path": str(target),
            "format": "wav",
            "sample_rate": info["sample_rate"],
            "channel_count": info["channel_count"],
            "bit_depth": info["bit_depth"],
            "processing": ["highpass_70_hz", "voice_eq", "gentle_compression", "peak_limiter"],
            "source_preserved": True,
        }

    def mix_project(
        self,
        *,
        entries: list[dict[str, Any]],
        asset_paths: dict[str, str | Path],
        output_directory: str | Path,
        config: dict[str, Any],
        timeout_seconds: int = 900,
        cancellation_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        executable = self._require_ffmpeg()
        if not entries:
            raise AudioProcessingError("The timeline contains no audio entries.")
        target_dir = Path(output_directory)
        target_dir.mkdir(parents=True, exist_ok=True)
        sample_rate = int(config.get("sample_rate", self.settings.audio_default_sample_rate))
        bit_depth = int(config.get("bit_depth", 24))
        if sample_rate not in {44100, 48000, 96000} or bit_depth not in {16, 24}:
            raise ValueError("Master output must use 44.1, 48, or 96 kHz and 16- or 24-bit PCM.")
        target_lufs = float(
            config.get("target_loudness_lufs", self.settings.audio_default_loudness_lufs)
        )
        target_tp = float(config.get("true_peak_dbtp", self.settings.audio_default_true_peak_dbtp))
        target_lra = float(
            config.get("loudness_range_lu", self.settings.audio_default_loudness_range_lu)
        )
        if not -36 <= target_lufs <= -5 or not -9 <= target_tp <= 0 or not 1 <= target_lra <= 20:
            raise ValueError("Mastering loudness parameters are outside supported bounds.")
        if not self._has_filter("loudnorm"):
            raise AudioProcessingError(
                "This FFmpeg build lacks the loudnorm filter required for measured mastering."
            )
        if bit_depth == 24 and not self._has_encoder("pcm_s24le"):
            raise AudioProcessingError("This FFmpeg build cannot export 24-bit PCM stems.")

        normalized_entries: list[dict[str, Any]] = []
        input_paths: list[Path] = []
        groups: dict[str, list[str]] = {
            "narration": [],
            "music": [],
            "sound_effects": [],
            "ambience": [],
        }
        for entry in entries:
            asset_id = str(entry.get("audio_asset_id", ""))
            if asset_id not in asset_paths:
                raise AudioProcessingError(
                    "A timeline entry references an audio file that is unavailable."
                )
            track_type = str(entry.get("track_type", ""))
            if track_type not in groups:
                raise ValueError(f"Unsupported audio timeline track '{track_type}'.")
            source = Path(asset_paths[asset_id])
            metadata = self.probe(source)
            duration = float(metadata.get("duration_seconds") or 0)
            start = max(0.0, float(entry.get("start_seconds", 0)))
            end = entry.get("end_seconds")
            length = max(0.05, min(duration, float(end) - start)) if end is not None else duration
            if duration <= 0 or length <= 0:
                raise AudioProcessingError("Timeline audio duration must be greater than zero.")
            if start + length > self.settings.audio_max_duration_seconds:
                raise ValueError("The mix timeline exceeds the configured project duration limit.")
            gain = float(entry.get("gain_db", 0))
            pan = float(entry.get("pan", 0))
            if not -48 <= gain <= 12 or not -1 <= pan <= 1:
                raise ValueError(
                    "Timeline gain must be between -48 and +12 dB and pan between -1 and +1."
                )
            fade_in = max(0.0, float(entry.get("fade_in_seconds", 0)))
            fade_out = max(0.0, float(entry.get("fade_out_seconds", 0)))
            if fade_in + fade_out > length:
                raise ValueError("Timeline fade durations cannot exceed the selected clip length.")
            input_paths.append(source)
            normalized_entries.append(
                {
                    "track_type": track_type,
                    "duration": length,
                    "start": start,
                    "gain_db": gain,
                    "pan": pan,
                    "fade_in": fade_in,
                    "fade_out": fade_out,
                }
            )
            groups[track_type].append(f"track{len(normalized_entries) - 1}")
        if not groups["narration"]:
            raise AudioProcessingError(
                "At least one narration track is required to build a programme mix."
            )

        filter_parts: list[str] = []
        for index, entry in enumerate(normalized_entries):
            duration = entry["duration"]
            filters = [
                f"atrim=duration={duration:.6f}",
                "asetpts=PTS-STARTPTS",
                f"aformat=sample_rates={sample_rate}:channel_layouts=stereo",
                f"volume={entry['gain_db']:.4f}dB",
            ]
            pan = entry["pan"]
            if pan:
                left = 1.0 if pan < 0 else 1.0 - pan
                right = 1.0 + pan if pan < 0 else 1.0
                filters.append(f"pan=stereo|c0={left:.4f}*c0|c1={right:.4f}*c1")
            if entry["fade_in"]:
                filters.append(f"afade=t=in:st=0:d={entry['fade_in']:.6f}")
            if entry["fade_out"]:
                filters.append(
                    f"afade=t=out:st={duration - entry['fade_out']:.6f}:d={entry['fade_out']:.6f}"
                )
            delay_ms = round(entry["start"] * 1000)
            filters.append(f"adelay={delay_ms}|{delay_ms}")
            filter_parts.append(f"[{index}:a]{','.join(filters)}[track{index}]")

        # A filter output can feed only one consumer, so every bus is split into its
        # editable stem, the final programme, and (for ducking) the sidechain.
        active = [group for group, labels in groups.items() if labels]
        ducking = "music" in active and "narration" in active
        group_labels: list[str] = []
        for group in active:
            labels = groups[group]
            inputs = "".join(f"[{item}]" for item in labels)
            outputs = [f"bus_{group}", f"mix_{group}"]
            if ducking and group == "narration":
                outputs.append("sc_narration")
            filter_parts.append(
                f"{inputs}amix=inputs={len(labels)}:duration=longest:normalize=0:dropout_transition=0,"
                f"asplit={len(outputs)}" + "".join(f"[{label}]" for label in outputs)
            )
            group_labels.append(f"mix_{group}")
        if ducking:
            filter_parts.append(
                "[mix_music][sc_narration]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=450:makeup=1[bus_ducked_music]"
            )
            group_labels.remove("mix_music")
            group_labels.append("bus_ducked_music")
        mix_inputs = "".join(f"[{label}]" for label in group_labels)
        filter_parts.append(
            f"{mix_inputs}amix=inputs={len(group_labels)}:duration=longest:normalize=0:dropout_transition=0,alimiter=limit=0.95[programme]"
        )
        graph = ";".join(filter_parts)
        bit_codec = "pcm_s24le" if bit_depth == 24 else "pcm_s16le"
        pre_master = target_dir / "programme-pre-master.wav"
        output_files: dict[str, Path] = {}
        command = [executable, "-hide_banner", "-nostdin", "-y"]
        for source in input_paths:
            command.extend(["-i", str(source)])
        command.extend(["-filter_complex", graph])
        for group in groups:
            label = f"bus_{group}"
            if not groups[group]:
                continue
            stem_path = target_dir / f"stem-{group}.wav"
            command.extend(
                [
                    "-map",
                    f"[{label}]",
                    "-ar",
                    str(sample_rate),
                    "-ac",
                    "2",
                    "-c:a",
                    bit_codec,
                    str(stem_path),
                ]
            )
            output_files[f"stem-{group}"] = stem_path
        # The final mix uses a ducked music bus; the editable music stem stays un-ducked.
        command.extend(
            [
                "-map",
                "[programme]",
                "-ar",
                str(sample_rate),
                "-ac",
                "2",
                "-c:a",
                bit_codec,
                str(pre_master),
            ]
        )
        self._run(command, timeout_seconds=timeout_seconds, cancellation_event=cancellation_event)
        if not pre_master.is_file() or pre_master.stat().st_size == 0:
            raise AudioProcessingError("FFmpeg did not produce the pre-master programme mix.")

        first_pass = self._measure_loudness(
            pre_master,
            target_lufs=target_lufs,
            target_tp=target_tp,
            target_lra=target_lra,
            timeout_seconds=timeout_seconds,
            cancellation_event=cancellation_event,
        )
        measured_i = self._measurement_value(first_pass, "input_i")
        measured_tp = self._measurement_value(first_pass, "input_tp")
        measured_lra = self._measurement_value(first_pass, "input_lra")
        measured_thresh = self._measurement_value(first_pass, "input_thresh")
        offset = self._measurement_value(first_pass, "target_offset")
        if not all(
            math.isfinite(value)
            for value in (measured_i, measured_tp, measured_lra, measured_thresh, offset)
        ):
            raise AudioProcessingError(
                "FFmpeg loudnorm measurement returned non-finite programme values."
            )
        loudnorm_filter = (
            f"loudnorm=I={target_lufs}:TP={target_tp}:LRA={target_lra}:"
            f"measured_I={measured_i}:measured_TP={measured_tp}:measured_LRA={measured_lra}:"
            f"measured_thresh={measured_thresh}:offset={offset}:linear=true:print_format=json"
        )
        master_path = target_dir / "programme-master.wav"
        master_command = [
            executable,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-i",
            str(pre_master),
            "-af",
            loudnorm_filter,
            "-ar",
            str(sample_rate),
            "-ac",
            "2",
            "-c:a",
            bit_codec,
            str(master_path),
        ]
        second_pass = self._run(
            master_command,
            timeout_seconds=timeout_seconds,
            cancellation_event=cancellation_event,
        )
        final_measurement = self._extract_loudnorm_json(
            second_pass.stderr.decode("utf-8", "replace")
        )
        if not master_path.is_file() or master_path.stat().st_size == 0:
            raise AudioProcessingError("FFmpeg did not produce the mastered programme WAV.")
        output_files["master"] = master_path

        if self._has_encoder("libmp3lame"):
            preview_path = target_dir / "programme-preview.mp3"
            self._run(
                [
                    executable,
                    "-hide_banner",
                    "-nostdin",
                    "-y",
                    "-i",
                    str(master_path),
                    "-codec:a",
                    "libmp3lame",
                    "-b:a",
                    str(config.get("mp3_bitrate", "192k")),
                    str(preview_path),
                ],
                timeout_seconds=timeout_seconds,
                cancellation_event=cancellation_event,
            )
            if preview_path.is_file() and preview_path.stat().st_size:
                output_files["preview"] = preview_path
        wave_report = inspect_pcm_wave(str(master_path), expected_sample_rate=sample_rate)
        return {
            "outputs": {name: str(path) for name, path in output_files.items()},
            "sample_rate": sample_rate,
            "bit_depth": bit_depth,
            "channel_count": 2,
            "normalization": "measured_two_pass_ebu_r128_loudnorm",
            "target": {
                "integrated_loudness_lufs": target_lufs,
                "true_peak_dbtp": target_tp,
                "loudness_range_lu": target_lra,
            },
            "measurements_before_mastering": {
                "integrated_loudness_lufs": measured_i,
                "true_peak_dbtp": measured_tp,
                "loudness_range_lu": measured_lra,
                "threshold_lufs": measured_thresh,
                "target_offset_db": offset,
            },
            "measurements_after_mastering": final_measurement,
            "signal_checks": wave_report["checks"],
            "signal_measurements": wave_report["measurements"],
            "filters": {
                "narration_aware_ducking": (
                    "sidechaincompress, 8:1 ratio, 20 ms attack, 450 ms release"
                )
                if "bus_ducked_music" in graph
                else "not_applied_no_music_bus",
                "limiter": "alimiter limit=0.95",
                "stems_unmastered": True,
            },
            "processing_engine": "ffmpeg",
            "ffmpeg_version": self.version(),
            "human_review_required": True,
        }

    def _measure_loudness(
        self,
        path: Path,
        *,
        target_lufs: float,
        target_tp: float,
        target_lra: float,
        timeout_seconds: int,
        cancellation_event: threading.Event | None,
    ) -> dict[str, Any]:
        result = self._run(
            [
                self._require_ffmpeg(),
                "-hide_banner",
                "-nostdin",
                "-i",
                str(path),
                "-af",
                f"loudnorm=I={target_lufs}:TP={target_tp}:LRA={target_lra}:print_format=json",
                "-f",
                "null",
                "-",
            ],
            timeout_seconds=timeout_seconds,
            cancellation_event=cancellation_event,
        )
        return self._extract_loudnorm_json(result.stderr.decode("utf-8", "replace"))

    @staticmethod
    def _extract_loudnorm_json(stderr: str) -> dict[str, Any]:
        matches = re.findall(r"\{\s*\"input_i\".*?\}", stderr, flags=re.DOTALL)
        for candidate in reversed(matches):
            try:
                payload = json.loads(candidate)
                if isinstance(payload, dict) and "input_i" in payload:
                    return payload
            except json.JSONDecodeError:
                continue
        raise AudioProcessingError(
            "FFmpeg did not return parseable EBU R128 loudness measurements."
        )

    @staticmethod
    def _measurement_value(payload: dict[str, Any], key: str) -> float:
        value = str(payload.get(key, "nan")).strip().casefold()
        if value in {"-inf", "inf", "infinity", "-infinity", "nan"}:
            return float("nan")
        try:
            return float(value)
        except ValueError:
            return float("nan")

    def version(self) -> str:
        if not self.executable:
            return "unavailable"
        try:
            result = subprocess.run(
                [self.executable, "-version"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return "unknown"
        return result.stdout.splitlines()[0][:160] if result.stdout else "unknown"


def inspect_pcm_wave(path: str, *, expected_sample_rate: int | None = None) -> dict[str, Any]:
    findings: list[dict[str, str]] = []
    try:
        with wave.open(path, "rb") as audio:
            channels = audio.getnchannels()
            width = audio.getsampwidth()
            sample_rate = audio.getframerate()
            total_frames = audio.getnframes()
            if total_frames <= 0 or sample_rate <= 0 or channels not in {1, 2}:
                raise AudioProcessingError(
                    "PCM WAV must contain frames and one or two audio channels."
                )
            if width not in {1, 2, 3, 4}:
                raise AudioProcessingError("PCM WAV uses an unsupported integer sample width.")
            sample_count = 0
            clipped_count = 0
            silent_count = 0
            peak = 0.0
            square_sum = 0.0
            signed_sum = 0
            max_value = (1 << (width * 8 - 1)) - 1 if width > 1 else 127
            min_value = -(1 << (width * 8 - 1)) if width > 1 else -128
            while True:
                chunk = audio.readframes(8192)
                if not chunk:
                    break
                for (sample,) in _unpack_pcm(chunk, width):
                    sample_count += 1
                    normalized = sample / max_value if sample >= 0 else sample / abs(min_value)
                    absolute = abs(normalized)
                    peak = max(peak, absolute)
                    square_sum += normalized * normalized
                    signed_sum += sample
                    if sample >= max_value or sample <= min_value:
                        clipped_count += 1
                    if absolute < 0.001:
                        silent_count += 1
            duration = total_frames / sample_rate
            rms = math.sqrt(square_sum / max(sample_count, 1))
            silence_fraction = silent_count / max(sample_count, 1)
            dc_offset = (signed_sum / max(sample_count, 1)) / max_value
            if clipped_count:
                findings.append(
                    {"severity": "critical", "code": "digital_full_scale_samples_detected"}
                )
            if silence_fraction >= 0.98:
                findings.append({"severity": "critical", "code": "near_total_silence"})
            if abs(dc_offset) > 0.05:
                findings.append({"severity": "warning", "code": "dc_offset_above_0_05"})
            if expected_sample_rate is not None and sample_rate != expected_sample_rate:
                findings.append({"severity": "warning", "code": "unexpected_sample_rate"})
            if duration < 0.1:
                findings.append({"severity": "critical", "code": "audio_duration_too_short"})
            return {
                "checks": {
                    "valid_pcm_wave": True,
                    "nonempty": total_frames > 0,
                    "sample_rate_matches_request": expected_sample_rate is None
                    or sample_rate == expected_sample_rate,
                    "channel_count_supported": channels in {1, 2},
                    "hard_clipping": clipped_count == 0,
                    "duration_nonzero": duration >= 0.1,
                },
                "measurements": {
                    "duration_seconds": duration,
                    "sample_rate": sample_rate,
                    "channel_count": channels,
                    "bit_depth": width * 8,
                    "sample_peak_dbfs": 20 * math.log10(max(peak, 1e-12)),
                    "rms_dbfs": 20 * math.log10(max(rms, 1e-12)),
                    "clipped_sample_count": clipped_count,
                    "silence_fraction": silence_fraction,
                    "dc_offset": dc_offset,
                    "sample_count": sample_count,
                },
                "findings": findings,
            }
    except (wave.Error, EOFError, OSError, struct.error) as exc:
        raise AudioProcessingError(
            f"The file is not a readable integer PCM WAV ({type(exc).__name__})."
        ) from None


def _unpack_pcm(data: bytes, width: int):
    if width == 1:
        return struct.iter_unpack("<b", data)
    if width == 2:
        return struct.iter_unpack("<h", data)
    if width == 4:
        return struct.iter_unpack("<i", data)
    for offset in range(0, len(data) - 2, 3):
        raw = int.from_bytes(data[offset : offset + 3], "little", signed=False)
        if raw & 0x800000:
            raw -= 1 << 24
        yield (raw,)
