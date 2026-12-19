"""The fixes from the review of the first section-by-section film."""

from __future__ import annotations

import httpx
import numpy as np

from app.sections import audio, render, script, storyboard
from app.sections.sourcing import Sourcing, _depicts_person, _http_status, period_year
from app.visual import origins


def _beat(kind: str, frames: int, **extra) -> dict:
    return {"kind": kind, "_frames": frames, "seconds": frames / 24, **extra}


def test_text_cards_fold_into_the_neighbouring_picture() -> None:
    beats = [
        _beat("still", 48, images=["a.jpg"]),
        _beat("statement", 96, text="One"),
        _beat("statement", 72, text="Two"),
        _beat("still", 48, images=["b.jpg"]),
    ]
    out = storyboard.limit_text_cards(beats, storyboard.TEXT_SHARE)
    total = sum(b["_frames"] for b in out)
    text = sum(b["_frames"] for b in out if b["kind"] in storyboard.TEXT_KINDS)
    assert total == 264  # no frame lost
    assert text / total <= storyboard.TEXT_SHARE
    assert any(b.get("absorbed_text_card") for b in out)


def test_cards_become_drawn_places_when_a_section_has_no_picture() -> None:
    # The review film was 93 % text cards because a section with no picture kept them.
    beats = [_beat("statement", 48, text="One"), _beat("name", 48, text="Two")]
    out = storyboard.limit_text_cards(beats, 0.08)
    assert sum(b["_frames"] for b in out) == 96
    assert all(b["kind"] == "atmosphere" for b in out)
    assert out[0]["replaced_text_card"] is True


def test_remaining_cards_sit_on_the_nearest_picture() -> None:
    beats = [_beat("statement", 24, text="x"), _beat("still", 48, images=["p.jpg"])]
    storyboard._give_cards_a_backdrop(beats)
    assert beats[0]["backdrop"] == "p.jpg"


def test_a_text_card_is_not_measured_as_black() -> None:
    scene = origins._Scene("")
    frame = origins.render_frame(scene, {"kind": "statement", "text": "A line"}, 0.0, 3.0)
    luma = np.asarray(frame.convert("L"), dtype=float)
    # blackdetect pix_th=0.07 on limited range is about luma 31; the empty lead-in
    # frame of a card must be well above it nearly everywhere.
    assert (luma < 31).mean() < 0.1


def test_no_caption_under_a_card_that_already_shows_the_words() -> None:
    word = {"word": "Hello.", "start": 0.0, "end": 0.4}
    later = {"word": "Bye.", "start": 1.0, "end": 1.4}
    chunks = render.caption_chunks(
        [
            {"kind": "statement", "word_alignment": [word]},
            {"kind": "still", "word_alignment": [later]},
        ]
    )
    assert [c["text"] for c in chunks] == ["Bye."]


def test_review_requests_are_understood() -> None:
    first = storyboard.interpret(
        'no 3d, no image alignment with the script "body laying in the compactor" '
        "we see just images not a representation on the script"
    )
    assert first["allow_3d"] is False
    assert first["strict_match"] and first["replace_assets"]
    assert first["show"] == ["body laying in the compactor"]
    assert storyboard.interpret("too much text")["text_share"] < storyboard.TEXT_SHARE
    assert storyboard.interpret("show the body in the compactor")["show"] == [
        "body in the compactor"
    ]


def test_status_and_retry_after_are_read_through_the_cause_chain() -> None:
    request = httpx.Request("GET", "https://example.org")
    response = httpx.Response(429, headers={"retry-after": "12"}, request=request)
    inner = httpx.HTTPStatusError("slow down", request=request, response=response)
    try:
        try:
            raise inner
        except httpx.HTTPStatusError as exc:
            raise RuntimeError("did not answer") from exc
    except RuntimeError as outer:
        assert _http_status(outer) == (429, 12.0)


def test_a_throttled_source_rests_and_is_reported() -> None:
    sourcing = Sourcing(image_sources=[("openverse", object()), ("wikimedia", object())],
                        video_sources=[])  # fmt: skip
    request = httpx.Request("GET", "https://example.org")
    error = httpx.HTTPStatusError(
        "x", request=request, response=httpx.Response(429, request=request)
    )
    assert "429" in sourcing._failed("openverse", error)
    assert sourcing._cooling_down("openverse")
    assert not sourcing.health()["mostly_down"]
    sourcing._failed("wikimedia", error)
    assert sourcing.health()["mostly_down"]
    sourcing._answered("openverse")
    assert "openverse" not in sourcing.health()["down"]


def test_person_records_and_period() -> None:
    assert _depicts_person("Portrait of Emily, Countess of Kildare")
    assert not _depicts_person("Garbage compactor at a loading dock")
    assert period_year(["In 2003 she moved.", "That night was cold."]) == 2003


def test_music_follows_the_genre_palette_and_opens_with_music() -> None:
    sentences = [{"index": i, "text": f"Sentence {i}.", "chapter": "c"} for i in range(20)]
    palette = {"hook": "tension", "body": "pulse", "turn": "reveal", "close": "solemn"}
    plan = audio.plan_music(sentences, palette=palette)
    moods = [cue["mood"] for cue in plan]
    assert moods[0] == "tension" and plan[0]["first_sentence"] == 0
    assert "pulse" in moods and moods[-1] == "solemn"
    assert "none" not in moods


def test_script_lint_removes_template_lines_and_repeats() -> None:
    sentences = [
        {"index": 0, "text": "Her shift ended at midnight on 14 March."},
        {"index": 1, "text": "Let's open the case."},
        {"index": 2, "text": "Her shift ended at midnight on 14 March, as noted."},
        {"index": 3, "text": "The building's cameras recorded nothing after 1 a.m."},
    ]
    kept, removed = script.lint(sentences, "A young woman spent the night")
    assert [s["text"] for s in kept] == [
        "Her shift ended at midnight on 14 March.",
        "The building's cameras recorded nothing after 1 a.m.",
    ]
    assert [s["index"] for s in kept] == [0, 1]
    assert len(removed) == 2


def test_master_reaches_the_loudness_target(tmp_path) -> None:
    import subprocess
    from pathlib import Path

    quiet = tmp_path / "quiet.wav"
    subprocess.run(  # noqa: S603
        [render._ffmpeg(), "-y", "-loglevel", "error",
         "-f", "lavfi", "-i", "anoisesrc=color=pink:amplitude=0.05:d=8",
         "-f", "lavfi", "-i", "sine=f=220:d=8",
         "-filter_complex", "[0][1]amix=inputs=2,volume=0.4", "-ar", "48000", str(quiet)],
        check=True,
    )  # fmt: skip
    report = render.master_audio(quiet, Path(tmp_path / "master.wav"), -14.0, -1.5)
    after = report["measured_after"]
    assert abs(after["lufs"] + 14.0) <= 0.5
    assert after["true_peak"] <= -1.0
