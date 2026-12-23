"""3D and drawn scenery only where the story is set there; real pictures otherwise."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.sections import quality, storyboard
from app.sections.subject import film_subject, full_names, queries_for
from app.visual import faces, origins
from PIL import Image

LINES = [
    "Their meeting was a warm exchange, and fans were thrilled to see Idris' respect for "
    'the OG, as he even referred to him as "Uncle Denzel."',
    "Check out Idris' hilarious recollection of their meeting here.",
    'The film became a sensation, alongside "Come".',
]
SCRIPT = [
    "Idris Elba met Denzel Washington on the set of American Gangster.",
    "Denzel Washington did not blink, and Idris Elba noticed.",
    *LINES,
]
SUBJECT = film_subject("Bro Really Thinks Denzel Is Scared", SCRIPT)


def test_two_actors_meeting_never_becomes_a_corridor_or_3d() -> None:
    beats = origins.plan_beats(narration=" ".join(LINES), title="Denzel", seconds=20.0, images=[])
    kinds = {b["kind"] for b in beats}
    assert not kinds & {"atmosphere", "redacted", "terrain", "crowd", "blocks"}
    assert not any(pattern.search(line) for line in LINES for _, pattern in storyboard._THREE_D)


@pytest.mark.parametrize(
    "line",
    ["The company raised capital.", "The agency said no.", "Workers were paid late.",
     "The political landscape changed.", "He built an empire.", "It was the talk of the city."],
)  # fmt: skip
def test_a_word_alone_does_not_ask_for_3d(line: str) -> None:
    assert not any(pattern.search(line) for _, pattern in storyboard._THREE_D)


@pytest.mark.parametrize(
    ("line", "template"),
    [("Inside the old factory, the machines stopped.", "factory"),
     ("They walked across the desert for nine days.", "terrain"),
     ("Thousands of workers marched on the gates.", "crowd")],
)  # fmt: skip
def test_a_sentence_set_in_a_place_may_use_3d(line: str, template: str) -> None:
    assert [n for n, pattern in storyboard._THREE_D if pattern.search(line)] == [template]


def test_drawn_land_needs_the_story_to_be_there() -> None:
    assert origins._LAND.search("They lived on the island of Krakatoa.")
    assert not origins._LAND.search("He was buried under a mountain of debt.")
    assert not origins._LAND.search("He looked out on a sea of fans.")


def test_nicknames_and_first_names_are_searched_by_full_name() -> None:
    assert SUBJECT["people"] and all("Uncle" not in p for p in SUBJECT["people"])
    assert full_names(LINES[0], SUBJECT) == ["Idris Elba", "Denzel Washington"]
    assert queries_for(LINES[1], SUBJECT)[0] == "Idris Elba"
    family = {"people": ["Adam Herrman", "Valerie Herrman", "Will Smith"]}
    assert full_names("The Herrman house stood empty. Will it sell?", family) == []


def test_a_sentence_returns_to_a_picture_of_the_right_person(tmp_path: Path) -> None:
    def picture(name: str) -> dict:
        path = tmp_path / f"{name}.jpg"
        path.write_bytes(b"x")
        return {"asset_id": name, "media_kind": "image", "asset_type": "photo", "title": name,
                "record": f"{name} at a premiere", "path": str(path)}  # fmt: skip

    pool = storyboard.remember_film_pictures(
        [], {0: [picture("Idris Elba"), picture("Unused")]}, {"Idris Elba"}
    )
    assert [p["asset_id"] for p in pool] == ["Idris Elba"]
    needs = [
        {"identity_required": ["Denzel Washington"], "pictures": 1},
        {"identity_required": ["Idris Elba"], "pictures": 1},
    ]
    assets: dict = {}
    added = storyboard.reuse_film_pictures(needs, assets, pool, set())
    assert [a["segment"] for a in added] == [1] and added[0]["reused_from_film"]
    assert not assets.get(0)
    assert not storyboard.reuse_film_pictures(needs, {}, pool, {"Idris Elba"})  # refused by review


def test_a_section_without_pictures_asks_for_one() -> None:
    assert "no_picture_found" in quality.REPAIRS
    assert "no_picture_found" not in quality.BLOCKING


def test_a_sentence_about_one_person_never_shows_the_other() -> None:
    rows = [
        {"asset_id": n, "media_kind": "image", "record": f"{n} portrait", "path": n}
        for n in ("Idris Elba", "Denzel Washington")
    ]
    fits = storyboard.fitting_pictures
    assert fits({"identity_required": ["Denzel Washington"]}, rows) == [rows[1]]
    both = fits({"identity_required": ["Denzel Washington", "Idris Elba"]}, rows)
    assert both == [rows[1], rows[0]]  # the person named first comes first
    assert fits({"identity_required": []}, rows) == rows


def test_people_with_a_picture_are_not_drawn_as_name_boxes(tmp_path: Path) -> None:
    path = tmp_path / "a.jpg"
    Image.new("RGB", (1200, 800), (90, 60, 50)).save(path)
    line = "Idris Elba met Denzel Washington in New York."
    beats = origins.plan_beats(narration=line, title="T", seconds=5.0, images=[str(path)])
    assert "network" not in {b["kind"] for b in beats}


def test_the_crop_keeps_the_face(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(faces, "largest_face", lambda path: (0.5, 0.15, 640, 960))
    x, y = faces.centering("p.jpg", (1920, 1080))
    top = y * (2880 - 1080)
    assert x == 0.5 and top <= 0.15 * 2880 - 200  # the head has room above it
    monkeypatch.setattr(faces, "largest_face", lambda path: None)
    assert faces.centering("p.jpg", (1920, 1080)) is None
