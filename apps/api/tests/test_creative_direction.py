"""Each video gets its own creative direction inside the shared editing style."""

from __future__ import annotations

from app.visual import origins as o
from app.visual.direction import CreativeBrief, build_brief
from app.visual.look import Look
from PIL import Image

VOLCANO = (
    "In 1883 the volcano on the island of Krakatoa tore itself apart. "
    "The crater collapsed into the sea and the coastline vanished under waves. "
    "Around 36,000 people died, and one in four victims lived on the shore."
)
SKINCARE = (
    "Most people treat skin like a surface to polish. "
    "A luxury cream sells for $420 while the same formula costs $12 to make. "
    "One in five customers buys on the brand name alone."
)


def test_briefs_follow_the_script_and_avoid_the_last_video() -> None:
    volcano = build_brief("p1", "The Krakatoa Eruption", VOLCANO)
    skincare = build_brief("p2", "Why Skincare Costs So Much", SKINCARE, [volcano.to_dict()])
    assert volcano.motif != skincare.motif
    assert volcano.accent_name != skincare.accent_name
    assert "terrain" in volcano.signatures
    assert {"blocks", "crowd"} <= set(skincare.signatures)
    # Same script again right after itself: the accent moves on.
    again = build_brief("p3", "The Krakatoa Eruption", VOLCANO, [volcano.to_dict()])
    assert again.accent_name != volcano.accent_name
    assert CreativeBrief.from_dict(volcano.to_dict()) == volcano


def test_plan_beats_draws_people_places_and_3d_figures_from_the_brief() -> None:
    volcano = build_brief("p1", "The Krakatoa Eruption", VOLCANO)
    skincare = build_brief("p2", "Why Skincare Costs So Much", SKINCARE, [volcano.to_dict()])
    a = [b["kind"] for b in o.plan_beats(narration=VOLCANO, title="K", seconds=15, brief=volcano)]
    b = [
        b["kind"]
        for b in o.plan_beats(narration=SKINCARE, title="S", seconds=15, brief=skincare.to_dict())
    ]
    assert "terrain" in a and "crowd" in a
    assert "blocks" in b and "crowd" in b
    assert a != b
    # Without a brief the plan is unchanged: no new kinds appear.
    plain = [x["kind"] for x in o.plan_beats(narration=SKINCARE, title="S", seconds=15)]
    assert not {"crowd", "terrain", "blocks"} & set(plain)


def test_new_kinds_render_and_the_accent_survives_black_and_white() -> None:
    look = Look(profile="ref v1", saturation=0.0)
    brief = build_brief("p2", "Why Skincare Costs So Much", SKINCARE)
    o.set_accent(brief.accent)
    try:
        scene = o._Scene("TEST")
        beats = o.plan_beats(narration=SKINCARE, title="S", seconds=15, brief=brief)
        for number, beat in enumerate(beats):
            beat["_index"] = number
            frame = o.render_frame(scene, beat, 2.5, 4.0, index=number, look=look)
            assert isinstance(frame, Image.Image) and frame.size == (o.WIDTH, o.HEIGHT)
            if beat["kind"] in {"crowd", "blocks"}:
                pixels = frame.resize((320, 180)).getdata()
                coloured = sum(1 for r, g, b in pixels if max(r, g, b) - min(r, g, b) > 60)
                assert coloured > 50, beat["kind"]
    finally:
        o.set_accent(None)


def test_thumbnails_use_one_or_two_words_and_three_distinct_looks() -> None:
    from app.video.presentation import LONG_SIZE, SHORT_SIZE, draw_thumbnail, punch_words

    words = punch_words({"text": "THE VOLCANO THAT KILLED", "accent": "KILLED"})
    assert len(words) == 2 and "KILLED" in words
    assert punch_words({"text": "STILL ALIVE", "accent": "ALIVE"}) == ["STILL", "ALIVE"]
    frame = Image.new("RGB", (1280, 720), (20, 20, 24))
    looks = []
    for layout in range(3):
        for size in (LONG_SIZE, SHORT_SIZE):
            image = draw_thumbnail(
                frame, {"text": "STILL ALIVE", "accent": "ALIVE"}, layout=layout, size=size
            )
            assert image.size == size
        looks.append(image.resize((32, 18)).tobytes())
    assert len(set(looks)) == 3
