# ruff: noqa: E501
"""The film look, free textures, the render/footage/picture choice and clean clips."""

import asyncio
import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import httpx
import pytest
from app.core.config import Settings
from app.sections import creative_director, storyboard
from app.visual import clip_screen, origins, textures
from app.visual.browser_scenes import browser, film

# ------------------------------------------------------------------ film look


def test_every_drawn_kind_gets_a_browser_scene_and_the_camera_moves_on() -> None:
    beats = [
        {"kind": "statement", "text": "The island was gone.", "highlight": "gone"},
        {"kind": "name", "text": "Rogier Verbeek", "role": "Geologist"},
        {"kind": "chapter", "number": 2, "text": "The Sound"},
        {"kind": "number", "value": "36,000", "label": "people died"},
        {"kind": "year", "value": "1883", "label": "The eruption"},
        {"kind": "quote", "text": "The sky was black at noon.", "speaker": "A ship's log"},
        {"kind": "timeline", "events": [{"date": "1880", "label": "a"}, {"date": "1883", "label": "b"}]},  # noqa: E501
    ]
    cameras = []
    camera = "push"
    for number, beat in enumerate(beats, 1):
        camera = film.next_camera(camera)
        cameras.append(camera)
        planned = film.scene_for(beat, label="Krakatoa", number=number, accent=(255, 120, 40),
                                 camera=camera)  # fmt: skip
        assert planned is not None, beat["kind"]
        scene, pictures = planned
        assert scene["js"] and pictures == {}
    assert len(set(cameras)) >= 4  # shot to shot, the camera keeps changing its move
    # Maps, globes and real footage stay with the Origins renderer.
    for kind in ("map", "globe", "footage", "crowd"):
        assert film.scene_for({"kind": kind}, label="x", number=1, accent=None, camera="push") is None  # noqa: E501
    # A picture that is not on disk is not drawn.
    assert film.scene_for({"kind": "still", "images": ["/nope.jpg"]}, label="x", number=1,
                          accent=None, camera="push") is None  # fmt: skip


def test_drawn_beats_become_ungraded_footage_and_failures_keep_the_old_drawing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_render(scene, *, seconds, folder, output, pictures, fps):  # noqa: ANN001, ANN202
        if "Second" in json.dumps(scene):
            raise RuntimeError("boom")
        output.write_bytes(b"mp4")
        return output

    monkeypatch.setattr(browser, "render", fake_render)
    beats = [
        {"kind": "statement", "text": "First line here.", "seconds": 2.0, "transition": "whip"},
        {"kind": "statement", "text": "Second line here.", "seconds": 2.0},
        {"kind": "map", "seconds": 3.0},
    ]
    report = asyncio.run(film.restyle(beats, folder=tmp_path, label="Film", accent=None))
    assert report == {"drawn": ["statement"], "failed": ["statement"]}
    assert beats[0]["kind"] == "footage" and beats[0]["own_look"] is True
    assert beats[0]["transition"] == "whip" and beats[0]["seconds"] == 2.0
    assert beats[1]["kind"] == "statement" and beats[2]["kind"] == "map"

    async def no_browser(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        raise browser.BrowserUnavailable("no chromium")

    monkeypatch.setattr(browser, "render", no_browser)
    left = [{"kind": "name", "text": "A Person", "seconds": 2.0}]
    report = asyncio.run(film.restyle(left, folder=tmp_path / "b", label="Film", accent=None))
    assert report["drawn"] == [] and left[0]["kind"] == "name"


def test_own_look_shots_are_not_graded_by_the_origins_renderer() -> None:
    import inspect

    source = inspect.getsource(origins.render_frame)
    assert "own_look" in source and "_finish(frame, index, look)" in source


# ------------------------------------------------------------------ textures


def _fake_texture_sites(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "api.polyhaven.com/files/broken" in url:
        return httpx.Response(500)
    if "api.polyhaven.com/files/" in url:
        maps = {key: {"1k": {"jpg": {"url": f"https://dl.polyhaven.org/{key}.jpg"}}}
                for key in ("Diffuse", "nor_gl", "Rough")}  # fmt: skip
        return httpx.Response(200, json=maps)
    if "ambientcg.com/api" in url:
        found = {"foundAssets": [{"downloadFolders": {"default": {"downloadFiletypeCategories": {
            "zip": {"downloads": [{"attribute": "1K-JPG", "downloadLink": "https://ambientcg.com/get?file=x.zip"}]}}}}}]}  # noqa: E501
        return httpx.Response(200, json=found)
    if "ambientcg.com/get" in url:
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            for name in ("Rock_1K_Color.jpg", "Rock_1K_NormalGL.jpg", "Rock_1K_Roughness.jpg"):
                archive.writestr(name, b"jpg")
        return httpx.Response(200, content=data.getvalue())
    return httpx.Response(200, content=b"jpg")


def test_textures_come_from_poly_haven_then_ambientcg_and_are_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = httpx.Client(transport=httpx.MockTransport(_fake_texture_sites))
    entry = textures.fetch("concrete", root=tmp_path, client=client)
    assert entry and entry["source"] == "polyhaven" and entry["licence"] == "CC0 1.0"
    assert {"color", "normal", "roughness"} <= set(entry)
    assert Path(entry["color"]).read_bytes() == b"jpg"

    monkeypatch.setitem(textures.SURFACES, "test", [("polyhaven", "broken"), ("ambientcg", "Rock030")])  # noqa: E501
    second = textures.fetch("test", root=tmp_path, client=client)
    assert second and second["source"] == "ambientcg" and Path(second["normal"]).is_file()

    offline = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    assert textures.fetch("concrete", root=tmp_path, client=offline) == entry  # from the cache
    assert textures.fetch("wood", root=tmp_path, client=offline) is None
    assert textures.credits({"a": entry}) == ["Poly Haven: concrete_floor_02 (CC0 1.0)"]
    assert "network" not in textures.TEMPLATE_SURFACES  # diagrams stay graphic


# ------------------------------------------------- render, footage or picture


def test_the_media_plan_puts_real_material_first_and_renders_only_places() -> None:
    person = storyboard.media_plan("Patsy Ramsey called the police at 5.52am.",
                                   named=["Patsy Ramsey"], three_d=None, wants_footage=False)  # fmt: skip
    assert person["order"][0] == "picture" and "render" not in person["order"]
    place = storyboard.media_plan("The archive held two floors of files.", named=[],
                                  three_d=("archive", "a built space"), wants_footage=True)  # fmt: skip
    assert place["order"][0] == "render"
    event = storyboard.media_plan("The crowd marched on the palace.", named=[], three_d=None,
                                  wants_footage=True)  # fmt: skip
    assert event["order"][0] == "footage"
    number = storyboard.media_plan("It cost 70 million shillings.", named=[], three_d=None,
                                   wants_footage=False)  # fmt: skip
    assert number["order"][0] == "graphic"


# ------------------------------------------------------------- clean clips


def test_a_creator_retelling_is_never_used_and_original_footage_goes_first() -> None:
    assert clip_screen.commentary_reason(
        title="JonBenet Ramsey: The Christmas Mystery That Remains Unsolved (1996)",
        channel="DavidTalks",
    )
    assert clip_screen.commentary_reason(title="The Tragic Murder Of JonBenét Ramsey",
                                         channel="BuzzFeed Unsolved Network")  # fmt: skip
    assert clip_screen.commentary_reason(
        title="Linda Arndt interview (Good Morning America, 1997)", channel="CBS News"
    ) is None
    from app.visual import web_sources

    entries = [
        {"id": "a1", "duration": 600, "title": "JonBenet: the mystery explained", "channel": "DavidTalks"},  # noqa: E501
        {"id": "b2", "duration": 600, "title": "Boulder police 1997 press conference", "channel": "Some uploader"},  # noqa: E501
        {"id": "c3", "duration": 600, "title": "Ramsey house, Boulder", "channel": "9NEWS archive"},
    ]
    found = web_sources.youtube_candidates(entries, limit=5)
    assert [c.external_id for c in found] == ["b2", "c3"]


def test_a_presenter_talking_to_camera_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.shorts import pro_edit

    frames = [object()] * 6
    monkeypatch.setattr(pro_edit, "_faces", lambda image: [(0.5, 0.35, 0.18, 0.3)])
    assert clip_screen.presenter(frames)
    monkeypatch.setattr(pro_edit, "_faces", lambda image: [(0.5, 0.35, 0.03, 0.05)])
    assert not clip_screen.presenter(frames)  # small faces in a crowd are the story


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_a_channel_logo_is_cropped_out_of_a_moving_clip(tmp_path: Path) -> None:
    clip = tmp_path / "logo.mp4"
    made = subprocess.run(  # noqa: S603
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
         "testsrc2=size=1280x720:rate=30,hue=s=0.3", "-f", "lavfi", "-i",
         "cellauto=s=1280x720:rule=110:rate=30", "-filter_complex",
         "[0][1]blend=all_mode=average,drawtext=text='RARE CRIMES':fontcolor=white:"
         "fontsize=34:x=w-tw-40:y=36:box=1:boxcolor=black@0.6",
         "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)],
        capture_output=True, check=False,
    )  # fmt: skip
    if made.returncode != 0:
        pytest.skip("this ffmpeg cannot draw text")
    box = clip_screen.logo_box(clip_screen._frames(clip))
    assert box is not None and box[0] > 0.7 and box[3] < 0.2  # the top-right mark
    report = clip_screen.screen(clip)
    assert report["ok"] and report["cropped"]
    json.dumps(report)  # stored on the candidate record
    assert clip_screen.crop_without((0.0, 0.0, 0.5, 0.5)) is None  # too big to crop away


# ------------------------------------------------------------ local model


def test_a_local_qwen_model_directs_when_no_paid_key_is_set() -> None:
    settings = Settings(environment="test", llm_primary_provider="gemini",  # type: ignore[arg-type]
                        llm_fallback_provider="ollama", ollama_base_url="http://ollama:11434",
                        ollama_model="qwen3:8b")  # fmt: skip
    chosen = creative_director.choose(settings)
    assert chosen is not None and chosen[0] == "ollama"
