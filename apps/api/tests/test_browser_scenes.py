"""Motion-graphic shots: what gets a graphic, what a written scene must pass, rendering."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from PIL import Image

from app.services.llm.base import LLMRequest, LLMResponse
from app.visual.browser_scenes import author, browser, house, shots

needs_browser = pytest.mark.skipif(
    browser.find_browser() is None, reason="Chromium is not installed here"
)
EXAMPLE = json.loads(
    (Path(author.__file__).with_name("examples") / "blockade.json").read_text(encoding="utf-8")
)


def test_a_sentence_gets_the_graphic_that_explains_it() -> None:
    assert house.plan("He said, “I will never sell this house to anyone.”")[0] == "quote"
    assert house.plan("The department spent $851,344 on overtime.")[0] == "figure"
    assert house.plan("On March 28, 2023, the baby was found.")[0] == "calendar"
    assert house.plan("The July 2025 memo named no new suspects.")[0] == "document"
    assert house.plan("Crowds grew from 2021 to 2024 without a break.")[0] == "timeline"
    assert house.plan("The street was quiet and the lights were off.") is None
    web = house.plan("A, B and C met.", names=["Visa", "PayPal", "WikiLeaks"], subject="WikiLeaks")
    assert web and web[0] == "network" and web[1]["centre"] == "WikiLeaks"


def test_the_same_kind_is_not_drawn_twice_running() -> None:
    text = "On March 28, 2023, the autopsy report was signed."
    assert house.plan(text)[0] == "document"
    assert house.plan(text, avoid="document")[0] == "calendar"


def test_the_figure_is_the_sentences_own_number() -> None:
    number = house.split_figure("In 2023 the VIP tickets brought in 22 million shillings.")
    assert number and number["value"] == 22 and number["suffix"] == "million"
    assert number["unit"] == "shillings"
    assert house.split_figure("It happened in 2023.") is None
    assert house.split_date("on the 17th of December")["day"] == "17"


def test_a_written_scene_may_not_reach_outside_the_page() -> None:
    assert author.static_problems(EXAMPLE) == []
    for bad in ("<script src=x></script>", "fetch('http://a')", "@import url(x)", "<iframe>"):
        assert author.static_problems({"html": bad, "css": "", "js": ""})


def test_test_frames_catch_what_would_ruin_the_shot(tmp_path: Path) -> None:
    for name, shade in (("a.jpg", 0), ("b.jpg", 0)):
        Image.new("RGB", (192, 108), (shade, shade, shade)).save(tmp_path / name)
    result = {
        "frames": [tmp_path / "a.jpg", tmp_path / "b.jpg"],
        "reports": [{
            "errors": ["ReferenceError: x is not defined"], "tweens": 1,
            "texts": [
                {"text": "Too low", "x": 100, "y": 900, "w": 200, "h": 60, "size": 40,
                 "outside": False},
                {"text": "Off the edge", "x": 1900, "y": 100, "w": 200, "h": 60, "size": 40,
                 "outside": True},
                {"text": "It cost $999,999", "x": 100, "y": 300, "w": 200, "h": 60, "size": 40,
                 "outside": False},
            ],
        }],
    }  # fmt: skip
    found = " ".join(author.frame_problems(result, sentence="It cost $5,000."))
    for expected in ("error", "animates", "caption band", "outside the frame", "999999",
                     "blank", "nothing moves"):  # fmt: skip
        assert expected in found, expected


class _Writer:
    """Stands in for the director model: a broken scene first, then a good one."""

    name, model_name, configured = "anthropic", "fake-director", True

    def __init__(self, scenes: list[dict[str, str]], accept: bool = True) -> None:
        self.scenes, self.accept, self.calls, self.images = scenes, accept, [], 0

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.calls.append(request.purpose)
        if request.purpose == "scene_art_review":
            self.images += len(request.images)
            content = json.dumps({"acceptable": self.accept, "fixes": ["More space."]})
        else:
            scene = self.scenes[min(len(self.scenes) - 1, self.calls.count("scene_author") - 1)]
            content = json.dumps({k: scene[k] for k in ("html", "css", "js")})
        return LLMResponse(content=content, provider="anthropic", model=self.model_name,
                           duration_ms=1.0, fallback_used=False,
                           request_id=request.request_id)  # fmt: skip

    async def close(self) -> None:
        return None


SENTENCE = (
    "PayPal blocked the account on 4 Dec, Mastercard on 6 Dec and Visa on 7 Dec 2010; "
    "exhibit 04 shows one route left open."
)


@needs_browser
def test_the_model_is_sent_back_until_its_scene_passes(tmp_path: Path) -> None:
    broken = {"html": "<div class='vignette'></div><p>Hello there</p>", "css": "",
              "js": "tl.to(nothing_defined,{x:1});"}  # fmt: skip
    writer = _Writer([broken, EXAMPLE])
    scene = asyncio.run(author.write(
        writer, sentence=SENTENCE, label="The blockade", seconds=4.0, accent=(232, 131, 58),
        folder=tmp_path, rounds=2,
    ))  # fmt: skip
    assert scene is not None and scene["author"]["rounds"] == 2
    assert scene["author"]["history"][0]["problems"]
    assert writer.calls == ["scene_author", "scene_author", "scene_art_review"]
    assert writer.images == 2  # the art director is shown the two test frames


@needs_browser
def test_a_scene_that_never_passes_falls_back_to_the_house_scene(tmp_path: Path) -> None:
    writer = _Writer([EXAMPLE], accept=False)
    text = "The department spent $851,344 on overtime in a single month."
    record = asyncio.run(shots.make(
        text=text, planned=shots.wants(text), label="Chapter two", number=3, seconds=1.0,
        accent=(232, 131, 58), folder=tmp_path / "work", output=tmp_path / "shot.mp4",
        provider=writer, rounds=1, fps=10,
    ))  # fmt: skip
    assert record and record["written_by"] == "house scene" and record["kind"] == "figure"
    assert (tmp_path / "shot.mp4").stat().st_size > 2000
    assert record["frames"] == 10 and record["width"] == 1920


@needs_browser
def test_every_house_scene_draws_inside_the_frame_and_above_the_captions(tmp_path: Path) -> None:
    samples = [
        ("He wrote: “You would not stand to get more than pocket change at this stage.”", []),
        ("The July 2025 memo from the Justice Department named no new suspects.", []),
        ("The department spent $851,344 on overtime in a single month.", []),
        ("On March 28, 2023, the baby was found in the hospital bathroom.", []),
        ("The first festival in 2021 was small, but by 2024 it had tripled.", []),
        ("PayPal, Visa and Mastercard cut off WikiLeaks.",
         ["WikiLeaks", "PayPal", "Visa", "Mastercard"]),
        ("This was not a trade dispute. It was a divorce.", []),
        ("Canada sells $400 billion to America and only $30 billion to Europe.", []),
        ("Only 9 of the 27 members signed the first draft that winter.", []),
        ("Tariffs landed on lumber, dairy, steel, and energy within a week.", []),
    ]  # fmt: skip
    seen = set()
    for number, (text, names) in enumerate(samples):
        kind, params = house.plan(text, names=names, subject="WikiLeaks", avoid="calendar"
                                  if number == 4 else "")  # fmt: skip
        seen.add(kind)
        scene = house.build(kind, params, label="Chapter one", number=number + 1)
        result = asyncio.run(browser.stills(
            scene, seconds=5.0, folder=tmp_path / str(number), moments=(0.3, 0.98)
        ))  # fmt: skip
        assert author.frame_problems(result, sentence=text, label="Chapter one") == [], kind
    assert seen == set(house.KINDS)
