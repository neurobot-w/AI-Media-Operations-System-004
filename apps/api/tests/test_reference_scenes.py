import numpy as np
from app.audio import music_library
from app.sections import storyboard
from app.video.presentation import _thumbnail_word
from app.visual import origins, scenes
from PIL import Image


def _pictures(tmp_path, count):
    paths = []
    for i in range(count):
        image = Image.new("RGB", (400, 300), (40 + 50 * i, 90, 160 - 30 * i))
        path = tmp_path / f"p{i}.png"
        image.save(path)
        paths.append(str(path))
    return paths


def test_a_long_still_becomes_a_board_for_a_case_story(tmp_path):
    pictures = _pictures(tmp_path, 4)
    memory: dict = {}
    beat = {"kind": "still", "images": pictures[:1], "seconds": 5.0}
    assert storyboard._compose_scene(beat, pictures, "The Antwerp Diamond Heist", memory)
    assert beat["kind"] == "evidence_board" and len(beat["images"]) == 4
    second = {"kind": "still", "images": pictures[1:2], "seconds": 5.0}
    assert storyboard._compose_scene(second, pictures, "The Antwerp Diamond Heist", memory)
    assert second["kind"] == "collage" and len(second["images"]) == 2
    short = {"kind": "still", "images": pictures[:1], "seconds": 2.0}
    assert not storyboard._compose_scene(short, pictures, "x", memory)


def test_board_and_collage_render_and_move(tmp_path):
    pictures = _pictures(tmp_path, 4)
    scene = origins._Scene("test")
    for kind in ("evidence_board", "collage"):
        beat = {"kind": kind, "images": pictures, "seconds": 5.0, "_index": 0}
        frames = []
        for t in (0.5, 2.5, 4.5):
            frame = scene.base.copy()
            scenes.DRAW[kind](scene, frame, beat, t)
            frames.append(np.asarray(frame, dtype=np.int16))
        assert np.abs(frames[0] - frames[1]).mean() > 1.0  # pictures arrive
        assert np.abs(frames[1] - frames[2]).mean() > 0.2  # the camera keeps moving


def test_music_library_takes_long_open_licence_underscore_only():
    rows = [
        {"id": "1", "title": "Hard Cinematic Hit", "license": "cc0", "duration": 90000, "url": "u"},
        {"id": "2", "title": "Night Theme", "license": "by-nc", "duration": 90000, "url": "u"},
        {"id": "3", "title": "Short Cue", "license": "by", "duration": 20000, "url": "u"},
        {"id": "4", "title": "Ambient Documentary", "license": "by", "duration": 79000,
         "url": "https://cdn/x.mp3", "creator": "tyops",
         "foreign_landing_url": "https://freesound.org/s/4"},
    ]  # fmt: skip
    track = music_library.choose(rows, set())
    assert track and track["id"] == "4" and track["licence"] == "CC BY 4.0"
    assert music_library.credit(track).startswith('Music: "Ambient Documentary" by tyops')
    assert music_library.choose(rows, {"4"}) is None
    loop = music_library.seamless(np.ones(32000 * 10, dtype=np.float32))
    assert len(loop) < 32000 * 10


def test_thumbnail_word_is_never_title_filler():
    title = "World's 100 Greatest Heists, Cons, and Capers"
    assert _thumbnail_word("WORLD'S", title) == "HEISTS"
    assert _thumbnail_word("CAUGHT", title) == "CAUGHT"
