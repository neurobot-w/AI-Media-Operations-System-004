# ruff: noqa: E501
"""The story board: one travelling camera over a passage, cards chosen from the script,
and the sound cues each beat carries into the mix."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest
from app.sections import audio
from app.visual import origins
from app.visual.browser_scenes import board, browser, film


def test_the_look_follows_the_story() -> None:
    assert board.theme_for("The band sold out the festival and the album kept streaming") == "paper"
    assert board.theme_for("The killer was never found and the police closed the trial") == "noir"
    assert board.theme_for("The company raised a billion from investors") == "navy"
    assert board.theme_for("") == "navy"


@pytest.mark.parametrize(
    ("beat", "kind"),
    [
        ({"kind": "statement", "text": "Tickets went from 2,026 shillings to 25,026 shillings."}, "bars"),
        ({"kind": "statement", "text": "The farewell year pulled 16,000 people to the grounds."}, "units"),
        ({"kind": "statement", "text": "It cost 9 million shillings to secure the grounds."}, "figure"),
        ({"kind": "statement", "text": "The band played from 2019 until 2023."}, "ruler"),
        ({"kind": "statement", "text": "Nobody saw it coming."}, "headline"),
        ({"kind": "quote", "text": "It was never a breakup.", "speaker": "Polycarp"}, "quote"),
        ({"kind": "name", "text": "Bien Aime Baraza", "role": "Singer"}, "person"),
        ({"kind": "year", "value": "2023", "label": "The break"}, "ruler"),
    ],
)
def test_each_card_is_chosen_from_what_the_sentence_says(beat: dict, kind: str) -> None:
    element = board.element_for(beat, index=0)
    assert element is not None and element.kind == kind


def test_a_document_is_stamped_only_when_it_is_a_record() -> None:
    court = board.document("The court found him liable.", "ruling", "2021")
    article = board.document("VIP tickets brought in 22 million.", "Business Daily", "2025")
    assert "class='stamp'" in court.html
    assert "class='stamp'" not in article.html


def test_passages_break_at_limits_and_gaps() -> None:
    beats = [{"kind": "statement", "text": f"Line {i} of the story.", "seconds": 5.0} for i in range(10)]
    runs = board.plan_run(beats, [0, 1, 2, 4, 5, 6, 7, 8, 9])
    assert [[i for i, _ in run] for run in runs] == [[0, 1, 2], [4, 5, 6, 7, 8, 9]]
    long = [{"kind": "statement", "text": "A long line.", "seconds": 20.0} for _ in range(4)]
    assert [len(r) for r in board.plan_run(long, [0, 1, 2, 3])] == [2, 2]
    many = [{"kind": "statement", "text": "Short.", "seconds": 2.0} for _ in range(9)]
    assert [len(r) for r in board.plan_run(many, list(range(9)))] == [board.MAX_RUN_BEATS, 2]


def test_planning_the_board_gives_every_flight_a_sweep_and_joins_beats_with_cuts() -> None:
    beats = [
        {"kind": "chapter", "text": "The tickets", "number": 2, "seconds": 3.0, "transition": "dip_black"},
        {"kind": "statement", "text": "He spent nine million shillings.", "seconds": 5.0, "transition": "whip_left"},
        {"kind": "statement", "text": "The farewell year pulled 16,000 people.", "seconds": 6.0, "transition": "push"},
        {"kind": "quote", "text": "It was a hiatus.", "speaker": "Polycarp", "seconds": 5.0, "transition": "wipe"},
        {"kind": "map", "seconds": 4.0},
    ]
    passages = film.plan_board(beats, theme="navy", accent=(227, 163, 59), label="The tickets")
    assert [p["indices"] for p in passages] == [[1, 2, 3]]
    assert beats[1]["transition"] == "whip_left"
    assert beats[2]["transition"] == beats[3]["transition"] == "cut"
    for beat in beats[2:4]:
        assert {"t": 0.0, "sfx": "whoosh", "flight": True} in beat["sfx_events"]
    assert "sfx_events" not in beats[0] and "sfx_events" not in beats[4]
    # The same beats planned again give the same passage: sound before picture is safe.
    again = film.plan_board([dict(b) for b in beats], theme="navy", accent=(227, 163, 59),
                            label="The tickets")  # fmt: skip
    assert again[0]["scene"] == passages[0]["scene"]
    scene = passages[0]["scene"]
    assert scene["kind"] == "board" and "The tickets".upper() in scene["html"].upper()


def test_a_beat_plays_the_cues_the_board_planned() -> None:
    beat = {"kind": "statement", "transition": "cut", "seconds": 5.0,
            "sfx_events": [{"t": 0.0, "sfx": "whoosh", "flight": True}, {"t": 1.2, "sfx": "paper"},
                           {"t": 2.0, "sfx": "not-a-sound"}]}  # fmt: skip
    events = origins.beat_events(beat)
    assert {"t": 0.0, "sfx": "whoosh", "flight": True} in events
    assert {"t": 1.2, "sfx": "paper"} in events
    assert all(e["sfx"] != "not-a-sound" for e in events)


def _shots(count: int, length: float = 5.0) -> list[dict]:
    return [{"shot_id": f"S{i}", "start_seconds": i * length, "kind": "footage",
             "transition_in": "cut"} for i in range(count)]  # fmt: skip


def test_a_travelling_camera_earns_more_sweeps_than_unrelated_cuts() -> None:
    shots = _shots(8)
    flights = [{"t": i * 5.0, "sfx": "whoosh", "flight": True} for i in range(1, 8)]
    placed, _ = audio.select_events(flights, shots, {})
    assert len(placed) >= 4
    plain = [{"t": i * 5.0, "sfx": "whoosh"} for i in range(1, 8)]
    placed, dropped = audio.select_events(plain, shots, {})
    assert len(placed) == 2 and dropped


def test_the_music_breathes_before_a_new_cue() -> None:
    spans = [
        {"cue_id": "C1", "mood": "tension", "purpose": "", "source": "bed", "variant": 0,
         "start": 0.0, "end": 10.0},
        {"cue_id": "C2", "mood": "reveal", "purpose": "", "source": "bed", "variant": 1,
         "start": 10.0, "end": float("inf")},
    ]  # fmt: skip
    music, _ = audio.music_stem(spans, [], 0.0, 20.0)
    rate = len(music) / 20.0

    def level(a: float, b: float) -> float:
        part = music[int(a * rate): int(b * rate)]
        return float((part**2).mean() ** 0.5)

    assert level(9.6, 9.9) < 0.35 * level(5.0, 8.0)


@pytest.mark.skipif(browser.find_browser() is None or not shutil.which("ffmpeg"),
                    reason="needs Chromium and ffmpeg")  # fmt: skip
def test_a_passage_is_rendered_once_and_cut_into_beats(tmp_path: Path) -> None:
    beats = [
        {"kind": "statement", "text": "Nobody saw it coming.", "seconds": 1.2},
        {"kind": "statement", "text": "It cost 9 million shillings.", "seconds": 1.0},
    ]
    result = asyncio.run(film.restyle(beats, folder=tmp_path, label="Test", accent=(227, 163, 59),
                                      theme="navy", parallel=1))  # fmt: skip
    assert result["drawn"] == ["statement", "statement"]
    for beat, frames in zip(beats, (36, 30), strict=True):
        assert beat["kind"] == "footage" and beat["own_look"]
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
             "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", beat["clip"]],
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        assert abs(int(out.stdout.strip()) - frames) <= 1
    assert beats[1]["transition"] == "cut" and beats[1]["sfx_events"]


def test_a_board_that_will_not_draw_is_retried_then_drawn_beat_by_beat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tries: list[int] = []
    made: list[float] = []

    async def stumbles(passage: dict, folder: Path, fps: int, parts: int) -> list[Path]:
        tries.append(parts)
        raise browser.SceneFailed("page never became ready")

    async def one(scene: dict, pictures: dict, seconds: float, folder: Path, fps: int) -> Path:
        made.append(seconds)
        return folder / f"{len(made)}.mp4"

    monkeypatch.setattr(film, "_render_passage", stumbles)
    monkeypatch.setattr(film, "_render_one", one)
    beats = [
        {"kind": "statement", "text": "Nobody saw it coming.", "seconds": 2.0},
        {"kind": "statement", "text": "It cost 9 million shillings.", "seconds": 2.0},
    ]
    result = asyncio.run(film.restyle(beats, folder=tmp_path, label="Test", accent=(227, 163, 59),
                                      theme="navy", parallel=2))  # fmt: skip
    assert tries == [3, 1]
    assert result["drawn"] == ["statement", "statement"]
    assert all(beat["kind"] == "footage" for beat in beats)  # never a lone zoomed picture
