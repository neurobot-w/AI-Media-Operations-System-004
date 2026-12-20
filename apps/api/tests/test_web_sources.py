from app.sections.sourcing import DEFAULT_POLICY, rights_gate
from app.visual import web_sources


def test_pinterest_pins_become_credited_candidates():
    results = [
        {"id": "1", "grid_title": {"format": "More ideas"}},
        {
            "id": "2", "title": "Inside the Antwerp Diamond Center Heist",
            "images": {"orig": {"url": "https://i.pinimg.com/originals/a.jpg", "width": 1200,
                                "height": 630}},
            "pinner": {"full_name": "Pinterest Preview people_com"}, "domain": "people.com",
            "link": "https://people.com/antwerp",
        },
    ]  # fmt: skip
    found = web_sources.pinterest_candidates(results, limit=4)
    assert len(found) == 1
    pin = found[0]
    assert pin.rights_status == "credited_web" and pin.creator == "people.com"
    assert pin.source_url == "https://people.com/antwerp" and pin.width == 1200


def test_youtube_clips_are_short_and_two_per_video():
    entries = [{"id": "abc", "title": "Heist", "duration": 600, "channel": "Lume"},
               {"id": "short", "title": "Teaser", "duration": 12}]  # fmt: skip
    found = web_sources.youtube_candidates(entries, limit=3, taken={})
    assert [c.external_id for c in found] == ["abc"] and found[0].credit == "Lume"
    assert web_sources.youtube_candidates(entries, limit=3, taken={"abc": 2}) == []
    assert web_sources.YOUTUBE_CLIP_SECONDS <= 5
    assert 15 <= web_sources.youtube_start(600) <= 590


def test_credited_web_passes_the_rights_gate_with_a_credit():
    asset = {"provider": "pinterest", "rights_status": "credited_web",
             "source_url": "https://people.com/antwerp", "creator": "people.com"}  # fmt: skip
    assert rights_gate(asset, DEFAULT_POLICY) == ""
    assert rights_gate({**asset, "creator": ""}, DEFAULT_POLICY)
    assert rights_gate(asset, {**DEFAULT_POLICY, "allow_credited_web": False})
    assert web_sources.on_screen_credit(asset) == "Source: people.com"
