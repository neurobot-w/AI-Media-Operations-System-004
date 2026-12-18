"""The film a viewer sees: no editor notes, no repeats, short low captions, scored sound."""

from __future__ import annotations

import io

import numpy as np
from app.audio import sfx
from app.audio.agents import MusicCompositionAndLibraryAgent
from app.audio.autopilot import _music_query
from app.core.spoken_text import directions_in, spoken_text
from app.reference import captions
from app.video.subtitles import segments_from_narration_span, segments_from_word_alignments
from app.visual.autopilot import (
    _image_prompt,
    _without_watermark,
    pictures_wanted,
    screen_label,
    shares_subject,
)
from app.visual.origins import beat_events, music_mood, plan_beats
from PIL import Image

STORY = (
    "In 1963 Kenya became independent. Kisoi Munyao climbed the mountain through the night. "
    "The wind was hard and the air was thin. He carried the flag in his pack. "
    "At the summit he raised it over the country. The crowd below cheered for hours. "
    "He came home to a small farm. Few people knew his name. "
    "In 1963 the flag flew for the first time."
)


def test_editor_notes_never_reach_the_narrator_or_the_captions() -> None:
    script = (
        "He reached the summit at midnight. Editor note: show archival photograph of the flag. "
        "[B-roll: mountain at dawn] The flag (a gift from the new state) flew for the first time."
    )
    spoken = spoken_text(script)
    assert "Editor note" not in spoken and "B-roll" not in spoken
    assert spoken.startswith("He reached the summit at midnight.")
    # An ordinary aside in brackets is narration and stays.
    assert "(a gift from the new state)" in spoken
    assert len(directions_in(script)) >= 2
    assert directions_in(spoken) == []


def test_chapters_are_not_shown_and_every_picture_appears_once() -> None:
    images = [f"p{i}.jpg" for i in range(4)]
    beats = plan_beats(
        narration=STORY,
        title="The flag on the mountain",
        chapter_title="Chapter one",
        chapter_number=1,
        opens_chapter=True,
        images=images,
        image_labels=["", "", "", ""],
        seconds=60,
    )
    kinds = [beat["kind"] for beat in beats]
    assert "chapter" not in kinds
    used = [image for beat in beats for image in beat.get("images") or []]
    assert sorted(used) == images
    # Pictures fill the frame, with no label to fall back on.
    stills = [beat for beat in beats if beat["kind"] == "still"]
    assert stills and all(not any(beat.get("labels") or []) for beat in stills)
    assert beat_events(stills[0]) == [] or all(
        event["sfx"] != "shutter" for event in beat_events(stills[0])
    )
    # Most of the scene is pictures and graphics, not sentences typed on black.
    text_seconds = sum(b["seconds"] for b in beats if b["kind"] in {"statement", "name"})
    assert text_seconds <= 0.35 * sum(b["seconds"] for b in beats)


def test_a_date_or_graphic_is_not_repeated_across_the_video() -> None:
    shown: dict[str, int] = {}
    years = 0
    for _ in range(4):
        beats = plan_beats(
            narration="In 1963 the country became free. The news spread through every town.",
            title="Free",
            seconds=10,
            shown=shown,
        )
        years += sum(1 for beat in beats if beat["kind"] == "year" and beat["value"] == "1963")
    assert years == 1


def test_labels_are_human_captions_or_nothing() -> None:
    assert screen_label("File:Mount Kenya summit at dawn.jpg") == "Mount Kenya summit at dawn"
    assert screen_label("PIA12345_pluto_flyby_hd.mp4") == ""
    assert screen_label("mountain, snow, peak, nature", "pixabay") == ""
    assert screen_label("Illustration") == ""
    assert shares_subject("Mount Kenya from the Naro Moru route", "He climbed the mountain")
    assert not shares_subject("New Horizons Pluto flyby animation", "He climbed the mountain")
    assert pictures_wanted(STORY) == 5
    assert pictures_wanted("One line.") == 3


def test_generated_pictures_never_show_a_named_person_or_a_watermark() -> None:
    scene = {
        "title": "Kisoi Munyao on the summit",
        "visual_intention": "Kisoi Munyao raising the flag",
        "narration": "Kisoi Munyao raised the flag at midnight.",
    }
    prompt = _image_prompt("Kisoi Munyao", scene)
    assert "Kisoi" not in prompt and "Munyao" not in prompt
    assert "No people and no faces" in prompt
    source = io.BytesIO()
    Image.new("RGB", (1280, 720), (90, 90, 90)).save(source, "JPEG")
    trimmed, content_type = _without_watermark(source.getvalue(), "image/jpeg", "pollinations")
    with Image.open(io.BytesIO(trimmed)) as image:
        assert image.height < 720 and abs(image.width / image.height - 16 / 9) < 0.02
    assert content_type == "image/png"
    assert _without_watermark(source.getvalue(), "image/jpeg", "gemini_images")[1] == "image/jpeg"


def test_captions_are_short_phrases_low_in_the_frame() -> None:
    text = (
        "Kisoi Munyao was born in 1934 in the Machakos district, a boy who would one day "
        "carry the flag of a free nation to the roof of Kenya."
    )
    spans = segments_from_narration_span(
        narration_id="n",
        narration_text=text,
        start_seconds=0.0,
        end_seconds=10.0,
        fps_num=30,
        fps_den=1,
        max_chars=34,
        max_words=5,
    )
    assert len(spans) >= 5
    assert all(len(s.text.split()) <= 6 and len(s.text) <= 34 for s in spans)
    assert " ".join(s.text for s in spans) == text
    words = [
        {"word": w, "start": i * 0.3, "end": i * 0.3 + 0.25} for i, w in enumerate(text.split())
    ]
    aligned = segments_from_word_alignments(
        word_alignments=words,
        narration_start_seconds=0.0,
        narration_text=text,
        narration_id="n",
        fps_num=30,
        fps_den=1,
        max_chars=34,
        max_words=5,
    )
    assert all(len(s.text.split()) <= 5 and len(s.text) <= 34 for s in aligned)
    style = captions.force_style(None)
    assert "Alignment=2" in style  # bottom centre
    srt = f"1\n00:00:00,000 --> 00:00:10,000\n{text}\n"
    burned = captions.rechunk_srt(srt, captions.PHRASE_WORDS, max_chars=captions.PHRASE_CHARS)
    lines = [x for x in burned.splitlines() if x and "-->" not in x and not x.isdigit()]
    assert all(len(x) <= captions.PHRASE_CHARS for x in lines)


def test_music_is_chosen_per_chapter_and_some_chapters_have_none() -> None:
    names = [
        ("A boy from Machakos", "his childhood in a village"),
        ("The emergency", "arrest and detention during the uprising"),
        ("Training", "he trains quietly"),
        ("The climb", "the climb up the mountain"),
        ("After", "he died in 2007; the funeral"),
        ("Legacy", "what we remember today"),
    ]
    chapters = [
        {
            "id": str(i),
            "order_index": i,
            "title": title,
            "purpose": purpose,
            "estimated_duration_seconds": 60,
        }
        for i, (title, purpose) in enumerate(names)
    ]
    cues = MusicCompositionAndLibraryAgent().plan(chapters, [])
    scored = {cue["order_index"]: cue["mood"] for cue in cues}
    assert 4 not in scored and 2 not in scored  # loss, and a plain chapter, play without
    assert scored[1] == "restrained tension" and scored[3] == "open wonder"
    moods = [cue["mood"] for cue in cues]
    assert all(a != b for a, b in zip(moods, moods[1:], strict=False))
    queries = {_music_query("Kisoi Munyao", cue["purpose"]) for cue in cues}
    assert len(queries) >= 3


def test_the_built_in_bed_rests_and_effects_are_not_one_sample() -> None:
    assert music_mood("He died that winter. The funeral was held in the village.") == "none"
    assert music_mood("The crowd cheered as the flag was raised over a free country.") == "warm"
    stem = sfx.render_stem(
        duration=30,
        events=[{"t": 1.0, "sfx": "whoosh"}, {"t": 1.4, "sfx": "whoosh"}],
        moods=[
            {"start": 0, "end": 10, "mood": "warm"},
            {"start": 10, "end": 20, "mood": "none"},
            {"start": 20, "end": 30, "mood": "solemn"},
        ],
        seed=3,
    )
    rate = sfx.RATE
    assert float(np.abs(stem[12 * rate : 18 * rate]).max()) == 0.0
    assert float(np.abs(stem[3 * rate : 8 * rate]).max()) > 0.0
    assert len(sfx.effect_variant("whoosh", 1)) != len(sfx.effect_variant("whoosh", 2))
    assert not np.array_equal(sfx._bed_loop("ambient", 0), sfx._bed_loop("ambient", 1))
