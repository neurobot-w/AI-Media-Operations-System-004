"""A person's clip heard with its own sound: the narration waits, the clip is its own shot."""

from __future__ import annotations

import asyncio
import io
import wave
from pathlib import Path

import numpy as np
from app.sections import materials, storyboard
from app.sections.narration import (
    BITE_GAP,
    RATE,
    NarrationTrack,
    retime_for_bites,
    spans,
    total_seconds,
)


def _wav(seconds: float, freq: float = 220.0) -> bytes:
    t = np.arange(int(seconds * RATE)) / RATE
    pcm = (np.sin(2 * np.pi * freq * t) * 0.3 * 32767).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(pcm.tobytes())
    return out.getvalue()


async def _synth(text: str, voice: dict) -> bytes:  # noqa: ARG001
    return _wav(2.0)


SCRIPT = [
    {"index": n, "text": text, "chapter": "One", "chapter_index": 0, "scene": "s",
     "scene_purpose": "", "visual_intention": "", "claims": []}
    for n, text in enumerate(
        [
            "The minister walked to the microphone that morning.",
            "Nobody in the room expected what came next.",
            "By the evening the markets had already answered.",
        ]
    )
]  # fmt: skip


def _speech(count: int, start: float = 2.0) -> list[dict]:
    return [
        {"word": f"w{n}" + ("." if n == count - 1 else ""), "start": start + n * 0.4,
         "end": start + n * 0.4 + 0.3}
        for n in range(count)
    ]  # fmt: skip


def test_a_clip_with_speech_is_heard_and_a_muted_one_is_not() -> None:
    spoken = {"has_audio": True, "duration_seconds": 20.0, "speech_words": _speech(12)}
    span = materials.bite_span(spoken, "the minister's statement")
    assert span is not None
    assert span[0] == 1.75 and 6.0 < span[1] < 8.0
    assert materials.bite_span(spoken, "the statement, mute it") is None
    crowd = {"has_audio": True, "duration_seconds": 30.0, "speech_words": []}
    assert materials.bite_span(crowd, "the launch") is None
    assert materials.bite_span(crowd, "the launch, play the real audio") == (8.0, 22.0)
    # Asked to play it, the clip is heard as it was cut, not only its longest speech run.
    assert materials.bite_span(spoken, "play the real audio") == (3.0, 17.0)
    assert materials.bite_span({**spoken, "has_audio": False}, "") is None


def test_the_narration_waits_for_the_clip(tmp_path: Path) -> None:
    clip = tmp_path / "bite.wav"
    clip.write_bytes(_wav(4.0, 440.0))
    bites = {1: {"material": "m1", "seconds": 4.0, "audio": str(clip), "video": "x.mp4",
                 "words": [{"word": "Hello", "start": 0.2, "end": 0.6}]}}  # fmt: skip
    track = NarrationTrack(tmp_path / "narration", _synth, align=False)
    (tmp_path / "narration").mkdir()
    plain = asyncio.run(track.extend(SCRIPT, [], {}, until=60.0))
    timed = asyncio.run(track.extend(SCRIPT, [], {}, until=60.0, bites=bites))
    bite = timed[1]["bite"]
    assert bite["start"] == round(timed[1]["end"] + BITE_GAP, 3)
    assert bite["end"] - bite["start"] == 4.0
    # The next sentence starts only after the clip and a beat of air.
    assert timed[2]["start"] >= bite["end"] + BITE_GAP - 0.001
    assert timed[2]["start"] - plain[2]["start"] > 4.0
    assert total_seconds(timed, SCRIPT) > total_seconds(plain, SCRIPT) + 4.0
    assert (bite["start"], bite["end"]) in spans(timed)

    # The clip's sound sits in the silence the narrator left, and nowhere else.
    stem = track.bite_stem(timed, 0.0, timed[-1]["end"])
    narration = track.stem(timed, 0.0, timed[-1]["end"])
    a, b = int(bite["start"] * RATE), int(bite["end"] * RATE)
    assert float(np.abs(stem[a + RATE // 2 : b - RATE // 2]).max()) > 0.05
    assert float(np.abs(stem[:a]).max()) == 0.0 and float(np.abs(stem[b + 1 :]).max()) == 0.0
    assert float(np.abs(narration[a:b]).max()) == 0.0
    assert abs(float(stem[a])) < 0.01 and abs(float(stem[b - 1])) < 0.01  # faded, no click


def test_the_clip_is_its_own_shot_with_its_own_words(tmp_path: Path) -> None:
    clip = tmp_path / "bite.wav"
    clip.write_bytes(_wav(4.0))
    bites = {1: {"material": "m1", "seconds": 4.0, "audio": str(clip), "video": "x.mp4",
                 "words": [{"word": "Hello", "start": 0.2, "end": 0.6},
                           {"word": "there.", "start": 0.7, "end": 1.1}]}}  # fmt: skip
    (tmp_path / "n").mkdir()
    track = NarrationTrack(tmp_path / "n", _synth, align=False)
    timed = asyncio.run(track.extend(SCRIPT, [], {}, until=60.0, bites=bites))
    end = total_seconds(timed, SCRIPT)
    segments = storyboard.window_segments(timed, SCRIPT, 0.0, end)
    heard = [s for s in segments if s.get("bite")]
    assert len(heard) == 1
    segment = heard[0]
    assert segment["text"] == "" and [w["word"] for w in segment["words"]] == ["Hello", "there."]
    assert abs(segment["start"] - timed[1]["bite"]["start"]) < 0.01
    assert segment["bite"]["offset"] == 0.0
    # No narrated word falls inside the clip's shot.
    for other in segments:
        if other is segment:
            continue
        for word in other["words"]:
            assert not (segment["start"] <= word["start"] < segment["end"])
    # Segments still tile the window.
    assert segments[0]["start"] == 0.0 and abs(segments[-1]["end"] - end) < 0.01
    for left, right in zip(segments, segments[1:], strict=False):
        assert left["end"] == right["start"]

    # A window that opens in the middle of the clip picks it up from there.
    mid = timed[1]["bite"]["start"] + 1.0
    late = storyboard.window_segments(timed, SCRIPT, mid, end)
    assert late[0]["bite"]["offset"] == 1.0


def test_only_unapproved_sentences_are_retimed() -> None:
    timeline = [
        {"index": 0, "text": "a", "start": 0.4, "end": 2.4},
        {"index": 1, "text": "b", "start": 2.7, "end": 4.7},
        {"index": 2, "text": "c", "start": 5.0, "end": 7.0},
    ]
    bites = {1: {"material": "m1", "seconds": 4.0}}
    # Nothing may move: the timeline is kept as it is.
    assert retime_for_bites(timeline, bites, movable_from=None) == timeline
    # The sentence was spoken in an approved section: it stays.
    assert retime_for_bites(timeline, bites, movable_from=6.0) == timeline
    # It is in the section being made: everything after it is spoken again.
    assert [e["index"] for e in retime_for_bites(timeline, bites, movable_from=0.0)] == [0, 1]
    # A clip that was withdrawn frees its sentence too.
    had = [dict(e) for e in timeline]
    had[1]["bite"] = {"material": "m1", "start": 5.15, "end": 9.15}
    kept = retime_for_bites(had, {}, movable_from=0.0)
    assert len(kept) == 2 and "bite" not in kept[1]
    # Unchanged clip: nothing is redone.
    assert retime_for_bites(had, bites, movable_from=0.0) == had


def test_the_passage_is_cut_with_picture_and_sound(tmp_path: Path) -> None:
    import subprocess

    from app.reference import analyzer

    source = tmp_path / "source.mp4"
    subprocess.run(  # noqa: S603
        [analyzer._bin("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i",
         "testsrc=size=320x240:rate=30:duration=6", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=6", "-shortest", "-pix_fmt", "yuv420p", str(source)],
        check=True,
    )  # fmt: skip
    video, audio = tmp_path / "out" / "b.mp4", tmp_path / "out" / "b.wav"
    materials.cut_bite(source, video, audio, 1.0, 3.0, 1280, 720, 30)
    assert video.stat().st_size > 1000
    with wave.open(str(audio)) as f:
        assert f.getframerate() == 48000 and f.getnchannels() == 1
        assert abs(f.getnframes() / 48000 - 3.0) < 0.1
