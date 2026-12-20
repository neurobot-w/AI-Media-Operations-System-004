from app.sections.service import _palette
from app.visual import footage, origins
from PIL import Image


def _pictures(tmp_path):
    colour = Image.new("RGB", (320, 180), (30, 90, 200))
    colour.paste((220, 60, 40), (160, 0, 320, 180))
    grey = Image.linear_gradient("L").resize((320, 180)).convert("RGB")
    paths = {"colour": tmp_path / "c.png", "grey": tmp_path / "g.png"}
    colour.save(paths["colour"])
    grey.save(paths["grey"])
    return paths


def test_colour_pictures_keep_colour_and_prints_stay_duotone(tmp_path):
    paths = _pictures(tmp_path)
    kept = origins.prepare_photo(paths["colour"], (320, 180))
    assert footage.is_colour(kept)
    assert not footage.is_colour(origins.prepare_photo(paths["grey"], (320, 180)))
    assert not footage.is_colour(origins.prepare_photo(paths["colour"], (320, 180), "mono"))


def test_the_film_grade_follows_most_of_its_pictures(tmp_path):
    paths = _pictures(tmp_path)
    memory: dict = {}
    chosen = {0: [{"media_kind": "image", "path": str(paths["colour"])}],
              1: [{"media_kind": "image", "path": str(paths["colour"])}]}  # fmt: skip
    assert _palette(chosen, memory) == "colour"
    grey = {0: [{"media_kind": "image", "path": str(paths["grey"])}] * 5}
    assert _palette(grey, memory) == "mono" and memory["colour_votes"] == [2, 7]
    assert _palette({}, {}) == "auto"
