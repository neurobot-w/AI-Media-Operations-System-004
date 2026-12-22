"""Each film gets its own world and accent from its script; sentences shaped like a
comparison, a count, a list or a correction get a graphic of their own."""

from __future__ import annotations

from app.visual import film_design, origins
from app.visual.browser_scenes import board, house

TRADE = (
    "The government signs a trade deal worth $30 billion. The minister calls the tariff "
    "a threat to the economy, and the alliance answers with a sanction on every company."
)
SEA = (
    "The ship leaves port and crosses the strait. Under the ice the ocean is warming, and "
    "the scientist on the island measures the climate from a satellite signal."
)


def test_a_film_is_designed_from_its_own_script() -> None:
    trade = film_design.design("The quiet trade war", TRADE)
    sea = film_design.design("The strait nobody watches", SEA)
    assert trade["world"] == "navy" and sea["world"] == "slate"
    assert trade["world"] in board.THEMES and sea["world"] in board.THEMES
    assert trade["accent"] != sea["accent"]
    # The same script always gets the same design: sections of one film match.
    assert film_design.design("The quiet trade war", TRADE) == trade
    assert all(c <= 60 for c in trade["ground"])


def test_the_next_film_does_not_reuse_the_last_films_look() -> None:
    first = film_design.design("The quiet trade war", TRADE)
    second = film_design.design("The quiet trade war, part two", TRADE, [first])
    assert second["accent_name"] != first["accent_name"]
    # A script with nothing to go on still moves away from the last film's world.
    plain = "Nothing in this text names a topic at all."
    one = film_design.design("Untitled", plain)
    two = film_design.design("Untitled", plain, [one])
    assert two["world"] != one["world"]
    assert every_world_has_a_board_theme()


def every_world_has_a_board_theme() -> bool:
    return set(film_design.WORLDS) <= set(board.THEMES)


def test_the_frame_renderer_sits_on_the_films_ground() -> None:
    try:
        origins.set_ground((18, 12, 9), light=False)
        assert origins.ground() == (18, 12, 9)
        assert origins._base_frame().getpixel((5, 5)) != (10, 12, 16)
        origins.set_ground("nonsense")
        assert origins.ground() == origins.BG
    finally:
        origins.set_ground(None)
    assert origins._base_frame().getpixel((3, 3)) == origins.BG


def test_a_sentences_shape_picks_its_graphic() -> None:
    kind, params = house.plan("This was not a trade dispute. It was a divorce.")
    assert kind == "struck" and params["old"] == "a trade dispute" and params["new"] == "a divorce"
    kind, params = house.plan("Canada sells $400 billion to America and $30 billion to Europe.")
    assert kind == "compare"
    assert [p["shown"] for p in params["pair"]] == ["$30 billion", "$400 billion"]
    kind, params = house.plan("Only 9 of the 27 members signed.")
    assert kind == "tally" and (params["count"]["part"], params["count"]["total"]) == (9, 27)
    kind, params = house.plan("They hit steel, aluminium and cars.")
    assert kind == "checklist" and params["items"] == ["steel", "aluminium", "cars"]
    # Not everything with a comma is a list, and durations are not counted in cells.
    assert house.plan("In the end, Canada and Europe signed.") is None
    assert house.plan("For 40 years nothing changed.")[0] == "figure"
    # The 11 of “Apollo 11” is a name: the tally counts the three men, not 11 “lifts”.
    assert house.split_tally("On July 16th, Apollo 11 lifts off with three men on board.")["total"] == 3
    assert house.plan("The street was quiet and the lights were off.") is None
    for kind in ("struck", "compare", "tally", "checklist"):
        assert kind in house.KINDS and kind in house.BUILDERS
