"""The cinematic production upgrade: subject, direction, scene plan, new beats, gate, sound."""

# ruff: noqa: E501

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from app.audio import sfx
from app.sections import audio, director, narration, quality, scene_spec, script, storyboard
from app.sections.sourcing import picture_hash, record_years, same_picture, title_key, unsafe_title
from app.sections.subject import anchor_match, clean_names, film_subject, queries_for
from app.storytelling.agents import unsupported_names
from app.storytelling.story_shape import stock_phrase
from app.visual import cinema, origins
from app.visual.look import Look
from PIL import Image

# The profile saved by Reference Intelligence for the production default reference,
# stored as a fixture so the tests use the measured numbers, not invented ones.
PROFILE = json.loads(
    (Path(__file__).parent / "fixtures" / "reference_profile_monochrome.json").read_text()
)
SCRIPT = [
    "On May 5, 1999, Adam Herrman vanished from a mobile home in Towanda, Kansas.",
    "But nobody reported him missing for nearly ten years.",
    "Valerie Herrman told investigators the boy ran away, but the records show the "
    "payments continued.",
    "The adoption file was sealed and no report was ever filed.",
]


# ---------------------------------------------------------------- subject and search
def test_sentence_openers_are_not_people() -> None:
    names = clean_names("On May 5, 1999, Adam Herrman vanished. But In May the search began.")
    assert "Adam Herrman" in names
    assert not [n for n in names if n.startswith(("On ", "In ", "But "))]


def test_subject_comes_from_the_script_not_the_title_words() -> None:
    subject = film_subject("The Boy Who Wasn't Missed: Adam Herrman's Disappearance", SCRIPT)
    assert subject["people"][0] == "Adam Herrman"
    assert any("Towanda" in place for place in subject["places"])
    queries = queries_for(SCRIPT[1], subject)
    assert queries and all("Wasn't Missed" not in q for q in queries)
    assert any("Adam Herrman" in q for q in queries)


def test_a_record_about_someone_else_has_no_anchor() -> None:
    subject = film_subject("Adam Herrman", SCRIPT)
    wrong, _ = anchor_match(subject, "Duncan Family, West Point, Miss. cotton mill, Lewis Hine 1911")
    right, _ = anchor_match(subject, "Search for Adam Herrman, Towanda, Kansas")
    assert wrong == 0.0
    assert right == 1.0


def test_unsafe_titles_old_records_and_mirrored_pictures(tmp_path: Path) -> None:
    clip = {"title": "The Leo Frank Case The Lynching Of A Guilty Man Part 18", "creator": ""}
    assert unsafe_title(clip, SCRIPT[0], "Adam Herrman Towanda Kansas")
    assert not unsafe_title({"title": "Towanda, Kansas main street"}, SCRIPT[0])
    assert record_years("Duncan Family, 1911, cotton mill") == [1911]
    assert title_key("File:Duncan Family, West Point.jpg") == title_key("Duncan Family, West Point")
    picture = Image.fromarray(
        (np.linspace(0, 255, 200 * 160).reshape(160, 200) % 255).astype("uint8")
    )
    picture.save(tmp_path / "a.png")
    picture.resize((120, 96)).save(tmp_path / "b.jpg", quality=70)
    first, second = picture_hash(str(tmp_path / "a.png")), picture_hash(str(tmp_path / "b.jpg"))
    assert first and same_picture(first, second)


# ---------------------------------------------------------------- script
def test_production_notes_are_caught_before_they_are_spoken() -> None:
    assert stock_phrase("Proof note for the editor: display the court order on screen.")
    assert stock_phrase("This film will reconstruct the timeline of the case.")
    assert stock_phrase("Detail the systemic oversight gaps that prevented detection.")
    assert not stock_phrase("Adam Herrman was eleven years old when he vanished.")


def test_names_the_research_never_mentions_are_flagged() -> None:
    research = "Adam Herrman disappeared in 1999. Doug and Valerie Herrman adopted him."
    found = unsupported_names("Social worker Raymond Vance signed the form for Adam Herrman.", research)
    assert found == ["Raymond Vance"]


def test_a_script_with_no_supported_block_is_blocked() -> None:
    summary = script.integrity_summary(
        {
            "status": "BLOCKED_PENDING_ADDITIONAL_RESEARCH",
            "claim_coverage": {"blocks_total": 23, "blocks_with_claim_references": 0},
        }
    )
    assert summary["blocked"] is True
    assert "0 of 23" in summary["reason"]
    assert script.integrity_summary({"status": "PASSED", "claim_coverage": {
        "blocks_total": 10, "blocks_with_claim_references": 9}})["blocked"] is False  # fmt: skip


# ---------------------------------------------------------------- new beat types
def test_sentences_become_the_new_devices() -> None:
    assert cinema.countdown_from(SCRIPT[1])["value"] == 10
    versions = cinema.versions_from(SCRIPT[2])
    assert versions and "ran away" in versions["left"]["text"]
    network = cinema.network_from(
        "Valerie Herrman adopted Adam Herrman.", ["Valerie Herrman", "Adam Herrman"], []
    )
    assert network and len(network["nodes"]) == 2
    assert cinema.redacted_from(SCRIPT[3])["kind"] == "redacted"
    assert cinema.place_for("He lived in a mobile home.") in cinema.PLACES


@pytest.mark.parametrize(
    "beat",
    [
        {"kind": "network", "nodes": [{"name": "Adam Herrman"}, {"name": "Valerie Herrman"}],
         "links": [{"a": 0, "b": 1, "label": "adopted"}]},
        {"kind": "versions", "left": {"title": "The account", "text": "He ran away"},
         "right": {"title": "Against it", "text": "The payments continued"}},
        {"kind": "countdown", "value": 10, "unit": "years", "direction": "up", "label": "unreported"},
        {"kind": "redacted", "phrase": "no report was ever filed", "highlight": "report"},
        {"kind": "atmosphere", "place": "house", "seed": 2},
    ],
)  # fmt: skip
def test_every_new_device_draws_a_lit_moving_frame(beat: dict) -> None:
    scene = origins._Scene("")
    frames = []
    for t in (0.4, 2.6):
        frame = scene.base.copy()
        cinema.DRAW[beat["kind"]](scene, frame, {**beat, "seconds": 4.0}, t)
        frames.append(np.asarray(frame.convert("L"), dtype=np.float32))
    assert frames[1].mean() > 12  # not a black frame
    assert np.abs(frames[1] - frames[0]).mean() > 0.2  # it moves
    assert origins.beat_events({**beat, "seconds": 4.0})  # and it has sound cues


def test_particles_and_transitions_change_the_picture() -> None:
    a = Image.new("RGB", (1280, 720), (20, 20, 24))
    b = Image.new("RGB", (1280, 720), (200, 200, 190))
    before = np.asarray(a).copy()
    cinema.particles(a, seed=3, t=1.0)
    assert np.abs(np.asarray(a).astype(int) - before).sum() > 0
    for kind in cinema.TRANSITIONS:
        early = np.asarray(cinema.transition(b.copy(), a, kind, 0.1)).mean()
        late = np.asarray(cinema.transition(b.copy(), a, kind, 0.95)).mean()
        assert early != late, kind


def test_camera_keyframes_ease_from_start_to_end() -> None:
    plan = cinema.camera_plan("push_to_point", amount=0.08, focus=(0.3, 0.4), easing="expo_out")
    assert plan["start"]["zoom"] == 1.0 and plan["end"]["zoom"] > 1.08
    assert (plan["end"]["cx"], plan["end"]["cy"]) == (0.3, 0.4)
    assert cinema.ease("expo_out", 0.0) == 0.0 and cinema.ease("expo_out", 1.0) == pytest.approx(1.0)
    assert cinema.ease("expo_out", 0.3) > cinema.ease("linear", 0.3) > cinema.ease("ease_in", 0.3)
    row = (np.arange(origins.WIDTH) % 256).astype("uint8")
    frame = Image.fromarray(np.tile(row, (origins.HEIGHT, 1))).convert("RGB")
    moved = cinema.apply_camera(frame, plan, 1.0, 1.0, 1)
    assert moved.size == frame.size and np.asarray(moved).tobytes() != np.asarray(frame).tobytes()


def test_a_scene_with_no_picture_is_not_a_run_of_text_cards() -> None:
    beats = origins.plan_beats(
        narration=" ".join(SCRIPT) + " The house stood empty. Nobody came. The street was quiet. "
        "Years went by in silence.",
        title="Adam Herrman", seconds=40.0, images=[],
    )  # fmt: skip
    kinds = [b["kind"] for b in beats]
    text = sum(b["seconds"] for b in beats if b["kind"] in {"statement", "name", "quote"})
    assert text / sum(b["seconds"] for b in beats) <= 0.4
    assert set(kinds) & {"atmosphere", "countdown", "versions", "redacted", "network"}


# ---------------------------------------------------------------- director and scene plan
def test_the_brief_says_where_every_setting_comes_from() -> None:
    brief = director.film_brief(
        title="Adam Herrman", profile=PROFILE, profile_name="nvidia-scandal v1",
        reference_basis="the default approved reference profile",
        subject=film_subject("Adam Herrman", SCRIPT), edited={"look.accent": "red"},
    )  # fmt: skip
    rows = brief["settings"]
    assert rows["grade.saturation"]["basis"] == director.OBSERVED
    assert rows["grade.saturation"]["value"] == PROFILE["render"]["grade"]["saturation"]
    assert rows["grade.grain"]["basis"] == director.DEFAULT  # the analyser did not measure grain
    assert rows["audio.reference_loudness_lufs"]["value"] == -15.4
    assert rows["audio.delivery_lufs"]["basis"] == director.DEFAULT
    assert rows["visual.vocabulary"]["basis"] == director.INFERRED
    assert rows["look.accent"] == {
        "value": "red", "basis": director.EDITED, "source": "set by a person for this film"
    }  # fmt: skip
    assert set(brief["basis_counts"]) == {"OBSERVED", "INFERRED", "DEFAULT", "EDITED"}
    house = director.film_brief(title="x", profile=None)
    assert "OBSERVED" not in house["basis_counts"]  # nothing is called measured without a profile


def _beats() -> tuple[list[dict], list[str], list[int]]:
    beats = [
        {"kind": "still", "transition": "cut", "seconds": 4.0},
        {"kind": "still", "transition": "whip_left", "seconds": 4.0},
        {"kind": "statement", "text": "Nobody came.", "transition": "zoom", "seconds": 2.0},
        {"kind": "number", "transition": "wipe", "seconds": 4.0},
        {"kind": "atmosphere", "place": "house", "transition": "dissolve", "seconds": 4.0},
        {"kind": "network", "transition": "wipe", "seconds": 4.0},
    ]
    sentences = [
        "Adam Herrman lived in Towanda.", "The family moved in 1998 to a mobile home park.",
        "Nobody came.", "The state paid fifty two thousand dollars over those years.",
        "The house stood at the end of the row for a long time afterwards.",
        "Valerie Herrman adopted Adam Herrman through the state agency.",
    ]  # fmt: skip
    return beats, sentences, [0, 0, 0, 0, 0, 1]


def test_the_director_gives_every_shot_a_reasoned_camera_and_cut() -> None:
    beats, sentences, chapters = _beats()
    decisions = director.direct(
        beats, sentences=sentences, chapters=chapters, look=Look.from_profile(PROFILE)
    )
    assert len(decisions) == len(beats)
    assert all(d["reason"] and d["transition_reason"] and d["camera_reason"] for d in decisions)
    assert decisions[1]["transition"] == "dissolve"  # picture to picture
    assert decisions[2]["transition"] == "cut"  # a short blunt line
    assert decisions[5]["transition"] == "dip_black"  # a new chapter
    assert beats[4].get("riser") is True  # the breath before the chapter turn
    # The reference holds three shots in four still; a figure may hold or push in.
    assert beats[3]["camera"]["move"] in {"static", "push_to_point"}
    house, _, _ = _beats()
    director.direct(house, sentences=sentences, chapters=chapters, look=Look())
    assert house[3]["camera"]["move"] == "push_to_point"
    assert beats[4]["camera"]["move"] == "handheld"
    assert "camera" not in beats[0]  # a picture animates its own camera
    again, _, _ = _beats()
    assert director.direct(
        again, sentences=sentences, chapters=chapters, look=Look.from_profile(PROFILE)
    ) == decisions  # the same plan on every run


def _shot(number: int, kind: str, start: int, frames: int, **beat) -> dict:
    return {
        "shot_id": f"S001-{number:02d}", "kind": kind, "start_frame": start,
        "end_frame": start + frames, "frames": frames, "beat": {"kind": kind, **beat},
        "assets": [], "sound_effects": [{"t": 0.2, "sfx": "thud"}],
        "direction": {"intent": "statement", "reason": "r", "emphasis": 0.5,
                      "transition_reason": "t"},
    }  # fmt: skip


def test_the_scene_plan_is_validated_frame_for_frame() -> None:
    shots = [
        _shot(1, "atmosphere", 0, 90, place="house",
              camera=cinema.camera_plan("handheld"), transition="cut"),
        _shot(2, "countdown", 90, 90, value=10, transition="dip_black", transition_seconds=0.6),
    ]  # fmt: skip
    plan = scene_spec.validate_board(shots, 180, 30)
    assert plan["valid"], plan["problems"]
    spec = shots[1]["scene_spec"]
    assert spec["transition_in"] == {"kind": "dip_black", "frames": 18, "reason": "t"}
    assert spec["audio_cues"][0] == {"frame": 6, "sfx": "thud", "event": "countdown"}
    assert shots[0]["scene_spec"]["renderer"] == "2.5d"
    assert "particles" in shots[0]["scene_spec"]["layers"]

    gap = [_shot(1, "atmosphere", 0, 90), _shot(2, "countdown", 96, 84)]
    assert not scene_spec.validate_board(gap, 180, 30)["valid"]
    no_asset = [_shot(1, "still", 0, 180)]
    report = scene_spec.validate_board(no_asset, 180, 30)
    assert not report["valid"] and "needs an asset" in report["problems"][0]
    unknown = [_shot(1, "hologram", 0, 180)]
    assert not scene_spec.validate_board(unknown, 180, 30)["valid"]


# ---------------------------------------------------------------- repair and the gate
def test_the_plan_is_repaired_at_the_shot_at_fault() -> None:
    beats = [
        {"kind": "number", "_frames": 48, "seconds": 2.0, "text": str(n)} for n in range(5)
    ]
    repairs = storyboard.repair_plan(beats)
    assert [b["kind"] for b in beats][:4] == ["number", "number", "number", "atmosphere"]
    assert repairs and repairs[0]["shot"] == 4 and repairs[0]["problem"] == "repeated_device"
    assert sum(b["_frames"] for b in beats) == 240  # no frame lost
    assert storyboard.interpret("vary the visual treatments")["vary"] is True


def test_qa_states() -> None:
    def f(code: str, severity: str) -> dict:
        return {"code": code, "severity": severity}

    assert quality.qa_state([])["state"] == "PASS"
    assert quality.qa_state([f("word_timing_estimated", "warn")])["state"] == "WARNING"
    assert quality.qa_state([f("identity_unverified", "warn")])["state"] == "HUMAN_REVIEW_REQUIRED"
    assert quality.qa_state([f("too_much_text", "fail")])["state"] == "NEEDS_REPAIR"
    assert quality.qa_state([f("too_much_text", "fail"), f("frame_count", "fail")])["state"] == "BLOCKED"
    # Every repair is a request the revision parser understands: no dead buttons.
    for repair in quality.REPAIRS.values():
        directives = storyboard.interpret(repair["instruction"])
        assert directives["understood"] and not directives["not_interpreted"], repair


def test_a_text_heavy_film_cannot_be_approved() -> None:
    assert {"too_much_text", "scene_spec_invalid", "text_dominates_film"} <= quality.BLOCKING
    findings = [{"code": "too_much_text", "severity": "fail"}]
    assert quality.blocking(findings) == ["too_much_text"]
    board = {
        "frames": 300, "repairs": [],
        "shots": [
            {"kind": "statement", "frames": 200, "transition_in": "cut",
             "direction": {"camera": "static"}},
            {"kind": "still", "frames": 100, "transition_in": "dissolve"},
        ],
    }  # fmt: skip
    review = quality.creative_review(board)
    assert review["text_share"] == 0.667 and review["real_picture_share"] == 0.333
    assert review["most_used_treatment"]["kind"] == "statement"


# ---------------------------------------------------------------- sound
def test_narration_is_evened_out_before_the_mix() -> None:
    rate = narration.RATE
    t = np.arange(rate * 4) / rate
    # Speech-like: loud bursts over a quiet body, slow syllable rhythm.
    syllables = 0.15 + 0.85 * (np.sin(2 * np.pi * 3.1 * t) > 0.75)
    voice = (np.sin(2 * np.pi * 170 * t) * syllables * 0.5).astype(np.float32)
    out = narration.compress(voice)
    assert len(out) == len(voice)
    assert narration.crest_db(out) < narration.crest_db(voice) - 0.5
    assert float(np.abs(narration.level(voice)).max()) <= 0.86


def test_new_effects_exist_and_are_audible() -> None:
    for name in ("flip", "pen", "thud", "riser", "drone", "stamp"):
        assert name in sfx.SFX_NAMES and name in sfx.SFX_GAIN
        sound = sfx.effect(name)
        assert len(sound) > 1000 and float(np.abs(sound).max()) == pytest.approx(1.0, abs=0.05)
    countdown = origins.beat_events({"kind": "countdown", "value": 10, "seconds": 4.0})
    assert {e["sfx"] for e in countdown} == {"flip", "thud"}
    events = origins.beat_events({"kind": "statement", "seconds": 4.0, "riser": True})
    assert {"t": 2.0, "sfx": "riser"} in events


def test_music_cues_carry_their_place_in_the_arc() -> None:
    rows = [{"text": s, "chapter_index": 0} for s in SCRIPT * 3]
    cues = audio.plan_music(rows, palette={"hook": "tension", "body": "pulse", "close": "solemn"})
    assert cues[0]["state"] == "opening"
    assert all(cue["state"] in audio.MUSIC_STATES for cue in cues)
    assert audio.music_state("none", 4, 6, 12) == "silence"
    assert audio.music_state("solemn", 9, 11, 12) == "close"
